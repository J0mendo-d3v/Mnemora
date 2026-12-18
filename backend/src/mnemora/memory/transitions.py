"""Memory state transition table (spec 7.2, decision D5).

`DELETED` is terminal and non-recoverable. `DEPRECATED` only moves to
`DELETED` so a retired memory cannot be re-promoted by accident.
"""

from collections.abc import Mapping

from mnemora.memory.enums import MemoryState
from mnemora.memory.errors import InvalidMemoryTransitionError

ALLOWED_TRANSITIONS: Mapping[MemoryState, frozenset[MemoryState]] = {
    MemoryState.CANDIDATE: frozenset(
        {
            MemoryState.ACTIVE,
            MemoryState.UNCERTAIN,
            MemoryState.DEPRECATED,
            MemoryState.DELETED,
        }
    ),
    MemoryState.ACTIVE: frozenset(
        {MemoryState.UNCERTAIN, MemoryState.DEPRECATED, MemoryState.DELETED}
    ),
    MemoryState.UNCERTAIN: frozenset(
        {MemoryState.ACTIVE, MemoryState.DEPRECATED, MemoryState.DELETED}
    ),
    MemoryState.DEPRECATED: frozenset({MemoryState.DELETED}),
    MemoryState.DELETED: frozenset(),
}

EVENT_TYPES: Mapping[MemoryState, str] = {
    MemoryState.ACTIVE: "MEMORY_PROMOTED",
    MemoryState.UNCERTAIN: "MEMORY_MARKED_UNCERTAIN",
    MemoryState.DEPRECATED: "MEMORY_DEPRECATED",
    MemoryState.DELETED: "MEMORY_DELETED",
}


def ensure_transition(current: MemoryState, target: MemoryState) -> None:
    """Raise `InvalidMemoryTransitionError` when the transition is not allowed."""
    if target not in ALLOWED_TRANSITIONS[current]:
        raise InvalidMemoryTransitionError(
            f"cannot transition memory from {current.value} to {target.value}"
        )
