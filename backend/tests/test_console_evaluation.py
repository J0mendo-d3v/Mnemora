"""HTTP tests for console evaluation report loading (Phase 6, D1; S1)."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mnemora.api import create_app
from mnemora.config.settings import Settings

VALID_SUMMARY: dict[str, Any] = {
    "quality": {"memory_recall": 0.92, "code_mrr": 0.71},
    "time": {"memory_search_p95_ms": 12.5},
    "consumption": {"peak_rss_mb": 180.0, "database_mb": 4.2},
    "failures": {"graceful": 4, "crashes": 0},
}


def _report_bytes(
    *,
    schema_version: object = 1,
    generated_at: object = "2026-02-03T12:00:00+00:00",
    summary: object = VALID_SUMMARY,
    extra: dict[str, object] | None = None,
) -> bytes:
    payload: dict[str, object] = {
        "schema_version": schema_version,
        "generated_at": generated_at,
        "summary": summary,
    }
    if extra:
        payload.update(extra)
    return json.dumps(payload, sort_keys=True).encode("utf-8")


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


@contextmanager
def _client(settings: Settings) -> Iterator[TestClient]:
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        yield client


def test_evaluation_latest_missing_directory_returns_exact_404(tmp_path: Path) -> None:
    settings = Settings(
        database_path=tmp_path / "data" / "mnemora.db",
        sqlite_busy_timeout_ms=1000,
    )
    with _client(settings) as client:
        response = client.get("/v1/console/evaluation/latest")
        assert response.status_code == 404
        assert response.json() == {"detail": "no evaluation report"}
        overview = client.get("/v1/console/overview")
        assert overview.status_code == 200, overview.text
        assert overview.json()["last_evaluation"] is None
        assert str(tmp_path) not in response.text


def test_evaluation_latest_empty_directory_returns_404(tmp_path: Path) -> None:
    settings = Settings(
        database_path=tmp_path / "data" / "mnemora.db",
        sqlite_busy_timeout_ms=1000,
    )
    (tmp_path / "data" / "evaluation").mkdir(parents=True)
    with _client(settings) as client:
        response = client.get("/v1/console/evaluation/latest")
        assert response.status_code == 404
        assert response.json() == {"detail": "no evaluation report"}


def test_evaluation_latest_returns_only_bounded_fields_and_overview_projection(
    tmp_path: Path,
) -> None:
    settings = Settings(
        database_path=tmp_path / "data" / "mnemora.db",
        sqlite_busy_timeout_ms=1000,
    )
    report = tmp_path / "data" / "evaluation" / "evaluation-2026-02-03.json"
    _write(
        report,
        _report_bytes(extra={"details": {"server_path": "/private/secret/marker"}}),
    )
    with _client(settings) as client:
        response = client.get("/v1/console/evaluation/latest")
        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body) == {"generated_at", "schema_version", "summary"}
        assert body["generated_at"] == "2026-02-03T12:00:00+00:00"
        assert body["schema_version"] == 1
        assert body["summary"] == VALID_SUMMARY
        assert "details" not in response.text
        assert "/private/secret/marker" not in response.text
        assert str(tmp_path) not in response.text

        overview = client.get("/v1/console/overview")
        assert overview.status_code == 200, overview.text
        assert overview.json()["last_evaluation"] == body


def test_evaluation_latest_uses_newest_regular_report_and_ignores_symlinks(
    tmp_path: Path,
) -> None:
    evaluation_dir = tmp_path / "evaluation"
    settings = Settings(
        database_path=tmp_path / "data" / "mnemora.db",
        sqlite_busy_timeout_ms=1000,
        evaluation_dir=evaluation_dir,
    )
    older = evaluation_dir / "evaluation-2026-01-01.json"
    newer = evaluation_dir / "evaluation-2026-01-02.json"
    _write(older, _report_bytes(generated_at="2026-01-01T00:00:00+00:00", summary={"v": 1}))
    _write(newer, _report_bytes(generated_at="2026-01-02T00:00:00+00:00", summary={"v": 2}))
    os.utime(older, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
    os.utime(newer, ns=(1_700_000_001_000_000_000, 1_700_000_001_000_000_000))
    outside = tmp_path / "outside.json"
    _write(outside, _report_bytes(summary={"leak": "outside-marker"}))
    os.utime(outside, ns=(1_800_000_000_000_000_000, 1_800_000_000_000_000_000))
    (evaluation_dir / "evaluation-9999-12-31.json").symlink_to(outside)

    with _client(settings) as client:
        response = client.get("/v1/console/evaluation/latest")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["summary"] == {"v": 2}
        assert "outside-marker" not in response.text

    only_symlink_dir = tmp_path / "only-symlink"
    only_symlink_dir.mkdir()
    (only_symlink_dir / "evaluation-symlink.json").symlink_to(outside)
    symlink_settings = settings.model_copy(update={"evaluation_dir": only_symlink_dir})
    with _client(symlink_settings) as client:
        response = client.get("/v1/console/evaluation/latest")
        assert response.status_code == 404
        assert response.json() == {"detail": "no evaluation report"}
        assert "outside-marker" not in response.text


def test_evaluation_latest_rejects_symlinked_directory(tmp_path: Path) -> None:
    real_dir = tmp_path / "real-evaluation"
    _write(
        real_dir / "evaluation-2026-02-03.json",
        _report_bytes(summary={"leak": "linked-dir-marker"}),
    )
    link_dir = tmp_path / "linked-evaluation"
    link_dir.symlink_to(real_dir, target_is_directory=True)
    settings = Settings(
        database_path=tmp_path / "data" / "mnemora.db",
        sqlite_busy_timeout_ms=1000,
        evaluation_dir=link_dir,
    )
    with _client(settings) as client:
        response = client.get("/v1/console/evaluation/latest")
        assert response.status_code == 404
        assert response.json() == {"detail": "no evaluation report"}
        assert "linked-dir-marker" not in response.text


@pytest.mark.parametrize(
    "data",
    [
        b"{not-json",
        b"\xff\xfe\x00",
        b"[]",
        _report_bytes(schema_version=2),
        _report_bytes(schema_version=True),
        _report_bytes(schema_version="1"),
        _report_bytes(schema_version=1).replace(b"schema_version", b"schema_version_missing"),
        _report_bytes(generated_at=None),
        _report_bytes(generated_at="x" * 129),
        _report_bytes(summary=[]),
        b'{"schema_version": 1, "generated_at": "t", "summary": {"x": NaN}}',
    ],
)
def test_evaluation_latest_rejects_invalid_reports(tmp_path: Path, data: bytes) -> None:
    evaluation_dir = tmp_path / "evaluation"
    settings = Settings(
        database_path=tmp_path / "data" / "mnemora.db",
        sqlite_busy_timeout_ms=1000,
        evaluation_dir=evaluation_dir,
    )
    _write(evaluation_dir / "evaluation-bad.json", data)
    with _client(settings) as client:
        response = client.get("/v1/console/evaluation/latest")
        assert response.status_code == 404, response.text
        assert response.json() == {"detail": "no evaluation report"}
        assert "secret" not in response.text.lower()


def test_evaluation_latest_rejects_deeply_nested_report_without_500(tmp_path: Path) -> None:
    evaluation_dir = tmp_path / "evaluation"
    settings = Settings(
        database_path=tmp_path / "data" / "mnemora.db",
        sqlite_busy_timeout_ms=1000,
        evaluation_dir=evaluation_dir,
    )
    nested = (
        b'{"schema_version": 1, "generated_at": "t", "summary": {"nested": '
        + b"[" * 5000
        + b"]" * 5000
        + b"}}"
    )
    assert len(nested) < 256 * 1024
    _write(evaluation_dir / "evaluation-nested.json", nested)
    with _client(settings) as client:
        response = client.get("/v1/console/evaluation/latest")
        assert response.status_code == 404, response.text
        assert response.json() == {"detail": "no evaluation report"}
        overview = client.get("/v1/console/overview")
        assert overview.status_code == 200, overview.text
        assert overview.json()["last_evaluation"] is None


def test_evaluation_latest_enforces_file_and_summary_size_limits(tmp_path: Path) -> None:
    evaluation_dir = tmp_path / "evaluation"
    settings = Settings(
        database_path=tmp_path / "data" / "mnemora.db",
        sqlite_busy_timeout_ms=1000,
        evaluation_dir=evaluation_dir,
    )
    oversize_file = _report_bytes(summary={**VALID_SUMMARY, "padding": "p" * (256 * 1024)})
    _write(evaluation_dir / "evaluation-oversize.json", oversize_file)
    with _client(settings) as client:
        response = client.get("/v1/console/evaluation/latest")
        assert response.status_code == 404
        assert response.json() == {"detail": "no evaluation report"}
        assert "p" * 1024 not in response.text

    oversized_summary = _report_bytes(summary={"padding": "s" * (64 * 1024)})
    assert len(oversized_summary) < 256 * 1024
    _write(evaluation_dir / "evaluation-summary.json", oversized_summary)
    (evaluation_dir / "evaluation-oversize.json").unlink()
    with _client(settings) as client:
        response = client.get("/v1/console/evaluation/latest")
        assert response.status_code == 404
        assert response.json() == {"detail": "no evaluation report"}


def test_evaluation_dir_can_be_overridden_from_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    custom_dir = tmp_path / "custom-evaluation"
    _write(
        custom_dir / "evaluation-2026-02-03.json",
        _report_bytes(summary={"source": "env"}),
    )
    monkeypatch.setenv("MNEMORA_EVALUATION_DIR", str(custom_dir))
    settings = Settings(database_path=tmp_path / "data" / "mnemora.db")
    with _client(settings) as client:
        response = client.get("/v1/console/evaluation/latest")
        assert response.status_code == 200, response.text
        assert response.json()["summary"] == {"source": "env"}
