"""Read-only guarantee tests for the Advisor: no memory or code writes (S8; D2, D6)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from advisor_support import (
    PROJECT,
    TENANT,
    ScriptedContextBuilder,
    alternative,
    cite,
    context_item,
    context_package,
    open_database,
    request_for,
)
from mnemora.advisor import DecisionOutcome
from mnemora.advisor.generator import RuleBasedDictamenGenerator
from mnemora.advisor.ports import AdvisorRepositories
from mnemora.advisor.service import AdvisorService
from mnemora.context_engine import ContextItemKind, ContextPackage
from mnemora.infra.sqlite.advisor_uow import SqliteAdvisorUnitOfWork

NOW = "2026-02-03T00:00:00+00:00"
WAL_TITLE = "Adopt SQLite WAL journaling"
ADVISOR_REPOSITORIES = ("verdicts", "decisions", "audit", "profiles")
ALLOWED_CALLS = frozenset(
    {
        ("verdicts", "add_verdict_with_evidence"),
        ("verdicts", "get"),
        ("verdicts", "list_by_project"),
        ("verdicts", "supersede"),
        ("verdicts", "add"),
        ("decisions", "append"),
        ("decisions", "list_for_verdict"),
        ("audit", "append"),
        ("audit", "list_for_project"),
        ("profiles", "get"),
        ("profiles", "upsert"),
    }
)


def _package() -> ContextPackage:
    return context_package(
        {
            ContextItemKind.MEMORY: (
                context_item(ContextItemKind.MEMORY, "use sqlite wal journaling", 1.0),
            ),
        },
        citations=(cite("c1", ContextItemKind.MEMORY, "memory-1"),),
    )


def _snapshot(connection: sqlite3.Connection) -> dict[str, list[tuple[object, ...]]]:
    names = [
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    kept = [name for name in names if name.startswith(("memory_", "code_"))]
    return {
        name: [tuple(row) for row in connection.execute(f"SELECT * FROM {name}")] for name in kept
    }


def _populate_memory(connection: sqlite3.Connection) -> None:
    connection.execute(
        "INSERT INTO memory_items (id, tenant_id, project_id, memory_type, state, "
        "confidence, content_hash, current_version_id, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "memory-1",
            TENANT,
            PROJECT,
            "PROJECT_MEMORY",
            "ACTIVE",
            "HIGH",
            "hash-memory-1",
            None,
            NOW,
            NOW,
        ),
    )
    connection.execute(
        "INSERT INTO memory_versions (id, tenant_id, project_id, memory_id, version_number, "
        "content, content_hash, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "version-1",
            TENANT,
            PROJECT,
            "memory-1",
            1,
            "use sqlite wal journaling",
            "hash-version-1",
            "local-user",
            NOW,
        ),
    )
    connection.execute(
        "UPDATE memory_items SET current_version_id = ? WHERE id = ?",
        ("version-1", "memory-1"),
    )
    connection.execute(
        "INSERT INTO memory_sources (id, tenant_id, project_id, memory_id, source_type, "
        "actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("source-1", TENANT, PROJECT, "memory-1", "NOTE", "local-user", NOW),
    )
    connection.execute(
        "INSERT INTO code_projects (tenant_id, project_id, canonical_root, created_at, "
        "updated_at) VALUES (?, ?, ?, ?, ?)",
        (TENANT, PROJECT, "/tmp/demo-repo", NOW, NOW),
    )
    connection.execute(
        "INSERT INTO code_files (tenant_id, project_id, relative_path, language, size, "
        "sha256, status, indexed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (TENANT, PROJECT, "src/app.py", "python", 42, "c" * 64, "INDEXED", NOW),
    )


class _SpyRepository:
    """Records every repository method call made through the unit of work."""

    def __init__(self, name: str, inner: object, calls: list[tuple[str, str]]) -> None:
        self._name = name
        self._inner = inner
        self._calls = calls

    def __getattr__(self, item: str) -> object:
        attr = getattr(self._inner, item)

        def call(*args: object, **kwargs: object) -> object:
            self._calls.append((self._name, item))
            return attr(*args, **kwargs)

        return call


class _SpyRepositories:
    """Exposes only advisor/audit repositories; memory and code are absent."""

    def __init__(self, inner: AdvisorRepositories, calls: list[tuple[str, str]]) -> None:
        self.verdicts = _SpyRepository("verdicts", inner.verdicts, calls)
        self.decisions = _SpyRepository("decisions", inner.decisions, calls)
        self.audit = _SpyRepository("audit", inner.audit, calls)
        self.profiles = _SpyRepository("profiles", inner.profiles, calls)

    def __getattr__(self, item: str) -> object:
        raise AssertionError(f"advisor service accessed unexpected repository {item!r}")


class _SpyUnitOfWork:
    """Real SQLite unit of work wrapped in spying repositories."""

    def __init__(self, connection: sqlite3.Connection, calls: list[tuple[str, str]]) -> None:
        self._inner = SqliteAdvisorUnitOfWork(connection)
        self._calls = calls

    @contextmanager
    def read(self) -> Iterator[object]:
        with self._inner.read() as repos:
            yield _SpyRepositories(repos, self._calls)

    @contextmanager
    def transaction(self) -> Iterator[object]:
        with self._inner.transaction() as repos:
            yield _SpyRepositories(repos, self._calls)


def _service(unit_of_work: object) -> AdvisorService:
    return AdvisorService(
        unit_of_work=unit_of_work,  # type: ignore[arg-type]
        context_builder=ScriptedContextBuilder(_package()),
        generator=RuleBasedDictamenGenerator(),
    )


def test_advisor_writes_no_memory_or_code_rows(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "advisor.db")
    _populate_memory(connection)
    before = _snapshot(connection)
    service = _service(SqliteAdvisorUnitOfWork(connection))

    result = service.evaluate(request_for(alternatives=(alternative("a1", WAL_TITLE),)))
    service.record_decision(
        result.verdict.id,
        DecisionOutcome.ACCEPT,
        "evidence is sufficient",
        "local-user",
        tenant_id=TENANT,
        project_id=PROJECT,
    )

    assert _snapshot(connection) == before
    assert before["memory_items"] != []
    assert before["code_files"] != []
    verdict_rows = connection.execute("SELECT COUNT(*) FROM advisor_verdicts").fetchone()
    audit_rows = connection.execute("SELECT COUNT(*) FROM audit_events").fetchone()
    assert int(verdict_rows[0]) == 1
    assert int(audit_rows[0]) == 2


def test_service_touches_only_advisor_and_audit_repositories(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "advisor.db")
    calls: list[tuple[str, str]] = []
    service = _service(_SpyUnitOfWork(connection, calls))

    result = service.evaluate(request_for(alternatives=(alternative("a1", WAL_TITLE),)))
    service.record_decision(
        result.verdict.id,
        DecisionOutcome.ACCEPT,
        "evidence is sufficient",
        "local-user",
        tenant_id=TENANT,
        project_id=PROJECT,
    )

    assert calls == [
        ("profiles", "get"),
        ("profiles", "get"),
        ("verdicts", "add_verdict_with_evidence"),
        ("audit", "append"),
        ("decisions", "append"),
        ("audit", "append"),
    ]
    assert {(name, method) for name, method in calls} <= ALLOWED_CALLS
    assert {name for name, _ in calls} <= set(ADVISOR_REPOSITORIES)


def test_advisor_unit_of_work_binds_only_advisor_and_audit_tables(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "advisor.db")

    with SqliteAdvisorUnitOfWork(connection).transaction() as repos:
        tables: set[str] = set()
        for name in ADVISOR_REPOSITORIES:
            tables.update(getattr(repos, name).tables)

    assert tables
    assert all(table.startswith(("advisor_", "audit_")) for table in tables)


def test_spy_repositories_expose_no_memory_or_code_repositories(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "advisor.db")
    calls: list[tuple[str, str]] = []
    with _SpyUnitOfWork(connection, calls).transaction() as repos:
        exposed = {name for name in dir(repos) if not name.startswith("_")}
    assert exposed == set(ADVISOR_REPOSITORIES)
