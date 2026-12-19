"""Isolated workspace, deterministic clock and external-model refusal guard."""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

DEFAULT_SEED = 20260203
_TRUTHY_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSEY_VALUES = frozenset({"", "0", "false", "no", "off", "none", "disabled"})
_ENDPOINT_SUFFIXES = ("_URL", "_ENDPOINT", "_PROVIDER")


class ExternalModelRefusedError(RuntimeError):
    """Raised when an external-model setting is enabled for the harness."""


def _enabled_setting(key: str, value: str) -> bool:
    upper = key.upper()
    if not upper.startswith("MNEMORA_"):
        return False
    if "EXTERNAL" not in upper or "MODEL" not in upper:
        return False
    if upper.endswith(_ENDPOINT_SUFFIXES):
        return value.strip().lower() not in _FALSEY_VALUES
    return value.strip().lower() in _TRUTHY_VALUES


def enabled_external_model_settings(environ: Mapping[str, str] | None = None) -> list[str]:
    """Return sorted names of enabled MNEMORA_* external-model settings."""
    source = os.environ if environ is None else environ
    return sorted(key for key, value in source.items() if _enabled_setting(key, str(value)))


def ensure_no_external_models(environ: Mapping[str, str] | None = None) -> None:
    """Refuse to run when any external-model setting is enabled."""
    enabled = enabled_external_model_settings(environ)
    if enabled:
        raise ExternalModelRefusedError(
            "refusing to run evaluation with external-model settings enabled: " + ", ".join(enabled)
        )


@dataclass(frozen=True, slots=True)
class Workspace:
    """Owned temporary directory and database path used by one evaluation run."""

    root: Path
    database_path: Path

    def path(self, name: str) -> Path:
        """Return a child path inside this isolated workspace."""
        return self.root / name


@contextmanager
def isolated_workspace(*, base_dir: Path | None = None) -> Iterator[Workspace]:
    """Create an owned mkdtemp workspace and remove only that directory afterwards."""
    parent = None if base_dir is None else str(base_dir)
    root = Path(tempfile.mkdtemp(prefix="mnemora-evaluation-", dir=parent))
    workspace = Workspace(root=root, database_path=root / "mnemora.db")
    try:
        yield workspace
    finally:
        if root.exists() and root.is_dir() and not root.is_symlink():
            shutil.rmtree(root)


class FixedClock:
    """Injected deterministic UTC clock that advances by a fixed step per call."""

    def __init__(
        self,
        start: datetime | None = None,
        *,
        step: timedelta = timedelta(milliseconds=1),
    ) -> None:
        self._current = start if start is not None else datetime(2026, 2, 3, 12, 0, tzinfo=UTC)
        self._step = step

    def now(self) -> datetime:
        """Return the current fixed UTC timestamp and advance deterministically."""
        value = self._current
        self._current = value + self._step
        return value


def resolve_output_dir(out: Path | None, environ: Mapping[str, str] | None = None) -> Path:
    """Resolve explicit --out, else MNEMORA_EVALUATION_DIR or <data dir>/evaluation."""
    if out is not None:
        return out
    source = os.environ if environ is None else environ
    configured = source.get("MNEMORA_EVALUATION_DIR", "").strip()
    if configured:
        return Path(configured)
    database = source.get("MNEMORA_DATABASE_PATH", "").strip()
    if database:
        return Path(database).parent / "evaluation"
    return Path.home() / ".local" / "share" / "mnemora" / "evaluation"
