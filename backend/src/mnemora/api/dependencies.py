"""Per-request composition of SQLite connections and memory services (S7)."""

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from fastapi import Request

from mnemora.advisor.generator import RuleBasedDictamenGenerator
from mnemora.advisor.service import AdvisorService
from mnemora.api.reuse_rules import (
    SqliteReuseRuleAnchorIndex,
    SqliteReuseRuleReadPort,
    SqliteReuseRuleSymbolReader,
)
from mnemora.audit.models import AuditEvent
from mnemora.capture.service import CaptureService
from mnemora.code_intel.cochange import CoChangeService
from mnemora.code_intel.discovery import FileDiscovery
from mnemora.code_intel.explore import CodeExploreService
from mnemora.code_intel.filesystem import LocalFileSystem
from mnemora.code_intel.freshness import FreshnessReport, FreshnessService
from mnemora.code_intel.guide import CodeGuideService
from mnemora.code_intel.index_ports import SystemClock
from mnemora.code_intel.indexer import CodeIndexerService
from mnemora.code_intel.queries import CodeQueryService
from mnemora.code_intel.registration import ProjectRegistration, RegisteredProject
from mnemora.config.pip import ProjectProfile
from mnemora.context_engine.errors import SemanticChannelUnavailableError
from mnemora.context_engine.models import ContextPackage, ContextRequest
from mnemora.context_engine.service import ContextBuildResult, ContextEngineService
from mnemora.curator.rationale import RationaleProposalSink
from mnemora.curator.relations import (
    MAX_SEMANTIC_RELATION_NEIGHBORS,
    NEAR_DUPLICATE_THRESHOLD,
    RelationSemanticCandidates,
)
from mnemora.curator.service import CuratorService
from mnemora.embeddings.indexing import EmbeddingIndexService, build_embedding_index_service
from mnemora.embeddings.profile import EmbeddingProfile
from mnemora.embeddings.service import CachedEmbeddingService
from mnemora.embeddings.vector_store import VectorSearchHit
from mnemora.embeddings.vectors import EmbeddingVector
from mnemora.infra.codeintel.registry import DefaultCodeLanguageRegistry
from mnemora.infra.embeddings.runtime import EmbeddingProviderRuntime
from mnemora.infra.embeddings.vector_store_health import (
    VECTOR_STORE_UNAVAILABLE_CHANNEL_REASON,
    VectorStoreAvailability,
)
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
from mnemora.infra.sqlite.first_turn_counts import SqliteFirstTurnCountsPort
from mnemora.infra.sqlite.memory_curator import build_memory_curator
from mnemora.infra.sqlite.memory_retrieval import SqliteMemoryRetrievalRepository
from mnemora.infra.sqlite.process_audit_uow import SqliteProcessAuditUnitOfWork
from mnemora.infra.sqlite.spend_uow import SqliteSpendUnitOfWork
from mnemora.ingestion.gateway import IngestionGateway
from mnemora.memory.entities import MemoryVersion
from mnemora.memory.enums import MemoryState
from mnemora.process_audit.service import ProcessAuditService
from mnemora.retrieval.models import MAX_SEARCH_QUERY_LENGTH, SemanticSearchQuery
from mnemora.retrieval.semantic import SemanticSearchService
from mnemora.retrieval.service import RetrievalService
from mnemora.spend.service import SpendService

PROVIDER_UNAVAILABLE_REASON = "provider_unavailable"


@dataclass(frozen=True)
class RequestEmbeddingServices:
    """Embedding cache, vector store and optional ingest indexer for one request."""

    embeddings: CachedEmbeddingService
    vectors: SqliteEmbeddingVectorStore
    indexer: EmbeddingIndexService | None


