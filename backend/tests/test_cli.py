"""Tests for the `mnemora` console CLI (S15)."""

from __future__ import annotations

import contextlib
import http.server
import io
import json
import os
import socket
import threading
from collections.abc import Iterator, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import mnemora
from mnemora import cli

DEFAULT_SOURCE = "git:github.com/J0mendo-d3v/Mnemora"
CUSTOM_SOURCE = "git:gitlab.com/Acme/Mnemora-Fork"


def _streams() -> tuple[io.StringIO, io.StringIO]:
    return io.StringIO(), io.StringIO()


def _write_settings(path: Path, payload: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _no_which(name: str) -> str | None:
    raise AssertionError(f"unexpected executable lookup: {name!r}")


def _no_run(argv: Sequence[str]) -> int:
    raise AssertionError(f"unexpected command execution: {list(argv)!r}")


def test_version_prints_package_metadata_version() -> None:
    out, err = _streams()

    code = cli.main(["version"], stdout=out, stderr=err)

    assert code == 0
    assert out.getvalue() == f"mnemora {mnemora.__version__}\n"
    assert err.getvalue() == ""


@pytest.mark.parametrize("exit_code", [0, 1, 98])
def test_serve_delegates_to_serve_entry_and_preserves_exit_code(exit_code: int) -> None:
    recorded: list[list[str]] = []

    def fake_serve(argv: Sequence[str] | None = None) -> int:
        recorded.append(list(argv or []))
        return exit_code

    out, err = _streams()
    code = cli.main(["serve"], serve_entry=fake_serve, stdout=out, stderr=err)

    assert code == exit_code
    assert recorded == [["--host", "127.0.0.1", "--port", "8000"]]
    assert out.getvalue() == ""
    assert err.getvalue() == ""


def test_serve_forwards_host_and_port() -> None:
    recorded: list[list[str]] = []

    def fake_serve(argv: Sequence[str] | None = None) -> int:
        recorded.append(list(argv or []))
        return 0

    out, err = _streams()
    code = cli.main(
        ["serve", "--host", "0.0.0.0", "--port", "9123"],
        serve_entry=fake_serve,
        stdout=out,
        stderr=err,
    )

    assert code == 0
    assert recorded == [["--host", "0.0.0.0", "--port", "9123"]]


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["bogus"],
        ["serve", "--port", "not-a-number"],
        ["serve", "--unknown"],
        ["setup"],
        ["setup", "bogus"],
        ["setup", "pi", "--unknown"],
        ["version", "extra"],
    ],
)
def test_argument_errors_exit_with_code_2(argv: list[str]) -> None:
    out, err = _streams()

    code = cli.main(argv, stdout=out, stderr=err)

    assert code == 2
    assert err.getvalue() != ""


@pytest.mark.parametrize(
    ("extra_args", "expected_command"),
    [
        ([], f"pi install {DEFAULT_SOURCE}"),
        (["--source", "git:example/custom"], "pi install git:example/custom"),
    ],
)
def test_setup_pi_dry_run_prints_exact_command_without_running(
    tmp_path: Path,
    extra_args: list[str],
    expected_command: str,
) -> None:
    out, err = _streams()

    code = cli.main(
        ["setup", "pi", *extra_args, "--dry-run"],
        stdout=out,
        stderr=err,
        which=_no_which,
        run_command=_no_run,
        settings_path=tmp_path / "missing-settings.json",
        data_dir=tmp_path / "data",
    )

    assert code == 0
    assert out.getvalue().strip() == expected_command
    assert err.getvalue() == ""


@pytest.mark.parametrize(
    ("payload", "source"),
    [
        ({"packages": [DEFAULT_SOURCE]}, DEFAULT_SOURCE),
        ({"packages": [{"source": DEFAULT_SOURCE}]}, DEFAULT_SOURCE),
        ({"packages": ["./integrations/pi-adapter"]}, DEFAULT_SOURCE),
        ({"packages": [{"source": "/opt/mnemora/integrations/pi-adapter/"}]}, DEFAULT_SOURCE),
        ({"packages": ["git:example/custom"]}, "git:example/custom"),
    ],
)
def test_setup_pi_skips_when_already_registered(
    tmp_path: Path,
    payload: dict[str, object],
    source: str,
) -> None:
    settings_path = _write_settings(
        tmp_path / "settings.json",
        {**payload, "otherSetting": "SECRET-SETTINGS-CONTENT"},
    )
    out, err = _streams()

    code = cli.main(
        ["setup", "pi", "--source", source],
        stdout=out,
        stderr=err,
        which=lambda _name: "/usr/bin/pi",
        run_command=_no_run,
        settings_path=settings_path,
        data_dir=tmp_path / "data",
    )

    assert code == 0
    assert "already registered" in out.getvalue()
    assert err.getvalue() == ""
    assert "SECRET-SETTINGS-CONTENT" not in out.getvalue() + err.getvalue()


