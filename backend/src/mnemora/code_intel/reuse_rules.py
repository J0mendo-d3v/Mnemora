"""Reuse-rule views and shared markers for code guide and context output (S5).

Reuse rules are memories of kind `convention` anchored to an entry file and an
optional symbol. This module holds the read-only view the code guide carries
and the exact marker strings shared with the context rendering; the staleness
of an anchored file is computed by the same hash comparison the existing
anchor mechanism uses.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from mnemora.code_intel.registration import RegisteredProject

REUSE_RULE_STALE_MARKER = "revisar: el código cambió"
REUSE_RULE_SYMBOL_MISSING_MARKER = "symbol_missing"
MAX_GUIDE_REUSE_RULES = 5


@dataclass(frozen=True, slots=True)
class CodeReuseRule:
    """One active reuse-rule memory anchored to a segmented code location."""

    memory_id: str
    text: str
    relative_path: str
    qualified_name: str
    stale: bool = False
    symbol_missing: bool = False


class ReuseRuleReadPort(Protocol):
    """Read-only lookup of active reuse rules anchored to given files."""

    def list_reuse_rules(
        self,
        project: RegisteredProject,
        *,
        file_paths: Sequence[str],
    ) -> tuple[CodeReuseRule, ...]: ...


__all__ = [
    "MAX_GUIDE_REUSE_RULES",
    "REUSE_RULE_STALE_MARKER",
    "REUSE_RULE_SYMBOL_MISSING_MARKER",
    "CodeReuseRule",
    "ReuseRuleReadPort",
]
