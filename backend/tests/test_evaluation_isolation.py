"""Isolation, refusal and deterministic clock tests for the evaluation harness."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mnemora.evaluation import harness
from mnemora.evaluation.cli import main
from mnemora.evaluation.harness import run_evaluation
from mnemora.evaluation.isolation import (
    ExternalModelRefusedError,
    FixedClock,
    ensure_no_external_models,
    isolated_workspace,
    resolve_output_dir,
)


@pytest.mark.parametrize(
    "key",
    [
        "MNEMORA_EXTERNAL_MODELS_ALLOWED",
        "MNEMORA_ALLOW_EXTERNAL_MODELS",
        "MNEMORA_EXTERNAL_MODEL_PROVIDER",
    ],
)
def test_external_model_settings_are_refused(key: str) -> None:
    with pytest.raises(ExternalModelRefusedError):
        ensure_no_external_models({key: "true"})
    ensure_no_external_models({key: "0"})


def test_external_model_endpoint_setting_is_refused() -> None:
    with pytest.raises(ExternalModelRefusedError):
        ensure_no_external_models({"MNEMORA_EXTERNAL_MODEL_ENDPOINT": "https://example.invalid"})


def test_isolated_workspace_removes_only_its_own_directory(tmp_path: Path) -> None:
    sentinel = tmp_path / "keep.txt"
    sentinel.write_text("keep", encoding="utf-8")
    with isolated_workspace(base_dir=tmp_path) as workspace:
        root = workspace.root
        assert root.parent == tmp_path
        assert workspace.database_path == root / "mnemora.db"
        assert root.name.startswith("mnemora-evaluation-")
        (root / "scratch.txt").write_text("scratch", encoding="utf-8")
    assert not root.exists()
    assert sentinel.read_text(encoding="utf-8") == "keep"


def test_fixed_clock_is_deterministic_and_monotonic() -> None:
    first = FixedClock()
    second = FixedClock()
    first_values = [first.now() for _ in range(3)]
    second_values = [second.now() for _ in range(3)]
    assert first_values == second_values
    assert first_values == sorted(first_values)
    assert len(set(first_values)) == 3


def test_resolve_output_dir_honors_explicit_out_and_environment(tmp_path: Path) -> None:
    explicit = tmp_path / "explicit"
    assert resolve_output_dir(explicit, {"MNEMORA_EVALUATION_DIR": str(tmp_path)}) == explicit
    configured = tmp_path / "configured"
    assert resolve_output_dir(None, {"MNEMORA_EVALUATION_DIR": str(configured)}) == configured
    database = tmp_path / "data" / "mnemora.db"
    assert resolve_output_dir(None, {"MNEMORA_DATABASE_PATH": str(database)}) == (
        tmp_path / "data" / "evaluation"
    )


def test_run_never_touches_real_database_or_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_dir = tmp_path / "real-home" / ".local" / "share" / "mnemora"
    real_dir.mkdir(parents=True)
    sentinel_db = real_dir / "mnemora.db"
    sentinel_db.write_bytes(b"SENTINEL-NOT-SQLITE")
    modified_ns = sentinel_db.stat().st_mtime_ns
    monkeypatch.setenv("MNEMORA_DATABASE_PATH", str(sentinel_db))
    monkeypatch.setenv("MNEMORA_EVALUATION_DIR", str(real_dir / "evaluation"))

    result = run_evaluation(quick=True, out_dir=tmp_path / "out", model_root=tmp_path / "no-model")

    assert sentinel_db.read_bytes() == b"SENTINEL-NOT-SQLITE"
    assert sentinel_db.stat().st_mtime_ns == modified_ns
    assert not (real_dir / "mnemora.db-wal").exists()
    assert not (real_dir / "mnemora.db-shm").exists()
    assert not (real_dir / "evaluation").exists()
    report_text = result.report_path.read_text(encoding="utf-8")
    assert str(tmp_path) not in report_text
    assert str(Path.home()) not in report_text
    assert result.report["embedding_mode"] == "lexical_only"


def test_cli_refuses_external_models_without_creating_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MNEMORA_EXTERNAL_MODELS_ALLOWED", "1")
    out_dir = tmp_path / "out"
    code = main(["run", "--quick", "--out", str(out_dir)])
    assert code == 2
    assert not out_dir.exists()
    assert "external-model" in capsys.readouterr().err.lower()


def _stub_evaluation(monkeypatch: pytest.MonkeyPatch, *, mrr: float = 0.8) -> None:
    monkeypatch.setattr(
        harness,
        "evaluate_quality",
        lambda *args, **kwargs: ({"memory_mrr": mrr}, {}),
    )
    monkeypatch.setattr(
        harness,
        "measure_latencies",
        lambda *args, **kwargs: (
            {"memory_search": {"p50_ms": 1.0, "p95_ms": 2.0, "max_ms": 3.0}},
            {},
            0.0,
        ),
    )
    monkeypatch.setattr(harness, "run_failure_scenarios", lambda *args, **kwargs: [])


def test_reports_with_same_injected_timestamp_never_overwrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    timestamp = datetime(2026, 2, 3, 12, 0, 0, tzinfo=UTC)
    quality_values = iter([0.81, 0.42])
    monkeypatch.setattr(
        harness,
        "evaluate_quality",
        lambda *args, **kwargs: ({"memory_mrr": next(quality_values)}, {}),
    )
    monkeypatch.setattr(
        harness,
        "measure_latencies",
        lambda *args, **kwargs: (
            {"memory_search": {"p50_ms": 1.0, "p95_ms": 2.0, "max_ms": 3.0}},
            {},
            0.0,
        ),
    )
    monkeypatch.setattr(harness, "run_failure_scenarios", lambda *args, **kwargs: [])
    out_dir = tmp_path / "out"

    first = run_evaluation(
        quick=True, out_dir=out_dir, model_root=tmp_path / "no-model", now=timestamp
    )
    second = run_evaluation(
        quick=True, out_dir=out_dir, model_root=tmp_path / "no-model", now=timestamp
    )

    assert first.report_path == out_dir / "evaluation-20260203T120000Z.json"
    assert second.report_path == out_dir / "evaluation-20260203T120000Z-2.json"
    assert first.report_path != second.report_path
    assert sorted(path.name for path in out_dir.glob("evaluation-*.json")) == [
        "evaluation-20260203T120000Z-2.json",
        "evaluation-20260203T120000Z.json",
    ]
    first_payload = json.loads(first.report_path.read_text(encoding="utf-8"))
    second_payload = json.loads(second.report_path.read_text(encoding="utf-8"))
    assert first_payload["summary"]["quality"]["memory_mrr"] == 0.81
    assert second_payload["summary"]["quality"]["memory_mrr"] != 0.81


def test_report_filename_attempts_are_bounded_to_one_hundred(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_evaluation(monkeypatch)
    timestamp = datetime(2026, 2, 3, 12, 0, 0, tzinfo=UTC)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    for attempt in range(1, 101):
        suffix = "" if attempt == 1 else f"-{attempt}"
        (out_dir / f"evaluation-20260203T120000Z{suffix}.json").write_text("{}", encoding="utf-8")

    with pytest.raises(FileExistsError):
        run_evaluation(quick=True, out_dir=out_dir, model_root=tmp_path / "no-model", now=timestamp)
    assert len(list(out_dir.glob("evaluation-*.json"))) == 100
    assert not (out_dir / "evaluation-20260203T120000Z-101.json").exists()
