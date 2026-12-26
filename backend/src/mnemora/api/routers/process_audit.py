"""HTTP adapters for `/v1/audit/process` audit ledger endpoints (P1).

Every route uses the existing bearer-token authentication and server-side
tenant authority. Routes that waive or disprove a finding or waive a pending
item require the human credential with the same dependency the proposal
approval routes use.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query

from mnemora.api.auth import (
    AUTH_ERROR_RESPONSES,
    get_effective_tenant,
    require_api_token,
    require_human_credential,
)
from mnemora.api.dependencies import ProcessAuditServices, get_process_audit_services
from mnemora.api.errors import SanitizedErrorAPIRoute
from mnemora.api.process_audit_schemas import (
    AddPendingRequest,
    AddPendingResponse,
    ClosePendingRequest,
    FindingListResponse,
    FindingResponse,
    LifecycleEventResponse,
    PendingDueResponse,
    PendingItemResponse,
    RecordFindingRequest,
    RecordFindingResponse,
    RuleStatResponse,
    RuleStatsResponse,
    TransitionFindingRequest,
    TransitionFindingResponse,
    WaivePendingRequest,
)
from mnemora.api.schemas import ErrorResponse
from mnemora.process_audit.enums import FindingClass, FindingSeverity, FindingStatus
from mnemora.process_audit.errors import (
    IllegalTransitionError,
    ProcessAuditConflictError,
    ProcessAuditNotFoundError,
    ProcessAuditValidationError,
)
from mnemora.process_audit.models import (
    DEFAULT_PAGE_SIZE,
    MAX_ID_LENGTH,
    MAX_PAGE_SIZE,
    RULE_ID_PATTERN,
    SCOPE_ID_PATTERN,
    FindingInput,
    PendingItemInput,
    TransitionInput,
)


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
    404: {"model": ErrorResponse, "description": "Finding or pending item not found"},
    409: {
        "model": ErrorResponse,
        "description": "Illegal lifecycle transition or item already settled",
    },
    422: {"model": ErrorResponse, "description": "Invalid audit input or bound exceeded"},
    500: {"model": ErrorResponse, "description": "Internal error"},
    503: _storage_unavailable_response(),
}

router = APIRouter(
    prefix="/v1/audit/process",
    tags=["process-audit"],
    route_class=SanitizedErrorAPIRoute,
    dependencies=[Depends(require_api_token)],
)

ProcessAuditServicesDep = Annotated[ProcessAuditServices, Depends(get_process_audit_services)]
EffectiveTenant = Annotated[str, Depends(get_effective_tenant)]
ProjectQuery = Annotated[str, Query(min_length=1, pattern=SCOPE_ID_PATTERN)]
FindingIdPath = Annotated[str, Path(min_length=1, max_length=MAX_ID_LENGTH)]


def _require_tenant(payload_tenant: str | None, tenant_id: str) -> None:
    if payload_tenant is not None and payload_tenant != tenant_id:
        raise HTTPException(status_code=403, detail="tenant not allowed")


def _finding_input(payload: RecordFindingRequest, *, tenant_id: str) -> FindingInput:
    data = payload.model_dump(mode="python")
    data["tenant_id"] = tenant_id
    return FindingInput.parse(data)


def _transition_input(
    payload: TransitionFindingRequest, *, tenant_id: str, finding_id: str
) -> TransitionInput:
    data = payload.model_dump(mode="python")
    data["tenant_id"] = tenant_id
    data["finding_id"] = finding_id
    return TransitionInput.parse(data)


def _pending_input(payload: AddPendingRequest, *, tenant_id: str) -> PendingItemInput:
    data = payload.model_dump(mode="python")
    data["tenant_id"] = tenant_id
    return PendingItemInput.parse(data)


@router.get(
    "/findings",
    response_model=FindingListResponse,
    responses=ERROR_RESPONSES,
)
def list_findings(
    services: ProcessAuditServicesDep,
    tenant_id: EffectiveTenant,
    project_id: ProjectQuery,
    status: Annotated[FindingStatus | None, Query()] = None,
    rule_id: Annotated[str | None, Query(min_length=1, pattern=RULE_ID_PATTERN)] = None,
    severity: Annotated[FindingSeverity | None, Query()] = None,
    finding_class: Annotated[FindingClass | None, Query()] = None,
    finding_id: Annotated[str | None, Query(min_length=1, max_length=MAX_ID_LENGTH)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
) -> FindingListResponse:
    """List findings of one project with optional status and rule filters."""
    try:
        page = services.service.list_findings(
            tenant_id=tenant_id,
            project_id=project_id,
            status=status,
            rule_id=rule_id,
            severity=severity,
            finding_class=finding_class,
            finding_id=finding_id,
            limit=limit,
        )
    except ProcessAuditValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return FindingListResponse(
        project_id=project_id,
        findings=[FindingResponse.from_finding(item) for item in page.findings],
        total=page.total,
        truncated=page.truncated,
    )


@router.post(
    "/findings",
    response_model=RecordFindingResponse,
    responses=ERROR_RESPONSES,
)
def record_finding(
    payload: RecordFindingRequest,
    services: ProcessAuditServicesDep,
    tenant_id: EffectiveTenant,
) -> RecordFindingResponse:
    """Record one finding idempotently by its stable key."""
    _require_tenant(payload.tenant_id, tenant_id)
    try:
        finding_input = _finding_input(payload, tenant_id=tenant_id)
        result = services.service.record_finding(finding_input)
    except ProcessAuditValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return RecordFindingResponse(
        finding=FindingResponse.from_finding(result.finding),
        created=result.created,
        duplicate=result.duplicate,
        reverted=result.reverted,
        escalation=(
            None if result.escalation is None else FindingResponse.from_finding(result.escalation)
        ),
    )


@router.post(
    "/findings/{finding_id}/transition",
    response_model=TransitionFindingResponse,
    responses=ERROR_RESPONSES,
    dependencies=[Depends(require_human_credential)],
)
def transition_finding(
    finding_id: FindingIdPath,
    payload: TransitionFindingRequest,
    services: ProcessAuditServicesDep,
    tenant_id: EffectiveTenant,
) -> TransitionFindingResponse:
    """Apply one lifecycle transition to a finding (waives and disproves included)."""
    _require_tenant(payload.tenant_id, tenant_id)
    try:
        transition = _transition_input(payload, tenant_id=tenant_id, finding_id=finding_id)
        result = services.service.transition_finding(transition)
    except ProcessAuditNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except IllegalTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ProcessAuditValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return TransitionFindingResponse(
        finding=FindingResponse.from_finding(result.finding),
        event=LifecycleEventResponse.from_event(result.event),
    )


@router.get(
    "/pending",
    response_model=PendingDueResponse,
    responses=ERROR_RESPONSES,
)
def list_pending_due(
    services: ProcessAuditServicesDep,
    tenant_id: EffectiveTenant,
    project_id: ProjectQuery,
) -> PendingDueResponse:
    """List pending register items due for display plus the digest list."""
    try:
        display = services.service.due_pending(tenant_id=tenant_id, project_id=project_id)
    except ProcessAuditValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return PendingDueResponse(
        project_id=project_id,
        due=[PendingItemResponse.from_item(item) for item in display.due],
        digest=[PendingItemResponse.from_item(item) for item in display.digest],
        truncated=display.truncated,
    )


@router.post(
    "/pending",
    response_model=AddPendingResponse,
    responses=ERROR_RESPONSES,
)
def add_pending_item(
    payload: AddPendingRequest,
    services: ProcessAuditServicesDep,
    tenant_id: EffectiveTenant,
) -> AddPendingResponse:
    """Add one pending register item idempotently by its key."""
    _require_tenant(payload.tenant_id, tenant_id)
    try:
        pending_input = _pending_input(payload, tenant_id=tenant_id)
        result = services.service.add_pending_item(pending_input)
    except ProcessAuditValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return AddPendingResponse(
        item=PendingItemResponse.from_item(result.item), created=result.created
    )


@router.post(
    "/pending/{pending_id}/close",
    response_model=PendingItemResponse,
    responses=ERROR_RESPONSES,
)
def close_pending_item(
    pending_id: FindingIdPath,
    payload: ClosePendingRequest,
    services: ProcessAuditServicesDep,
    tenant_id: EffectiveTenant,
) -> PendingItemResponse:
    """Close one pending item citing the commit or record that closes it."""
    _require_tenant(payload.tenant_id, tenant_id)
    try:
        item = services.service.close_pending_item(
            tenant_id=tenant_id,
            project_id=payload.project_id,
            pending_id=pending_id,
            closure_ref=payload.closure_ref,
        )
    except ProcessAuditNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ProcessAuditConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ProcessAuditValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return PendingItemResponse.from_item(item)


@router.post(
    "/pending/{pending_id}/waive",
    response_model=PendingItemResponse,
    responses=ERROR_RESPONSES,
    dependencies=[Depends(require_human_credential)],
)
def waive_pending_item(
    pending_id: FindingIdPath,
    payload: WaivePendingRequest,
    services: ProcessAuditServicesDep,
    tenant_id: EffectiveTenant,
) -> PendingItemResponse:
    """Waive one pending item by a person, with a reason."""
    _require_tenant(payload.tenant_id, tenant_id)
    try:
        item = services.service.waive_pending_item(
            tenant_id=tenant_id,
            project_id=payload.project_id,
            pending_id=pending_id,
            waived_by=payload.waived_by,
            waiver_reason=payload.waiver_reason,
        )
    except ProcessAuditNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ProcessAuditConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ProcessAuditValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return PendingItemResponse.from_item(item)


@router.get(
    "/stats",
    response_model=RuleStatsResponse,
    responses=ERROR_RESPONSES,
)
def get_rule_stats(
    services: ProcessAuditServicesDep,
    tenant_id: EffectiveTenant,
    project_id: ProjectQuery,
    rule_id: Annotated[str | None, Query(min_length=1, pattern=RULE_ID_PATTERN)] = None,
) -> RuleStatsResponse:
    """Return the per-rule measurement counts of one project (S13)."""
    try:
        report = services.service.rule_stats(
            tenant_id=tenant_id, project_id=project_id, rule_id=rule_id
        )
    except ProcessAuditValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return RuleStatsResponse(
        project_id=report.project_id,
        rules=[RuleStatResponse.from_stat(stat) for stat in report.rules],
    )


__all__ = ["ERROR_RESPONSES", "router"]
