"""Service wiring, corpus seeding and synthetic project helpers for evaluation."""

from __future__ import annotations

import platform
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mnemora import __version__
from mnemora.code_intel.discovery import FileDiscovery
from mnemora.code_intel.explore import CodeExploreService
from mnemora.code_intel.filesystem import LocalFileSystem
from mnemora.code_intel.freshness import FreshnessService
from mnemora.code_intel.index_ports import Clock
from mnemora.code_intel.indexer import CodeIndexerService, IndexRunResult
from mnemora.code_intel.kinds import Language
from mnemora.code_intel.queries import CodeQueryService
from mnemora.code_intel.registration import ProjectRegistration, RegisteredProject
from mnemora.config.settings import Settings
from mnemora.curator.service import CuratorService
from mnemora.embeddings.indexing import EmbeddingIndexService
from mnemora.embeddings.ports import EmbeddingProvider
from mnemora.embeddings.service import CachedEmbeddingService
from mnemora.infra.codeintel.registry import DefaultCodeLanguageRegistry
from mnemora.infra.sqlite.code_queries import SqliteCodeQueryReadPort
from mnemora.infra.sqlite.code_uow import SqliteCodeUnitOfWork
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.embedding_cache import SqliteEmbeddingCacheRepository
from mnemora.infra.sqlite.embedding_vectors import SqliteEmbeddingVectorStore
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.memory.enums import Confidence, MemoryKind, MemoryType
from mnemora.memory.ingest import IngestRequest, IngestResult
from mnemora.memory.normalization import content_hash


@dataclass(frozen=True, slots=True)
class EmbeddingStack:
    """Embedding cache, vector store and ingest indexer bound to one connection."""

    provider: EmbeddingProvider
    service: CachedEmbeddingService
    vectors: SqliteEmbeddingVectorStore
    indexer: EmbeddingIndexService


@dataclass(frozen=True, slots=True)
class CodeStack:
    """Code intelligence services bound to one evaluation connection."""

    unit_of_work: SqliteCodeUnitOfWork
    file_system: LocalFileSystem
    clock: Clock
    freshness: FreshnessService
    registration: ProjectRegistration
    read_port: SqliteCodeQueryReadPort
    query: CodeQueryService
    explore: CodeExploreService
    indexer: CodeIndexerService


def make_settings(database_path: Path, workspace_root: Path) -> Settings:
    """Build isolated settings without reading user environment configuration."""
    return Settings.model_construct(
        app_name="mnemora",
        version=__version__,
        environment="evaluation",
        log_level="WARNING",
        tenant_id="default",
        api_token=None,
        database_path=database_path,
        evaluation_dir=None,
        sqlite_busy_timeout_ms=1000,
        embedding_indexing_enabled=False,
        code_allowed_roots=[workspace_root],
        code_max_files_per_project=10000,
        code_max_walk_entries=50000,
        code_freshness_cache_ms=0,
    )


def open_eval_database(path: Path, *, busy_timeout_ms: int = 1000) -> Any:
    """Open a migrated SQLite database inside the isolated workspace."""
    connection = connect(path, busy_timeout_ms=busy_timeout_ms)
    apply_migrations(connection)
    return connection


def build_embedding_stack(connection: Any, provider: EmbeddingProvider) -> EmbeddingStack:
    """Wire the exact cache, vector store and embedding indexer."""
    service = CachedEmbeddingService(provider, SqliteEmbeddingCacheRepository(connection))
    vectors = SqliteEmbeddingVectorStore(connection)
    indexer = EmbeddingIndexService(service, vectors)
    return EmbeddingStack(provider=provider, service=service, vectors=vectors, indexer=indexer)


def build_code_stack(
    connection: Any,
    settings: Settings,
    *,
    clock: Clock,
) -> CodeStack:
    """Wire the real code intelligence services over one evaluation connection."""
    file_system = LocalFileSystem()
    unit_of_work = SqliteCodeUnitOfWork(connection)
    read_port = SqliteCodeQueryReadPort(connection)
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
    return CodeStack(
        unit_of_work=unit_of_work,
        file_system=file_system,
        clock=clock,
        freshness=freshness,
        registration=registration,
        read_port=read_port,
        query=query,
        explore=explore,
        indexer=indexer,
    )


