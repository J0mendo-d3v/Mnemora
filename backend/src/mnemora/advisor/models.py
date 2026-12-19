"""Frozen advisor domain models (S6, S7, S9, S11; D5, D6).

Direct model construction raises ``pydantic.ValidationError``. Trust boundaries
(repositories and services) call ``Model.parse(...)``, which translates a
``pydantic.ValidationError`` into the typed ``AdvisorValidationError`` while
keeping the original messages.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Self
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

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


def _format_validation_errors(exc: ValidationError) -> str:
    parts: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"])
        message = str(error["msg"])
        parts.append(f"{location}: {message}" if location else message)
    return "; ".join(parts)


def advisor_validation_error(exc: ValidationError, *, model: str) -> AdvisorValidationError:
    """Translate a pydantic validation failure into the typed domain error."""
    return AdvisorValidationError(f"{model}: {_format_validation_errors(exc)}")


class AdvisorModel(BaseModel):
    """Base model whose ``parse`` factory raises the typed domain error."""

    @classmethod
    def parse(cls, data: object) -> Self:
        try:
            return cls.model_validate(data)
        except ValidationError as exc:
            raise advisor_validation_error(exc, model=cls.__name__) from exc


def _validate_context_budget(value: int) -> int:
    if value < MIN_CONTEXT_BUDGET_BYTES or value > HARD_MAX_CONTEXT_BUDGET_BYTES:
        raise AdvisorValidationError(
            f"context_budget_bytes must be between {MIN_CONTEXT_BUDGET_BYTES} and "
            f"{HARD_MAX_CONTEXT_BUDGET_BYTES}"
        )
    return value


class Alternative(AdvisorModel):
    """An alternative supplied by the caller for the Advisor to evaluate (S7)."""

    model_config = _FROZEN

    id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    description: str = ""


class AdvisorRequest(AdvisorModel):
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


class AlternativeEvaluation(AdvisorModel):
    """Deterministic evaluation of one alternative with risks and evidence refs."""

    model_config = _FROZEN

    alternative_id: str = Field(min_length=1)
    supporting_evidence_refs: tuple[str, ...] = ()
    opposing_evidence_refs: tuple[str, ...] = ()
    score: float
    risks: tuple[str, ...] = ()


class Dictamen(AdvisorModel):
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


def dictamen_canonical_json(dictamen: Dictamen) -> str:
    """Return the canonical JSON used for dictamen persistence and hashing."""
    return json.dumps(
        dictamen.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def compute_output_hash(dictamen: Dictamen) -> str:
    """Return sha256 over the canonical JSON of the dictamen (S9)."""
    return hashlib.sha256(dictamen_canonical_json(dictamen).encode("utf-8")).hexdigest()


class VerdictRecord(AdvisorModel):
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

    @model_validator(mode="after")
    def _validate_denormalized_fields(self) -> Self:
        mismatches: list[str] = []
        if self.confidence != self.dictamen.confidence:
            mismatches.append("confidence does not match dictamen.confidence")
        if self.intervention_level != self.dictamen.intervention_level:
            mismatches.append("intervention_level does not match dictamen.intervention_level")
        if self.context_hash != self.dictamen.context_hash:
            mismatches.append("context_hash does not match dictamen.context_hash")
        if self.pip_version != self.dictamen.pip_version:
            mismatches.append("pip_version does not match dictamen.pip_version")
        if self.effective_config != self.dictamen.effective_config:
            mismatches.append("effective_config does not match dictamen.effective_config")
        if self.generator_id != self.dictamen.generator_id:
            mismatches.append("generator_id does not match dictamen.generator_id")
        if self.generator_version != self.dictamen.generator_version:
            mismatches.append("generator_version does not match dictamen.generator_version")
        expected_hash = compute_output_hash(self.dictamen)
        if self.output_hash != expected_hash:
            mismatches.append("output_hash does not match sha256 of the canonical dictamen JSON")
        if mismatches:
            raise AdvisorValidationError("; ".join(mismatches))
        return self


class VerdictSupersession(AdvisorModel):
    """Audit-ready result of superseding one proposed verdict with another."""

    model_config = _FROZEN

    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    superseded_verdict_id: str = Field(min_length=1)
    superseding_verdict_id: str = Field(min_length=1)
    previous_status: VerdictStatus
    new_status: VerdictStatus


class VerdictEvidenceRef(AdvisorModel):
    """Historical evidence snapshot reference attached to a verdict (D6).

    ``position`` is assigned deterministically by the evidence repository when
    omitted (``None``); explicit positions are preserved and must be unique.
    """

    model_config = _FROZEN

    kind: VerdictEvidenceKind
    ref_id: str = Field(min_length=1)
    memory_id: str | None = None
    stance: EvidenceStance = EvidenceStance.CONTEXT
    position: int | None = Field(default=None, ge=0)


class DecisionRecord(AdvisorModel):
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
    "AdvisorModel",
    "AdvisorRequest",
    "Alternative",
    "AlternativeEvaluation",
    "DecisionRecord",
    "Dictamen",
    "VerdictEvidenceRef",
    "VerdictRecord",
    "VerdictSupersession",
    "advisor_validation_error",
    "compute_output_hash",
    "dictamen_canonical_json",
]