@pytest.mark.parametrize(
    ("extra_args", "settings_payload", "expected_source"),
    [
        (["--source", CUSTOM_SOURCE], {"packages": ["./integrations/pi-adapter"]}, CUSTOM_SOURCE),
        ([], None, DEFAULT_SOURCE),
    ],
)
def test_setup_pi_installs_requested_source(
    tmp_path: Path,
    extra_args: list[str],
    settings_payload: dict[str, object] | None,
    expected_source: str,
) -> None:
    settings_path = (
        _write_settings(tmp_path / "settings.json", settings_payload)
        if settings_payload is not None
        else tmp_path / "missing-settings.json"
    )
    calls: list[list[str]] = []

    def fake_run(argv: Sequence[str]) -> int:
        calls.append(list(argv))
        return 0

    out, err = _streams()
    code = cli.main(
        ["setup", "pi", *extra_args],
        stdout=out,
        stderr=err,
        which=lambda _name: "/usr/bin/pi",
        run_command=fake_run,
        settings_path=settings_path,
        data_dir=tmp_path / "data",
    )

    assert code == 0
    assert calls == [["pi", "install", expected_source]]
    assert out.getvalue() == ""
    assert err.getvalue() == ""


def test_setup_pi_default_source_with_local_checkout_prints_note(tmp_path: Path) -> None:
    settings_path = _write_settings(
        tmp_path / "settings.json",
        {"packages": ["./integrations/pi-adapter"]},
    )
    out, err = _streams()

    code = cli.main(
        ["setup", "pi", "--source", DEFAULT_SOURCE],
        stdout=out,
        stderr=err,
        which=lambda _name: "/usr/bin/pi",
        run_command=_no_run,
        settings_path=settings_path,
        data_dir=tmp_path / "data",
    )

    assert code == 0
    assert out.getvalue().count("\n") == 1
    assert "already registered" in out.getvalue()
    assert "local checkout" in out.getvalue().lower()
    assert err.getvalue() == ""


@pytest.mark.parametrize(
    ("registered_entry", "requested_source"),
    [
        (CUSTOM_SOURCE, CUSTOM_SOURCE),
        ({"source": CUSTOM_SOURCE}, CUSTOM_SOURCE),
        ("https://gitlab.com/Acme/Mnemora-Fork.git", CUSTOM_SOURCE),
        (CUSTOM_SOURCE, "https://gitlab.com/Acme/Mnemora-Fork.git"),
        ("ssh://git@gitlab.com/Acme/Mnemora-Fork", CUSTOM_SOURCE),
        ("git@gitlab.com:Acme/Mnemora-Fork.git", CUSTOM_SOURCE),
    ],
)
def test_setup_pi_custom_source_matches_equivalent_registration_forms(
    tmp_path: Path,
    registered_entry: object,
    requested_source: str,
) -> None:
    settings_path = _write_settings(
        tmp_path / "settings.json",
        {"packages": [registered_entry], "otherSetting": "SECRET-CUSTOM-SOURCE"},
    )
    out, err = _streams()

    code = cli.main(
        ["setup", "pi", "--source", requested_source],
        stdout=out,
        stderr=err,
        which=lambda _name: "/usr/bin/pi",
        run_command=_no_run,
        settings_path=settings_path,
        data_dir=tmp_path / "data",
    )

    combined = out.getvalue() + err.getvalue()
    assert code == 0
    assert "already registered" in out.getvalue()
    assert err.getvalue() == ""
    assert "SECRET-CUSTOM-SOURCE" not in combined


