"""Typed errors for the proposals context."""


class ProposalError(Exception):
    """Base class for proposal domain errors."""


class ProposalValidationError(ProposalError):
    """Raised when a proposal draft or decision input is invalid."""


class ProposalNotFoundError(ProposalError):
    """Raised when a proposal does not exist in the requested scope."""


class ProposalConflictError(ProposalError):
    """Raised when a decision conflicts with an already recorded outcome."""


class ProposalStaleError(ProposalConflictError):
    """Raised when a referenced memory changed after the proposal was drafted."""

    def __init__(self, memory_id: str) -> None:
        self.memory_id = memory_id
        super().__init__(f"proposal is stale: memory {memory_id} changed")
