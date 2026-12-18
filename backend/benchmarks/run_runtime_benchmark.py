"""Benchmark ONNX FP32, ONNX INT8 and OpenVINO INT8 on the target CPU.

Run from the repository root or backend/:
    uv run --project backend --extra embeddings python backend/benchmarks/run_runtime_benchmark.py
"""

from __future__ import annotations

import argparse
import json
import resource
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
from embedding_common import (
    DEFAULT_MAX_LENGTH,
    DEFAULT_THREADS,
    RUNTIME_ORDER,
    EmbeddingPipeline,
    create_runtime,
    default_model_dir,
    load_tokenizer,
    runtime_info,
)

SHORT_TEXTS = [
    "Hola mundo, prueba corta de embeddings.",
    "The quick brown fox jumps over the lazy dog.",
    "SELECT id FROM users WHERE active = true;",
    "Resumen técnico de una consulta de recuperación.",
    "def add(a, b):\n    return a + b",
    "La base de datos guarda vectores de 384 dimensiones.",
    "A short English sentence about caching and HTTP ETags.",
    "SELECT COUNT(*) FROM tasks GROUP BY project_id;",
    "El sistema normaliza el texto con Unicode NFKC.",
    "async function load() { return await fetch(url); }",
    "Telemetry metrics and structured logs help debug requests.",
    "Los embeddings normalizados permiten usar producto punto.",
]

LONG_TEXT = (
    "En una arquitectura de recuperación semántica, cada documento se convierte en un vector "
    "denso que representa su contenido. El índice almacena los vectores normalizados y una "
    "consulta se compara con ellos mediante similitud coseno. Un buen runtime debe mantener "
    "baja latencia y memoria acotada incluso con textos técnicos largos que contienen código, "
    "términos en inglés y explicaciones en español. "
) * 12


def peak_rss_mib() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def current_rss_mib() -> float | None:
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024.0
    except OSError:
        return None
    return None


def percentile_millis(samples: list[float], q: float) -> float:
    return float(np.percentile(np.asarray(samples, dtype=np.float64), q))


def measure_single_text(
    pipeline: EmbeddingPipeline, texts: list[str], repeats: int
) -> dict[str, Any]:
    for text in texts[:2]:
        pipeline.encode([text])
    samples_ms: list[float] = []
    for index in range(repeats):
        text = texts[index % len(texts)]
        start = time.perf_counter()
        pipeline.encode([text])
        samples_ms.append((time.perf_counter() - start) * 1000.0)
    return {
        "p50_ms": round(percentile_millis(samples_ms, 50), 3),
        "p95_ms": round(percentile_millis(samples_ms, 95), 3),
        "mean_ms": round(float(np.mean(samples_ms)), 3),
        "samples": repeats,
    }


def measure_batch_throughput(
    pipeline: EmbeddingPipeline, texts: list[str], iterations: int
) -> float:
    pipeline.encode(texts)
    start = time.perf_counter()
    for _ in range(iterations):
        pipeline.encode(texts)
    elapsed = time.perf_counter() - start
    return round(len(texts) * iterations / elapsed, 2)


