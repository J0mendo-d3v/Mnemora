"""HTTP adapter for `GET /diagnostics`."""

from fastapi import APIRouter, Request

from mnemora.core.diagnostics import DiagnosticsResponse
from mnemora.infra.sqlite.diagnostics import collect_diagnostics

router = APIRouter(tags=["system"])


@router.get("/diagnostics", response_model=DiagnosticsResponse)
def read_diagnostics(request: Request) -> DiagnosticsResponse:
    """Report SQLite configuration, integrity and extension availability."""
    settings = request.app.state.settings
    return collect_diagnostics(
        settings.database_path,
        busy_timeout_ms=settings.sqlite_busy_timeout_ms,
    )
