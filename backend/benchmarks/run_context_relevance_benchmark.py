"""Context Engine relevance benchmark over the committed synthetic corpus (D9).

Run from the repository root or backend/:
    timeout 900 backend/.venv/bin/python backend/benchmarks/run_context_relevance_benchmark.py
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import sqlite3
import tempfile
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    from context_eval_corpus import (
        SeededCorpus,
        load_memories,
        load_queries,
        open_database,
        seed_corpus,
    )
except ImportError:
    from benchmarks.context_eval_corpus import (
        SeededCorpus,
        load_memories,
        load_queries,
        open_database,
        seed_corpus,
    )

from mnemora.config.pip import ProjectProfile
from mnemora.config.settings import Settings
from mnemora.context_engine import (
    ChannelSelection,
    ChannelWeights,
    ContextItemKind,
    ContextRequest,
    RrfParams,
)
from mnemora.embeddings.errors import (
    EmbeddingModelUnavailableError,
    EmbeddingRuntimeUnavailableError,
)
from mnemora.embeddings.fake import FakeEmbeddingProvider
from mnemora.embeddings.manifest import load_manifest, manifest_model_dir, manifest_runtime
from mnemora.embeddings.ports import EmbeddingProvider
from mnemora.infra.sqlite.advisor_profiles import SqliteAdvisorProfileRepository
from mnemora.infra.sqlite.context_channels import build_context_engine
from mnemora.retrieval.quality import mean_metrics, query_metrics

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = REPO_ROOT / "docs" / "benchmarks" / "context-engine-phase4.md"
EVAL_BUDGET_BYTES = 128 * 1024
BUDGET_LEVELS = (4 * 1024, 16 * 1024, 64 * 1024)
RRF_K_GRID = (10, 30, 60, 100)
CHANNELS_BOTH = ChannelSelection(lexical=True, semantic=True, code=False)
CHANNELS_LEXICAL = ChannelSelection(lexical=True, semantic=False, code=False)
CHANNELS_SEMANTIC = ChannelSelection(lexical=False, semantic=True, code=False)
ACCEPTANCE_MARGIN = 0.02


@dataclass(frozen=True, slots=True)
class RunConfig:
    """One channel or RRF configuration evaluated over every judged query."""

    name: str
    role: str
    channels: ChannelSelection
    rrf: RrfParams


def configurations() -> tuple[RunConfig, ...]:
    """Return the single-channel, RRF k-grid and weight-variant configurations."""
    rows = [
        RunConfig("lexical", "lexical", CHANNELS_LEXICAL, RrfParams()),
        RunConfig("semantic", "semantic", CHANNELS_SEMANTIC, RrfParams()),
    ]
    for k in RRF_K_GRID:
        rows.append(RunConfig(f"rrf-k-{k}", "rrf", CHANNELS_BOTH, RrfParams(k=k)))
    rows.append(
        RunConfig(
            "rrf-k-60-lexical-x2",
            "rrf",
            CHANNELS_BOTH,
            RrfParams(k=60, weights=ChannelWeights(lexical=2.0, semantic=1.0)),
        )
    )
    rows.append(
        RunConfig(
            "rrf-k-60-semantic-x2",
            "rrf",
            CHANNELS_BOTH,
            RrfParams(k=60, weights=ChannelWeights(lexical=1.0, semantic=2.0)),
        )
    )
    return tuple(rows)


def _configure_scopes(
    connection: sqlite3.Connection,
    scopes: Sequence[tuple[str, str]],
    *,
    rrf: RrfParams,
    budget_bytes: int,
) -> None:
    repository = SqliteAdvisorProfileRepository(connection)
    for tenant_id, project_id in scopes:
        repository.upsert(
            ProjectProfile(
                tenant_id=tenant_id,
                project_id=project_id,
                channels=CHANNELS_BOTH,
                rrf=rrf,
                context_budget_bytes=budget_bytes,
            )
        )


def _ranked_memory_keys(result: Any, id_to_memory_key: Mapping[str, str]) -> list[str]:
    items = [
        item
        for kind in ContextItemKind
        for item in result.package.items_by_section.get(kind, ())
        if item.provenance.memory_id is not None
    ]
    items.sort(key=lambda item: (-item.score, item.provenance.memory_id or ""))
    return [
        id_to_memory_key[item.provenance.memory_id]
        for item in items
        if item.provenance.memory_id in id_to_memory_key
    ]


def _active_by_scope(seeded: SeededCorpus) -> dict[tuple[str, str], set[str]]:
    active: dict[tuple[str, str], set[str]] = defaultdict(set)
    for memory in seeded.memories:
        if str(memory["state"]) == "ACTIVE":
            active[(str(memory["tenant"]), str(memory["project"]))].add(str(memory["key"]))
    return dict(active)


def _group_metrics(
    per_query: Sequence[Mapping[str, float]], languages: Sequence[str], lang: str
) -> dict[str, float]:
    group = [
        metrics
        for metrics, item_lang in zip(per_query, languages, strict=True)
        if item_lang == lang
    ]
    return mean_metrics(group)


def _evaluate_config(
    connection: sqlite3.Connection,
    settings: Settings,
    seeded: SeededCorpus,
    id_to_memory_key: Mapping[str, str],
    scopes: Sequence[tuple[str, str]],
    active_by_scope: Mapping[tuple[str, str], set[str]],
    *,
    name: str,
    role: str,
    channels: ChannelSelection,
    rrf: RrfParams,
    budget_bytes: int,
) -> dict[str, Any]:
    _configure_scopes(connection, scopes, rrf=rrf, budget_bytes=budget_bytes)
    engine = build_context_engine(
        connection,
        settings,
        embedding_provider=seeded.embeddings,
        vector_store=seeded.vectors,
    )
    per_query: list[dict[str, float]] = []
    languages: list[str] = []
    leaks = 0
    dropped = 0
    truncated = 0
    for query in seeded.queries:
        request = ContextRequest(
            tenant_id=str(query["tenant"]),
            project_id=str(query["project"]),
            query=str(query["text"]),
            channels=channels,
            budget_bytes=budget_bytes,
        )
        result = engine.build_detailed(request)
        dropped += result.diagnostics.scope_violations_dropped
        truncated += int(result.package.budget.truncated)
        ranked = _ranked_memory_keys(result, id_to_memory_key)
        allowed = active_by_scope.get((str(query["tenant"]), str(query["project"])), set())
        forbidden = {str(item) for item in query["must_not_appear"]}
        if any(memory_key not in allowed or memory_key in forbidden for memory_key in ranked):
            leaks += 1
        relevance = {str(key): int(grade) for key, grade in query["relevance"].items()}
        per_query.append(query_metrics(ranked, relevance))
        languages.append(str(query["lang"]))
    by_lang = {lang: _group_metrics(per_query, languages, lang) for lang in sorted(set(languages))}
    return {
        "name": name,
        "role": role,
        "k": rrf.k,
        "weights": rrf.weights.model_dump(),
        "budget_bytes": budget_bytes,
        "overall": mean_metrics(per_query),
        "by_lang": by_lang,
        "leaks": leaks,
        "scope_violations_dropped": dropped,
        "truncated_queries": truncated,
    }


def evaluate_provider(provider: EmbeddingProvider, database_path: Path) -> dict[str, Any]:
    connection = open_database(database_path)
    try:
        seeded = seed_corpus(connection, embedding_provider=provider)
        settings = Settings(database_path=database_path, sqlite_busy_timeout_ms=1000)
        id_to_memory_key = {
            memory_id: memory_key for memory_key, memory_id in seeded.memory_ids.items()
        }
        scopes = sorted({(str(item["tenant"]), str(item["project"])) for item in seeded.memories})
        active_by_scope = _active_by_scope(seeded)
        config_results: dict[str, Any] = {}
        for config in configurations():
            config_results[config.name] = _evaluate_config(
                connection,
                settings,
                seeded,
                id_to_memory_key,
                scopes,
                active_by_scope,
                name=config.name,
                role=config.role,
                channels=config.channels,
                rrf=config.rrf,
                budget_bytes=EVAL_BUDGET_BYTES,
            )
        budget_results: dict[str, Any] = {}
        for budget in BUDGET_LEVELS:
            budget_results[str(budget)] = _evaluate_config(
                connection,
                settings,
                seeded,
                id_to_memory_key,
                scopes,
                active_by_scope,
                name=f"budget-{budget}",
                role="rrf",
                channels=CHANNELS_BOTH,
                rrf=RrfParams(),
                budget_bytes=budget,
            )
        profile = provider.get_profile()
        return {
            "provider": {
                "provider_id": profile.provider_id,
                "model_id": profile.model_id,
                "model_revision": profile.model_revision,
                "runtime": profile.runtime,
                "precision": profile.precision,
                "dimensions": profile.dimensions,
                "profile_id": profile.profile_id,
            },
            "configs": config_results,
            "budgets": budget_results,
        }
    finally:
        connection.close()


def load_real_provider() -> tuple[EmbeddingProvider | None, str | None]:
    """Return the verified ONNX INT8 provider or a reason it is unavailable."""
    import importlib

    try:
        importlib.import_module("onnxruntime")
    except ImportError:
        return None, "onnxruntime is not installed"
    manifest = load_manifest()
    model_dir = manifest_model_dir(manifest)
    if not model_dir.is_dir():
        return None, "embedding model directory is not on disk"
    int8 = manifest_runtime(manifest, "onnx_int8")
    if int8 is None:
        return None, "onnx_int8 runtime is missing from the manifest"
    try:
        from mnemora.infra.embeddings.onnx_provider import (
            OnnxEmbeddingProvider,
            select_onnx_runtime,
        )

        selected = select_onnx_runtime(manifest, model_dir, preference=("onnx_int8",))
        provider = OnnxEmbeddingProvider(threads=2)
    except (EmbeddingModelUnavailableError, EmbeddingRuntimeUnavailableError) as exc:
        return None, str(exc)
    if selected.runtime.runtime_id != "onnx_int8" or (
        provider.get_profile().precision != int8.precision
    ):
        return None, "the ONNX INT8 runtime was not selected"
    return provider, None


def _cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def _mem_total_bytes() -> int:
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) * 1024
    except OSError:
        pass
    return 0


def machine_info() -> dict[str, Any]:
    """Return deterministic machine facts for the report header."""
    return {
        "cpu_model": _cpu_model(),
        "cpu_count": os.cpu_count(),
        "mem_total_bytes": _mem_total_bytes(),
        "kernel": platform.release(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
    }


def corpus_summary() -> dict[str, Any]:
    """Count corpus memories and judged queries by scope, state and language."""
    memories = load_memories()
    queries = load_queries()
    return {
        "memories": len(memories),
        "tenants": sorted({str(item["tenant"]) for item in memories}),
        "projects": sorted({str(item["project"]) for item in memories}),
        "memories_by_state": dict(sorted(Counter(str(item["state"]) for item in memories).items())),
        "memories_by_lang": dict(sorted(Counter(str(item["lang"]) for item in memories).items())),
        "queries": len(queries),
        "queries_by_lang": dict(sorted(Counter(str(item["lang"]) for item in queries).items())),
        "queries_by_category": dict(
            sorted(Counter(str(item["category"]) for item in queries).items())
        ),
        "graded_judgments": sum(len(item["relevance"]) for item in queries),
        "distractor_references": sum(len(item["must_not_appear"]) for item in queries),
    }


def calibration_decision(result: Mapping[str, Any]) -> dict[str, Any]:
    """Apply acceptance rule D9 and select k, weights and channel set."""
    configs = result["configs"]
    lexical = float(configs["lexical"]["overall"]["ndcg@10"])
    semantic = float(configs["semantic"]["overall"]["ndcg@10"])
    best_single_name = "lexical" if lexical >= semantic else "semantic"
    best_single = max(lexical, semantic)
    rrf_entries = [(name, item) for name, item in configs.items() if item["role"] == "rrf"]
    rrf_entries.sort(
        key=lambda pair: (
            -float(pair[1]["overall"]["ndcg@10"]),
            0 if pair[0] == "rrf-k-60" else 1,
            pair[0],
        )
    )
    best_rrf_name, best_rrf = rrf_entries[0]
    default_rrf = configs["rrf-k-60"]
    default_value = float(default_rrf["overall"]["ndcg@10"])
    best_value = float(best_rrf["overall"]["ndcg@10"])
    default_meets = default_value >= best_single - ACCEPTANCE_MARGIN
    best_rrf_meets = best_value >= best_single - ACCEPTANCE_MARGIN
    default_is_best = default_value >= best_value - 1e-12
    recommended = default_rrf if default_is_best else best_rrf
    if not best_rrf_meets:
        recommended_channels = f"{best_single_name} only (code channel excluded)"
    elif not default_meets:
        recommended_channels = "lexical + semantic using the best RRF configuration"
    else:
        recommended_channels = "lexical + semantic (code channel excluded)"
    return {
        "best_single_channel": best_single_name,
        "best_single_ndcg@10": best_single,
        "default_rrf_ndcg@10": default_value,
        "best_rrf_config": best_rrf_name,
        "best_rrf_ndcg@10": best_value,
        "acceptance_margin": ACCEPTANCE_MARGIN,
        "default_meets_acceptance": default_meets,
        "default_is_best_rrf": default_is_best,
        "recommended_channels": recommended_channels,
        "recommended_rrf_config": "rrf-k-60" if default_is_best else best_rrf_name,
        "recommended_k": int(recommended["k"]),
        "recommended_weights": recommended["weights"],
    }


def _metrics_table(entries: Sequence[tuple[str, Mapping[str, float]]]) -> str:
    headers = ("Config", "Recall@5", "Recall@10", "MRR", "nDCG@10")
    rows = [
        (
            name,
            f"{metrics['recall@5']:.4f}",
            f"{metrics['recall@10']:.4f}",
            f"{metrics['mrr']:.4f}",
            f"{metrics['ndcg@10']:.4f}",
        )
        for name, metrics in entries
    ]
    widths = [
        max([len(headers[index])] + [len(row[index]) for row in rows])
        for index in range(len(headers))
    ]
    lines = [
        "| "
        + " | ".join(
            headers[index].ljust(widths[index])
            if index == 0
            else headers[index].rjust(widths[index])
            for index in range(len(headers))
        )
        + " |",
        "| "
        + " | ".join(
            "-" * widths[index] if index == 0 else "-" * (widths[index] - 1) + ":"
            for index in range(len(headers))
        )
        + " |",
    ]
    for row in rows:
        cells = [row[0].ljust(widths[0])] + [
            row[index].rjust(widths[index]) for index in range(1, len(headers))
        ]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _render_provider_section(title: str, result: Mapping[str, Any]) -> list[str]:
    profile = result["provider"]
    configs = result["configs"]
    ordered = [config.name for config in configurations()]
    leaks = sum(int(item["leaks"]) for item in configs.values())
    dropped = sum(int(item["scope_violations_dropped"]) for item in configs.values())
    lines = [
        f"### {title}",
        "",
        "Provider profile: "
        f"`provider_id={profile['provider_id']}`, `model_id={profile['model_id']}`, "
        f"`precision={profile['precision']}`, `runtime={profile['runtime']}`, "
        f"`dimensions={profile['dimensions']}`, `model_revision={profile['model_revision']}`.",
        "",
        "#### Overall",
        "",
        _metrics_table([(name, configs[name]["overall"]) for name in ordered]),
        "",
    ]
    for lang in ("es", "en", "code"):
        lines.extend(
            [
                f"#### Language group: {lang}",
                "",
                _metrics_table([(name, configs[name]["by_lang"][lang]) for name in ordered]),
                "",
            ]
        )
    lines.extend(
        [
            "#### Budget recall",
            "",
            _metrics_table(
                [
                    (
                        f"{level // 1024} KiB",
                        result["budgets"][str(level)]["overall"],
                    )
                    for level in BUDGET_LEVELS
                ]
            ),
            "",
            f"Permission leaks across all queries and configurations: {leaks} "
            f"(out-of-scope items ranked or `must_not_appear` hits). "
            f"`scope_violations_dropped` total: {dropped}.",
            "",
        ]
    )
    return lines


def render_markdown(
    results: Mapping[str, Mapping[str, Any]],
    machine: Mapping[str, Any],
    corpus: Mapping[str, Any],
    decisions: Mapping[str, Mapping[str, Any]],
    real_reason: str | None,
) -> str:
    lines = [
        "# Phase 4 — Context Engine Relevance Evaluation (T4, S2, S11, D9)",
        "",
        "Committed synthetic corpus and calibration harness for the Context Engine "
        "relevance evaluation.",
        "",
        "## Machine facts",
        "",
        f"- CPU: {machine['cpu_model']} ({machine['cpu_count']} logical CPUs)",
        f"- RAM: {machine['mem_total_bytes']} bytes",
        f"- Kernel / platform: {machine['kernel']} / {machine['platform']}",
        f"- Python: {machine['python']}",
        f"- SQLite: {machine['sqlite']}",
        "- Script: `backend/benchmarks/run_context_relevance_benchmark.py`",
        "- Corpus loader: `backend/benchmarks/context_eval_corpus.py`",
        "",
        "## Corpus",
        "",
        f"- Memories: {corpus['memories']} across tenants {corpus['tenants']} and projects "
        f"{corpus['projects']}.",
        f"- Memories by state: {corpus['memories_by_state']}.",
        f"- Memories by language: {corpus['memories_by_lang']}.",
        f"- Queries: {corpus['queries']} ({corpus['queries_by_lang']}; "
        f"{corpus['queries_by_category']}).",
        f"- Graded relevance judgments: {corpus['graded_judgments']}; distractor references: "
        f"{corpus['distractor_references']}.",
        "",
        "`memories.json` mixes Spanish, technical English and code-topic notes. Each "
        "query scopes one tenant and project, scores only ACTIVE in-scope memories (2 = "
        "high, 1 = partial), and lists distractors from other tenants, other projects or "
        "non-ACTIVE states in `must_not_appear`. Paraphrase queries remove shared content "
        "words so the lexical channel fails while semantic retrieval can succeed; "
        "identifier queries require exact terms or identifiers so lexical retrieval "
        "succeeds while semantic retrieval can fail. Every memory carries a source kind "
        "and creation timestamp.",
        "",
        "## Methodology",
        "",
        "- The loader opens a migrated SQLite database, ingests every memory through the "
        "Curator (moving each to its declared state) and returns the generated memory ids "
        "mapped from corpus keys. Semantic runs also index vectors through "
        "`EmbeddingIndexService` over `CachedEmbeddingService` and the SQLite vector store.",
        "- Every query runs through the real `ContextEngineService` composition "
        "`build_context_engine(connection, settings, embedding_provider, vector_store)` "
        "with per-scope PIP profiles for channel switches, RRF parameters and budget.",
        "- The code-symbol channel is disabled in every configuration. Each provider run "
        "evaluates lexical-only, semantic-only and RRF fusion (k grid 10, 30, 60, 100; "
        "equal weights; then lexical x2 and semantic x2 at k=60).",
        "- Ranked memory ids are read from the packaged memory items in score order; "
        "metrics come from `mnemora.retrieval.quality` (Recall@5, Recall@10, MRR, "
        "nDCG@10) and are averaged overall and per language group (es, en, code).",
        "- Every configuration also checks that no ranked item is out of scope or in "
        "`must_not_appear` and sums `scope_violations_dropped`. The main tables use a "
        "128 KiB budget so packages are not truncated; the budget table uses 4, 16 and "
        "64 KiB.",
        "",
        "## Results",
        "",
    ]
    lines.extend(_render_provider_section("Deterministic fake provider", results["fake"]))
    if "real" in results:
        lines.extend(_render_provider_section("Real ONNX INT8 provider", results["real"]))
    else:
        lines.extend(
            [
                "### Real ONNX INT8 provider",
                "",
                f"Not available on this machine: {real_reason or 'unknown reason'}.",
                "",
            ]
        )
    primary_name = "real" if "real" in results else "fake"
    primary_label = "real ONNX INT8 provider" if primary_name == "real" else "fake provider"
    decision = decisions[primary_name]
    weights = decision["recommended_weights"]
    lines.extend(
        [
            "## Calibration decision (D9)",
            "",
            f"Primary evidence from the {primary_label}.",
            "",
            f"- Best single channel: `{decision['best_single_channel']}` with nDCG@10 "
            f"{decision['best_single_ndcg@10']:.4f}.",
            f"- Default RRF (channels lexical+semantic, code excluded; k=60; equal "
            f"weights): nDCG@10 {decision['default_rrf_ndcg@10']:.4f}.",
            f"- Best measured RRF configuration: `{decision['best_rrf_config']}` with "
            f"nDCG@10 {decision['best_rrf_ndcg@10']:.4f}.",
            f"- Acceptance rule D9 (RRF nDCG@10 within {ACCEPTANCE_MARGIN:.2f} of the best "
            f"single channel or better): default RRF "
            f"{'meets' if decision['default_meets_acceptance'] else 'does not meet'} "
            "the rule.",
            f"- Recommended channel set: {decision['recommended_channels']}.",
            f"- Recommended RRF parameters: k={decision['recommended_k']}, weights "
            f"lexical={weights['lexical']}, semantic={weights['semantic']} "
            f"(code={weights['code']}).",
            "",
        ]
    )
    if decision["default_is_best_rrf"] and decision["default_meets_acceptance"]:
        lines.append(
            "The calibrated defaults (k=60, equal weights, lexical+semantic channels "
            "with the code channel excluded) are the best or tied-best RRF configuration "
            "and satisfy D9, so no production default change is required."
        )
    else:
        lines.append(
            "The measured data does not make the current defaults the best RRF "
            "configuration. Production code is NOT changed by this task; the "
            "recommended defaults above are recorded so the parent can schedule the "
            "change."
        )
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    fake_provider = FakeEmbeddingProvider()
    real_provider, real_reason = load_real_provider()
    with tempfile.TemporaryDirectory() as scratch:
        scratch_dir = Path(scratch)
        results: dict[str, Mapping[str, Any]] = {
            "fake": evaluate_provider(fake_provider, scratch_dir / "fake.db")
        }
        if real_provider is not None:
            results["real"] = evaluate_provider(real_provider, scratch_dir / "real.db")
    decisions = {name: calibration_decision(result) for name, result in results.items()}
    markdown = render_markdown(results, machine_info(), corpus_summary(), decisions, real_reason)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(markdown, encoding="utf-8")
    try:
        output_label = str(args.output.resolve().relative_to(REPO_ROOT))
    except ValueError:
        output_label = str(args.output)
    summary = {
        "output": output_label,
        "providers": {
            name: {"provider": result["provider"], "decision": decisions[name]}
            for name, result in results.items()
        },
    }
    print(json.dumps(summary, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
