"""HTTP adapters for reviewable memory proposals (S5)."""

from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query

from mnemora.api.auth import (
    AUTH_ERROR_RESPONSES,
    get_effective_tenant,
    require_api_token,
    require_human_credential,
)
from mnemora.api.dependencies import (
    MemoryServices,
    get_ingest_memory_services,
    get_memory_services,
)
from mnemora.api.proposal_schemas import (
    ProposalCreateRequest,
    ProposalDecisionRequest,
    ProposalDecisionResponse,
    ProposalListResponse,
    ProposalRejectRequest,
    ProposalResponse,
    ProposalUndoRequest,
    ReflectRequest,
    ReflectResponse,
    RelationDetectionRequest,
    RelationDetectionResponse,
    Tier2ConfigResponse,
    Tier2ConfigUpdateRequest,
)
from mnemora.api.schemas import ErrorResponse
from mnemora.config.tiering import DEFAULT_TIER2_DIGEST_LIMIT, MAX_TIER2_DIGEST_LIMIT
from mnemora.memory.errors import (
    InvalidMemoryTransitionError,
    MemoryConstraintError,
    MemoryIdempotencyConflictError,
    MemoryNotFoundError,
    MemoryValidationError,
)
from mnemora.proposals.enums import ProposalStatus
from mnemora.proposals.errors import (
    ProposalConflictError,
    ProposalNotFoundError,
    ProposalStaleError,
    ProposalValidationError,
)
from mnemora.proposals.models import Tier2Digest

router = APIRouter(
    prefix="/v1/memory/proposals",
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


PROPOSAL_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    **AUTH_ERROR_RESPONSES,
    404: {"model": ErrorResponse, "description": "Proposal or referenced memory not found"},
    409: {
        "model": ErrorResponse,
        "description": "Stale proposal, decided proposal or invalid transition",
    },
    422: {"model": ErrorResponse, "description": "Invalid proposal input"},
    503: _storage_unavailable_response(),
}


