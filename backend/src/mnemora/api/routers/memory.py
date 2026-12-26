"""HTTP adapters for `/v1/memory` ingest, search, lookup and maintenance (S7, D7)."""

import hmac
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import ValidationError

from mnemora.api.auth import (
    AUTH_ERROR_RESPONSES,
    HUMAN_CREDENTIAL_REQUIRED_DETAIL,
    get_effective_tenant,
    require_api_token,
    require_human_credential,
)
from mnemora.api.dependencies import (
    MemoryServices,
    get_ingest_memory_services,
    get_memory_services,
)
from mnemora.api.errors import SanitizedErrorAPIRoute, search_query_error_detail
from mnemora.api.first_turn_schemas import FirstTurnSignalResponse
from mnemora.api.schemas import (
    ErrorResponse,
    MemoryApprovalRequest,
    MemoryApprovalResponse,
    MemoryDeleteRequest,
    MemoryDeleteResponse,
    MemoryDetailResponse,
    MemoryFeedbackRequest,
    MemoryFeedbackResponse,
    MemoryHistoryResponse,
    MemoryIngestRequest,
    MemoryIngestResponse,
    MemoryMaintenanceRequest,
    MemoryMaintenanceResponse,
    MemoryOriginDeleteRequest,
    MemoryOriginDeleteResponse,
    MemorySearchResponse,
    MemorySessionIndexResponse,
    MemorySupersedeRequest,
    MemorySupersedeResponse,
)
from mnemora.memory.entities import MemoryItem
from mnemora.memory.enums import IngestionChannel, MemoryState
from mnemora.memory.errors import (
    InvalidMemoryTransitionError,
    MemoryConsentRequiredError,
    MemoryConstraintError,
    MemoryIdempotencyConflictError,
    MemoryNotFoundError,
    MemoryValidationError,
)
from mnemora.retrieval.models import MAX_SEARCH_QUERY_LENGTH, SearchQuery

router = APIRouter(
    prefix="/v1/memory",
    tags=["memory"],
    dependencies=[Depends(require_api_token)],
)

MemoryServicesDep = Annotated[MemoryServices, Depends(get_memory_services)]
IngestMemoryServicesDep = Annotated[MemoryServices, Depends(get_ingest_memory_services)]
EffectiveTenant = Annotated[str, Depends(get_effective_tenant)]


def _storage_unavailable_response() -> dict[str, Any]:
    return {
        "model": ErrorResponse,
        "description": "Memory storage is busy or locked; retry later",
        "headers": {
            "Retry-After": {
                "description": "Seconds to wait before retrying the request",
                "schema": {"type": "integer", "example": 1},
            }
        },
    }


MAINTENANCE_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    **AUTH_ERROR_RESPONSES,
    404: {"model": ErrorResponse, "description": "Memory not found in scope"},
    409: {
        "model": ErrorResponse,
        "description": "Invalid memory state transition or idempotency conflict",
    },
    422: {"model": ErrorResponse, "description": "Invalid maintenance input"},
    503: _storage_unavailable_response(),
}

APPROVAL_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    **AUTH_ERROR_RESPONSES,
    404: {"model": ErrorResponse, "description": "Memory not found in scope"},
    409: {"model": ErrorResponse, "description": "Invalid memory state transition"},
    422: {"model": ErrorResponse, "description": "Invalid approval input"},
    503: _storage_unavailable_response(),
}

DELETE_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    **MAINTENANCE_ERROR_RESPONSES,
    403: {
        "model": ErrorResponse,
        "description": "Tenant not allowed or delete consent missing",
    },
    422: {"model": ErrorResponse, "description": "Invalid delete input"},
}


