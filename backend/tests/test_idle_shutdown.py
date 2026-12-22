"""Tests for opt-in backend idle shutdown (S12)."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from mnemora.api import create_app
from mnemora.config.settings import Settings


def _settings(tmp_path: Path, *, idle_shutdown_seconds: int = 0) -> Settings:
    return Settings(
        database_path=tmp_path / "idle.db",
        sqlite_busy_timeout_ms=1000,
        idle_shutdown_seconds=idle_shutdown_seconds,
    )


def _wait_until(predicate: Callable[[], bool], *, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def test_idle_shutdown_disabled_by_default(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("MNEMORA_IDLE_SHUTDOWN_SECONDS", raising=False)
    settings = _settings(tmp_path, idle_shutdown_seconds=0)
    assert settings.idle_shutdown_seconds == 0

    now = [1000.0]
    calls: list[int] = []
    app = create_app(
        settings,
        idle_clock=lambda: now[0],
        idle_shutdown=lambda: calls.append(1),
    )
    assert all(
        middleware.cls.__name__ != "IdleActivityMiddleware" for middleware in app.user_middleware
    )

    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.get("/health").status_code == 200
        assert app.state.idle_task is None
        now[0] += 60.0

    assert calls == []


@pytest.mark.parametrize("value", ["", "0", "   "])
def test_idle_shutdown_env_empty_or_zero_disables(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, value: str
) -> None:
    monkeypatch.setenv("MNEMORA_IDLE_SHUTDOWN_SECONDS", value)

    settings = Settings(database_path=tmp_path / "env.db")

    assert settings.idle_shutdown_seconds == 0


def test_idle_shutdown_env_positive_enables(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MNEMORA_IDLE_SHUTDOWN_SECONDS", "30")

    settings = Settings(database_path=tmp_path / "env.db")

    assert settings.idle_shutdown_seconds == 30


@pytest.mark.parametrize("value", ["abc", "-1", "1.5"])
def test_idle_shutdown_invalid_env_fails_startup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, value: str
) -> None:
    monkeypatch.setenv("MNEMORA_IDLE_SHUTDOWN_SECONDS", value)

    with pytest.raises(ValidationError):
        Settings(database_path=tmp_path / "invalid.db")


def test_idle_shutdown_negative_setting_fails_startup(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        Settings(database_path=tmp_path / "negative.db", idle_shutdown_seconds=-1)


def test_enabled_app_shuts_down_once_after_idle_timeout(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    now = [1000.0]
    calls: list[int] = []
    app = create_app(
        _settings(tmp_path, idle_shutdown_seconds=1),
        idle_clock=lambda: now[0],
        idle_shutdown=lambda: calls.append(1),
    )
    capsys.readouterr()

    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.get("/health").status_code == 200
        task = app.state.idle_task
        assert task is not None
        assert not task.done()

        now[0] += 1.0
        assert _wait_until(lambda: len(calls) == 1)
        assert _wait_until(task.done)
        assert len(calls) == 1

    events = _log_events(capsys)
    shutdown_events = [event for event in events if event.get("event") == "idle_shutdown.triggered"]
    assert len(shutdown_events) == 1
    payload: dict[str, Any] = shutdown_events[0]
    assert payload["level"] == "info"
    assert payload["timeout_seconds"] == 1
    assert "token" not in json.dumps(payload).lower()


@pytest.mark.parametrize("path", ["/health", "/diagnostics"])
def test_http_request_resets_idle_timer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, path: str
) -> None:
    monkeypatch.setattr("mnemora.api.idle_shutdown.idle_check_interval", lambda _: 0.01)
    now = [1000.0]
    calls: list[int] = []
    app = create_app(
        _settings(tmp_path, idle_shutdown_seconds=1),
        idle_clock=lambda: now[0],
        idle_shutdown=lambda: calls.append(1),
    )

    with TestClient(app, base_url="http://127.0.0.1") as client:
        now[0] += 0.75
        response = client.get(path)
        assert response.status_code == 200

        # Past the original timeout, but still within timeout of the request.
        now[0] = 1001.6
        time.sleep(0.05)
        assert calls == []

        now[0] = 1001.8
        assert _wait_until(lambda: len(calls) == 1)


def test_idle_monitor_task_is_cancelled_on_lifespan_shutdown(tmp_path: Path) -> None:
    now = [1000.0]
    app = create_app(
        _settings(tmp_path, idle_shutdown_seconds=1),
        idle_clock=lambda: now[0],
        idle_shutdown=lambda: None,
    )

    with TestClient(app, base_url="http://127.0.0.1") as client:
        task = app.state.idle_task
        assert task is not None
        assert not task.done()
        assert client.get("/health").status_code == 200

    assert task.cancelled()
    assert app.state.idle_task is None


def _log_events(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    return lines


def test_idle_check_interval_formula() -> None:
    from mnemora.api.idle_shutdown import idle_check_interval

    assert idle_check_interval(1) == 0.25
    assert idle_check_interval(40) == 10.0
    assert idle_check_interval(0.01) == 0.05
