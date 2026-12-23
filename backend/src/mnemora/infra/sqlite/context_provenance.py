"""SQLite provenance reader for selected context memories (S4; D3)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import ClassVar

from mnemora.context_engine.ports import EvidenceRecord, MemoryProvenance
from mnemora.infra.sqlite.error_translation import translate_storage_errors
from mnemora.infra.sqlite.repository import Repository

_CHUNK_SIZE = 400


def _placeholders(count: int) -> str:
    return ", ".join("?" for _ in range(count))


class SqliteMemoryProvenanceReader(Repository):
    """Reads sources, evidence rows and the latest event id of memories."""

    tables: ClassVar[tuple[str, ...]] = (
        "memory_sources",
        "memory_evidence",
        "memory_events",
    )

    def provenance_for(
        self, memory_ids: Sequence[str], *, tenant_id: str, project_id: str
    ) -> dict[str, MemoryProvenance]:
        unique_ids = sorted(set(memory_ids))
        if not unique_ids:
            return {}
        sources: dict[str, list[str]] = {memory_id: [] for memory_id in unique_ids}
        origins: dict[str, list[str]] = {memory_id: [] for memory_id in unique_ids}
        evidence: dict[str, list[EvidenceRecord]] = {memory_id: [] for memory_id in unique_ids}
        events: dict[str, str] = {}
        with translate_storage_errors():
            for offset in range(0, len(unique_ids), _CHUNK_SIZE):
                chunk = unique_ids[offset : offset + _CHUNK_SIZE]
                placeholders = _placeholders(len(chunk))
                for row in self.connection.execute(
                    f"""
                    SELECT id, memory_id, session_id FROM memory_sources
                    WHERE tenant_id = ? AND project_id IN (?, '*')
                      AND memory_id IN ({placeholders})
                    ORDER BY memory_id, id
                    """,
                    (tenant_id, project_id, *chunk),
                ).fetchall():
                    memory_id = str(row["memory_id"])
                    source_id = str(row["id"])
                    sources[memory_id].append(source_id)
                    session_id = row["session_id"]
                    origin_key = (
                        f"session:{session_id}" if session_id is not None else f"source:{source_id}"
                    )
                    if origin_key not in origins[memory_id]:
                        origins[memory_id].append(origin_key)
                for row in self.connection.execute(
                    f"""
                    SELECT id, memory_id, evidence_type, reference FROM memory_evidence
                    WHERE tenant_id = ? AND project_id IN (?, '*')
                      AND memory_id IN ({placeholders})
                    ORDER BY memory_id, id
                    """,
                    (tenant_id, project_id, *chunk),
                ).fetchall():
                    evidence[str(row["memory_id"])].append(
                        EvidenceRecord(
                            evidence_id=str(row["id"]),
                            evidence_type=str(row["evidence_type"]),
                            reference=str(row["reference"]),
                        )
                    )
                for row in self.connection.execute(
                    f"""
                    SELECT memory_id, id FROM memory_events
                    WHERE tenant_id = ? AND project_id IN (?, '*')
                      AND memory_id IN ({placeholders})
                    ORDER BY memory_id, created_at DESC, id DESC
                    """,
                    (tenant_id, project_id, *chunk),
                ).fetchall():
                    events.setdefault(str(row["memory_id"]), str(row["id"]))
        return {
            memory_id: MemoryProvenance(
                memory_id=memory_id,
                source_ids=tuple(sources[memory_id]),
                origin_keys=tuple(origins[memory_id]),
                evidence=tuple(evidence[memory_id]),
                event_id=events.get(memory_id),
            )
            for memory_id in unique_ids
        }


__all__ = ["SqliteMemoryProvenanceReader"]
