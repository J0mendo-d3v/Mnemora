"""HTTP adapters for `/v1/advisor` endpoints (S10, D8)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query

from mnemora.advisor.enums import VerdictStatus
from mnemora.advisor.errors import (
    AdvisorNotFoundError,
    AdvisorValidationError,
    InvalidVerdictTransitionError,
    ProfileChangedError,
)
from mnemora.advisor.models import AdvisorRequest, Alternative, DecisionRecord, VerdictRecord
from mnemora.api.advisor_schemas import (
    AdvisorEvaluateRequest,
    AdvisorEvaluateResponse,
    CitationModel,
    DecisionRequest,
    DecisionResponse,
    DictamenModel,
    EvaluateDiagnosticsModel,
    UnavailableChannelModel,
    VerdictListResponse,
    VerdictResponseModel,
)
from mnemora.api.auth import AUTH_ERROR_RESPONSES, get_effective_tenant, require_api_token
from mnemora.api.dependencies import AdvisorServices, get_advisor_services
from mnemora.api.errors import SanitizedErrorAPIRoute
from mnemora.api.schemas import ErrorResponse

DECISION_ACTOR = "api-user"
VERDICT_LIST_PAGE_SIZE = 100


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
    404: {"model": ErrorResponse, "description": "Verdict not found in scope"},
    409: {"model": ErrorResponse, "description": "Profile changed or verdict already decided"},
    422: {"model": ErrorResponse, "description": "Invalid input or domain rule"},
    500: {"model": ErrorResponse, "description": "Internal error"},
    503: _storage_unavailable_response(),
}


router = APIRouter(
    prefix="/v1",
    tags=["advisor"],
    route_class=SanitizedErrorAPIRoute,
    dependencies=[Depends(require_api_token)],
)

AdvisorServicesDep = Annotated[AdvisorServices, Depends(get_advisor_services)]
EffectiveTenant = Annotated[str, Depends(get_effective_tenant)]
ProjectQuery = Annotated[str, Query(min_length=1)]


@router.post(
    "/advisor/evaluate",
    response_model=AdvisorEvaluateResponse,
    responses=ERROR_RESPONSES,
)
def evaluate_advisor_question(
    payload: AdvisorEvaluateRequest,
    services: AdvisorServicesDep,
    tenant_id: EffectiveTenant,
) -> AdvisorEvaluateResponse:
    """Evaluate one question into a deterministic, persisted dictamen."""
    request = AdvisorRequest(
        tenant_id=tenant_id,
        project_id=payload.project_id,
        question=payload.question,
        alternatives=tuple(
            Alternative(id=item.id, title=item.title, description=item.description)
            for item in payload.alternatives
        ),
        impact=payload.impact,
        context_budget_bytes=payload.context_budget_bytes,
    )
    try:
        result = services.advisor.evaluate(request)
    except AdvisorValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ProfileChangedError as exc:
        raise HTTPException(status_code=409, detail="profile changed, retry") from exc
    verdict = result.verdict
    build = services.context_builder.require_last_result()
    package = build.package
    diagnostics = build.diagnostics
    return AdvisorEvaluateResponse(
        verdict_id=verdict.id,
        status=verdict.status,
        dictamen=DictamenModel.model_validate(verdict.dictamen.model_dump()),
        intervention_level=verdict.intervention_level,
        context_hash=verdict.context_hash,
        citations=[
            CitationModel.model_validate(citation.model_dump()) for citation in package.citations
        ],
        pip_version=verdict.pip_version,
        generator_id=verdict.generator_id,
        generator_version=verdict.generator_version,
        diagnostics=EvaluateDiagnosticsModel(
            channels_unavailable=[
                UnavailableChannelModel(channel=channel.channel, reason=channel.reason)
                for channel in diagnostics.channels
                if not channel.used
            ],
            scope_violations_dropped=diagnostics.scope_violations_dropped,
            truncated=package.budget.truncated,
            truncated_sections=list(package.budget.truncated_sections),
            dropped_items=package.budget.dropped_items,
        ),
    )


def _verdict_model(verdict: VerdictRecord) -> VerdictResponseModel:
    return VerdictResponseModel.model_validate(verdict.model_dump(mode="json"))


def _decision_model(decision: DecisionRecord) -> DecisionResponse:
    return DecisionResponse.model_validate(decision.model_dump(mode="json"))


def _list_verdicts(
    services: AdvisorServices,
    *,
    tenant_id: str,
    project_id: str,
    status: VerdictStatus | None,
    limit: int,
    offset: int,
) -> tuple[VerdictRecord, ...]:
    with services.unit_of_work.read() as repos:
        if status is None:
            return repos.verdicts.list_by_project(
                tenant_id=tenant_id,
                project_id=project_id,
                limit=limit,
                offset=offset,
            )
        collected: list[VerdictRecord] = []
        skipped = 0
        cursor = 0
        while len(collected) < limit:
            page = repos.verdicts.list_by_project(
                tenant_id=tenant_id,
                project_id=project_id,
                limit=VERDICT_LIST_PAGE_SIZE,
                offset=cursor,
            )
            if not page:
                break
            for record in page:
                if record.status is not status:
                    continue
                if skipped < offset:
                    skipped += 1
                    continue
                collected.append(record)
                if len(collected) == limit:
                    break
            if len(page) < VERDICT_LIST_PAGE_SIZE:
                break
            cursor += len(page)
        return tuple(collected)


@router.get(
    "/advisor/verdicts",
    response_model=VerdictListResponse,
    responses=ERROR_RESPONSES,
)
def list_advisor_verdicts(
    services: AdvisorServicesDep,
    tenant_id: EffectiveTenant,
    project_id: ProjectQuery,
    status: VerdictStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> VerdictListResponse:
    """List persisted verdicts of one project with optional status filter."""
    try:
        records = _list_verdicts(
            services,
            tenant_id=tenant_id,
            project_id=project_id,
            status=status,
            limit=limit,
            offset=offset,
        )
    except AdvisorValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return VerdictListResponse(
        project_id=project_id,
        status=status,
        limit=limit,
        offset=offset,
        results=[_verdict_model(record) for record in records],
    )


@router.get(
    "/advisor/verdicts/{verdict_id}",
    response_model=VerdictResponseModel,
    responses=ERROR_RESPONSES,
)
def get_advisor_verdict(
    verdict_id: Annotated[str, Path(min_length=1)],
    services: AdvisorServicesDep,
    tenant_id: EffectiveTenant,
    project_id: ProjectQuery,
) -> VerdictResponseModel:
    """Return one verdict scoped by tenant and project."""
    with services.unit_of_work.read() as repos:
        verdict = repos.verdicts.get(verdict_id, tenant_id=tenant_id, project_id=project_id)
    if verdict is None:
        raise HTTPException(status_code=404, detail="verdict not found")
    return _verdict_model(verdict)


@router.post(
    "/advisor/verdicts/{verdict_id}/decision",
    response_model=DecisionResponse,
    responses=ERROR_RESPONSES,
)
def record_advisor_decision(
    verdict_id: Annotated[str, Path(min_length=1)],
    payload: DecisionRequest,
    services: AdvisorServicesDep,
    tenant_id: EffectiveTenant,
    project_id: ProjectQuery,
) -> DecisionResponse:
    """Record the human ACCEPT/REJECT decision on a PROPOSED verdict."""
    try:
        decision = services.advisor.record_decision(
            verdict_id,
            payload.outcome,
            payload.reason,
            DECISION_ACTOR,
            tenant_id=tenant_id,
            project_id=project_id,
        )
    except AdvisorNotFoundError as exc:
        raise HTTPException(status_code=404, detail="verdict not found") from exc
    except InvalidVerdictTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AdvisorValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _decision_model(decision)
