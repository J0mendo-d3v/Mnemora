"""Typed domain errors for the advisor context (S7, S9)."""


class AdvisorDomainError(Exception):
    """Base class for advisor domain errors."""


class AdvisorValidationError(ValueError, AdvisorDomainError):
    """Raised when advisor input violates a domain invariant."""


class AdvisorNotFoundError(AdvisorDomainError):
    """Raised when a referenced verdict does not exist in the requested scope."""


class InvalidVerdictTransitionError(AdvisorDomainError):
    """Raised when a verdict status cannot move to the requested outcome."""


class ProfileChangedError(AdvisorDomainError):
    """Raised when the profile changed between the read and the write phase."""
