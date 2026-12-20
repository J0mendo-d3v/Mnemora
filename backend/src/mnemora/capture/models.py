"""Frozen capture journal models with strict limits (S6, S7; D3, D4).

Direct model construction raises ``pydantic.ValidationError``. Trust boundaries
(repositories and services) call ``Model.parse(...)``, which translates a
``pydantic.ValidationError`` into the typed ``CaptureValidationError``. Limit
violations (batch size, serialized bytes, collection sizes) raise the typed
``CaptureLimitError`` directly because it is not a ``ValueError``.

No model carries free-text content: events identify a session, harness, actor,
timestamp, event type, tool metadata and relative path references only.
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
    ValidationInfo,
    field_validator,
    model_validator,
)

from mnemora.capture.enums import CaptureEventType, CaptureOutcome
from mnemora.capture.errors import CaptureLimitError, CaptureValidationError
from mnemora.capture.redaction import (
    contains_secret_like,
    redact_counts,
    redact_path_ref,
    redact_text,
    sanitize_path_ref,
)

_FROZEN = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

MAX_SESSION_ID_LENGTH = 128
MAX_SOURCE_LENGTH = 32
MAX_HARNESS_LENGTH = 64
MAX_ACTOR_LENGTH = 64
MAX_TOOL_NAME_LENGTH = 64
MAX_PATH_REFS = 20
MAX_PATH_LENGTH = 512
MAX_COUNTS = 10
MAX_COUNT_KEY_LENGTH = 32
MAX_EVIDENCE_REF_LENGTH = 256
MAX_DURATION_MS = 86_400_000
MAX_BATCH_EVENTS = 100
MAX_EVENT_BYTES = 4096
MAX_BATCH_BYTES = 256 * 1024

SESSION_ID_PATTERN = r"^[A-Za-z0-9._:-]{1,128}$"
SOURCE_PATTERN = r"^[A-Za-z0-9._:-]{1,32}$"
SCOPE_ID_PATTERN = r"^[A-Za-z0-9._:-]{1,128}$"
IDENTIFIER_PATTERN = r"^[A-Za-z0-9._:@-]{1,64}$"
COUNT_KEY_PATTERN = re.compile(r"^[A-Za-z0-9._:\[\]-]{1,32}$")


def canonical_json(payload: object) -> str:
    """Return canonical sorted compact JSON used for sizes and hashes."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def serialized_bytes(model: BaseModel) -> int:
    """Return the UTF-8 byte length of the canonical JSON of one model."""
    return len(canonical_json(model.model_dump(mode="json")).encode("utf-8"))


def _format_validation_errors(exc: ValidationError) -> str:
    parts: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"])
        message = str(error["msg"])
        parts.append(f"{location}: {message}" if location else message)
    return "; ".join(parts)


def capture_validation_error(exc: ValidationError, *, model: str) -> CaptureValidationError:
    """Translate a pydantic validation failure into the typed domain error."""
    return CaptureValidationError(f"{model}: {_format_validation_errors(exc)}")


class CaptureModel(BaseModel):
    """Base model whose ``parse`` factory raises the typed domain error."""

    @classmethod
    def parse(cls, data: object) -> Self:
        try:
            return cls.model_validate(data)
        except ValidationError as exc:
            raise capture_validation_error(exc, model=cls.__name__) from exc


