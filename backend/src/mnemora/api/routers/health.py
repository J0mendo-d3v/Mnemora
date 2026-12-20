"""HTTP adapter for `GET /health`."""

from fastapi import APIRouter, Request

from mnemora.core.health import HealthResponse, build_health_response

router = APIRouter(tags=["system"])


@router.get("/health", response_model=HealthResponse)
def read_health(request: Request) -> HealthResponse:
    """Report process liveness without touching persistence."""
    state = request.app.state
    return build_health_response(version=state.version, started_at=state.started_at)
