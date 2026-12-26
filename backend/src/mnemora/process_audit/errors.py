"""Typed domain errors for the process auditor (S2, S19)."""


class ProcessAuditDomainError(Exception):
    """Base class for process auditor domain errors."""


class ProcessAuditValidationError(ProcessAuditDomainError):
    """Raised when process auditor input violates a domain invariant."""


class ProcessAuditLimitError(ProcessAuditValidationError):
    """Raised when process auditor input exceeds a documented bound."""


class IllegalTransitionError(ProcessAuditDomainError):
    """Raised when a finding lifecycle transition is not allowed (S19)."""


class ProcessAuditNotFoundError(ProcessAuditDomainError):
    """Raised when a scoped finding or pending item does not exist."""


class ProcessAuditConflictError(ProcessAuditDomainError):
    """Raised when an item is already in a state that forbids the action."""


__all__ = [
    "IllegalTransitionError",
    "ProcessAuditConflictError",
    "ProcessAuditDomainError",
    "ProcessAuditLimitError",
    "ProcessAuditNotFoundError",
    "ProcessAuditValidationError",
]