@router.post(
    "",
    status_code=201,
    response_model=ProposalResponse,
    responses=PROPOSAL_ERROR_RESPONSES,
)
def create_proposal(
    payload: ProposalCreateRequest,
    tenant_id: EffectiveTenant,
    services: MemoryServicesDep,
) -> ProposalResponse:
    """Draft a reviewable proposal storing the memory versions it read."""
    if payload.tenant_id is not None and payload.tenant_id != tenant_id:
        raise HTTPException(status_code=403, detail="tenant not allowed")
    try:
        proposal = services.curator.create_proposal(
            tenant_id=tenant_id,
            project_id=payload.project_id,
            origin=payload.origin,
            summary=payload.summary,
            actor=payload.actor,
            operations=payload.operations,
        )
    except (ProposalNotFoundError, MemoryNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ProposalConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (ProposalValidationError, MemoryValidationError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ProposalResponse.from_proposal(proposal)


@router.get(
    "",
    response_model=ProposalListResponse,
    responses=PROPOSAL_ERROR_RESPONSES,
)
def list_proposals(
    tenant_id: EffectiveTenant,
    services: MemoryServicesDep,
    project_id: Annotated[str | None, Query(min_length=1)] = None,
    status: Annotated[ProposalStatus | None, Query()] = None,
) -> ProposalListResponse:
    """List proposals filtered by optional project and status."""
    proposals = services.curator.list_proposals(
        tenant_id=tenant_id,
        project_id=project_id,
        status=status,
    )
    return ProposalListResponse(
        proposals=[ProposalResponse.from_proposal(item) for item in proposals]
    )


@router.get(
    "/digest",
    response_model=Tier2Digest,
    responses=PROPOSAL_ERROR_RESPONSES,
)
def get_tier2_digest(
    tenant_id: EffectiveTenant,
    services: MemoryServicesDep,
    project_id: Annotated[str, Query(min_length=1)],
    limit: Annotated[int, Query(ge=1, le=MAX_TIER2_DIGEST_LIMIT)] = DEFAULT_TIER2_DIGEST_LIMIT,
) -> Tier2Digest:
    """Return the read-only digest of auto-applied Tier 2 proposals for one project."""
    try:
        return services.curator.list_tier2_digest(
            tenant_id=tenant_id,
            project_id=project_id,
            limit=limit,
        )
    except ProposalValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get(
    "/config",
    response_model=Tier2ConfigResponse,
    responses=PROPOSAL_ERROR_RESPONSES,
)
def get_tier2_config(
    tenant_id: EffectiveTenant,
    services: MemoryServicesDep,
    project_id: Annotated[str, Query(min_length=1)],
) -> Tier2ConfigResponse:
    """Return the project's Tier 2 auto-apply config, defaulting to disabled."""
    try:
        config = services.curator.get_tier2_config(
            tenant_id=tenant_id,
            project_id=project_id,
        )
    except ProposalValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return Tier2ConfigResponse.from_config(config)


@router.put(
    "/config",
    response_model=Tier2ConfigResponse,
    responses=PROPOSAL_ERROR_RESPONSES,
    dependencies=[Depends(require_human_credential)],
)
def put_tier2_config(
    payload: Tier2ConfigUpdateRequest,
    tenant_id: EffectiveTenant,
    project_id: Annotated[str, Query(min_length=1)],
    services: MemoryServicesDep,
) -> Tier2ConfigResponse:
    """Persist the project's Tier 2 auto-apply switch and veto window."""
    try:
        config = services.curator.set_tier2_config(
            tenant_id=tenant_id,
            project_id=project_id,
            enabled=payload.enabled,
            veto_window=timedelta(seconds=payload.veto_window_seconds),
            actor=payload.actor,
        )
    except ProposalValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return Tier2ConfigResponse.from_config(config)


@router.post(
    "/detect",
    response_model=RelationDetectionResponse,
    responses=PROPOSAL_ERROR_RESPONSES,
)
def detect_relations(
    payload: RelationDetectionRequest,
    tenant_id: EffectiveTenant,
    services: MemoryServicesDep,
) -> RelationDetectionResponse:
    """Detect near-duplicate, same-topic and conflict relation proposals (S7)."""
    if payload.tenant_id is not None and payload.tenant_id != tenant_id:
        raise HTTPException(status_code=403, detail="tenant not allowed")
    try:
        proposals = services.curator.detect_relations(
            tenant_id=tenant_id,
            project_id=payload.project_id,
        )
    except ProposalValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return RelationDetectionResponse(
        tenant_id=tenant_id,
        project_id=payload.project_id,
        proposals=[ProposalResponse.from_proposal(item) for item in proposals],
    )


@router.post(
    "/reflect",
    response_model=ReflectResponse,
    responses=PROPOSAL_ERROR_RESPONSES,
)
def reflect_memory(
    payload: ReflectRequest,
    tenant_id: EffectiveTenant,
    services: MemoryServicesDep,
) -> ReflectResponse:
    """Draft deterministic confidence, conflict and unused-review proposals (S10)."""
    if payload.tenant_id is not None and payload.tenant_id != tenant_id:
        raise HTTPException(status_code=403, detail="tenant not allowed")
    try:
        proposals = services.curator.reflect(
            tenant_id=tenant_id,
            project_id=payload.project_id,
        )
    except ProposalValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ReflectResponse(
        tenant_id=tenant_id,
        project_id=payload.project_id,
        proposals=[ProposalResponse.from_proposal(item) for item in proposals],
    )


@router.get(
    "/{proposal_id}",
    response_model=ProposalResponse,
    responses=PROPOSAL_ERROR_RESPONSES,
)
def get_proposal(
    proposal_id: Annotated[str, Path(min_length=1)],
    tenant_id: EffectiveTenant,
    services: MemoryServicesDep,
    project_id: Annotated[str | None, Query(min_length=1)] = None,
) -> ProposalResponse:
    """Return one proposal scoped to tenant and optional project."""
    try:
        proposal = services.curator.get_proposal(
            proposal_id,
            tenant_id=tenant_id,
            project_id=project_id,
        )
    except ProposalNotFoundError as exc:
        raise HTTPException(status_code=404, detail="proposal not found") from exc
    return ProposalResponse.from_proposal(proposal)


@router.post(
    "/{proposal_id}/apply",
    response_model=ProposalDecisionResponse,
    responses=PROPOSAL_ERROR_RESPONSES,
    dependencies=[Depends(require_human_credential)],
)
def apply_proposal(
    proposal_id: Annotated[str, Path(min_length=1)],
    payload: ProposalDecisionRequest,
    tenant_id: EffectiveTenant,
    project_id: Annotated[str, Query(min_length=1)],
    services: IngestMemoryServicesDep,
) -> ProposalDecisionResponse:
    """Apply every operation in one transaction or report a stale proposal."""
    try:
        result = services.curator.apply_proposal(
            proposal_id,
            tenant_id=tenant_id,
            project_id=project_id,
            actor=payload.actor,
            idempotency_key=payload.idempotency_key,
        )
    except ProposalNotFoundError as exc:
        raise HTTPException(status_code=404, detail="proposal not found") from exc
    except ProposalStaleError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (ProposalConflictError, ProposalValidationError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except MemoryValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (
        InvalidMemoryTransitionError,
        MemoryConstraintError,
        MemoryIdempotencyConflictError,
    ) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return ProposalDecisionResponse.from_result(result)


@router.post(
    "/{proposal_id}/reject",
    response_model=ProposalDecisionResponse,
    responses=PROPOSAL_ERROR_RESPONSES,
    dependencies=[Depends(require_human_credential)],
)
def reject_proposal(
    proposal_id: Annotated[str, Path(min_length=1)],
    payload: ProposalRejectRequest,
    tenant_id: EffectiveTenant,
    project_id: Annotated[str, Query(min_length=1)],
    services: MemoryServicesDep,
) -> ProposalDecisionResponse:
    """Reject a pending proposal without applying any operation."""
    try:
        result = services.curator.reject_proposal(
            proposal_id,
            tenant_id=tenant_id,
            project_id=project_id,
            actor=payload.actor,
            idempotency_key=payload.idempotency_key,
            reason=payload.reason,
        )
    except ProposalNotFoundError as exc:
        raise HTTPException(status_code=404, detail="proposal not found") from exc
    except ProposalStaleError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (ProposalConflictError, ProposalValidationError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return ProposalDecisionResponse.from_result(result)


@router.post(
    "/{proposal_id}/undo",
    response_model=ProposalDecisionResponse,
    responses=PROPOSAL_ERROR_RESPONSES,
    dependencies=[Depends(require_human_credential)],
)
def undo_tier2_proposal(
    proposal_id: Annotated[str, Path(min_length=1)],
    payload: ProposalUndoRequest,
    tenant_id: EffectiveTenant,
    project_id: Annotated[str, Query(min_length=1)],
    services: MemoryServicesDep,
) -> ProposalDecisionResponse:
    """Undo an auto-applied Tier 2 proposal inside its veto window."""
    try:
        result = services.curator.undo_tier2_proposal(
            proposal_id,
            tenant_id=tenant_id,
            project_id=project_id,
            actor=payload.actor,
            reason=payload.reason,
            idempotency_key=payload.idempotency_key,
        )
    except ProposalNotFoundError as exc:
        raise HTTPException(status_code=404, detail="proposal not found") from exc
    except MemoryNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ProposalStaleError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (ProposalConflictError, ProposalValidationError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except MemoryValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (
        InvalidMemoryTransitionError,
        MemoryConstraintError,
        MemoryIdempotencyConflictError,
    ) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return ProposalDecisionResponse.from_result(result)
