"""HTTP adapters for `/v1/projects/{project_id}/profile` (D6, D7, D8)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import ValidationError

from mnemora.advisor.errors import AdvisorValidationError
from mnemora.api.advisor_schemas import ProfileResponse, ProfileUpdateRequest
from mnemora.api.auth import AUTH_ERROR_RESPONSES, get_effective_tenant, require_api_token
from mnemora.api.dependencies import AdvisorServices, get_advisor_services
from mnemora.api.errors import SanitizedErrorAPIRoute
from mnemora.api.schemas import ErrorResponse
from mnemora.config.pip import ProjectProfile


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
    422: {"model": ErrorResponse, "description": "Invalid profile or unavailable phase guard"},
    500: {"model": ErrorResponse, "description": "Internal error"},
    503: _storage_unavailable_response(),
}


router = APIRouter(
    prefix="/v1",
    tags=["profile"],
    route_class=SanitizedErrorAPIRoute,
    dependencies=[Depends(require_api_token)],
)

AdvisorServicesDep = Annotated[AdvisorServices, Depends(get_advisor_services)]
EffectiveTenant = Annotated[str, Depends(get_effective_tenant)]


def _validation_detail(exc: ValidationError) -> str:
    messages: list[str] = []
    for error in exc.errors():
        message = str(error.get("msg", "invalid profile"))
        if message.startswith("Value error, "):
            message = message[len("Value error, ") :]
        messages.append(message)
    return "; ".join(messages) or "invalid profile"


def _profile_response(profile: ProjectProfile, *, stored: bool) -> ProfileResponse:
    return ProfileResponse(
        tenant_id=profile.tenant_id,
        project_id=profile.project_id,
        profile_version=profile.profile_version,
        advisor_mode=profile.advisor_mode,
        external_models_allowed=profile.external_models_allowed,
        context_budget_bytes=profile.context_budget_bytes,
        rrf=profile.rrf,
        channels=profile.channels,
        default_state_filter=profile.default_state_filter,
        stored=stored,
    )


@router.get(
    "/projects/{project_id}/profile",
    response_model=ProfileResponse,
    responses=ERROR_RESPONSES,
)
def get_project_profile(
    project_id: Annotated[str, Path(min_length=1)],
    services: AdvisorServicesDep,
    tenant_id: EffectiveTenant,
) -> ProfileResponse:
    """Return the effective profile plus whether a stored profile exists."""
    try:
        profile, stored = services.get_profile(tenant_id, project_id)
    except AdvisorValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _profile_response(profile, stored=stored)


@router.put(
    "/projects/{project_id}/profile",
    response_model=ProfileResponse,
    responses=ERROR_RESPONSES,
)
def update_project_profile(
    project_id: Annotated[str, Path(min_length=1)],
    payload: ProfileUpdateRequest,
    services: AdvisorServicesDep,
    tenant_id: EffectiveTenant,
) -> ProfileResponse:
    """Validate and persist the project profile, incrementing its version."""
    try:
        profile = ProjectProfile(
            tenant_id=tenant_id,
            project_id=project_id,
            advisor_mode=payload.advisor_mode,
            external_models_allowed=payload.external_models_allowed,
            context_budget_bytes=payload.context_budget_bytes,
            rrf=payload.rrf,
            channels=payload.channels,
            default_state_filter=payload.default_state_filter,
        )
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=_validation_detail(exc)) from exc
    try:
        stored = services.update_profile(profile)
    except AdvisorValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _profile_response(stored, stored=True)
