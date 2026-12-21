"""Per-request composition of SQLite connections and memory services (S7)."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, Protocol

from fastapi import Request

from mnemora.advisor.generator import RuleBasedDictamenGenerator
from mnemora.advisor.service import AdvisorService
from mnemora.audit.models import AuditEvent
from mnemora.capture.service import CaptureService
from mnemora.code_intel.discovery import FileDiscovery
from mnemora.code_intel.explore import CodeExploreService
from mnemora.code_intel.filesystem import LocalFileSystem
from mnemora.code_intel.freshness import FreshnessReport, FreshnessService
from mnemora.code_intel.index_ports import SystemClock
from mnemora.code_intel.indexer import CodeIndexerService
from mnemora.code_intel.queries import CodeQueryService
from mnemora.code_intel.registration import ProjectRegistration, RegisteredProject
from mnemora.config.pip import ProjectProfile
from mnemora.context_engine.models import ContextPackage, ContextRequest
from mnemora.context_engine.service import ContextBuildResult, ContextEngineService
from mnemora.curator.service import CuratorService
from mnemora.embeddings.indexing import EmbeddingIndexService, build_embedding_index_service
from mnemora.embeddings.service import CachedEmbeddingService
from mnemora.infra.codeintel.registry import DefaultCodeLanguageRegistry
from mnemora.infra.embeddings.runtime import EmbeddingProviderRuntime
from mnemora.infra.sqlite.advisor_uow import SqliteAdvisorUnitOfWork
from mnemora.infra.sqlite.capture_uow import SqliteCaptureUnitOfWork
from mnemora.infra.sqlite.code_queries import (
    SqliteCodeQueryReadPort,
    load_registered_project,
)
from mnemora.infra.sqlite.code_uow import SqliteCodeUnitOfWork
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.context_channels import build_context_engine
from mnemora.infra.sqlite.embedding_cache import SqliteEmbeddingCacheRepository
from mnemora.infra.sqlite.embedding_vectors import SqliteEmbeddingVectorStore
from mnemora.infra.sqlite.memory_retrieval import SqliteMemoryRetrievalRepository
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.ingestion.gateway import IngestionGateway
from mnemora.retrieval.service import RetrievalService


@dataclass(frozen=True)
class RequestEmbeddingServices:
    """Embedding cache, vector store and optional ingest indexer for one request."""

    embeddings: CachedEmbeddingService
    vectors: SqliteEmbeddingVectorStore
    indexer: EmbeddingIndexService | None


def _request_embedding_services(
    request: Request, connection: Any
) -> RequestEmbeddingServices | None:
    """Bind the shared provider to request-scoped cache and vector adapters."""
    runtime: EmbeddingProviderRuntime = request.app.state.embedding_runtime
    provider = runtime.get_provider()
    if provider is None:
        return None
    settings = request.app.state.settings
    try:
        vectors = SqliteEmbeddingVectorStore(connection)
    except Exception:
        return None
    embeddings = CachedEmbeddingService(provider, SqliteEmbeddingCacheRepository(connection))
    indexer = build_embedding_index_service(settings, embeddings=embeddings, vectors=vectors)
    return RequestEmbeddingServices(
        embeddings=embeddings,
        vectors=vectors,
        indexer=indexer,
    )


@dataclass(frozen=True)
class MemoryServices:
    """Memory services bound to one request-scoped SQLite connection."""

    gateway: IngestionGateway
    retrieval: RetrievalService


def get_memory_services(request: Request) -> Iterator[MemoryServices]:
    """Open one SQLite connection for the request and close it afterwards."""
    settings = request.app.state.settings
    connection = connect(
        settings.database_path,
        busy_timeout_ms=settings.sqlite_busy_timeout_ms,
        check_same_thread=False,
    )
    try:
        unit_of_work = SqliteMemoryUnitOfWork(connection)
        embedding_index: EmbeddingIndexService | None = None
        if settings.embedding_indexing_enabled:
            wiring = _request_embedding_services(request, connection)
            if wiring is not None:
                embedding_index = wiring.indexer
        yield MemoryServices(
            gateway=IngestionGateway(CuratorService(unit_of_work, embedding_index=embedding_index)),
            retrieval=RetrievalService(SqliteMemoryRetrievalRepository(connection)),
        )
    finally:
        connection.close()


@dataclass(frozen=True)
class CodeServices:
    """Code intelligence services bound to one request-scoped SQLite connection."""

    unit_of_work: SqliteCodeUnitOfWork
    file_system: LocalFileSystem
    clock: SystemClock
    freshness: FreshnessService
    registration: ProjectRegistration
    read_port: SqliteCodeQueryReadPort
    query: CodeQueryService
    explore: CodeExploreService
    indexer: CodeIndexerService
    project_loader: Callable[[str, str], RegisteredProject | None]

    def load_project(self, tenant_id: str, project_id: str) -> RegisteredProject | None:
        """Load one registered authorized project scoped by tenant and id."""
        return self.project_loader(tenant_id, project_id)

    def save_project(self, project: RegisteredProject, *, now: str) -> None:
        """Persist/update one authorized project row (idempotent)."""
        with self.unit_of_work.transaction() as repos:
            repos.projects.ensure(project, now=now)

    def save_project_and_check(self, project: RegisteredProject, *, now: str) -> FreshnessReport:
        """Persist the project and compute its first freshness atomically."""
        self.freshness.invalidate(project)
        with self.unit_of_work.transaction() as repos:
            repos.projects.ensure(project, now=now)
            return self.freshness.check(project, strict_limits=True)


def get_code_services(request: Request) -> Iterator[CodeServices]:
    """Open one SQLite connection and wire pure code services for the request."""
    settings = request.app.state.settings
    connection = connect(
        settings.database_path,
        busy_timeout_ms=settings.sqlite_busy_timeout_ms,
        check_same_thread=False,
    )
    try:
        file_system = LocalFileSystem()
        unit_of_work = SqliteCodeUnitOfWork(connection)
        read_port = SqliteCodeQueryReadPort(connection)
        clock = SystemClock()
        freshness = FreshnessService(
            file_system=file_system,
            repository=unit_of_work,
            max_files_per_project=settings.code_max_files_per_project,
            max_walk_entries=settings.code_max_walk_entries,
            cache_ms=settings.code_freshness_cache_ms,
            clock=clock,
        )
        registration = ProjectRegistration(
            file_system,
            allowed_roots=settings.code_allowed_roots,
            database_path=settings.database_path,
        )
        registry = DefaultCodeLanguageRegistry()
        query = CodeQueryService(read_port=read_port, freshness=freshness)
        explore = CodeExploreService(read_port=read_port, freshness=freshness)
        indexer = CodeIndexerService(
            discovery=FileDiscovery(
                file_system,
                max_files_per_project=settings.code_max_files_per_project,
                max_walk_entries=settings.code_max_walk_entries,
            ),
            extractors=registry,
            resolvers=registry,
            unit_of_work=unit_of_work,
            file_system=file_system,
            clock=clock,
        )

        def load_project(tenant_id: str, project_id: str) -> RegisteredProject | None:
            return load_registered_project(connection, tenant_id, project_id)

        yield CodeServices(
            unit_of_work=unit_of_work,
            file_system=file_system,
            clock=clock,
            freshness=freshness,
            registration=registration,
            read_port=read_port,
            query=query,
            explore=explore,
            indexer=indexer,
            project_loader=load_project,
        )
    finally:
        connection.close()


class _DetailedContextEngine(Protocol):
    """Minimal engine surface needed by the capturing advisor builder."""

    def build_detailed(self, request: ContextRequest) -> ContextBuildResult: ...


class LazyContextEngine:
    """Builds the request Context Engine only when a build actually runs.

    Profile reads and updates share the advisor dependency but must not load
    the optional embedding provider just to persist or return a profile.
    """

    def __init__(self, request: Request, connection: Any) -> None:
        self._request = request
        self._connection = connection
        self._engine: ContextEngineService | None = None

    def build(self, request: ContextRequest) -> ContextPackage:
        """Build one context package through the lazily composed engine."""
        return self._resolve().build(request)

    def build_detailed(self, request: ContextRequest) -> ContextBuildResult:
        """Build one detailed result through the lazily composed engine."""
        return self._resolve().build_detailed(request)

    def _resolve(self) -> ContextEngineService:
        if self._engine is None:
            self._engine = _build_request_context_engine(self._request, self._connection)
        return self._engine


def _build_request_context_engine(request: Request, connection: Any) -> ContextEngineService:
    settings = request.app.state.settings
    wiring = _request_embedding_services(request, connection)
    return build_context_engine(
        connection,
        settings,
        embedding_provider=wiring.embeddings if wiring is not None else None,
        vector_store=wiring.vectors if wiring is not None else None,
    )


class CapturingContextBuilder:
    """ContextBuilder adapter retaining the last detailed build result."""

    def __init__(self, engine: _DetailedContextEngine) -> None:
        self._engine = engine
        self.last_result: ContextBuildResult | None = None

    def build(self, request: ContextRequest) -> ContextPackage:
        """Build the package and keep the diagnostics of the same build."""
        result = self._engine.build_detailed(request)
        self.last_result = result
        return result.package

    def require_last_result(self) -> ContextBuildResult:
        """Return the most recent build result or fail when none was built."""
        if self.last_result is None:
            raise RuntimeError("context build result unavailable")
        return self.last_result

    def optional_last_result(self) -> ContextBuildResult | None:
        """Return the captured build result, or None when unavailable."""
        try:
            return self.require_last_result()
        except Exception:
            return None


@dataclass(frozen=True)
class AdvisorServices:
    """Advisor services and profile persistence bound to one request connection."""

    advisor: AdvisorService
    unit_of_work: SqliteAdvisorUnitOfWork
    context_builder: CapturingContextBuilder

    def get_profile(self, tenant_id: str, project_id: str) -> tuple[ProjectProfile, bool]:
        """Return the stored profile or the effective default without storing it."""
        with self.unit_of_work.read() as repos:
            stored = repos.profiles.get(tenant_id, project_id)
        if stored is None:
            return ProjectProfile(tenant_id=tenant_id, project_id=project_id), False
        return stored, True

    def update_profile(self, profile: ProjectProfile) -> ProjectProfile:
        """Atomically upsert the profile and append its audit event."""
        with self.unit_of_work.transaction() as repos:
            stored = repos.profiles.upsert(profile)
            repos.audit.append(
                AuditEvent.parse(
                    {
                        "tenant_id": stored.tenant_id,
                        "project_id": stored.project_id,
                        "actor": "api-user",
                        "action": "advisor.profile_updated",
                        "subject_type": "advisor_profile",
                        "subject_id": f"{stored.tenant_id}:{stored.project_id}",
                        "payload": {
                            "profile_version": stored.profile_version,
                            "advisor_mode": stored.advisor_mode.value,
                            "external_models_allowed": stored.external_models_allowed,
                            "context_budget_bytes": stored.context_budget_bytes,
                            "default_state_filter": stored.default_state_filter.value,
                            "channels": stored.channels.model_dump(mode="json"),
                            "rrf": stored.rrf.model_dump(mode="json"),
                        },
                    }
                )
            )
        return stored


def get_advisor_services(request: Request) -> Iterator[AdvisorServices]:
    """Open one SQLite connection and wire advisor services for the request."""
    settings = request.app.state.settings
    connection = connect(
        settings.database_path,
        busy_timeout_ms=settings.sqlite_busy_timeout_ms,
        check_same_thread=False,
    )
    try:
        builder = CapturingContextBuilder(LazyContextEngine(request, connection))
        unit_of_work = SqliteAdvisorUnitOfWork(connection)
        advisor = AdvisorService(
            unit_of_work=unit_of_work,
            context_builder=builder,
            generator=RuleBasedDictamenGenerator(),
        )
        yield AdvisorServices(
            advisor=advisor,
            unit_of_work=unit_of_work,
            context_builder=builder,
        )
    finally:
        connection.close()


@dataclass(frozen=True)
class ContextServices:
    """Context Engine service bound to one request-scoped SQLite connection."""

    engine: ContextEngineService


def get_context_services(request: Request) -> Iterator[ContextServices]:
    """Open one SQLite connection and wire the Context Engine for the request."""
    settings = request.app.state.settings
    connection = connect(
        settings.database_path,
        busy_timeout_ms=settings.sqlite_busy_timeout_ms,
        check_same_thread=False,
    )
    try:
        engine = _build_request_context_engine(request, connection)
        yield ContextServices(engine=engine)
    finally:
        connection.close()


@dataclass(frozen=True)
class CaptureServices:
    """Capture journal service and unit of work for one request connection."""

    service: CaptureService
    unit_of_work: SqliteCaptureUnitOfWork


def get_capture_services(request: Request) -> Iterator[CaptureServices]:
    """Open one SQLite connection and wire capture services for the request."""
    settings = request.app.state.settings
    connection = connect(
        settings.database_path,
        busy_timeout_ms=settings.sqlite_busy_timeout_ms,
        check_same_thread=False,
    )
    try:
        unit_of_work = SqliteCaptureUnitOfWork(connection)
        yield CaptureServices(
            service=CaptureService(unit_of_work=unit_of_work),
            unit_of_work=unit_of_work,
        )
    finally:
        connection.close()
