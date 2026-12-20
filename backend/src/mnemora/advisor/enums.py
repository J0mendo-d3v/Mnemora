"""Enumerations for the advisor context (S6, S7; D5, D6)."""

from enum import StrEnum


class Confidence(StrEnum):
    """Advisor confidence levels; VERIFIED is impossible for the Advisor (D5)."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class InterventionLevel(StrEnum):
    """Intervention levels named by S7; BLOCK is only ever recommended (D5)."""

    OBSERVATION = "OBSERVATION"
    OBJECTION = "OBJECTION"
    BLOCK = "BLOCK"
    ESCALATION = "ESCALATION"


class Impact(StrEnum):
    """Decision impact classes; high-impact classes force escalation (S7, D5)."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    IRREVERSIBLE = "IRREVERSIBLE"
    LEGAL = "LEGAL"
    PRIVACY = "PRIVACY"
    SECURITY = "SECURITY"


class VerdictStatus(StrEnum):
    """Verdict lifecycle states (D6)."""

    PROPOSED = "PROPOSED"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    SUPERSEDED = "SUPERSEDED"


class DecisionOutcome(StrEnum):
    """Human decision outcomes on a proposed verdict (D6)."""

    ACCEPT = "ACCEPT"
    REJECT = "REJECT"


class AuthorityRequired(StrEnum):
    """Who must decide; always USER in assisted mode (S7, D5)."""

    USER = "USER"


class VerdictEvidenceKind(StrEnum):
    """Evidence reference kinds persisted for a verdict (D6)."""

    MEMORY = "MEMORY"
    MEMORY_VERSION = "MEMORY_VERSION"
    CODE_SYMBOL = "CODE_SYMBOL"
    EVENT = "EVENT"


class EvidenceStance(StrEnum):
    """Whether evidence supports, opposes or contextualises an alternative."""

    SUPPORTS = "SUPPORTS"
    OPPOSES = "OPPOSES"
    CONTEXT = "CONTEXT"
