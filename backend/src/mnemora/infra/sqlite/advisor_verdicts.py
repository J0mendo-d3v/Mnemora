"""SQLite repositories for verdicts and their evidence snapshots (S9; D6).

`advisor_verdicts.created_at` is written in a canonical fixed-width UTC ISO
form (`YYYY-MM-DDTHH:MM:SS.ffffff+00:00`): naive datetimes are treated as UTC
and any other offset is converted to UTC before formatting. Readers rely on
this text form to order and compare dates on the raw column, so every write
path must store times through `canonical_utc_text`.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import ClassVar

from mnemora.advisor.enums import (
    Confidence,
    EvidenceStance,
    Impact,
    InterventionLevel,
    VerdictEvidenceKind,
    VerdictStatus,
)
from mnemora.advisor.errors import (
    AdvisorNotFoundError,
    AdvisorValidationError,
    InvalidVerdictTransitionError,
)
from mnemora.advisor.models import (
    Dictamen,
    VerdictEvidenceRef,
    VerdictRecord,
    VerdictSupersession,
    compute_output_hash,
    dictamen_canonical_json,
)
from mnemora.advisor.ports import MAX_VERDICT_LIST_OFFSET
from mnemora.infra.sqlite.repository import Repository

_VERDICT_COLUMNS = (
    "id, tenant_id, project_id, created_at, question, impact, status, confidence, "
    "intervention_level, dictamen, context_hash, pip_version, effective_config, "
    "generator_id, generator_version, output_hash"
)


def canonical_utc_text(value: datetime) -> str:
    """Return the canonical fixed-width UTC ISO text stored for verdict times."""
    normalized = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return normalized.isoformat(timespec="microseconds")


def _verdict_from_row(row: sqlite3.Row) -> VerdictRecord:
    raw_dictamen = json.loads(str(row["dictamen"]))
    assert isinstance(raw_dictamen, dict)
    dictamen_payload: dict[str, object] = {str(key): value for key, value in raw_dictamen.items()}
    dictamen = Dictamen.parse(dictamen_payload)
    raw_config = json.loads(str(row["effective_config"]))
    assert isinstance(raw_config, dict)
    config: dict[str, object] = {str(key): value for key, value in raw_config.items()}
    return VerdictRecord.parse(
        {
            "id": str(row["id"]),
            "tenant_id": str(row["tenant_id"]),
            "project_id": str(row["project_id"]),
            "created_at": datetime.fromisoformat(str(row["created_at"])),
            "question": str(row["question"]),
            "impact": Impact(str(row["impact"])),
            "status": VerdictStatus(str(row["status"])),
            "confidence": Confidence(str(row["confidence"])),
            "intervention_level": InterventionLevel(str(row["intervention_level"])),
            "dictamen": dictamen,
            "context_hash": str(row["context_hash"]),
            "pip_version": int(row["pip_version"]),
            "effective_config": config,
            "generator_id": str(row["generator_id"]),
            "generator_version": str(row["generator_version"]),
            "output_hash": str(row["output_hash"]),
        }
    )


class SqliteAdvisorVerdictRepository(Repository):
    """Adds, reads and paginates verdict rows scoped by tenant and project."""

    tables: ClassVar[tuple[str, ...]] = ("advisor_verdicts",)

    def add(self, verdict: VerdictRecord) -> None:
        if verdict.status is not VerdictStatus.PROPOSED:
            raise InvalidVerdictTransitionError(
                f"verdict must be added as PROPOSED, got {verdict.status.value}"
            )
        if verdict.output_hash != compute_output_hash(verdict.dictamen):
            raise AdvisorValidationError(
                "output_hash does not match sha256 of the canonical dictamen JSON"
            )
        self.connection.execute(
            f"""
            INSERT INTO advisor_verdicts ({_VERDICT_COLUMNS})
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                verdict.id,
                verdict.tenant_id,
                verdict.project_id,
                canonical_utc_text(verdict.created_at),
                verdict.question,
                verdict.impact.value,
                verdict.status.value,
                verdict.confidence.value,
                verdict.intervention_level.value,
                dictamen_canonical_json(verdict.dictamen),
                verdict.context_hash,
                verdict.pip_version,
                json.dumps(
                    verdict.effective_config,
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                ),
                verdict.generator_id,
                verdict.generator_version,
                verdict.output_hash,
            ),
        )

    def add_verdict_with_evidence(
        self, verdict: VerdictRecord, refs: Sequence[VerdictEvidenceRef]
    ) -> None:
        """Persist a proposed verdict and its evidence rows atomically.

        This is the documented way to persist a verdict with evidence so a
        failure never leaves a verdict without its evidence (or vice versa).
        """
        with self.savepoint("advisor_verdict_add_with_evidence"):
            self.add(verdict)
            SqliteAdvisorVerdictEvidenceRepository(self.connection).add_many(
                verdict.tenant_id, verdict.project_id, verdict.id, refs
            )

    def supersede(
        self,
        old_verdict_id: str,
        new_verdict_id: str,
        *,
        tenant_id: str,
        project_id: str,
    ) -> VerdictSupersession:
        """Transition a PROPOSED verdict to SUPERSEDED atomically (D6)."""
        if old_verdict_id == new_verdict_id:
            raise AdvisorValidationError("a verdict cannot supersede itself")
        with self.savepoint("advisor_verdict_supersede"):
            old_row = self.connection.execute(
                """
                SELECT status
                FROM advisor_verdicts
                WHERE id = ? AND tenant_id = ? AND project_id = ?
                """,
                (old_verdict_id, tenant_id, project_id),
            ).fetchone()
            if old_row is None:
                raise AdvisorNotFoundError(
                    f"verdict {old_verdict_id!r} not found for "
                    f"tenant {tenant_id!r} project {project_id!r}"
                )
            new_row = self.connection.execute(
                """
                SELECT status
                FROM advisor_verdicts
                WHERE id = ? AND tenant_id = ? AND project_id = ?
                """,
                (new_verdict_id, tenant_id, project_id),
            ).fetchone()
            if new_row is None:
                raise AdvisorNotFoundError(
                    f"verdict {new_verdict_id!r} not found for "
                    f"tenant {tenant_id!r} project {project_id!r}"
                )
            previous = VerdictStatus(str(old_row["status"]))
            if previous is not VerdictStatus.PROPOSED:
                raise InvalidVerdictTransitionError(
                    f"cannot transition verdict from {previous.value} to "
                    f"{VerdictStatus.SUPERSEDED.value}"
                )
            self.connection.execute(
                """
                UPDATE advisor_verdicts
                SET status = ?
                WHERE id = ? AND tenant_id = ? AND project_id = ?
                """,
                (VerdictStatus.SUPERSEDED.value, old_verdict_id, tenant_id, project_id),
            )
            return VerdictSupersession(
                tenant_id=tenant_id,
                project_id=project_id,
                superseded_verdict_id=old_verdict_id,
                superseding_verdict_id=new_verdict_id,
                previous_status=previous,
                new_status=VerdictStatus.SUPERSEDED,
            )

    def get(self, verdict_id: str, *, tenant_id: str, project_id: str) -> VerdictRecord | None:
        row = self.connection.execute(
            f"""
            SELECT {_VERDICT_COLUMNS}
            FROM advisor_verdicts
            WHERE id = ? AND tenant_id = ? AND project_id = ?
            """,
            (verdict_id, tenant_id, project_id),
        ).fetchone()
        return None if row is None else _verdict_from_row(row)

    @staticmethod
    def _scope_clauses(
        tenant_id: str, project_id: str, status: VerdictStatus | None
    ) -> tuple[list[str], list[object]]:
        clauses = ["tenant_id = ?", "project_id = ?"]
        params: list[object] = [tenant_id, project_id]
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        return clauses, params

    def list_for_project(
        self,
        *,
        tenant_id: str,
        project_id: str,
        status: VerdictStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[VerdictRecord, ...]:
        if limit < 1:
            raise AdvisorValidationError("limit must be >= 1")
        if offset < 0:
            raise AdvisorValidationError("offset must be >= 0")
        if offset > MAX_VERDICT_LIST_OFFSET:
            raise AdvisorValidationError(f"offset must be at most {MAX_VERDICT_LIST_OFFSET}")
        clauses, params = self._scope_clauses(tenant_id, project_id, status)
        params.extend((limit, offset))
        rows = self.connection.execute(
            f"""
            SELECT {_VERDICT_COLUMNS}
            FROM advisor_verdicts
            WHERE {" AND ".join(clauses)}
            ORDER BY created_at DESC, id DESC
            LIMIT ? OFFSET ?
            """,
            params,
        ).fetchall()
        return tuple(_verdict_from_row(row) for row in rows)

    def count_for_project(
        self,
        *,
        tenant_id: str,
        project_id: str,
        status: VerdictStatus | None = None,
    ) -> int:
        clauses, params = self._scope_clauses(tenant_id, project_id, status)
        row = self.connection.execute(
            f"""
            SELECT COUNT(*) AS total
            FROM advisor_verdicts
            WHERE {" AND ".join(clauses)}
            """,
            params,
        ).fetchone()
        return 0 if row is None else int(row["total"])

    def list_by_project(
        self, *, tenant_id: str, project_id: str, limit: int = 20, offset: int = 0
    ) -> tuple[VerdictRecord, ...]:
        return self.list_for_project(
            tenant_id=tenant_id,
            project_id=project_id,
            limit=limit,
            offset=offset,
        )


class SqliteAdvisorVerdictEvidenceRepository(Repository):
    """Stores historical evidence snapshots and lists them by verdict."""

    tables: ClassVar[tuple[str, ...]] = ("advisor_verdict_evidence",)

    def add_many(
        self,
        tenant_id: str,
        project_id: str,
        verdict_id: str,
        refs: Sequence[VerdictEvidenceRef],
    ) -> None:
        if not refs:
            return
        existing_rows = self.connection.execute(
            """
            SELECT position
            FROM advisor_verdict_evidence
            WHERE tenant_id = ? AND project_id = ? AND verdict_id = ?
            """,
            (tenant_id, project_id, verdict_id),
        ).fetchall()
        occupied = {int(row["position"]) for row in existing_rows}
        assigned: list[tuple[VerdictEvidenceRef, int]] = []
        seen_positions: set[int] = set()
        for index, ref in enumerate(refs):
            position = index if ref.position is None else ref.position
            if position in seen_positions or position in occupied:
                raise AdvisorValidationError(
                    f"duplicate evidence position {position} for verdict {verdict_id!r}"
                )
            seen_positions.add(position)
            assigned.append((ref, position))
        with self.savepoint("advisor_evidence_add"):
            for ref, position in assigned:
                self.connection.execute(
                    """
                    INSERT INTO advisor_verdict_evidence (
                        tenant_id, project_id, verdict_id, kind, ref_id, memory_id,
                        position, stance
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tenant_id,
                        project_id,
                        verdict_id,
                        ref.kind.value,
                        ref.ref_id,
                        ref.memory_id,
                        position,
                        ref.stance.value,
                    ),
                )

    def list_for_verdict(
        self, verdict_id: str, *, tenant_id: str, project_id: str
    ) -> tuple[VerdictEvidenceRef, ...]:
        rows = self.connection.execute(
            """
            SELECT kind, ref_id, memory_id, stance, position
            FROM advisor_verdict_evidence
            WHERE tenant_id = ? AND project_id = ? AND verdict_id = ?
            ORDER BY position ASC
            """,
            (tenant_id, project_id, verdict_id),
        ).fetchall()
        return tuple(
            VerdictEvidenceRef.parse(
                {
                    "kind": VerdictEvidenceKind(str(row["kind"])),
                    "ref_id": str(row["ref_id"]),
                    "memory_id": None if row["memory_id"] is None else str(row["memory_id"]),
                    "stance": EvidenceStance(str(row["stance"])),
                    "position": int(row["position"]),
                }
            )
            for row in rows
        )
