"""Web console default bind tests (S4, A3)."""

from __future__ import annotations

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _scripts() -> dict[str, str]:
    package = json.loads((REPO_ROOT / "apps" / "web" / "package.json").read_text(encoding="utf-8"))
    return dict(package["scripts"])


def test_web_dev_and_start_bind_loopback() -> None:
    scripts = _scripts()

    assert scripts["dev"].split() == ["next", "dev", "-H", "127.0.0.1"]
    assert scripts["start"].split() == ["next", "start", "-H", "127.0.0.1"]
