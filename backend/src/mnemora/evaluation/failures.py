"""Fault-injection scenarios and outcome classification for evaluation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError

from mnemora.api.code_schemas import CodeExploreRequest
from mnemora.api.dependencies import CodeServices
from mnemora.api.routers.code import explore_code
from mnemora.capture.errors import CaptureDomainError
from mnemora.code_intel.explore import ExploreQuery
from mnemora.code_intel.index_ports import SystemClock
from mnemora.code_intel.indexer import IndexRunBusyError
from mnemora.code_intel.query_ports import CodeQueryValidationError
from mnemora.code_intel.registration import ProjectRootNotAllowedError
from mnemora.config.pip import ProjectProfile
from mnemora.context_engine import ChannelSelection, ContextRequest
from mnemora.context_engine.errors import ContextBuildError, ContextValidationError
from mnemora.curator.service import CuratorService
from mnemora.embeddings.errors import EmbeddingProviderUnavailableError
from mnemora.embeddings.fake import FAKE_PROFILE
from mnemora.embeddings.profile import EmbeddingProfile
from mnemora.embeddings.vectors import EmbeddingVector
from mnemora.evaluation.isolation import FixedClock
from mnemora.evaluation.support import (
    CodeStack,
    build_code_stack,
    create_synthetic_code_project,
    ingest_memory,
    make_settings,
    open_eval_database,
    promote_memory,
    register_and_index_project,
)
from mnemora.infra.sqlite.advisor_profiles import SqliteAdvisorProfileRepository
from mnemora.infra.sqlite.code_queries import load_registered_project
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.context_channels import build_context_engine
from mnemora.infra.sqlite.embedding_vectors import SqliteEmbeddingVectorStore
from mnemora.infra.sqlite.fault_injection import hold_write_lock, is_busy_or_locked_error
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.ingestion.gateway import IngestionGateway
from mnemora.ingestion.observation import Observation
from mnemora.memory.enums import Confidence, MemoryType
from mnemora.memory.errors import MemoryStorageUnavailableError, MemoryValidationError

DEGRADED_GRACEFULLY = "degraded_gracefully"
REJECTED_CLEANLY = "rejected_cleanly"
CRASHED = "crashed"
CLASSIFICATIONS = (DEGRADED_GRACEFULLY, REJECTED_CLEANLY, CRASHED)

_TENANT = "eval-fail"
_PROJECT = "proj-fail"


class _RaisingEmbeddingProvider:
    """Query-only embedding provider that always raises the typed unavailable error."""

    def __init__(self) -> None:
        self._profile: EmbeddingProfile = FAKE_PROFILE

    def get_profile(self) -> EmbeddingProfile:
        return self._profile

    def embed_query(self, query: str, profile: EmbeddingProfile) -> EmbeddingVector:
        del query, profile
        raise EmbeddingProviderUnavailableError("injected embedding provider failure")


def classify_exception(exc: BaseException) -> str:
    """Classify an observed exception as graceful, clean rejection or crash."""
    if isinstance(exc, (MemoryStorageUnavailableError, EmbeddingProviderUnavailableError)):
        return DEGRADED_GRACEFULLY
    if isinstance(
        exc,
        (
            MemoryValidationError,
            ValidationError,
            CodeQueryValidationError,
            CaptureDomainError,
            ProjectRootNotAllowedError,
            ContextBuildError,
            ContextValidationError,
            IndexRunBusyError,
        ),
    ):
        return REJECTED_CLEANLY
    return CRASHED


def _classify_gateway_exception(exc: BaseException) -> str:
    """Classify errors observed through the ingestion gateway under test."""
    if is_busy_or_locked_error(exc):
        return DEGRADED_GRACEFULLY
    return classify_exception(exc)


def _record(name: str, classification: str, observed: str) -> dict[str, str]:
    return {"name": name, "classification": classification, "observed": observed}


def _seed_failure_database(connection: Any, clock: FixedClock, settings: Any) -> None:
    result = ingest_memory(
        connection,
        tenant_id=_TENANT,
        project_id=_PROJECT,
        content="WAL mode durability checkpoint keeps committed writes safe.",
        observed_at=clock.now(),
        idempotency_key="failure-seed-memory",
    )
    promote_memory(connection, result.memory_id)
    repository = SqliteAdvisorProfileRepository(connection)
    repository.upsert(
        ProjectProfile(
            tenant_id=_TENANT,
            project_id=_PROJECT,
            channels=ChannelSelection(lexical=True, semantic=True, code=False),
            context_budget_bytes=32 * 1024,
        )
    )
    del settings


def _embedding_provider_unavailable(connection: Any, settings: Any) -> dict[str, str]:
    engine = build_context_engine(
        connection,
        settings,
        embedding_provider=_RaisingEmbeddingProvider(),
        vector_store=SqliteEmbeddingVectorStore(connection),
    )
    try:
        request = ContextRequest(
            tenant_id=_TENANT,
            project_id=_PROJECT,
            query="WAL mode durability checkpoint",
            channels=ChannelSelection(lexical=True, semantic=True, code=False),
            budget_bytes=32 * 1024,
        )
        result = engine.build_detailed(request)
    except Exception as exc:
        return _record(
            "embedding_provider_unavailable", classify_exception(exc), type(exc).__name__
        )
    semantic = next(
        (entry for entry in result.diagnostics.channels if entry.channel == "semantic"), None
    )
    if (
        semantic is not None
        and semantic.used is False
        and semantic.reason == "unavailable:EmbeddingProviderUnavailableError"
    ):
        return _record("embedding_provider_unavailable", DEGRADED_GRACEFULLY, "semantic_degraded")
    return _record("embedding_provider_unavailable", CRASHED, "semantic_not_degraded")


def _database_busy_locked(database_path: Path, clock: FixedClock) -> dict[str, str]:
    busy_path = database_path.with_name("busy.db")
    setup_connection = open_eval_database(busy_path, busy_timeout_ms=200)
    try:
        result = ingest_memory(
            setup_connection,
            tenant_id=_TENANT,
            project_id=_PROJECT,
            content="WAL mode durability checkpoint keeps committed writes safe.",
            observed_at=clock.now(),
            idempotency_key="failure-busy-memory",
        )
        promote_memory(setup_connection, result.memory_id)
    finally:
        setup_connection.close()
    application_connection = connect(busy_path, busy_timeout_ms=50)
    try:
        with hold_write_lock(busy_path, busy_timeout_ms=50):
            try:
                gateway = IngestionGateway(
                    CuratorService(SqliteMemoryUnitOfWork(application_connection))
                )
                observation = Observation(
                    tenant_id=_TENANT,
                    project_id=_PROJECT,
                    memory_type=MemoryType.PROJECT_MEMORY,
                    content="database busy fault injection write attempt",
                    actor="evaluation",
                    session_id="evaluation",
                    harness="evaluation",
                    timestamp=clock.now(),
                    event_type="observation",
                    confidence=Confidence.HIGH,
                    source_type="evaluation",
                    artifact_ref="evidence:busy-write",
                    idempotency_key="failure-busy-write",
                )
                gateway.ingest(observation)
            except Exception as exc:
                return _record(
                    "database_busy_locked",
                    _classify_gateway_exception(exc),
                    type(exc).__name__,
                )
            return _record("database_busy_locked", CRASHED, "unexpected_success")
    finally:
        application_connection.close()


def _oversized_input(explore_service: Any, project: Any) -> dict[str, str]:
    try:
        explore_service.explore(project, ExploreQuery(query="x" * 2001))
    except Exception as exc:
        return _record("oversized_input", classify_exception(exc), type(exc).__name__)
    return _record("oversized_input", CRASHED, "unexpected_success")


def _malformed_input(connection: Any, clock: FixedClock) -> dict[str, str]:
    try:
        gateway = IngestionGateway(CuratorService(SqliteMemoryUnitOfWork(connection)))
        observation = Observation(
            tenant_id=_TENANT,
            project_id=_PROJECT,
            memory_type=MemoryType.PROJECT_MEMORY,
            content="   ",
            actor="evaluation",
            session_id="evaluation",
            harness="evaluation",
            timestamp=clock.now(),
            event_type="observation",
            confidence=Confidence.HIGH,
            source_type="evaluation",
            artifact_ref="evidence:malformed-input",
            idempotency_key="failure-malformed-input",
        )
        gateway.ingest(observation)
    except Exception as exc:
        return _record("malformed_input", classify_exception(exc), type(exc).__name__)
    return _record("malformed_input", CRASHED, "unexpected_success")


def _missing_code_project(services: CodeServices) -> dict[str, str]:
    try:
        explore_code(
            project_id="missing-code-project",
            payload=CodeExploreRequest(query="build_user"),
            services=services,
            tenant_id=_TENANT,
        )
    except HTTPException as exc:
        if exc.status_code == 404 and exc.detail == "project not found":
            return _record("missing_code_project", REJECTED_CLEANLY, "project_not_found")
        return _record("missing_code_project", CRASHED, f"HTTPException:{exc.status_code}")
    except Exception as exc:
        return _record("missing_code_project", classify_exception(exc), type(exc).__name__)
    return _record("missing_code_project", CRASHED, "unexpected_success")


def _code_services(code_stack: CodeStack, connection: Any) -> CodeServices:
    def load_project(tenant_id: str, project_id: str) -> Any:
        return load_registered_project(connection, tenant_id, project_id)

    return CodeServices(
        unit_of_work=code_stack.unit_of_work,
        file_system=code_stack.file_system,
        clock=SystemClock(),
        freshness=code_stack.freshness,
        registration=code_stack.registration,
        read_port=code_stack.read_port,
        query=code_stack.query,
        explore=code_stack.explore,
        indexer=code_stack.indexer,
        project_loader=load_project,
    )


def run_failure_scenarios(
    workdir: Path, *, clock: FixedClock | None = None
) -> list[dict[str, str]]:
    """Run fault-injection scenarios through public service interfaces."""
    fixed_clock = clock if clock is not None else FixedClock()
    workdir.mkdir(parents=True, exist_ok=True)
    database_path = workdir / "failures.db"
    connection = open_eval_database(database_path, busy_timeout_ms=200)
    try:
        settings = make_settings(database_path, workdir)
        _seed_failure_database(connection, fixed_clock, settings)
        code_stack = build_code_stack(connection, settings, clock=fixed_clock)
        code_root = create_synthetic_code_project(workdir / "code_project")
        project, _ = register_and_index_project(
            code_stack,
            tenant_id=_TENANT,
            project_id=_PROJECT,
            root=code_root,
            clock=fixed_clock,
        )
        services = _code_services(code_stack, connection)
        results = [
            _embedding_provider_unavailable(connection, settings),
            _database_busy_locked(database_path, fixed_clock),
            _oversized_input(code_stack.explore, project),
            _malformed_input(connection, fixed_clock),
            _missing_code_project(services),
        ]
    finally:
        connection.close()
    return results


def summarize_failures(results: Sequence[Mapping[str, str]]) -> dict[str, int]:
    """Count fault-injection outcomes by classification."""
    counts = {classification: 0 for classification in CLASSIFICATIONS}
    for item in results:
        classification = str(item.get("classification", CRASHED))
        if classification not in counts:
            classification = CRASHED
        counts[classification] += 1
    return {
        "total": len(results),
        "degraded_gracefully": counts[DEGRADED_GRACEFULLY],
        "rejected_cleanly": counts[REJECTED_CLEANLY],
        "crashed": counts[CRASHED],
    }
