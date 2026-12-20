"""HTTP adapters for `/v1/capture` journal endpoints (S6, S7; D3, D4)."""

from __future__ import annotations

import re
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import ValidationError

from mnemora.api.auth import AUTH_ERROR_RESPONSES, get_effective_tenant, require_api_token
from mnemora.api.capture_schemas import (
    CaptureEventRequest,
    CaptureEventsRequest,
    CaptureEventsResponse,
    CaptureSeqReportModel,
    CaptureSessionListResponse,
    CaptureSessionModel,
    CaptureSnapshotResponse,
    CaptureWatermarkModel,
)
from mnemora.api.dependencies import CaptureServices, get_capture_services
from mnemora.api.errors import SanitizedErrorAPIRoute
from mnemora.api.schemas import ErrorResponse
from mnemora.capture.enums import CaptureOutcome
from mnemora.capture.errors import CaptureValidationError
from mnemora.capture.models import (
    CaptureBatch,
    CaptureEvent,
)
from mnemora.capture.ports import MAX_SESSION_LIST_LIMIT, MAX_SESSION_LIST_OFFSET
from mnemora.capture.service import DEFAULT_SESSION_LIST_LIMIT

_FIELD_PATH = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[0-9]+)?(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
_MAX_ERROR_DETAIL_ENTRIES = 10
_MODEL_FIELDS = frozenset(
    field
    for model in (CaptureEventRequest, CaptureEventsRequest, CaptureEvent, CaptureBatch)
    for field in model.model_fields
)
_KNOWN_CAPTURE_FIELDS = _MODEL_FIELDS | frozenset({"batch", "event", "limit", "offset"})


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
    404: {"model": ErrorResponse, "description": "Capture session not found in scope"},
    413: {"model": ErrorResponse, "description": "Serialized request body exceeds 256 KiB"},
    422: {"model": ErrorResponse, "description": "Invalid capture input or domain rule"},
    500: {"model": ErrorResponse, "description": "Internal error"},
    503: _storage_unavailable_response(),
}


router = APIRouter(
    prefix="/v1",
    tags=["capture"],
    route_class=SanitizedErrorAPIRoute,
    dependencies=[Depends(require_api_token)],
)

CaptureServicesDep = Annotated[CaptureServices, Depends(get_capture_services)]
EffectiveTenant = Annotated[str, Depends(get_effective_tenant)]
ProjectQuery = Annotated[str, Query(min_length=1)]


def _field_from_location(location: tuple[object, ...]) -> str | None:
    parts: list[str] = []
    for raw in location:
        part = str(raw)
        if part.isdigit() and parts:
            parts.append(part)
            continue
        if part not in _KNOWN_CAPTURE_FIELDS:
            return None
        parts.append(part)
    return ".".join(parts) if parts else None


def _validation_error_entries(exc: CaptureValidationError) -> list[str]:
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


def _message_error_entries(exc: CaptureValidationError) -> list[str]:
    text = str(exc)
    for model_prefix in ("CaptureBatch: ", "CaptureEvent: "):
        if text.startswith(model_prefix):
            text = text[len(model_prefix) :]
    text = text.replace("Value error, ", "")
    entries: list[str] = []
    for part in text.split(";"):
        cleaned = part.strip()
        if not cleaned:
            continue
        candidates = _FIELD_PATH.findall(cleaned.split(":", 1)[0]) or _FIELD_PATH.findall(cleaned)
        field = next(
            (token for token in candidates if token.rsplit(".", 1)[-1] in _KNOWN_CAPTURE_FIELDS),
            "input",
        )
        entries.append(f"{field}: value_error")
    return entries


def _capture_error_detail(exc: CaptureValidationError, *, prefix: str | None = None) -> str:
    """Return sanitized field names and constraint codes for a domain error."""
    entries = _validation_error_entries(exc) or _message_error_entries(exc)
    if not entries:
        entries = ["input: value_error"]
    bounded = entries[:_MAX_ERROR_DETAIL_ENTRIES]
    if prefix is not None:
        return "; ".join(f"{prefix}.{entry}" for entry in bounded)
    return "; ".join(bounded)


def _event_payload(
    item: CaptureEventRequest,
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
            detail=f"events.{index}.project_id: must match project_id",
        )
    data = item.model_dump(mode="python")
    data["tenant_id"] = tenant_id
    data["project_id"] = project_id
    event_type = item.event_type
    data["event_type"] = event_type.value
    outcome = item.outcome
    data["outcome"] = None if outcome is None else CaptureOutcome(outcome).value
    return data


