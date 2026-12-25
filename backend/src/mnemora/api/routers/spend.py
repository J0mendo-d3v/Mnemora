"""HTTP adapters for `/v1/spend` ledger endpoints (W1, S2, S8, S11)."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import ValidationError

from mnemora.api.auth import AUTH_ERROR_RESPONSES, get_effective_tenant, require_api_token
from mnemora.api.dependencies import SpendServices, get_spend_services
from mnemora.api.errors import SanitizedErrorAPIRoute
from mnemora.api.schemas import ErrorResponse
from mnemora.api.spend_schemas import (
    SpendAggregateModel,
    SpendEntriesRequest,
    SpendEntriesResponse,
    SpendEntryRequest,
    SpendEstimateInfo,
    SpendRefusalsModel,
    SpendSummaryResponse,
    SpendTotalsModel,
)
from mnemora.spend.errors import SpendValidationError
from mnemora.spend.models import (
    DEFAULT_SUMMARY_DAYS,
    MAX_SUMMARY_DAYS,
    SCOPE_ID_PATTERN,
    SpendBatch,
    SpendEntry,
)
from mnemora.spend.registry import REASON_CODES, is_known_reason_code

_FIELD_PATH = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[0-9]+)?(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
_MAX_ERROR_DETAIL_ENTRIES = 10
_MODEL_FIELDS = frozenset(
    field
    for model in (SpendEntryRequest, SpendEntriesRequest, SpendEntry, SpendBatch)
    for field in model.model_fields
)
_KNOWN_SPEND_FIELDS = _MODEL_FIELDS | frozenset({"entries"})
_REGISTERED_CODES = frozenset(REASON_CODES)


def _storage_unavailable_response() -> dict[str, Any]:
    return {
        "model": ErrorResponse,
        "description": "SQLite is busy or locked; retry later",
        "headers": {
            "Retry-After": {
                "description": "Seconds to wait before retrying the request",
                "schema": {"type": "integer", "example": 1},
            }
        },
    }


ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    **AUTH_ERROR_RESPONSES,
    422: {"model": ErrorResponse, "description": "Invalid spend input or domain rule"},
    500: {"model": ErrorResponse, "description": "Internal error"},
    503: _storage_unavailable_response(),
}


router = APIRouter(
    prefix="/v1",
    tags=["spend"],
    route_class=SanitizedErrorAPIRoute,
    dependencies=[Depends(require_api_token)],
)

SpendServicesDep = Annotated[SpendServices, Depends(get_spend_services)]
EffectiveTenant = Annotated[str, Depends(get_effective_tenant)]
ProjectQuery = Annotated[str, Query(min_length=1, pattern=SCOPE_ID_PATTERN)]


def _field_from_location(location: tuple[object, ...]) -> str | None:
    parts: list[str] = []
    for raw in location:
        part = str(raw)
        if part.isdigit() and parts:
            parts.append(part)
            continue
        if part not in _KNOWN_SPEND_FIELDS:
            return None
        parts.append(part)
    return ".".join(parts) if parts else None


def _validation_error_entries(exc: SpendValidationError) -> list[str]:
    cause = exc.__cause__
    if not isinstance(cause, ValidationError):
        return []
    entries: list[str] = []
    for error in cause.errors():
        code = str(error.get("type", "value_error"))
        location = tuple(error.get("loc", ()))
        field = _field_from_location(location) or "input"
        entries.append(f"{field}: {code}")
    return entries


def _message_error_entries(exc: SpendValidationError) -> list[str]:
    text = str(exc)
    for model_prefix in ("SpendBatch: ", "SpendEntry: "):
        if text.startswith(model_prefix):
            text = text[len(model_prefix) :]
    text = text.replace("Value error, ", "")
    entries: list[str] = []
    for part in text.split(";"):
        cleaned = part.strip()
        if not cleaned:
            continue
        if "unknown reason code" in cleaned:
            entries.append("reason_code: unknown reason code")
            continue
        candidates = _FIELD_PATH.findall(cleaned.split(":", 1)[0]) or _FIELD_PATH.findall(cleaned)
        field = next(
            (token for token in candidates if token.rsplit(".", 1)[-1] in _KNOWN_SPEND_FIELDS),
            "input",
        )
        entries.append(f"{field}: value_error")
    return entries


def _spend_error_detail(exc: SpendValidationError, *, prefix: str | None = None) -> str:
    """Return sanitized field names and constraint codes for a domain error."""
    entries = _validation_error_entries(exc) or _message_error_entries(exc)
    if not entries:
        entries = ["input: value_error"]
    bounded = entries[:_MAX_ERROR_DETAIL_ENTRIES]
    if prefix is not None:
        return "; ".join(f"{prefix}.{entry}" for entry in bounded)
    return "; ".join(bounded)


def _unknown_reason_codes(payload: SpendEntriesRequest) -> tuple[str, ...]:
    """Return the raw unknown reason codes so storage sanitizes and bounds them."""
    return tuple(
        item.reason_code for item in payload.entries if not is_known_reason_code(item.reason_code)
    )


def _entry_payload(
    item: SpendEntryRequest,
    *,
    index: int,
    tenant_id: str,
    project_id: str,
) -> dict[str, object]:
    if item.tenant_id is not None and item.tenant_id != tenant_id:
        raise HTTPException(status_code=403, detail="tenant not allowed")
    if item.project_id is not None and item.project_id != project_id:
        raise HTTPException(
            status_code=422,
            detail=f"entries.{index}.project_id: must match project_id",
        )
    data = item.model_dump(mode="python")
    data["tenant_id"] = tenant_id
    data["project_id"] = project_id
    data["source"] = item.source.value
    return data


def _batch_from_request(payload: SpendEntriesRequest, *, tenant_id: str) -> SpendBatch:
    entries: list[SpendEntry] = []
    for index, item in enumerate(payload.entries):
        data = _entry_payload(
            item,
            index=index,
            tenant_id=tenant_id,
            project_id=payload.project_id,
        )
        try:
            entries.append(SpendEntry.parse(data))
        except SpendValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail=_spend_error_detail(exc, prefix=f"entries.{index}"),
            ) from exc
    try:
        return SpendBatch.parse({"entries": entries})
    except SpendValidationError as exc:
        raise HTTPException(status_code=422, detail=_spend_error_detail(exc)) from exc


@router.post(
    "/spend",
    response_model=SpendEntriesResponse,
    responses=ERROR_RESPONSES,
)
def submit_spend_entries(
    payload: SpendEntriesRequest,
    services: SpendServicesDep,
    tenant_id: EffectiveTenant,
) -> SpendEntriesResponse:
    """Append one idempotent batch of spend entries and report counts."""
    unknown_codes = _unknown_reason_codes(payload)
    if unknown_codes:
        # Scope errors win over refusal counting: a foreign entry must not
        # leave a refusal row behind in the caller's project scope.
        for index, item in enumerate(payload.entries):
            _entry_payload(
                item,
                index=index,
                tenant_id=tenant_id,
                project_id=payload.project_id,
            )
        services.service.record_refusals(
            tenant_id=tenant_id,
            project_id=payload.project_id,
            codes=unknown_codes,
        )
        first_unknown = next(
            index
            for index, item in enumerate(payload.entries)
            if item.reason_code not in _REGISTERED_CODES
        )
        raise HTTPException(
            status_code=422,
            detail=f"entries.{first_unknown}.reason_code: unknown reason code",
        )
    batch = _batch_from_request(payload, tenant_id=tenant_id)
    try:
        result = services.service.record_batch(batch)
    except SpendValidationError as exc:
        raise HTTPException(status_code=422, detail=_spend_error_detail(exc)) from exc
    return SpendEntriesResponse(accepted=result.accepted, duplicates=result.duplicates)


@router.get(
    "/spend/summary",
    response_model=SpendSummaryResponse,
    responses=ERROR_RESPONSES,
)
def get_spend_summary(
    services: SpendServicesDep,
    tenant_id: EffectiveTenant,
    project_id: ProjectQuery,
    since: Annotated[datetime | None, Query()] = None,
    until: Annotated[datetime | None, Query()] = None,
    days: Annotated[int, Query(ge=1, le=MAX_SUMMARY_DAYS)] = DEFAULT_SUMMARY_DAYS,
) -> SpendSummaryResponse:
    """Return the bounded spending summary for one project and window."""
    upper = until if until is not None else datetime.now(UTC)
    if since is None:
        try:
            lower = upper - timedelta(days=days)
        except OverflowError as exc:
            raise HTTPException(
                status_code=422,
                detail="query: until is out of range for the requested days",
            ) from exc
    else:
        lower = since
    if upper.tzinfo is None or lower.tzinfo is None:
        raise HTTPException(status_code=422, detail="query: timezone-aware UTC datetime required")
    try:
        summary = services.service.summary(
            tenant_id=tenant_id,
            project_id=project_id,
            since=lower,
            until=upper,
        )
    except SpendValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return SpendSummaryResponse(
        project_id=summary.project_id,
        since=summary.since,
        until=summary.until,
        registry_version=summary.registry_version,
        estimated_only=summary.estimated_only,
        estimate=SpendEstimateInfo.model_validate(summary.estimate.model_dump()),
        totals=SpendTotalsModel.model_validate(summary.totals.model_dump()),
        by_source={
            key: SpendAggregateModel.model_validate(value.model_dump())
            for key, value in summary.by_source.items()
        },
        by_day={
            key: SpendAggregateModel.model_validate(value.model_dump())
            for key, value in summary.by_day.items()
        },
        by_reason_code={
            key: SpendAggregateModel.model_validate(value.model_dump())
            for key, value in summary.by_reason_code.items()
        },
        days_total=summary.days_total,
        days_truncated=summary.days_truncated,
        reason_codes_truncated=summary.reason_codes_truncated,
        refusals=SpendRefusalsModel.model_validate(summary.refusals.model_dump()),
    )
