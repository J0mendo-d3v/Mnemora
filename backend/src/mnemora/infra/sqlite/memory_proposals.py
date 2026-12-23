"""SQLite persistence for memory proposals and their decision records (S5, S12)."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import ClassVar, Literal, cast

from mnemora.infra.sqlite.memory_authorization import MemoryWriteRepository
from mnemora.memory.validity import canonical_utc_text, parse_utc_text
from mnemora.proposals.enums import ProposalOrigin, ProposalStatus
from mnemora.proposals.errors import ProposalNotFoundError
from mnemora.proposals.models import (
    MemoryProposal,
    ProposalDecisionRecord,
    base_versions_from_json,
    base_versions_to_json,
    operations_from_json,
    operations_to_json,
)

_PROPOSAL_COLUMNS = (
    "id, tenant_id, project_id, origin, status, summary, operations, base_versions, "
    "base_states, created_at, decided_at, decided_by"
)
_DECISION_COLUMNS = (
    "id, tenant_id, project_id, proposal_id, action, idempotency_key, status, actor, "
    "reason, stale_memory_id, result_json, created_at"
)


def _datetime_text(value: datetime) -> str:
    return canonical_utc_text(value)


def _optional_datetime_text(value: datetime | None) -> str | None:
    return None if value is None else canonical_utc_text(value)


def _optional_text(value: object) -> str | None:
    return None if value is None else str(value)


def _optional_datetime(value: object) -> datetime | None:
    return None if value is None else parse_utc_text(str(value))


def _states_to_json(states: dict[str, str]) -> str:
    return json.dumps(states, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _states_from_json(value: object) -> dict[str, str]:
    raw = json.loads(str(value))
    if not isinstance(raw, dict):
        raise ValueError("stored base_states must be a JSON object")
    parsed: dict[str, str] = {}
    for key, item in cast(dict[object, object], raw).items():
        if not isinstance(key, str) or not isinstance(item, str):
            raise ValueError("stored base_states must map strings to strings")
        parsed[key] = item
    return parsed


class SqliteMemoryProposalRepository(MemoryWriteRepository):
    """SQLite persistence for `memory_proposals` rows."""

    tables: ClassVar[tuple[str, ...]] = ("memory_proposals",)

    def add(self, proposal: MemoryProposal) -> None:
        self._require_write()
        self.connection.execute(
            f"""
            INSERT INTO memory_proposals ({_PROPOSAL_COLUMNS})
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                proposal.id,
                proposal.tenant_id,
                proposal.project_id,
                proposal.origin.value,
                proposal.status.value,
                proposal.summary,
                operations_to_json(proposal.operations),
                base_versions_to_json(proposal.base_versions),
                _states_to_json(proposal.base_states),
                _datetime_text(proposal.created_at),
                _optional_datetime_text(proposal.decided_at),
                proposal.decided_by,
            ),
        )

    def get(self, proposal_id: str) -> MemoryProposal | None:
        row = self.connection.execute(
            f"SELECT {_PROPOSAL_COLUMNS} FROM memory_proposals WHERE id = ?",
            (proposal_id,),
        ).fetchone()
        return None if row is None else _proposal_from_row(row)

    def update(self, proposal: MemoryProposal) -> None:
        self._require_write()
        cursor = self.connection.execute(
            """
            UPDATE memory_proposals
            SET status = ?, summary = ?, operations = ?, base_versions = ?,
                base_states = ?, decided_at = ?, decided_by = ?
            WHERE id = ?
            """,
            (
                proposal.status.value,
                proposal.summary,
                operations_to_json(proposal.operations),
                base_versions_to_json(proposal.base_versions),
                _states_to_json(proposal.base_states),
                _optional_datetime_text(proposal.decided_at),
                proposal.decided_by,
                proposal.id,
            ),
        )
        if cursor.rowcount == 0:
            raise ProposalNotFoundError(f"proposal {proposal.id!r} does not exist")

    def list_for_scope(
        self,
        *,
        tenant_id: str,
        project_id: str | None,
        status: ProposalStatus | None,
    ) -> list[MemoryProposal]:
        clauses = ["tenant_id = ?"]
        params: list[object] = [tenant_id]
        if project_id is not None:
            clauses.append("project_id = ?")
            params.append(project_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        rows = self.connection.execute(
            f"""
            SELECT {_PROPOSAL_COLUMNS} FROM memory_proposals
            WHERE {" AND ".join(clauses)}
            ORDER BY created_at, rowid
            """,
            tuple(params),
        ).fetchall()
        return [_proposal_from_row(row) for row in rows]


def _proposal_from_row(row: sqlite3.Row) -> MemoryProposal:
    return MemoryProposal(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        origin=ProposalOrigin(str(row["origin"])),
        status=ProposalStatus(str(row["status"])),
        summary=str(row["summary"]),
        operations=operations_from_json(row["operations"]),
        base_versions=base_versions_from_json(row["base_versions"]),
        base_states=_states_from_json(row["base_states"]),
        created_at=parse_utc_text(str(row["created_at"])),
        decided_at=_optional_datetime(row["decided_at"]),
        decided_by=_optional_text(row["decided_by"]),
    )


class SqliteMemoryProposalDecisionRepository(MemoryWriteRepository):
    """SQLite persistence for `memory_proposal_decisions` rows."""

    tables: ClassVar[tuple[str, ...]] = ("memory_proposal_decisions",)

    def get_by_key(
        self, *, tenant_id: str, project_id: str, idempotency_key: str
    ) -> ProposalDecisionRecord | None:
        row = self.connection.execute(
            f"""
            SELECT {_DECISION_COLUMNS} FROM memory_proposal_decisions
            WHERE tenant_id = ? AND project_id = ? AND idempotency_key = ?
            """,
            (tenant_id, project_id, idempotency_key),
        ).fetchone()
        return None if row is None else _decision_from_row(row)

    def add(self, record: ProposalDecisionRecord) -> None:
        self._require_write()
        self.connection.execute(
            f"""
            INSERT INTO memory_proposal_decisions ({_DECISION_COLUMNS})
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record.id,
                record.tenant_id,
                record.project_id,
                record.proposal_id,
                record.action,
                record.idempotency_key,
                record.status.value,
                record.actor,
                record.reason,
                record.stale_memory_id,
                record.result_json,
                _datetime_text(record.created_at),
            ),
        )

    def delete_for_proposal(self, proposal_id: str) -> int:
        self._require_write()
        cursor = self.connection.execute(
            "DELETE FROM memory_proposal_decisions WHERE proposal_id = ?",
            (proposal_id,),
        )
        return max(cursor.rowcount, 0)


def _decision_from_row(row: sqlite3.Row) -> ProposalDecisionRecord:
    action = cast(Literal["apply", "reject"], str(row["action"]))
    return ProposalDecisionRecord(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        proposal_id=str(row["proposal_id"]),
        action=action,
        idempotency_key=str(row["idempotency_key"]),
        status=ProposalStatus(str(row["status"])),
        actor=str(row["actor"]),
        reason=_optional_text(row["reason"]),
        stale_memory_id=_optional_text(row["stale_memory_id"]),
        result_json=str(row["result_json"]),
        created_at=parse_utc_text(str(row["created_at"])),
    )
