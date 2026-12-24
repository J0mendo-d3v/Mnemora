"""Frozen domain models and canonical hashing for context packages (S4, S5; D3, D4)."""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from mnemora.code_intel.freshness import FreshnessStatus
from mnemora.code_intel.kinds import Language
from mnemora.code_intel.paths import validate_relative_path
from mnemora.code_intel.query_ports import (
    MAX_FOCUS_PATH_CHARS,
    MAX_FOCUS_PATHS,
    MAX_FOCUS_SYMBOL_CHARS,
    MAX_FOCUS_SYMBOLS,
)
from mnemora.context_engine.enums import ContextItemKind
from mnemora.context_engine.errors import ContextValidationError
from mnemora.memory.enums import MemoryScope, MemoryState

DEFAULT_CONTEXT_BUDGET_BYTES = 32 * 1024
MIN_CONTEXT_BUDGET_BYTES = 2 * 1024
HARD_MAX_CONTEXT_BUDGET_BYTES = 128 * 1024
# Algorithm version notes:
# v1: initial lexical, semantic and code RRF channels, byte budgets and
#     provenance without decision, evidence or stale fields.
# v2: code channel consumes focus_symbols/focus_paths (path prefixes restrict
#     CodeQueryService via path_prefix; focus matches rank before non-focus
#     candidates while score order is kept inside each group). Provenance adds
#     decision_id, evidence_id and stale; context hashes change for every
#     package because provenance is part of the canonical hash input.
ALGORITHM_VERSION = "context-engine-v2"
DEFAULT_RRF_K = 60
DEFAULT_RRF_CANDIDATE_LIMIT = 50
DEFAULT_RRF_WEIGHT = 1.0

_FROZEN = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)
_OPTIONAL_SHA256_PATTERN = r"^$|^[0-9a-f]{64}$"


def _validate_budget_bytes(value: int) -> int:
    if value < MIN_CONTEXT_BUDGET_BYTES or value > HARD_MAX_CONTEXT_BUDGET_BYTES:
        raise ContextValidationError(
            f"budget_bytes must be between {MIN_CONTEXT_BUDGET_BYTES} and "
            f"{HARD_MAX_CONTEXT_BUDGET_BYTES}"
        )
    return value


class ChannelSelection(BaseModel):
    """Enabled retrieval channels (D3)."""

    model_config = _FROZEN

    lexical: bool = True
    semantic: bool = False
    code: bool = True


class ChannelWeights(BaseModel):
    """Per-channel Reciprocal Rank Fusion weights (D3)."""

    model_config = _FROZEN

    lexical: float = Field(default=DEFAULT_RRF_WEIGHT, ge=0.0)
    semantic: float = Field(default=DEFAULT_RRF_WEIGHT, ge=0.0)
    code: float = Field(default=DEFAULT_RRF_WEIGHT, ge=0.0)


class RrfParams(BaseModel):
    """Configurable Reciprocal Rank Fusion parameters (D3; no universal weights)."""

    model_config = _FROZEN

    k: int = Field(default=DEFAULT_RRF_K, ge=1)
    weights: ChannelWeights = Field(default_factory=ChannelWeights)
    candidate_limit: int = Field(default=DEFAULT_RRF_CANDIDATE_LIMIT, ge=1)


class Span(BaseModel):
    """1-based source span of a code symbol provenance record."""

    model_config = _FROZEN

    start_line: int = Field(ge=1)
    start_column: int = Field(ge=1)
    end_line: int = Field(ge=1)
    end_column: int = Field(ge=1)

    @model_validator(mode="after")
    def _validate_order(self) -> Self:
        if self.end_line < self.start_line:
            raise ContextValidationError("span end_line must not precede start_line")
        if self.end_line == self.start_line and self.end_column < self.start_column:
            raise ContextValidationError("span end_column must not precede start_column")
        return self


class Provenance(BaseModel):
    """Traceable origin of one context item: memory, evidence, code or decision."""

    model_config = _FROZEN

    memory_id: str | None = None
    version_id: str | None = None
    source_ids: tuple[str, ...] = ()
    origin_keys: tuple[str, ...] = Field(default=(), exclude=True)
    evidence_ids: tuple[str, ...] = ()
    event_id: str | None = None
    decision_id: str | None = None
    evidence_id: str | None = None
    code_symbol_id: str | None = None
    path: str | None = None
    span: Span | None = None
    freshness: FreshnessStatus | None = None
    stale: bool = False

    @model_validator(mode="after")
    def _validate_identity_family(self) -> Self:
        anchors = [
            name
            for name in ("memory_id", "evidence_id", "code_symbol_id", "decision_id")
            if getattr(self, name) is not None
        ]
        if len(anchors) > 1:
            raise ContextValidationError(
                "provenance must select exactly one identity family, got " + ", ".join(anchors)
            )
        if not anchors and not any(
            (
                self.version_id,
                self.source_ids,
                self.evidence_ids,
                self.event_id,
                self.path,
                self.span,
                self.freshness,
            )
        ):
            raise ContextValidationError("provenance must select exactly one identity family")
        return self


