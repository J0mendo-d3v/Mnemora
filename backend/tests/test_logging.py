"""Tests for the structlog JSON logging setup."""

import json

import pytest
import structlog

from mnemora.logging import configure_logging


@pytest.fixture(autouse=True)
def _reset_structlog() -> None:
    structlog.reset_defaults()


def test_configure_logging_emits_structured_json(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging()

    log = structlog.get_logger("mnemora.test")
    log.info("health.checked", status="ok", uptime_seconds=1.5)

    captured = capsys.readouterr().out.strip()
    assert captured, "expected one structured log line on stdout"

    payload = json.loads(captured.splitlines()[-1])
    assert payload["event"] == "health.checked"
    assert payload["level"] == "info"
    assert payload["status"] == "ok"
    assert payload["uptime_seconds"] == 1.5
    assert payload["logger"] == "mnemora.test"
    assert "timestamp" in payload


def test_configure_logging_respects_level(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(level="warning")

    log = structlog.get_logger("mnemora.test")
    log.info("ignored.event")
    log.warning("kept.event")

    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert len(lines) == 1
    assert json.loads(lines[0])["event"] == "kept.event"
