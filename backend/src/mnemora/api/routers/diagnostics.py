"""HTTP adapter for `GET /diagnostics`."""

from fastapi import APIRouter, Request

from mnemora.core.diagnostics import DiagnosticsResponse
from mnemora.infra.embeddings.runtime import EmbeddingProviderRuntime
from mnemora.infra.sqlite.diagnostics import collect_diagnostics

router = APIRouter(tags=["system"])


@router.get("/diagnostics", response_model=DiagnosticsResponse)
def read_diagnostics(request: Request) -> DiagnosticsResponse:
    """Report SQLite configuration, integrity and extension availability."""
    settings = request.app.state.settings
    diagnostics = collect_diagnostics(
        settings.database_path,
        busy_timeout_ms=settings.sqlite_busy_timeout_ms,
    )
    runtime: EmbeddingProviderRuntime = request.app.state.embedding_runtime
    state = runtime.state()
    embeddings = diagnostics.embeddings.model_copy(
        update={
            "provider_status": state.status,
            "provider_reason": state.reason,
        }
    )
    return diagnostics.model_copy(update={"embeddings": embeddings})
