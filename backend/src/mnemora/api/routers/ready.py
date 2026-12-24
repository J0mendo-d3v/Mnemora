"""HTTP adapter for `GET /ready` database and migration readiness checks."""

from __future__ import annotations

from typing import Any, Literal

import structlog
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import discover_migrations, read_migration_state

RETRY_AFTER_SECONDS = "1"
READY_LOG_INTERVAL_SECONDS = 30.0

logger = structlog.get_logger("mnemora.api.ready")

NotReadyReason = Literal["database", "migrations"]


class SchemaMigrationsMissingError(RuntimeError):
    """Raised when the schema_migrations table is absent or empty."""


class MigrationVersionMismatchError(RuntimeError):
    """Raised when applied migrations differ from the packaged migrations."""


class ReadyResponse(BaseModel):
    """Readiness payload when the database and migrations are healthy."""

    status: Literal["ready"] = "ready"
    migrations: int
    human_credential: str | None = None


class NotReadyResponse(BaseModel):
    """Readiness payload when the database or migrations are unavailable."""

    status: Literal["not_ready"] = "not_ready"
    reason: NotReadyReason


router = APIRouter(tags=["system"])


def _log_not_ready(request: Request, *, reason: NotReadyReason, error_class: str) -> None:
    clock = request.app.state.ready_clock
    logged_at = request.app.state.ready_log_times
    now = clock()
    key = (reason, error_class)
    previous = logged_at.get(key)
    if previous is not None and now - previous < READY_LOG_INTERVAL_SECONDS:
        return
    logged_at[key] = now
    logger.warning("ready.not_ready", reason=reason, error_class=error_class)


def _not_ready(
    request: Request,
    *,
    reason: NotReadyReason,
    error_class: str,
) -> JSONResponse:
    _log_not_ready(request, reason=reason, error_class=error_class)
    body = NotReadyResponse(status="not_ready", reason=reason)
    return JSONResponse(
        status_code=503,
        content=body.model_dump(),
        headers={"Retry-After": RETRY_AFTER_SECONDS},
    )


def _migration_read_reason(exc: Exception) -> NotReadyReason:
    if isinstance(exc, (SchemaMigrationsMissingError, MigrationVersionMismatchError)):
        return "migrations"
    if isinstance(exc, (ValueError, TypeError)):
        return "migrations"
    message = str(exc).lower()
    if message.startswith(("no such column", "no such table")):
        return "migrations"
    return "database"


def _verify_migrations(applied_count: int, latest_version: int | None) -> int:
    if applied_count == 0 and latest_version is None:
        raise SchemaMigrationsMissingError("schema_migrations is missing or empty")
    expected = discover_migrations()
    if not expected:
        raise MigrationVersionMismatchError("packaged migrations are missing")
    if applied_count != len(expected) or latest_version != expected[-1].version:
        raise MigrationVersionMismatchError("applied migrations are out of date")
    return applied_count


def _open_ready_connection(settings: Any) -> Any:
    connection = connect(
        settings.database_path,
        busy_timeout_ms=settings.sqlite_busy_timeout_ms,
        check_same_thread=False,
    )
    try:
        connection.execute("SELECT 1").fetchone()
    except Exception:
        connection.close()
        raise
    return connection


def _storage_response_definition() -> dict[str, Any]:
    return {
        "model": NotReadyResponse,
        "description": "Database or packaged migrations are not ready",
        "headers": {
            "Retry-After": {
                "description": "Seconds to wait before retrying the request",
                "schema": {"type": "integer", "example": 1},
            }
        },
    }


@router.get(
    "/ready",
    response_model=ReadyResponse,
    responses={503: _storage_response_definition()},
)
def read_ready(request: Request) -> ReadyResponse | JSONResponse:
    """Check the database connection and that migrations match the package."""
    settings = request.app.state.settings
    try:
        connection = _open_ready_connection(settings)
    except Exception as exc:
        return _not_ready(request, reason="database", error_class=type(exc).__name__)
    try:
        try:
            state = read_migration_state(connection)
        except Exception as exc:
            return _not_ready(
                request,
                reason=_migration_read_reason(exc),
                error_class=type(exc).__name__,
            )
    finally:
        connection.close()
    try:
        applied_count = _verify_migrations(state.applied_count, state.latest_version)
    except Exception as exc:
        return _not_ready(request, reason="migrations", error_class=type(exc).__name__)
    human_credential = "not configured" if settings.human_token is None else None
    return ReadyResponse(
        status="ready",
        migrations=applied_count,
        human_credential=human_credential,
    )
