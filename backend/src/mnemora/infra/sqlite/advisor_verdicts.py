"""SQLite repositories for verdicts and their evidence snapshots (S9; D6)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from datetime import datetime
from typing import ClassVar

from mnemora.advisor.enums import (
    Confidence,
    EvidenceStance,
    Impact,
    InterventionLevel,
    VerdictEvidenceKind,
    VerdictStatus,
)
from mnemora.advisor.errors import AdvisorValidationError
from mnemora.advisor.models import (
    Dictamen,
    VerdictEvidenceRef,
    VerdictRecord,
)
from mnemora.infra.sqlite.repository import Repository

_VERDICT_COLUMNS = (
    "id, tenant_id, project_id, created_at, question, impact, status, confidence, "
    "intervention_level, dictamen, context_hash, pip_version, effective_config, "
    "generator_id, generator_version, output_hash"
)


def _verdict_from_row(row: sqlite3.Row) -> VerdictRecord:
    raw_dictamen = json.loads(str(row["dictamen"]))
    assert isinstance(raw_dictamen, dict)
    dictamen_payload: dict[str, object] = {str(key): value for key, value in raw_dictamen.items()}
    dictamen = Dictamen.model_validate(dictamen_payload)
    raw_config = json.loads(str(row["effective_config"]))
    assert isinstance(raw_config, dict)
    config: dict[str, object] = {str(key): value for key, value in raw_config.items()}
    return VerdictRecord(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        created_at=datetime.fromisoformat(str(row["created_at"])),
        question=str(row["question"]),
        impact=Impact(str(row["impact"])),
        status=VerdictStatus(str(row["status"])),
        confidence=Confidence(str(row["confidence"])),
        intervention_level=InterventionLevel(str(row["intervention_level"])),
        dictamen=dictamen,
        context_hash=str(row["context_hash"]),
        pip_version=int(row["pip_version"]),
        effective_config=config,
        generator_id=str(row["generator_id"]),
        generator_version=str(row["generator_version"]),
        output_hash=str(row["output_hash"]),
    )


class SqliteAdvisorVerdictRepository(Repository):
    """Adds, reads and paginates verdict rows scoped by tenant and project."""

    tables: ClassVar[tuple[str, ...]] = ("advisor_verdicts",)

    def add(self, verdict: VerdictRecord) -> None:
        self.connection.execute(
            f"""
            INSERT INTO advisor_verdicts ({_VERDICT_COLUMNS})
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                verdict.id,
                verdict.tenant_id,
                verdict.project_id,
                verdict.created_at.isoformat(),
                verdict.question,
                verdict.impact.value,
                verdict.status.value,
                verdict.confidence.value,
                verdict.intervention_level.value,
                json.dumps(
                    verdict.dictamen.model_dump(mode="json"),
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                ),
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

    def list_by_project(
        self, *, tenant_id: str, project_id: str, limit: int = 20, offset: int = 0
    ) -> tuple[VerdictRecord, ...]:
        if limit < 1:
            raise AdvisorValidationError("limit must be >= 1")
        if offset < 0:
            raise AdvisorValidationError("offset must be >= 0")
        rows = self.connection.execute(
            f"""
            SELECT {_VERDICT_COLUMNS}
            FROM advisor_verdicts
            WHERE tenant_id = ? AND project_id = ?
            ORDER BY created_at DESC, id DESC
            LIMIT ? OFFSET ?
            """,
            (tenant_id, project_id, limit, offset),
        ).fetchall()
        return tuple(_verdict_from_row(row) for row in rows)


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
        with self.savepoint("advisor_evidence_add"):
            for ref in refs:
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
                        ref.position,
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
            VerdictEvidenceRef(
                kind=VerdictEvidenceKind(str(row["kind"])),
                ref_id=str(row["ref_id"]),
                memory_id=None if row["memory_id"] is None else str(row["memory_id"]),
                stance=EvidenceStance(str(row["stance"])),
                position=int(row["position"]),
            )
            for row in rows
        )
