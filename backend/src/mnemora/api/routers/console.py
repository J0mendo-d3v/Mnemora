"""HTTP adapters for the read-only `/v1/console` API (Phase 6, D1; S1, S2)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request

from mnemora.api.auth import AUTH_ERROR_RESPONSES, get_effective_tenant, require_api_token
from mnemora.api.console_schemas import (
    ConsoleDiagnosticsModel,
    ConsoleEvaluationResponse,
    ConsoleFreshnessModel,
    ConsoleHealthModel,
    ConsoleLanguageFilesModel,
    ConsoleMemoryListResponse,
    ConsoleMemorySummary,
    ConsoleOverviewResponse,
    ConsoleProjectIndexResponse,
    ConsoleProjectListResponse,
    ConsoleProjectSummary,
    ConsoleReadinessModel,
)
from mnemora.api.dependencies import CodeServices, get_code_services
from mnemora.api.errors import SanitizedErrorAPIRoute
from mnemora.api.routers.ready import (
    _migration_read_reason,
    _open_ready_connection,
    _verify_migrations,
)
from mnemora.api.schemas import ErrorResponse
from mnemora.code_intel.query_ports import freshness_info
from mnemora.config.settings import Settings
from mnemora.console.evaluation import load_latest_evaluation_report
from mnemora.console.limits import (
    DEFAULT_CONSOLE_LIST_LIMIT,
    MAX_CONSOLE_FRESHNESS_REASONS,
    MAX_CONSOLE_LIST_OFFSET,
    MAX_CONSOLE_MEMORIES_LIMIT,
    MAX_CONSOLE_PROJECT_ID_CHARS,
    MAX_CONSOLE_PROJECTS_LIMIT,
)
from mnemora.core.health import build_health_response
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.console_queries import SqliteConsoleQueries
from mnemora.infra.sqlite.migrations import read_migration_state
from mnemora.memory.enums import MemoryState, MemoryType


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
    404: {"model": ErrorResponse, "description": "Resource not found in scope"},
    422: {"model": ErrorResponse, "description": "Invalid query or path parameter"},
    500: {"model": ErrorResponse, "description": "Internal error"},
    503: _storage_unavailable_response(),
}


@dataclass(frozen=True)
class ConsoleServices:
    """Console read queries bound to one read-only request connection."""

    queries: SqliteConsoleQueries
    settings: Settings


def get_console_services(request: Request) -> Iterator[ConsoleServices]:
    """Open one query-only SQLite connection for a console request."""
    settings: Settings = request.app.state.settings
    connection = connect(
        settings.database_path,
        busy_timeout_ms=settings.sqlite_busy_timeout_ms,
        check_same_thread=False,
    )
    try:
        connection.execute("PRAGMA query_only = ON")
        yield ConsoleServices(
            queries=SqliteConsoleQueries(connection),
            settings=settings,
        )
    finally:
        connection.close()


router = APIRouter(
    prefix="/v1/console",
    tags=["console"],
    route_class=SanitizedErrorAPIRoute,
    dependencies=[Depends(require_api_token)],
)

ConsoleServicesDep = Annotated[ConsoleServices, Depends(get_console_services)]
CodeServicesDep = Annotated[CodeServices, Depends(get_code_services)]
EffectiveTenant = Annotated[str, Depends(get_effective_tenant)]


def _readiness_summary(settings: Settings) -> ConsoleReadinessModel:
    try:
        connection = _open_ready_connection(settings)
    except Exception:
        return ConsoleReadinessModel(status="not_ready", reason="database")
    try:
        try:
            state = read_migration_state(connection)
        except Exception as exc:
            return ConsoleReadinessModel(
                status="not_ready",
                reason=_migration_read_reason(exc),
            )
    finally:
        connection.close()
    try:
        applied = _verify_migrations(state.applied_count, state.latest_version)
    except Exception:
        return ConsoleReadinessModel(status="not_ready", reason="migrations")
    return ConsoleReadinessModel(status="ready", migrations=applied)


def _diagnostics_summary(services: ConsoleServices) -> ConsoleDiagnosticsModel | None:
    try:
        diagnostics = services.queries.diagnostics()
    except Exception:
        return None
    return ConsoleDiagnosticsModel(
        sqlite_version=diagnostics.sqlite_version,
        journal_mode=diagnostics.journal_mode,
        foreign_keys=diagnostics.foreign_keys,
        integrity_ok=diagnostics.integrity_ok,
        migrations_applied=diagnostics.migrations_applied,
        fts5_available=diagnostics.fts5_available,
        vector_extension_available=diagnostics.vector_extension_available,
        embedding_manifest_verified=diagnostics.embedding_manifest_verified,
    )


@router.get(
    "/overview",
    response_model=ConsoleOverviewResponse,
    responses=ERROR_RESPONSES,
)
def get_console_overview(
    request: Request,
    services: ConsoleServicesDep,
    tenant_id: EffectiveTenant,
) -> ConsoleOverviewResponse:
    """Return version, health, readiness, safe diagnostics and tenant counts."""
    settings = services.settings
    state = request.app.state
    health = build_health_response(version=state.version, started_at=state.started_at)
    counts = services.queries.overview_counts(tenant_id)
    evaluation = load_latest_evaluation_report(settings.resolved_evaluation_dir)
    return ConsoleOverviewResponse(
        version=state.version,
        health=ConsoleHealthModel(
            status=health.status,
            uptime_seconds=health.uptime_seconds,
        ),
        readiness=_readiness_summary(settings),
        diagnostics=_diagnostics_summary(services),
        memory_counts_by_state=counts.by_state,
        memory_counts_by_type=counts.by_type,
        memory_total=counts.total,
        capture_session_count=counts.capture_sessions,
        pending_verdict_count=counts.pending_verdicts,
        last_evaluation=(
            None
            if evaluation is None
            else ConsoleEvaluationResponse(
                schema_version=evaluation.schema_version,
                generated_at=evaluation.generated_at,
                summary=evaluation.summary,
            )
        ),
    )


@router.get(
    "/projects",
    response_model=ConsoleProjectListResponse,
    responses=ERROR_RESPONSES,
)
def list_console_projects(
    services: ConsoleServicesDep,
    tenant_id: EffectiveTenant,
    limit: Annotated[int, Query(ge=1, le=MAX_CONSOLE_PROJECTS_LIMIT)] = DEFAULT_CONSOLE_LIST_LIMIT,
    offset: Annotated[int, Query(ge=0, le=MAX_CONSOLE_LIST_OFFSET)] = 0,
) -> ConsoleProjectListResponse:
    """List known projects and their per-project counters in id order."""
    rows = services.queries.list_projects(tenant_id, limit=limit, offset=offset)
    return ConsoleProjectListResponse(
        limit=limit,
        offset=offset,
        results=[
            ConsoleProjectSummary(
                project_id=row.project_id,
                memories=row.memories,
                code_files=row.code_files,
                code_symbols=row.code_symbols,
                capture_sessions=row.capture_sessions,
                pending_verdicts=row.pending_verdicts,
            )
            for row in rows
        ],
    )


@router.get(
    "/projects/{project_id}/index",
    response_model=ConsoleProjectIndexResponse,
    responses=ERROR_RESPONSES,
)
def get_console_project_index(
    project_id: Annotated[str, Path(min_length=1, max_length=MAX_CONSOLE_PROJECT_ID_CHARS)],
    services: ConsoleServicesDep,
    code_services: CodeServicesDep,
    tenant_id: EffectiveTenant,
) -> ConsoleProjectIndexResponse:
    """Return stored code index state and freshness for one known project."""
    if not services.queries.project_exists(tenant_id, project_id):
        raise HTTPException(status_code=404, detail="project not found")
    data = services.queries.project_index(tenant_id, project_id)
    project = code_services.load_project(tenant_id, project_id)
    freshness: ConsoleFreshnessModel | None = None
    if project is not None:
        info = freshness_info(code_services.freshness.check(project))
        freshness = ConsoleFreshnessModel(
            status=info.status,
            is_current=info.is_current,
            created=info.created,
            modified=info.modified,
            deleted=info.deleted,
            unchanged=info.unchanged,
            skipped=info.skipped,
            parse_errors=info.parse_errors,
            reasons=list(info.reasons[:MAX_CONSOLE_FRESHNESS_REASONS]),
        )
    return ConsoleProjectIndexResponse(
        project_id=project_id,
        registered=project is not None,
        files=data.files,
        symbols=data.symbols,
        edges=data.edges,
        languages=[
            ConsoleLanguageFilesModel(language=item.language, files=item.files)
            for item in data.languages
        ],
        last_indexed_at=data.last_indexed_at,
        freshness=freshness,
    )


@router.get(
    "/memories",
    response_model=ConsoleMemoryListResponse,
    responses=ERROR_RESPONSES,
)
def list_console_memories(
    services: ConsoleServicesDep,
    tenant_id: EffectiveTenant,
    project_id: Annotated[
        str | None,
        Query(min_length=1, max_length=MAX_CONSOLE_PROJECT_ID_CHARS),
    ] = None,
    state: MemoryState | None = None,
    memory_type: Annotated[MemoryType | None, Query(alias="type")] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_CONSOLE_MEMORIES_LIMIT)] = DEFAULT_CONSOLE_LIST_LIMIT,
    offset: Annotated[int, Query(ge=0, le=MAX_CONSOLE_LIST_OFFSET)] = 0,
) -> ConsoleMemoryListResponse:
    """List bounded memory summaries filtered by project, state and type."""
    rows = services.queries.list_memories(
        tenant_id,
        project_id=project_id,
        state=state,
        memory_type=memory_type,
        limit=limit,
        offset=offset,
    )
    return ConsoleMemoryListResponse(
        limit=limit,
        offset=offset,
        results=[
            ConsoleMemorySummary(
                id=row.id,
                type=row.memory_type,
                state=row.state,
                summary=row.summary,
                confidence=row.confidence,
                created_at=row.created_at,
                updated_at=row.updated_at,
                project_id=row.project_id,
            )
            for row in rows
        ],
    )


@router.get(
    "/evaluation/latest",
    response_model=ConsoleEvaluationResponse,
    responses=ERROR_RESPONSES,
)
def get_console_evaluation_latest(
    request: Request,
    _tenant_id: EffectiveTenant,
) -> ConsoleEvaluationResponse:
    """Return the bounded newest evaluation report summary or 404."""
    settings: Settings = request.app.state.settings
    report = load_latest_evaluation_report(settings.resolved_evaluation_dir)
    if report is None:
        raise HTTPException(status_code=404, detail="no evaluation report")
    return ConsoleEvaluationResponse(
        schema_version=report.schema_version,
        generated_at=report.generated_at,
        summary=report.summary,
    )
