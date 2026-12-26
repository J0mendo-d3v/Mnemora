"""First-turn signal counts: pending proposals and changed anchored memories (W6, S7).

The first-turn signal is a read-only count pair computed only from approved
memory data and the code index. It carries no memory or proposal text, makes no
network call and calls no model.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class FirstTurnCounts:
    """Counts shown in the bounded first-turn signal line."""

    pending_proposals: int = 0
    changed_anchored_memories: int = 0

    def __post_init__(self) -> None:
        if self.pending_proposals < 0 or self.changed_anchored_memories < 0:
            raise ValueError("first-turn counts must not be negative")

    @property
    def is_zero(self) -> bool:
        """Report whether both counts are zero, so nothing is injected."""
        return self.pending_proposals == 0 and self.changed_anchored_memories == 0


class FirstTurnCountsPort(Protocol):
    """Read-only lookup of the first-turn counts for one tenant and project."""

    def read(self, *, tenant_id: str, project_id: str) -> FirstTurnCounts: ...


def total(counts: FirstTurnCounts) -> int:
    """Return the sum of the two counts."""
    return counts.pending_proposals + counts.changed_anchored_memories


__all__: Sequence[str] = (
    "FirstTurnCounts",
    "FirstTurnCountsPort",
    "total",
)
