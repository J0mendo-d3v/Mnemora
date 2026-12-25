"""Frozen spending ledger models with strict limits (W1, S2, S8, S11, S13).

Direct model construction raises ``pydantic.ValidationError``. Trust boundaries
(repositories, services and the API) call ``Model.parse(...)``, which translates
a ``pydantic.ValidationError`` into the typed ``SpendValidationError``. Limit
violations (batch size, summary days) raise ``SpendLimitError`` directly because
it is not a ``ValueError``.

No model carries content text: a row identifies who spent tokens (tenant,
project, session), the source, the feature, a reason code from the closed
registry, the estimated tokens, the real tokens when reported, whether the
content was used when known, and the timestamp. The estimate ratio constant and
the label are fixed by the estimation helper and repeated in every summary.
"""

from __future__ import annotations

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

from mnemora.spend.enums import SpendSource
from mnemora.spend.errors import SpendLimitError, SpendValidationError
from mnemora.spend.estimation import (
    CHARS_PER_TOKEN,
    ESTIMATE_LABEL,
    ESTIMATE_METHOD,
    estimate_tokens,
)
from mnemora.spend.registry import REASON_REGISTRY_VERSION, require_reason_code

_FROZEN = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

MAX_TENANT_LENGTH = 128
MAX_PROJECT_LENGTH = 128
MAX_ENTRY_ID_LENGTH = 128
MAX_SESSION_ID_LENGTH = 128
MAX_FEATURE_LENGTH = 64
MAX_REASON_CODE_LENGTH = 64
MAX_CHARACTERS = 10_000_000
MAX_ACTUAL_TOKENS = 10_000_000
MAX_BATCH_ENTRIES = 50
MAX_BATCH_BYTES = 64 * 1024
DEFAULT_SUMMARY_DAYS = 7
MAX_SUMMARY_DAYS = 7
MAX_SUMMARY_DAY_BUCKETS = MAX_SUMMARY_DAYS
MAX_SUMMARY_REASON_CODES = 4
MAX_SUMMARY_REFUSAL_CODES = 3
MAX_SUMMARY_REFUSAL_CODE_CHARS = 32
INVALID_REFUSAL_CODE = "invalid_reason_code"
MAX_SUMMARY_BYTES = 2048
MAX_SUMMARY_ESTIMATED_TOKENS = MAX_SUMMARY_BYTES // CHARS_PER_TOKEN

SCOPE_ID_PATTERN = r"^[A-Za-z0-9._:-]{1,128}$"
IDENTIFIER_PATTERN = r"^[A-Za-z0-9._:-]{1,64}$"
_REFUSAL_CODE_PATTERN = re.compile(r"[A-Za-z0-9._:-]{1,64}")


def sanitize_refusal_code(value: str) -> str:
    """Return a bounded identifier for an unknown reason code, never raw text."""
    clipped = value[:MAX_SUMMARY_REFUSAL_CODE_CHARS]
    return clipped if _REFUSAL_CODE_PATTERN.fullmatch(clipped) else INVALID_REFUSAL_CODE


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


class SpendModel(BaseModel):
    """Base model whose ``parse`` factory raises the typed domain error."""

    @classmethod
    def parse(cls, data: object) -> Self:
        try:
            return cls.model_validate(data)
        except ValidationError as exc:
            raise SpendValidationError(f"{cls.__name__}: {_format_validation_errors(exc)}") from exc


