"""Opaque write capability for the memory context (spec 7.3, R-B7).

Only the Curator path may import `issue_memory_write_capability`. Memory write
ports and SQLite write repositories require this capability at runtime and
raise `MemoryWriteNotAuthorized` when it is absent or forged.
"""

from mnemora.memory.errors import MemoryWriteNotAuthorized

_TOKEN = object()


class MemoryWriteCapability:
    """Opaque capability granting memory content and state writes."""

    __slots__ = ("_token",)

    _token: object

    def __init__(self, token: object = None) -> None:
        if token is not _TOKEN:
            raise MemoryWriteNotAuthorized(
                "memory write capability can only be issued to the Curator"
            )
        self._token = token

    def __repr__(self) -> str:
        return "MemoryWriteCapability()"


def issue_memory_write_capability() -> MemoryWriteCapability:
    """Return a fresh capability; only the Curator module imports this."""
    return MemoryWriteCapability(_TOKEN)


def require_memory_write_capability(capability: object) -> MemoryWriteCapability:
    """Return the capability or raise `MemoryWriteNotAuthorized` without leaking data."""
    if not isinstance(capability, MemoryWriteCapability):
        raise MemoryWriteNotAuthorized("memory writes require a Curator write capability")
    return capability


__all__ = [
    "MemoryWriteCapability",
    "issue_memory_write_capability",
    "require_memory_write_capability",
]
