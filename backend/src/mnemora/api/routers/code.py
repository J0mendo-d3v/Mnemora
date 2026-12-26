"""HTTP adapters for `/v1/projects/{project_id}/code` endpoints (S10-S13)."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Annotated, Any, Literal

import structlog
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from starlette.exceptions import HTTPException as StarletteHTTPException

from mnemora.api.auth import (
    AUTH_ERROR_RESPONSES,
    get_effective_tenant,
    require_api_token,
)
from mnemora.api.code_schemas import (
    CodeErrorFileModel,
    CodeEvidenceValidateRequest,
    CodeEvidenceValidationModel,
    CodeExploreRequest,
    CodeExploreResponseModel,
    CodeFreshnessModel,
    CodeGraphResponseModel,
    CodeGuideRequest,
    CodeGuideResponseModel,
    CodeImpactResponseModel,
    CodeIndexRunResponseModel,
    CodeProjectRegistrationRequest,
    CodeProjectResponseModel,
    CodeRunSummaryModel,
    CodeSearchResponseModel,
    CodeSkippedEntryModel,
    CodeStatusResponseModel,
    CodeSymbolResponseModel,
    _run_counts_model,
)
from mnemora.api.dependencies import CodeServices, get_code_services
from mnemora.api.errors import request_log_context
from mnemora.api.schemas import ErrorResponse
from mnemora.code_intel.discovery import ProjectTooLargeError
from mnemora.code_intel.evidence import EvidenceTokenService
from mnemora.code_intel.explore import ExploreQuery
from mnemora.code_intel.guide import GuideQuery
from mnemora.code_intel.indexer import (
    IndexRootDiscoveryError,
    IndexRunBusyError,
    IndexRunResult,
)
from mnemora.code_intel.kinds import Language, SymbolKind
from mnemora.code_intel.paths import validate_relative_path
from mnemora.code_intel.query_ports import (
    DEFAULT_UNRESOLVED_LIMIT,
    HARD_MAX_UNRESOLVED_LIMIT,
    CodeQueryValidationError,
    freshness_info,
)
from mnemora.code_intel.registration import RegisteredProject
from mnemora.code_intel.search_ranking import MAX_SEARCH_QUERY_CHARS
from mnemora.memory.errors import MemoryStorageUnavailableError

logger = structlog.get_logger("mnemora.api.routers.code")


class _CodeAPIRoute(APIRoute):
    """Map unexpected code-endpoint failures to a generic logged 500 body."""

    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()
        route_name = self.name

        async def handler(request: Request) -> Response:
            try:
                return await original(request)
            except (
                StarletteHTTPException,
                RequestValidationError,
                MemoryStorageUnavailableError,
            ):
                raise
            except Exception as exc:
                logger.exception(
                    "code_endpoint_internal_error",
                    error_type=type(exc).__name__,
                    **request_log_context(request, route_name=route_name),
                )
                return JSONResponse(status_code=500, content={"detail": "internal error"})

        return handler


router = APIRouter(
    prefix="/v1/projects/{project_id}/code",
    tags=["code"],
    route_class=_CodeAPIRoute,
    dependencies=[Depends(require_api_token)],
)

CodeServicesDep = Annotated[CodeServices, Depends(get_code_services)]
EffectiveTenant = Annotated[str, Depends(get_effective_tenant)]
SymbolIdQuery = Annotated[str | None, Query(min_length=1)]
QualifiedNameQuery = Annotated[str | None, Query(min_length=1)]
DirectionQuery = Annotated[Literal["outgoing", "incoming", "both"], Query()]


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
    404: {"model": ErrorResponse, "description": "Project or symbol not found"},
    422: {"model": ErrorResponse, "description": "Invalid input, bound or root"},
    409: {"model": ErrorResponse, "description": "Code index run already active"},
    500: {"model": ErrorResponse, "description": "Internal error"},
    503: _storage_unavailable_response(),
}


def _load_project(services: CodeServices, project_id: str, tenant_id: str) -> RegisteredProject:
    project = services.load_project(tenant_id, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="project not found")
    return project


def _validated_path_prefix(path_prefix: str | None) -> str | None:
    if path_prefix is None:
        return None
    if not path_prefix.strip():
        raise HTTPException(status_code=422, detail="path_prefix must not be blank")
    try:
        validate_relative_path(path_prefix)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"invalid path_prefix: {exc}") from exc
    return path_prefix


def _run_response(
    services: CodeServices, project: RegisteredProject, result: IndexRunResult
) -> CodeIndexRunResponseModel:
    fresh = freshness_info(services.freshness.check(project))
    return CodeIndexRunResponseModel(
        run_id=result.run_id,
        tenant_id=result.tenant_id,
        project_id=result.project_id,
        kind=result.kind,
        status=result.status,
        started_at=result.started_at,
        finished_at=result.finished_at,
        duration_ms=round(result.duration_ms),
        counts=_run_counts_model(result.counts),
        error_summary=result.error_summary,
        error_files=[
            CodeErrorFileModel(path=path, status=status) for path, status in result.error_files
        ],
        skipped=[
            CodeSkippedEntryModel(path=entry.relative_path, reason=entry.reason.value)
            for entry in result.skipped_entries
        ],
        freshness=CodeFreshnessModel.model_validate(fresh),
    )


def _graph_error(exc: CodeQueryValidationError) -> HTTPException:
    return HTTPException(status_code=422, detail=str(exc))


@router.put(
    "",
    response_model=CodeProjectResponseModel,
    responses=ERROR_RESPONSES,
)
def register_code_project(
    project_id: Annotated[str, Path(min_length=1)],
    payload: CodeProjectRegistrationRequest,
    services: CodeServicesDep,
    tenant_id: EffectiveTenant,
) -> CodeProjectResponseModel:
    """Register or update the authorized project root (canonicalized per D5)."""
    try:
        project = services.registration.register(
            tenant_id=tenant_id,
            project_id=project_id,
            root=payload.root,
            languages=tuple(payload.languages or ()),
            extra_ignores=tuple(payload.extra_ignores or ()),
        )
        now = services.clock.now().isoformat()
        fresh = services.save_project_and_check(project, now=now)
    except ProjectTooLargeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except OSError as exc:
        logger.warning(
            "code_project_registration_failed",
            error_type=type(exc).__name__,
        )
        raise HTTPException(
            status_code=422, detail="authorized project root cannot be read"
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return CodeProjectResponseModel(
        tenant_id=project.tenant_id,
        project_id=project.project_id,
        canonical_root=project.canonical_root,
        languages=list(project.languages),
        extra_ignores=list(project.extra_ignores),
        freshness=CodeFreshnessModel.model_validate(freshness_info(fresh)),
    )


@router.post(
    "/index",
    response_model=CodeIndexRunResponseModel,
    responses=ERROR_RESPONSES,
)
def index_code_project(
    project_id: Annotated[str, Path(min_length=1)],
    services: CodeServicesDep,
    tenant_id: EffectiveTenant,
) -> CodeIndexRunResponseModel:
    """Run a full index rebuild of the registered project root."""
    project = _load_project(services, project_id, tenant_id)
    try:
        result = services.indexer.index(project)
    except IndexRunBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except IndexRootDiscoveryError as exc:
        raise HTTPException(
            status_code=422, detail="authorized project root cannot be listed"
        ) from exc
    except ProjectTooLargeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _run_response(services, project, result)


@router.post(
    "/sync",
    response_model=CodeIndexRunResponseModel,
    responses=ERROR_RESPONSES,
)
def sync_code_project(
    project_id: Annotated[str, Path(min_length=1)],
    services: CodeServicesDep,
    tenant_id: EffectiveTenant,
) -> CodeIndexRunResponseModel:
    """Run an incremental content-hash driven sync synchronously."""
    project = _load_project(services, project_id, tenant_id)
    try:
        result = services.indexer.sync(project)
    except IndexRunBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except IndexRootDiscoveryError as exc:
        raise HTTPException(
            status_code=422, detail="authorized project root cannot be listed"
        ) from exc
    except ProjectTooLargeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _run_response(services, project, result)


@router.get(
    "/status",
    response_model=CodeStatusResponseModel,
    responses=ERROR_RESPONSES,
)
def get_code_status(
    project_id: Annotated[str, Path(min_length=1)],
    services: CodeServicesDep,
    tenant_id: EffectiveTenant,
) -> CodeStatusResponseModel:
    """Return freshness counts plus the last index/sync run."""
    project = _load_project(services, project_id, tenant_id)
    fresh = freshness_info(services.freshness.check(project))
    last_run = (
        None if fresh.last_run is None else CodeRunSummaryModel.model_validate(fresh.last_run)
    )
    return CodeStatusResponseModel(
        tenant_id=project.tenant_id,
        project_id=project.project_id,
        canonical_root=project.canonical_root,
        languages=list(project.languages),
        extra_ignores=list(project.extra_ignores),
        freshness=CodeFreshnessModel.model_validate(fresh),
        last_run=last_run,
    )


@router.get(
    "/search",
    response_model=CodeSearchResponseModel,
    responses=ERROR_RESPONSES,
)
def search_code_symbols(
    project_id: Annotated[str, Path(min_length=1)],
    services: CodeServicesDep,
    q: Annotated[str, Query(min_length=1, max_length=MAX_SEARCH_QUERY_CHARS)],
    tenant_id: EffectiveTenant,
    kind: Annotated[list[SymbolKind] | None, Query()] = None,
    language: Language | None = None,
    path_prefix: Annotated[str | None, Query(max_length=512)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CodeSearchResponseModel:
    """Search indexed symbols with BM25 and kind/language/path filters."""
    project = _load_project(services, project_id, tenant_id)
    checked_prefix = _validated_path_prefix(path_prefix)
    try:
        result = services.query.search(
            project,
            query=q,
            kinds=tuple(kind or ()),
            language=language,
            path_prefix=checked_prefix,
            limit=limit,
            offset=offset,
        )
    except CodeQueryValidationError as exc:
        raise _graph_error(exc) from exc
    return CodeSearchResponseModel.model_validate(result)


@router.get(
    "/symbol",
    response_model=CodeSymbolResponseModel,
    responses=ERROR_RESPONSES,
)
def get_code_symbol(
    project_id: Annotated[str, Path(min_length=1)],
    services: CodeServicesDep,
    tenant_id: EffectiveTenant,
    symbol_id: SymbolIdQuery = None,
    qualified_name: QualifiedNameQuery = None,
    unresolved_limit: Annotated[
        int, Query(ge=1, le=HARD_MAX_UNRESOLVED_LIMIT)
    ] = DEFAULT_UNRESOLVED_LIMIT,
) -> CodeSymbolResponseModel:
    """Return one symbol definition by id or qualified name."""
    project = _load_project(services, project_id, tenant_id)
    try:
        result = services.query.symbol(
            project,
            symbol_id=symbol_id,
            qualified_name=qualified_name,
            unresolved_limit=unresolved_limit,
        )
    except CodeQueryValidationError as exc:
        raise _graph_error(exc) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="symbol not found")
    return CodeSymbolResponseModel.model_validate(result)


@router.get(
    "/callers",
    response_model=CodeGraphResponseModel,
    responses=ERROR_RESPONSES,
)
def get_code_callers(
    project_id: Annotated[str, Path(min_length=1)],
    services: CodeServicesDep,
    tenant_id: EffectiveTenant,
    symbol_id: SymbolIdQuery = None,
    qualified_name: QualifiedNameQuery = None,
    max_depth: Annotated[int, Query(ge=0, le=4)] = 2,
    max_nodes: Annotated[int, Query(ge=1, le=500)] = 200,
    max_edges: Annotated[int, Query(ge=1, le=1000)] = 500,
    unresolved_limit: Annotated[
        int, Query(ge=1, le=HARD_MAX_UNRESOLVED_LIMIT)
    ] = DEFAULT_UNRESOLVED_LIMIT,
) -> CodeGraphResponseModel:
    """Return bounded direct and transitive callers via incoming CALLS edges."""
    project = _load_project(services, project_id, tenant_id)
    try:
        result = services.query.callers(
            project,
            symbol_id=symbol_id,
            qualified_name=qualified_name,
            max_depth=max_depth,
            max_nodes=max_nodes,
            max_edges=max_edges,
            unresolved_limit=unresolved_limit,
        )
    except CodeQueryValidationError as exc:
        raise _graph_error(exc) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="symbol not found")
    return CodeGraphResponseModel.model_validate(result)


@router.get(
    "/callees",
    response_model=CodeGraphResponseModel,
    responses=ERROR_RESPONSES,
)
def get_code_callees(
    project_id: Annotated[str, Path(min_length=1)],
    services: CodeServicesDep,
    tenant_id: EffectiveTenant,
    symbol_id: SymbolIdQuery = None,
    qualified_name: QualifiedNameQuery = None,
    max_depth: Annotated[int, Query(ge=0, le=4)] = 2,
    max_nodes: Annotated[int, Query(ge=1, le=500)] = 200,
    max_edges: Annotated[int, Query(ge=1, le=1000)] = 500,
    unresolved_limit: Annotated[
        int, Query(ge=1, le=HARD_MAX_UNRESOLVED_LIMIT)
    ] = DEFAULT_UNRESOLVED_LIMIT,
) -> CodeGraphResponseModel:
    """Return bounded direct and transitive callees via outgoing CALLS edges."""
    project = _load_project(services, project_id, tenant_id)
    try:
        result = services.query.callees(
            project,
            symbol_id=symbol_id,
            qualified_name=qualified_name,
            max_depth=max_depth,
            max_nodes=max_nodes,
            max_edges=max_edges,
            unresolved_limit=unresolved_limit,
        )
    except CodeQueryValidationError as exc:
        raise _graph_error(exc) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="symbol not found")
    return CodeGraphResponseModel.model_validate(result)


@router.get(
    "/dependencies",
    response_model=CodeGraphResponseModel,
    responses=ERROR_RESPONSES,
)
def get_code_dependencies(
    project_id: Annotated[str, Path(min_length=1)],
    services: CodeServicesDep,
    tenant_id: EffectiveTenant,
    symbol_id: SymbolIdQuery = None,
    qualified_name: QualifiedNameQuery = None,
    direction: DirectionQuery = "outgoing",
    max_depth: Annotated[int, Query(ge=0, le=4)] = 2,
    max_nodes: Annotated[int, Query(ge=1, le=500)] = 200,
    max_edges: Annotated[int, Query(ge=1, le=1000)] = 500,
    unresolved_limit: Annotated[
        int, Query(ge=1, le=HARD_MAX_UNRESOLVED_LIMIT)
    ] = DEFAULT_UNRESOLVED_LIMIT,
) -> CodeGraphResponseModel:
    """Return bounded module-to-module IMPORTS/EXPORTS dependencies."""
    project = _load_project(services, project_id, tenant_id)
    try:
        result = services.query.dependencies(
            project,
            symbol_id=symbol_id,
            qualified_name=qualified_name,
            direction=direction,
            max_depth=max_depth,
            max_nodes=max_nodes,
            max_edges=max_edges,
            unresolved_limit=unresolved_limit,
        )
    except CodeQueryValidationError as exc:
        raise _graph_error(exc) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="symbol not found")
    return CodeGraphResponseModel.model_validate(result)


@router.get(
    "/inheritance",
    response_model=CodeGraphResponseModel,
    responses=ERROR_RESPONSES,
)
def get_code_inheritance(
    project_id: Annotated[str, Path(min_length=1)],
    services: CodeServicesDep,
    tenant_id: EffectiveTenant,
    symbol_id: SymbolIdQuery = None,
    qualified_name: QualifiedNameQuery = None,
    direction: DirectionQuery = "both",
    max_depth: Annotated[int, Query(ge=0, le=4)] = 2,
    max_nodes: Annotated[int, Query(ge=1, le=500)] = 200,
    max_edges: Annotated[int, Query(ge=1, le=1000)] = 500,
    unresolved_limit: Annotated[
        int, Query(ge=1, le=HARD_MAX_UNRESOLVED_LIMIT)
    ] = DEFAULT_UNRESOLVED_LIMIT,
) -> CodeGraphResponseModel:
    """Return bounded EXTENDS relations in the requested direction(s)."""
    project = _load_project(services, project_id, tenant_id)
    try:
        result = services.query.inheritance(
            project,
            symbol_id=symbol_id,
            qualified_name=qualified_name,
            direction=direction,
            max_depth=max_depth,
            max_nodes=max_nodes,
            max_edges=max_edges,
            unresolved_limit=unresolved_limit,
        )
    except CodeQueryValidationError as exc:
        raise _graph_error(exc) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="symbol not found")
    return CodeGraphResponseModel.model_validate(result)


@router.get(
    "/implementations",
    response_model=CodeGraphResponseModel,
    responses=ERROR_RESPONSES,
)
def get_code_implementations(
    project_id: Annotated[str, Path(min_length=1)],
    services: CodeServicesDep,
    tenant_id: EffectiveTenant,
    symbol_id: SymbolIdQuery = None,
    qualified_name: QualifiedNameQuery = None,
    direction: DirectionQuery = "both",
    max_depth: Annotated[int, Query(ge=0, le=4)] = 2,
    max_nodes: Annotated[int, Query(ge=1, le=500)] = 200,
    max_edges: Annotated[int, Query(ge=1, le=1000)] = 500,
    unresolved_limit: Annotated[
        int, Query(ge=1, le=HARD_MAX_UNRESOLVED_LIMIT)
    ] = DEFAULT_UNRESOLVED_LIMIT,
) -> CodeGraphResponseModel:
    """Return bounded IMPLEMENTS relations in the requested direction(s)."""
    project = _load_project(services, project_id, tenant_id)
    try:
        result = services.query.implementations(
            project,
            symbol_id=symbol_id,
            qualified_name=qualified_name,
            direction=direction,
            max_depth=max_depth,
            max_nodes=max_nodes,
            max_edges=max_edges,
            unresolved_limit=unresolved_limit,
        )
    except CodeQueryValidationError as exc:
        raise _graph_error(exc) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="symbol not found")
    return CodeGraphResponseModel.model_validate(result)


@router.get(
    "/neighborhood",
    response_model=CodeGraphResponseModel,
    responses=ERROR_RESPONSES,
)
def get_code_neighborhood(
    project_id: Annotated[str, Path(min_length=1)],
    services: CodeServicesDep,
    tenant_id: EffectiveTenant,
    symbol_id: SymbolIdQuery = None,
    qualified_name: QualifiedNameQuery = None,
    direction: DirectionQuery = "both",
    max_depth: Annotated[int, Query(ge=0, le=4)] = 2,
    max_nodes: Annotated[int, Query(ge=1, le=500)] = 200,
    max_edges: Annotated[int, Query(ge=1, le=1000)] = 500,
    unresolved_limit: Annotated[
        int, Query(ge=1, le=HARD_MAX_UNRESOLVED_LIMIT)
    ] = DEFAULT_UNRESOLVED_LIMIT,
) -> CodeGraphResponseModel:
    """Return bounded neighborhood relations of a symbol in both directions."""
    project = _load_project(services, project_id, tenant_id)
    try:
        result = services.query.neighborhood(
            project,
            symbol_id=symbol_id,
            qualified_name=qualified_name,
            direction=direction,
            max_depth=max_depth,
            max_nodes=max_nodes,
            max_edges=max_edges,
            unresolved_limit=unresolved_limit,
        )
    except CodeQueryValidationError as exc:
        raise _graph_error(exc) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="symbol not found")
    return CodeGraphResponseModel.model_validate(result)


@router.get(
    "/impact",
    response_model=CodeImpactResponseModel,
    responses=ERROR_RESPONSES,
)
def get_code_impact(
    project_id: Annotated[str, Path(min_length=1)],
    services: CodeServicesDep,
    tenant_id: EffectiveTenant,
    symbol_id: SymbolIdQuery = None,
    qualified_name: QualifiedNameQuery = None,
    max_depth: Annotated[int, Query(ge=0, le=4)] = 2,
    max_nodes: Annotated[int, Query(ge=1, le=500)] = 200,
    max_edges: Annotated[int, Query(ge=1, le=1000)] = 500,
    unresolved_limit: Annotated[
        int, Query(ge=1, le=HARD_MAX_UNRESOLVED_LIMIT)
    ] = DEFAULT_UNRESOLVED_LIMIT,
) -> CodeImpactResponseModel:
    """Return bounded direct/transitive impact plus unresolved refs and assumptions."""
    project = _load_project(services, project_id, tenant_id)
    try:
        result = services.query.impact(
            project,
            symbol_id=symbol_id,
            qualified_name=qualified_name,
            max_depth=max_depth,
            max_nodes=max_nodes,
            max_edges=max_edges,
            unresolved_limit=unresolved_limit,
        )
    except CodeQueryValidationError as exc:
        raise _graph_error(exc) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="symbol not found")
    return CodeImpactResponseModel.model_validate(result)


@router.post(
    "/explore",
    response_model=CodeExploreResponseModel,
    responses=ERROR_RESPONSES,
)
def explore_code(
    project_id: Annotated[str, Path(min_length=1)],
    payload: CodeExploreRequest,
    services: CodeServicesDep,
    tenant_id: EffectiveTenant,
) -> CodeExploreResponseModel:
    """Return a bounded structured context package for a code query (S11)."""
    project = _load_project(services, project_id, tenant_id)
    query = ExploreQuery(
        query=payload.query,
        focus_symbols=tuple(payload.focus_symbols),
        focus_paths=tuple(payload.focus_paths),
        max_depth=payload.max_depth,
        max_nodes=payload.max_nodes,
        max_edges=payload.max_edges,
        unresolved_limit=payload.unresolved_limit,
        max_snippets=payload.max_snippets,
        max_snippet_lines=payload.max_snippet_lines,
        max_chars=payload.max_chars,
        max_bytes=payload.max_bytes,
    )
    try:
        result = services.explore.explore(project, query)
    except CodeQueryValidationError as exc:
        raise _graph_error(exc) from exc
    return CodeExploreResponseModel.model_validate(result)


@router.post(
    "/guide",
    response_model=CodeGuideResponseModel,
    responses=ERROR_RESPONSES,
)
def guide_code(
    project_id: Annotated[str, Path(min_length=1)],
    payload: CodeGuideRequest,
    services: CodeServicesDep,
    tenant_id: EffectiveTenant,
) -> CodeGuideResponseModel:
    """Return a compact budgeted code guide for an agent intent (S4)."""
    project = _load_project(services, project_id, tenant_id)
    query = GuideQuery(intent=payload.intent, max_bytes=payload.max_bytes)
    try:
        result = services.guide_service().guide(project, query)
    except CodeQueryValidationError as exc:
        raise _graph_error(exc) from exc
    return CodeGuideResponseModel.model_validate(result)


@router.post(
    "/evidence/validate",
    response_model=CodeEvidenceValidationModel,
    responses=ERROR_RESPONSES,
)
def validate_code_evidence(
    project_id: Annotated[str, Path(min_length=1)],
    payload: CodeEvidenceValidateRequest,
    services: CodeServicesDep,
    tenant_id: EffectiveTenant,
) -> CodeEvidenceValidationModel:
    """Revalidate a portable evidence token against the current project files (S6)."""
    project = _load_project(services, project_id, tenant_id)
    service = EvidenceTokenService(file_system=services.file_system)
    return CodeEvidenceValidationModel.model_validate(service.validate(project, payload.token))
