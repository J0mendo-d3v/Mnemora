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


def _synthetic_report(*, mrr: float = 0.8, p95_ms: float = 10.0, crashes: int = 0) -> dict:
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
            "memory_search": {"p50_ms": p95_ms / 2, "p95_ms": p95_ms, "max_ms": p95_ms},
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
        embedding_mode="lexical_only",
        summary=summary,
        details={"synthetic": True},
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
