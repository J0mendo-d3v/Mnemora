"""HTTP adapter for `GET /ready` database and migration readiness checks."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import discover_migrations, read_migration_state

RETRY_AFTER_SECONDS = "1"


class ReadyResponse(BaseModel):
    """Readiness payload when the database and migrations are healthy."""

    status: Literal["ready"] = "ready"
    migrations: int


class NotReadyResponse(BaseModel):
    """Readiness payload when the database or migrations are unavailable."""

    status: Literal["not_ready"] = "not_ready"
    reason: Literal["database", "migrations"]


router = APIRouter(tags=["system"])


def _not_ready(reason: Literal["database", "migrations"]) -> JSONResponse:
    body = NotReadyResponse(status="not_ready", reason=reason)
    return JSONResponse(
        status_code=503,
        content=body.model_dump(),
        headers={"Retry-After": RETRY_AFTER_SECONDS},
    )


def _migrations_ready(applied_count: int, latest_version: int | None) -> bool:
    try:
        expected = discover_migrations()
    except Exception:
        return False
    if not expected:
        return False
    return applied_count == len(expected) and latest_version == expected[-1].version


def _load_state(settings: Any) -> tuple[int, int | None]:
    connection = connect(
        settings.database_path,
        busy_timeout_ms=settings.sqlite_busy_timeout_ms,
        check_same_thread=False,
    )
    try:
        connection.execute("SELECT 1").fetchone()
        state = read_migration_state(connection)
        return state.applied_count, state.latest_version
    finally:
        connection.close()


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
        applied_count, latest_version = _load_state(settings)
    except Exception:
        return _not_ready("database")
    if not _migrations_ready(applied_count, latest_version):
        return _not_ready("migrations")
    return ReadyResponse(status="ready", migrations=applied_count)
