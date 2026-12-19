"""Frozen advisor domain models (S6, S7, S9, S11; D5, D6)."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator

from mnemora.advisor.enums import (
    AuthorityRequired,
    Confidence,
    DecisionOutcome,
    EvidenceStance,
    Impact,
    InterventionLevel,
    VerdictEvidenceKind,
    VerdictStatus,
)
from mnemora.advisor.errors import AdvisorValidationError
from mnemora.context_engine.models import (
    DEFAULT_CONTEXT_BUDGET_BYTES,
    HARD_MAX_CONTEXT_BUDGET_BYTES,
    MIN_CONTEXT_BUDGET_BYTES,
)

_FROZEN = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)
_SHA256_PATTERN = r"^[0-9a-f]{64}$"


def _new_id() -> str:
    return str(uuid4())


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _validate_context_budget(value: int) -> int:
    if value < MIN_CONTEXT_BUDGET_BYTES or value > HARD_MAX_CONTEXT_BUDGET_BYTES:
        raise AdvisorValidationError(
            f"context_budget_bytes must be between {MIN_CONTEXT_BUDGET_BYTES} and "
            f"{HARD_MAX_CONTEXT_BUDGET_BYTES}"
        )
    return value


class Alternative(BaseModel):
    """An alternative supplied by the caller for the Advisor to evaluate (S7)."""

    model_config = _FROZEN

    id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    description: str = ""


class AdvisorRequest(BaseModel):
    """Validated Advisor evaluation request (S6, S7; D5)."""

    model_config = _FROZEN

    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    question: str = Field(min_length=1)
    alternatives: tuple[Alternative, ...] = ()
    impact: Impact = Impact.LOW
    context_budget_bytes: int = DEFAULT_CONTEXT_BUDGET_BYTES

    @field_validator("context_budget_bytes")
    @classmethod
    def _budget_bounds(cls, value: int) -> int:
        return _validate_context_budget(value)


class AlternativeEvaluation(BaseModel):
    """Deterministic evaluation of one alternative with risks and evidence refs."""

    model_config = _FROZEN

    alternative_id: str = Field(min_length=1)
    supporting_evidence_refs: tuple[str, ...] = ()
    opposing_evidence_refs: tuple[str, ...] = ()
    score: float
    risks: tuple[str, ...] = ()


class Dictamen(BaseModel):
    """Structured dictamen with exactly the S7 fields plus traceability (S7, S9)."""

    model_config = _FROZEN

    question: str = Field(min_length=1)
    context_and_constraints: str
    alternatives_considered: tuple[AlternativeEvaluation, ...] = ()
    evidence_and_sources: tuple[str, ...] = ()
    evaluation_and_risks: str
    recommendation: str = Field(min_length=1)
    confidence: Confidence
    authority_required: AuthorityRequired = AuthorityRequired.USER
    intervention_level: InterventionLevel = InterventionLevel.OBSERVATION
    pip_version: int = Field(ge=1)
    effective_config: dict[str, object] = Field(default_factory=dict)
    context_hash: str = Field(pattern=_SHA256_PATTERN)
    generator_id: str = Field(min_length=1)
    generator_version: str = Field(min_length=1)


class VerdictRecord(BaseModel):
    """Persisted verdict with status, traceability and output hash (D6)."""

    model_config = _FROZEN

    id: str = Field(default_factory=_new_id, min_length=1)
    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    created_at: datetime = Field(default_factory=_utc_now)
    question: str = Field(min_length=1)
    impact: Impact
    status: VerdictStatus = VerdictStatus.PROPOSED
    confidence: Confidence
    intervention_level: InterventionLevel
    dictamen: Dictamen
    context_hash: str = Field(pattern=_SHA256_PATTERN)
    pip_version: int = Field(ge=1)
    effective_config: dict[str, object] = Field(default_factory=dict)
    generator_id: str = Field(min_length=1)
    generator_version: str = Field(min_length=1)
    output_hash: str = Field(pattern=_SHA256_PATTERN)


class VerdictEvidenceRef(BaseModel):
    """Historical evidence snapshot reference attached to a verdict (D6)."""

    model_config = _FROZEN

    kind: VerdictEvidenceKind
    ref_id: str = Field(min_length=1)
    memory_id: str | None = None
    stance: EvidenceStance = EvidenceStance.CONTEXT
    position: int = Field(default=0, ge=0)


class DecisionRecord(BaseModel):
    """Append-only human decision on a verdict (S9, D6)."""

    model_config = _FROZEN

    id: str = Field(default_factory=_new_id, min_length=1)
    tenant_id: str = Field(default="default", min_length=1)
    project_id: str = Field(min_length=1)
    verdict_id: str = Field(min_length=1)
    decided_by: str = Field(default="local-user", min_length=1)
    outcome: DecisionOutcome
    reason: str = ""
    created_at: datetime = Field(default_factory=_utc_now)


__all__ = [
    "AdvisorRequest",
    "Alternative",
    "AlternativeEvaluation",
    "DecisionRecord",
    "Dictamen",
    "VerdictEvidenceRef",
    "VerdictRecord",
]
