"""Retrieval service enforcing query policy over a storage port (S1, S7, D7)."""

from mnemora.memory.enums import MemoryState
from mnemora.retrieval.models import MemorySearchResult, RetrievedMemory, SearchQuery
from mnemora.retrieval.ports import MemoryRetrievalPort


class RetrievalService:
    """Searches memories and hydrates them through the retrieval port."""

    def __init__(self, port: MemoryRetrievalPort) -> None:
        self._port = port

    def search(self, query: SearchQuery) -> list[MemorySearchResult]:
        states = tuple(state for state in query.states if state is not MemoryState.DELETED)
        if not states:
            return []
        effective = query if states == query.states else query.model_copy(update={"states": states})
        return self._port.search(effective)

    def get_by_id(
        self,
        memory_id: str,
        *,
        tenant_id: str | None = None,
        project_id: str | None = None,
    ) -> RetrievedMemory | None:
        retrieved = self._port.get_by_id(memory_id)
        if retrieved is None:
            return None
        if tenant_id is not None and retrieved.item.tenant_id != tenant_id:
            return None
        if project_id is not None and retrieved.item.project_id != project_id:
            return None
        return retrieved
