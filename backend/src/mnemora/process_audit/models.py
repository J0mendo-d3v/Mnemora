"""Frozen process auditor models with declared bounds (S2, S9, S10, S13, S19).

Direct model construction raises ``pydantic.ValidationError``. Trust boundaries
(repositories, services and the API) call ``Model.parse(...)``, which translates
a ``pydantic.ValidationError`` into the typed ``ProcessAuditValidationError``.
Bound violations (evidence references, key length, page size, findings per
project) raise ``ProcessAuditLimitError`` because it is not a ``ValueError``.

No model carries content text: a finding stores bounded evidence references
(kind plus a bounded reference identifier) and specification ids, never the
text of a document, a diff or a conversation.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from typing import Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from mnemora.process_audit.enums import (
    ActorKind,
    EvidenceKind,
    FindingClass,
    FindingConfidence,
    FindingSeverity,
    FindingStatus,
    PendingSource,
)
from mnemora.process_audit.errors import ProcessAuditLimitError, ProcessAuditValidationError

_FROZEN = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

MAX_TENANT_LENGTH = 128
MAX_PROJECT_LENGTH = 128
MAX_ID_LENGTH = 128
MAX_RULE_ID_LENGTH = 48
MAX_LOCATION_LENGTH = 240
MAX_KEY_LENGTH = 210
MAX_EVIDENCE_REFS = 8
MAX_EVIDENCE_REF_LENGTH = 256
MAX_SPEC_IDS = 16
MAX_SPEC_ID_LENGTH = 32
MAX_REASON_LENGTH = 500
MAX_PENDING_KEY_LENGTH = 256
MAX_PENDING_TITLE_LENGTH = 200
MAX_CLOSURE_REF_LENGTH = 256
MAX_WAIVED_BY_LENGTH = 128
MAX_WAIVER_REASON_LENGTH = 500
MAX_PAGE_SIZE = 50
DEFAULT_PAGE_SIZE = 20
MAX_FINDINGS_PER_PROJECT = 200
MAX_WARNINGS_PER_SESSION = 5
ESCALATION_REPEAT_THRESHOLD = 6
MAX_PENDING_DISPLAY_ITEMS = 5
MAX_PENDING_UNCHANGED_REPEATS = 6
BACKOFF_SCHEDULE_SECONDS: tuple[int, ...] = (3600, 7200, 14400, 28800, 57600)
MAX_PROCESS_AUDIT_REQUEST_BYTES = 8 * 1024

ESCALATION_RULE_SUFFIX = ".escalated"

SCOPE_ID_PATTERN = r"^[A-Za-z0-9._:-]{1,128}$"
RULE_ID_PATTERN = r"^[a-z0-9][a-z0-9._:-]{0,47}$"
LOCATION_PATTERN = r"^[A-Za-z0-9._:/#@-]{1,240}$"
PENDING_KEY_PATTERN = r"^[A-Za-z0-9._:/#@-]{1,256}$"
EVIDENCE_REF_PATTERN = r"^[A-Za-z0-9._:/#@-]{1,256}$"
SPEC_ID_PATTERN = r"^[A-Za-z0-9._-]{1,32}$"

_RULE_ID = re.compile(RULE_ID_PATTERN)
_SPEC_ID = re.compile(SPEC_ID_PATTERN)
_EVIDENCE_REF = re.compile(EVIDENCE_REF_PATTERN)
_CLOSURE_REF = re.compile(EVIDENCE_REF_PATTERN)

_STABLE_KEY_DELIMITER = "#"
_ESCALATION_FIRST_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789"
_ESCALATION_REST_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789._:-"
_ESCALATION_FIRST_TABLE = str.maketrans(
    _ESCALATION_FIRST_CHARS,
    _ESCALATION_FIRST_CHARS[1:] + _ESCALATION_FIRST_CHARS[0],
)
_ESCALATION_REST_TABLE = str.maketrans(
    _ESCALATION_REST_CHARS,
    _ESCALATION_REST_CHARS[1:] + _ESCALATION_REST_CHARS[0],
)


class ProcessAuditModel(BaseModel):
    """Base model whose ``parse`` factory raises the typed domain error."""

    @classmethod
    def parse(cls, data: object) -> Self:
        try:
            return cls.model_validate(data)
        except ValidationError as exc:
            raise ProcessAuditValidationError(
                f"{cls.__name__}: {_format_validation_errors(exc)}"
            ) from exc


def _format_validation_errors(exc: ValidationError) -> str:
    parts: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"])
        message = str(error["msg"])
        parts.append(f"{location}: {message}" if location else message)
    return "; ".join(parts)


def canonical_json(payload: object) -> str:
    """Return canonical sorted compact JSON used for sizes and stored arrays."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def serialized_bytes(model: BaseModel) -> int:
    """Return the UTF-8 byte length of the canonical JSON of one model."""
    return len(canonical_json(model.model_dump(mode="json")).encode("utf-8"))


