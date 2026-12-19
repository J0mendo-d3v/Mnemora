"""Per-request composition of SQLite connections and memory services (S7)."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass

from fastapi import Request

from mnemora.code_intel.discovery import FileDiscovery
from mnemora.code_intel.explore import CodeExploreService
from mnemora.code_intel.filesystem import LocalFileSystem
from mnemora.code_intel.freshness import FreshnessReport, FreshnessService
from mnemora.code_intel.index_ports import SystemClock
from mnemora.code_intel.indexer import CodeIndexerService
from mnemora.code_intel.queries import CodeQueryService
from mnemora.code_intel.registration import ProjectRegistration, RegisteredProject
from mnemora.curator.service import CuratorService
from mnemora.infra.codeintel.registry import DefaultCodeLanguageRegistry
from mnemora.infra.sqlite.code_queries import (
    SqliteCodeQueryReadPort,
    load_registered_project,
)
from mnemora.infra.sqlite.code_uow import SqliteCodeUnitOfWork
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_retrieval import SqliteMemoryRetrievalRepository
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.ingestion.gateway import IngestionGateway
from mnemora.retrieval.service import RetrievalService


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
        yield MemoryServices(
            gateway=IngestionGateway(CuratorService(unit_of_work)),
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