def _batch_from_request(payload: CaptureEventsRequest, *, tenant_id: str) -> CaptureBatch:
    events: list[CaptureEvent] = []
    for index, item in enumerate(payload.events):
        data = _event_payload(
            item,
            index=index,
            tenant_id=tenant_id,
            project_id=payload.project_id,
        )
        try:
            events.append(CaptureEvent.parse(data))
        except CaptureValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail=_capture_error_detail(exc, prefix=f"events.{index}"),
            ) from exc
    try:
        return CaptureBatch.parse({"events": events})
    except CaptureValidationError as exc:
        raise HTTPException(status_code=422, detail=_capture_error_detail(exc)) from exc


@router.post(
    "/capture/events",
    response_model=CaptureEventsResponse,
    responses=ERROR_RESPONSES,
)
def submit_capture_events(
    payload: CaptureEventsRequest,
    services: CaptureServicesDep,
    tenant_id: EffectiveTenant,
) -> CaptureEventsResponse:
    """Append one idempotent, redacted capture batch and report watermarks."""
    batch = _batch_from_request(payload, tenant_id=tenant_id)
    try:
        result = services.service.ingest_batch(batch)
    except CaptureValidationError as exc:
        raise HTTPException(status_code=422, detail=_capture_error_detail(exc)) from exc
    session_ids = sorted({item.session_id for item in batch.events})
    watermarks: list[CaptureWatermarkModel] = []
    with services.unit_of_work.read() as repos:
        for session_id in session_ids:
            for watermark in repos.events.list_watermarks(
                tenant_id=tenant_id,
                project_id=payload.project_id,
                session_id=session_id,
            ):
                watermarks.append(
                    CaptureWatermarkModel(
                        session_id=session_id,
                        source=watermark.source,
                        last_seq=watermark.last_seq,
                        last_contiguous_seq=watermark.last_contiguous_seq,
                    )
                )
    return CaptureEventsResponse(
        accepted=result.accepted,
        duplicates=result.duplicate,
        redactions=result.redactions,
        watermarks=watermarks,
        gaps=[CaptureSeqReportModel.model_validate(report.model_dump()) for report in result.gaps],
        out_of_order=[
            CaptureSeqReportModel.model_validate(report.model_dump())
            for report in result.out_of_order
        ],
    )


@router.get(
    "/capture/sessions",
    response_model=CaptureSessionListResponse,
    responses=ERROR_RESPONSES,
)
def list_capture_sessions(
    services: CaptureServicesDep,
    tenant_id: EffectiveTenant,
    project_id: ProjectQuery,
    limit: Annotated[int, Query(ge=1, le=MAX_SESSION_LIST_LIMIT)] = DEFAULT_SESSION_LIST_LIMIT,
    offset: Annotated[int, Query(ge=0, le=MAX_SESSION_LIST_OFFSET)] = 0,
) -> CaptureSessionListResponse:
    """List capture sessions of one project ordered by recent activity."""
    try:
        sessions = services.service.list_sessions(
            tenant_id=tenant_id,
            project_id=project_id,
            limit=limit,
            offset=offset,
        )
    except CaptureValidationError as exc:
        raise HTTPException(status_code=422, detail=_capture_error_detail(exc)) from exc
    return CaptureSessionListResponse(
        project_id=project_id,
        limit=limit,
        offset=offset,
        results=[CaptureSessionModel.model_validate(item.model_dump()) for item in sessions],
    )


@router.get(
    "/capture/sessions/{session_id}/snapshot",
    response_model=CaptureSnapshotResponse,
    responses=ERROR_RESPONSES,
)
def get_capture_snapshot(
    session_id: Annotated[str, Path(min_length=1)],
    services: CaptureServicesDep,
    tenant_id: EffectiveTenant,
    project_id: ProjectQuery,
) -> CaptureSnapshotResponse:
    """Return the deterministic compact snapshot for one session in scope."""
    try:
        snapshot = services.service.get_snapshot(
            tenant_id=tenant_id,
            project_id=project_id,
            session_id=session_id,
        )
    except CaptureValidationError as exc:
        raise HTTPException(status_code=422, detail=_capture_error_detail(exc)) from exc
    if snapshot is None:
        raise HTTPException(status_code=404, detail="capture session not found")
    return CaptureSnapshotResponse.model_validate(snapshot.model_dump())
