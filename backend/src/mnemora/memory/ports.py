"""Repository ports for the memory context (hexagonal boundary)."""

from typing import Protocol

from mnemora.memory.entities import (
    MemoryEvent,
    MemoryEvidence,
    MemoryItem,
    MemorySource,
    MemoryVersion,
)
from mnemora.memory.enums import MemoryType


class MemoryItemRepository(Protocol):
    """Persistence port for memory items."""

    def add(self, item: MemoryItem) -> None: ...

    def get(self, memory_id: str) -> MemoryItem | None: ...

    def find_by_content_hash(
        self,
        *,
        tenant_id: str,
        project_id: str,
        memory_type: MemoryType,
        content_hash: str,
    ) -> MemoryItem | None: ...

    def update(self, item: MemoryItem) -> None: ...


class MemoryVersionRepository(Protocol):
    """Persistence port for memory versions."""

    def add(self, version: MemoryVersion) -> None: ...

    def get(self, version_id: str) -> MemoryVersion | None: ...

    def list_for_memory(self, memory_id: str) -> list[MemoryVersion]: ...


class MemorySourceRepository(Protocol):
    """Persistence port for memory sources."""

    def add(self, source: MemorySource) -> None: ...

    def list_for_memory(self, memory_id: str) -> list[MemorySource]: ...


class MemoryEvidenceRepository(Protocol):
    """Persistence port for memory evidence."""

    def add(self, evidence: MemoryEvidence) -> None: ...

    def list_for_memory(self, memory_id: str) -> list[MemoryEvidence]: ...


class MemoryEventRepository(Protocol):
    """Append-only persistence port for memory events."""

    def append(self, event: MemoryEvent) -> None: ...

    def list_for_memory(self, memory_id: str) -> list[MemoryEvent]: ...
