"""FastAPI application factory."""

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress

import structlog
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError

from mnemora.api.body_limit import BodyLimitMiddleware
from mnemora.api.errors import (
    storage_unavailable_exception_handler,
    unexpected_exception_handler,
    validation_exception_handler,
)
from mnemora.api.idle_shutdown import (
    IdleActivityMiddleware,
    IdleTracker,
    default_idle_shutdown,
    monitor_idle,
)
from mnemora.api.middleware import HostOriginMiddleware
from mnemora.api.routers import (
    advisor,
    capture,
    code,
    console,
    context,
    diagnostics,
    health,
    memory,
    process_audit,
    profile,
    proposals,
    ready,
    spend,
)
from mnemora.capture.models import MAX_BATCH_BYTES
from mnemora.config.settings import Settings, get_settings
from mnemora.embeddings.ports import EmbeddingProvider
from mnemora.infra.embeddings.runtime import EmbeddingProviderRuntime
from mnemora.infra.embeddings.vector_store_health import VectorStoreAvailability
from mnemora.infra.sqlite.migrations import initialize_database
from mnemora.logging import configure_logging
from mnemora.memory.errors import MemoryStorageUnavailableError
from mnemora.process_audit.models import (
    MAX_PROCESS_AUDIT_REQUEST_BYTES as MAX_PROCESS_AUDIT_BODY_BYTES,
)
from mnemora.spend.models import MAX_BATCH_BYTES as MAX_SPEND_BATCH_BYTES

logger = structlog.get_logger("mnemora.api.app")
BODY_LIMITS: dict[str, int] = {
    "/v1/capture/events": MAX_BATCH_BYTES,
    "/v1/spend": MAX_SPEND_BATCH_BYTES,
    "/v1/audit/process/findings": MAX_PROCESS_AUDIT_BODY_BYTES,
    "/v1/audit/process/pending": MAX_PROCESS_AUDIT_BODY_BYTES,
}


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Run the idle shutdown monitor for the lifetime of the application."""
    tracker: IdleTracker | None = app.state.idle_tracker
    task: asyncio.Task[None] | None = None
    if tracker is not None:
        task = asyncio.create_task(
            monitor_idle(
                tracker,
                timeout_seconds=app.state.settings.idle_shutdown_seconds,
                shutdown=app.state.idle_shutdown,
            )
        )
        app.state.idle_task = task
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            app.state.idle_task = None
        app.state.embedding_runtime.close()


def create_app(
    settings: Settings | None = None,
    *,
    idle_clock: Callable[[], float] | None = None,
    idle_shutdown: Callable[[], None] | None = None,
    embedding_provider_factory: Callable[[], EmbeddingProvider | None] | None = None,
) -> FastAPI:
    """Build the FastAPI application, migrate the database and wire routers."""
    config = settings or get_settings()
    configure_logging(config.log_level)

    state = initialize_database(
        config.database_path,
        busy_timeout_ms=config.sqlite_busy_timeout_ms,
    )
    logger.info(
        "database.migrated",
        path=str(config.database_path),
        applied=state.applied_count,
        latest_version=state.latest_version,
    )
    if config.api_token is None:
        logger.warning(
            "api.unauthenticated",
            detail=(
                "MNEMORA_API_TOKEN is not set; the API accepts unauthenticated requests. "
                "Keep it bound to 127.0.0.1 and configure a token before exposing it."
            ),
        )

    app = FastAPI(title=config.app_name, version=config.version, lifespan=_lifespan)
    app.add_middleware(BodyLimitMiddleware, limits=BODY_LIMITS)
    app.state.idle_task = None
    app.state.idle_tracker = None
    if config.idle_shutdown_seconds > 0:
        tracker = IdleTracker(clock=idle_clock or time.monotonic)
        app.state.idle_tracker = tracker
        app.state.idle_shutdown = idle_shutdown or default_idle_shutdown
        app.add_middleware(IdleActivityMiddleware, tracker=tracker)
    app.add_middleware(HostOriginMiddleware, allowed_hosts=config.allowed_hosts)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(MemoryStorageUnavailableError, storage_unavailable_exception_handler)
    app.add_exception_handler(Exception, unexpected_exception_handler)
    app.state.settings = config
    app.state.embedding_runtime = EmbeddingProviderRuntime(factory=embedding_provider_factory)
    app.state.vector_store_availability = VectorStoreAvailability()
    app.state.version = config.version
    app.state.started_at = time.monotonic()
    app.state.ready_clock = time.monotonic
    app.state.ready_log_times = {}
    app.include_router(health.router)
    app.include_router(ready.router)
    app.include_router(diagnostics.router)
    app.include_router(proposals.router)
    app.include_router(memory.router)
    app.include_router(code.router)
    app.include_router(advisor.router)
    app.include_router(profile.router)
    app.include_router(context.router)
    app.include_router(capture.router)
    app.include_router(spend.router)
    app.include_router(process_audit.router)
    app.include_router(console.router)
    return app
