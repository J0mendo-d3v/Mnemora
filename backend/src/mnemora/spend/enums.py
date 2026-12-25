"""Closed set of spend sources recorded by the spending ledger (W1, S2)."""

from enum import StrEnum


class SpendSource(StrEnum):
    """Origin of a token spend caused by Mnemora (S2, S11)."""

    INJECTION = "injection"
    TOOL_RESULT = "tool_result"
    CURATOR_MODEL = "curator_model"
    CONSULTANT = "consultant"


__all__ = ["SpendSource"]
