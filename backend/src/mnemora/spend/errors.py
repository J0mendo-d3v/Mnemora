"""Typed domain errors for the spending ledger (W1, S2)."""


class SpendDomainError(Exception):
    """Base class for spending ledger domain errors."""


class SpendValidationError(SpendDomainError):
    """Raised when ledger input violates a domain invariant."""


class SpendLimitError(SpendValidationError):
    """Raised when ledger input exceeds a documented size or count limit."""
