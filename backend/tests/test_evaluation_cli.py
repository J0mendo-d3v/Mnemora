"""CLI, baseline check and end-to-end tests for the evaluation harness."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from mnemora.console.evaluation import load_latest_evaluation_report
from mnemora.evaluation import cli
from mnemora.evaluation.harness import EvaluationResult
from mnemora.evaluation.report import (
    baseline_document,
    build_report,
    render_baseline_json,
    render_report_json,
)


def _synthetic_report(
    *,
    mrr: float = 0.8,
    p95_ms: float = 10.0,
    crashes: int = 0,
    embedding_mode: str = "lexical_only",
    quick: bool = False,
) -> dict:
    operations = (
        "memory_ingest",
        "memory_search",
        "context_build",
        "code_explore",
        "capture_ingest",
    )
    summary = {
        "quality": {
            "memory_recall_at_5": 0.9,
            "memory_recall_at_10": 0.95,
            "memory_mrr": mrr,
            "code_recall_at_5": 0.8,
            "code_recall_at_10": 0.85,
            "code_mrr": 0.7,
            "context_recall_at_5": 0.8,
            "context_recall_at_10": 0.9,
            "context_mrr": 0.85,
            "context_ndcg_at_10": 0.88,
        },
        "time": {
            operation: {"p50_ms": p95_ms / 2, "p95_ms": p95_ms, "max_ms": p95_ms}
            for operation in operations
        },
        "consumption": {"peak_rss_mb": 120.0, "vm_hwm_mb": 120.0, "database_mb": 1.0},
        "failures": {
            "total": 5,
            "degraded_gracefully": 2,
            "rejected_cleanly": 3,
            "crashed": crashes,
        },
    }
    return build_report(
        generated_at="2026-02-03T12:00:00+00:00",
        machine={"cpu": "synthetic", "mem": 1024, "python": "3.12.0"},
        embedding_mode=embedding_mode,
        summary=summary,
        details={"synthetic": True, "quick": quick},
    )


def _install_fake_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, report: dict, calls: list[dict] | None = None
) -> Path:
    out_dir = tmp_path / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = out_dir / "evaluation-20260203T120000Z.json"
    report_path.write_text(render_report_json(report), encoding="utf-8")

    def fake_run_evaluation(**kwargs: object) -> EvaluationResult:
        if calls is not None:
            calls.append(dict(kwargs))
        return EvaluationResult(report=report, report_path=report_path, out_dir=out_dir)

    monkeypatch.setattr(cli, "run_evaluation", fake_run_evaluation)
    return out_dir


def test_check_passes_and_fails_on_synthetic_baselines(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo_root = tmp_path / "repo"
    baseline_path = repo_root / "docs" / "benchmarks" / "evaluation-baseline.json"
    baseline_path.parent.mkdir(parents=True)
    monkeypatch.setattr(cli, "REPO_ROOT", repo_root)

    base_report = _synthetic_report()
    out_dir = _install_fake_run(monkeypatch, tmp_path, base_report)
    baseline_path.write_text(render_baseline_json(baseline_document(base_report)), encoding="utf-8")

    assert cli.main(["run", "--out", str(out_dir), "--check"]) == 0
    capsys.readouterr()

    quality_regression = _synthetic_report(mrr=0.7)
    _install_fake_run(monkeypatch, tmp_path, quality_regression)
    assert cli.main(["run", "--out", str(out_dir), "--check"]) == 1
    assert "quality.memory_mrr" in capsys.readouterr().err

    latency_regression = _synthetic_report(p95_ms=40.0)
    _install_fake_run(monkeypatch, tmp_path, latency_regression)
    assert cli.main(["run", "--out", str(out_dir), "--check"]) == 1
    assert "time.memory_search.p95_ms" in capsys.readouterr().err

    crash_regression = _synthetic_report(crashes=1)
    _install_fake_run(monkeypatch, tmp_path, crash_regression)
    assert cli.main(["run", "--out", str(out_dir), "--check"]) == 1
    assert "failures.crashed" in capsys.readouterr().err


def test_update_baseline_writes_committed_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_root = tmp_path / "repo"
    monkeypatch.setattr(cli, "REPO_ROOT", repo_root)
    report = _synthetic_report()
    out_dir = _install_fake_run(monkeypatch, tmp_path, report)
    calls: list[dict] = []
    _install_fake_run(monkeypatch, tmp_path, report, calls)

    assert cli.main(["run", "--out", str(out_dir), "--update-baseline"]) == 0
    baseline_path = repo_root / "docs" / "benchmarks" / "evaluation-baseline.json"
    payload = json.loads(baseline_path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 1
    assert payload["summary"] == report["summary"]
    assert calls


def test_check_and_update_baseline_are_mutually_exclusive(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["run", "--check", "--update-baseline"])
    assert exc_info.value.code == 2
    assert "not allowed with argument" in capsys.readouterr().err


@pytest.mark.parametrize("extra", [[], ["--check"]])
def test_force_baseline_requires_update_baseline(
    extra: list[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out_dir = tmp_path / "out"
    _install_fake_run(monkeypatch, tmp_path, _synthetic_report())
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["run", "--force-baseline", "--out", str(out_dir), *extra])
    assert exc_info.value.code == 2
    err = capsys.readouterr().err
    assert "--force-baseline" in err
    assert "--update-baseline" in err


def test_update_baseline_refuses_invalid_existing_baseline_unless_forced(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo_root = tmp_path / "repo"
    baseline_path = repo_root / "docs" / "benchmarks" / "evaluation-baseline.json"
    monkeypatch.setattr(cli, "REPO_ROOT", repo_root)
    baseline_path.parent.mkdir(parents=True)
    baseline_path.write_text("{not json", encoding="utf-8")
    report = _synthetic_report()
    out_dir = _install_fake_run(monkeypatch, tmp_path, report)

    assert cli.main(["run", "--out", str(out_dir), "--update-baseline"]) == 1
    assert "existing baseline is invalid" in capsys.readouterr().err
    assert baseline_path.read_text(encoding="utf-8") == "{not json"

    assert cli.main(["run", "--out", str(out_dir), "--update-baseline", "--force-baseline"]) == 0
    payload = json.loads(baseline_path.read_text(encoding="utf-8"))
    assert payload["summary"] == report["summary"]


def test_update_baseline_refuses_quick_crashed_and_mode_mismatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo_root = tmp_path / "repo"
    baseline_path = repo_root / "docs" / "benchmarks" / "evaluation-baseline.json"
    monkeypatch.setattr(cli, "REPO_ROOT", repo_root)

    report = _synthetic_report()
    out_dir = _install_fake_run(monkeypatch, tmp_path, report)
    assert cli.main(["run", "--quick", "--out", str(out_dir), "--update-baseline"]) == 2
    assert "--quick" in capsys.readouterr().err
    assert not baseline_path.exists()

    crashed = _synthetic_report(crashes=1)
    _install_fake_run(monkeypatch, tmp_path, crashed)
    assert cli.main(["run", "--out", str(out_dir), "--update-baseline"]) == 2
    assert "crashed" in capsys.readouterr().err
    assert not baseline_path.exists()

    existing = _synthetic_report(embedding_mode="local_onnx")
    baseline_path.parent.mkdir(parents=True)
    original = render_baseline_json(baseline_document(existing))
    baseline_path.write_text(original, encoding="utf-8")
    _install_fake_run(monkeypatch, tmp_path, report)
    assert cli.main(["run", "--out", str(out_dir), "--update-baseline"]) == 2
    assert "baseline mode mismatch" in capsys.readouterr().err
    assert baseline_path.read_text(encoding="utf-8") == original

    assert cli.main(["run", "--out", str(out_dir), "--update-baseline", "--force-baseline"]) == 0
    updated = json.loads(baseline_path.read_text(encoding="utf-8"))
    assert updated["embedding_mode"] == "lexical_only"
    assert updated["quick"] is False


def test_update_baseline_writes_atomically_in_same_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_root = tmp_path / "repo"
    baseline_path = repo_root / "docs" / "benchmarks" / "evaluation-baseline.json"
    monkeypatch.setattr(cli, "REPO_ROOT", repo_root)
    report = _synthetic_report()
    out_dir = _install_fake_run(monkeypatch, tmp_path, report)
    real_replace = os.replace
    calls: list[tuple[Path, Path]] = []

    def spy_replace(source: object, destination: object) -> None:
        calls.append((Path(str(source)), Path(str(destination))))
        real_replace(source, destination)

    monkeypatch.setattr(cli.os, "replace", spy_replace)
    assert cli.main(["run", "--out", str(out_dir), "--update-baseline"]) == 0
    assert len(calls) == 1
    source, destination = calls[0]
    assert destination == baseline_path
    assert source.parent == baseline_path.parent
    assert source != baseline_path
    assert not source.exists()


def test_update_baseline_never_compares_against_file_it_wrote(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_root = tmp_path / "repo"
    monkeypatch.setattr(cli, "REPO_ROOT", repo_root)
    report = _synthetic_report()
    out_dir = _install_fake_run(monkeypatch, tmp_path, report)

    def fail_compare(*args: object, **kwargs: object) -> list[str]:
        raise AssertionError("comparison must not run while updating the baseline")

    monkeypatch.setattr(cli, "compare_to_baseline", fail_compare)
    assert cli.main(["run", "--out", str(out_dir), "--update-baseline"]) == 0


def test_check_rejects_missing_corrupt_and_incomplete_baselines(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo_root = tmp_path / "repo"
    baseline_path = repo_root / "docs" / "benchmarks" / "evaluation-baseline.json"
    monkeypatch.setattr(cli, "REPO_ROOT", repo_root)
    report = _synthetic_report()
    out_dir = _install_fake_run(monkeypatch, tmp_path, report)

    assert cli.main(["run", "--out", str(out_dir), "--check"]) == 1
    missing_err = capsys.readouterr().err
    assert "baseline" in missing_err.lower()
    assert "missing" in missing_err.lower()

    baseline_path.parent.mkdir(parents=True)
    baseline_path.write_text("{not json", encoding="utf-8")
    assert cli.main(["run", "--out", str(out_dir), "--check"]) == 1
    assert "invalid" in capsys.readouterr().err.lower()

    valid = json.loads(render_baseline_json(baseline_document(report)))
    cases = []
    missing_time = json.loads(json.dumps(valid))
    del missing_time["summary"]["time"]
    cases.append(missing_time)
    missing_failure_key = json.loads(json.dumps(valid))
    del missing_failure_key["summary"]["failures"]["crashed"]
    cases.append(missing_failure_key)
    non_numeric_quality = json.loads(json.dumps(valid))
    non_numeric_quality["summary"]["quality"]["memory_mrr"] = "0.8"
    cases.append(non_numeric_quality)
    missing_time_stat = json.loads(json.dumps(valid))
    del missing_time_stat["summary"]["time"]["memory_search"]["p95_ms"]
    cases.append(missing_time_stat)
    for corrupted in cases:
        baseline_path.write_text(json.dumps(corrupted), encoding="utf-8")
        assert cli.main(["run", "--out", str(out_dir), "--check"]) == 1
        assert "invalid" in capsys.readouterr().err.lower()


def test_check_rejects_baseline_mode_mismatch_without_comparing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo_root = tmp_path / "repo"
    baseline_path = repo_root / "docs" / "benchmarks" / "evaluation-baseline.json"
    monkeypatch.setattr(cli, "REPO_ROOT", repo_root)
    baseline_path.parent.mkdir(parents=True)

    baseline_report = _synthetic_report(embedding_mode="local_onnx")
    baseline_path.write_text(
        render_baseline_json(baseline_document(baseline_report)), encoding="utf-8"
    )
    report = _synthetic_report(embedding_mode="lexical_only")
    out_dir = _install_fake_run(monkeypatch, tmp_path, report)
    assert cli.main(["run", "--out", str(out_dir), "--check"]) == 1
    err = capsys.readouterr().err
    assert "baseline mode mismatch" in err
    assert "quality." not in err

    same_mode = _synthetic_report(embedding_mode="lexical_only")
    baseline_path.write_text(render_baseline_json(baseline_document(same_mode)), encoding="utf-8")
    _install_fake_run(monkeypatch, tmp_path, same_mode)
    assert cli.main(["run", "--quick", "--out", str(out_dir), "--check"]) == 1
    err = capsys.readouterr().err
    assert "baseline mode mismatch" in err
    assert "quick" in err


def test_latency_threshold_uses_max_of_factor_and_five_ms_floor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo_root = tmp_path / "repo"
    baseline_path = repo_root / "docs" / "benchmarks" / "evaluation-baseline.json"
    monkeypatch.setattr(cli, "REPO_ROOT", repo_root)
    baseline_path.parent.mkdir(parents=True)
    baseline_report = _synthetic_report(p95_ms=1.0)
    baseline_path.write_text(
        render_baseline_json(baseline_document(baseline_report)), encoding="utf-8"
    )

    within_floor = _synthetic_report(p95_ms=5.5)
    out_dir = _install_fake_run(monkeypatch, tmp_path, within_floor)
    assert cli.main(["run", "--out", str(out_dir), "--check"]) == 0
    capsys.readouterr()

    beyond_floor = _synthetic_report(p95_ms=6.1)
    _install_fake_run(monkeypatch, tmp_path, beyond_floor)
    assert cli.main(["run", "--out", str(out_dir), "--check"]) == 1
    assert "time.memory_search.p95_ms" in capsys.readouterr().err


def test_latency_threshold_uses_triple_factor_when_larger_than_floor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo_root = tmp_path / "repo"
    baseline_path = repo_root / "docs" / "benchmarks" / "evaluation-baseline.json"
    monkeypatch.setattr(cli, "REPO_ROOT", repo_root)
    baseline_path.parent.mkdir(parents=True)
    baseline_report = _synthetic_report(p95_ms=10.0)
    baseline_path.write_text(
        render_baseline_json(baseline_document(baseline_report)), encoding="utf-8"
    )

    within_triple = _synthetic_report(p95_ms=29.9)
    out_dir = _install_fake_run(monkeypatch, tmp_path, within_triple)
    assert cli.main(["run", "--out", str(out_dir), "--check"]) == 0
    capsys.readouterr()

    beyond_triple = _synthetic_report(p95_ms=30.1)
    _install_fake_run(monkeypatch, tmp_path, beyond_triple)
    assert cli.main(["run", "--out", str(out_dir), "--check"]) == 1
    assert "time.memory_search.p95_ms" in capsys.readouterr().err


def test_quality_tolerance_is_zero_point_zero_two(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo_root = tmp_path / "repo"
    baseline_path = repo_root / "docs" / "benchmarks" / "evaluation-baseline.json"
    monkeypatch.setattr(cli, "REPO_ROOT", repo_root)
    baseline_path.parent.mkdir(parents=True)
    baseline_report = _synthetic_report(mrr=0.8)
    baseline_path.write_text(
        render_baseline_json(baseline_document(baseline_report)), encoding="utf-8"
    )

    at_tolerance = _synthetic_report(mrr=0.78)
    out_dir = _install_fake_run(monkeypatch, tmp_path, at_tolerance)
    assert cli.main(["run", "--out", str(out_dir), "--check"]) == 0
    capsys.readouterr()

    beyond_tolerance = _synthetic_report(mrr=0.7799)
    _install_fake_run(monkeypatch, tmp_path, beyond_tolerance)
    assert cli.main(["run", "--out", str(out_dir), "--check"]) == 1
    assert "quality.memory_mrr" in capsys.readouterr().err


def test_cli_exit_codes_for_refusal_failure_and_missing_baseline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo_root = tmp_path / "repo"
    monkeypatch.setattr(cli, "REPO_ROOT", repo_root)
    out_dir = tmp_path / "out"

    monkeypatch.setenv("MNEMORA_EXTERNAL_MODELS_ALLOWED", "true")
    assert cli.main(["run", "--quick", "--out", str(out_dir)]) == 2
    assert "external-model" in capsys.readouterr().err.lower()
    monkeypatch.delenv("MNEMORA_EXTERNAL_MODELS_ALLOWED")

    def failing_run(**kwargs: object) -> EvaluationResult:
        raise RuntimeError("boom")

    monkeypatch.setattr(cli, "run_evaluation", failing_run)
    assert cli.main(["run", "--quick", "--out", str(out_dir)]) == 1
    assert "evaluation failed" in capsys.readouterr().err

    report = _synthetic_report()
    _install_fake_run(monkeypatch, tmp_path, report)
    assert cli.main(["run", "--out", str(out_dir), "--check"]) == 1
    assert "missing" in capsys.readouterr().err.lower()


def test_quick_cli_end_to_end_under_60_seconds(tmp_path: Path) -> None:
    backend = Path(__file__).resolve().parents[1]
    out_dir = tmp_path / "evaluation-out"
    env = os.environ.copy()
    for key in list(env):
        upper = key.upper()
        if upper.startswith("MNEMORA_") and "EXTERNAL" in upper and "MODEL" in upper:
            env.pop(key)
    started = time.monotonic()
    completed = subprocess.run(
        [sys.executable, "-m", "mnemora.evaluation", "run", "--quick", "--out", str(out_dir)],
        cwd=backend,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    elapsed = time.monotonic() - started
    assert completed.returncode == 0, completed.stderr
    assert elapsed < 60

    reports = sorted(out_dir.glob("evaluation-*.json"))
    assert len(reports) == 1
    report_path = reports[0]
    text = report_path.read_text(encoding="utf-8")
    payload = json.loads(text)
    assert set(payload) == {
        "schema_version",
        "generated_at",
        "machine",
        "embedding_mode",
        "summary",
        "details",
    }
    assert payload["schema_version"] == 1
    assert set(payload["machine"]) == {"cpu", "mem", "python"}
    assert payload["embedding_mode"] in {"local_onnx", "lexical_only"}
    assert set(payload["summary"]) == {"quality", "time", "consumption", "failures"}
    assert payload["summary"]["failures"]["crashed"] == 0
    assert report_path.stat().st_size < 256 * 1024
    assert not (out_dir / "evaluation-phase6.md").exists()
    loaded = load_latest_evaluation_report(out_dir)
    assert loaded is not None
    assert loaded.summary == payload["summary"]
    assert str(Path.home()) not in text
