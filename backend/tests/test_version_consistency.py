"""MVP version consistency across manifests, contracts and the CLI."""

from __future__ import annotations

import io
import json
import tomllib
from pathlib import Path

import mnemora
from mnemora import cli

REPO_ROOT = Path(__file__).resolve().parents[2]


def _json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def test_mvp_version_is_consistent_across_manifests_contracts_and_cli() -> None:
    pyproject_text = (REPO_ROOT / "backend" / "pyproject.toml").read_text(encoding="utf-8")
    pyproject = tomllib.loads(pyproject_text)
    version = pyproject["project"]["version"]
    assert version == "0.2.0"
    assert mnemora.__version__ == version

    for relative in (
        "package.json",
        "apps/web/package.json",
        "integrations/pi-adapter/package.json",
    ):
        payload = _json(REPO_ROOT / relative)
        assert isinstance(payload, dict)
        assert payload["version"] == version

    openapi = _json(REPO_ROOT / "contracts" / "openapi.json")
    assert isinstance(openapi, dict)
    assert openapi["info"]["version"] == version

    out, err = io.StringIO(), io.StringIO()
    code = cli.main(["--version"], stdout=out, stderr=err)
    assert code == 0
    assert out.getvalue() == f"mnemora {version}\n"
    assert err.getvalue() == ""
