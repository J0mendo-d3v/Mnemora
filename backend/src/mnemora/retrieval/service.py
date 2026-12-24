"""Retrieval service enforcing query policy over a storage port (S1, S7, D7)."""

import re

from mnemora.memory.enums import MemoryState
from mnemora.retrieval.models import (
    MemoryHistoryEntry,
    MemorySearchResult,
    RetrievedMemory,
    SearchQuery,
    SessionIndex,
)
from mnemora.retrieval.ports import MemoryRetrievalPort
from mnemora.retrieval.session_index import build_session_index

_SESSION_INDEX_REF = re.compile(r"^([a-z])([0-9a-f-]{6,})$")


class RetrievalService:
    """Searches memories and hydrates them through the retrieval port."""

    def __init__(self, port: MemoryRetrievalPort, *, session_index_enabled: bool = False) -> None:
        self._port = port
        self._session_index_enabled = session_index_enabled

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
        resolved_global_ref = False
        if (
            retrieved is None
            and self._session_index_enabled
            and tenant_id is not None
            and project_id is not None
        ):
            match = _SESSION_INDEX_REF.fullmatch(memory_id)
            if match is not None:
                kind_initial, prefix = match.groups()
                resolved_id = self._port.resolve_session_index_ref(
                    tenant_id=tenant_id,
                    project_id=project_id,
                    kind_initial=kind_initial,
                    prefix=prefix,
                )
                if resolved_id is not None:
                    retrieved = self._port.get_by_id(resolved_id)
                    resolved_global_ref = retrieved is not None and retrieved.item.project_id == "*"
        if retrieved is None:
            return None
        if tenant_id is not None and retrieved.item.tenant_id != tenant_id:
            return None
        if (
            project_id is not None
            and retrieved.item.project_id != project_id
            and not resolved_global_ref
        ):
            return None
        return retrieved

    def history_by_topic_key(
        self, *, tenant_id: str, project_id: str, topic_key: str
    ) -> list[MemoryHistoryEntry]:
        return self._port.history_by_topic_key(
            tenant_id=tenant_id,
            project_id=project_id,
            topic_key=topic_key,
        )

    def session_index(self, *, tenant_id: str, project_id: str) -> SessionIndex:
        source = self._port.session_index(tenant_id=tenant_id, project_id=project_id)
        return build_session_index(
            tenant_id=tenant_id,
            project_id=project_id,
            source=source,
        )