def test_setup_pi_missing_pi_exits_1_with_actionable_message(tmp_path: Path) -> None:
    out, err = _streams()

    code = cli.main(
        ["setup", "pi"],
        stdout=out,
        stderr=err,
        which=lambda _name: None,
        run_command=_no_run,
        settings_path=tmp_path / "missing-settings.json",
        data_dir=tmp_path / "data",
    )

    assert code == 1
    assert out.getvalue() == ""
    assert "pi" in err.getvalue().lower()
    assert "PATH" in err.getvalue()
    assert "install" in err.getvalue().lower()


def test_setup_pi_runs_install_and_returns_its_exit_code(tmp_path: Path) -> None:
    calls: list[list[str]] = []
    settings_path = _write_settings(tmp_path / "settings.json", {"packages": ["git:other/repo"]})

    def fake_which(name: str) -> str:
        assert name == "pi"
        return "/usr/bin/pi"

    def fake_run(argv: Sequence[str]) -> int:
        calls.append(list(argv))
        return 7

    out, err = _streams()
    code = cli.main(
        ["setup", "pi"],
        stdout=out,
        stderr=err,
        which=fake_which,
        run_command=fake_run,
        settings_path=settings_path,
        data_dir=tmp_path / "data",
    )

    assert code == 7
    assert calls == [["pi", "install", DEFAULT_SOURCE]]
    assert out.getvalue() == ""
    assert err.getvalue() == ""


def test_setup_pi_default_runner_uses_arg_list_without_shell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, Any] = {}

    def fake_subprocess_run(args: Any, **kwargs: Any) -> SimpleNamespace:
        captured["args"] = args
        captured["kwargs"] = kwargs
        return SimpleNamespace(returncode=5)

    monkeypatch.setattr(cli.subprocess, "run", fake_subprocess_run)
    out, err = _streams()

    code = cli.main(
        ["setup", "pi"],
        stdout=out,
        stderr=err,
        which=lambda _name: "/usr/bin/pi",
        settings_path=tmp_path / "missing-settings.json",
        data_dir=tmp_path / "data",
    )

    assert code == 5
    assert captured["args"] == ["pi", "install", DEFAULT_SOURCE]
    assert captured["kwargs"].get("shell", False) is False


@pytest.mark.parametrize("text", ['{"packages": ["SECRET-INVALID-JSON"', "[]"])
def test_setup_pi_invalid_settings_reports_clear_error_without_content(
    tmp_path: Path, text: str
) -> None:
    settings_path = tmp_path / "settings.json"
    settings_path.write_text(text, encoding="utf-8")
    out, err = _streams()

    code = cli.main(
        ["setup", "pi"],
        stdout=out,
        stderr=err,
        which=lambda _name: "/usr/bin/pi",
        run_command=_no_run,
        settings_path=settings_path,
        data_dir=tmp_path / "data",
    )

    combined = out.getvalue() + err.getvalue()
    assert code == 1
    assert out.getvalue() == ""
    assert "Traceback" not in combined
    assert "SECRET-INVALID-JSON" not in combined
    assert "settings" in err.getvalue().lower()


def test_setup_pi_unreadable_settings_reports_clear_error(tmp_path: Path) -> None:
    settings_path = tmp_path / "settings.json"
    settings_path.mkdir()
    out, err = _streams()

    code = cli.main(
        ["setup", "pi"],
        stdout=out,
        stderr=err,
        which=lambda _name: "/usr/bin/pi",
        run_command=_no_run,
        settings_path=settings_path,
        data_dir=tmp_path / "data",
    )

    combined = out.getvalue() + err.getvalue()
    assert code == 1
    assert out.getvalue() == ""
    assert "Traceback" not in combined
    assert "cannot read" in err.getvalue().lower()
    assert "settings" in err.getvalue().lower()


