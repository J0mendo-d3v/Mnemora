"""Integral evaluation harness: quality, latency, consumption and failures."""

from __future__ import annotations

import gc
import json
import random
import resource
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mnemora.capture.models import CaptureBatch
from mnemora.capture.service import CaptureService
from mnemora.code_intel.explore import ExploreQuery
from mnemora.config.pip import ProjectProfile
from mnemora.context_engine import ChannelSelection, ContextItemKind, ContextRequest, RrfParams
from mnemora.curator.service import CuratorService
from mnemora.embeddings.manifest import load_manifest, manifest_model_dir
from mnemora.evaluation.failures import run_failure_scenarios, summarize_failures
from mnemora.evaluation.isolation import (
    DEFAULT_SEED,
    FixedClock,
    ensure_no_external_models,
    isolated_workspace,
)
from mnemora.evaluation.memory_lifecycle import evaluate_memory_lifecycle
from mnemora.evaluation.metrics import latency_stats, retrieval_metrics
from mnemora.evaluation.report import build_report, render_markdown, render_report_json
from mnemora.evaluation.support import (
    build_code_stack,
    build_embedding_stack,
    create_synthetic_code_project,
    ingest_memory,
    machine_info,
    make_settings,
    observed_at,
    open_eval_database,
    proc_status_kb,
    promote_memory,
    register_and_index_project,
    transition_memory,
)
from mnemora.infra.embeddings.onnx_provider import OnnxEmbeddingProvider
from mnemora.infra.sqlite.advisor_profiles import SqliteAdvisorProfileRepository
from mnemora.infra.sqlite.capture_uow import SqliteCaptureUnitOfWork
from mnemora.infra.sqlite.context_channels import build_context_engine
from mnemora.infra.sqlite.memory_retrieval import SqliteMemoryRetrievalRepository
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.ingestion.gateway import IngestionGateway
from mnemora.ingestion.observation import Observation
from mnemora.memory.enums import Confidence, MemoryState, MemoryType
from mnemora.retrieval.models import SearchQuery, SemanticSearchQuery
from mnemora.retrieval.quality import mean_metrics, query_metrics
from mnemora.retrieval.semantic import SemanticSearchService
from mnemora.retrieval.service import RetrievalService

DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[4]
BENCHMARKS_DATA_DIR = Path(__file__).resolve().parents[3] / "benchmarks" / "data"
EVAL_BUDGET_BYTES = 128 * 1024
_REPORT_FILENAME_ATTEMPTS = 100
_STATE_ACTIONS: dict[MemoryState, str] = {
    MemoryState.ACTIVE: "promote",
    MemoryState.UNCERTAIN: "mark_uncertain",
    MemoryState.DEPRECATED: "deprecate",
    MemoryState.DELETED: "delete",
}


@dataclass(frozen=True, slots=True)
class EvaluationResult:
    """Report payload and written paths of one evaluation run."""

    report: dict[str, Any]
    report_path: Path
    out_dir: Path


@dataclass(frozen=True, slots=True)
class _ProviderLoad:
    provider: OnnxEmbeddingProvider | None
    mode: str
    reason: str | None
    rss_delta_mb: float | None


def default_model_root() -> Path:
    """Return the local model directory shared with the embedding provider."""
    return Path.home() / ".local" / "share" / "mnemora" / "models"


def _load_json_list(path: Path) -> list[dict[str, Any]]:
    raw: Any = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError(f"{path.name} must contain a JSON list")
    items: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError(f"{path.name} entries must be JSON objects")
        items.append({str(key): value for key, value in item.items()})
    return items


def _rss_mb() -> float | None:
    kb = proc_status_kb("VmRSS")
    return None if kb is None else round(kb / 1024.0, 4)


def _load_provider(model_root: Path) -> _ProviderLoad:
    before = _rss_mb()
    try:
        manifest = load_manifest()
        model_dir = manifest_model_dir(manifest, model_root)
        if not model_dir.is_dir():
            return _ProviderLoad(None, "lexical_only", "model_directory_missing", None)
        provider = OnnxEmbeddingProvider(model_root=model_root, threads=2)
        profile = provider.get_profile()
        warmup = provider.embed_query("evaluation warmup", profile)
        if warmup.dimensions != profile.dimensions:
            raise ValueError("embedding warmup dimension mismatch")
    except Exception as exc:
        return _ProviderLoad(None, "lexical_only", f"model_unavailable:{type(exc).__name__}", None)
    gc.collect()
    after = _rss_mb()
    delta = None if before is None or after is None else round(after - before, 4)
    return _ProviderLoad(provider, "local_onnx", None, delta)


