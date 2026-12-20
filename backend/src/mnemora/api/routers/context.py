"""HTTP adapters for the provisional `/v1/context/build` endpoint (S10, D8)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException

from mnemora.api.advisor_schemas import (
    BuildDiagnosticsModel,
    ContextBuildRequest,
    ContextBuildResponse,
    ContextPackageModel,
)
from mnemora.api.auth import AUTH_ERROR_RESPONSES, get_effective_tenant, require_api_token
from mnemora.api.dependencies import ContextServices, get_context_services
from mnemora.api.errors import BUSY_STORAGE_DETAIL, SanitizedErrorAPIRoute
from mnemora.api.schemas import ErrorResponse
from mnemora.context_engine.errors import ContextBuildError, ContextValidationError
from mnemora.context_engine.validation import validate_context_request
from mnemora.memory.errors import MemoryStorageUnavailableError

UNAVAILABLE_STORAGE_REASON = "unavailable:MemoryStorageUnavailableError"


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
    422: {"model": ErrorResponse, "description": "Invalid context request or bound"},
    500: {"model": ErrorResponse, "description": "Internal error"},
    503: _storage_unavailable_response(),
}


router = APIRouter(
    prefix="/v1",
    tags=["context"],
    route_class=SanitizedErrorAPIRoute,
    dependencies=[Depends(require_api_token)],
)

ContextServicesDep = Annotated[ContextServices, Depends(get_context_services)]
EffectiveTenant = Annotated[str, Depends(get_effective_tenant)]


@router.post(
    "/context/build",
    response_model=ContextBuildResponse,
    responses=ERROR_RESPONSES,
    description=(
        "Provisional endpoint: the Phase 4 specification names no context "
        "endpoint. This route exposes the Context Engine package and build "
        "diagnostics for inspection and may change."
    ),
)
def build_context(
    payload: ContextBuildRequest,
    services: ContextServicesDep,
    tenant_id: EffectiveTenant,
) -> ContextBuildResponse:
    """Build one filtered, fused, budgeted context package."""
    try:
        request = validate_context_request(
            {
                "tenant_id": tenant_id,
                "project_id": payload.project_id,
                "query": payload.query,
                "focus_symbols": tuple(payload.focus_symbols),
                "focus_paths": tuple(payload.focus_paths),
                "state_filter": payload.state_filter,
                "source_kinds": tuple(payload.source_kinds),
                "date_from": payload.date_from,
                "date_to": payload.date_to,
                "languages": tuple(payload.languages),
                "channels": payload.channels,
                "budget_bytes": payload.budget_bytes,
            }
        )
    except ContextValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        result = services.engine.build_detailed(request)
    except ContextValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ContextBuildError as exc:
        if "MemoryStorageUnavailableError" in str(exc):
            raise MemoryStorageUnavailableError(BUSY_STORAGE_DETAIL) from exc
        raise
    if any(channel.reason == UNAVAILABLE_STORAGE_REASON for channel in result.diagnostics.channels):
        raise MemoryStorageUnavailableError(BUSY_STORAGE_DETAIL)
    return ContextBuildResponse(
        package=ContextPackageModel.model_validate(result.package.model_dump()),
        diagnostics=BuildDiagnosticsModel.model_validate(result.diagnostics.model_dump()),
    )
