"""Retrieval quality and cross-runtime vector agreement on the synthetic D8 corpus.

Run from the repository root or backend/:
    uv run --project backend --extra embeddings python backend/benchmarks/run_quality_benchmark.py
"""

from __future__ import annotations

import argparse
import gc
import json
import math
import time
from collections import defaultdict
from typing import Any

import numpy as np
from embedding_common import (
    DEFAULT_MAX_LENGTH,
    DEFAULT_THREADS,
    RUNTIME_ORDER,
    EmbeddingPipeline,
    create_runtime,
    default_model_dir,
    load_corpus,
    load_tokenizer,
    runtime_info,
)

BATCH_SIZE = 32


def _gain(relevance: int) -> float:
    return float((2**relevance) - 1) if relevance > 0 else 0.0


def metrics_for_queries(
    doc_ids: list[str],
    doc_vectors: np.ndarray,
    queries: list[dict[str, Any]],
    query_vectors: np.ndarray,
) -> dict[str, float]:
    if not queries:
        return {"recall@5": 0.0, "recall@10": 0.0, "mrr": 0.0, "ndcg@10": 0.0}
    scores_matrix = query_vectors @ doc_vectors.T
    recalls_5: list[float] = []
    recalls_10: list[float] = []
    reciprocal_ranks: list[float] = []
    ndcgs: list[float] = []
    for row, query in enumerate(queries):
        relevance: dict[str, int] = query["relevance"]
        relevant_total = sum(1 for value in relevance.values() if value > 0)
        order = np.argsort(-scores_matrix[row], kind="stable")
        ranked_ids = [doc_ids[int(index)] for index in order]
        recalled_5 = sum(1 for doc_id in ranked_ids[:5] if relevance.get(doc_id, 0) > 0)
        recalled_10 = sum(1 for doc_id in ranked_ids[:10] if relevance.get(doc_id, 0) > 0)
        recalls_5.append(recalled_5 / relevant_total)
        recalls_10.append(recalled_10 / relevant_total)
        reciprocal_ranks.append(
            next(
                (
                    1.0 / (rank + 1)
                    for rank, doc_id in enumerate(ranked_ids)
                    if relevance.get(doc_id, 0) > 0
                ),
                0.0,
            )
        )
        dcg = sum(
            _gain(relevance.get(doc_id, 0)) / math.log2(rank + 2)
            for rank, doc_id in enumerate(ranked_ids[:10])
        )
        ideal_labels = sorted((value for value in relevance.values() if value > 0), reverse=True)[
            :10
        ]
        idcg = sum(_gain(label) / math.log2(rank + 2) for rank, label in enumerate(ideal_labels))
        ndcgs.append(dcg / idcg if idcg > 0 else 0.0)
    return {
        "recall@5": round(float(np.mean(recalls_5)), 4),
        "recall@10": round(float(np.mean(recalls_10)), 4),
        "mrr": round(float(np.mean(reciprocal_ranks)), 4),
        "ndcg@10": round(float(np.mean(ndcgs)), 4),
    }


def metrics_by_language(
    doc_ids: list[str],
    doc_vectors: np.ndarray,
    queries: list[dict[str, Any]],
    query_vectors: np.ndarray,
) -> dict[str, dict[str, float]]:
    grouped: dict[str, list[int]] = defaultdict(list)
    for index, query in enumerate(queries):
        grouped[str(query["lang"])].append(index)
    result: dict[str, dict[str, float]] = {}
    for lang in sorted(grouped):
        indices = grouped[lang]
        selected_queries = [queries[i] for i in indices]
        selected_vectors = query_vectors[indices]
        result[lang] = metrics_for_queries(doc_ids, doc_vectors, selected_queries, selected_vectors)
    return result


def encode_in_batches(pipeline: EmbeddingPipeline, texts: list[str]) -> np.ndarray:
    chunks: list[np.ndarray] = []
    for start in range(0, len(texts), BATCH_SIZE):
        vectors, _ = pipeline.encode(texts[start : start + BATCH_SIZE], DEFAULT_MAX_LENGTH)
        chunks.append(vectors)
    return np.vstack(chunks)