def _provider_detail(provider: OnnxEmbeddingProvider | None) -> dict[str, Any] | None:
    if provider is None:
        return None
    profile = provider.get_profile()
    return {
        "provider_id": profile.provider_id,
        "model_id": profile.model_id,
        "model_revision": profile.model_revision,
        "precision": profile.precision,
        "runtime": profile.runtime,
        "dimensions": profile.dimensions,
    }


def _round_metrics(metrics: Mapping[str, float]) -> dict[str, float]:
    return {key: round(float(value), 4) for key, value in sorted(metrics.items())}


def _d8_quality(
    workspace: Any,
    provider: OnnxEmbeddingProvider | None,
    clock: FixedClock,
) -> tuple[dict[str, float], dict[str, Any]]:
    data_dir = BENCHMARKS_DATA_DIR
    memory_docs = _load_json_list(data_dir / "documents_es.json") + _load_json_list(
        data_dir / "documents_en.json"
    )
    memory_queries = _load_json_list(data_dir / "queries_es.json") + _load_json_list(
        data_dir / "queries_en.json"
    )
    code_docs = _load_json_list(data_dir / "documents_code.json")
    code_queries = _load_json_list(data_dir / "queries_code.json")

    database_path = workspace.path("retrieval_eval.db")
    connection = open_eval_database(database_path, busy_timeout_ms=1000)
    try:
        stack = build_embedding_stack(connection, provider) if provider is not None else None
        indexer = stack.indexer if stack is not None else None
        tenant = "eval"
        id_maps: dict[str, dict[str, str]] = {}
        for project_id, docs in (("eval-memory", memory_docs), ("eval-code", code_docs)):
            id_map: dict[str, str] = {}
            for doc in docs:
                doc_id = str(doc["id"])
                result = ingest_memory(
                    connection,
                    tenant_id=tenant,
                    project_id=project_id,
                    content=str(doc["text"]),
                    observed_at=clock.now(),
                    idempotency_key=f"d8:{project_id}:{doc_id}",
                    embedding_index=indexer,
                )
                promote_memory(connection, result.memory_id)
                id_map[result.memory_id] = doc_id
            id_maps[project_id] = id_map

        semantic = (
            SemanticSearchService(stack.service, stack.vectors) if stack is not None else None
        )
        retrieval = RetrievalService(SqliteMemoryRetrievalRepository(connection))

        def ranked(project_id: str, query_text: str) -> list[str]:
            id_map = id_maps[project_id]
            if semantic is not None:
                response = semantic.search(
                    SemanticSearchQuery(
                        tenant_id=tenant,
                        project_id=project_id,
                        query=query_text,
                        states=(MemoryState.ACTIVE,),
                        limit=10,
                    )
                )
                return [
                    id_map[hit.memory_id] for hit in response.results if hit.memory_id in id_map
                ]
            results = retrieval.search(
                SearchQuery(
                    tenant_id=tenant,
                    project_id=project_id,
                    query=query_text,
                    states=(MemoryState.ACTIVE,),
                    limit=10,
                )
            )
            return [id_map[item.memory_id] for item in results if item.memory_id in id_map]

        memory_cases: list[tuple[list[str], dict[str, int]]] = []
        memory_empty = 0
        for query in memory_queries:
            ranked_ids = ranked("eval-memory", str(query["text"]))
            if not ranked_ids:
                memory_empty += 1
            memory_cases.append(
                (
                    ranked_ids,
                    {str(key): int(value) for key, value in query["relevance"].items()},
                )
            )
        code_cases: list[tuple[list[str], dict[str, int]]] = []
        code_empty = 0
        for query in code_queries:
            ranked_ids = ranked("eval-code", str(query["text"]))
            if not ranked_ids:
                code_empty += 1
            code_cases.append(
                (
                    ranked_ids,
                    {str(key): int(value) for key, value in query["relevance"].items()},
                )
            )
    finally:
        connection.close()

    memory_metrics = retrieval_metrics(memory_cases, recall_ks=(5, 10))
    code_metrics = retrieval_metrics(code_cases, recall_ks=(5, 10))
    method = "semantic" if provider is not None else "lexical"
    summary = {
        "memory_recall_at_5": round(memory_metrics["recall@5"], 4),
        "memory_recall_at_10": round(memory_metrics["recall@10"], 4),
        "memory_mrr": round(memory_metrics["mrr"], 4),
        "code_recall_at_5": round(code_metrics["recall@5"], 4),
        "code_recall_at_10": round(code_metrics["recall@10"], 4),
        "code_mrr": round(code_metrics["mrr"], 4),
    }
    details = {
        "memory": {
            "documents": len(memory_docs),
            "queries": len(memory_queries),
            "retrieval": method,
            "empty_results": memory_empty,
            "metrics": _round_metrics(memory_metrics),
        },
        "code": {
            "documents": len(code_docs),
            "queries": len(code_queries),
            "retrieval": method,
            "empty_results": code_empty,
            "metrics": _round_metrics(code_metrics),
        },
    }
    return summary, details