class ContextRequest(BaseModel):
    """Validated context build request with filters applied before retrieval (D3, D4).

    date_from and date_to are inclusive memory created_at bounds; naive
    datetimes are treated as UTC and offset-aware values normalize to UTC.
    """

    model_config = _FROZEN

    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    query: str = Field(min_length=1)
    focus_symbols: tuple[str, ...] = ()
    focus_paths: tuple[str, ...] = ()
    state_filter: MemoryState = MemoryState.ACTIVE
    source_kinds: tuple[str, ...] = ()
    date_from: datetime | None = None
    date_to: datetime | None = None
    languages: tuple[Language, ...] = ()
    channels: ChannelSelection = Field(default_factory=ChannelSelection)
    budget_bytes: int = DEFAULT_CONTEXT_BUDGET_BYTES

    @field_validator("focus_symbols")
    @classmethod
    def _validate_focus_symbols(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(value) > MAX_FOCUS_SYMBOLS:
            raise ContextValidationError(
                f"focus_symbols must have at most {MAX_FOCUS_SYMBOLS} entries"
            )
        for focus in value:
            if not focus.strip():
                raise ContextValidationError("focus_symbols entries must not be blank")
            if len(focus) > MAX_FOCUS_SYMBOL_CHARS:
                raise ContextValidationError(
                    f"focus_symbols entries must be at most {MAX_FOCUS_SYMBOL_CHARS} characters"
                )
            if "\x00" in focus:
                raise ContextValidationError("focus_symbols entries must not contain NUL bytes")
        return value

    @field_validator("focus_paths")
    @classmethod
    def _validate_focus_paths(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(value) > MAX_FOCUS_PATHS:
            raise ContextValidationError(f"focus_paths must have at most {MAX_FOCUS_PATHS} entries")
        for path in value:
            if len(path) > MAX_FOCUS_PATH_CHARS:
                raise ContextValidationError(
                    f"invalid focus path: path must be at most {MAX_FOCUS_PATH_CHARS} characters"
                )
            try:
                validate_relative_path(path)
            except ValueError as exc:
                raise ContextValidationError(f"invalid focus path: {exc}") from exc
        return value

    @field_validator("budget_bytes")
    @classmethod
    def _budget_bounds(cls, value: int) -> int:
        return _validate_budget_bytes(value)

    @field_validator("state_filter")
    @classmethod
    def _forbid_retired_states(cls, value: MemoryState) -> MemoryState:
        if value in (MemoryState.DEPRECATED, MemoryState.DELETED):
            raise ContextValidationError("state_filter cannot include DEPRECATED or DELETED")
        return value

    @model_validator(mode="after")
    def _validate_date_range(self) -> Self:
        if (
            self.date_from is not None
            and self.date_to is not None
            and self.date_from > self.date_to
        ):
            raise ContextValidationError("date_from must not be after date_to")
        return self


class ContextItem(BaseModel):
    """One packaged context item with score, channel scores and provenance."""

    model_config = _FROZEN

    kind: ContextItemKind
    text: str
    score: float
    channel_scores: dict[str, float] = Field(default_factory=dict)
    provenance: Provenance
    scope: MemoryScope = MemoryScope.PROJECT
    applies_to: tuple[str, ...] = ()

    @field_validator("channel_scores")
    @classmethod
    def _finite_channel_scores(cls, value: dict[str, float]) -> dict[str, float]:
        for channel, score in value.items():
            if not math.isfinite(score):
                raise ContextValidationError(f"channel_scores[{channel!r}] must be a finite number")
        return value


class Citation(BaseModel):
    """Public citation attached to a context package."""

    model_config = _FROZEN

    citation_id: str = Field(min_length=1)
    kind: ContextItemKind
    label: str = Field(min_length=1)
    locator: str | None = None


class BudgetReport(BaseModel):
    """Byte budget accounting with an explicitly estimated token count (D4, S5)."""

    model_config = _FROZEN

    budget_bytes: int = Field(ge=1)
    bytes_used: int = Field(ge=0)
    token_estimate: int = Field(ge=0)
    token_estimate_is_estimate: bool = True
    truncated: bool = False
    truncated_sections: tuple[ContextItemKind, ...] = ()
    dropped_items: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _validate_accounting(self) -> Self:
        if self.bytes_used > self.budget_bytes:
            raise ContextValidationError("bytes_used must not exceed budget_bytes")
        if self.token_estimate != self.bytes_used // 4:
            raise ContextValidationError(
                "token_estimate must equal bytes_used // 4 (estimate, not real tokens)"
            )
        if not self.token_estimate_is_estimate:
            raise ContextValidationError("token_estimate_is_estimate must be True")
        return self


class ContextPackage(BaseModel):
    """Deterministic, hashable context snapshot for the Advisor (S4, S5; D3, D4)."""

    model_config = _FROZEN

    items_by_section: dict[ContextItemKind, tuple[ContextItem, ...]] = Field(default_factory=dict)
    citations: tuple[Citation, ...] = ()
    budget: BudgetReport
    recoverable_pointers: tuple[str, ...] = ()
    algorithm_version: str = Field(default=ALGORITHM_VERSION, min_length=1)
    pip_version: int = Field(ge=1)
    context_hash: str = Field(default="", pattern=_OPTIONAL_SHA256_PATTERN)


def compute_context_hash(package: ContextPackage) -> str:
    """Return sha256 over canonical sorted JSON of the package minus its hash field."""
    payload = package.model_dump(mode="json", exclude={"context_hash"})
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


__all__ = [
    "ALGORITHM_VERSION",
    "DEFAULT_CONTEXT_BUDGET_BYTES",
    "DEFAULT_RRF_CANDIDATE_LIMIT",
    "DEFAULT_RRF_K",
    "DEFAULT_RRF_WEIGHT",
    "HARD_MAX_CONTEXT_BUDGET_BYTES",
    "MIN_CONTEXT_BUDGET_BYTES",
    "BudgetReport",
    "ChannelSelection",
    "ChannelWeights",
    "Citation",
    "ContextItem",
    "ContextPackage",
    "ContextRequest",
    "Provenance",
    "RrfParams",
    "Span",
    "compute_context_hash",
]
