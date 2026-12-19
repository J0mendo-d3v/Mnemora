"""Enumerations for context package items and sections (S4, D3)."""

from enum import StrEnum


class ContextItemKind(StrEnum):
    """Sections of a ContextPackage (S4)."""

    CONSTRAINT = "CONSTRAINT"
    MEMORY = "MEMORY"
    EVIDENCE = "EVIDENCE"
    CODE_SYMBOL = "CODE_SYMBOL"
    DECISION = "DECISION"
    UNCERTAIN_FACT = "UNCERTAIN_FACT"
