"""Pydantic request/response contracts for the code intelligence HTTP API (S10-S13)."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from mnemora.code_intel.evidence import MAX_EVIDENCE_TOKEN_CHARS
from mnemora.code_intel.freshness import FreshnessStatus
from mnemora.code_intel.index_ports import RunCounts
from mnemora.code_intel.indexer import IndexRunKind, IndexRunStatus
from mnemora.code_intel.kinds import (
    EdgeKind,
    Language,
    ReferenceKind,
    ResolutionConfidence,
    ResolutionStrategy,
    SymbolKind,
    UnresolvedReason,
)
from mnemora.code_intel.query_ports import (
    DEFAULT_GUIDE_MAX_BYTES,
    DEFAULT_UNRESOLVED_LIMIT,
    HARD_MAX_GUIDE_MAX_BYTES,
    HARD_MAX_UNRESOLVED_LIMIT,
    MAX_EXPLORE_QUERY_CHARS,
    MAX_FOCUS_PATH_CHARS,
    MAX_FOCUS_PATHS,
    MAX_FOCUS_SYMBOL_CHARS,
    MAX_FOCUS_SYMBOLS,
    MAX_GUIDE_INTENT_CHARS,
    MIN_MAX_BYTES,
)
from mnemora.code_intel.related_tests import RelatedTestEvidence

FocusSymbol = Annotated[str, StringConstraints(min_length=1, max_length=MAX_FOCUS_SYMBOL_CHARS)]
FocusPath = Annotated[str, StringConstraints(min_length=1, max_length=MAX_FOCUS_PATH_CHARS)]


class CodeModel(BaseModel):
    """Base model allowing validation directly from domain dataclasses."""

    model_config = ConfigDict(from_attributes=True)


class CodeRunCountsModel(CodeModel):
    """All counters of one index or sync run."""

    discovered: int = 0
    created: int = 0
    modified: int = 0
    unchanged: int = 0
    deleted: int = 0
    moved: int = 0
    skipped: int = 0
    errors: int = 0
    symbols: int = 0
    edges: int = 0
    unresolved: int = 0
    duplicates_dropped: int = 0
    unsupported_constructs: int = 0


def _run_counts_model(counts: RunCounts) -> CodeRunCountsModel:
    return CodeRunCountsModel(
        discovered=counts.discovered,
        created=counts.created,
        modified=counts.modified,
        unchanged=counts.unchanged,
        deleted=counts.deleted,
        moved=counts.moved,
        skipped=counts.skipped,
        errors=counts.errors,
        symbols=counts.symbols,
        edges=counts.edges,
        unresolved=counts.unresolved,
        duplicates_dropped=counts.duplicates_dropped,
        unsupported_constructs=counts.unsupported_constructs,
    )


class CodeRunSummaryModel(CodeModel):
    """Persisted run summary exposed in freshness/status responses."""

    run_id: str
    kind: str
    status: str
    started_at: str
    finished_at: str | None
    duration_ms: int
    error_summary: str | None
    counts: CodeRunCountsModel


class CodeFreshnessModel(CodeModel):
    """Freshness block attached to every code query response (D8)."""

    status: FreshnessStatus
    is_current: bool
    created: int
    modified: int
    deleted: int
    unchanged: int
    skipped: int
    parse_errors: int
    sample_paths: list[str]
    reasons: list[str]
    last_run: CodeRunSummaryModel | None
    cached: bool = False
    age_ms: int = 0


class CodeSymbolModel(CodeModel):
    """Public symbol fields."""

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


class CodeSearchResultModel(CodeModel):
    """One search result with its BM25 score."""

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
    score: float


class CodeSearchResponseModel(CodeModel):
    """Response contract for `GET .../code/search`."""

    results: list[CodeSearchResultModel]
    limit: int
    offset: int
    kinds: list[SymbolKind]
    language: Language | None
    path_prefix: str | None
    freshness: CodeFreshnessModel


class CodeUnresolvedModel(CodeModel):
    """A non-definitive reference listed separately from graph relations."""

    source_id: str
    source_qualified_name: str
    source_file_path: str
    kind: ReferenceKind
    name: str
    confidence: ResolutionConfidence
    reason: UnresolvedReason
    candidates: list[str]
    evidence_source: str
    strategy: ResolutionStrategy
    ref_start_line: int
    ref_start_column: int
    ref_end_line: int
    ref_end_column: int
    retry_state: str


class CodeSymbolResponseModel(CodeModel):
    """Response contract for `GET .../code/symbol`."""

    symbol: CodeSymbolModel
    unresolved_refs: list[CodeUnresolvedModel]
    unresolved_limit: int
    unresolved_total: int
    unresolved_truncated: bool
    freshness: CodeFreshnessModel


class CodeEdgeModel(CodeModel):
    """A definitive edge with evidence and provenance."""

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
    depth: int


class CodeGraphNodeModel(CodeModel):
    """A reached symbol with its traversal depth."""

    depth: int
    symbol: CodeSymbolModel


class CodeGraphBoundsModel(CodeModel):
    """Applied bounded-traversal limits."""

    max_depth: int
    max_nodes: int
    max_edges: int


class CodeCoChangedFileModel(CodeModel):
    """One sibling file co-changed with the anchor in several commits."""

    path: str
    commits: int


class CodeCoChangeModel(CodeModel):
    """Optional weak co-change evidence derived from local git history (S2)."""

    files: list[CodeCoChangedFileModel]
    reason: str | None
    inspected_commits: int
    skipped_bulk_commits: int
    label: str


class CodeRelatedTestModel(CodeModel):
    """One test block statically or heuristically related to a symbol (S3)."""

    name: str
    path: str
    start_line: int
    end_line: int
    evidence: RelatedTestEvidence


class CodeDuplicateHelperModel(CodeModel):
    """One weak duplicate-helper hint: same name and shape in another file (S5)."""

    label: str
    name: str
    qualified_name: str
    file_path: str
    start_line: int
    end_line: int


class CodeReuseRuleModel(CodeModel):
    """One active reuse rule anchored to a guided file or symbol (S5)."""

    memory_id: str
    text: str
    relative_path: str
    qualified_name: str
    stale: bool
    symbol_missing: bool


class CodeGraphResponseModel(CodeModel):
    """Response contract for callers, callees, dependencies and neighborhood."""

    direction: str
    edge_kinds: list[EdgeKind]
    root: CodeSymbolModel
    nodes: list[CodeGraphNodeModel]
    relations: list[CodeEdgeModel]
    unresolved_refs: list[CodeUnresolvedModel]
    unresolved_limit: int
    unresolved_total: int
    unresolved_truncated: bool
    unresolved_callers: list[CodeUnresolvedModel] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )
    assumptions: list[str]
    bounds: CodeGraphBoundsModel
    truncated: bool
    truncated_nodes: bool
    truncated_edges: bool
    truncated_depth: bool
    returned_nodes: int
    returned_edges: int
    reached_depth: int
    freshness: CodeFreshnessModel


class CodeImpactResponseModel(CodeModel):
    """Response contract for `GET .../code/impact`."""

    root: CodeSymbolModel
    direct: list[CodeGraphNodeModel]
    transitive: list[CodeGraphNodeModel]
    nodes: list[CodeGraphNodeModel]
    relations: list[CodeEdgeModel]
    unresolved_refs: list[CodeUnresolvedModel]
    unresolved_limit: int
    unresolved_total: int
    unresolved_truncated: bool
    unresolved_callers: list[CodeUnresolvedModel] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )
    assumptions: list[str]
    bounds: CodeGraphBoundsModel
    truncated: bool
    truncated_nodes: bool
    truncated_edges: bool
    truncated_depth: bool
    returned_nodes: int
    returned_edges: int
    reached_depth: int
    freshness: CodeFreshnessModel
    co_changed: CodeCoChangeModel
    related_tests: list[CodeRelatedTestModel] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )
    duplicate_helpers: list[CodeDuplicateHelperModel] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )


class CodeProjectRegistrationRequest(BaseModel):
    """Request body for `PUT /v1/projects/{project_id}/code` (D5)."""

    root: str = Field(min_length=1, max_length=4096)
    languages: list[Language] | None = None
    extra_ignores: list[str] | None = None


class CodeProjectResponseModel(CodeModel):
    """Response contract for project registration."""

    tenant_id: str
    project_id: str
    canonical_root: str
    languages: list[Language]
    extra_ignores: list[str]
    freshness: CodeFreshnessModel


class CodeErrorFileModel(CodeModel):
    """A file with a parse or extraction error in a run result."""

    path: str
    status: str


class CodeSkippedEntryModel(CodeModel):
    """A skipped discovery entry in a run result."""

    path: str
    reason: str


class CodeIndexRunResponseModel(CodeModel):
    """Response contract for `POST .../code/index` and `POST .../code/sync`."""

    run_id: str
    tenant_id: str
    project_id: str
    kind: IndexRunKind
    status: IndexRunStatus
    started_at: str
    finished_at: str
    duration_ms: int
    counts: CodeRunCountsModel
    error_summary: str | None
    error_files: list[CodeErrorFileModel]
    skipped: list[CodeSkippedEntryModel]
    freshness: CodeFreshnessModel


class CodeStatusResponseModel(CodeModel):
    """Response contract for `GET .../code/status`."""

    tenant_id: str
    project_id: str
    canonical_root: str
    languages: list[Language]
    extra_ignores: list[str]
    freshness: CodeFreshnessModel
    last_run: CodeRunSummaryModel | None


class CodeExploreRequest(BaseModel):
    """Request body for `POST .../code/explore` (S11, D10)."""

    query: str = Field(min_length=1, max_length=MAX_EXPLORE_QUERY_CHARS)
    focus_symbols: list[FocusSymbol] = Field(default_factory=list, max_length=MAX_FOCUS_SYMBOLS)
    focus_paths: list[FocusPath] = Field(default_factory=list, max_length=MAX_FOCUS_PATHS)
    max_depth: int = Field(default=2, ge=0, le=4)
    max_nodes: int = Field(default=200, ge=1, le=500)
    max_edges: int = Field(default=500, ge=1, le=1000)
    unresolved_limit: int = Field(
        default=DEFAULT_UNRESOLVED_LIMIT, ge=1, le=HARD_MAX_UNRESOLVED_LIMIT
    )
    max_snippets: int = Field(default=20, ge=1, le=20)
    max_snippet_lines: int = Field(default=40, ge=1, le=40)
    max_chars: int = Field(default=8000, ge=200, le=200000)
    max_bytes: int = Field(default=65536, ge=MIN_MAX_BYTES, le=262144)


class CodeSnippetModel(CodeModel):
    """One bounded, hash-verified source snippet."""

    symbol_id: str
    qualified_name: str
    path: str
    start_line: int
    end_line: int
    text: str
    stale: bool
    redacted: bool
    truncated: bool


class CodeRelevantSymbolModel(CodeModel):
    """A ranked explore candidate with score and focus flag."""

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
    score: float | None
    focus: bool


class CodeCallPathModel(CodeModel):
    """A bounded chain of CALLS edges starting from an explore seed."""

    nodes: list[str]
    symbol_ids: list[str]
    edges: list[CodeEdgeModel]


class CodeEvidenceModel(CodeModel):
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


class CodeImpactSummaryModel(CodeModel):
    """Impact section embedded in `code.explore`."""

    roots: list[str]
    direct: list[CodeGraphNodeModel]
    transitive: list[CodeGraphNodeModel]
    relations: list[CodeEdgeModel]
    assumptions: list[str]
    truncated: bool
    truncated_nodes: bool
    truncated_edges: bool
    truncated_depth: bool


class CodeExploreContextLimitsModel(CodeModel):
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
    dropped_blocks: list[str]


class CodeExploreResponseModel(CodeModel):
    """Structured `code.explore` response (S11)."""

    query: str
    summary: str
    relevant_symbols: list[CodeRelevantSymbolModel]
    relations: list[CodeEdgeModel]
    call_paths: list[CodeCallPathModel]
    dependencies: list[CodeEdgeModel]
    anchors: list[CodeSymbolModel] = Field(default_factory=list, exclude_if=lambda value: not value)
    anchor_path_status: str | None = Field(default=None, exclude_if=lambda value: value is None)
    anchor_call_paths: list[CodeCallPathModel] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    unresolved_callers: list[CodeUnresolvedModel] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )
    snippets: list[CodeSnippetModel]
    impact: CodeImpactSummaryModel
    unresolved_refs: list[CodeUnresolvedModel]
    evidence: list[CodeEvidenceModel]
    freshness: CodeFreshnessModel
    context_limits: CodeExploreContextLimitsModel


class CodeGuideRequest(BaseModel):
    """Request body for `POST .../code/guide` (S4)."""

    intent: str = Field(min_length=1, max_length=MAX_GUIDE_INTENT_CHARS)
    max_bytes: int = Field(default=DEFAULT_GUIDE_MAX_BYTES, ge=1, le=HARD_MAX_GUIDE_MAX_BYTES)


class CodeGuideCallerModel(CodeModel):
    """A definitive caller of a guided symbol."""

    qualified_name: str
    file_path: str
    start_line: int
    end_line: int


class CodeGuideItemModel(CodeModel):
    """One recommended module or symbol with read coordinates and evidence."""

    qualified_name: str
    kind: SymbolKind
    file_path: str
    start_line: int
    end_line: int
    read_hint: str
    evidence_token: str | None = None
    callers: list[CodeGuideCallerModel]
    tests: list[CodeRelatedTestModel]
    co_changed: CodeCoChangeModel | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    duplicate_helpers: list[CodeDuplicateHelperModel] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )
    reuse_rules: list[CodeReuseRuleModel] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )


class CodeGuideResponseModel(CodeModel):
    """Compact budgeted `code.guide` response (S4)."""

    primary: CodeGuideItemModel | None
    secondary: list[CodeGuideItemModel]
    shown: int
    total: int
    partial: bool
    partial_reason: str | None
    freshness: CodeFreshnessModel
    text: str


class CodeEvidenceValidateRequest(BaseModel):
    """Request body for `POST .../code/evidence/validate` (S6)."""

    token: str = Field(min_length=1, max_length=MAX_EVIDENCE_TOKEN_CHARS)


class CodeEvidenceValidationModel(CodeModel):
    """Result of revalidating one portable evidence token; never file contents."""

    valid: bool
    reason: str | None
    project_id: str | None
    path: str | None
    start_line: int | None
    end_line: int | None
    current_sha256: str | None