def test_setup_pi_generates_local_api_token_with_0600_and_never_prints_it(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    out, err = _streams()

    code = cli.main(
        ["setup", "pi"],
        stdout=out,
        stderr=err,
        which=lambda _name: "/usr/bin/pi",
        run_command=lambda _argv: 0,
        settings_path=tmp_path / "settings.json",
        data_dir=data_dir,
    )

    token_path = data_dir / "api-token"
    token = token_path.read_text(encoding="utf-8").strip()
    assert code == 0
    assert token_path.is_file()
    assert token_path.stat().st_mode & 0o777 == 0o600
    assert data_dir.stat().st_mode & 0o777 == 0o700
    assert len(token) >= 16
    assert not any(character.isspace() for character in token)
    assert token not in out.getvalue() + err.getvalue()
    assert out.getvalue() == ""
    assert err.getvalue() == ""


def test_setup_pi_keeps_existing_local_api_token(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir(mode=0o700)
    token_path = data_dir / "api-token"
    existing = "existing-local-token-1234"
    token_path.write_text(existing + "\n", encoding="utf-8")
    token_path.chmod(0o600)
    out, err = _streams()

    code = cli.main(
        ["setup", "pi"],
        stdout=out,
        stderr=err,
        which=lambda _name: "/usr/bin/pi",
        run_command=lambda _argv: 0,
        settings_path=tmp_path / "settings.json",
        data_dir=data_dir,
    )

    assert code == 0
    assert token_path.read_text(encoding="utf-8").strip() == existing
    assert token_path.stat().st_mode & 0o777 == 0o600
    assert existing not in out.getvalue() + err.getvalue()


def test_setup_pi_skips_token_file_when_env_token_is_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("MNEMORA_API_TOKEN", "env-token-1234567890")
    out, err = _streams()

    code = cli.main(
        ["setup", "pi"],
        stdout=out,
        stderr=err,
        which=lambda _name: "/usr/bin/pi",
        run_command=lambda _argv: 0,
        settings_path=tmp_path / "settings.json",
        data_dir=data_dir,
    )

    assert code == 0
    assert not (data_dir / "api-token").exists()
    assert "env-token-1234567890" not in out.getvalue() + err.getvalue()


def test_settings_load_generated_token_and_api_requires_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient

    from mnemora.api import create_app
    from mnemora.config.settings import Settings

    data_dir = tmp_path / "data"
    out, err = _streams()
    code = cli.main(
        ["setup", "pi"],
        stdout=out,
        stderr=err,
        which=lambda _name: "/usr/bin/pi",
        run_command=lambda _argv: 0,
        settings_path=tmp_path / "settings.json",
        data_dir=data_dir,
    )
    assert code == 0
    token = (data_dir / "api-token").read_text(encoding="utf-8").strip()
    monkeypatch.delenv("MNEMORA_API_TOKEN", raising=False)
    settings = Settings(database_path=data_dir / "mnemora.db", sqlite_busy_timeout_ms=1000)

    assert settings.api_token == token
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        unauthorized = client.get("/v1/console/memories")
        authorized = client.get(
            "/v1/console/memories",
            headers={"Authorization": f"Bearer {token}"},
        )

    assert unauthorized.status_code == 401, unauthorized.text
    assert unauthorized.json() == {"detail": "authentication required"}
    assert authorized.status_code == 200, authorized.text


def _doctor_context(tmp_path: Path) -> dict[str, Any]:
    settings_path = _write_settings(
        tmp_path / "settings.json",
        {"packages": [{"source": DEFAULT_SOURCE}], "secret": "SECRET-DOCTOR-CONTENT"},
    )
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    return {
        "which": lambda _name: "/usr/bin/pi",
        "probe_port": lambda host, port: (
            "mnemora",
            f"{host}:{port} is serving Mnemora /health",
        ),
        "settings_path": settings_path,
        "data_dir": data_dir,
    }


@pytest.mark.parametrize(
    "probe_result",
    [
        ("mnemora", "127.0.0.1:8000 is serving Mnemora /health"),
        ("free", "127.0.0.1:8000 is free"),
    ],
)
def test_doctor_all_checks_ok_prints_version_and_ok_lines(
    tmp_path: Path,
    probe_result: tuple[str, str],
) -> None:
    context = _doctor_context(tmp_path)
    context["probe_port"] = lambda _host, _port: probe_result
    out, err = _streams()

    code = cli.main(["doctor"], stdout=out, stderr=err, **context)

    text = out.getvalue()
    lines = text.splitlines()
    assert code == 0
    assert lines[0] == f"mnemora {mnemora.__version__}"
    check_lines = [line for line in lines[1:] if line.startswith(("OK", "FAIL"))]
    assert len(check_lines) == 4
    assert all(line.startswith("OK") for line in check_lines)
    assert "FAIL" not in text
    assert err.getvalue() == ""
    assert "SECRET-DOCTOR-CONTENT" not in text


def test_doctor_uses_home_for_settings_and_data_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    _write_settings(
        home / ".pi/agent/settings.json",
        {"packages": [DEFAULT_SOURCE]},
    )
    (home / ".local/share/mnemora").mkdir(parents=True)
    out, err = _streams()

    code = cli.main(
        ["doctor"],
        stdout=out,
        stderr=err,
        which=lambda _name: "/usr/bin/pi",
        probe_port=lambda _host, _port: ("free", "127.0.0.1:8000 is free"),
    )

    assert code == 0
    assert all(
        line.startswith("OK") for line in out.getvalue().splitlines() if line[:2] in {"OK", "FA"}
    )


def test_doctor_reports_creatable_data_dir_without_creating_it(tmp_path: Path) -> None:
    context = _doctor_context(tmp_path)
    data_dir = tmp_path / "new-parent" / "mnemora"
    context["data_dir"] = data_dir
    out, err = _streams()

    code = cli.main(["doctor"], stdout=out, stderr=err, **context)

    assert code == 0
    assert not data_dir.exists()
    assert not (tmp_path / "new-parent").exists()


def test_doctor_pi_missing_fails(tmp_path: Path) -> None:
    context = _doctor_context(tmp_path)
    context["which"] = lambda _name: None
    out, err = _streams()

    code = cli.main(["doctor"], stdout=out, stderr=err, **context)

    fail_lines = [line for line in out.getvalue().splitlines() if line.startswith("FAIL")]
    assert code == 1
    assert len(fail_lines) == 1
    assert fail_lines[0].startswith("FAIL pi:")
    assert len([line for line in out.getvalue().splitlines() if line.startswith("OK")]) == 3


def test_doctor_registration_missing_fails(tmp_path: Path) -> None:
    context = _doctor_context(tmp_path)
    context["settings_path"] = tmp_path / "absent-settings.json"
    out, err = _streams()

    code = cli.main(["doctor"], stdout=out, stderr=err, **context)

    fail_lines = [line for line in out.getvalue().splitlines() if line.startswith("FAIL")]
    assert code == 1
    assert len(fail_lines) == 1
    assert fail_lines[0].startswith("FAIL pi-registration:")
    assert "not registered" in fail_lines[0]


@pytest.mark.parametrize(
    ("settings_text", "expected_message"),
    [
        ('{"packages": ["SECRET-DOCTOR-CONTENT"', "not valid JSON"),
        ("[]", "JSON object"),
    ],
)
def test_doctor_invalid_settings_fails_without_printing_content(
    tmp_path: Path, settings_text: str, expected_message: str
) -> None:
    context = _doctor_context(tmp_path)
    settings_path = tmp_path / "settings.json"
    settings_path.write_text(settings_text, encoding="utf-8")
    context["settings_path"] = settings_path
    out, err = _streams()

    code = cli.main(["doctor"], stdout=out, stderr=err, **context)

    text = out.getvalue() + err.getvalue()
    fail_lines = [line for line in out.getvalue().splitlines() if line.startswith("FAIL")]
    assert code == 1
    assert len(fail_lines) == 1
    assert fail_lines[0].startswith("FAIL pi-registration:")
    assert expected_message in fail_lines[0]
    assert "SECRET-DOCTOR-CONTENT" not in text
    assert "Traceback" not in text


def test_doctor_unreadable_settings_fails_without_traceback(tmp_path: Path) -> None:
    context = _doctor_context(tmp_path)
    settings_path = tmp_path / "settings-dir"
    settings_path.mkdir()
    context["settings_path"] = settings_path
    out, err = _streams()

    code = cli.main(["doctor"], stdout=out, stderr=err, **context)

    text = out.getvalue() + err.getvalue()
    fail_lines = [line for line in out.getvalue().splitlines() if line.startswith("FAIL")]
    assert code == 1
    assert len(fail_lines) == 1
    assert fail_lines[0].startswith("FAIL pi-registration:")
    assert "cannot read" in fail_lines[0].lower()
    assert "Traceback" not in text


def test_doctor_other_listener_on_port_fails(tmp_path: Path) -> None:
    context = _doctor_context(tmp_path)
    context["probe_port"] = lambda _host, _port: (
        "other",
        "127.0.0.1:8000 is in use by a service that is not Mnemora /health",
    )
    out, err = _streams()

    code = cli.main(["doctor"], stdout=out, stderr=err, **context)

    fail_lines = [line for line in out.getvalue().splitlines() if line.startswith("FAIL")]
    assert code == 1
    assert len(fail_lines) == 1
    assert fail_lines[0].startswith("FAIL port:")


@pytest.mark.parametrize("blocked_path", ["existing-file", "under-file"])
def test_doctor_unusable_data_dir_fails(tmp_path: Path, blocked_path: str) -> None:
    context = _doctor_context(tmp_path)
    file_path = tmp_path / "not-a-directory"
    file_path.write_text("x", encoding="utf-8")
    context["data_dir"] = file_path if blocked_path == "existing-file" else file_path / "mnemora"
    out, err = _streams()

    code = cli.main(["doctor"], stdout=out, stderr=err, **context)

    fail_lines = [line for line in out.getvalue().splitlines() if line.startswith("FAIL")]
    assert code == 1
    assert len(fail_lines) == 1
    assert fail_lines[0].startswith("FAIL data-dir:")


def test_help_lists_memory_proposals_and_code_commands() -> None:
    out, err = _streams()

    code = cli.main(["--help"], stdout=out, stderr=err)

    text = out.getvalue()
    assert code == 0
    assert err.getvalue() == ""
    assert "memory" in text
    assert "proposals" in text
    assert "code" in text
    assert "--url" in text


def test_packaged_sql_migrations_are_package_data() -> None:
    from importlib.resources import files

    migrations_dir = files("mnemora").joinpath("infra", "sqlite", "migrations")
    names = sorted(
        entry.name
        for entry in migrations_dir.iterdir()
        if entry.is_file() and entry.name.endswith(".sql")
    )

    assert names
    assert {"0001_initial.sql", "0011_capture.sql"} <= set(names)


def test_doctor_unwritable_data_dir_fails(tmp_path: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("root ignores directory permissions")
    context = _doctor_context(tmp_path)
    data_dir = tmp_path / "locked-data"
    data_dir.mkdir()
    context["data_dir"] = data_dir
    data_dir.chmod(0o500)
    try:
        out, err = _streams()
        code = cli.main(["doctor"], stdout=out, stderr=err, **context)
    finally:
        data_dir.chmod(0o700)

    fail_lines = [line for line in out.getvalue().splitlines() if line.startswith("FAIL")]
    assert code == 1
    assert len(fail_lines) == 1
    assert fail_lines[0].startswith("FAIL data-dir:")
    assert "not writable" in fail_lines[0]


def test_setup_pi_local_path_source_compares_canonical_path(tmp_path: Path) -> None:
    adapter_dir = tmp_path / "checkout" / "integrations" / "pi-adapter"
    adapter_dir.mkdir(parents=True)
    settings_path = _write_settings(
        tmp_path / "settings.json",
        {"packages": [str(adapter_dir)]},
    )
    requested = str(tmp_path / "checkout" / "other" / ".." / "integrations" / "pi-adapter")
    out, err = _streams()

    code = cli.main(
        ["setup", "pi", "--source", requested],
        stdout=out,
        stderr=err,
        which=lambda _name: "/usr/bin/pi",
        run_command=_no_run,
        settings_path=settings_path,
        data_dir=tmp_path / "data",
    )

    assert code == 0
    assert "already registered" in out.getvalue()
    assert err.getvalue() == ""


def test_setup_pi_local_path_source_compares_symlinked_path(tmp_path: Path) -> None:
    adapter_dir = tmp_path / "checkout" / "integrations" / "pi-adapter"
    adapter_dir.mkdir(parents=True)
    symlink = tmp_path / "pi-adapter-link"
    symlink.symlink_to(adapter_dir)
    settings_path = _write_settings(
        tmp_path / "settings.json",
        {"packages": [str(adapter_dir)]},
    )
    out, err = _streams()

    code = cli.main(
        ["setup", "pi", "--source", str(symlink)],
        stdout=out,
        stderr=err,
        which=lambda _name: "/usr/bin/pi",
        run_command=_no_run,
        settings_path=settings_path,
        data_dir=tmp_path / "data",
    )

    assert code == 0
    assert "already registered" in out.getvalue()
    assert err.getvalue() == ""


def test_setup_pi_local_path_source_not_registered_for_other_path(tmp_path: Path) -> None:
    adapter_dir = tmp_path / "checkout" / "integrations" / "pi-adapter"
    adapter_dir.mkdir(parents=True)
    settings_path = _write_settings(
        tmp_path / "settings.json",
        {"packages": [str(adapter_dir)]},
    )
    requested = str(tmp_path / "checkout" / "other" / "pi-adapter")
    calls: list[list[str]] = []

    def fake_run(argv: Sequence[str]) -> int:
        calls.append(list(argv))
        return 0

    out, err = _streams()
    code = cli.main(
        ["setup", "pi", "--source", requested],
        stdout=out,
        stderr=err,
        which=lambda _name: "/usr/bin/pi",
        run_command=fake_run,
        settings_path=settings_path,
        data_dir=tmp_path / "data",
    )

    assert code == 0
    assert calls == [["pi", "install", requested]]
    assert out.getvalue() == ""
    assert err.getvalue() == ""


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@contextlib.contextmanager
def _health_server(
    status: int, body: str, *, block_until: threading.Event | None = None
) -> Iterator[int]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if block_until is not None:
                block_until.wait()
            payload = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            with contextlib.suppress(OSError):
                self.wfile.write(payload)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = int(server.server_address[1])
    try:
        yield port
    finally:
        if block_until is not None:
            block_until.set()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_probe_health_port_reports_free_port() -> None:
    port = _free_port()

    status, detail = cli.probe_health_port("127.0.0.1", port, timeout=1.0)

    assert status == "free"
    assert f"127.0.0.1:{port}" in detail
    assert "free" in detail


def test_probe_health_port_detects_real_mnemora_health_shape() -> None:
    body = json.dumps({"status": "ok", "version": "0.1.0", "uptime_seconds": 42.5})
    with _health_server(200, body) as port:
        status, detail = cli.probe_health_port("127.0.0.1", port, timeout=2.0)

    assert status == "mnemora"
    assert "serving Mnemora /health" in detail


def test_probe_health_port_rejects_other_service_body() -> None:
    with _health_server(200, json.dumps({"status": "ok", "service": "other"})) as port:
        status, detail = cli.probe_health_port("127.0.0.1", port, timeout=2.0)

    assert status == "other"
    assert "not Mnemora" in detail


def test_probe_health_port_treats_http_error_as_other() -> None:
    body = json.dumps({"status": "ok", "version": "0.1.0", "uptime_seconds": 1})
    with _health_server(500, body) as port:
        status, detail = cli.probe_health_port("127.0.0.1", port, timeout=2.0)

    assert status == "other"
    assert "not Mnemora" in detail


def test_probe_health_port_times_out_as_other() -> None:
    body = json.dumps({"status": "ok", "version": "0.1.0", "uptime_seconds": 1})
    release = threading.Event()
    with _health_server(200, body, block_until=release) as port:
        try:
            status, detail = cli.probe_health_port("127.0.0.1", port, timeout=0.2)
        finally:
            release.set()

    assert status == "other"
    assert "timed out" in detail


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (b'{"status": "ok", "version": "0.1.0", "uptime_seconds": 3}', True),
        (b'{"status": "ok", "version": "0.1.0", "uptime_seconds": 3.5}', True),
        (b'{"status": "ok", "version": "0.1.0", "uptime_seconds": "3"}', False),
        (b'{"status": "ok", "version": "0.1.0", "uptime_seconds": true}', False),
        (b'{"status": "degraded", "version": "0.1.0", "uptime_seconds": 3}', False),
        (b'{"status": "ok", "version": 1, "uptime_seconds": 3}', False),
        (b"not-json", False),
    ],
)
def test_is_mnemora_health_body_validates_shape(body: bytes, expected: bool) -> None:
    assert cli._is_mnemora_health_body(body) is expected


def test_url_option_rejected_for_other_commands() -> None:
    for command in (
        ["version"],
        ["serve"],
        ["doctor"],
        ["setup", "pi", "--dry-run"],
    ):
        out, err = _streams()
        code = cli.main(
            ["--url", "http://127.0.0.1:8000", *command],
            stdout=out,
            stderr=err,
            serve_entry=lambda _argv: 0,
            which=_no_which,
            run_command=_no_run,
            probe_port=lambda _host, _port: ("free", "unused"),
        )
        assert code == 2
        assert out.getvalue() == ""
        assert (
            "--url is only supported by the memory, proposals, reflect, code, spend and audit "
            "commands" in err.getvalue()
        )