def top10_sets(
    doc_ids: list[str], doc_vectors: np.ndarray, query_vectors: np.ndarray
) -> list[set[str]]:
    scores_matrix = query_vectors @ doc_vectors.T
    result: list[set[str]] = []
    for row in range(len(query_vectors)):
        order = np.argsort(-scores_matrix[row], kind="stable")[:10]
        result.append({doc_ids[int(index)] for index in order})
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--threads", type=int, default=DEFAULT_THREADS)
    args = parser.parse_args()

    manifest, model_dir = default_model_dir()
    documents, queries = load_corpus()
    doc_ids = [str(doc["id"]) for doc in documents]
    doc_texts = [str(doc["text"]) for doc in documents]
    query_texts = [str(query["text"]) for query in queries]

    tokenizer = load_tokenizer(model_dir)
    vectors_by_runtime: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    runtime_results: dict[str, dict[str, Any]] = {}

    for runtime_name in RUNTIME_ORDER:
        load_start = time.perf_counter()
        runtime = create_runtime(runtime_name, model_dir, args.threads)
        load_s = time.perf_counter() - load_start
        pipeline = EmbeddingPipeline(tokenizer, runtime)
        doc_vectors = encode_in_batches(pipeline, doc_texts)
        query_vectors = encode_in_batches(pipeline, query_texts)
        norms = np.linalg.norm(np.vstack([doc_vectors, query_vectors]), axis=1)
        max_norm_error = float(np.max(np.abs(norms - 1.0)))
        if doc_vectors.shape != (len(documents), manifest.dimensions):
            raise RuntimeError(
                f"{runtime_name} returned doc shape {doc_vectors.shape}, "
                f"expected ({len(documents)}, {manifest.dimensions})"
            )
        if max_norm_error > 1e-3:
            raise RuntimeError(f"{runtime_name} L2 norm error too high: {max_norm_error}")
        vectors_by_runtime[runtime_name] = (doc_vectors, query_vectors)
        info = runtime_info(runtime_name, args.threads)
        info.update(
            {
                "load_s": round(load_s, 3),
                "verification": {
                    "dimensions": int(doc_vectors.shape[1]),
                    "max_l2_norm_error": round(max_norm_error, 8),
                },
                "metrics": {
                    "overall": metrics_for_queries(doc_ids, doc_vectors, queries, query_vectors),
                    "by_lang": metrics_by_language(doc_ids, doc_vectors, queries, query_vectors),
                },
            }
        )
        runtime_results[runtime_name] = info
        del pipeline, runtime
        gc.collect()

    agreements: list[dict[str, Any]] = []
    for i, runtime_a in enumerate(RUNTIME_ORDER):
        doc_a, query_a = vectors_by_runtime[runtime_a]
        top_a = top10_sets(doc_ids, doc_a, query_a)
        for runtime_b in RUNTIME_ORDER[i + 1 :]:
            doc_b, query_b = vectors_by_runtime[runtime_b]
            cosines = np.sum(np.vstack([doc_a, query_a]) * np.vstack([doc_b, query_b]), axis=1)
            top_b = top10_sets(doc_ids, doc_b, query_b)
            overlaps = [
                len(set_a & set_b) / 10.0 for set_a, set_b in zip(top_a, top_b, strict=True)
            ]
            agreements.append(
                {
                    "runtime_a": runtime_a,
                    "runtime_b": runtime_b,
                    "samples": len(cosines),
                    "mean_cosine": round(float(np.mean(cosines)), 5),
                    "min_cosine": round(float(np.min(cosines)), 5),
                    "p05_cosine": round(float(np.percentile(cosines, 5)), 5),
                    "top10_overlap": round(float(np.mean(overlaps)), 4),
                }
            )

    docs_by_lang: dict[str, int] = defaultdict(int)
    for doc in documents:
        docs_by_lang[str(doc["lang"])] += 1
    queries_by_lang: dict[str, int] = defaultdict(int)
    for query in queries:
        queries_by_lang[str(query["lang"])] += 1

    output = {
        "manifest_revision": manifest.revision,
        "corpus": {
            "documents": len(documents),
            "queries": len(queries),
            "documents_by_lang": dict(sorted(docs_by_lang.items())),
            "queries_by_lang": dict(sorted(queries_by_lang.items())),
        },
        "runtimes": runtime_results,
        "agreement": agreements,
    }
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
