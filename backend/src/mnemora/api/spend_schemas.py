"""Pydantic request and response contracts for the spending ledger API (W1, S2)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from mnemora.spend.enums import SpendSource
from mnemora.spend.models import (
    IDENTIFIER_PATTERN,
    MAX_ACTUAL_TOKENS,
    MAX_BATCH_ENTRIES,
    MAX_CHARACTERS,
    MAX_ENTRY_ID_LENGTH,
    MAX_PROJECT_LENGTH,
    MAX_SESSION_ID_LENGTH,
    MAX_SUMMARY_DAYS,
    SCOPE_ID_PATTERN,
)


class SpendApiRequest(BaseModel):
    """Request base model rejecting unknown fields."""

    model_config = ConfigDict(extra="forbid")


class SpendApiResponse(BaseModel):
    """Response base model reading attributes from domain models."""

    model_config = ConfigDict(from_attributes=True)


class SpendEntryRequest(SpendApiRequest):
    """One spend entry payload accepted inside a spend batch."""

    tenant_id: str | None = None
    project_id: str | None = None
    entry_id: str = Field(min_length=1, max_length=MAX_ENTRY_ID_LENGTH)
    session_id: str = Field(
        min_length=1,
        max_length=MAX_SESSION_ID_LENGTH,
        pattern=SCOPE_ID_PATTERN,
    )
    source: SpendSource
    feature: str = Field(min_length=1, max_length=64, pattern=IDENTIFIER_PATTERN)
    reason_code: str = Field(min_length=1, max_length=64)
    characters: int = Field(ge=0, le=MAX_CHARACTERS)
    actual_tokens: int | None = Field(default=None, ge=0, le=MAX_ACTUAL_TOKENS)
    used: bool | None = None
    created_at: datetime


class SpendEntriesRequest(SpendApiRequest):
    """Request body for `POST /v1/spend`."""

    project_id: str = Field(
        min_length=1,
        max_length=MAX_PROJECT_LENGTH,
        pattern=SCOPE_ID_PATTERN,
    )
    entries: list[SpendEntryRequest] = Field(
        min_length=1,
        max_length=MAX_BATCH_ENTRIES,
    )


class SpendEntriesResponse(SpendApiResponse):
    """Response body for `POST /v1/spend`."""

    accepted: int
    duplicates: int


class SpendAggregateModel(SpendApiResponse):
    """Estimated and real token totals for one aggregate bucket."""

    estimated_tokens: int
    actual_tokens: int


class SpendTotalsModel(SpendApiResponse):
    """Aggregate totals over one summary window."""

    entries: int
    estimated_tokens: int
    actual_tokens: int
    used_entries: int


class SpendEstimateInfo(SpendApiResponse):
    """Explicit label and ratio of the token estimation used in a summary."""

    label: str
    method: str
    chars_per_token: int


class SpendRefusalsModel(SpendApiResponse):
    """Bounded count of refused requests carrying an unknown reason code."""

    count: int
    by_code: dict[str, int]
    codes_total: int
    truncated: bool


class SpendSummaryResponse(SpendApiResponse):
    """Bounded summary of one project's spending over a time window."""

    project_id: str
    since: datetime
    until: datetime
    registry_version: int
    estimated_only: bool
    estimate: SpendEstimateInfo
    totals: SpendTotalsModel
    by_source: dict[str, SpendAggregateModel]
    by_day: dict[str, SpendAggregateModel]
    by_reason_code: dict[str, SpendAggregateModel]
    days_total: int
    days_truncated: bool
    refusals: SpendRefusalsModel


MAX_SUMMARY_WINDOW_DAYS = MAX_SUMMARY_DAYS
