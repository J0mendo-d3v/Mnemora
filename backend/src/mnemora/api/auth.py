"""Bearer-token authentication and server-side tenant authority (S13, S12)."""

from __future__ import annotations

import hmac
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from mnemora.api.schemas import ErrorResponse
from mnemora.config.settings import Settings

_bearer_scheme = HTTPBearer(
    auto_error=False,
    description="Bearer token required when MNEMORA_API_TOKEN is configured",
)

AUTH_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {
        "model": ErrorResponse,
        "description": "Missing or invalid bearer token",
        "headers": {
            "WWW-Authenticate": {
                "description": "Bearer authentication challenge",
                "schema": {"type": "string", "example": "Bearer"},
            }
        },
    },
    403: {"model": ErrorResponse, "description": "Tenant not allowed"},
}


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=401,
        detail="authentication required",
        headers={"WWW-Authenticate": "Bearer"},
    )


def require_api_token(
    request: Request,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(_bearer_scheme),
    ],
) -> None:
    """Require `Authorization: Bearer <token>` when the server token is configured."""
    settings: Settings = request.app.state.settings
    configured = settings.api_token
    if configured is None:
        return
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _unauthorized()
    supplied = credentials.credentials.encode("utf-8")
    expected = configured.encode("utf-8")
    if not hmac.compare_digest(supplied, expected):
        raise _unauthorized()


HUMAN_CREDENTIAL_REQUIRED_DETAIL = "human action requires the human credential"


def require_human_credential(request: Request) -> None:
    """Require `X-Mnemora-Human` when a human token is configured.

    Old installations without a human token keep accepting the API token alone.
    """
    settings: Settings = request.app.state.settings
    configured = settings.human_token
    if configured is None:
        return
    supplied = request.headers.get("X-Mnemora-Human")
    if supplied is None:
        raise HTTPException(status_code=403, detail=HUMAN_CREDENTIAL_REQUIRED_DETAIL)
    if not hmac.compare_digest(supplied.encode("utf-8"), configured.encode("utf-8")):
        raise HTTPException(status_code=403, detail=HUMAN_CREDENTIAL_REQUIRED_DETAIL)


def get_effective_tenant(
    request: Request,
    tenant_id: Annotated[
        str | None,
        Query(
            min_length=1,
            description="Tenant scope; when supplied it must equal the server tenant",
        ),
    ] = None,
) -> str:
    """Resolve the server tenant and reject a caller-supplied foreign tenant."""
    settings: Settings = request.app.state.settings
    configured = settings.tenant_id
    if tenant_id is not None and tenant_id != configured:
        raise HTTPException(status_code=403, detail="tenant not allowed")
    request.state.tenant_id = configured
    return configured
