"""Retrieval port implemented by storage adapters (hexagonal boundary)."""

from typing import Protocol

from mnemora.retrieval.models import (
    MemoryHistoryEntry,
    MemorySearchResult,
    RetrievedMemory,
    SearchQuery,
    SessionIndexSource,
)


class MemoryRetrievalPort(Protocol):
    """Read-only search and hydration boundary for memory retrieval."""

    def search(self, query: SearchQuery) -> list[MemorySearchResult]: ...

    def get_by_id(self, memory_id: str) -> RetrievedMemory | None: ...

    def resolve_session_index_ref(
        self,
        *,
        tenant_id: str,
        project_id: str,
        kind_initial: str,
        prefix: str,
    ) -> str | None: ...

    def history_by_topic_key(
        self, *, tenant_id: str, project_id: str, topic_key: str
    ) -> list[MemoryHistoryEntry]: ...

    def session_index(self, *, tenant_id: str, project_id: str) -> SessionIndexSource: ...