def ensure_utc(value: datetime, *, field: str = "created_at") -> datetime:
    """Reject naive datetimes and normalize aware ones to UTC."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be a timezone-aware UTC datetime")
    try:
        return value.astimezone(UTC)
    except OverflowError as exc:
        raise ValueError(f"{field} is outside the supported UTC range") from exc


def _reject_control_characters(value: str, *, field: str) -> str:
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError(f"{field} must not contain control characters")
    return value


def stable_key_for(rule_id: str, location: str) -> str:
    """Return the unambiguous stable key of a finding: rule id plus location.

    ``#`` cannot occur in a rule id, so the first delimiter always separates the
    rule id from the location, even when either component contains ``:``.
    """
    key = f"{rule_id}{_STABLE_KEY_DELIMITER}{location}"
    if len(key) > MAX_KEY_LENGTH:
        raise ProcessAuditLimitError(f"stable key length {len(key)} exceeds {MAX_KEY_LENGTH}")
    return key


def escalation_rule_id(rule_id: str, location: str) -> str:
    """Return a deterministic escalated rule id whose key stays within bounds.

    The readable ``<rule_id>.escalated`` form is used while it fits. Otherwise a
    length-preserving rotation within the rule id alphabet encodes the rule id
    injectively, so distinct rule ids at the same location never share an
    escalated stable key. A digest covers only a direct caller whose rule id is
    longer than the remaining key budget, a combination no stored finding has.
    """
    room = MAX_KEY_LENGTH - len(_STABLE_KEY_DELIMITER) - len(location)
    if room < 1:
        raise ProcessAuditLimitError(
            f"escalated rule id has no room within {MAX_KEY_LENGTH} key characters"
        )
    budget = min(MAX_RULE_ID_LENGTH, room)
    candidate = f"{rule_id}{ESCALATION_RULE_SUFFIX}"
    if len(candidate) <= budget:
        return candidate
    if len(rule_id) <= budget and _RULE_ID.fullmatch(rule_id) is not None:
        return rule_id[0].translate(_ESCALATION_FIRST_TABLE) + rule_id[1:].translate(
            _ESCALATION_REST_TABLE
        )
    if budget < 2:
        raise ProcessAuditLimitError(
            "escalated rule id cannot be encoded within the remaining key budget"
        )
    digest = hashlib.sha256(rule_id.encode("utf-8")).hexdigest()
    compact = f"e.{digest}"[:budget]
    if compact == rule_id:
        compact = f"x.{digest}"[:budget]
    return compact


class EvidenceRef(ProcessAuditModel):
    """Bounded reference to evidence; never content text (S2, S10)."""

    model_config = _FROZEN

    kind: EvidenceKind
    ref: str = Field(pattern=EVIDENCE_REF_PATTERN)


class FindingInput(ProcessAuditModel):
    """One finding as reported by a deterministic rule (S2, S19)."""

    model_config = _FROZEN

    tenant_id: str = Field(default="default", pattern=SCOPE_ID_PATTERN)
    project_id: str = Field(pattern=SCOPE_ID_PATTERN)
    rule_id: str = Field(pattern=RULE_ID_PATTERN)
    location: str = Field(pattern=LOCATION_PATTERN)
    severity: FindingSeverity
    confidence: FindingConfidence
    finding_class: FindingClass
    specification_ids: tuple[str, ...] = ()
    evidence_refs: tuple[EvidenceRef, ...]
    expires_at: datetime | None = None

    @field_validator("specification_ids")
    @classmethod
    def _bound_specification_ids(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(value) > MAX_SPEC_IDS:
            raise ProcessAuditLimitError(f"at most {MAX_SPEC_IDS} specification ids are allowed")
        for item in value:
            if _SPEC_ID.fullmatch(item) is None:
                raise ValueError("specification id must match the bounded identifier pattern")
        return value

    @field_validator("evidence_refs")
    @classmethod
    def _bound_evidence_refs(cls, value: tuple[EvidenceRef, ...]) -> tuple[EvidenceRef, ...]:
        if not value:
            raise ValueError("at least one evidence reference is required")
        if len(value) > MAX_EVIDENCE_REFS:
            raise ProcessAuditLimitError(
                f"at most {MAX_EVIDENCE_REFS} evidence references are allowed"
            )
        return value

    @field_validator("expires_at")
    @classmethod
    def _expires_at_utc(cls, value: datetime | None) -> datetime | None:
        return None if value is None else ensure_utc(value, field="expires_at")

    @model_validator(mode="after")
    def _key_bound(self) -> Self:
        stable_key_for(self.rule_id, self.location)
        return self

    @property
    def stable_key(self) -> str:
        """Return the stable key computed from rule and location."""
        return stable_key_for(self.rule_id, self.location)


class Finding(ProcessAuditModel):
    """Stored finding row with its lifecycle status (S19)."""

    model_config = _FROZEN

    tenant_id: str = Field(default="default", pattern=SCOPE_ID_PATTERN)
    project_id: str = Field(pattern=SCOPE_ID_PATTERN)
    finding_id: str = Field(min_length=1, max_length=MAX_ID_LENGTH)
    rule_id: str = Field(pattern=RULE_ID_PATTERN)
    location: str = Field(pattern=LOCATION_PATTERN)
    stable_key: str = Field(min_length=1, max_length=MAX_KEY_LENGTH)
    severity: FindingSeverity
    confidence: FindingConfidence
    finding_class: FindingClass
    specification_ids: tuple[str, ...] = ()
    evidence_refs: tuple[EvidenceRef, ...]
    status: FindingStatus = FindingStatus.OPEN
    shown_count: int = Field(default=0, ge=0)
    repeat_count: int = Field(default=0, ge=0)
    reverted: bool = False
    last_shown_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    expires_at: datetime | None = None

    @field_validator("specification_ids")
    @classmethod
    def _bound_specification_ids(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(value) > MAX_SPEC_IDS:
            raise ProcessAuditLimitError(f"at most {MAX_SPEC_IDS} specification ids are allowed")
        for item in value:
            if _SPEC_ID.fullmatch(item) is None:
                raise ValueError("specification id must match the bounded identifier pattern")
        return value

    @field_validator("evidence_refs")
    @classmethod
    def _bound_evidence_refs(cls, value: tuple[EvidenceRef, ...]) -> tuple[EvidenceRef, ...]:
        if not value:
            raise ValueError("at least one evidence reference is required")
        if len(value) > MAX_EVIDENCE_REFS:
            raise ProcessAuditLimitError(
                f"at most {MAX_EVIDENCE_REFS} evidence references are allowed"
            )
        return value

    @field_validator("last_shown_at", "created_at", "updated_at", "expires_at")
    @classmethod
    def _timestamps_utc(cls, value: datetime | None) -> datetime | None:
        return None if value is None else ensure_utc(value, field="timestamp")

    @model_validator(mode="after")
    def _stable_key_matches(self) -> Self:
        expected = stable_key_for(self.rule_id, self.location)
        if self.stable_key != expected:
            raise ValueError("stable_key must equal rule_id and location")
        return self


class LifecycleEvent(ProcessAuditModel):
    """One append-only lifecycle transition row (S19)."""

    model_config = _FROZEN

    finding_id: str = Field(min_length=1, max_length=MAX_ID_LENGTH)
    from_status: FindingStatus
    to_status: FindingStatus
    actor_kind: str = Field(pattern=r"^(orchestrator|check|person)$")
    reason: str = Field(default="", max_length=MAX_REASON_LENGTH)
    evidence_ref: str | None = Field(default=None, max_length=MAX_EVIDENCE_REF_LENGTH)
    created_at: datetime

    @field_validator("reason")
    @classmethod
    def _reason_clean(cls, value: str) -> str:
        return _reject_control_characters(value, field="reason")

    @field_validator("evidence_ref")
    @classmethod
    def _evidence_ref_bounded(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if _EVIDENCE_REF.fullmatch(value) is None:
            raise ValueError("evidence_ref must match the bounded reference pattern")
        return value

    @field_validator("created_at")
    @classmethod
    def _created_at_utc(cls, value: datetime) -> datetime:
        return ensure_utc(value, field="created_at")


class RecordFindingResult(ProcessAuditModel):
    """Outcome of one idempotent finding record (S10, S19)."""

    model_config = _FROZEN

    finding: Finding
    created: bool = False
    duplicate: bool = False
    reverted: bool = False
    escalation: Finding | None = None


class TransitionInput(ProcessAuditModel):
    """One requested finding lifecycle transition (S19)."""

    model_config = _FROZEN

    tenant_id: str = Field(default="default", pattern=SCOPE_ID_PATTERN)
    project_id: str = Field(pattern=SCOPE_ID_PATTERN)
    finding_id: str = Field(min_length=1, max_length=MAX_ID_LENGTH)
    status: FindingStatus
    actor_kind: ActorKind
    reason: str = Field(default="", max_length=MAX_REASON_LENGTH)
    evidence_ref: str | None = Field(default=None, max_length=MAX_EVIDENCE_REF_LENGTH)

    @field_validator("reason")
    @classmethod
    def _reason_clean(cls, value: str) -> str:
        return _reject_control_characters(value, field="reason")

    @field_validator("evidence_ref")
    @classmethod
    def _evidence_ref_bounded(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if _EVIDENCE_REF.fullmatch(value) is None:
            raise ValueError("evidence_ref must match the bounded reference pattern")
        return value


class TransitionResult(ProcessAuditModel):
    """Outcome of one finding lifecycle transition (S19)."""

    model_config = _FROZEN

    finding: Finding
    event: LifecycleEvent


class FindingPage(ProcessAuditModel):
    """Bounded page of findings matching the filters."""

    model_config = _FROZEN

    findings: tuple[Finding, ...] = ()
    total: int = Field(default=0, ge=0)
    truncated: bool = False


class DisplaySelection(ProcessAuditModel):
    """Warnings selected for one session, plus the digest and budget state."""

    model_config = _FROZEN

    session_id: str = Field(pattern=SCOPE_ID_PATTERN)
    shown: tuple[Finding, ...] = ()
    digest: tuple[Finding, ...] = ()
    budget_remaining: int = Field(default=0, ge=0)
    truncated: bool = False


class PendingItemInput(ProcessAuditModel):
    """One pending register item as reported (S9)."""

    model_config = _FROZEN

    tenant_id: str = Field(default="default", pattern=SCOPE_ID_PATTERN)
    project_id: str = Field(pattern=SCOPE_ID_PATTERN)
    key: str = Field(pattern=PENDING_KEY_PATTERN)
    title: str = Field(min_length=1, max_length=MAX_PENDING_TITLE_LENGTH)
    source: PendingSource
    opened_at: datetime | None = None

    @field_validator("title")
    @classmethod
    def _title_clean(cls, value: str) -> str:
        _reject_control_characters(value, field="title")
        if not value.strip():
            raise ValueError("title must not be blank")
        return value

    @field_validator("opened_at")
    @classmethod
    def _opened_at_utc(cls, value: datetime | None) -> datetime | None:
        return None if value is None else ensure_utc(value, field="opened_at")


class PendingItem(ProcessAuditModel):
    """Stored pending register item with its backoff and closure state (S9)."""

    model_config = _FROZEN

    tenant_id: str = Field(default="default", pattern=SCOPE_ID_PATTERN)
    project_id: str = Field(pattern=SCOPE_ID_PATTERN)
    pending_id: str = Field(min_length=1, max_length=MAX_ID_LENGTH)
    item_key: str = Field(pattern=PENDING_KEY_PATTERN)
    title: str = Field(min_length=1, max_length=MAX_PENDING_TITLE_LENGTH)
    source: PendingSource
    opened_at: datetime
    last_shown_at: datetime | None = None
    backoff_stage: int = Field(default=0, ge=0, le=MAX_PENDING_UNCHANGED_REPEATS)
    closed_at: datetime | None = None
    closure_ref: str | None = Field(default=None, max_length=MAX_CLOSURE_REF_LENGTH)
    waived_by: str | None = Field(default=None, max_length=MAX_WAIVED_BY_LENGTH)
    waiver_reason: str | None = Field(default=None, max_length=MAX_WAIVER_REASON_LENGTH)

    @field_validator("title")
    @classmethod
    def _title_clean(cls, value: str) -> str:
        return _reject_control_characters(value, field="title")

    @field_validator("opened_at", "last_shown_at", "closed_at")
    @classmethod
    def _timestamps_utc(cls, value: datetime | None) -> datetime | None:
        return None if value is None else ensure_utc(value, field="timestamp")

    @field_validator("closure_ref")
    @classmethod
    def _closure_ref_bounded(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if _CLOSURE_REF.fullmatch(value) is None:
            raise ValueError("closure_ref must match the bounded reference pattern")
        return value

    @field_validator("waived_by")
    @classmethod
    def _waived_by_clean(cls, value: str | None) -> str | None:
        if value is None:
            return None
        _reject_control_characters(value, field="waived_by")
        if not value.strip():
            raise ValueError("waived_by must not be blank")
        return value

    @field_validator("waiver_reason")
    @classmethod
    def _waiver_reason_clean(cls, value: str | None) -> str | None:
        if value is None:
            return None
        _reject_control_characters(value, field="waiver_reason")
        if not value.strip():
            raise ValueError("waiver_reason must not be blank")
        return value

    @model_validator(mode="after")
    def _closure_consistent(self) -> Self:
        if (self.waived_by is None) != (self.waiver_reason is None):
            raise ValueError("waived_by and waiver_reason must be set together")
        if self.closure_ref is not None and self.waived_by is not None:
            raise ValueError("a pending item cannot be both closed and waived")
        return self

    @property
    def is_open(self) -> bool:
        """Report whether the item is still open."""
        return self.closed_at is None


class PendingAddResult(ProcessAuditModel):
    """Outcome of one idempotent pending item add."""

    model_config = _FROZEN

    item: PendingItem
    created: bool = False


class PendingDisplay(ProcessAuditModel):
    """Pending items due for display and the digest list of the rest (S9)."""

    model_config = _FROZEN

    due: tuple[PendingItem, ...] = ()
    digest: tuple[PendingItem, ...] = ()
    truncated: bool = False


class RuleStat(ProcessAuditModel):
    """Per-rule measurement counts of the S13 ledger."""

    model_config = _FROZEN

    rule_id: str = Field(pattern=RULE_ID_PATTERN)
    shown: int = Field(default=0, ge=0)
    acknowledged: int = Field(default=0, ge=0)
    waived: int = Field(default=0, ge=0)
    later_disproven: int = Field(default=0, ge=0)


class RuleStatsReport(ProcessAuditModel):
    """Per-rule measurement report for one project scope (S13)."""

    model_config = _FROZEN

    project_id: str = Field(pattern=SCOPE_ID_PATTERN)
    rules: tuple[RuleStat, ...] = ()


__all__ = [
    "BACKOFF_SCHEDULE_SECONDS",
    "DEFAULT_PAGE_SIZE",
    "ESCALATION_REPEAT_THRESHOLD",
    "ESCALATION_RULE_SUFFIX",
    "EVIDENCE_REF_PATTERN",
    "LOCATION_PATTERN",
    "MAX_CLOSURE_REF_LENGTH",
    "MAX_EVIDENCE_REFS",
    "MAX_EVIDENCE_REF_LENGTH",
    "MAX_FINDINGS_PER_PROJECT",
    "MAX_ID_LENGTH",
    "MAX_KEY_LENGTH",
    "MAX_LOCATION_LENGTH",
    "MAX_PAGE_SIZE",
    "MAX_PENDING_DISPLAY_ITEMS",
    "MAX_PENDING_KEY_LENGTH",
    "MAX_PENDING_TITLE_LENGTH",
    "MAX_PENDING_UNCHANGED_REPEATS",
    "MAX_PROCESS_AUDIT_REQUEST_BYTES",
    "MAX_PROJECT_LENGTH",
    "MAX_REASON_LENGTH",
    "MAX_RULE_ID_LENGTH",
    "MAX_SPEC_IDS",
    "MAX_SPEC_ID_LENGTH",
    "MAX_TENANT_LENGTH",
    "MAX_WAIVED_BY_LENGTH",
    "MAX_WAIVER_REASON_LENGTH",
    "MAX_WARNINGS_PER_SESSION",
    "PENDING_KEY_PATTERN",
    "RULE_ID_PATTERN",
    "SCOPE_ID_PATTERN",
    "SPEC_ID_PATTERN",
    "DisplaySelection",
    "EvidenceRef",
    "Finding",
    "FindingInput",
    "FindingPage",
    "LifecycleEvent",
    "PendingAddResult",
    "PendingDisplay",
    "PendingItem",
    "PendingItemInput",
    "ProcessAuditModel",
    "RecordFindingResult",
    "RuleStat",
    "RuleStatsReport",
    "TransitionInput",
    "TransitionResult",
    "canonical_json",
    "ensure_utc",
    "escalation_rule_id",
    "serialized_bytes",
    "stable_key_for",
]
