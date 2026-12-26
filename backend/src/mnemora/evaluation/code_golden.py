"""Golden-query benchmark for code retrieval with counterfactual ablation (S7).

The committed golden set lives in the repository `evaluation/code_golden/`
directory: a pinned fixture project tree (small Python and TypeScript sources
with known entry points, callers and tests), a manifest with the sha256 of every
fixture file, and a list of queries with their expected files and symbols. The
loader verifies every fixture file against the manifest before a single query
runs, and refuses symlinks and unlisted files.

Scoring is deterministic and runs entirely in process with no network call:
each query is answered by the shipped code search, code explore and compact
code guide, and the ranked symbols and files are scored with recall@1, recall@3
and recall@5 plus hit@1 and hit@3 over the expected labels. The ablation runner
re-scores the same queries with one ranking input or budget switched off at a
time through public parameters or evaluation-only read-port wrappers, so a
ranking change has a measurable delta instead of a claim.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mnemora.code_intel.cochange import CoChangeService
from mnemora.code_intel.explore import CodeExploreService, ExploreQuery
from mnemora.code_intel.guide import CodeGuideService, GuideQuery
from mnemora.code_intel.kinds import EdgeKind, Language, SymbolKind
from mnemora.code_intel.paths import validate_relative_path
from mnemora.code_intel.queries import CodeQueryService
from mnemora.code_intel.query_ports import (
    CodeQueryReadPort,
    QueryEdge,
    QuerySearchHit,
    QuerySymbol,
    QueryUnresolvedResult,
)
from mnemora.code_intel.registration import RegisteredProject
from mnemora.evaluation.isolation import FixedClock, isolated_workspace
from mnemora.evaluation.support import (
    build_code_stack,
    make_settings,
    open_eval_database,
    register_and_index_project,
)
from mnemora.retrieval.quality import recall_at_k

GOLDEN_ROOT = Path(__file__).resolve().parents[4] / "evaluation" / "code_golden"
MANIFEST_FILENAME = "manifest.json"
QUERIES_FILENAME = "queries.json"
FIXTURE_DIRNAME = "fixture"
SCHEMA_VERSION = 1

RECALL_KS = (1, 3, 5)
HIT_KS = (1, 3)
TOP_K = 5
SURFACES = ("search", "explore", "guide")
UNITS = ("symbols", "files")
BASELINE_VARIANT = "full"
GUIDE_MAX_BYTES = 1200
TIGHT_GUIDE_MAX_BYTES = 600
TENANT_ID = "eval"
PROJECT_ID = "code-golden"
ROUND_DIGITS = 4

_NAME_ORDER_POOL = 40
_FIXTURE_LANGUAGES = (Language.PYTHON, Language.TYPESCRIPT)
_TEST_DIR_NAMES = frozenset({"test", "tests", "__tests__"})
_TEST_FILE_TOKENS = frozenset({"test", "tests", "spec"})
_HISTORY_PAIRS = (
    ("app/models.py", "app/orders.py"),
    ("src/models.ts", "src/billing.ts"),
)
_HISTORY_COMMIT_ENV = {
    "GIT_AUTHOR_NAME": "Mnemora Golden Fixture",
    "GIT_AUTHOR_EMAIL": "golden@example.invalid",
    "GIT_COMMITTER_NAME": "Mnemora Golden Fixture",
    "GIT_COMMITTER_EMAIL": "golden@example.invalid",
    "GIT_AUTHOR_DATE": "2021-01-01T00:00:00Z",
    "GIT_COMMITTER_DATE": "2021-01-01T00:00:00Z",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "LC_ALL": "C",
}
_GIT_COMMIT_FLAGS = ("-c", "commit.gpgsign=false")


class GoldenSetError(ValueError):
    """Raised when the committed golden set or its manifest cannot be trusted."""


@dataclass(frozen=True, slots=True)
class GoldenQuery:
    """One golden query with the files and symbols a correct answer contains."""

    id: str
    query: str
    expected_files: tuple[str, ...]
    expected_symbols: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RelationGoldenQuery:
    """One golden callers/callees query over a pinned fixture symbol."""

    id: str
    relation: str
    qualified_name: str
    expected_symbols: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class GoldenSet:
    """A verified golden set: manifest digest, fixture files and queries."""

    root: Path
    fixture_root: Path
    manifest_sha256: str
    files: tuple[tuple[str, str], ...]
    queries: tuple[GoldenQuery, ...]


@dataclass(frozen=True, slots=True)
class VariantSpec:
    """One ablation variant: the ranking inputs it keeps and the ones it drops."""

    label: str
    description: str
    cochange: bool
    verified_tests: bool
    name_order: bool
    guide_max_bytes: int

    def parameters(self) -> dict[str, Any]:
        return {
            "cochange": self.cochange,
            "verified_tests": self.verified_tests,
            "name_order": self.name_order,
            "guide_max_bytes": self.guide_max_bytes,
        }


VARIANTS: tuple[VariantSpec, ...] = (
    VariantSpec(
        label="full",
        description=(
            "the shipped ranking: BM25 score with deterministic qualified-name and id "
            "tie-break, co-change evidence and verified test proof attached to the guide, "
            "default guide byte budget"
        ),
        cochange=True,
        verified_tests=True,
        name_order=False,
        guide_max_bytes=GUIDE_MAX_BYTES,
    ),
    VariantSpec(
        label="without_cochange",
        description="co-change evidence not attached to the guide (public constructor)",
        cochange=False,
        verified_tests=True,
        name_order=False,
        guide_max_bytes=GUIDE_MAX_BYTES,
    ),
    VariantSpec(
        label="without_verified_tests",
        description=(
            "verified test proof hidden from the guide items (evaluation-only read-port "
            "wrapper), so an item no longer spends budget on its test block"
        ),
        cochange=True,
        verified_tests=False,
        name_order=False,
        guide_max_bytes=GUIDE_MAX_BYTES,
    ),
    VariantSpec(
        label="name_order_only",
        description=(
            "BM25 score flattened (evaluation-only read-port wrapper), so only the "
            "deterministic qualified-name order remains"
        ),
        cochange=True,
        verified_tests=True,
        name_order=True,
        guide_max_bytes=GUIDE_MAX_BYTES,
    ),
    VariantSpec(
        label="tight_budget",
        description=("guide byte budget lowered to 600 through the public max_bytes parameter"),
        cochange=True,
        verified_tests=True,
        name_order=False,
        guide_max_bytes=TIGHT_GUIDE_MAX_BYTES,
    ),
)


RELATION_QUERIES: tuple[RelationGoldenQuery, ...] = (
    RelationGoldenQuery(
        id="callers-render-invoice",
        relation="callers",
        qualified_name="app.invoices.render_invoice",
        expected_symbols=(
            "app.invoices.InvoiceService.issue",
            "app.main.main",
            "tests.test_invoices.test_render_invoice_names_the_user",
        ),
    ),
    RelationGoldenQuery(
        id="callees-main",
        relation="callees",
        qualified_name="app.main.main",
        expected_symbols=(
            "app.invoices.render_invoice",
            "app.orders.place_order",
        ),
    ),
    RelationGoldenQuery(
        id="callers-build-user",
        relation="callers",
        qualified_name="app.models.build_user",
        expected_symbols=(
            "app.invoices.render_invoice",
            "app.orders.OrderService.place_order",
        ),
    ),
    RelationGoldenQuery(
        id="callers-format-report",
        relation="callers",
        qualified_name="src/reports.formatReport",
        expected_symbols=(
            "src/index.runBilling",
            "src/reports.ReportService.publish",
            "tests/reports.test.testFormatReport",
        ),
    ),
    RelationGoldenQuery(
        id="callees-run-billing",
        relation="callees",
        qualified_name="src/index.runBilling",
        expected_symbols=(
            "src/billing.chargeCustomer",
            "src/reports.formatReport",
        ),
    ),
    RelationGoldenQuery(
        id="callers-charge-customer",
        relation="callers",
        qualified_name="src/billing.chargeCustomer",
        expected_symbols=(
            "src/index.runBilling",
            "tests/billing.test.testChargeCustomer",
        ),
    ),
    RelationGoldenQuery(
        id="callees-report-publish",
        relation="callees",
        qualified_name="src/reports.ReportService.publish",
        expected_symbols=("src/reports.formatReport",),
    ),
    RelationGoldenQuery(
        id="callers-spend-report",
        relation="callers",
        qualified_name="src/spend.SpendReporter.report",
        expected_symbols=("src/spend.recordSpend",),
    ),
    RelationGoldenQuery(
        id="callees-record-spend",
        relation="callees",
        qualified_name="src/spend.recordSpend",
        expected_symbols=("src/spend.SpendReporter.report",),
    ),
)


# --- loader ---------------------------------------------------------------------------


def _object(value: object, *, where: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise GoldenSetError(f"{where} must be a JSON object")
    return value


def _sequence(value: object, *, where: str) -> list[Any]:
    if not isinstance(value, list):
        raise GoldenSetError(f"{where} must be a JSON list")
    return value


def _text(source: Mapping[str, Any], key: str, *, where: str) -> str:
    value = source.get(key)
    if not isinstance(value, str) or not value.strip():
        raise GoldenSetError(f"{where}.{key} must be a non-empty string")
    return value


def _read_json(path: Path) -> tuple[bytes, Mapping[str, Any]]:
    if not path.is_file():
        raise GoldenSetError(f"golden set file missing: {path.name}")
    raw = path.read_bytes()
    try:
        parsed: object = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise GoldenSetError(f"{path.name} is not valid JSON: {exc}") from exc
    return raw, _object(parsed, where=path.name)


def _safe_relative(value: object, *, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise GoldenSetError(f"{where} must be a non-empty repository-relative path")
    try:
        return validate_relative_path(value)
    except ValueError as exc:
        raise GoldenSetError(f"{where}: {exc}") from exc


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_manifest_entries(root: Path, manifest: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    entries = _sequence(manifest.get("files"), where="manifest.files")
    if not entries:
        raise GoldenSetError("manifest.files must not be empty")
    declared: dict[str, str] = {}
    for index, item in enumerate(entries):
        where = f"manifest.files[{index}]"
        entry = _object(item, where=where)
        path = _safe_relative(entry.get("path"), where=f"{where}.path")
        sha256 = _text(entry, "sha256", where=where)
        if path in declared:
            raise GoldenSetError(f"manifest.files declares {path!r} more than once")
        declared[path] = sha256
    fixture_root = root / FIXTURE_DIRNAME
    if not fixture_root.is_dir():
        raise GoldenSetError(f"fixture directory missing: {FIXTURE_DIRNAME}")
    for candidate in sorted(fixture_root.rglob("*")):
        relative = candidate.relative_to(fixture_root).as_posix()
        if candidate.is_symlink():
            raise GoldenSetError(f"fixture file must not be a symlink: {relative}")
        if candidate.is_file() and relative not in declared:
            raise GoldenSetError(f"fixture file not listed in manifest: {relative}")
    for path in sorted(declared):
        target = fixture_root / path
        if target.is_symlink():
            raise GoldenSetError(f"fixture file must not be a symlink: {path}")
        if not target.is_file():
            raise GoldenSetError(f"fixture file missing: {path}")
        actual = _sha256(target)
        if actual != declared[path]:
            raise GoldenSetError(f"fixture file sha256 mismatch: {path}")
    return tuple((path, declared[path]) for path in sorted(declared))


def _load_queries(
    queries_doc: Mapping[str, Any], declared: Sequence[str]
) -> tuple[GoldenQuery, ...]:
    declared_files = set(declared)
    entries = _sequence(queries_doc.get("queries"), where="queries.queries")
    if not entries:
        raise GoldenSetError("queries.queries must not be empty")
    queries: list[GoldenQuery] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(entries):
        where = f"queries[{index}]"
        entry = _object(item, where=where)
        query_id = _text(entry, "id", where=where)
        if query_id in seen_ids:
            raise GoldenSetError(f"duplicate query id: {query_id}")
        seen_ids.add(query_id)
        text = _text(entry, "query", where=where)
        expected_files = tuple(
            _safe_relative(value, where=f"{where}.expected_files[{position}]")
            for position, value in enumerate(
                _sequence(entry.get("expected_files"), where=f"{where}.expected_files")
            )
        )
        if not expected_files:
            raise GoldenSetError(f"{where}.expected_files must not be empty")
        for expected_file in expected_files:
            if expected_file not in declared_files:
                raise GoldenSetError(
                    f"{where}.expected_files names a file outside the manifest: {expected_file}"
                )
        expected_symbols = tuple(
            _text({"value": value}, "value", where=f"{where}.expected_symbols[{position}]")
            for position, value in enumerate(
                _sequence(entry.get("expected_symbols"), where=f"{where}.expected_symbols")
            )
        )
        if not expected_symbols:
            raise GoldenSetError(f"{where}.expected_symbols must not be empty")
        queries.append(
            GoldenQuery(
                id=query_id,
                query=text,
                expected_files=expected_files,
                expected_symbols=expected_symbols,
            )
        )
    return tuple(queries)


def load_golden_set(root: Path | None = None) -> GoldenSet:
    """Load and verify the committed golden set, refusing any tampered fixture file."""
    golden_root = GOLDEN_ROOT if root is None else Path(root)
    manifest_bytes, manifest = _read_json(golden_root / MANIFEST_FILENAME)
    version = manifest.get("schema_version")
    if version != SCHEMA_VERSION:
        raise GoldenSetError(f"manifest.schema_version must be {SCHEMA_VERSION}, got {version!r}")
    files = _load_manifest_entries(golden_root, manifest)
    _raw, queries_doc = _read_json(golden_root / QUERIES_FILENAME)
    queries_version = queries_doc.get("schema_version")
    if queries_version != SCHEMA_VERSION:
        raise GoldenSetError(
            f"queries.schema_version must be {SCHEMA_VERSION}, got {queries_version!r}"
        )
    queries = _load_queries(queries_doc, [path for path, _sha in files])
    return GoldenSet(
        root=golden_root,
        fixture_root=golden_root / FIXTURE_DIRNAME,
        manifest_sha256=hashlib.sha256(manifest_bytes).hexdigest(),
        files=files,
        queries=queries,
    )


# --- scoring --------------------------------------------------------------------------


def metric_keys() -> tuple[str, ...]:
    """Return the score keys reported for each unit, in stable order."""
    return tuple(f"recall@{k}" for k in RECALL_KS) + tuple(f"hit@{k}" for k in HIT_KS)


def _dedupe(items: Sequence[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    ordered: list[str] = []
    for item in items:
        if item in seen:
            continue
        seen.add(item)
        ordered.append(item)
    return tuple(ordered)


def _unit_metrics(ranked: Sequence[str], expected: Sequence[str]) -> dict[str, float]:
    relevance = {label: 1 for label in expected}
    metrics: dict[str, float] = {}
    for k in RECALL_KS:
        metrics[f"recall@{k}"] = round(recall_at_k(ranked, relevance, k), ROUND_DIGITS)
    for k in HIT_KS:
        hit = 1.0 if any(label in relevance for label in ranked[:k]) else 0.0
        metrics[f"hit@{k}"] = hit
    return metrics


def score_ranking(
    ranked_symbols: Sequence[str],
    ranked_files: Sequence[str],
    query: GoldenQuery,
) -> dict[str, dict[str, float]]:
    """Score one ranking against the query's expected symbols and files."""
    symbols = _dedupe(ranked_symbols)
    files = _dedupe(ranked_files)
    return {
        "symbols": _unit_metrics(symbols, query.expected_symbols),
        "files": _unit_metrics(files, query.expected_files),
    }


