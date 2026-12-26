"""Pydantic request and response contracts for the process auditor API (P1)."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from mnemora.process_audit.enums import (
    ActorKind,
    EvidenceKind,
    FindingClass,
    FindingConfidence,
    FindingSeverity,
    FindingStatus,
    PendingSource,
)
from mnemora.process_audit.models import (
    EVIDENCE_REF_PATTERN,
    LOCATION_PATTERN,
    MAX_CLOSURE_REF_LENGTH,
    MAX_EVIDENCE_REFS,
    MAX_PENDING_KEY_LENGTH,
    MAX_PENDING_TITLE_LENGTH,
    MAX_PROCESS_AUDIT_REQUEST_BYTES,
    MAX_REASON_LENGTH,
    MAX_SPEC_IDS,
    MAX_WAIVED_BY_LENGTH,
    MAX_WAIVER_REASON_LENGTH,
    PENDING_KEY_PATTERN,
    RULE_ID_PATTERN,
    SCOPE_ID_PATTERN,
    Finding,
    LifecycleEvent,
    PendingItem,
    RuleStat,
)


class ProcessAuditApiRequest(BaseModel):
    """Request base model rejecting unknown fields and oversized bodies."""

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def _bounded_body(self) -> Self:
        payload = json.dumps(
            self.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        if len(payload.encode("utf-8")) > MAX_PROCESS_AUDIT_REQUEST_BYTES:
            raise ValueError(f"request body exceeds {MAX_PROCESS_AUDIT_REQUEST_BYTES} bytes")
        return self


class ProcessAuditApiResponse(BaseModel):
    """Response base model reading attributes from domain models."""

    model_config = ConfigDict(from_attributes=True)


class EvidenceRefModel(ProcessAuditApiResponse):
    """Bounded evidence reference of one finding."""

    kind: EvidenceKind
    ref: str = Field(pattern=EVIDENCE_REF_PATTERN)


class FindingResponse(ProcessAuditApiResponse):
    """One finding with its lifecycle and evidence references."""

    finding_id: str
    project_id: str
    rule_id: str
    location: str
    stable_key: str
    severity: FindingSeverity
    confidence: FindingConfidence
    finding_class: FindingClass
    specification_ids: list[str]
    evidence_refs: list[EvidenceRefModel]
    status: FindingStatus
    shown_count: int
    repeat_count: int
    reverted: bool
    last_shown_at: datetime | None
    created_at: datetime
    updated_at: datetime
    expires_at: datetime | None

    @classmethod
    def from_finding(cls, finding: Finding) -> FindingResponse:
        """Build the response contract from one stored finding."""
        return cls.model_validate(finding.model_dump(mode="python"))


class RecordFindingRequest(ProcessAuditApiRequest):
    """Request body for `POST /v1/audit/process/findings`."""

    tenant_id: str | None = None
    project_id: str = Field(min_length=1, pattern=SCOPE_ID_PATTERN)
    rule_id: str = Field(min_length=1, pattern=RULE_ID_PATTERN)
    location: str = Field(min_length=1, pattern=LOCATION_PATTERN)
    severity: FindingSeverity
    confidence: FindingConfidence
    finding_class: FindingClass
    specification_ids: list[str] = Field(default_factory=list, max_length=MAX_SPEC_IDS)
    evidence_refs: list[EvidenceRefModel] = Field(min_length=1, max_length=MAX_EVIDENCE_REFS)
    expires_at: datetime | None = None


class RecordFindingResponse(ProcessAuditApiResponse):
    """Response body for `POST /v1/audit/process/findings`."""

    finding: FindingResponse
    created: bool
    duplicate: bool
    reverted: bool
    escalation: FindingResponse | None = None


class FindingListResponse(ProcessAuditApiResponse):
    """Response body for `GET /v1/audit/process/findings`."""

    project_id: str
    findings: list[FindingResponse]
    total: int
    truncated: bool


class TransitionFindingRequest(ProcessAuditApiRequest):
    """Request body for `POST /v1/audit/process/findings/{id}/transition`."""

    tenant_id: str | None = None
    project_id: str = Field(min_length=1, pattern=SCOPE_ID_PATTERN)
    status: FindingStatus
    actor_kind: ActorKind
    reason: str = Field(default="", max_length=MAX_REASON_LENGTH)
    evidence_ref: str | None = Field(
        default=None, min_length=1, max_length=256, pattern=EVIDENCE_REF_PATTERN
    )


class LifecycleEventResponse(ProcessAuditApiResponse):
    """One appended lifecycle event row."""

    finding_id: str
    from_status: FindingStatus
    to_status: FindingStatus
    actor_kind: str
    reason: str
    evidence_ref: str | None
    created_at: datetime

    @classmethod
    def from_event(cls, event: LifecycleEvent) -> LifecycleEventResponse:
        """Build the response contract from one lifecycle event."""
        return cls.model_validate(event.model_dump(mode="python"))


class TransitionFindingResponse(ProcessAuditApiResponse):
    """Response body for a finding transition."""

    finding: FindingResponse
    event: LifecycleEventResponse


class AddPendingRequest(ProcessAuditApiRequest):
    """Request body for `POST /v1/audit/process/pending`."""

    tenant_id: str | None = None
    project_id: str = Field(min_length=1, pattern=SCOPE_ID_PATTERN)
    key: str = Field(min_length=1, max_length=MAX_PENDING_KEY_LENGTH, pattern=PENDING_KEY_PATTERN)
    title: str = Field(min_length=1, max_length=MAX_PENDING_TITLE_LENGTH)
    source: PendingSource


class PendingItemResponse(ProcessAuditApiResponse):
    """One pending register item with its backoff and closure state."""

    pending_id: str
    project_id: str
    key: str
    title: str
    source: PendingSource
    opened_at: datetime
    last_shown_at: datetime | None
    backoff_stage: int
    closed_at: datetime | None
    closure_ref: str | None
    waived_by: str | None
    waiver_reason: str | None

    @classmethod
    def from_item(cls, item: PendingItem) -> PendingItemResponse:
        """Build the response contract from one pending item."""
        return cls(
            pending_id=item.pending_id,
            project_id=item.project_id,
            key=item.item_key,
            title=item.title,
            source=item.source,
            opened_at=item.opened_at,
            last_shown_at=item.last_shown_at,
            backoff_stage=item.backoff_stage,
            closed_at=item.closed_at,
            closure_ref=item.closure_ref,
            waived_by=item.waived_by,
            waiver_reason=item.waiver_reason,
        )


class AddPendingResponse(ProcessAuditApiResponse):
    """Response body for `POST /v1/audit/process/pending`."""

    item: PendingItemResponse
    created: bool


class ClosePendingRequest(ProcessAuditApiRequest):
    """Request body for `POST /v1/audit/process/pending/{id}/close`."""

    tenant_id: str | None = None
    project_id: str = Field(min_length=1, pattern=SCOPE_ID_PATTERN)
    closure_ref: str = Field(
        min_length=1, max_length=MAX_CLOSURE_REF_LENGTH, pattern=EVIDENCE_REF_PATTERN
    )


class WaivePendingRequest(ProcessAuditApiRequest):
    """Request body for `POST /v1/audit/process/pending/{id}/waive`."""

    tenant_id: str | None = None
    project_id: str = Field(min_length=1, pattern=SCOPE_ID_PATTERN)
    waived_by: str = Field(min_length=1, max_length=MAX_WAIVED_BY_LENGTH)
    waiver_reason: str = Field(min_length=1, max_length=MAX_WAIVER_REASON_LENGTH)


class PendingDueResponse(ProcessAuditApiResponse):
    """Response body for `GET /v1/audit/process/pending`."""

    project_id: str
    due: list[PendingItemResponse]
    digest: list[PendingItemResponse]
    truncated: bool


class RuleStatResponse(ProcessAuditApiResponse):
    """Per-rule measurement counts of the S13 ledger."""

    rule_id: str
    shown: int
    acknowledged: int
    waived: int
    later_disproven: int

    @classmethod
    def from_stat(cls, stat: RuleStat) -> RuleStatResponse:
        """Build the response contract from one rule stat."""
        return cls.model_validate(stat.model_dump(mode="python"))


class RuleStatsResponse(ProcessAuditApiResponse):
    """Response body for `GET /v1/audit/process/stats`."""

    project_id: str
    rules: list[RuleStatResponse]


__all__ = [
    "AddPendingRequest",
    "AddPendingResponse",
    "ClosePendingRequest",
    "EvidenceRefModel",
    "FindingListResponse",
    "FindingResponse",
    "LifecycleEventResponse",
    "PendingDueResponse",
    "PendingItemResponse",
    "RecordFindingRequest",
    "RecordFindingResponse",
    "RuleStatResponse",
    "RuleStatsResponse",
    "TransitionFindingRequest",
    "TransitionFindingResponse",
    "WaivePendingRequest",
]