def _ranked_memory_keys(result: Any, id_to_key: Mapping[str, str]) -> list[str]:
    items = [
        item
        for kind in ContextItemKind
        for item in result.package.items_by_section.get(kind, ())
        if item.provenance.memory_id is not None
    ]
    items.sort(key=lambda item: (-item.score, item.provenance.memory_id or ""))
    return [
        id_to_key[item.provenance.memory_id]
        for item in items
        if item.provenance.memory_id in id_to_key
    ]


def _context_quality(
    workspace: Any,
    provider: OnnxEmbeddingProvider | None,
    clock: FixedClock,
) -> tuple[dict[str, float], dict[str, Any]]:
    data_dir = BENCHMARKS_DATA_DIR / "context_eval"
    memories = _load_json_list(data_dir / "memories.json")
    queries = _load_json_list(data_dir / "queries.json")
    database_path = workspace.path("context_eval.db")
    connection = open_eval_database(database_path, busy_timeout_ms=1000)
    try:
        settings = make_settings(database_path, workspace.root)
        stack = build_embedding_stack(connection, provider) if provider is not None else None
        indexer = stack.indexer if stack is not None else None
        id_to_key: dict[str, str] = {}
        for memory in memories:
            key = str(memory["key"])
            result = ingest_memory(
                connection,
                tenant_id=str(memory["tenant"]),
                project_id=str(memory["project"]),
                content=str(memory["text"]),
                observed_at=observed_at(str(memory["created"])),
                idempotency_key=f"context:{key}",
                embedding_index=indexer,
            )
            id_to_key[result.memory_id] = key
            target = MemoryState(str(memory["state"]))
            action = _STATE_ACTIONS.get(target)
            if action is not None and result.state is not target:
                transition_memory(connection, result.memory_id, action)

        channels = ChannelSelection(lexical=True, semantic=stack is not None, code=False)
        scopes = sorted({(str(item["tenant"]), str(item["project"])) for item in memories})
        repository = SqliteAdvisorProfileRepository(connection)
        for tenant_id, project_id in scopes:
            repository.upsert(
                ProjectProfile(
                    tenant_id=tenant_id,
                    project_id=project_id,
                    channels=channels,
                    rrf=RrfParams(),
                    context_budget_bytes=EVAL_BUDGET_BYTES,
                )
            )
        engine = build_context_engine(
            connection,
            settings,
            embedding_provider=stack.service if stack is not None else None,
            vector_store=stack.vectors if stack is not None else None,
        )
        active_by_scope: dict[tuple[str, str], set[str]] = {}
        for memory in memories:
            if str(memory["state"]) == "ACTIVE":
                active_by_scope.setdefault(
                    (str(memory["tenant"]), str(memory["project"])), set()
                ).add(str(memory["key"]))

        per_query: list[dict[str, float]] = []
        languages: list[str] = []
        leaks = 0
        dropped = 0
        empty_results = 0
        for query in queries:
            scope = (str(query["tenant"]), str(query["project"]))
            request = ContextRequest(
                tenant_id=scope[0],
                project_id=scope[1],
                query=str(query["text"]),
                channels=channels,
                budget_bytes=EVAL_BUDGET_BYTES,
            )
            build_result = engine.build_detailed(request)
            dropped += build_result.diagnostics.scope_violations_dropped
            ranked = _ranked_memory_keys(build_result, id_to_key)
            if not ranked:
                empty_results += 1
            allowed = active_by_scope.get(scope, set())
            forbidden = {str(item) for item in query["must_not_appear"]}
            if any(key not in allowed or key in forbidden for key in ranked):
                leaks += 1
            relevance = {str(key): int(value) for key, value in query["relevance"].items()}
            per_query.append(query_metrics(ranked, relevance, recall_ks=(5, 10), ndcg_k=10))
            languages.append(str(query["lang"]))
    finally:
        connection.close()

    overall = mean_metrics(per_query, recall_ks=(5, 10), ndcg_k=10)
    by_language: dict[str, dict[str, float]] = {}
    for language in sorted(set(languages)):
        group = [
            metrics
            for metrics, item_language in zip(per_query, languages, strict=True)
            if item_language == language
        ]
        by_language[language] = _round_metrics(mean_metrics(group, recall_ks=(5, 10), ndcg_k=10))
    summary = {
        "context_recall_at_5": round(overall["recall@5"], 4),
        "context_recall_at_10": round(overall["recall@10"], 4),
        "context_mrr": round(overall["mrr"], 4),
        "context_ndcg_at_10": round(overall["ndcg@10"], 4),
    }
    details = {
        "memories": len(memories),
        "queries": len(queries),
        "channels": ["lexical", "semantic"] if provider is not None else ["lexical"],
        "leaks": leaks,
        "scope_violations_dropped": dropped,
        "empty_results": empty_results,
        "metrics": _round_metrics(overall),
        "by_language": by_language,
    }
    return summary, details