def register_and_index_project(
    stack: CodeStack,
    *,
    tenant_id: str,
    project_id: str,
    root: Path,
    clock: Clock,
    languages: Sequence[Language] = (Language.PYTHON,),
) -> tuple[RegisteredProject, IndexRunResult]:
    """Register and fully index one authorized synthetic project."""
    project = stack.registration.register(
        tenant_id=tenant_id,
        project_id=project_id,
        root=str(root),
        languages=languages,
    )
    with stack.unit_of_work.transaction() as repos:
        repos.projects.ensure(project, now=clock.now().isoformat())
    result = stack.indexer.index(project)
    return project, result


def create_synthetic_code_project(root: Path) -> Path:
    """Write a small deterministic Python project inside the workspace."""
    package = root / "pkg"
    package.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "models.py").write_text(
        "class User:\n"
        "    def __init__(self, name: str) -> None:\n"
        "        self.name = name\n"
        "\n"
        "    def greet(self) -> str:\n"
        '        return f"hello {self.name}"\n',
        encoding="utf-8",
    )
    (package / "storage.py").write_text(
        "from pkg.models import User\n"
        "\n"
        "def save_user(user: User) -> str:\n"
        "    return user.name\n"
        "\n"
        "def load_user(name: str) -> User:\n"
        "    return User(name)\n",
        encoding="utf-8",
    )
    (package / "services.py").write_text(
        "from pkg.models import User\n"
        "\n"
        "def build_user(name: str) -> User:\n"
        "    return User(name)\n"
        "\n"
        "def announce(name: str) -> str:\n"
        "    user = build_user(name)\n"
        "    return user.greet()\n",
        encoding="utf-8",
    )
    (package / "main.py").write_text(
        'from pkg.services import announce\n\ndef main() -> str:\n    return announce("world")\n',
        encoding="utf-8",
    )
    return root


def ingest_memory(
    connection: Any,
    *,
    tenant_id: str,
    project_id: str,
    content: str,
    observed_at: datetime,
    idempotency_key: str,
    embedding_index: EmbeddingIndexService | None = None,
    actor: str = "evaluation",
    kind: MemoryKind = MemoryKind.FACT,
    topic_key: str | None = None,
    valid_from: datetime | None = None,
) -> IngestResult:
    """Ingest one memory through the Curator (and optional embedding indexer)."""
    curator = CuratorService(SqliteMemoryUnitOfWork(connection), embedding_index=embedding_index)
    artifact = f"evidence:{idempotency_key}"
    request = IngestRequest(
        tenant_id=tenant_id,
        project_id=project_id,
        memory_type=MemoryType.PROJECT_MEMORY,
        content=content,
        content_hash=content_hash(content),
        actor=actor,
        session_id="evaluation",
        harness="evaluation",
        event_type="observation",
        confidence=Confidence.HIGH,
        source_type="evaluation",
        artifact_ref=artifact,
        evidence_type="artifact",
        evidence_refs=(artifact,),
        observed_at=observed_at,
        idempotency_key=idempotency_key,
        kind=kind,
        topic_key=topic_key,
        valid_from=valid_from,
    )
    return curator.ingest(request)


def promote_memory(connection: Any, memory_id: str, *, actor: str = "evaluation") -> None:
    """Promote one ingested memory to ACTIVE through the Curator."""
    CuratorService(SqliteMemoryUnitOfWork(connection)).promote(memory_id, actor=actor)


def transition_memory(
    connection: Any, memory_id: str, action: str, *, actor: str = "evaluation"
) -> None:
    """Apply one Curator state action by name."""
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    if action == "delete":
        approval = curator.record_delete_approval(
            memory_id, actor=actor, reason="evaluation transition"
        )
        curator.delete(memory_id, approval_id=approval.id)
        return
    operation = getattr(curator, action)
    operation(memory_id, actor=actor)


def observed_at(raw: str) -> datetime:
    """Parse an ISO timestamp from the corpus and normalize it to UTC."""
    value = datetime.fromisoformat(raw)
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def cpu_model() -> str:
    """Read the CPU model name from /proc/cpuinfo, falling back to platform info."""
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def mem_total_bytes() -> int:
    """Read MemTotal from /proc/meminfo as bytes, or zero when unavailable."""
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def machine_info() -> dict[str, Any]:
    """Return the bounded machine fields of the report header."""
    return {
        "cpu": cpu_model(),
        "mem": mem_total_bytes(),
        "python": platform.python_version(),
    }


def proc_status_kb(field: str) -> float | None:
    """Read one kB-valued field from /proc/self/status, or None when absent."""
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith(f"{field}:"):
                return float(line.split()[1])
    except (OSError, ValueError, IndexError):
        return None
    return None
