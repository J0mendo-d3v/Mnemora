"""SQLite repository for retryable unresolved references (S7, S8, S9)."""

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar

from mnemora.code_intel.kinds import (
    ReferenceKind,
    ResolutionConfidence,
    ResolutionStrategy,
    UnresolvedReason,
)
from mnemora.code_intel.resolution import UnresolvedReference
from mnemora.infra.sqlite.repository import Repository

_UNRESOLVED_COLUMNS = (
    "tenant_id, project_id, source_symbol_id, kind, name, confidence, reason, "
    "candidates, evidence_source, strategy, ref_start_line, ref_start_column, "
    "ref_end_line, ref_end_column"
)


@dataclass(frozen=True, slots=True)
class StoredUnresolvedReference:
    """A persisted non-definitive reference kept for later retry (S7, S9)."""

    tenant_id: str
    project_id: str
    source_symbol_id: str
    kind: ReferenceKind
    name: str
    confidence: ResolutionConfidence
    reason: UnresolvedReason
    candidates: tuple[str, ...]
    evidence_source: str
    strategy: ResolutionStrategy
    ref_start_line: int
    ref_start_column: int
    ref_end_line: int
    ref_end_column: int
    retry_state: str
    retry_count: int
    last_attempt_at: str | None


def _unresolved_from_row(row: sqlite3.Row) -> StoredUnresolvedReference:
    raw_candidates = json.loads(str(row["candidates"]))
    assert isinstance(raw_candidates, list)
    return StoredUnresolvedReference(
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        source_symbol_id=str(row["source_symbol_id"]),
        kind=ReferenceKind(str(row["kind"])),
        name=str(row["name"]),
        confidence=ResolutionConfidence(str(row["confidence"])),
        reason=UnresolvedReason(str(row["reason"])),
        candidates=tuple(str(item) for item in raw_candidates),
        evidence_source=str(row["evidence_source"]),
        strategy=ResolutionStrategy(str(row["strategy"])),
        ref_start_line=int(row["ref_start_line"]),
        ref_start_column=int(row["ref_start_column"]),
        ref_end_line=int(row["ref_end_line"]),
        ref_end_column=int(row["ref_end_column"]),
        retry_state=str(row["retry_state"]),
        retry_count=int(row["retry_count"]),
        last_attempt_at=(None if row["last_attempt_at"] is None else str(row["last_attempt_at"])),
    )


class SqliteCodeUnresolvedRefRepository(Repository):
    """Writes and lists `code_unresolved_refs` rows deterministically."""

    tables: ClassVar[tuple[str, ...]] = ("code_unresolved_refs",)

    def add_many(
        self,
        tenant_id: str,
        project_id: str,
        references: Sequence[UnresolvedReference],
    ) -> int:
        inserted = 0
        for reference in references:
            cursor = self.connection.execute(
                f"""
                INSERT OR IGNORE INTO code_unresolved_refs ({_UNRESOLVED_COLUMNS})
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tenant_id,
                    project_id,
                    reference.source_symbol_id,
                    reference.reference_kind.value,
                    reference.target,
                    reference.confidence.value,
                    reference.reason.value,
                    json.dumps(list(reference.candidates)),
                    reference.evidence,
                    reference.strategy.value,
                    reference.reference_span.start_line,
                    reference.reference_span.start_column,
                    reference.reference_span.end_line,
                    reference.reference_span.end_column,
                ),
            )
            inserted += max(cursor.rowcount, 0)
        return inserted

    def list_unresolved(
        self,
        tenant_id: str,
        project_id: str,
        *,
        source_symbol_id: str | None = None,
    ) -> tuple[StoredUnresolvedReference, ...]:
        params: list[object] = [tenant_id, project_id]
        filter_sql = ""
        if source_symbol_id is not None:
            filter_sql = " AND source_symbol_id = ?"
            params.append(source_symbol_id)
        rows = self.connection.execute(
            f"""
            SELECT {_UNRESOLVED_COLUMNS}, retry_state, retry_count, last_attempt_at
            FROM code_unresolved_refs
            WHERE tenant_id = ? AND project_id = ?{filter_sql}
            ORDER BY source_symbol_id, kind, name, confidence, reason
            """,
            params,
        ).fetchall()
        return tuple(_unresolved_from_row(row) for row in rows)
