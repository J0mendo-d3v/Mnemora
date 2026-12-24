"""Per-project configuration for automatic Tier 2 proposal approval (S16).

Automatic approval is disabled by default. A project is enabled only when its
`(tenant_id, project_id)` pair is present in `enabled_projects`. An
auto-applied proposal can be undone inside its veto window, whose length is
per project: `veto_window` is the documented default (24 hours) and
`veto_windows` overrides individual tenant/project pairs. Every window must be
between one minute and thirty days.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from types import MappingProxyType

DEFAULT_VETO_WINDOW = timedelta(hours=24)
MIN_VETO_WINDOW = timedelta(minutes=1)
MAX_VETO_WINDOW = timedelta(days=30)
DEFAULT_TIER2_DIGEST_LIMIT = 20
MAX_TIER2_DIGEST_LIMIT = 100
TIER2_DIGEST_RECENT_PAST = timedelta(days=7)


def _validated_window(value: timedelta, *, field_name: str) -> timedelta:
    if not isinstance(value, timedelta):
        raise TypeError(f"{field_name} must be a timedelta")
    if value < MIN_VETO_WINDOW or value > MAX_VETO_WINDOW:
        raise ValueError(f"{field_name} must be between {MIN_VETO_WINDOW} and {MAX_VETO_WINDOW}")
    return value


@dataclass(frozen=True)
class Tier2AutoApplyConfig:
    """Per-project switch and veto window for Tier 2 auto-apply."""

    enabled_projects: frozenset[tuple[str, str]] = frozenset()
    veto_window: timedelta = DEFAULT_VETO_WINDOW
    veto_windows: Mapping[tuple[str, str], timedelta] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _validated_window(self.veto_window, field_name="veto_window")
        overrides: dict[tuple[str, str], timedelta] = {}
        for key, window in self.veto_windows.items():
            if not isinstance(key, tuple) or len(key) != 2:
                raise ValueError("veto_windows keys must be (tenant_id, project_id) pairs")
            tenant_id, project_id = key
            if (
                not isinstance(tenant_id, str)
                or not isinstance(project_id, str)
                or not tenant_id
                or not project_id
            ):
                raise ValueError("veto_windows keys must be non-empty tenant and project ids")
            overrides[(tenant_id, project_id)] = _validated_window(window, field_name="veto_window")
        object.__setattr__(self, "veto_windows", MappingProxyType(overrides))

    @classmethod
    def from_pairs(
        cls,
        pairs: Iterable[tuple[str, str]],
        *,
        veto_window: timedelta = DEFAULT_VETO_WINDOW,
        veto_windows: Mapping[tuple[str, str], timedelta] | None = None,
    ) -> Tier2AutoApplyConfig:
        """Build a config from `(tenant_id, project_id)` pairs."""
        return cls(
            enabled_projects=frozenset(
                (str(tenant_id), str(project_id))
                for tenant_id, project_id in pairs
                if str(tenant_id) and str(project_id)
            ),
            veto_window=veto_window,
            veto_windows={} if veto_windows is None else dict(veto_windows),
        )

    def enabled_for(self, tenant_id: str, project_id: str) -> bool:
        """Return True only when the exact tenant/project pair is enabled."""
        return (tenant_id, project_id) in self.enabled_projects

    def veto_window_for(self, tenant_id: str, project_id: str) -> timedelta:
        """Return the veto window length for one tenant/project pair."""
        return self.veto_windows.get((tenant_id, project_id), self.veto_window)


@dataclass(frozen=True)
class Tier2ProjectConfig:
    """Persisted per-project switch and veto window for Tier 2 auto-apply."""

    tenant_id: str
    project_id: str
    enabled: bool = False
    veto_window: timedelta = DEFAULT_VETO_WINDOW
    updated_at: datetime | None = None
    updated_by: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.tenant_id, str) or not self.tenant_id.strip():
            raise ValueError("tenant_id is required")
        if not isinstance(self.project_id, str) or not self.project_id.strip():
            raise ValueError("project_id is required")
        if not isinstance(self.enabled, bool):
            raise TypeError("enabled must be a boolean")
        window = _validated_window(self.veto_window, field_name="veto_window")
        if window.total_seconds() != int(window.total_seconds()):
            raise ValueError("veto_window must be a whole number of seconds")
        if self.updated_by is not None and (
            not isinstance(self.updated_by, str) or not self.updated_by.strip()
        ):
            raise ValueError("updated_by must be a non-empty string when present")
