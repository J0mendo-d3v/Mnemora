"""Unit tests for evaluation metrics, percentiles and report schema."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mnemora.console.evaluation import load_latest_evaluation_report
from mnemora.evaluation.metrics import latency_stats, percentile, retrieval_metrics
from mnemora.evaluation.report import (
    baseline_document,
    build_report,
    compare_to_baseline,
    load_baseline_document,
    render_baseline_json,
    render_report_json,
)


def test_percentile_uses_linear_interpolation_and_bounds() -> None:
    assert percentile([10.0, 20.0, 30.0, 40.0], 0) == 10.0
    assert percentile([10.0, 20.0, 30.0, 40.0], 50) == 25.0
    assert percentile([10.0, 20.0, 30.0, 40.0], 95) == pytest.approx(38.5)
    assert percentile([10.0, 20.0, 30.0, 40.0], 100) == 40.0
    assert percentile([7.0], 50) == 7.0
    with pytest.raises(ValueError):
        percentile([], 50)
    with pytest.raises(ValueError):
        percentile([1.0], -1)
    with pytest.raises(ValueError):
        percentile([1.0], 101)
    with pytest.raises(ValueError):
        percentile([1.0], True)


def test_latency_stats_discards_warmup_and_reports_p50_p95_max() -> None:
    samples = [0.5, 0.010, 0.020, 0.030, 0.040]
    stats = latency_stats(samples, warmup=1)
    assert stats == pytest.approx({"p50_ms": 25.0, "p95_ms": 38.5, "max_ms": 40.0})
    with pytest.raises(ValueError):
        latency_stats([0.1], warmup=1)
    with pytest.raises(ValueError):
        latency_stats([0.1], warmup=-1)


def test_retrieval_metrics_computes_recall_and_mrr() -> None:
    cases = [
        (["d1", "d2"], {"d2": 2, "d3": 1}),
        (["d4"], {"d5": 1}),
    ]
    metrics = retrieval_metrics(cases, recall_ks=(5,), ndcg_k=10)
    assert metrics["recall@5"] == pytest.approx(0.25)
    assert metrics["mrr"] == pytest.approx(0.25)
    assert "ndcg@10" in metrics


def test_report_schema_golden_keys_and_console_compatibility(tmp_path: Path) -> None:
    summary = {
        "quality": {"memory_recall_at_5": 0.5, "memory_mrr": 0.6},
        "time": {"memory_search": {"p50_ms": 1.0, "p95_ms": 2.0, "max_ms": 3.0}},
        "consumption": {"peak_rss_mb": 100.0, "database_mb": 1.0},
        "failures": {"total": 5, "degraded_gracefully": 2, "rejected_cleanly": 3, "crashed": 0},
    }
    report = build_report(
        generated_at="2026-02-03T12:00:00+00:00",
        machine={"cpu": "test-cpu", "mem": 1024, "python": "3.12.0"},
        embedding_mode="lexical_only",
        summary=summary,
        details={"note": "deterministic"},
    )
    assert set(report) == {
        "schema_version",
        "generated_at",
        "machine",
        "embedding_mode",
        "summary",
        "details",
    }
    assert report["schema_version"] == 1
    assert set(report["machine"]) == {"cpu", "mem", "python"}
    assert set(report["summary"]) == {"quality", "time", "consumption", "failures"}

    rendered = render_report_json(report)
    assert rendered.endswith("\n")
    assert render_report_json(report) == rendered
    payload = json.loads(rendered)
    assert list(payload) == sorted(payload)
    assert "NaN" not in rendered

    directory = tmp_path / "evaluation"
    directory.mkdir()
    (directory / "evaluation-2026-02-03.json").write_text(rendered, encoding="utf-8")
    loaded = load_latest_evaluation_report(directory)
    assert loaded is not None
    assert loaded.schema_version == 1
    assert loaded.generated_at == "2026-02-03T12:00:00+00:00"
    assert loaded.summary == summary


def _complete_report(*, quick: bool = False, embedding_mode: str = "lexical_only") -> dict:
    summary = {
        "quality": {
            "memory_recall_at_5": 0.9,
            "memory_recall_at_10": 0.95,
            "memory_mrr": 0.8,
            "code_recall_at_5": 0.8,
            "code_recall_at_10": 0.85,
            "code_mrr": 0.7,
            "context_recall_at_5": 0.8,
            "context_recall_at_10": 0.9,
            "context_mrr": 0.85,
            "context_ndcg_at_10": 0.88,
        },
        "time": {
            operation: {"p50_ms": 1.0, "p95_ms": 2.0, "max_ms": 3.0}
            for operation in (
                "memory_ingest",
                "memory_search",
                "context_build",
                "code_explore",
                "capture_ingest",
            )
        },
        "consumption": {"peak_rss_mb": 100.0, "database_mb": 1.0},
        "failures": {"total": 5, "degraded_gracefully": 2, "rejected_cleanly": 3, "crashed": 0},
    }
    return build_report(
        generated_at="2026-02-03T12:00:00+00:00",
        machine={"cpu": "test-cpu", "mem": 1024, "python": "3.12.0"},
        embedding_mode=embedding_mode,
        summary=summary,
        details={"quick": quick},
    )


def test_baseline_document_stores_mode_quick_and_is_deterministic() -> None:
    report = _complete_report(quick=True, embedding_mode="local_onnx")
    document = baseline_document(report)
    assert document["embedding_mode"] == "local_onnx"
    assert document["quick"] is True
    assert document["summary"] == report["summary"]
    rendered = render_baseline_json(document)
    assert rendered == render_baseline_json(document)
    assert json.loads(rendered) == document


def test_baseline_validation_rejects_incomplete_and_corrupt_documents(
    tmp_path: Path,
) -> None:
    path = tmp_path / "baseline.json"
    valid = baseline_document(_complete_report())
    path.write_text(render_baseline_json(valid), encoding="utf-8")
    assert load_baseline_document(path) == valid

    cases = []
    missing_quality = json.loads(json.dumps(valid))
    del missing_quality["summary"]["quality"]
    cases.append(missing_quality)
    missing_metric = json.loads(json.dumps(valid))
    del missing_metric["summary"]["quality"]["context_mrr"]
    cases.append(missing_metric)
    missing_time_stats = json.loads(json.dumps(valid))
    del missing_time_stats["summary"]["time"]["memory_ingest"]["p50_ms"]
    cases.append(missing_time_stats)
    unknown_operation = json.loads(json.dumps(valid))
    del unknown_operation["summary"]["time"]["capture_ingest"]
    cases.append(unknown_operation)
    missing_failure_key = json.loads(json.dumps(valid))
    del missing_failure_key["summary"]["failures"]["rejected_cleanly"]
    cases.append(missing_failure_key)
    bad_numeric = json.loads(json.dumps(valid))
    bad_numeric["summary"]["failures"]["crashed"] = True
    cases.append(bad_numeric)
    missing_quick = json.loads(json.dumps(valid))
    del missing_quick["quick"]
    cases.append(missing_quick)
    missing_mode = json.loads(json.dumps(valid))
    del missing_mode["embedding_mode"]
    cases.append(missing_mode)

    for corrupted in cases:
        path.write_text(json.dumps(corrupted), encoding="utf-8")
        assert load_baseline_document(path) is None

    path.write_text("NaN", encoding="utf-8")
    assert load_baseline_document(path) is None


def test_comparison_does_not_silently_skip_absent_sections() -> None:
    report = _complete_report()
    baseline = baseline_document(report)
    incomplete = json.loads(json.dumps(baseline))
    del incomplete["summary"]["time"]
    regressions = compare_to_baseline(report["summary"], incomplete)
    assert any("time" in item for item in regressions)

    missing_quality = json.loads(json.dumps(baseline))
    del missing_quality["summary"]["quality"]["memory_mrr"]
    regressions = compare_to_baseline(report["summary"], missing_quality)
    assert any("quality.memory_mrr" in item for item in regressions)
