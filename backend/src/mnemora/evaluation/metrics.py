"""Pure metric and latency aggregation helpers for the evaluation harness."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

from mnemora.retrieval.quality import mean_metrics, query_metrics


def percentile(values: Sequence[float], p: float) -> float:
    """Return the p-th percentile with linear interpolation over sorted values."""
    if not values:
        raise ValueError("percentile requires at least one value")
    if isinstance(p, bool) or not (0.0 <= float(p) <= 100.0):
        raise ValueError(f"percentile must be between 0 and 100, got {p}")
    ordered = sorted(float(value) for value in values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * (float(p) / 100.0)
    lower = math.floor(rank)
    upper = math.ceil(rank)
    if lower == upper:
        return ordered[lower]
    weight = rank - lower
    return ordered[lower] * (1.0 - weight) + ordered[upper] * weight


def latency_stats(samples_seconds: Sequence[float], *, warmup: int = 0) -> dict[str, float]:
    """Summarize latencies in milliseconds after discarding the warm-up samples."""
    if warmup < 0:
        raise ValueError("warmup must be non-negative")
    if warmup >= len(samples_seconds):
        raise ValueError("latency_stats requires at least one sample after warm-up")
    kept = [float(value) * 1000.0 for value in samples_seconds[warmup:]]
    return {
        "p50_ms": round(percentile(kept, 50), 4),
        "p95_ms": round(percentile(kept, 95), 4),
        "max_ms": round(max(kept), 4),
    }


def retrieval_metrics(
    cases: Sequence[tuple[Sequence[str], Mapping[str, int]]],
    *,
    recall_ks: Sequence[int] = (5, 10),
    ndcg_k: int = 10,
) -> dict[str, float]:
    """Average judged-query Recall@K, MRR and nDCG@K over ranked document ids."""
    per_query = [
        query_metrics(ranked_ids, relevance, recall_ks=recall_ks, ndcg_k=ndcg_k)
        for ranked_ids, relevance in cases
    ]
    averaged = mean_metrics(per_query, recall_ks=recall_ks, ndcg_k=ndcg_k)
    keys = [f"recall@{k}" for k in recall_ks] + ["mrr", f"ndcg@{ndcg_k}"]
    return {key: averaged[key] for key in keys}
