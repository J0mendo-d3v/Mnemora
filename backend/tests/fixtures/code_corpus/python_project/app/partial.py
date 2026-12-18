"""Partially valid module: one function survives a parse error (S14)."""


def healthy() -> int:
    """Return one."""
    return 1


def damaged(:
    return 2