def evaluate_quality(
    workspace: Any,
    provider: OnnxEmbeddingProvider | None,
    clock: FixedClock,
) -> tuple[dict[str, float], dict[str, Any]]:
    """Evaluate memory/code retrieval and context-engine relevance quality."""
    retrieval_summary, retrieval_details = _d8_quality(workspace, provider, clock)
    context_summary, context_details = _context_quality(workspace, provider, clock)
    summary = {**retrieval_summary, **context_summary}
    details = {"retrieval": retrieval_details, "context": context_details}
    return summary, details


def _measure_operation(
    action: Callable[[], None], *, warmup: int, samples: int
) -> dict[str, float]:
    observed: list[float] = []
    for index in range(warmup + samples):
        started = time.perf_counter()
        action()
        elapsed = time.perf_counter() - started
        if index >= warmup:
            observed.append(elapsed)
    return latency_stats(observed, warmup=0)


def measure_latencies(
    workspace: Any,
    provider: OnnxEmbeddingProvider | None,
    clock: FixedClock,
    seed: int,
    *,
    quick: bool,
) -> tuple[dict[str, dict[str, float]], dict[str, Any], float]:
    """Measure p50/p95/max latency of the five public service operations."""
    warmup = 1 if quick else 2
    samples = 3 if quick else 20
    database_path = workspace.path("time_eval.db")
    connection = open_eval_database(database_path, busy_timeout_ms=1000)
    try:
        settings = make_settings(database_path, workspace.root)
        stack = build_embedding_stack(connection, provider) if provider is not None else None
        indexer = stack.indexer if stack is not None else None
        tenant = "eval-time"
        project = "eval-time"
        seeded = 16
        for index in range(seeded):
            content = (
                f"WAL mode durability checkpoint note {index}: committed transactions stay safe."
            )
            result = ingest_memory(
                connection,
                tenant_id=tenant,
                project_id=project,
                content=content,
                observed_at=clock.now(),
                idempotency_key=f"time-seed:{index}",
                embedding_index=indexer,
            )
            promote_memory(connection, result.memory_id)

        channels = ChannelSelection(lexical=True, semantic=stack is not None, code=False)
        repository = SqliteAdvisorProfileRepository(connection)
        repository.upsert(
            ProjectProfile(
                tenant_id=tenant,
                project_id=project,
                channels=channels,
                rrf=RrfParams(),
                context_budget_bytes=32 * 1024,
            )
        )
        engine = build_context_engine(
            connection,
            settings,
            embedding_provider=stack.service if stack is not None else None,
            vector_store=stack.vectors if stack is not None else None,
        )
        retrieval = RetrievalService(SqliteMemoryRetrievalRepository(connection))
        gateway = IngestionGateway(
            CuratorService(SqliteMemoryUnitOfWork(connection), embedding_index=indexer)
        )
        capture = CaptureService(unit_of_work=SqliteCaptureUnitOfWork(connection))
        code_stack = build_code_stack(connection, settings, clock=clock)
        code_root = create_synthetic_code_project(workspace.path("code_project"))
        code_project, _ = register_and_index_project(
            code_stack,
            tenant_id=tenant,
            project_id=project,
            root=code_root,
            clock=clock,
        )
        rng = random.Random(seed)
        counters = {"ingest": 0, "capture": 0}

        def memory_ingest() -> None:
            index = counters["ingest"]
            counters["ingest"] += 1
            gateway.ingest(
                Observation(
                    tenant_id=tenant,
                    project_id=project,
                    memory_type=MemoryType.PROJECT_MEMORY,
                    content=f"evaluation ingest note {index} value {rng.randint(0, 999999)}",
                    actor="evaluation",
                    session_id="evaluation-time",
                    harness="evaluation",
                    timestamp=clock.now(),
                    event_type="observation",
                    confidence=Confidence.HIGH,
                    source_type="evaluation",
                    artifact_ref=f"evidence:time-ingest:{index}",
                    idempotency_key=f"time-ingest:{index}",
                )
            )

        def memory_search() -> None:
            retrieval.search(
                SearchQuery(
                    tenant_id=tenant,
                    project_id=project,
                    query="WAL mode durability checkpoint",
                    states=(MemoryState.ACTIVE,),
                    limit=10,
                )
            )

        def context_build() -> None:
            engine.build_detailed(
                ContextRequest(
                    tenant_id=tenant,
                    project_id=project,
                    query="WAL mode durability checkpoint",
                    channels=channels,
                    budget_bytes=32 * 1024,
                )
            )

        def code_explore() -> None:
            code_stack.explore.explore(code_project, ExploreQuery(query="build_user"))

        def capture_ingest() -> None:
            seq = counters["capture"]
            counters["capture"] += 1
            batch = CaptureBatch.parse(
                {
                    "events": [
                        {
                            "tenant_id": tenant,
                            "project_id": project,
                            "session_id": "eval-session",
                            "source": "evaluation",
                            "seq": seq,
                            "event_type": "TOOL_EXECUTED",
                            "occurred_at": clock.now().isoformat(),
                            "harness": "evaluation",
                            "actor": "evaluation",
                            "tool_name": "read",
                            "outcome": "OK",
                            "path_refs": ["pkg/main.py"],
                            "duration_ms": 5,
                        }
                    ]
                }
            )
            capture.ingest_batch(batch)

        summary = {
            "memory_ingest": _measure_operation(memory_ingest, warmup=warmup, samples=samples),
            "memory_search": _measure_operation(memory_search, warmup=warmup, samples=samples),
            "context_build": _measure_operation(context_build, warmup=warmup, samples=samples),
            "code_explore": _measure_operation(code_explore, warmup=warmup, samples=samples),
            "capture_ingest": _measure_operation(capture_ingest, warmup=warmup, samples=samples),
        }
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        database_bytes = database_path.stat().st_size if database_path.exists() else 0
    finally:
        connection.close()
    database_mb = round(database_bytes / (1024 * 1024), 4)
    details = {
        "warmup": warmup,
        "samples": samples,
        "seeded_memories": seeded,
        "database_bytes": database_bytes,
    }
    return summary, details, database_mb


