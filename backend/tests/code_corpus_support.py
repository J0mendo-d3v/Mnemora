"""Helpers to materialize committed code-corpus fixtures in a temporary directory."""

import json
import os
import shutil
from pathlib import Path
from typing import Any

CORPUS_ROOT = Path(__file__).resolve().parent / "fixtures" / "code_corpus"
PROJECTS = ("python_project", "typescript_project")

SYNTHETIC_ENV = (
    "# Synthetic fixture created by tests: looks like a secret, contains no real credentials.\n"
    "API_TOKEN=fixture-not-a-real-token\n"
)
SYNTHETIC_AUTH_JSON = json.dumps(
    {
        "fixture": "synthetic secret-looking file, contains no real credentials",
        "token": "fixture-not-a-real-token",
    },
    indent=2,
)


def expected_manifest(project: str) -> dict[str, Any]:
    """Return the parsed `expected.json` manifest of a committed fixture project."""
    path = CORPUS_ROOT / project / "expected.json"
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def materialize_project(project: str, destination: Path) -> Path:
    """Copy a fixture project into `destination` and add the non-committed S14 items.

    The committed corpus never contains real secrets or outbound symlinks. This
    builder adds a secret-looking `.env`, `secrets/auth.json` and a symlink that
    resolves outside the project root inside a temporary destination.
    """
    source = CORPUS_ROOT / project
    target = destination / project
    shutil.copytree(source, target, symlinks=True)
    (target / ".env").write_text(SYNTHETIC_ENV, encoding="utf-8")
    (target / "secrets").mkdir(exist_ok=True)
    (target / "secrets" / "auth.json").write_text(SYNTHETIC_AUTH_JSON, encoding="utf-8")
    outside = destination / f"{project}_outside.py"
    outside.write_text("# outside the authorized project root\n", encoding="utf-8")
    os.symlink(outside, target / "outside-link.py")
    return target
