"""Scale benchmark for the SQLite-Vector adapter (S8, S10; D9).

Runs one size per invocation so peak RSS and timeout are attributable:

    timeout 900 backend/.venv/bin/python \
        backend/benchmarks/run_vector_scale_benchmark.py --size 10000

Vectors are fixed-seed random float32 384-d unit vectors inserted through the
real `SqliteEmbeddingVectorStore`. The script records insert time, exact top-10
query latency p50/p95 over at least 50 queries, peak RSS, DB file size and
verifies sample queries against a numpy brute-force cosine reference.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import resource
import sqlite3
import tempfile
import time
from pathlib import Path
from typing import Any

import numpy as np

from mnemora.embeddings.fake import FAKE_PROFILE
from mnemora.embeddings.profile import EMBEDDING_DIMENSIONS, EmbeddingProfile
from mnemora.embeddings.vectors import EmbeddingVector
from mnemora.infra.sqlite.connection import connect, transaction
from mnemora.infra.sqlite.embedding_vectors import SqliteEmbeddingVectorStore
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.infra.sqlite.sqlite_vector import vector_version

DEFAULT_SEED = 20260203
DEFAULT_QUERIES = 60
DEFAULT_SAMPLE_QUERIES = 10
PROJECT_ID = "bench"
TENANT_ID = "default"


def _meminfo_mib() -> dict[str, float]:
    values: dict[str, float] = {}
    for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
        key, _, rest = line.partition(":")
        if key in {"MemTotal", "MemFree", "MemAvailable"}:
            values[key] = round(int(rest.split()[0]) / 1024.0, 1)
    return values


def _cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def _peak_rss_mib() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 1)


def _profile() -> EmbeddingProfile:
    return FAKE_PROFILE


def _unit_vectors(count: int, *, rng: np.random.Generator) -> np.ndarray:
    raw = rng.standard_normal((count, EMBEDDING_DIMENSIONS), dtype=np.float32)
    norms = np.linalg.norm(raw, axis=1, keepdims=True)
    return (raw / np.maximum(norms, 1e-12)).astype(np.float32)


def _embedding_vector(profile: EmbeddingProfile, values: np.ndarray) -> EmbeddingVector:
    return EmbeddingVector(
        profile_id=profile.profile_id,
        values=tuple(float(value) for value in values),
        dimensions=EMBEDDING_DIMENSIONS,
    )


def _memory_id(index: int) -> str:
    return f"bench-memory-{index:06d}"


def _version_id(index: int) -> str:
    return f"bench-version-{index:06d}"


def _seed_memory_rows(connection: sqlite3.Connection, count: int) -> None:
    now = "2026-01-01T00:00:00+00:00"
    with transaction(connection):
        connection.executemany(
            """
            INSERT INTO memory_items (
                id, tenant_id, project_id, memory_type, state, confidence,
                content_hash, current_version_id, created_at, updated_at
            ) VALUES (?, ?, ?, 'PROJECT_MEMORY', 'ACTIVE', 'MEDIUM', ?, NULL, ?, ?)
            """,
            (
                (_memory_id(i), TENANT_ID, PROJECT_ID, f"hash-{i:06d}", now, now)
                for i in range(count)
            ),
        )
        connection.executemany(
            """
            INSERT INTO memory_versions (
                id, tenant_id, project_id, memory_id, version_number,
                content, content_hash, actor, created_at
            ) VALUES (?, ?, ?, ?, 1, ?, ?, 'benchmark', ?)
            """,
            (
                (
                    _version_id(i),
                    TENANT_ID,
                    PROJECT_ID,
                    _memory_id(i),
                    f"benchmark content {i}",
                    f"hash-{i:06d}",
                    now,
                )
                for i in range(count)
            ),
        )
        connection.executemany(
            "UPDATE memory_items SET current_version_id = ? WHERE id = ?",
            ((_version_id(i), _memory_id(i)) for i in range(count)),
        )


def _insert_vectors(
    connection: sqlite3.Connection,
    store: SqliteEmbeddingVectorStore,
    profile: EmbeddingProfile,
    vectors: np.ndarray,
) -> float:
    start = time.perf_counter()
    with transaction(connection):
        for index in range(vectors.shape[0]):
            store.upsert(
                memory_version_id=_version_id(index),
                vector=_embedding_vector(profile, vectors[index]),
                profile=profile,
            )
    return time.perf_counter() - start


def _db_sizes(database_path: Path) -> dict[str, int]:
    def size(path: Path) -> int:
        return path.stat().st_size if path.exists() else 0

    return {
        "db_file_bytes": size(database_path),
        "wal_file_bytes": size(database_path.with_name(database_path.name + "-wal")),
        "shm_file_bytes": size(database_path.with_name(database_path.name + "-shm")),
    }


def _brute_force_top10(
    vectors: np.ndarray, query: np.ndarray, ids: list[str]
) -> tuple[list[str], np.ndarray]:
    scores = vectors @ query
    order = np.lexsort((np.asarray(ids), -scores))[:10]
    return [ids[int(index)] for index in order], scores[order]


def _verify_sample_queries(
    store: SqliteEmbeddingVectorStore,
    profile: EmbeddingProfile,
    vectors: np.ndarray,
    query_vectors: np.ndarray,
    sample_count: int,
) -> dict[str, Any]:
    ids = [_version_id(index) for index in range(vectors.shape[0])]
    checked = min(sample_count, query_vectors.shape[0])
    max_score_diff = 0.0
    for sample_index in range(checked):
        query = query_vectors[sample_index]
        hits = store.search(
            query_vector=_embedding_vector(profile, query),
            profile=profile,
            tenant_id=TENANT_ID,
            project_id=PROJECT_ID,
            limit=10,
        )
        actual_ids = [hit.memory_version_id for hit in hits]
        expected_ids, expected_scores = _brute_force_top10(vectors, query, ids)
        if actual_ids != expected_ids:
            raise RuntimeError(
                f"query {sample_index}: vector store top-10 {actual_ids} "
                f"!= numpy reference {expected_ids}"
            )
        for hit, expected_score in zip(hits, expected_scores, strict=True):
            max_score_diff = max(max_score_diff, abs(hit.score - float(expected_score)))
    if max_score_diff > 1e-4:
        raise RuntimeError(f"score drift {max_score_diff:.6g} exceeds 1e-4 tolerance")
    return {
        "sample_queries_checked": checked,
        "exact_top10_order_match": True,
        "max_abs_score_diff": round(max_score_diff, 8),
    }


def _measure_query_latency(
    store: SqliteEmbeddingVectorStore,
    profile: EmbeddingProfile,
    query_vectors: np.ndarray,
) -> dict[str, float | int]:
    for index in range(min(3, query_vectors.shape[0])):
        store.search(
            query_vector=_embedding_vector(profile, query_vectors[index]),
            profile=profile,
            tenant_id=TENANT_ID,
            project_id=PROJECT_ID,
            limit=10,
        )
    samples_ms: list[float] = []
    for query in query_vectors:
        start = time.perf_counter()
        store.search(
            query_vector=_embedding_vector(profile, query),
            profile=profile,
            tenant_id=TENANT_ID,
            project_id=PROJECT_ID,
            limit=10,
        )
        samples_ms.append((time.perf_counter() - start) * 1000.0)
    values = np.asarray(samples_ms, dtype=np.float64)
    return {
        "queries": int(values.size),
        "p50_ms": round(float(np.percentile(values, 50)), 3),
        "p95_ms": round(float(np.percentile(values, 95)), 3),
        "mean_ms": round(float(np.mean(values)), 3),
        "min_ms": round(float(np.min(values)), 3),
        "max_ms": round(float(np.max(values)), 3),
    }


def run_size(size: int, *, seed: int, queries: int, sample_queries: int) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    vectors = _unit_vectors(size, rng=rng)
    query_vectors = _unit_vectors(queries, rng=rng)
    profile = _profile()
    started = time.perf_counter()

    with tempfile.TemporaryDirectory(prefix="mnemora-vector-bench-") as temp_dir:
        database_path = Path(temp_dir) / "vectors.db"
        connection = connect(database_path, busy_timeout_ms=5000)
        try:
            apply_migrations(connection)
            store = SqliteEmbeddingVectorStore(connection)
            extension_version = vector_version(connection)
            seed_start = time.perf_counter()
            _seed_memory_rows(connection, size)
            seed_seconds = time.perf_counter() - seed_start
            insert_seconds = _insert_vectors(connection, store, profile, vectors)
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            sizes = _db_sizes(database_path)
            latency = _measure_query_latency(store, profile, query_vectors)
            verification = _verify_sample_queries(
                store, profile, vectors, query_vectors, sample_queries
            )
            total_seconds = time.perf_counter() - started
            result: dict[str, Any] = {
                "size": size,
                "dimensions": EMBEDDING_DIMENSIONS,
                "profile_id": profile.profile_id,
                "seed": seed,
                "seed_seconds": round(seed_seconds, 3),
                "insert_seconds": round(insert_seconds, 3),
                "insert_vectors_per_s": round(size / insert_seconds, 2),
                "query_latency": latency,
                "verification": verification,
                "db_file_bytes": sizes["db_file_bytes"],
                "db_file_mib": round(sizes["db_file_bytes"] / (1024.0 * 1024.0), 2),
                "wal_file_bytes": sizes["wal_file_bytes"],
                "shm_file_bytes": sizes["shm_file_bytes"],
                "peak_rss_mib": _peak_rss_mib(),
                "total_seconds": round(total_seconds, 3),
                "sqlite_vector_version": extension_version,
                "machine": {
                    "cpu_model": _cpu_model(),
                    "logical_cpus": os.cpu_count(),
                    "ram_mib": _meminfo_mib(),
                    "os": platform.platform(),
                    "python": platform.python_version(),
                    "sqlite": sqlite3.sqlite_version,
                    "numpy": np.__version__,
                },
            }
        finally:
            connection.close()
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", type=int, required=True)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--queries", type=int, default=DEFAULT_QUERIES)
    parser.add_argument("--sample-queries", type=int, default=DEFAULT_SAMPLE_QUERIES)
    args = parser.parse_args()
    if args.size < 1:
        raise SystemExit("--size must be positive")
    if args.queries < 50:
        raise SystemExit("--queries must be at least 50")
    result = run_size(
        args.size,
        seed=args.seed,
        queries=args.queries,
        sample_queries=args.sample_queries,
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