class RequestEmbeddingResolver:
    """Resolve the shared provider and request adapters only on real use.

    Construction never touches the provider runtime, so lexical-only or
    code-only context builds, semantic-disabled advisor evaluations, profile
    reads and diagnostics never trigger the one-time model load. The first
    semantic channel search or indexed ingest resolves the provider once and
    opens the request-scoped SQLite vector store; a degraded resolution keeps
    its sanitized reason for the semantic channel.
    """

    def __init__(self, request: Request, connection: Any) -> None:
        self._request = request
        self._connection = connection
        self._resolved = False
        self._services: RequestEmbeddingServices | None = None
        self._failure: SemanticChannelUnavailableError | None = None

    def resolve(self) -> RequestEmbeddingServices | None:
        """Return resolved services, or None when embedding wiring is degraded."""
        if not self._resolved:
            self._resolved = True
            self._services = self._build()
        return self._services

    def require_semantic(self) -> RequestEmbeddingServices:
        """Return services or raise the sanitized semantic degradation reason."""
        services = self.resolve()
        if services is None:
            raise self._failure or SemanticChannelUnavailableError(PROVIDER_UNAVAILABLE_REASON)
        return services

    def _build(self) -> RequestEmbeddingServices | None:
        runtime: EmbeddingProviderRuntime = self._request.app.state.embedding_runtime
        provider = runtime.get_provider()
        if provider is None:
            self._failure = SemanticChannelUnavailableError(PROVIDER_UNAVAILABLE_REASON)
            return None
        availability: VectorStoreAvailability = self._request.app.state.vector_store_availability
        if not availability.should_attempt():
            self._failure = SemanticChannelUnavailableError(VECTOR_STORE_UNAVAILABLE_CHANNEL_REASON)
            return None
        try:
            vectors = SqliteEmbeddingVectorStore(self._connection)
        except Exception as exc:
            availability.record_failure(exc)
            self._failure = SemanticChannelUnavailableError(VECTOR_STORE_UNAVAILABLE_CHANNEL_REASON)
            return None
        availability.record_success()
        settings = self._request.app.state.settings
        embeddings = CachedEmbeddingService(
            provider, SqliteEmbeddingCacheRepository(self._connection)
        )
        indexer = build_embedding_index_service(settings, embeddings=embeddings, vectors=vectors)
        return RequestEmbeddingServices(
            embeddings=embeddings,
            vectors=vectors,
            indexer=indexer,
        )


class _LazyEmbeddingQueries:
    """`EmbeddingQueryService` facade resolving the provider on first semantic use."""

    def __init__(self, resolver: RequestEmbeddingResolver) -> None:
        self._resolver = resolver

    def get_profile(self) -> EmbeddingProfile | None:
        return self._resolver.require_semantic().embeddings.get_profile()

    def embed_query(self, query: str, profile: EmbeddingProfile) -> EmbeddingVector:
        return self._resolver.require_semantic().embeddings.embed_query(query, profile)


class _LazyVectorStore:
    """`VectorStore` facade resolving the request vector store on first use."""

    def __init__(self, resolver: RequestEmbeddingResolver) -> None:
        self._resolver = resolver

    def upsert(
        self,
        *,
        memory_version_id: str,
        vector: EmbeddingVector,
        profile: EmbeddingProfile,
    ) -> None:
        self._resolver.require_semantic().vectors.upsert(
            memory_version_id=memory_version_id,
            vector=vector,
            profile=profile,
        )

    def get(self, *, memory_version_id: str, profile: EmbeddingProfile) -> EmbeddingVector | None:
        return self._resolver.require_semantic().vectors.get(
            memory_version_id=memory_version_id,
            profile=profile,
        )

    def delete_by_memory(self, memory_id: str) -> int:
        return self._resolver.require_semantic().vectors.delete_by_memory(memory_id)

    def search(
        self,
        *,
        query_vector: EmbeddingVector,
        profile: EmbeddingProfile,
        tenant_id: str = "default",
        project_id: str,
        states: Sequence[MemoryState] = (MemoryState.ACTIVE,),
        limit: int = 10,
    ) -> list[VectorSearchHit]:
        return self._resolver.require_semantic().vectors.search(
            query_vector=query_vector,
            profile=profile,
            tenant_id=tenant_id,
            project_id=project_id,
            states=states,
            limit=limit,
        )


class LazyRelationSemanticCandidates:
    """S7 semantic neighbor lookup over active embeddings with a bounded top-K."""

    def __init__(self, resolver: RequestEmbeddingResolver) -> None:
        self._search = SemanticSearchService(
            _LazyEmbeddingQueries(resolver),
            _LazyVectorStore(resolver),
        )

    def candidate_memory_ids(
        self,
        *,
        tenant_id: str,
        project_id: str,
        text: str,
        limit: int,
    ) -> tuple[str, ...]:
        bounded = max(0, min(limit, MAX_SEMANTIC_RELATION_NEIGHBORS))
        if bounded == 0 or not text.strip():
            return ()
        try:
            response = self._search.search(
                SemanticSearchQuery(
                    tenant_id=tenant_id,
                    project_id=project_id,
                    query=text[:MAX_SEARCH_QUERY_LENGTH],
                    states=(MemoryState.CANDIDATE, MemoryState.ACTIVE, MemoryState.UNCERTAIN),
                    limit=bounded,
                )
            )
        except Exception:
            return ()
        return tuple(
            hit.memory_id for hit in response.results if hit.score >= NEAR_DUPLICATE_THRESHOLD
        )


class LazyEmbeddingIndexer:
    """Ingest indexer that resolves provider and adapters when a version is indexed."""

    def __init__(self, resolver: RequestEmbeddingResolver) -> None:
        self._resolver = resolver

    def index_version(self, version: MemoryVersion) -> object:
        services = self._resolver.resolve()
        if services is None or services.indexer is None:
            return None
        return services.indexer.index_version(version)


