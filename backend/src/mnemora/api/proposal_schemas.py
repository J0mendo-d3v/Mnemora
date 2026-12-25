"""Pydantic request and response contracts for memory proposals (S5, S12)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from mnemora.config.tiering import MAX_VETO_WINDOW, MIN_VETO_WINDOW, Tier2ProjectConfig
from mnemora.curator.model import CuratorModelProfile, CuratorModelResponse
from mnemora.curator.reuse import (
    MAX_REUSE_DOMAIN_CHARS,
    MAX_REUSE_ENTRY_PATH_CHARS,
    MAX_REUSE_GUIDANCE_CHARS,
    MAX_REUSE_SYMBOL_CHARS,
)
from mnemora.ingestion.sanitization import contains_secret_like
from mnemora.proposals.enums import (
    ProposalAutomationStatus,
    ProposalOrigin,
    ProposalStatus,
    ProposalTier,
)
from mnemora.proposals.models import (
    MAX_ACTOR_CHARS,
    MAX_PROPOSAL_OPERATIONS,
    MAX_REASON_CHARS,
    MAX_SUMMARY_CHARS,
    MemoryProposal,
    ProposalDecisionResult,
    ProposalOperation,
)


def _no_secret(value: str | None) -> str | None:
    if value is not None and contains_secret_like(value):
        raise ValueError("must not contain credential-like content")
    return value


class ProposalCreateRequest(BaseModel):
    """Request body for drafting one reviewable memory proposal."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    tenant_id: str | None = None
    project_id: str = Field(min_length=1)
    origin: ProposalOrigin = ProposalOrigin.AGENT
    summary: str = Field(min_length=1, max_length=MAX_SUMMARY_CHARS)
    actor: str = Field(min_length=1, max_length=MAX_ACTOR_CHARS)
    operations: tuple[ProposalOperation, ...] = Field(
        min_length=1, max_length=MAX_PROPOSAL_OPERATIONS
    )

    @field_validator("summary", "actor")
    @classmethod
    def _no_secret_text(cls, value: str | None) -> str | None:
        return _no_secret(value)


class RelationDetectionRequest(BaseModel):
    """Request body for one deterministic S7 relation detection run."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    tenant_id: str | None = None
    project_id: str = Field(min_length=1)


class ProposalDecisionRequest(BaseModel):
    """Request body for applying one pending proposal."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    actor: str = Field(min_length=1, max_length=MAX_ACTOR_CHARS)
    idempotency_key: str = Field(min_length=1)
    operations_digest: str | None = Field(
        default=None, min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$"
    )

    @field_validator("actor", "idempotency_key")
    @classmethod
    def _no_secret_text(cls, value: str | None) -> str | None:
        return _no_secret(value)


class ProposalRejectRequest(BaseModel):
    """Request body for rejecting one pending proposal with an optional reason."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    actor: str = Field(min_length=1, max_length=MAX_ACTOR_CHARS)
    idempotency_key: str = Field(min_length=1)
    reason: str | None = Field(default=None, min_length=1, max_length=MAX_REASON_CHARS)

    @field_validator("actor", "idempotency_key", "reason")
    @classmethod
    def _no_secret_text(cls, value: str | None) -> str | None:
        return _no_secret(value)


class ProposalUndoRequest(BaseModel):
    """Request body for undoing one auto-applied Tier 2 proposal."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    actor: str = Field(min_length=1, max_length=MAX_ACTOR_CHARS)
    reason: str = Field(min_length=1, max_length=MAX_REASON_CHARS)
    idempotency_key: str = Field(min_length=1)

    @field_validator("actor", "reason", "idempotency_key")
    @classmethod
    def _no_secret_text(cls, value: str | None) -> str | None:
        return _no_secret(value)


class Tier2ConfigUpdateRequest(BaseModel):
    """Request body for updating one project's Tier 2 auto-apply config."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    enabled: bool
    veto_window_seconds: int = Field(
        ge=int(MIN_VETO_WINDOW.total_seconds()),
        le=int(MAX_VETO_WINDOW.total_seconds()),
    )
    actor: str = Field(min_length=1, max_length=MAX_ACTOR_CHARS)

    @field_validator("actor")
    @classmethod
    def _no_secret_text(cls, value: str | None) -> str | None:
        return _no_secret(value)


class Tier2ConfigResponse(BaseModel):
    """Public representation of one project's Tier 2 auto-apply config."""

    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    enabled: bool
    veto_window_seconds: int
    updated_at: datetime | None = None
    updated_by: str | None = None

    @classmethod
    def from_config(cls, config: Tier2ProjectConfig) -> Tier2ConfigResponse:
        """Map the stored config entity, including implicit defaults, to its contract."""
        return cls(
            tenant_id=config.tenant_id,
            project_id=config.project_id,
            enabled=config.enabled,
            veto_window_seconds=int(config.veto_window.total_seconds()),
            updated_at=config.updated_at,
            updated_by=config.updated_by,
        )


