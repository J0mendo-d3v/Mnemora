"""Read ports and value objects for bounded code queries and `code.explore` (S10, S11)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

from mnemora.code_intel.cochange import CoChangeEvidence
from mnemora.code_intel.duplicate_helpers import DuplicateHelper
from mnemora.code_intel.freshness import FreshnessReport, FreshnessStatus
from mnemora.code_intel.index_ports import RunCounts, StoredRun
from mnemora.code_intel.kinds import (
    EdgeKind,
    Language,
    ReferenceKind,
    ResolutionConfidence,
    ResolutionStrategy,
    SymbolKind,
    UnresolvedReason,
)
from mnemora.code_intel.related_tests import CodeRelatedTest
from mnemora.code_intel.reuse_rules import CodeReuseRule

DEFAULT_MAX_DEPTH = 2
HARD_MAX_DEPTH = 4
DEFAULT_MAX_NODES = 200
HARD_MAX_NODES = 500
DEFAULT_MAX_EDGES = 500
HARD_MAX_EDGES = 1000
DEFAULT_UNRESOLVED_LIMIT = 100
HARD_MAX_UNRESOLVED_LIMIT = 500
DEFAULT_MAX_SNIPPETS = 20
HARD_MAX_SNIPPETS = 20
DEFAULT_MAX_SNIPPET_LINES = 40
HARD_MAX_SNIPPET_LINES = 40
DEFAULT_MAX_CHARS = 8000
MIN_MAX_CHARS = 200
HARD_MAX_CHARS = 200000
DEFAULT_MAX_BYTES = 64 * 1024
MIN_MAX_BYTES = 4096
HARD_MAX_BYTES = 256 * 1024
MAX_EXPLORE_QUERY_CHARS = 2000
ECHO_MAX_QUERY_CHARS = 200
MAX_FOCUS_SYMBOLS = 20
MAX_FOCUS_PATHS = 20
MAX_FOCUS_SYMBOL_CHARS = 512
MAX_FOCUS_PATH_CHARS = 512
DEFAULT_GUIDE_MAX_BYTES = 1200
HARD_MAX_GUIDE_MAX_BYTES = 4000
GUIDE_MAX_ITEMS = 3
MAX_GUIDE_INTENT_CHARS = 512
GUIDE_PARTIAL_BUDGET = "budget_exhausted"
GUIDE_PARTIAL_ITEM_LIMIT = "item_limit"
ANCHOR_PATH_FOUND = "found"
ANCHOR_PATH_NO_DEFINITIVE_PATH = "no_definitive_path"
ANCHOR_PATH_TRUNCATED = "truncated"


class CodeQueryValidationError(ValueError):
    """Raised when query input violates a bound or validation rule (HTTP 422)."""


@dataclass(frozen=True, slots=True)
class QuerySymbol:
    """A symbol row read from persistence, including its file language."""

    id: str
    tenant_id: str
    project_id: str
    kind: SymbolKind
    name: str
    qualified_name: str
    file_path: str
    language: Language
    start_line: int
    start_column: int
    end_line: int
    end_column: int
    signature: str | None
    exported: bool
    parent_symbol_id: str | None


@dataclass(frozen=True, slots=True)
class QuerySearchHit:
    """One BM25-ranked symbol search result with its score."""

    symbol: QuerySymbol
    score: float


@dataclass(frozen=True, slots=True)
class QueryEdge:
    """A definitive persisted edge with endpoint metadata."""

    edge_kind: EdgeKind
    source_id: str
    source_qualified_name: str
    source_file_path: str
    source_kind: SymbolKind
    target_id: str
    target_qualified_name: str
    target_file_path: str
    target_kind: SymbolKind
    confidence: ResolutionConfidence
    strategy: ResolutionStrategy
    evidence_source: str
    ref_start_line: int
    ref_start_column: int
    ref_end_line: int
    ref_end_column: int


@dataclass(frozen=True, slots=True)
class QueryUnresolvedRef:
    """A non-definitive persisted reference (never traversed as an edge)."""

    source_id: str
    source_qualified_name: str
    source_file_path: str
    kind: ReferenceKind
    name: str
    confidence: ResolutionConfidence
    reason: UnresolvedReason
    candidates: tuple[str, ...]
    evidence_source: str
    strategy: ResolutionStrategy
    ref_start_line: int
    ref_start_column: int
    ref_end_line: int
    ref_end_column: int
    retry_state: str


@dataclass(frozen=True, slots=True)
class CodeSymbolView:
    """Public symbol representation returned by query and explore responses."""

    id: str
    tenant_id: str
    project_id: str
    kind: SymbolKind
    name: str
    qualified_name: str
    file_path: str
    language: Language
    start_line: int
    start_column: int
    end_line: int
    end_column: int
    signature: str | None
    exported: bool


@dataclass(frozen=True, slots=True)
class CodeSearchHit(CodeSymbolView):
    """One public search result: symbol fields plus its BM25 score."""

    score: float


@dataclass(frozen=True, slots=True)
class CodeEdgeView:
    """A definitive edge with evidence, provenance and traversal depth."""

    edge_kind: EdgeKind
    source_id: str
    source_qualified_name: str
    source_file_path: str
    source_kind: SymbolKind
    target_id: str
    target_qualified_name: str
    target_file_path: str
    target_kind: SymbolKind
    confidence: ResolutionConfidence
    strategy: ResolutionStrategy
    evidence_source: str
    ref_start_line: int
    ref_start_column: int
    ref_end_line: int
    ref_end_column: int
    depth: int = 1


@dataclass(frozen=True, slots=True)
class CodeGraphNode:
    """A reached symbol with its traversal depth."""

    depth: int
    symbol: CodeSymbolView


@dataclass(frozen=True, slots=True)
class CodeUnresolvedView:
    """A non-definitive reference listed separately from graph relations."""

    source_id: str
    source_qualified_name: str
    source_file_path: str
    kind: ReferenceKind
    name: str
    confidence: ResolutionConfidence
    reason: UnresolvedReason
    candidates: tuple[str, ...]
    evidence_source: str
    strategy: ResolutionStrategy
    ref_start_line: int
    ref_start_column: int
    ref_end_line: int
    ref_end_column: int
    retry_state: str


@dataclass(frozen=True, slots=True)
class QueryUnresolvedResult:
    """One bounded unresolved-reference query result plus its total match count."""

    references: tuple[QueryUnresolvedRef, ...] = ()
    total: int = 0


@dataclass(frozen=True, slots=True)
class CodeRunSummary:
    """Persisted run summary embedded in freshness and status responses."""

    run_id: str
    kind: str
    status: str
    started_at: str
    finished_at: str | None
    duration_ms: int
    error_summary: str | None
    counts: RunCounts


@dataclass(frozen=True, slots=True)
class CodeFreshnessInfo:
    """Freshness block attached to every code query response (D8)."""

    status: FreshnessStatus
    is_current: bool
    created: int
    modified: int
    deleted: int
    unchanged: int
    skipped: int
    parse_errors: int
    sample_paths: tuple[str, ...]
    reasons: tuple[str, ...]
    last_run: CodeRunSummary | None
    cached: bool = False
    age_ms: int = 0


@dataclass(frozen=True, slots=True)
class CodeGraphBounds:
    """Applied bounded-traversal limits."""

    max_depth: int
    max_nodes: int
    max_edges: int


@dataclass(frozen=True, slots=True)
class CodeSearchResponse:
    """Response for symbol search."""

    results: tuple[CodeSearchHit, ...]
    limit: int
    offset: int
    kinds: tuple[SymbolKind, ...]
    language: Language | None
    path_prefix: str | None
    freshness: CodeFreshnessInfo


@dataclass(frozen=True, slots=True)
class CodeSymbolResponse:
    """Response for symbol definition lookup."""

    symbol: CodeSymbolView
    unresolved_refs: tuple[CodeUnresolvedView, ...]
    unresolved_limit: int
    unresolved_total: int
    unresolved_truncated: bool
    freshness: CodeFreshnessInfo


@dataclass(frozen=True, slots=True)
class CodeGraphResponse:
    """Response for callers, callees, dependencies, inheritance and neighborhood."""

    direction: str
    edge_kinds: tuple[EdgeKind, ...]
    root: CodeSymbolView
    nodes: tuple[CodeGraphNode, ...]
    relations: tuple[CodeEdgeView, ...]
    unresolved_refs: tuple[CodeUnresolvedView, ...]
    unresolved_limit: int
    unresolved_total: int
    unresolved_truncated: bool
    assumptions: tuple[str, ...]
    bounds: CodeGraphBounds
    truncated: bool
    truncated_nodes: bool
    truncated_edges: bool
    truncated_depth: bool
    returned_nodes: int
    returned_edges: int
    reached_depth: int
    freshness: CodeFreshnessInfo
    unresolved_callers: tuple[CodeUnresolvedView, ...] = ()


@dataclass(frozen=True, slots=True)
class CodeImpactResponse:
    """Response for direct and transitive impact of one symbol."""

    root: CodeSymbolView
    direct: tuple[CodeGraphNode, ...]
    transitive: tuple[CodeGraphNode, ...]
    nodes: tuple[CodeGraphNode, ...]
    relations: tuple[CodeEdgeView, ...]
    unresolved_refs: tuple[CodeUnresolvedView, ...]
    unresolved_limit: int
    unresolved_total: int
    unresolved_truncated: bool
    assumptions: tuple[str, ...]
    bounds: CodeGraphBounds
    truncated: bool
    truncated_nodes: bool
    truncated_edges: bool
    truncated_depth: bool
    returned_nodes: int
    returned_edges: int
    reached_depth: int
    freshness: CodeFreshnessInfo
    co_changed: CoChangeEvidence = field(default_factory=CoChangeEvidence)
    related_tests: tuple[CodeRelatedTest, ...] = ()
    duplicate_helpers: tuple[DuplicateHelper, ...] = ()
    unresolved_callers: tuple[CodeUnresolvedView, ...] = ()


@dataclass(frozen=True, slots=True)
class CodeSnippet:
    """One bounded, hash-verified source snippet (never a whole file)."""

    symbol_id: str
    qualified_name: str
    path: str
    start_line: int
    end_line: int
    text: str
    stale: bool
    redacted: bool
    truncated: bool


@dataclass(frozen=True, slots=True)
class CodeRelevantSymbol(CodeSymbolView):
    """A ranked explore candidate with its score and focus flag."""

    score: float | None
    focus: bool


@dataclass(frozen=True, slots=True)
class CodeCallPath:
    """A bounded chain of CALLS edges starting from an explore seed."""

    nodes: tuple[str, ...]
    symbol_ids: tuple[str, ...]
    edges: tuple[CodeEdgeView, ...]


@dataclass(frozen=True, slots=True)
class CodeEvidence:
    """Provenance for one definitive relation."""

    relation_kind: EdgeKind
    source: str
    target: str
    confidence: ResolutionConfidence
    strategy: ResolutionStrategy
    evidence_source: str
    file_path: str
    ref_start_line: int
    ref_end_line: int


@dataclass(frozen=True, slots=True)
class CodeImpactSummary:
    """Impact section embedded in `code.explore`."""

    roots: tuple[str, ...]
    direct: tuple[CodeGraphNode, ...]
    transitive: tuple[CodeGraphNode, ...]
    relations: tuple[CodeEdgeView, ...]
    assumptions: tuple[str, ...]
    truncated: bool
    truncated_nodes: bool
    truncated_edges: bool
    truncated_depth: bool


@dataclass(frozen=True, slots=True)
class CodeExploreContextLimits:
    """Budgets applied and truncation counters for `code.explore`."""

    max_depth: int
    max_nodes: int
    max_edges: int
    max_snippets: int
    max_snippet_lines: int
    max_chars: int
    max_bytes: int
    returned_nodes: int
    returned_edges: int
    returned_snippets: int
    returned_chars: int
    response_bytes: int
    redacted_snippets: int
    stale_snippets: int
    truncated: bool
    truncated_nodes: bool
    truncated_edges: bool
    truncated_depth: bool
    truncated_snippets: bool
    truncated_chars: bool
    truncated_call_paths: bool
    truncated_anchors: bool
    truncated_anchor_call_paths: bool
    truncated_unresolved_callers: bool
    truncated_relevant_symbols: bool
    truncated_relations: bool
    truncated_dependencies: bool
    truncated_unresolved_refs: bool
    truncated_evidence: bool
    truncated_impact: bool
    truncated_response_budget: bool
    truncated_summary: bool
    query_truncated: bool
    unresolved_limit: int
    unresolved_effective_limit: int
    unresolved_budget_shrunk: bool
    unresolved_total: int
    unresolved_truncated: bool
    dropped_blocks: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CodeExploreResponse:
    """Structured `code.explore` response (S11)."""

    query: str
    summary: str
    relevant_symbols: tuple[CodeRelevantSymbol, ...]
    relations: tuple[CodeEdgeView, ...]
    call_paths: tuple[CodeCallPath, ...]
    dependencies: tuple[CodeEdgeView, ...]
    snippets: tuple[CodeSnippet, ...]
    impact: CodeImpactSummary
    unresolved_refs: tuple[CodeUnresolvedView, ...]
    evidence: tuple[CodeEvidence, ...]
    freshness: CodeFreshnessInfo
    context_limits: CodeExploreContextLimits
    anchors: tuple[CodeSymbolView, ...] = ()
    anchor_path_status: str | None = None
    anchor_call_paths: tuple[CodeCallPath, ...] | None = None
    unresolved_callers: tuple[CodeUnresolvedView, ...] = ()


@dataclass(frozen=True, slots=True)
class CodeGuideCaller:
    """A definitive caller of a guided symbol."""

    qualified_name: str
    file_path: str
    start_line: int
    end_line: int


@dataclass(frozen=True, slots=True)
class CodeGuideItem:
    """One recommended module or symbol with read coordinates and verified evidence."""

    qualified_name: str
    kind: SymbolKind
    file_path: str
    start_line: int
    end_line: int
    read_hint: str
    evidence_token: str | None = None
    callers: tuple[CodeGuideCaller, ...] = ()
    tests: tuple[CodeRelatedTest, ...] = ()
    co_changed: CoChangeEvidence | None = None
    duplicate_helpers: tuple[DuplicateHelper, ...] = ()
    reuse_rules: tuple[CodeReuseRule, ...] = ()


@dataclass(frozen=True, slots=True)
class CodeGuideResponse:
    """Compact budgeted code guide answer for agents (S4)."""

    primary: CodeGuideItem | None
    secondary: tuple[CodeGuideItem, ...]
    shown: int
    total: int
    partial: bool
    partial_reason: str | None
    freshness: CodeFreshnessInfo
    text: str


class CodeQueryReadPort(Protocol):
    """Read-only persistence operations needed by code query services."""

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
    ) -> tuple[QuerySearchHit, ...]: ...

    def get_symbol(
        self, symbol_id: str, *, tenant_id: str, project_id: str
    ) -> QuerySymbol | None: ...

    def find_symbols_by_qualified_name(
        self, qualified_name: str, *, tenant_id: str, project_id: str
    ) -> tuple[QuerySymbol, ...]: ...

    def find_symbols_by_name(
        self, name: str, *, tenant_id: str, project_id: str, limit: int = 20
    ) -> tuple[QuerySymbol, ...]: ...

    def get_module_for_file(
        self, relative_path: str, *, tenant_id: str, project_id: str
    ) -> QuerySymbol | None: ...

    def get_file_sha256(
        self, relative_path: str, *, tenant_id: str, project_id: str
    ) -> str | None: ...

    def list_symbols_by_path_prefix(
        self,
        path_prefix: str,
        *,
        tenant_id: str,
        project_id: str,
        limit: int = 50,
    ) -> tuple[QuerySymbol, ...]: ...

    def outgoing_edges(
        self,
        symbol_id: str,
        *,
        tenant_id: str,
        project_id: str,
        edge_kinds: Sequence[EdgeKind] = (),
    ) -> tuple[QueryEdge, ...]: ...

    def incoming_edges(
        self,
        symbol_id: str,
        *,
        tenant_id: str,
        project_id: str,
        edge_kinds: Sequence[EdgeKind] = (),
    ) -> tuple[QueryEdge, ...]: ...

    def unresolved_refs(
        self,
        *,
        tenant_id: str,
        project_id: str,
        source_symbol_ids: Sequence[str] = (),
        candidate_symbol_ids: Sequence[str] = (),
        target_names: Sequence[str] = (),
        target_suffixes: Sequence[str] = (),
        limit: int = DEFAULT_UNRESOLVED_LIMIT,
    ) -> QueryUnresolvedResult: ...


def validate_traversal_bounds(
    *,
    max_depth: int,
    max_nodes: int,
    max_edges: int,
) -> None:
    """Reject bounds outside the documented hard limits (S10, D10)."""
    if max_depth < 0 or max_depth > HARD_MAX_DEPTH:
        raise CodeQueryValidationError(f"max_depth must be between 0 and {HARD_MAX_DEPTH}")
    if max_nodes < 1 or max_nodes > HARD_MAX_NODES:
        raise CodeQueryValidationError(f"max_nodes must be between 1 and {HARD_MAX_NODES}")
    if max_edges < 1 or max_edges > HARD_MAX_EDGES:
        raise CodeQueryValidationError(f"max_edges must be between 1 and {HARD_MAX_EDGES}")


def validate_unresolved_limit(limit: int) -> None:
    """Reject unresolved-reference limits outside the documented hard range."""
    if limit < 1 or limit > HARD_MAX_UNRESOLVED_LIMIT:
        raise CodeQueryValidationError(
            f"unresolved_limit must be between 1 and {HARD_MAX_UNRESOLVED_LIMIT}"
        )


def run_summary(run: StoredRun | None) -> CodeRunSummary | None:
    """Convert a stored run into its public summary shape."""
    if run is None:
        return None
    return CodeRunSummary(
        run_id=run.id,
        kind=run.kind,
        status=run.status,
        started_at=run.started_at,
        finished_at=run.finished_at,
        duration_ms=run.duration_ms,
        error_summary=run.error_summary,
        counts=run.counts,
    )


def _public_freshness_reason(reason: str) -> str:
    """Keep OSError details (which may include server paths) out of responses."""
    if reason.startswith("discovery_failed:"):
        return "discovery_failed"
    return reason


def freshness_info(report: FreshnessReport) -> CodeFreshnessInfo:
    """Build the public freshness block; PENDING/DEGRADED is never current."""
    return CodeFreshnessInfo(
        status=report.status,
        is_current=report.status is FreshnessStatus.SYNCED,
        created=report.created,
        modified=report.modified,
        deleted=report.deleted,
        unchanged=report.unchanged,
        skipped=report.skipped,
        parse_errors=report.parse_errors,
        sample_paths=report.sample_paths,
        reasons=tuple(_public_freshness_reason(reason) for reason in report.reasons),
        last_run=run_summary(report.last_run),
        cached=report.cached,
        age_ms=report.age_ms,
    )