def run_single(runtime_name: str, threads: int, args: argparse.Namespace) -> dict[str, Any]:
    manifest, model_dir = default_model_dir()
    tokenizer_start = time.perf_counter()
    tokenizer = load_tokenizer(model_dir)
    tokenizer_load_s = time.perf_counter() - tokenizer_start

    rss_before_runtime = current_rss_mib()
    load_start = time.perf_counter()
    runtime = create_runtime(runtime_name, model_dir, threads)
    load_time_s = time.perf_counter() - load_start
    rss_after_runtime_load = current_rss_mib()
    pipeline = EmbeddingPipeline(tokenizer, runtime)

    long_ids, _, long_lengths = tokenizer.encode_batch([LONG_TEXT], DEFAULT_MAX_LENGTH)
    _, _, short_lengths = tokenizer.encode_batch(SHORT_TEXTS, DEFAULT_MAX_LENGTH)
    assert long_ids.shape[1] == DEFAULT_MAX_LENGTH

    probe_vectors, _ = pipeline.encode(
        [
            "Hola mundo",
            "The quick brown fox jumps over the lazy dog.",
            "SELECT 1;",
            "def f(x):\n    return x * 2",
        ]
    )
    norms = np.linalg.norm(probe_vectors, axis=1)
    max_norm_error = float(np.max(np.abs(norms - 1.0)))
    if probe_vectors.shape[1] != manifest.dimensions:
        raise RuntimeError(
            f"{runtime_name} returned {probe_vectors.shape[1]} dims, expected {manifest.dimensions}"
        )
    if max_norm_error > 1e-3:
        raise RuntimeError(f"{runtime_name} L2 norm error too high: {max_norm_error}")

    short_latency = measure_single_text(pipeline, SHORT_TEXTS, args.short_latency_samples)
    long_latency = measure_single_text(pipeline, [LONG_TEXT], args.long_latency_samples)
    short_batch_throughput = measure_batch_throughput(
        pipeline, SHORT_TEXTS[: args.short_batch_size], args.short_batch_iterations
    )
    long_batch_throughput = measure_batch_throughput(
        pipeline, [LONG_TEXT] * args.long_batch_size, args.long_batch_iterations
    )

    result = runtime_info(runtime_name, threads)
    result.update(
        {
            "model_revision": manifest.revision,
            "tokenizer_load_s": round(tokenizer_load_s, 3),
            "model_load_s": round(load_time_s, 3),
            "rss_before_runtime_mib": _round_optional(rss_before_runtime),
            "rss_after_runtime_load_mib": _round_optional(rss_after_runtime_load),
            "peak_rss_mib": round(peak_rss_mib(), 1),
            "short_latency": short_latency,
            "long512_latency": long_latency,
            "short_token_median": int(np.median(short_lengths)),
            "long_token_count": long_lengths[0],
            "short_batch": {
                "batch_size": args.short_batch_size,
                "iterations": args.short_batch_iterations,
                "throughput_texts_per_s": short_batch_throughput,
            },
            "long512_batch": {
                "batch_size": args.long_batch_size,
                "iterations": args.long_batch_iterations,
                "throughput_texts_per_s": long_batch_throughput,
            },
            "verification": {
                "dimensions": int(probe_vectors.shape[1]),
                "max_l2_norm_error": round(max_norm_error, 8),
            },
        }
    )
    return result


def _round_optional(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", choices=[*RUNTIME_ORDER, "all"], default="all")
    parser.add_argument("--threads", type=int, default=DEFAULT_THREADS)
    parser.add_argument("--short-latency-samples", type=int, default=30)
    parser.add_argument("--long-latency-samples", type=int, default=12)
    parser.add_argument("--short-batch-size", type=int, default=16)
    parser.add_argument("--short-batch-iterations", type=int, default=10)
    parser.add_argument("--long-batch-size", type=int, default=8)
    parser.add_argument("--long-batch-iterations", type=int, default=2)
    args = parser.parse_args()

    if args.runtime != "all":
        print(json.dumps(run_single(args.runtime, args.threads, args), indent=2))
        return

    results: list[dict[str, Any]] = []
    for runtime_name in RUNTIME_ORDER:
        command = [
            sys.executable,
            str(Path(__file__).resolve()),
            "--runtime",
            runtime_name,
            "--threads",
            str(args.threads),
            "--short-latency-samples",
            str(args.short_latency_samples),
            "--long-latency-samples",
            str(args.long_latency_samples),
            "--short-batch-size",
            str(args.short_batch_size),
            "--short-batch-iterations",
            str(args.short_batch_iterations),
            "--long-batch-size",
            str(args.long_batch_size),
            "--long-batch-iterations",
            str(args.long_batch_iterations),
        ]
        completed = subprocess.run(command, capture_output=True, text=True, check=False)
        if completed.returncode != 0:
            sys.stderr.write(completed.stderr)
            raise SystemExit(
                f"benchmark failed for {runtime_name} with exit {completed.returncode}"
            )
        results.append(json.loads(completed.stdout))
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
