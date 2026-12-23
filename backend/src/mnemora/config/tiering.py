"""Per-project configuration for automatic Tier 2 proposal approval (S16).

Automatic approval is disabled by default. A project is enabled only when its
`(tenant_id, project_id)` pair is present in `enabled_projects`. The veto-window
length belongs to the undo and digest work and is not configured here yet.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class Tier2AutoApplyConfig:
    """Per-project switch for Tier 2 auto-apply; empty means disabled."""

    enabled_projects: frozenset[tuple[str, str]] = frozenset()

    @classmethod
    def from_pairs(cls, pairs: Iterable[tuple[str, str]]) -> Tier2AutoApplyConfig:
        """Build a config from `(tenant_id, project_id)` pairs."""
        return cls(
            enabled_projects=frozenset(
                (str(tenant_id), str(project_id))
                for tenant_id, project_id in pairs
                if str(tenant_id) and str(project_id)
            )
        )

    def enabled_for(self, tenant_id: str, project_id: str) -> bool:
        """Return True only when the exact tenant/project pair is enabled."""
        return (tenant_id, project_id) in self.enabled_projects
