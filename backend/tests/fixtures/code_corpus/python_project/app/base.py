"""Repository base classes (interfaces and inheritance)."""

from typing import Protocol


class Repository(Protocol):
    """Interface for repositories."""

    def save(self, payload: str) -> None:
        """Persist one payload."""


class BaseRepository(Repository):
    """Base repository with shared helpers."""

    def save(self, payload: str) -> None:
        """Store the payload."""
        self._write(payload)

    def _write(self, payload: str) -> None:
        """Write the payload."""
        return None


class AuditedRepository(BaseRepository):
    """Repository that records audit entries."""

    def record(self, payload: str) -> None:
        """Record the payload through the base repository."""
        self._write(payload)