class ProposalResponse(BaseModel):
    """Public representation of one stored proposal."""

    id: str = Field(min_length=1)
    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    origin: ProposalOrigin
    status: ProposalStatus | ProposalAutomationStatus
    tier: ProposalTier
    summary: str = Field(min_length=1)
    operations: tuple[ProposalOperation, ...]
    operations_digest: str = Field(min_length=64, max_length=64)
    base_versions: dict[str, str]
    created_at: datetime
    decided_at: datetime | None = None
    decided_by: str | None = None

    @classmethod
    def from_proposal(cls, proposal: MemoryProposal) -> ProposalResponse:
        """Map the stored entity to its public contract."""
        status = proposal.status
        if not isinstance(status, (ProposalStatus, ProposalAutomationStatus)):
            raise ValueError(f"unsupported proposal status {status!r}")
        return cls(
            id=proposal.id,
            tenant_id=proposal.tenant_id,
            project_id=proposal.project_id,
            origin=proposal.origin,
            status=status,
            tier=proposal.tier,
            summary=proposal.summary,
            operations=proposal.operations,
            operations_digest=proposal.operations_digest,
            base_versions=proposal.base_versions,
            created_at=proposal.created_at,
            decided_at=proposal.decided_at,
            decided_by=proposal.decided_by,
        )


class ReflectRequest(BaseModel):
    """Request body for one deterministic S10 reflection run."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    tenant_id: str | None = None
    project_id: str = Field(min_length=1)


class ReflectResponse(BaseModel):
    """Proposals drafted by one reflection run."""

    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    proposals: list[ProposalResponse]


class RelationDetectionResponse(BaseModel):
    """Relation proposals created by one detection run."""

    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    proposals: list[ProposalResponse]


class ProposalListResponse(BaseModel):
    """Response contract for `GET /v1/memory/proposals`."""

    proposals: list[ProposalResponse]


class ReuseRuleCreateRequest(BaseModel):
    """Request body for `POST /v1/memory/proposals/reuse-rules` (S5)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    tenant_id: str | None = None
    project_id: str = Field(min_length=1)
    domain_label: str = Field(min_length=1, max_length=MAX_REUSE_DOMAIN_CHARS)
    entry_path: str = Field(min_length=1, max_length=MAX_REUSE_ENTRY_PATH_CHARS)
    symbol: str | None = Field(default=None, min_length=1, max_length=MAX_REUSE_SYMBOL_CHARS)
    guidance: str = Field(min_length=1, max_length=MAX_REUSE_GUIDANCE_CHARS)
    actor: str = Field(min_length=1, max_length=MAX_ACTOR_CHARS)

    @field_validator(
        "project_id",
        "domain_label",
        "entry_path",
        "symbol",
        "guidance",
        "actor",
    )
    @classmethod
    def _no_secret_text(cls, value: str | None) -> str | None:
        return _no_secret(value)


class ProposalDecisionResponse(BaseModel):
    """Response contract for apply and reject decisions."""

    proposal: ProposalResponse
    changed_memory_ids: list[str]
    stale_memory_id: str | None = None

    @classmethod
    def from_result(cls, result: ProposalDecisionResult) -> ProposalDecisionResponse:
        """Map a decision result to its public contract."""
        return cls(
            proposal=ProposalResponse.from_proposal(result.proposal),
            changed_memory_ids=list(result.changed_memory_ids),
            stale_memory_id=result.stale_memory_id,
        )


class CuratorModelProfileRequest(BaseModel):
    """Harness-supplied model choice; the profile id is computed by the server."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    provider_id: str = Field(min_length=1, max_length=200)
    model_id: str = Field(min_length=1, max_length=200)
    reasoning_effort: str | None = Field(default=None, min_length=1, max_length=32)

    @field_validator("provider_id", "model_id", "reasoning_effort")
    @classmethod
    def _no_secret_text(cls, value: str | None) -> str | None:
        return _no_secret(value)

    def to_profile(self) -> CuratorModelProfile:
        """Build the pinned profile, raising ValueError on invalid combinations."""
        return CuratorModelProfile(
            provider_id=self.provider_id,
            model_id=self.model_id,
            reasoning_effort=self.reasoning_effort,
        )


class CuratorModelRequestRequest(BaseModel):
    """Request body for the bounded review request a harness model may draft from."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    tenant_id: str | None = None
    project_id: str = Field(min_length=1)
    memory_id: str = Field(min_length=1, max_length=200)
    candidate_ids: tuple[str, ...] | None = Field(default=None, max_length=5)
    profile: CuratorModelProfileRequest


class CuratorModelRequestResponse(BaseModel):
    """The exact bounded payload the harness may send to its model (S15)."""

    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    profile_id: str = Field(min_length=1)
    request: dict[str, object]


class CuratorModelDraftRequest(BaseModel):
    """Request body submitting one model response for the sent candidates."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    tenant_id: str | None = None
    project_id: str = Field(min_length=1)
    memory_id: str = Field(min_length=1, max_length=200)
    candidate_ids: tuple[str, ...] = Field(min_length=1, max_length=5)
    profile: CuratorModelProfileRequest
    response: CuratorModelResponse


class CuratorModelDraftResponse(BaseModel):
    """Pending proposals drafted from one validated model response."""

    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    proposals: list[ProposalResponse]
