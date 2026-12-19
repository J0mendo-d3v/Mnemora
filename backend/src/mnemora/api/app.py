"""FastAPI application factory."""

import time

import structlog
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError

from mnemora.api.body_limit import BodyLimitMiddleware
from mnemora.api.errors import (
    storage_unavailable_exception_handler,
    unexpected_exception_handler,
    validation_exception_handler,
)
from mnemora.api.routers import (
    advisor,
    capture,
    code,
    console,
    context,
    diagnostics,
    health,
    memory,
    profile,
    ready,
)
from mnemora.capture.models import MAX_BATCH_BYTES
from mnemora.config.settings import Settings, get_settings
from mnemora.infra.sqlite.migrations import initialize_database
from mnemora.logging import configure_logging
from mnemora.memory.errors import MemoryStorageUnavailableError

logger = structlog.get_logger("mnemora.api.app")
BODY_LIMITS: dict[str, int] = {"/v1/capture/events": MAX_BATCH_BYTES}


def create_app(settings: Settings | None = None) -> FastAPI:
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

    app = FastAPI(title=config.app_name, version=config.version)
    app.add_middleware(BodyLimitMiddleware, limits=BODY_LIMITS)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(MemoryStorageUnavailableError, storage_unavailable_exception_handler)
    app.add_exception_handler(Exception, unexpected_exception_handler)
    app.state.settings = config
    app.state.version = config.version
    app.state.started_at = time.monotonic()
    app.state.ready_clock = time.monotonic
    app.state.ready_log_times = {}
    app.include_router(health.router)
    app.include_router(ready.router)
    app.include_router(diagnostics.router)
    app.include_router(memory.router)
    app.include_router(code.router)
    app.include_router(advisor.router)
    app.include_router(profile.router)
    app.include_router(context.router)
    app.include_router(capture.router)
    app.include_router(console.router)
    return app
