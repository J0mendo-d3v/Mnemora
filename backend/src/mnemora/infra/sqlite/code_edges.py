"""SQLite repository for definitive code edges (`code_edges`, S6, S7, S8)."""

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar

from mnemora.code_intel.kinds import (
    EdgeKind,
    ResolutionConfidence,
    ResolutionStrategy,
)
from mnemora.code_intel.resolution import ResolvedEdge
from mnemora.infra.sqlite.repository import Repository

_EDGE_COLUMNS = (
    "tenant_id, project_id, source_symbol_id, target_symbol_id, edge_kind, "
    "confidence, evidence_source, ref_start_line, ref_start_column, "
    "ref_end_line, ref_end_column, strategy"
)

_EDGE_CONFLICT_COLUMNS = (
    "source_symbol_id, target_symbol_id, edge_kind, ref_start_line, "
    "ref_start_column, ref_end_line, ref_end_column"
)


@dataclass(frozen=True, slots=True)
class StoredCodeEdge:
    """A persisted definitive edge between two symbols."""

    tenant_id: str
    project_id: str
    source_symbol_id: str
    target_symbol_id: str
    edge_kind: EdgeKind
    confidence: ResolutionConfidence
    evidence_source: str
    ref_start_line: int
    ref_start_column: int
    ref_end_line: int
    ref_end_column: int
    strategy: ResolutionStrategy


def _edge_from_row(row: sqlite3.Row) -> StoredCodeEdge:
    return StoredCodeEdge(
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        source_symbol_id=str(row["source_symbol_id"]),
        target_symbol_id=str(row["target_symbol_id"]),
        edge_kind=EdgeKind(str(row["edge_kind"])),
        confidence=ResolutionConfidence(str(row["confidence"])),
        evidence_source=str(row["evidence_source"]),
        ref_start_line=int(row["ref_start_line"]),
        ref_start_column=int(row["ref_start_column"]),
        ref_end_line=int(row["ref_end_line"]),
        ref_end_column=int(row["ref_end_column"]),
        strategy=ResolutionStrategy(str(row["strategy"])),
    )


class SqliteCodeEdgeRepository(Repository):
    """Writes and queries `code_edges` rows with deterministic ordering."""

    tables: ClassVar[tuple[str, ...]] = ("code_edges",)

    def add_many(
        self,
        tenant_id: str,
        project_id: str,
        edges: Sequence[ResolvedEdge],
    ) -> int:
        inserted = 0
        for edge in edges:
            cursor = self.connection.execute(
                f"""
                INSERT INTO code_edges ({_EDGE_COLUMNS})
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT ({_EDGE_CONFLICT_COLUMNS}) DO NOTHING
                """,
                (
                    tenant_id,
                    project_id,
                    edge.source_symbol_id,
                    edge.target_symbol_id,
                    edge.edge_kind.value,
                    edge.confidence.value,
                    edge.evidence,
                    edge.reference_span.start_line,
                    edge.reference_span.start_column,
                    edge.reference_span.end_line,
                    edge.reference_span.end_column,
                    edge.strategy.value,
                ),
            )
            inserted += max(cursor.rowcount, 0)
        return inserted

    def list_outgoing(
        self, symbol_id: str, *, tenant_id: str, project_id: str
    ) -> tuple[StoredCodeEdge, ...]:
        rows = self.connection.execute(
            f"""
            SELECT {_EDGE_COLUMNS} FROM code_edges
            WHERE tenant_id = ? AND project_id = ? AND source_symbol_id = ?
            ORDER BY target_symbol_id, edge_kind, ref_start_line, ref_start_column,
                     ref_end_line, ref_end_column
            """,
            (tenant_id, project_id, symbol_id),
        ).fetchall()
        return tuple(_edge_from_row(row) for row in rows)

    def list_incoming(
        self, symbol_id: str, *, tenant_id: str, project_id: str
    ) -> tuple[StoredCodeEdge, ...]:
        rows = self.connection.execute(
            f"""
            SELECT {_EDGE_COLUMNS} FROM code_edges
            WHERE tenant_id = ? AND project_id = ? AND target_symbol_id = ?
            ORDER BY source_symbol_id, edge_kind, ref_start_line, ref_start_column,
                     ref_end_line, ref_end_column
            """,
            (tenant_id, project_id, symbol_id),
        ).fetchall()
        return tuple(_edge_from_row(row) for row in rows)
