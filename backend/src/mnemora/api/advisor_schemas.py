"""Pydantic request and response contracts for advisor, profile and context API."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from mnemora.advisor.enums import (
    AuthorityRequired,
    Confidence,
    DecisionOutcome,
    Impact,
    InterventionLevel,
    VerdictStatus,
)
from mnemora.code_intel.freshness import FreshnessStatus
from mnemora.code_intel.kinds import Language
from mnemora.code_intel.query_ports import (
    MAX_FOCUS_PATH_CHARS,
    MAX_FOCUS_PATHS,
    MAX_FOCUS_SYMBOL_CHARS,
    MAX_FOCUS_SYMBOLS,
)
from mnemora.config.pip import AdvisorMode
from mnemora.context_engine.enums import ContextItemKind
from mnemora.context_engine.models import (
    DEFAULT_CONTEXT_BUDGET_BYTES,
    HARD_MAX_CONTEXT_BUDGET_BYTES,
    MIN_CONTEXT_BUDGET_BYTES,
    ChannelSelection,
    RrfParams,
)
from mnemora.memory.enums import MemoryScope, MemoryState

MAX_QUESTION_CHARS = 4000
MAX_ALTERNATIVES = 10
MAX_ALTERNATIVE_ID_CHARS = 200
MAX_ALTERNATIVE_TITLE_CHARS = 200
MAX_ALTERNATIVE_DESCRIPTION_CHARS = 2000
MAX_REASON_CHARS = 1000
MAX_CONTEXT_QUERY_CHARS = 2000
MAX_FILTER_ITEMS = 10
MAX_FILTER_ITEM_CHARS = 64
SOURCE_KIND_PATTERN = r"^[A-Za-z0-9._-]+$"


class ApiRequest(BaseModel):
    """Request base model rejecting unknown fields."""

    model_config = ConfigDict(extra="forbid")


class ApiResponse(BaseModel):
    """Response base model reading attributes from domain models."""

    model_config = ConfigDict(from_attributes=True)


class AdvisorAlternativeRequest(ApiRequest):
    """One caller-supplied alternative in an advisor evaluation request."""

    id: str = Field(min_length=1, max_length=MAX_ALTERNATIVE_ID_CHARS)
    title: str = Field(min_length=1, max_length=MAX_ALTERNATIVE_TITLE_CHARS)
    description: str = Field(default="", max_length=MAX_ALTERNATIVE_DESCRIPTION_CHARS)


class AdvisorEvaluateRequest(ApiRequest):
    """Request body for `POST /v1/advisor/evaluate`."""

    project_id: str = Field(min_length=1)
    question: str = Field(min_length=1, max_length=MAX_QUESTION_CHARS)
    alternatives: list[AdvisorAlternativeRequest] = Field(
        default_factory=list, max_length=MAX_ALTERNATIVES
    )
    impact: Impact = Impact.LOW
    context_budget_bytes: int = Field(
        default=DEFAULT_CONTEXT_BUDGET_BYTES,
        ge=MIN_CONTEXT_BUDGET_BYTES,
        le=HARD_MAX_CONTEXT_BUDGET_BYTES,
    )


class AlternativeEvaluationModel(ApiResponse):
    """Evaluation of one alternative inside the dictamen."""

    alternative_id: str
    supporting_evidence_refs: list[str]
    opposing_evidence_refs: list[str]
    score: float
    risks: list[str]


class DictamenModel(ApiResponse):
    """Full structured dictamen with every S7 field."""

    question: str
    context_and_constraints: str
    alternatives_considered: list[AlternativeEvaluationModel]
    evidence_and_sources: list[str]
    evaluation_and_risks: str
    recommendation: str
    confidence: Confidence
    authority_required: AuthorityRequired
    intervention_level: InterventionLevel
    pip_version: int
    effective_config: dict[str, object]
    context_hash: str
    generator_id: str
    generator_version: str


class CitationModel(ApiResponse):
    """One citation from the context package."""

    citation_id: str
    kind: ContextItemKind
    label: str
    locator: str | None


class UnavailableChannelModel(ApiResponse):
    """One retrieval channel that did not run and why."""

    channel: str
    reason: str | None


class EvaluateDiagnosticsModel(ApiResponse):
    """Diagnostics summary returned with an evaluation response."""

    channels_unavailable: list[UnavailableChannelModel]
    scope_violations_dropped: int
    truncated: bool
    truncated_sections: list[ContextItemKind]
    dropped_items: int


class AdvisorEvaluateResponse(ApiResponse):
    """Response body for `POST /v1/advisor/evaluate`."""

    verdict_id: str
    status: VerdictStatus
    dictamen: DictamenModel
    intervention_level: InterventionLevel
    context_hash: str
    citations: list[CitationModel]
    pip_version: int
    generator_id: str
    generator_version: str
    context_diagnostics_unavailable: bool = False
    diagnostics: EvaluateDiagnosticsModel | None = None


class VerdictResponseModel(ApiResponse):
    """Persisted verdict representation for lookup and listing."""

    id: str
    tenant_id: str
    project_id: str
    created_at: datetime
    question: str
    impact: Impact
    status: VerdictStatus
    confidence: Confidence
    intervention_level: InterventionLevel
    dictamen: DictamenModel
    context_hash: str
    pip_version: int
    effective_config: dict[str, object]
    generator_id: str
    generator_version: str
    output_hash: str


class VerdictListResponse(ApiResponse):
    """Paginated verdict listing for one project."""

    project_id: str
    status: VerdictStatus | None
    total: int
    limit: int
    offset: int
    results: list[VerdictResponseModel]


class DecisionRequest(ApiRequest):
    """Request body for `POST /v1/advisor/verdicts/{verdict_id}/decision`."""

    outcome: DecisionOutcome
    reason: str = Field(default="", max_length=MAX_REASON_CHARS)


class DecisionResponse(ApiResponse):
    """Append-only decision record returned by the decision endpoint."""

    id: str
    tenant_id: str
    project_id: str
    verdict_id: str
    decided_by: str
    outcome: DecisionOutcome
    reason: str
    created_at: datetime


class ProfileUpdateRequest(ApiRequest):
    """Request body for `PUT /v1/projects/{project_id}/profile`."""

    advisor_mode: AdvisorMode = AdvisorMode.ASSISTED
    external_models_allowed: bool = False
    context_budget_bytes: int = DEFAULT_CONTEXT_BUDGET_BYTES
    rrf: RrfParams = Field(default_factory=RrfParams)
    channels: ChannelSelection = Field(default_factory=ChannelSelection)
    default_state_filter: MemoryState = MemoryState.ACTIVE


class ProfileResponse(ApiResponse):
    """Effective project profile plus whether a stored row exists."""

    tenant_id: str
    project_id: str
    profile_version: int
    advisor_mode: AdvisorMode
    external_models_allowed: bool
    context_budget_bytes: int
    rrf: RrfParams
    channels: ChannelSelection
    default_state_filter: MemoryState
    stored: bool


FocusSymbol = Annotated[str, StringConstraints(min_length=1, max_length=MAX_FOCUS_SYMBOL_CHARS)]
FocusPath = Annotated[str, StringConstraints(min_length=1, max_length=MAX_FOCUS_PATH_CHARS)]
SourceKindFilter = Annotated[
    str,
    StringConstraints(
        min_length=1,
        max_length=MAX_FILTER_ITEM_CHARS,
        pattern=SOURCE_KIND_PATTERN,
    ),
]


class ContextBuildRequest(ApiRequest):
    """Request body for the provisional `POST /v1/context/build` endpoint."""

    project_id: str = Field(min_length=1)
    query: str = Field(min_length=1, max_length=MAX_CONTEXT_QUERY_CHARS)
    focus_symbols: list[FocusSymbol] = Field(default_factory=list, max_length=MAX_FOCUS_SYMBOLS)
    focus_paths: list[FocusPath] = Field(default_factory=list, max_length=MAX_FOCUS_PATHS)
    state_filter: MemoryState = MemoryState.ACTIVE
    source_kinds: list[SourceKindFilter] = Field(default_factory=list, max_length=MAX_FILTER_ITEMS)
    date_from: datetime | None = None
    date_to: datetime | None = None
    languages: list[Language] = Field(default_factory=list, max_length=MAX_FILTER_ITEMS)
    channels: ChannelSelection = Field(default_factory=ChannelSelection)
    budget_bytes: int = Field(
        default=DEFAULT_CONTEXT_BUDGET_BYTES,
        ge=MIN_CONTEXT_BUDGET_BYTES,
        le=HARD_MAX_CONTEXT_BUDGET_BYTES,
    )


class SpanModel(ApiResponse):
    """1-based source span of a code symbol provenance record."""

    start_line: int
    start_column: int
    end_line: int
    end_column: int


class ProvenanceModel(ApiResponse):
    """Traceable origin of one context item."""

    memory_id: str | None
    version_id: str | None
    source_ids: list[str]
    evidence_ids: list[str]
    event_id: str | None
    decision_id: str | None
    evidence_id: str | None
    code_symbol_id: str | None
    path: str | None
    span: SpanModel | None
    freshness: FreshnessStatus | None
    stale: bool


class ContextItemModel(ApiResponse):
    """One packaged context item with scores and provenance."""

    kind: ContextItemKind
    text: str
    score: float
    channel_scores: dict[str, float]
    provenance: ProvenanceModel
    scope: MemoryScope | None = None
    applies_to: list[str] = Field(default_factory=list)


class BudgetReportModel(ApiResponse):
    """Byte budget accounting with an explicitly estimated token count."""

    budget_bytes: int
    bytes_used: int
    token_estimate: int
    token_estimate_is_estimate: bool
    truncated: bool
    truncated_sections: list[ContextItemKind]
    dropped_items: int


class ContextPackageModel(ApiResponse):
    """Deterministic, hashable context snapshot."""

    items_by_section: dict[ContextItemKind, list[ContextItemModel]]
    citations: list[CitationModel]
    budget: BudgetReportModel
    recoverable_pointers: list[str]
    algorithm_version: str
    pip_version: int
    context_hash: str


class ChannelDiagnosticModel(ApiResponse):
    """Whether one retrieval channel ran, why not, and its candidate count."""

    channel: str
    used: bool
    reason: str | None
    candidates: int


class BuildDiagnosticsModel(ApiResponse):
    """Deterministic diagnostics block of one context build."""

    algorithm_version: str
    pip_version: int
    channels: list[ChannelDiagnosticModel]
    fused_candidates: int
    scope_violations_dropped: int
    redactions: int


class ContextBuildResponse(ApiResponse):
    """Response body for the provisional `POST /v1/context/build` endpoint."""

    package: ContextPackageModel
    diagnostics: BuildDiagnosticsModel