def _peak_rss_mb() -> float:
    usage = resource.getrusage(resource.RUSAGE_SELF)
    return round(float(usage.ru_maxrss) / 1024.0, 4)


def _vm_hwm_mb() -> float | None:
    kb = proc_status_kb("VmHWM")
    return None if kb is None else round(kb / 1024.0, 4)


def _write_report_exclusive(out_path: Path, stamp: str, text: str) -> Path:
    for attempt in range(1, _REPORT_FILENAME_ATTEMPTS + 1):
        suffix = "" if attempt == 1 else f"-{attempt}"
        candidate = out_path / f"evaluation-{stamp}{suffix}.json"
        try:
            with candidate.open("x", encoding="utf-8") as handle:
                handle.write(text)
        except FileExistsError:
            continue
        return candidate
    raise FileExistsError(
        f"could not allocate a unique evaluation report name in {out_path} "
        f"after {_REPORT_FILENAME_ATTEMPTS} attempts"
    )


def run_evaluation(
    *,
    quick: bool,
    out_dir: Path,
    model_root: Path | None = None,
    repo_root: Path | None = None,
    environ: Mapping[str, str] | None = None,
    clock: FixedClock | None = None,
    seed: int = DEFAULT_SEED,
    now: datetime | None = None,
) -> EvaluationResult:
    """Run the isolated integral evaluation and write its report artifacts."""
    ensure_no_external_models(environ)
    repository_root = DEFAULT_REPO_ROOT if repo_root is None else repo_root
    resolved_model_root = default_model_root() if model_root is None else model_root
    fixed_clock = FixedClock() if clock is None else clock
    generated = (datetime.now(UTC) if now is None else now).astimezone(UTC)
    generated_at = generated.isoformat()

    with isolated_workspace() as workspace:
        provider_load = _load_provider(resolved_model_root)
        quality_summary, quality_details = evaluate_quality(
            workspace, provider_load.provider, fixed_clock
        )
        lifecycle_summary, lifecycle_details = evaluate_memory_lifecycle(workspace)
        time_summary, time_details, database_mb = measure_latencies(
            workspace,
            provider_load.provider,
            fixed_clock,
            seed,
            quick=quick,
        )
        failure_results = run_failure_scenarios(workspace.path("failures"), clock=fixed_clock)
        failures_summary = summarize_failures(failure_results)
        peak_rss_mb = _peak_rss_mb()
        vm_hwm_mb = _vm_hwm_mb()
        consumption_summary = {
            "peak_rss_mb": peak_rss_mb,
            "vm_hwm_mb": vm_hwm_mb,
            "database_mb": database_mb,
            "embedding_model_rss_delta_mb": provider_load.rss_delta_mb,
        }
        consumption_details = {
            "peak_rss_source": "resource.getrusage(RUSAGE_SELF).ru_maxrss",
            "vm_hwm_source": "/proc/self/status VmHWM",
            "database_source": "PRAGMA wal_checkpoint(TRUNCATE) main SQLite file",
            "embedding_model_rss_delta_measured": provider_load.rss_delta_mb is not None,
            "embedding_model_rss_delta_reason": provider_load.reason,
        }
        summary = {
            "quality": {**quality_summary, **lifecycle_summary},
            "time": time_summary,
            "consumption": consumption_summary,
            "failures": failures_summary,
        }
        details = {
            "seed": seed,
            "quick": quick,
            "embedding": {
                "mode": provider_load.mode,
                "fallback_reason": provider_load.reason,
                "provider": _provider_detail(provider_load.provider),
            },
            "quality": quality_details,
            "memory_lifecycle": lifecycle_details,
            "time": time_details,
            "consumption": consumption_details,
            "failures": {"scenarios": failure_results},
        }
        report = build_report(
            generated_at=generated_at,
            machine=machine_info(),
            embedding_mode=provider_load.mode,
            summary=summary,
            details=details,
        )

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    report_path = _write_report_exclusive(
        out_path, generated.strftime("%Y%m%dT%H%M%SZ"), render_report_json(report)
    )
    if out_path.resolve() == (Path(repository_root) / "docs" / "benchmarks").resolve():
        markdown_path = out_path / "evaluation-phase6.md"
        markdown_path.write_text(render_markdown(report), encoding="utf-8")
    return EvaluationResult(report=report, report_path=report_path, out_dir=out_path)


__all__ = [
    "BENCHMARKS_DATA_DIR",
    "DEFAULT_REPO_ROOT",
    "EvaluationResult",
    "default_model_root",
    "evaluate_quality",
    "measure_latencies",
    "run_evaluation",
]