def ensure_utc(value: datetime, *, field: str = "timestamp") -> datetime:
    """Reject naive datetimes and normalize aware ones to UTC."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be a timezone-aware UTC datetime")
    try:
        return value.astimezone(UTC)
    except OverflowError as exc:
        raise ValueError(f"{field} is outside the supported UTC range") from exc


def validate_identifier(value: str, *, field: str) -> str:
    """Reject identifier values that match any credential redaction pattern."""
    if contains_secret_like(value):
        raise ValueError(f"{field} must not contain credential-like content")
    return value


def validate_relative_path(value: str) -> str:
    """Sanitize and validate one relative path reference (no escaping/root)."""
    sanitized = sanitize_path_ref(value)
    if not sanitized or len(sanitized) > MAX_PATH_LENGTH:
        raise ValueError(f"path_ref must be between 1 and {MAX_PATH_LENGTH} characters")
    if "\x00" in sanitized:
        raise ValueError("path_ref must not contain a NUL character")
    if any(ord(char) < 32 for char in sanitized):
        raise ValueError("path_ref must not contain control characters")
    if sanitized.startswith("/"):
        raise ValueError("path_ref must be relative, not absolute")
    if len(sanitized) >= 2 and sanitized[0].isalpha() and sanitized[1] == ":":
        raise ValueError("path_ref must not carry a drive prefix")
    segments = sanitized.split("/")
    if any(segment in ("", ".", "..") for segment in segments):
        raise ValueError("path_ref must not contain empty, '.' or '..' segments")
    return sanitized


class CaptureEvent(CaptureModel):
    """One structured lifecycle observation sent by the adapter (S6; D3)."""

    model_config = _FROZEN

    tenant_id: str = Field(default="default", pattern=SCOPE_ID_PATTERN)
    project_id: str = Field(pattern=SCOPE_ID_PATTERN)
    session_id: str = Field(pattern=SESSION_ID_PATTERN)
    source: str = Field(pattern=SOURCE_PATTERN)
    seq: int = Field(ge=0)
    event_type: CaptureEventType
    occurred_at: datetime
    harness: str = Field(pattern=IDENTIFIER_PATTERN)
    actor: str = Field(pattern=IDENTIFIER_PATTERN)
    tool_name: str | None = Field(default=None, min_length=1, max_length=MAX_TOOL_NAME_LENGTH)
    outcome: CaptureOutcome | None = None
    duration_ms: int | None = Field(default=None, ge=0, le=MAX_DURATION_MS)
    path_refs: tuple[str, ...] = ()
    counts: dict[str, int] = Field(default_factory=dict)
    evidence_ref: str | None = Field(default=None, min_length=1, max_length=MAX_EVIDENCE_REF_LENGTH)

    @field_validator("session_id", "source", "harness", "actor")
    @classmethod
    def _identifiers(cls, value: str, info: ValidationInfo) -> str:
        return validate_identifier(value, field=str(info.field_name))

    @field_validator("occurred_at")
    @classmethod
    def _occurred_at_utc(cls, value: datetime) -> datetime:
        return ensure_utc(value, field="occurred_at")

    @field_validator("path_refs")
    @classmethod
    def _paths(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(value) > MAX_PATH_REFS:
            raise CaptureLimitError(f"path_refs must contain at most {MAX_PATH_REFS} paths")
        return tuple(validate_relative_path(path) for path in value)

    @field_validator("counts")
    @classmethod
    def _counts(cls, value: dict[str, int]) -> dict[str, int]:
        if len(value) > MAX_COUNTS:
            raise CaptureLimitError(f"counts must contain at most {MAX_COUNTS} keys")
        for key in value:
            if not COUNT_KEY_PATTERN.match(key):
                raise ValueError(
                    f"counts key must be 1..{MAX_COUNT_KEY_LENGTH} short identifier characters"
                )
        return value

    @model_validator(mode="after")
    def _serialized_size(self) -> Self:
        size = serialized_bytes(self)
        if size > MAX_EVENT_BYTES:
            raise CaptureLimitError(f"event serialized size {size} exceeds {MAX_EVENT_BYTES} bytes")
        return self


class CaptureBatch(CaptureModel):
    """Bounded batch of events sharing one tenant and project scope (D3)."""

    model_config = _FROZEN

    events: tuple[CaptureEvent, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _scope_and_limits(self) -> Self:
        if len(self.events) > MAX_BATCH_EVENTS:
            raise CaptureLimitError(f"batch must contain at most {MAX_BATCH_EVENTS} events")
        first = self.events[0]
        for event in self.events[1:]:
            if event.tenant_id != first.tenant_id:
                raise ValueError("all events must share tenant_id")
            if event.project_id != first.project_id:
                raise ValueError("all events must share project_id")
        size = serialized_bytes(self)
        if size > MAX_BATCH_BYTES:
            raise CaptureLimitError(f"batch serialized size {size} exceeds {MAX_BATCH_BYTES} bytes")
        return self

    @property
    def tenant_id(self) -> str:
        return self.events[0].tenant_id

    @property
    def project_id(self) -> str:
        return self.events[0].project_id


class CaptureSeqReport(CaptureModel):
    """Reported sequence anomaly for an accepted event (gap or out-of-order)."""

    model_config = _FROZEN

    source: str = Field(pattern=SOURCE_PATTERN)
    seq: int = Field(ge=0)
    last_seq_before: int = Field(ge=-1)
    last_contiguous_seq: int = Field(ge=-1)

    @field_validator("source")
    @classmethod
    def _identifiers(cls, value: str, info: ValidationInfo) -> str:
        return validate_identifier(value, field=str(info.field_name))


class AppendBatchResult(CaptureModel):
    """Outcome of one idempotent batch append."""

    model_config = _FROZEN

    accepted: int = Field(default=0, ge=0)
    duplicate: int = Field(default=0, ge=0)
    redactions: int = Field(default=0, ge=0)
    gaps: tuple[CaptureSeqReport, ...] = ()
    out_of_order: tuple[CaptureSeqReport, ...] = ()


class CaptureSessionState(CaptureModel):
    """Stored aggregate row for one capture session."""

    model_config = _FROZEN

    tenant_id: str = Field(pattern=SCOPE_ID_PATTERN)
    project_id: str = Field(pattern=SCOPE_ID_PATTERN)
    session_id: str = Field(pattern=SESSION_ID_PATTERN)
    harness: str = Field(pattern=IDENTIFIER_PATTERN)
    first_seen_at: datetime
    last_seen_at: datetime
    ended_at: datetime | None = None
    event_count: int = Field(ge=0)

    @field_validator("session_id", "harness")
    @classmethod
    def _identifiers(cls, value: str, info: ValidationInfo) -> str:
        return validate_identifier(value, field=str(info.field_name))

    @field_validator("first_seen_at", "last_seen_at", "ended_at")
    @classmethod
    def _utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return ensure_utc(value)


class CaptureWatermark(CaptureModel):
    """Highest seen sequence and contiguous prefix for one session source."""

    model_config = _FROZEN

    source: str = Field(pattern=SOURCE_PATTERN)
    last_seq: int = Field(ge=0)
    last_contiguous_seq: int = Field(ge=-1)
    updated_at: datetime

    @field_validator("source")
    @classmethod
    def _identifiers(cls, value: str, info: ValidationInfo) -> str:
        return validate_identifier(value, field=str(info.field_name))

    @field_validator("updated_at")
    @classmethod
    def _utc(cls, value: datetime) -> datetime:
        return ensure_utc(value)


class CaptureEventRecord(CaptureModel):
    """One persisted event with server-side receive metadata."""

    model_config = _FROZEN

    event: CaptureEvent
    received_at: datetime
    redactions: int = Field(default=0, ge=0)

    @field_validator("received_at")
    @classmethod
    def _utc(cls, value: datetime) -> datetime:
        return ensure_utc(value)


SNAPSHOT_ALGORITHM_VERSION = 1
MAX_TOP_TOOL_COUNTS = 10
MAX_MODIFIED_FILES = 50
MAX_SNAPSHOT_SOURCES = 20


class CaptureSnapshot(CaptureModel):
    """Deterministic compact snapshot of one capture session (S7; D4)."""

    model_config = _FROZEN

    algorithm_version: int = Field(default=SNAPSHOT_ALGORITHM_VERSION, ge=1)
    tenant_id: str = Field(pattern=SCOPE_ID_PATTERN)
    project_id: str = Field(pattern=SCOPE_ID_PATTERN)
    session_id: str = Field(pattern=SESSION_ID_PATTERN)
    started_at: datetime | None = None
    ended_at: datetime | None = None
    event_counts: dict[str, int] = Field(default_factory=dict)
    tool_counts: dict[str, int] = Field(default_factory=dict)
    tool_failure_counts: dict[str, int] = Field(default_factory=dict)
    modified_files: tuple[str, ...] = ()
    modified_files_total: int = Field(default=0, ge=0)
    compaction_count: int = Field(default=0, ge=0)
    last_seq_by_source: dict[str, int] = Field(default_factory=dict)
    sources_total: int = Field(default=0, ge=0)
    sources_truncated: bool = False
    pending_verdicts: int = Field(default=0, ge=0)
    snapshot_hash: str = Field(default="", pattern=r"^([0-9a-f]{64})?$")

    @field_validator("session_id")
    @classmethod
    def _identifiers(cls, value: str, info: ValidationInfo) -> str:
        return validate_identifier(value, field=str(info.field_name))

    @field_validator("last_seq_by_source")
    @classmethod
    def _source_cap(cls, value: dict[str, int]) -> dict[str, int]:
        if len(value) > MAX_SNAPSHOT_SOURCES:
            raise ValueError(
                f"last_seq_by_source must contain at most {MAX_SNAPSHOT_SOURCES} sources"
            )
        return value

    @field_validator("started_at", "ended_at")
    @classmethod
    def _utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return ensure_utc(value)


def compute_snapshot_hash(snapshot: CaptureSnapshot) -> str:
    """Return sha256 over canonical sorted JSON of the snapshot minus its hash."""
    payload = snapshot.model_dump(mode="json", exclude={"snapshot_hash"})
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def redact_event(event: CaptureEvent) -> tuple[CaptureEvent, int]:
    """Return a redacted copy of one event plus how many spans were replaced."""
    redactions = 0
    tool_name: str | None = None
    if event.tool_name is not None:
        tool_result = redact_text(event.tool_name)
        tool_name = tool_result.text
        redactions += tool_result.redactions
    paths: list[str] = []
    for path in event.path_refs:
        path_result = redact_path_ref(path)
        paths.append(path_result.text)
        redactions += path_result.redactions
    evidence_ref: str | None = None
    if event.evidence_ref is not None:
        evidence_result = redact_text(event.evidence_ref)
        evidence_ref = evidence_result.text
        redactions += evidence_result.redactions
    counts, count_redactions = redact_counts(event.counts)
    redactions += count_redactions
    payload = event.model_dump(mode="python")
    payload.update(
        tool_name=tool_name,
        path_refs=tuple(paths),
        evidence_ref=evidence_ref,
        counts=counts,
    )
    return CaptureEvent.parse(payload), redactions


__all__ = [
    "MAX_ACTOR_LENGTH",
    "MAX_BATCH_BYTES",
    "MAX_BATCH_EVENTS",
    "MAX_COUNTS",
    "MAX_COUNT_KEY_LENGTH",
    "MAX_DURATION_MS",
    "MAX_EVENT_BYTES",
    "MAX_EVIDENCE_REF_LENGTH",
    "MAX_HARNESS_LENGTH",
    "MAX_MODIFIED_FILES",
    "MAX_PATH_LENGTH",
    "MAX_PATH_REFS",
    "MAX_SESSION_ID_LENGTH",
    "MAX_SNAPSHOT_SOURCES",
    "MAX_SOURCE_LENGTH",
    "MAX_TOOL_NAME_LENGTH",
    "MAX_TOP_TOOL_COUNTS",
    "SNAPSHOT_ALGORITHM_VERSION",
    "AppendBatchResult",
    "CaptureBatch",
    "CaptureEvent",
    "CaptureEventRecord",
    "CaptureModel",
    "CaptureSeqReport",
    "CaptureSessionState",
    "CaptureSnapshot",
    "CaptureWatermark",
    "canonical_json",
    "capture_validation_error",
    "compute_snapshot_hash",
    "ensure_utc",
    "redact_event",
    "serialized_bytes",
    "validate_identifier",
    "validate_relative_path",
]