def ensure_utc(value: datetime, *, field: str = "created_at") -> datetime:
    """Reject naive datetimes and normalize aware ones to UTC."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be a timezone-aware UTC datetime")
    try:
        return value.astimezone(UTC)
    except OverflowError as exc:
        raise ValueError(f"{field} is outside the supported UTC range") from exc


class SpendEntry(SpendModel):
    """One spend record sent by an adapter or produced by a backend feature."""

    model_config = _FROZEN

    tenant_id: str = Field(default="default", pattern=SCOPE_ID_PATTERN)
    project_id: str = Field(pattern=SCOPE_ID_PATTERN)
    entry_id: str = Field(min_length=1, max_length=MAX_ENTRY_ID_LENGTH)
    session_id: str = Field(pattern=SCOPE_ID_PATTERN)
    source: SpendSource
    feature: str = Field(pattern=IDENTIFIER_PATTERN)
    reason_code: str = Field(pattern=IDENTIFIER_PATTERN)
    characters: int = Field(ge=0, le=MAX_CHARACTERS)
    actual_tokens: int | None = Field(default=None, ge=0, le=MAX_ACTUAL_TOKENS)
    used: bool | None = None
    created_at: datetime

    @field_validator("reason_code")
    @classmethod
    def _known_reason_code(cls, value: str) -> str:
        return require_reason_code(value)

    @field_validator("created_at")
    @classmethod
    def _created_at_utc(cls, value: datetime) -> datetime:
        return ensure_utc(value, field="created_at")

    @property
    def estimated_tokens(self) -> int:
        """Return the estimated tokens for this entry (characters / ratio)."""
        return estimate_tokens(self.characters)


class SpendBatch(SpendModel):
    """Bounded batch of entries sharing one tenant and project scope."""

    model_config = _FROZEN

    entries: tuple[SpendEntry, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _scope_and_limits(self) -> Self:
        if len(self.entries) > MAX_BATCH_ENTRIES:
            raise SpendLimitError(f"batch must contain at most {MAX_BATCH_ENTRIES} entries")
        first = self.entries[0]
        for item in self.entries[1:]:
            if item.tenant_id != first.tenant_id:
                raise ValueError("all entries must share tenant_id")
            if item.project_id != first.project_id:
                raise ValueError("all entries must share project_id")
        size = serialized_bytes(self)
        if size > MAX_BATCH_BYTES:
            raise SpendLimitError(f"batch serialized size {size} exceeds {MAX_BATCH_BYTES} bytes")
        return self

    @property
    def tenant_id(self) -> str:
        return self.entries[0].tenant_id

    @property
    def project_id(self) -> str:
        return self.entries[0].project_id


class AppendSpendResult(SpendModel):
    """Outcome of one idempotent batch append."""

    model_config = _FROZEN

    accepted: int = Field(default=0, ge=0)
    duplicates: int = Field(default=0, ge=0)


class SpendAggregate(SpendModel):
    """Token totals estimated from characters and reported as real usage."""

    model_config = _FROZEN

    estimated_tokens: int = Field(default=0, ge=0)
    actual_tokens: int = Field(default=0, ge=0)


class SpendTotals(SpendModel):
    """Aggregate totals over one summary window."""

    model_config = _FROZEN

    entries: int = Field(default=0, ge=0)
    estimated_tokens: int = Field(default=0, ge=0)
    actual_tokens: int = Field(default=0, ge=0)
    used_entries: int = Field(default=0, ge=0)


class SpendEstimateInfo(SpendModel):
    """Explicit label and ratio of the token estimation used in a summary."""

    model_config = _FROZEN

    label: str = ESTIMATE_LABEL
    method: str = ESTIMATE_METHOD
    chars_per_token: int = CHARS_PER_TOKEN


class SpendRefusals(SpendModel):
    """Bounded count of refused requests carrying an unknown reason code."""

    model_config = _FROZEN

    count: int = Field(default=0, ge=0)
    by_code: dict[str, int] = Field(default_factory=dict)
    codes_total: int = Field(default=0, ge=0)
    truncated: bool = False


class SpendSummary(SpendModel):
    """Bounded summary of one project's spending over a time window."""

    model_config = _FROZEN

    project_id: str = Field(pattern=SCOPE_ID_PATTERN)
    since: datetime
    until: datetime
    registry_version: int = REASON_REGISTRY_VERSION
    estimated_only: bool = True
    estimate: SpendEstimateInfo = Field(default_factory=SpendEstimateInfo)
    totals: SpendTotals = Field(default_factory=SpendTotals)
    by_source: dict[str, SpendAggregate] = Field(default_factory=dict)
    by_day: dict[str, SpendAggregate] = Field(default_factory=dict)
    by_reason_code: dict[str, SpendAggregate] = Field(default_factory=dict)
    days_total: int = Field(default=0, ge=0)
    days_truncated: bool = False
    reason_codes_truncated: bool = False
    refusals: SpendRefusals = Field(default_factory=SpendRefusals)

    @field_validator("since", "until")
    @classmethod
    def _bounds_utc(cls, value: datetime) -> datetime:
        return ensure_utc(value, field="window_bound")

    @model_validator(mode="after")
    def _bounded_bytes(self) -> Self:
        size = serialized_bytes(self)
        if size > MAX_SUMMARY_BYTES:
            raise SpendLimitError(
                f"summary serialized size {size} exceeds {MAX_SUMMARY_BYTES} bytes"
            )
        return self


__all__ = [
    "DEFAULT_SUMMARY_DAYS",
    "IDENTIFIER_PATTERN",
    "INVALID_REFUSAL_CODE",
    "MAX_ACTUAL_TOKENS",
    "MAX_BATCH_BYTES",
    "MAX_BATCH_ENTRIES",
    "MAX_CHARACTERS",
    "MAX_ENTRY_ID_LENGTH",
    "MAX_FEATURE_LENGTH",
    "MAX_PROJECT_LENGTH",
    "MAX_REASON_CODE_LENGTH",
    "MAX_SESSION_ID_LENGTH",
    "MAX_SUMMARY_BYTES",
    "MAX_SUMMARY_DAYS",
    "MAX_SUMMARY_DAY_BUCKETS",
    "MAX_SUMMARY_ESTIMATED_TOKENS",
    "MAX_SUMMARY_REASON_CODES",
    "MAX_SUMMARY_REFUSAL_CODES",
    "MAX_SUMMARY_REFUSAL_CODE_CHARS",
    "MAX_TENANT_LENGTH",
    "SCOPE_ID_PATTERN",
    "AppendSpendResult",
    "SpendAggregate",
    "SpendBatch",
    "SpendEntry",
    "SpendEstimateInfo",
    "SpendModel",
    "SpendRefusals",
    "SpendSummary",
    "SpendTotals",
    "canonical_json",
    "ensure_utc",
    "sanitize_refusal_code",
    "serialized_bytes",
]
