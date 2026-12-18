"""Retrieval port implemented by storage adapters (hexagonal boundary)."""

from typing import Protocol

from mnemora.retrieval.models import MemorySearchResult, RetrievedMemory, SearchQuery


class MemoryRetrievalPort(Protocol):
    """Read-only search and hydration boundary for memory retrieval."""

    def search(self, query: SearchQuery) -> list[MemorySearchResult]: ...

    def get_by_id(self, memory_id: str) -> RetrievedMemory | None: ...