def _maintain(
    operation: Callable[..., MemoryItem],
    *,
    memory_id: str,
    payload: MemoryMaintenanceRequest,
    tenant_id: str,
    project_id: str,
) -> MemoryMaintenanceResponse:
    try:
        updated = operation(
            memory_id,
            actor=payload.actor,
            tenant_id=tenant_id,
            project_id=project_id,
            reason=payload.reason,
            evidence_ref=payload.evidence_ref,
            idempotency_key=payload.idempotency_key,
        )
    except MemoryNotFoundError as exc:
        raise HTTPException(status_code=404, detail="memory not found") from exc
    except (
        InvalidMemoryTransitionError,
        MemoryConstraintError,
        MemoryIdempotencyConflictError,
    ) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return MemoryMaintenanceResponse(
        memory_id=updated.id,
        tenant_id=updated.tenant_id,
        project_id=updated.project_id,
        state=updated.state,
    )


@router.post(
    "/ingest",
    status_code=201,
    response_model=MemoryIngestResponse,
    responses={
        **AUTH_ERROR_RESPONSES,
        200: {
            "model": MemoryIngestResponse,
            "description": "Duplicate content or idempotent replay",
        },
        409: {
            "model": ErrorResponse,
            "description": "Idempotency key already used for a different request",
        },
        422: {
            "model": ErrorResponse,
            "description": "Invalid input or secret-looking content",
        },
        503: _storage_unavailable_response(),
    },
)
def ingest_memory(
    payload: MemoryIngestRequest,
    response: Response,
    services: IngestMemoryServicesDep,
    tenant_id: EffectiveTenant,
) -> MemoryIngestResponse:
    """Ingest one observation and report the resulting memory state."""
    tenant_supplied = "tenant_id" in payload.model_fields_set
    if tenant_supplied and payload.tenant_id != tenant_id:
        raise HTTPException(status_code=403, detail="tenant not allowed")
    if not tenant_supplied:
        payload = payload.model_copy(update={"tenant_id": tenant_id})
    try:
        result = services.gateway.ingest(payload, channel=IngestionChannel.AGENT_ADAPTER)
    except MemoryIdempotencyConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except MemoryValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    is_new = result.created and not result.replayed
    response.status_code = 201 if is_new else 200
    return MemoryIngestResponse(
        memory_id=result.memory_id,
        state=result.state,
        duplicate=not is_new,
        suggested_kind=result.suggested_kind,
    )


@router.post(
    "/{memory_id}/promote",
    response_model=MemoryMaintenanceResponse,
    responses=MAINTENANCE_ERROR_RESPONSES,
    dependencies=[Depends(require_human_credential)],
)
def promote_memory(
    memory_id: Annotated[str, Path(min_length=1)],
    payload: MemoryMaintenanceRequest,
    tenant_id: EffectiveTenant,
    project_id: Annotated[str, Query(min_length=1)],
    services: MemoryServicesDep,
) -> MemoryMaintenanceResponse:
    """Promote a memory to ACTIVE with an audited reason."""
    return _maintain(
        services.curator.promote,
        memory_id=memory_id,
        payload=payload,
        tenant_id=tenant_id,
        project_id=project_id,
    )


@router.post(
    "/{memory_id}/mark-uncertain",
    response_model=MemoryMaintenanceResponse,
    responses=MAINTENANCE_ERROR_RESPONSES,
    dependencies=[Depends(require_human_credential)],
)
def mark_memory_uncertain(
    memory_id: Annotated[str, Path(min_length=1)],
    payload: MemoryMaintenanceRequest,
    tenant_id: EffectiveTenant,
    project_id: Annotated[str, Query(min_length=1)],
    services: MemoryServicesDep,
) -> MemoryMaintenanceResponse:
    """Mark a memory UNCERTAIN with an audited reason."""
    return _maintain(
        services.curator.mark_uncertain,
        memory_id=memory_id,
        payload=payload,
        tenant_id=tenant_id,
        project_id=project_id,
    )