@dataclass(frozen=True)
class MemoryServices:
    """Memory services bound to one request-scoped SQLite connection."""

    gateway: IngestionGateway
    retrieval: RetrievalService
    curator: CuratorService
    reuse_anchors: SqliteReuseRuleAnchorIndex
    first_turn: SqliteFirstTurnCountsPort


def _open_memory_services(request: Request, *, resolve_indexing: bool) -> Iterator[MemoryServices]:
    settings = request.app.state.settings
    connection = connect(
        settings.database_path,
        busy_timeout_ms=settings.sqlite_busy_timeout_ms,
        check_same_thread=False,
    )
    try:
        embedding_index: LazyEmbeddingIndexer | None = None
        semantic_relations: RelationSemanticCandidates | None = None
        if settings.embedding_indexing_enabled:
            resolver = RequestEmbeddingResolver(request, connection)
            if resolve_indexing:
                # Resolve the provider and vector store before the Curator's
                # write transaction so the model load never holds the DB lock.
                resolver.resolve()
            embedding_index = LazyEmbeddingIndexer(resolver)
            semantic_relations = LazyRelationSemanticCandidates(resolver)
        curator = build_memory_curator(
            connection,
            embedding_index=embedding_index,
            semantic_relations=semantic_relations,
        )
        yield MemoryServices(
            gateway=IngestionGateway(curator),
            retrieval=RetrievalService(
                SqliteMemoryRetrievalRepository(connection),
                session_index_enabled=settings.session_index,
            ),
            curator=curator,
            reuse_anchors=SqliteReuseRuleAnchorIndex(connection),
            first_turn=SqliteFirstTurnCountsPort(connection),
        )
    finally:
        connection.close()


def get_memory_services(request: Request) -> Iterator[MemoryServices]:
    """Open one SQLite connection for search/lookup without loading embeddings."""
    yield from _open_memory_services(request, resolve_indexing=False)


def get_ingest_memory_services(request: Request) -> Iterator[MemoryServices]:
    """Open one SQLite connection and resolve indexing before any write transaction."""
    yield from _open_memory_services(request, resolve_indexing=True)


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
    reuse_rules: SqliteReuseRuleReadPort | None = None

    def guide_service(self) -> CodeGuideService:
        """Build the read-only compact guide service over this request's stack."""
        return CodeGuideService(
            read_port=self.read_port,
            freshness=self.freshness,
            cochange=CoChangeService(file_system=self.file_system),
            reuse_rules=self.reuse_rules,
        )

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
        query = CodeQueryService(
            read_port=read_port,
            freshness=freshness,
            cochange=CoChangeService(file_system=file_system),
        )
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
            rationale_sink=RationaleProposalSink(build_memory_curator(connection)),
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
            reuse_rules=SqliteReuseRuleReadPort(connection, clock=clock),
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
    resolver = RequestEmbeddingResolver(request, connection)
    engine = build_context_engine(
        connection,
        settings,
        embedding_provider=_LazyEmbeddingQueries(resolver),
        vector_store=_LazyVectorStore(resolver),
    )
    engine.bind_reuse_rules(SqliteReuseRuleSymbolReader(connection))
    return engine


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


@dataclass(frozen=True)
class SpendServices:
    """Spending ledger service and unit of work for one request connection."""

    service: SpendService
    unit_of_work: SqliteSpendUnitOfWork


def get_spend_services(request: Request) -> Iterator[SpendServices]:
    """Open one SQLite connection and wire spending ledger services for the request."""
    settings = request.app.state.settings
    connection = connect(
        settings.database_path,
        busy_timeout_ms=settings.sqlite_busy_timeout_ms,
        check_same_thread=False,
    )
    try:
        unit_of_work = SqliteSpendUnitOfWork(connection)
        yield SpendServices(
            service=SpendService(unit_of_work=unit_of_work),
            unit_of_work=unit_of_work,
        )
    finally:
        connection.close()


@dataclass(frozen=True)
class ProcessAuditServices:
    """Process auditor service and unit of work for one request connection."""

    service: ProcessAuditService
    unit_of_work: SqliteProcessAuditUnitOfWork


def get_process_audit_services(request: Request) -> Iterator[ProcessAuditServices]:
    """Open one SQLite connection and wire process auditor services for the request."""
    settings = request.app.state.settings
    connection = connect(
        settings.database_path,
        busy_timeout_ms=settings.sqlite_busy_timeout_ms,
        check_same_thread=False,
    )
    try:
        unit_of_work = SqliteProcessAuditUnitOfWork(connection)
        yield ProcessAuditServices(
            service=ProcessAuditService(unit_of_work=unit_of_work),
            unit_of_work=unit_of_work,
        )
    finally:
        connection.close()
