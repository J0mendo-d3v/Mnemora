"""Unit tests for pure retrieval quality metrics (S10, D8)."""

from __future__ import annotations

import math

import pytest

from mnemora.retrieval.quality import (
    mean_metrics,
    ndcg_at_k,
    query_metrics,
    rank_document_ids,
    recall_at_k,
    reciprocal_rank,
)


def test_graded_metrics_match_hand_computed_values() -> None:
    ranked = ["d1", "d2", "d3", "d4", "d5", "d6"]
    relevance = {"d2": 2, "d4": 1, "d9": 2}

    assert recall_at_k(ranked, relevance, 5) == pytest.approx(2 / 3)
    assert recall_at_k(ranked, relevance, 10) == pytest.approx(2 / 3)
    assert reciprocal_rank(ranked, relevance) == pytest.approx(1 / 2)

    dcg = 3 / math.log2(3) + 1 / math.log2(5)
    idcg = 3 / math.log2(2) + 3 / math.log2(3) + 1 / math.log2(4)
    assert ndcg_at_k(ranked, relevance, 10) == pytest.approx(dcg / idcg)

    metrics = query_metrics(ranked, relevance)
    assert metrics == pytest.approx(
        {
            "recall@5": 2 / 3,
            "recall@10": 2 / 3,
            "mrr": 1 / 2,
            "ndcg@10": dcg / idcg,
        }
    )


def test_no_relevant_documents_scores_zero() -> None:
    ranked = ["d1", "d2"]

    assert recall_at_k(ranked, {}, 5) == 0.0
    assert recall_at_k(ranked, {"d1": 0}, 5) == 0.0
    assert reciprocal_rank(ranked, {}) == 0.0
    assert ndcg_at_k(ranked, {}, 10) == 0.0
    assert query_metrics(ranked, {}) == {
        "recall@5": 0.0,
        "recall@10": 0.0,
        "mrr": 0.0,
        "ndcg@10": 0.0,
    }


def test_k_larger_than_ranking_is_bounded_by_available_documents() -> None:
    ranked = ["a"]
    relevance = {"a": 2, "b": 1}

    assert recall_at_k(ranked, relevance, 5) == pytest.approx(1 / 2)
    assert recall_at_k(ranked, relevance, 10) == pytest.approx(1 / 2)
    assert reciprocal_rank(ranked, relevance) == 1.0

    idcg = 3 / math.log2(2) + 1 / math.log2(3)
    assert ndcg_at_k(ranked, relevance, 10) == pytest.approx(3 / idcg)


def test_ties_keep_input_order_stable_when_ranking() -> None:
    assert rank_document_ids(["a", "b", "c", "d"], [0.5, 0.9, 0.5, 0.9]) == [
        "b",
        "d",
        "a",
        "c",
    ]
    assert rank_document_ids([], []) == []
    with pytest.raises(ValueError):
        rank_document_ids(["a"], [0.1, 0.2])


def test_metrics_reject_non_positive_k() -> None:
    with pytest.raises(ValueError):
        recall_at_k(["a"], {"a": 1}, 0)
    with pytest.raises(ValueError):
        ndcg_at_k(["a"], {"a": 1}, 0)


def test_mean_metrics_averages_and_handles_empty_batch() -> None:
    averaged = mean_metrics(
        [
            {"recall@5": 1.0, "recall@10": 1.0, "mrr": 1.0, "ndcg@10": 1.0},
            {"recall@5": 0.0, "recall@10": 0.5, "mrr": 0.5, "ndcg@10": 0.25},
        ]
    )
    assert averaged == pytest.approx(
        {"recall@5": 0.5, "recall@10": 0.75, "mrr": 0.75, "ndcg@10": 0.625}
    )
    assert mean_metrics([]) == {
        "recall@5": 0.0,
        "recall@10": 0.0,
        "mrr": 0.0,
        "ndcg@10": 0.0,
    }


def test_ndcg_truncates_at_k() -> None:
    ranked = ["irrelevant", "relevant"]
    relevance = {"relevant": 1}

    assert ndcg_at_k(ranked, relevance, 1) == 0.0
    assert ndcg_at_k(ranked, relevance, 2) == pytest.approx(1 / math.log2(3))