@router.post(
    "/{memory_id}/deprecate",
    response_model=MemoryMaintenanceResponse,
    responses=MAINTENANCE_ERROR_RESPONSES,
    dependencies=[Depends(require_human_credential)],
)
def deprecate_memory(
    memory_id: Annotated[str, Path(min_length=1)],
    payload: MemoryMaintenanceRequest,
    tenant_id: EffectiveTenant,
    project_id: Annotated[str, Query(min_length=1)],
    services: MemoryServicesDep,
) -> MemoryMaintenanceResponse:
    """Deprecate a memory with an audited reason."""
    return _maintain(
        services.curator.deprecate,
        memory_id=memory_id,
        payload=payload,
        tenant_id=tenant_id,
        project_id=project_id,
    )


@router.post(
    "/{memory_id}/approvals",
    status_code=201,
    response_model=MemoryApprovalResponse,
    responses=APPROVAL_ERROR_RESPONSES,
    dependencies=[Depends(require_human_credential)],
)
def approve_memory_delete(
    memory_id: Annotated[str, Path(min_length=1)],
    payload: MemoryApprovalRequest,
    tenant_id: EffectiveTenant,
    project_id: Annotated[str, Query(min_length=1)],
    services: MemoryServicesDep,
) -> MemoryApprovalResponse:
    """Record explicit consent approval for deleting a memory."""
    try:
        approval = services.curator.record_delete_approval(
            memory_id,
            actor=payload.actor,
            reason=payload.reason,
            tenant_id=tenant_id,
            project_id=project_id,
        )
    except MemoryNotFoundError as exc:
        raise HTTPException(status_code=404, detail="memory not found") from exc
    except InvalidMemoryTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return MemoryApprovalResponse(
        approval_id=approval.id,
        audit_event_id=approval.audit_event_id,
        memory_id=approval.memory_id,
        tenant_id=approval.tenant_id,
        project_id=approval.project_id,
        operation="DELETE",
        actor=approval.actor,
        reason=approval.reason,
        approved_at=approval.approved_at,
    )


