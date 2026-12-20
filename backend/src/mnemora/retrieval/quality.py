"""Pure retrieval quality metrics over judged relevance labels (S10, D8).

Graded relevance follows the D8 benchmark format: each query maps document ids
to positive integer grades. Rankings are document-id lists ordered by score;
`rank_document_ids` resolves score ties stably by input order.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

DEFAULT_RECALL_KS = (5, 10)
DEFAULT_NDCG_K = 10


def gain(relevance: int) -> float:
    """Exponential gain used by the D8 nDCG definition."""
    return float((2**relevance) - 1) if relevance > 0 else 0.0


def _require_positive_k(k: int) -> None:
    if isinstance(k, bool) or k < 1:
        raise ValueError(f"k must be a positive integer, got {k}")


def rank_document_ids(doc_ids: Sequence[str], scores: Sequence[float]) -> list[str]:
    """Order document ids by descending score, keeping input order on ties."""
    if len(doc_ids) != len(scores):
        raise ValueError(
            f"doc_ids and scores must have the same length, got {len(doc_ids)} and {len(scores)}"
        )
    order = sorted(range(len(doc_ids)), key=lambda index: (-scores[index], index))
    return [doc_ids[index] for index in order]


def recall_at_k(ranked_ids: Sequence[str], relevance: Mapping[str, int], k: int) -> float:
    """Fraction of all relevant documents present in the top k ranking."""
    _require_positive_k(k)
    relevant_total = sum(1 for value in relevance.values() if value > 0)
    if relevant_total == 0:
        return 0.0
    hits = sum(1 for doc_id in ranked_ids[:k] if relevance.get(doc_id, 0) > 0)
    return hits / relevant_total


def reciprocal_rank(ranked_ids: Sequence[str], relevance: Mapping[str, int]) -> float:
    """Reciprocal rank of the first relevant document, or zero when absent."""
    for rank, doc_id in enumerate(ranked_ids, start=1):
        if relevance.get(doc_id, 0) > 0:
            return 1.0 / rank
    return 0.0


def ndcg_at_k(ranked_ids: Sequence[str], relevance: Mapping[str, int], k: int = 10) -> float:
    """Normalized discounted cumulative gain at k over graded relevance labels."""
    _require_positive_k(k)
    dcg = sum(
        gain(relevance.get(doc_id, 0)) / math.log2(rank + 1)
        for rank, doc_id in enumerate(ranked_ids[:k], start=1)
    )
    ideal_labels = sorted((value for value in relevance.values() if value > 0), reverse=True)[:k]
    if not ideal_labels:
        return 0.0
    idcg = sum(
        gain(label) / math.log2(rank + 1) for rank, label in enumerate(ideal_labels, start=1)
    )
    return dcg / idcg if idcg > 0 else 0.0


def query_metrics(
    ranked_ids: Sequence[str],
    relevance: Mapping[str, int],
    *,
    recall_ks: Sequence[int] = DEFAULT_RECALL_KS,
    ndcg_k: int = DEFAULT_NDCG_K,
) -> dict[str, float]:
    """Compute Recall@K, MRR and nDCG@K for one judged query."""
    metrics = {f"recall@{k}": recall_at_k(ranked_ids, relevance, k) for k in recall_ks}
    metrics["mrr"] = reciprocal_rank(ranked_ids, relevance)
    metrics[f"ndcg@{ndcg_k}"] = ndcg_at_k(ranked_ids, relevance, ndcg_k)
    return metrics


def mean_metrics(
    per_query: Sequence[Mapping[str, float]],
    *,
    recall_ks: Sequence[int] = DEFAULT_RECALL_KS,
    ndcg_k: int = DEFAULT_NDCG_K,
) -> dict[str, float]:
    """Average per-query metric mappings, returning zeros for an empty batch."""
    keys = [f"recall@{k}" for k in recall_ks] + ["mrr", f"ndcg@{ndcg_k}"]
    if not per_query:
        return {key: 0.0 for key in keys}
    return {key: sum(item[key] for item in per_query) / len(per_query) for key in keys}