def _mean_metrics(
    per_query: Sequence[Mapping[str, Mapping[str, Any]]],
    *,
    surface: str,
    unit: str,
) -> dict[str, float]:
    keys = metric_keys()
    total = len(per_query)
    if total == 0:
        return {key: 0.0 for key in keys}
    return {
        key: round(
            sum(item[surface]["metrics"][unit][key] for item in per_query) / total,
            ROUND_DIGITS,
        )
        for key in keys
    }


def _delta(value: float, baseline: float) -> float:
    difference = round(value - baseline, ROUND_DIGITS)
    return 0.0 if difference == 0 else difference


# --- evaluation-only read-port wrappers -----------------------------------------------


class _ReadPortProxy:
    """Delegate every `CodeQueryReadPort` method to the wrapped port."""

    def __init__(self, inner: CodeQueryReadPort) -> None:
        self._inner: CodeQueryReadPort = inner

    def search_symbols(
        self,
        query: str,
        *,
        tenant_id: str,
        project_id: str,
        kinds: Sequence[SymbolKind] = (),
        language: Language | None = None,
        path_prefix: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[QuerySearchHit, ...]:
        return self._inner.search_symbols(
            query,
            tenant_id=tenant_id,
            project_id=project_id,
            kinds=kinds,
            language=language,
            path_prefix=path_prefix,
            limit=limit,
            offset=offset,
        )

    def get_symbol(self, symbol_id: str, *, tenant_id: str, project_id: str) -> QuerySymbol | None:
        return self._inner.get_symbol(symbol_id, tenant_id=tenant_id, project_id=project_id)

    def find_symbols_by_qualified_name(
        self, qualified_name: str, *, tenant_id: str, project_id: str
    ) -> tuple[QuerySymbol, ...]:
        return self._inner.find_symbols_by_qualified_name(
            qualified_name, tenant_id=tenant_id, project_id=project_id
        )

    def find_symbols_by_name(
        self,
        name: str,
        *,
        tenant_id: str,
        project_id: str,
        limit: int = 20,
    ) -> tuple[QuerySymbol, ...]:
        return self._inner.find_symbols_by_name(
            name, tenant_id=tenant_id, project_id=project_id, limit=limit
        )

    def get_module_for_file(
        self, relative_path: str, *, tenant_id: str, project_id: str
    ) -> QuerySymbol | None:
        return self._inner.get_module_for_file(
            relative_path, tenant_id=tenant_id, project_id=project_id
        )

    def get_file_sha256(self, relative_path: str, *, tenant_id: str, project_id: str) -> str | None:
        return self._inner.get_file_sha256(
            relative_path, tenant_id=tenant_id, project_id=project_id
        )

    def list_symbols_by_path_prefix(
        self,
        path_prefix: str,
        *,
        tenant_id: str,
        project_id: str,
        limit: int = 50,
    ) -> tuple[QuerySymbol, ...]:
        return self._inner.list_symbols_by_path_prefix(
            path_prefix, tenant_id=tenant_id, project_id=project_id, limit=limit
        )

    def outgoing_edges(
        self,
        symbol_id: str,
        *,
        tenant_id: str,
        project_id: str,
        edge_kinds: Sequence[EdgeKind] = (),
    ) -> tuple[QueryEdge, ...]:
        return self._inner.outgoing_edges(
            symbol_id, tenant_id=tenant_id, project_id=project_id, edge_kinds=edge_kinds
        )

    def incoming_edges(
        self,
        symbol_id: str,
        *,
        tenant_id: str,
        project_id: str,
        edge_kinds: Sequence[EdgeKind] = (),
    ) -> tuple[QueryEdge, ...]:
        return self._inner.incoming_edges(
            symbol_id, tenant_id=tenant_id, project_id=project_id, edge_kinds=edge_kinds
        )

    def unresolved_refs(
        self,
        *,
        tenant_id: str,
        project_id: str,
        source_symbol_ids: Sequence[str] = (),
        candidate_symbol_ids: Sequence[str] = (),
        target_names: Sequence[str] = (),
        target_suffixes: Sequence[str] = (),
        limit: int = 100,
    ) -> QueryUnresolvedResult:
        return self._inner.unresolved_refs(
            tenant_id=tenant_id,
            project_id=project_id,
            source_symbol_ids=source_symbol_ids,
            candidate_symbol_ids=candidate_symbol_ids,
            target_names=target_names,
            target_suffixes=target_suffixes,
            limit=limit,
        )


class _NameOrderPort(_ReadPortProxy):
    """Flatten the BM25 score so only the deterministic name order remains."""

    def search_symbols(
        self,
        query: str,
        *,
        tenant_id: str,
        project_id: str,
        kinds: Sequence[SymbolKind] = (),
        language: Language | None = None,
        path_prefix: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[QuerySearchHit, ...]:
        pool = max(limit + offset, _NAME_ORDER_POOL)
        hits = self._inner.search_symbols(
            query,
            tenant_id=tenant_id,
            project_id=project_id,
            kinds=kinds,
            language=language,
            path_prefix=path_prefix,
            limit=pool,
            offset=0,
        )
        ordered = sorted(hits, key=lambda hit: (hit.symbol.qualified_name, hit.symbol.id))
        return tuple(
            QuerySearchHit(symbol=hit.symbol, score=0.0) for hit in ordered[offset : offset + limit]
        )


def _is_test_path(path: str) -> bool:
    parts = path.replace("\\", "/").split("/")
    if not parts:
        return False
    if any(part.lower() in _TEST_DIR_NAMES for part in parts[:-1]):
        return True
    tokens = parts[-1].replace(".", "_").split("_")
    return any(token.lower() in _TEST_FILE_TOKENS for token in tokens if token)


class _HideVerifiedTestsPort(_ReadPortProxy):
    """Hide the CALLS proof from test blocks so no verified test is attached."""

    def incoming_edges(
        self,
        symbol_id: str,
        *,
        tenant_id: str,
        project_id: str,
        edge_kinds: Sequence[EdgeKind] = (),
    ) -> tuple[QueryEdge, ...]:
        edges = self._inner.incoming_edges(
            symbol_id, tenant_id=tenant_id, project_id=project_id, edge_kinds=edge_kinds
        )
        return tuple(
            edge
            for edge in edges
            if not (edge.edge_kind is EdgeKind.CALLS and _is_test_path(edge.source_file_path))
        )


# --- fixture history for the co-change ablation ---------------------------------------


def _git_env() -> dict[str, str]:
    env = {"PATH": os.environ.get("PATH", "")}
    env.update(_HISTORY_COMMIT_ENV)
    return env


def _run_git(repository: Path, *args: str) -> None:
    try:
        completed = subprocess.run(
            ["git", "-C", str(repository), *args],
            check=False,
            capture_output=True,
            env=_git_env(),
            timeout=30,
        )
    except FileNotFoundError as exc:
        raise GoldenSetError(
            "git executable not found: the golden set builds a pinned history for the "
            "co-change ablation"
        ) from exc
    except subprocess.SubprocessError as exc:
        raise GoldenSetError(f"git history build failed: {exc}") from exc
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
        raise GoldenSetError(f"git history build failed: {detail or 'git error'}")


def _build_fixture_history(project_root: Path) -> None:
    """Commit a pinned history where each fixture pair changes together twice."""
    _run_git(project_root, "init", "-q", "-b", "main")
    _run_git(project_root, "add", "-A")
    _run_git(project_root, *_GIT_COMMIT_FLAGS, "commit", "-q", "-m", "fixture: initial import")
    for index, pair in enumerate(_HISTORY_PAIRS):
        marker = f"# golden history marker {index}\n"
        for name in pair:
            target = project_root / name
            target.write_text(target.read_text(encoding="utf-8") + marker, encoding="utf-8")
        _run_git(project_root, "add", "-A")
        _run_git(
            project_root,
            *_GIT_COMMIT_FLAGS,
            "commit",
            "-q",
            "-m",
            f"fixture: change {pair[0]} with {pair[1]}",
        )
        for name in pair:
            target = project_root / name
            text = target.read_text(encoding="utf-8")
            target.write_text(text[: -len(marker)], encoding="utf-8")
        _run_git(project_root, "add", "-A")
        _run_git(
            project_root,
            *_GIT_COMMIT_FLAGS,
            "commit",
            "-q",
            "-m",
            f"fixture: revert {pair[0]} with {pair[1]}",
        )


# --- scoring run ----------------------------------------------------------------------


def _ranking_items(guide: Any) -> tuple[tuple[str, ...], tuple[str, ...]]:
    items = ([guide.primary] if guide.primary is not None else []) + list(guide.secondary)
    return (
        _dedupe([item.qualified_name for item in items]),
        _dedupe([item.file_path for item in items]),
    )


def _run_variant(
    *,
    spec: VariantSpec,
    stack: Any,
    project: RegisteredProject,
    golden: GoldenSet,
) -> list[dict[str, Any]]:
    port: Any = stack.read_port
    if not spec.verified_tests:
        port = _HideVerifiedTestsPort(port)
    if spec.name_order:
        port = _NameOrderPort(port)
    cochange = CoChangeService(file_system=stack.file_system) if spec.cochange else None
    query_service = CodeQueryService(read_port=port, freshness=stack.freshness)
    explore_service = CodeExploreService(read_port=port, freshness=stack.freshness)
    guide_service = CodeGuideService(
        read_port=port,
        freshness=stack.freshness,
        cochange=cochange,
    )
    per_query: list[dict[str, Any]] = []
    for query in golden.queries:
        search = query_service.search(project, query=query.query, limit=TOP_K)
        explore = explore_service.explore(project, ExploreQuery(query=query.query))
        guide = guide_service.guide(
            project, GuideQuery(intent=query.query, max_bytes=spec.guide_max_bytes)
        )
        rankings = {
            "search": (
                _dedupe([hit.qualified_name for hit in search.results])[:TOP_K],
                _dedupe([hit.file_path for hit in search.results])[:TOP_K],
            ),
            "explore": (
                _dedupe([hit.qualified_name for hit in explore.relevant_symbols])[:TOP_K],
                _dedupe([hit.file_path for hit in explore.relevant_symbols])[:TOP_K],
            ),
            "guide": tuple(values[:TOP_K] for values in _ranking_items(guide)),
        }
        surfaces: dict[str, Any] = {}
        for surface in SURFACES:
            ranked_symbols, ranked_files = rankings[surface]
            surfaces[surface] = {
                "ranked_symbols": list(ranked_symbols),
                "ranked_files": list(ranked_files),
                "metrics": score_ranking(ranked_symbols, ranked_files, query),
            }
        per_query.append({"query": query, "surfaces": surfaces})
    return per_query


def _run_relation_queries(
    query_service: CodeQueryService,
    project: RegisteredProject,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for query in RELATION_QUERIES:
        if query.relation == "callers":
            response = query_service.callers(
                project, qualified_name=query.qualified_name, max_depth=1
            )
            observed = (
                ()
                if response is None
                else tuple(sorted({edge.source_qualified_name for edge in response.relations}))
            )
        else:
            response = query_service.callees(
                project, qualified_name=query.qualified_name, max_depth=1
            )
            observed = (
                ()
                if response is None
                else tuple(sorted({edge.target_qualified_name for edge in response.relations}))
            )
        expected = tuple(sorted(query.expected_symbols))
        results.append(
            {
                "id": query.id,
                "relation": query.relation,
                "qualified_name": query.qualified_name,
                "expected_symbols": list(expected),
                "observed_symbols": list(observed),
                "passed": observed == expected,
            }
        )
    return results


def evaluate_code_golden(golden_root: Path | None = None) -> dict[str, Any]:
    """Score the committed golden set for every ranking variant, deterministically."""
    golden = load_golden_set(golden_root)
    with isolated_workspace() as workspace:
        project_root = workspace.root / "project"
        shutil.copytree(golden.fixture_root, project_root)
        _build_fixture_history(project_root)
        database_path = workspace.path("code_golden.db")
        connection = open_eval_database(database_path, busy_timeout_ms=1000)
        try:
            clock = FixedClock()
            stack = build_code_stack(
                connection, make_settings(database_path, workspace.root), clock=clock
            )
            project, _run = register_and_index_project(
                stack,
                tenant_id=TENANT_ID,
                project_id=PROJECT_ID,
                root=project_root,
                clock=clock,
                languages=_FIXTURE_LANGUAGES,
            )
            relation_results = _run_relation_queries(
                CodeQueryService(read_port=stack.read_port, freshness=stack.freshness),
                project,
            )
            variant_results: dict[str, list[dict[str, Any]]] = {}
            for spec in VARIANTS:
                variant_results[spec.label] = _run_variant(
                    spec=spec, stack=stack, project=project, golden=golden
                )
        finally:
            connection.close()

    baseline_rows = variant_results[BASELINE_VARIANT]
    baseline_per_query = [row["surfaces"] for row in baseline_rows]
    baseline_metrics = {
        surface: {
            unit: _mean_metrics(baseline_per_query, surface=surface, unit=unit) for unit in UNITS
        }
        for surface in SURFACES
    }
    variant_documents: list[dict[str, Any]] = []
    for spec in VARIANTS:
        rows = variant_results[spec.label]
        per_query = [row["surfaces"] for row in rows]
        metrics = {
            surface: {unit: _mean_metrics(per_query, surface=surface, unit=unit) for unit in UNITS}
            for surface in SURFACES
        }
        deltas = {
            surface: {
                unit: {
                    key: _delta(metrics[surface][unit][key], baseline_metrics[surface][unit][key])
                    for key in metric_keys()
                }
                for unit in UNITS
            }
            for surface in SURFACES
        }
        changed_queries = [
            row["query"].id
            for row, base in zip(rows, baseline_rows, strict=True)
            if any(
                row["surfaces"][surface]["metrics"][unit][key]
                != base["surfaces"][surface]["metrics"][unit][key]
                for surface in SURFACES
                for unit in UNITS
                for key in metric_keys()
            )
        ]
        variant_documents.append(
            {
                "label": spec.label,
                "description": spec.description,
                "parameters": spec.parameters(),
                "metrics": metrics,
                "deltas": deltas,
                "changed_queries": changed_queries,
            }
        )

    query_documents: list[dict[str, Any]] = []
    for index, query in enumerate(golden.queries):
        base_surfaces = baseline_rows[index]["surfaces"]
        variants_for_query: dict[str, Any] = {}
        for spec in VARIANTS:
            surfaces = variant_results[spec.label][index]["surfaces"]
            changed = [
                surface
                for surface in SURFACES
                if any(
                    surfaces[surface]["metrics"][unit][key]
                    != base_surfaces[surface]["metrics"][unit][key]
                    for unit in UNITS
                    for key in metric_keys()
                )
            ]
            variants_for_query[spec.label] = {"changed_surfaces": changed}
        query_documents.append(
            {
                "id": query.id,
                "query": query.query,
                "expected_files": list(query.expected_files),
                "expected_symbols": list(query.expected_symbols),
                "baseline": {surface: base_surfaces[surface] for surface in SURFACES},
                "variants": variants_for_query,
            }
        )

    return {
        "golden_set": {
            "fixture": FIXTURE_DIRNAME,
            "manifest": MANIFEST_FILENAME,
            "queries_file": QUERIES_FILENAME,
            "manifest_sha256": golden.manifest_sha256,
            "manifest_verified": True,
            "fixture_files": len(golden.files),
            "queries": len(golden.queries),
        },
        "scoring": {
            "top_k": TOP_K,
            "recall_ks": list(RECALL_KS),
            "hit_ks": list(HIT_KS),
            "units": list(UNITS),
            "surfaces": list(SURFACES),
            "guide_max_bytes": GUIDE_MAX_BYTES,
            "tight_guide_max_bytes": TIGHT_GUIDE_MAX_BYTES,
            "round_digits": ROUND_DIGITS,
        },
        "baseline": {"variant": BASELINE_VARIANT, "metrics": baseline_metrics},
        "variants": variant_documents,
        "queries": query_documents,
        "relations": relation_results,
    }


__all__ = [
    "BASELINE_VARIANT",
    "FIXTURE_DIRNAME",
    "GOLDEN_ROOT",
    "HIT_KS",
    "MANIFEST_FILENAME",
    "QUERIES_FILENAME",
    "RECALL_KS",
    "RELATION_QUERIES",
    "SCHEMA_VERSION",
    "SURFACES",
    "TOP_K",
    "UNITS",
    "VARIANTS",
    "GoldenQuery",
    "GoldenSet",
    "GoldenSetError",
    "RelationGoldenQuery",
    "VariantSpec",
    "evaluate_code_golden",
    "load_golden_set",
    "metric_keys",
    "score_ranking",
]