@router.delete(
    "/{memory_id}",
    response_model=MemoryDeleteResponse,
    responses=DELETE_ERROR_RESPONSES,
    dependencies=[Depends(require_human_credential)],
)
def delete_memory(
    memory_id: Annotated[str, Path(min_length=1)],
    payload: MemoryDeleteRequest,
    tenant_id: EffectiveTenant,
    project_id: Annotated[str, Query(min_length=1)],
    services: MemoryServicesDep,
) -> MemoryDeleteResponse:
    """Consent-gated audit deletion with physical purge of memory data stores."""
    try:
        deleted = services.curator.delete(
            memory_id,
            approval_id=payload.approval_id,
            idempotency_key=payload.idempotency_key,
            tenant_id=tenant_id,
            project_id=project_id,
        )
    except MemoryNotFoundError as exc:
        raise HTTPException(status_code=404, detail="memory not found") from exc
    except MemoryConsentRequiredError as exc:
        raise HTTPException(status_code=403, detail="delete consent required") from exc
    except (InvalidMemoryTransitionError, MemoryIdempotencyConflictError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return MemoryDeleteResponse(
        memory_id=deleted.id,
        tenant_id=deleted.tenant_id,
        project_id=deleted.project_id,
        state=deleted.state,
        approval_id=payload.approval_id,
    )


@router.delete(
    "/origin/{session_id}",
    response_model=MemoryOriginDeleteResponse,
    responses={
        **DELETE_ERROR_RESPONSES,
        409: {
            "model": ErrorResponse,
            "description": "Idempotency key already used for a different delete-by-origin request",
        },
    },
    dependencies=[Depends(require_human_credential)],
)
def delete_memory_origin(
    session_id: Annotated[str, Path(min_length=1, max_length=200)],
    payload: MemoryOriginDeleteRequest,
    tenant_id: EffectiveTenant,
    project_id: Annotated[str, Query(min_length=1)],
    services: MemoryServicesDep,
) -> MemoryOriginDeleteResponse:
    """Delete everything that came from one session in the requested scope."""
    try:
        result = services.curator.delete_by_origin(
            session_id,
            actor=payload.actor,
            reason=payload.reason,
            idempotency_key=payload.idempotency_key,
            tenant_id=tenant_id,
            project_id=project_id,
        )
    except MemoryValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except MemoryIdempotencyConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return MemoryOriginDeleteResponse(
        session_id=result.session_id,
        tenant_id=result.tenant_id,
        project_id=result.project_id,
        deleted_memory_ids=list(result.deleted_memory_ids),
        kept_memory_ids=list(result.kept_memory_ids),
        removed_evidence=result.removed_evidence,
        removed_sources=result.removed_sources,
        updated_proposals=result.updated_proposals,
        updated_verdicts=result.updated_verdicts,
        removed_verdict_evidence=result.removed_verdict_evidence,
        removed_supersede_rows=result.removed_supersede_rows,
        audit_event_id=result.audit_event_id,
    )


@router.post(
    "/{memory_id}/feedback",
    status_code=201,
    response_model=MemoryFeedbackResponse,
    responses={
        **MAINTENANCE_ERROR_RESPONSES,
        403: {
            "model": ErrorResponse,
            "description": "Tenant not allowed or invalid human credential",
        },
    },
)
def record_memory_feedback(
    memory_id: Annotated[str, Path(min_length=1)],
    payload: MemoryFeedbackRequest,
    response: Response,
    request: Request,
    tenant_id: EffectiveTenant,
    project_id: Annotated[str, Query(min_length=1)],
    services: MemoryServicesDep,
) -> MemoryFeedbackResponse:
    """Record one outcome signal; trust comes from the server channel only (S10)."""
    channel = IngestionChannel.AGENT_ADAPTER
    settings = request.app.state.settings
    if settings.human_token is not None:
        supplied = request.headers.get("X-Mnemora-Human")
        if supplied is not None:
            if not hmac.compare_digest(
                supplied.encode("utf-8"), settings.human_token.encode("utf-8")
            ):
                raise HTTPException(status_code=403, detail=HUMAN_CREDENTIAL_REQUIRED_DETAIL)
            channel = IngestionChannel.HUMAN
    try:
        result = services.curator.record_feedback(
            memory_id,
            tenant_id=tenant_id,
            project_id=project_id,
            session_id=payload.session_id,
            outcome=payload.outcome,
            actor=payload.actor,
            channel=channel,
            content=payload.content,
        )
    except MemoryNotFoundError as exc:
        raise HTTPException(status_code=404, detail="memory not found") from exc
    except MemoryValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    response.status_code = 200 if result.replayed else 201
    feedback = result.feedback
    return MemoryFeedbackResponse(
        feedback_id=feedback.id,
        memory_id=feedback.memory_id,
        tenant_id=feedback.tenant_id,
        project_id=feedback.project_id,
        session_id=feedback.session_id,
        outcome=feedback.outcome,
        source_trust=feedback.source_trust,
        created_at=feedback.created_at,
        replayed=result.replayed,
        proposal_id=None if result.proposal is None else result.proposal.id,
    )


@router.get(
    "/search",
    response_model=MemorySearchResponse,
    responses={
        **AUTH_ERROR_RESPONSES,
        422: {
            "model": ErrorResponse,
            "description": "Invalid search parameters",
        },
        503: _storage_unavailable_response(),
    },
)
def search_memories(
    services: MemoryServicesDep,
    q: Annotated[
        str,
        Query(
            min_length=1,
            max_length=MAX_SEARCH_QUERY_LENGTH,
            description="Full-text query",
        ),
    ],
    project_id: Annotated[str, Query(min_length=1)],
    tenant_id: EffectiveTenant,
    states: Annotated[list[MemoryState] | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    as_of: Annotated[
        datetime | None,
        Query(description="ISO UTC timestamp; returns memories valid at that date"),
    ] = None,
) -> MemorySearchResponse:
    """Search memories with BM25 ranking inside one tenant and project."""
    try:
        query = SearchQuery(
            tenant_id=tenant_id,
            project_id=project_id,
            query=q,
            states=tuple(states) if states is not None else (MemoryState.ACTIVE,),
            limit=limit,
            offset=offset,
            as_of=as_of,
        )
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=search_query_error_detail(exc)) from exc
    return MemorySearchResponse(results=services.retrieval.search(query))


@router.get(
    "/history",
    response_model=MemoryHistoryResponse,
    responses={
        **AUTH_ERROR_RESPONSES,
        422: {"model": ErrorResponse, "description": "Invalid history parameters"},
        503: _storage_unavailable_response(),
    },
)
def memory_history(
    services: MemoryServicesDep,
    tenant_id: EffectiveTenant,
    project_id: Annotated[str, Query(min_length=1)],
    topic_key: Annotated[str, Query(min_length=1)],
) -> MemoryHistoryResponse:
    """Return the ordered validity chain of one memory topic."""
    return MemoryHistoryResponse(
        entries=services.retrieval.history_by_topic_key(
            tenant_id=tenant_id,
            project_id=project_id,
            topic_key=topic_key,
        )
    )


@router.get(
    "/session-index",
    response_model=MemorySessionIndexResponse,
    responses={
        **AUTH_ERROR_RESPONSES,
        404: {"model": ErrorResponse, "description": "Session index disabled"},
        422: {"model": ErrorResponse, "description": "Invalid session index scope"},
        503: _storage_unavailable_response(),
    },
)
def get_session_index(
    request: Request,
    services: MemoryServicesDep,
    tenant_id: EffectiveTenant,
    project_id: Annotated[str, Query(min_length=1)],
) -> MemorySessionIndexResponse:
    """Return the bounded, approved-only session index for one project."""
    if not request.app.state.settings.session_index:
        raise HTTPException(status_code=404, detail="session index disabled")
    index = services.retrieval.session_index(tenant_id=tenant_id, project_id=project_id)
    return MemorySessionIndexResponse(
        tenant_id=index.tenant_id,
        project_id=index.project_id,
        text=index.text,
        current_count=index.current_count,
        candidate_count=index.candidate_count,
        items=list(index.items),
    )


@router.post(
    "/{memory_id}/supersede",
    response_model=MemorySupersedeResponse,
    responses={
        **MAINTENANCE_ERROR_RESPONSES,
        409: {
            "model": ErrorResponse,
            "description": (
                "Invalid memory state, duplicate current decision or idempotency conflict"
            ),
        },
    },
)
def supersede_memory(
    memory_id: Annotated[str, Path(min_length=1)],
    payload: MemorySupersedeRequest,
    tenant_id: EffectiveTenant,
    services: MemoryServicesDep,
    project_id: Annotated[str | None, Query(min_length=1)] = None,
) -> MemorySupersedeResponse:
    """Close a current memory and create its replacement in one transaction."""
    if payload.tenant_id is not None and payload.tenant_id != tenant_id:
        raise HTTPException(status_code=403, detail="tenant not allowed")
    if (
        project_id is not None
        and payload.project_id is not None
        and payload.project_id != project_id
    ):
        raise HTTPException(status_code=422, detail="project_id does not match query scope")
    resolved_project = project_id if project_id is not None else payload.project_id
    if resolved_project is None:
        raise HTTPException(status_code=422, detail="project_id is required")
    observed_at = payload.timestamp if payload.timestamp is not None else payload.since
    try:
        request = services.gateway.prepare_request(
            tenant_id=tenant_id,
            project_id=resolved_project,
            memory_type=payload.memory_type,
            content=payload.content,
            actor=payload.actor,
            session_id=payload.session_id,
            harness=payload.harness,
            timestamp=observed_at,
            event_type=payload.event_type,
            confidence=payload.confidence,
            source_type=payload.source_type,
            artifact_ref=payload.artifact_ref,
            evidence_type=payload.evidence_type,
            evidence_refs=payload.evidence_refs,
            excerpt=payload.excerpt,
            idempotency_key=payload.idempotency_key,
            kind=payload.kind,
            topic_key=payload.topic_key,
            valid_from=payload.valid_from,
            applies_to=payload.applies_to,
            channel=IngestionChannel.AGENT_ADAPTER,
        )
        result = services.curator.supersede(
            memory_id,
            request,
            since=payload.since,
            reason=payload.reason,
            actor=payload.actor,
            idempotency_key=payload.idempotency_key,
            tenant_id=tenant_id,
            project_id=resolved_project,
        )
    except MemoryNotFoundError as exc:
        raise HTTPException(status_code=404, detail="memory not found") from exc
    except MemoryValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (
        InvalidMemoryTransitionError,
        MemoryConstraintError,
        MemoryIdempotencyConflictError,
    ) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return MemorySupersedeResponse(
        previous_id=result.previous_id,
        new_memory_id=result.new_memory_id,
        new_version_id=result.new_version_id,
        tenant_id=tenant_id,
        project_id=resolved_project,
        state=result.state,
        since=result.since,
    )


def get_first_turn_signal(
    services: MemoryServicesDep,
    tenant_id: EffectiveTenant,
    project_id: Annotated[str, Query(min_length=1)],
) -> FirstTurnSignalResponse:
    """Return the two first-turn counts from approved data and the code index."""
    counts = services.first_turn.read(tenant_id=tenant_id, project_id=project_id)
    return FirstTurnSignalResponse(
        tenant_id=tenant_id,
        project_id=project_id,
        pending_proposals=counts.pending_proposals,
        changed_anchored_memories=counts.changed_anchored_memories,
    )


# Registered explicitly so only this route maps a SQLite lock during connection
# setup to the shared 503 Retry-After response; `/first-turn` stays ahead of the
# `/{memory_id}` catch-all.
router.add_api_route(
    "/first-turn",
    get_first_turn_signal,
    methods=["GET"],
    response_model=FirstTurnSignalResponse,
    route_class_override=SanitizedErrorAPIRoute,
    responses={
        **AUTH_ERROR_RESPONSES,
        422: {"model": ErrorResponse, "description": "Invalid first-turn scope"},
        503: _storage_unavailable_response(),
    },
)


@router.get(
    "/{memory_id}",
    response_model=MemoryDetailResponse,
    responses={
        **AUTH_ERROR_RESPONSES,
        404: {"model": ErrorResponse, "description": "Memory not found or deleted"},
        422: {"model": ErrorResponse, "description": "Malformed memory id or project scope"},
        503: _storage_unavailable_response(),
    },
)
def get_memory(
    memory_id: Annotated[str, Path(min_length=1)],
    tenant_id: EffectiveTenant,
    project_id: Annotated[str, Query(min_length=1)],
    services: MemoryServicesDep,
) -> MemoryDetailResponse:
    """Return one memory with its current version, scoped to tenant and project."""
    retrieved = services.retrieval.get_by_id(
        memory_id,
        tenant_id=tenant_id,
        project_id=project_id,
    )
    if retrieved is None:
        raise HTTPException(status_code=404, detail="memory not found")
    return MemoryDetailResponse(
        memory_id=retrieved.item.id,
        tenant_id=retrieved.item.tenant_id,
        project_id=retrieved.item.project_id,
        memory_type=retrieved.item.memory_type,
        state=retrieved.item.state,
        confidence=retrieved.item.confidence,
        content=retrieved.version.content,
        version_id=retrieved.version.id,
        version_number=retrieved.version.version_number,
    )
