"""HTTP adapters for `/v1/memory` ingest, search and lookup (S7, D7)."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from pydantic import ValidationError

from mnemora.api.auth import (
    AUTH_ERROR_RESPONSES,
    get_effective_tenant,
    require_api_token,
)
from mnemora.api.dependencies import (
    MemoryServices,
    get_ingest_memory_services,
    get_memory_services,
)
from mnemora.api.errors import search_query_error_detail
from mnemora.api.schemas import (
    ErrorResponse,
    MemoryDetailResponse,
    MemoryIngestRequest,
    MemoryIngestResponse,
    MemorySearchResponse,
)
from mnemora.memory.enums import MemoryState
from mnemora.memory.errors import MemoryValidationError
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
        result = services.gateway.ingest(payload)
    except MemoryValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    is_new = result.created and not result.replayed
    response.status_code = 201 if is_new else 200
    return MemoryIngestResponse(
        memory_id=result.memory_id,
        state=result.state,
        duplicate=not is_new,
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
        )
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=search_query_error_detail(exc)) from exc
    return MemorySearchResponse(results=services.retrieval.search(query))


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
