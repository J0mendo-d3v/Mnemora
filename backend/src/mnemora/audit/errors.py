"""Typed domain errors for the audit context (S9)."""


class AuditDomainError(Exception):
    """Base class for audit domain errors."""


class AuditValidationError(ValueError, AuditDomainError):
    """Raised when an audit event cannot be serialised for persistence."""
