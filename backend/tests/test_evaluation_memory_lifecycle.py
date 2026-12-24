"""Behavior tests for the memory lifecycle evaluation cases and defaults baseline (S13)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from mnemora.curator.relations import NEAR_DUPLICATE_THRESHOLD
from mnemora.evaluation import harness
from mnemora.evaluation.isolation import isolated_workspace
from mnemora.evaluation.memory_lifecycle import (
    DEFAULTS_BASELINE,
    evaluate_memory_lifecycle,
    load_corpus,
)
from mnemora.evaluation.report import (
    baseline_document,
    build_report,
    compare_to_baseline,
    render_markdown,
    render_report_json,
    validate_baseline_document,
)
from mnemora.evaluation.support import ingest_memory, open_eval_database
from mnemora.memory.feedback import FEEDBACK_RANK_CAP, SIGNAL_HALF_LIFE_DAYS
from mnemora.retrieval.session_index import SESSION_INDEX_CHAR_LIMIT

LIFECYCLE_QUALITY_KEYS = (
    "replaced_fact_current_share",
    "as_of_accuracy",
    "conflict_detection_recall",
    "conflict_specificity",
    "anchor_focus_recall",
    "feedback_ranking_accuracy",
)
_REPORT_OPERATIONS = (
    "memory_ingest",
    "memory_search",
    "context_build",
    "code_explore",
    "capture_ingest",
)
_REPORT_QUALITY = {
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
}


@pytest.fixture(scope="module")
def evaluated() -> tuple[dict[str, float], dict[str, Any]]:
    with isolated_workspace() as workspace:
        return evaluate_memory_lifecycle(workspace)


def test_replaced_facts_return_only_the_current_fact(
    evaluated: tuple[dict[str, float], dict[str, Any]],
) -> None:
    summary, details = evaluated
    replaced = details["replaced_facts"]
    assert summary["replaced_fact_current_share"] == 1.0
    assert replaced["cases"] == len(load_corpus().replaced_facts)
    assert replaced["current_answers"] == replaced["cases"]
    assert replaced["closed_answers"] == 0
    assert all(case["current"] for case in replaced["per_case"])
    assert all(case["context_current_only"] for case in replaced["per_case"])
    assert any(case["returned_to_earlier_fact"] for case in replaced["per_case"])


def test_as_of_questions_answer_the_fact_true_at_that_date(
    evaluated: tuple[dict[str, float], dict[str, Any]],
) -> None:
    summary, details = evaluated
    as_of = details["as_of"]
    corpus = load_corpus()
    assert summary["as_of_accuracy"] == 1.0
    assert as_of["questions"] == len(corpus.as_of_questions)
    assert as_of["correct"] == len(corpus.as_of_questions)
    assert all(question["matched"] for question in as_of["per_question"])
    assert {question["position"] for question in as_of["per_question"]} == {
        "before",
        "during",
        "after",
    }


def test_conflicts_report_detected_pairs_and_false_alerts(
    evaluated: tuple[dict[str, float], dict[str, Any]],
) -> None:
    summary, details = evaluated
    conflicts = details["conflicts"]
    corpus = load_corpus()
    related = [pair for pair in corpus.conflicts if pair.label == "related"]
    unrelated = [pair for pair in corpus.conflicts if pair.label == "unrelated"]
    assert conflicts["related_total"] == len(related)
    assert conflicts["unrelated_total"] == len(unrelated)
    assert conflicts["false_alerts"] == sum(
        1 for pair in corpus.conflicts if pair.label == "unrelated" and pair.expected_detection
    )
    assert conflicts["missed"] == sum(
        1 for pair in corpus.conflicts if pair.label == "related" and not pair.expected_detection
    )
    assert summary["conflict_detection_recall"] == pytest.approx(
        (len(related) - conflicts["missed"]) / len(related)
    )
    assert summary["conflict_specificity"] == pytest.approx(
        1.0 - conflicts["false_alerts"] / len(unrelated)
    )
    assert conflicts["proposals_created"] == conflicts["detected"]
    assert all(pair["detected"] is pair["expected_detection"] for pair in conflicts["per_pair"])
    assert all(
        pair["suggestion"] == pair["expected_suggestion"]
        for pair in conflicts["per_pair"]
        if pair["detected"] and pair["label"] == "related"
    )


def test_anchors_measure_memories_per_file_and_focus_recall(
    evaluated: tuple[dict[str, float], dict[str, Any]],
) -> None:
    summary, details = evaluated
    anchors = details["anchors"]
    corpus = load_corpus()
    assert summary["anchor_focus_recall"] == 1.0
    assert anchors["files"] == len(corpus.anchors.files)
    assert anchors["memories"] == sum(len(item.memories) for item in corpus.anchors.files)
    per_file = {item["path"]: item for item in anchors["per_file"]}
    for item in corpus.anchors.files:
        assert per_file[item.path]["memories"] == len(item.memories)
        assert per_file[item.path]["surfaced"] == len(item.memories)
        assert per_file[item.path]["stale"] == 0
    assert (
        sum(per_file[item.path]["memories"] for item in corpus.anchors.files) == anchors["memories"]
    )


def test_session_index_cost_counts_characters_injected_and_times_used(
    evaluated: tuple[dict[str, float], dict[str, Any]],
) -> None:
    _summary, details = evaluated
    index = details["session_index"]
    corpus = load_corpus().session_index
    sessions = corpus.sessions
    assert index["char_limit"] == SESSION_INDEX_CHAR_LIMIT
    assert index["characters_injected"] <= SESSION_INDEX_CHAR_LIMIT
    rendered_chars = (
        len(index["header"])
        + sum(index["characters_by_item"].values())
        + index["footer_characters"]
        + index["items_rendered"]
        + (1 if index["footer_included"] else 0)
    )
    assert index["characters_injected"] == rendered_chars
    assert index["rendered_labels"]
    assert len(index["rendered_labels"]) == index["items_rendered"]
    assert set(index["characters_by_item"]) == set(index["rendered_labels"])
    assert index["injections"] == sum(1 + session.compactions for session in sessions)
    assert index["detail_lookups"] == sum(len(session.lookups) for session in sessions)
    assert index["detail_lookups_resolved"] == index["detail_lookups"]
    assert index["times_used"] == index["injections"] + index["detail_lookups_resolved"]
    assert index["items_available"] > index["items_rendered"]
    assert index["items_dropped"] == index["items_available"] - index["items_rendered"]
    assert index["candidates_as_count_only"] is True
    assert "candidato pendiente de revision" not in index["characters_by_item"]
    assert index["candidate_count"] == 1
    assert index["sessions"] == len(sessions)


def test_feedback_ranking_sanity_checks_preferred_order_and_cap(
    evaluated: tuple[dict[str, float], dict[str, Any]],
) -> None:
    summary, details = evaluated
    feedback = details["feedback"]
    assert summary["feedback_ranking_accuracy"] == 1.0
    assert feedback["preferred_expected"] == feedback["preferred_observed"]
    assert feedback["constraint_first"] is True
    assert feedback["cap_saturated"] == pytest.approx(FEEDBACK_RANK_CAP)
    assert feedback["half_life_days"] == SIGNAL_HALF_LIFE_DAYS
    weights = feedback["decayed_weights"]
    assert weights["0"] == pytest.approx(2.0)
    assert weights["30"] == pytest.approx(1.0)
    assert weights["90"] == pytest.approx(0.25)


def test_defaults_baseline_records_the_configured_values_with_measurements(
    evaluated: tuple[dict[str, float], dict[str, Any]],
) -> None:
    _summary, details = evaluated
    baseline = details["defaults_baseline"]
    assert DEFAULTS_BASELINE["s7_near_duplicate_threshold"] == NEAR_DUPLICATE_THRESHOLD == 0.55
    assert DEFAULTS_BASELINE["s8_session_index_char_limit"] == SESSION_INDEX_CHAR_LIMIT == 1500
    assert DEFAULTS_BASELINE["t16_feedback_cap"] == FEEDBACK_RANK_CAP == 2.0
    assert DEFAULTS_BASELINE["t16_feedback_half_life_days"] == SIGNAL_HALF_LIFE_DAYS == 30.0

    assert baseline["s7_near_duplicate_threshold"]["configured"] == 0.55
    measured_s7 = baseline["s7_near_duplicate_threshold"]["measured"]
    corpus_conflicts = load_corpus().conflicts
    assert measured_s7["lowest_detected_related"] == min(
        pair.reference_similarity
        for pair in corpus_conflicts
        if pair.label == "related" and pair.expected_detection and pair.reference_similarity
    )
    assert measured_s7["lowest_detected_related"] >= 0.55
    assert measured_s7["highest_missed_related"] < 0.55
    assert measured_s7["highest_unrelated"] == max(
        pair.reference_similarity
        for pair in corpus_conflicts
        if pair.label == "unrelated" and pair.reference_similarity is not None
    )
    assert measured_s7["related_detected"] == details["conflicts"]["detected_related"]
    assert measured_s7["related_missed"] == details["conflicts"]["missed"]
    assert measured_s7["false_alerts"] == details["conflicts"]["false_alerts"]

    assert baseline["s8_session_index_char_limit"]["configured"] == 1500
    measured_s8 = baseline["s8_session_index_char_limit"]["measured"]
    assert measured_s8["characters_injected"] == details["session_index"]["characters_injected"]
    assert measured_s8["characters_injected"] <= 1500
    assert measured_s8["items_dropped"] == details["session_index"]["items_dropped"]
    assert measured_s8["items_dropped"] >= 1
    assert measured_s8["times_used"] == details["session_index"]["times_used"]

    assert baseline["t16_feedback_cap"]["configured"] == 2.0
    assert baseline["t16_feedback_cap"]["measured"]["saturated_adjustment"] == pytest.approx(2.0)
    assert baseline["t16_feedback_half_life_days"]["configured"] == 30.0
    assert baseline["t16_feedback_half_life_days"]["measured"]["weight_day_30"] == pytest.approx(
        1.0
    )
    assert baseline["t16_feedback_half_life_days"]["measured"]["weight_day_90"] == pytest.approx(
        0.25
    )


def test_lifecycle_evaluation_is_deterministic() -> None:
    with isolated_workspace() as workspace:
        first_summary, first_details = evaluate_memory_lifecycle(workspace)
    with isolated_workspace() as workspace:
        second_summary, second_details = evaluate_memory_lifecycle(workspace)

    assert first_summary == second_summary
    assert json.dumps(first_details, sort_keys=True) == json.dumps(second_details, sort_keys=True)
    assert set(LIFECYCLE_QUALITY_KEYS) <= set(first_summary)


def test_report_carries_lifecycle_metrics_and_stays_baseline_compatible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with isolated_workspace() as workspace:
        summary, details = evaluate_memory_lifecycle(workspace)
    assert set(LIFECYCLE_QUALITY_KEYS) <= set(summary)

    base = build_report(
        generated_at="2026-02-03T12:00:00+00:00",
        machine={"cpu": "test-cpu", "mem": 1024, "python": "3.12.0"},
        embedding_mode="lexical_only",
        summary={
            "quality": {**_REPORT_QUALITY, **summary},
            "time": {
                operation: {"p50_ms": 1.0, "p95_ms": 2.0, "max_ms": 3.0}
                for operation in _REPORT_OPERATIONS
            },
            "consumption": {"peak_rss_mb": 100.0, "database_mb": 1.0},
            "failures": {
                "total": 5,
                "degraded_gracefully": 2,
                "rejected_cleanly": 3,
                "crashed": 0,
            },
        },
        details={"memory_lifecycle": details, "quick": False},
    )
    assert validate_baseline_document(baseline_document(base)) == []
    degraded = json.loads(json.dumps(base["summary"]))
    degraded["quality"]["as_of_accuracy"] = 0.5
    regressions = compare_to_baseline(degraded, baseline_document(base))
    assert any("quality.as_of_accuracy" in item for item in regressions)
    rendered = render_report_json(base)
    assert "NaN" not in rendered


def test_run_evaluation_merges_lifecycle_metrics_into_quality_and_details(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        harness,
        "evaluate_quality",
        lambda *args, **kwargs: ({"memory_mrr": 0.8}, {"stub": True}),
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

    result = harness.run_evaluation(
        quick=True,
        out_dir=tmp_path / "out",
        model_root=tmp_path / "no-model",
    )
    report = result.report
    assert report["summary"]["quality"]["memory_mrr"] == 0.8
    assert report["summary"]["quality"]["replaced_fact_current_share"] == 1.0
    assert report["summary"]["quality"]["as_of_accuracy"] == 1.0
    lifecycle = report["details"]["memory_lifecycle"]
    assert lifecycle["defaults_baseline"]["s7_near_duplicate_threshold"]["configured"] == 0.55
    assert lifecycle["defaults_baseline"]["s8_session_index_char_limit"]["configured"] == 1500
    assert lifecycle["session_index"]["characters_injected"] <= 1500
    assert lifecycle["session_index"]["times_used"] >= 1
    assert lifecycle["anchors"]["memories"] >= 1
    payload = json.loads(result.report_path.read_text(encoding="utf-8"))
    assert set(payload["details"]["memory_lifecycle"]) == set(lifecycle)


def test_render_markdown_includes_the_defaults_baseline_section(
    evaluated: tuple[dict[str, float], dict[str, Any]],
) -> None:
    summary, details = evaluated
    report = build_report(
        generated_at="2026-02-03T12:00:00+00:00",
        machine={"cpu": "test-cpu", "mem": 1024, "python": "3.12.0"},
        embedding_mode="lexical_only",
        summary={"quality": summary, "time": {}, "consumption": {}, "failures": {}},
        details={"memory_lifecycle": details},
    )
    rendered = render_markdown(report)
    assert "## Memory lifecycle defaults baseline" in rendered
    assert "`s7_near_duplicate_threshold` | 0.5500" in rendered
    assert "`s8_session_index_char_limit` | 1500.0000" in rendered
    assert "`t16_feedback_cap` | 2.0000" in rendered
    assert "`t16_feedback_half_life_days` | 30.0000" in rendered

    without_lifecycle = build_report(
        generated_at="2026-02-03T12:00:00+00:00",
        machine={"cpu": "test-cpu", "mem": 1024, "python": "3.12.0"},
        embedding_mode="lexical_only",
        summary={"quality": {}, "time": {}, "consumption": {}, "failures": {}},
        details={"failures": {"scenarios": []}},
    )
    assert "## Memory lifecycle defaults baseline" not in render_markdown(without_lifecycle)


def test_ingest_memory_helper_keeps_its_previous_defaults(
    tmp_path: Path,
) -> None:
    with isolated_workspace() as workspace:
        connection = open_eval_database(workspace.path("helper.db"), busy_timeout_ms=1000)
        try:
            result = ingest_memory(
                connection,
                tenant_id="eval-helper",
                project_id="proj-helper",
                content="la base de datos usa el diario WAL",
                observed_at=datetime(2027, 1, 1, 12, 0, tzinfo=UTC),
                idempotency_key="helper-default",
            )
            row = connection.execute(
                "SELECT kind, topic_key, valid_from FROM memory_items WHERE id = ?",
                (result.memory_id,),
            ).fetchone()
        finally:
            connection.close()
    assert row is not None
    assert row["kind"] == "fact"
    assert row["topic_key"] is None
    assert row["valid_from"] is None
