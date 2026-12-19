"""SQLite repository for retryable unresolved references (S7, S8, S9)."""

import json
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import ClassVar

from mnemora.code_intel.extraction import SourceSpan
from mnemora.code_intel.kinds import (
    ReferenceKind,
    ResolutionConfidence,
    ResolutionStrategy,
    UnresolvedReason,
)
from mnemora.code_intel.resolution import UnresolvedReference
from mnemora.infra.sqlite.repository import Repository

_UNRESOLVED_CONFLICT_COLUMNS = "source_symbol_id, kind, name, confidence, reason"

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

    tables: ClassVar[tuple[str, ...]] = (
        "code_unresolved_refs",
        "code_unresolved_candidates",
    )

    def _qualified_names(
        self,
        tenant_id: str,
        project_id: str,
        identifiers: Sequence[str],
    ) -> dict[str, str]:
        unique = sorted({item for item in identifiers if item})
        if not unique:
            return {}
        mapping: dict[str, str] = {}
        chunk_size = 400
        for offset in range(0, len(unique), chunk_size):
            chunk = unique[offset : offset + chunk_size]
            placeholders = ", ".join("?" for _ in chunk)
            rows = self.connection.execute(
                f"""
                SELECT id, qualified_name FROM code_symbols
                WHERE tenant_id = ? AND project_id = ?
                  AND id IN ({placeholders})
                """,
                (tenant_id, project_id, *chunk),
            ).fetchall()
            for row in rows:
                mapping[str(row["id"])] = str(row["qualified_name"])
        return mapping

    def add_many(
        self,
        tenant_id: str,
        project_id: str,
        references: Sequence[UnresolvedReference],
    ) -> int:
        candidate_names = self._qualified_names(
            tenant_id,
            project_id,
            [item for reference in references for item in reference.candidates],
        )
        inserted = 0
        for reference in references:
            cursor = self.connection.execute(
                f"""
                INSERT INTO code_unresolved_refs ({_UNRESOLVED_COLUMNS})
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT ({_UNRESOLVED_CONFLICT_COLUMNS}) DO NOTHING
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
            inserted_now = max(cursor.rowcount, 0)
            inserted += inserted_now
            if inserted_now == 0:
                continue
            if cursor.lastrowid is None:
                raise RuntimeError("inserted unresolved reference has no rowid")
            unresolved_ref_id = int(cursor.lastrowid)
            for candidate in reference.candidates:
                if reference.reason is UnresolvedReason.TARGET_REMOVED:
                    candidate_symbol_id: str | None = None
                    candidate_qualified_name = candidate
                else:
                    candidate_symbol_id = candidate
                    candidate_qualified_name = candidate_names.get(candidate, candidate)
                self.connection.execute(
                    """
                    INSERT INTO code_unresolved_candidates (
                        tenant_id, project_id, unresolved_ref_id,
                        candidate_symbol_id, candidate_qualified_name
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        tenant_id,
                        project_id,
                        unresolved_ref_id,
                        candidate_symbol_id,
                        candidate_qualified_name,
                    ),
                )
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


def convert_removed_target_references(
    connection: sqlite3.Connection,
    *,
    tenant_id: str,
    project_id: str,
    removed_symbols: Mapping[str, str],
    owned_symbol_ids: set[str],
) -> int:
    """Turn incoming edges to removed symbols into pending unresolved references.

    Called by file replacement and deletion right before the removed symbols
    are deleted, so edges owned by OTHER files that pointed at a symbol which no
    longer exists are not lost to the ON DELETE CASCADE. Each converted row is
    owned by the caller symbol, carries reason `target_removed`, keeps retry
    state `PENDING` and the old target qualified name as its candidate.
    """
    if not removed_symbols:
        return 0
    placeholders = ", ".join("?" for _ in removed_symbols)
    rows = connection.execute(
        f"""
        SELECT
            source_symbol_id, target_symbol_id, edge_kind, evidence_source,
            strategy, ref_start_line, ref_start_column, ref_end_line,
            ref_end_column
        FROM code_edges
        WHERE tenant_id = ? AND project_id = ?
          AND target_symbol_id IN ({placeholders})
        ORDER BY source_symbol_id, edge_kind, target_symbol_id,
                 ref_start_line, ref_start_column, ref_end_line, ref_end_column
        """,
        (tenant_id, project_id, *removed_symbols.keys()),
    ).fetchall()
    references: list[UnresolvedReference] = []
    for row in rows:
        source_symbol_id = str(row["source_symbol_id"])
        if source_symbol_id in owned_symbol_ids:
            # Edges owned by the file being changed are replaced with its new
            # derived rows, never converted.
            continue
        try:
            reference_kind = ReferenceKind(str(row["edge_kind"]))
        except ValueError:
            # `CONTAINS` has no unresolved-ref counterpart; the cascade drop is
            # the correct outcome for this structural edge kind.
            continue
        target_symbol_id = str(row["target_symbol_id"])
        qualified_name = removed_symbols[target_symbol_id]
        references.append(
            UnresolvedReference(
                reference_kind=reference_kind,
                source_symbol_id=source_symbol_id,
                target=qualified_name,
                confidence=ResolutionConfidence.UNRESOLVED,
                reason=UnresolvedReason.TARGET_REMOVED,
                strategy=ResolutionStrategy(str(row["strategy"])),
                evidence=str(row["evidence_source"]),
                reference_span=SourceSpan(
                    start_line=int(row["ref_start_line"]),
                    start_column=int(row["ref_start_column"]),
                    end_line=int(row["ref_end_line"]),
                    end_column=int(row["ref_end_column"]),
                ),
                candidates=(qualified_name,),
            )
        )
    if not references:
        return 0
    return SqliteCodeUnresolvedRefRepository(connection).add_many(tenant_id, project_id, references)
