"""Repository tests for the code intelligence graph (S8, S9; D4, D6)."""

import sqlite3
from pathlib import Path

import pytest

from code_persistence_support import (
    NOW,
    TENANT,
    count_rows,
    extracted_symbol,
    open_database,
    resolved_edge,
    snapshot,
    unresolved_reference,
)
from mnemora.code_intel import (
    EdgeKind,
    Language,
    ReferenceKind,
    ResolutionConfidence,
    ResolutionStrategy,
    SymbolKind,
    UnresolvedReason,
    symbol_id,
)
from mnemora.infra.sqlite.code_edges import SqliteCodeEdgeRepository
from mnemora.infra.sqlite.code_files import CodeFileRecord, SqliteCodeFileRepository
from mnemora.infra.sqlite.code_projects import CodeProjectRecord, SqliteCodeProjectRepository
from mnemora.infra.sqlite.code_runs import (
    CodeIndexRunCounts,
    SqliteCodeIndexRunRepository,
)
from mnemora.infra.sqlite.code_symbols import SqliteCodeSymbolRepository
from mnemora.infra.sqlite.code_unresolved import SqliteCodeUnresolvedRefRepository
from mnemora.infra.sqlite.connection import transaction

PROJECT = "proj-1"


def _project_record(
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    *,
    canonical_root: str = "/tmp/authorized-project",
    languages: tuple[Language, ...] = (Language.PYTHON,),
    extra_ignores: tuple[str, ...] = (),
) -> CodeProjectRecord:
    return CodeProjectRecord(
        tenant_id=tenant_id,
        project_id=project_id,
        canonical_root=canonical_root,
        languages=languages,
        extra_ignores=extra_ignores,
        created_at=NOW,
        updated_at=NOW,
    )


def _file_record(
    relative_path: str,
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    language: Language = Language.PYTHON,
    size: int = 42,
    sha256: str = "a" * 64,
    status: str = "INDEXED",
    error: str | None = None,
    mtime_ns: int | None = 123,
) -> CodeFileRecord:
    return CodeFileRecord(
        tenant_id=tenant_id,
        project_id=project_id,
        relative_path=relative_path,
        language=language,
        size=size,
        sha256=sha256,
        status=status,
        error=error,
        mtime_ns=mtime_ns,
        indexed_at=NOW,
    )


def _seed_project_and_file(
    connection: sqlite3.Connection,
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    relative_path: str = "app/main.py",
) -> None:
    SqliteCodeProjectRepository(connection).upsert_project(_project_record(tenant_id, project_id))
    SqliteCodeFileRepository(connection).save_file(
        _file_record(relative_path, tenant_id=tenant_id, project_id=project_id)
    )


def _main_symbols():
    return (
        extracted_symbol("m", "main", "app.main.main"),
        extracted_symbol(
            "helper",
            "helper",
            "app.main.helper",
            kind=SymbolKind.CLASS,
            line=5,
        ),
    )


def _main_edges(connection: sqlite3.Connection) -> tuple[str, str]:
    source = symbol_id(TENANT, PROJECT, "app/main.py", SymbolKind.FUNCTION, "app.main.main")
    target = symbol_id(TENANT, PROJECT, "app/main.py", SymbolKind.CLASS, "app.main.helper")
    return source, target


def test_project_upsert_and_get_round_trips(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        repo = SqliteCodeProjectRepository(connection)
        record = _project_record(
            languages=(Language.PYTHON, Language.TYPESCRIPT),
            extra_ignores=("generated/**", "snapshots/"),
        )
        repo.upsert_project(record)
        assert repo.get_project(TENANT, PROJECT) == record

        updated = _project_record(
            canonical_root="/tmp/other-root",
            languages=(Language.PYTHON,),
            extra_ignores=("snapshots/",),
        )
        repo.upsert_project(updated)
        assert repo.get_project(TENANT, PROJECT) == updated
        assert count_rows(connection, "code_projects") == 1
        assert repo.get_project(TENANT, "missing") is None
    finally:
        connection.close()


def test_file_fingerprints_and_delete_file_cascade(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        _seed_project_and_file(connection)
        files = SqliteCodeFileRepository(connection)
        files.save_file(
            _file_record(
                "app/broken.py",
                status="PARSE_ERROR",
                error="syntax error",
                sha256="b" * 64,
                size=7,
                mtime_ns=None,
            )
        )
        files.save_file(_file_record("app/main.py", sha256="c" * 64, size=99))

        fingerprints = files.list_fingerprints(TENANT, PROJECT)
        assert [item.relative_path for item in fingerprints] == ["app/broken.py", "app/main.py"]
        broken = fingerprints[0]
        assert broken.status == "PARSE_ERROR"
        assert broken.error == "syntax error"
        assert broken.mtime_ns is None
        assert fingerprints[1].sha256 == "c" * 64
        assert fingerprints[1].size == 99
        assert files.get_file(TENANT, PROJECT, "app/main.py") is not None
        assert files.get_file(TENANT, PROJECT, "missing.py") is None

        symbols = SqliteCodeSymbolRepository(connection)
        source, target = _main_edges(connection)
        counts = symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="app/main.py",
            symbols=_main_symbols(),
            edges=(resolved_edge(source, target),),
            unresolved=(unresolved_reference(source, "external_call"),),
        )
        assert counts.symbols == 2
        assert counts.edges == 1
        assert counts.unresolved == 1
        assert counts.fts_rows == 2
        assert counts.fts_redacted == 0

        assert files.delete_file(TENANT, PROJECT, "app/main.py") is True
        assert files.delete_file(TENANT, PROJECT, "app/main.py") is False
        assert count_rows(connection, "code_files") == 1
        assert count_rows(connection, "code_symbols") == 0
        assert count_rows(connection, "code_edges") == 0
        assert count_rows(connection, "code_unresolved_refs") == 0
        assert count_rows(connection, "code_symbol_fts") == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_replace_file_derived_is_atomic_rolls_back_mid_replace(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        _seed_project_and_file(connection)
        symbols = SqliteCodeSymbolRepository(connection)
        source, target = _main_edges(connection)
        symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="app/main.py",
            symbols=_main_symbols(),
            edges=(resolved_edge(source, target),),
            unresolved=(unresolved_reference(source, "external_call"),),
        )
        before = snapshot(connection)

        with transaction(connection), pytest.raises(sqlite3.IntegrityError):
            symbols.replace_file_derived(
                tenant_id=TENANT,
                project_id=PROJECT,
                relative_path="app/main.py",
                symbols=(
                    extracted_symbol("new-main", "main", "app.main.main"),
                    extracted_symbol("new-helper", "helper2", "app.main.helper2"),
                ),
                # Unknown target symbol violates the FK after symbols and FTS
                # rows were already written inside the replace.
                edges=(resolved_edge(source, "missing-symbol-id"),),
                unresolved=(unresolved_reference(source, "new_external"),),
            )

        assert snapshot(connection) == before
    finally:
        connection.close()


def test_replace_file_derived_is_idempotent(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        _seed_project_and_file(connection)
        symbols = SqliteCodeSymbolRepository(connection)
        source, target = _main_edges(connection)
        arguments = {
            "tenant_id": TENANT,
            "project_id": PROJECT,
            "relative_path": "app/main.py",
            "symbols": _main_symbols(),
            "edges": (resolved_edge(source, target),),
            "unresolved": (unresolved_reference(source, "external_call"),),
        }

        first = symbols.replace_file_derived(**arguments)
        after_first = snapshot(connection)
        second = symbols.replace_file_derived(**arguments)
        after_second = snapshot(connection)

        assert first == second
        assert after_second == after_first
        assert count_rows(connection, "code_symbols") == 2
        assert count_rows(connection, "code_edges") == 1
        assert count_rows(connection, "code_unresolved_refs") == 1
        assert count_rows(connection, "code_symbol_fts") == 2
    finally:
        connection.close()


def test_replace_file_fts_sync_and_secret_redaction(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        _seed_project_and_file(connection)
        symbols = SqliteCodeSymbolRepository(connection)
        secret_doc = extracted_symbol(
            "issue",
            "issue_token",
            "app.main.issue_token",
            docstring="password=supersecret123",
        )
        secret_signature = extracted_symbol(
            "connect",
            "connect",
            "app.main.connect",
            line=8,
            signature='def connect(api_key="sk-1234567890abcdef")',
        )
        normal = extracted_symbol(
            "fetch",
            "fetch_users",
            "app.main.fetch_users",
            line=12,
            signature="def fetch_users(limit: int = 10) -> list[User]",
            docstring="Loads users from the local repository.",
        )
        counts = symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="app/main.py",
            symbols=(secret_doc, secret_signature, normal),
        )
        assert counts.symbols == 3
        assert counts.fts_rows == 1
        assert counts.fts_redacted == 2
        assert count_rows(connection, "code_symbols") == 3
        assert count_rows(connection, "code_symbol_fts") == 1

        hits = symbols.search_symbols("fetch_users", tenant_id=TENANT, project_id=PROJECT)
        assert [hit.qualified_name for hit in hits] == ["app.main.fetch_users"]
        assert hits[0].signature == "def fetch_users(limit: int = 10) -> list[User]"
        assert hits[0].path == "app/main.py"
        assert hits[0].kind is SymbolKind.FUNCTION
        assert hits[0].score > 0

        for forbidden_query in ("supersecret123", "1234567890abcdef", "issue_token"):
            assert (
                symbols.search_symbols(forbidden_query, tenant_id=TENANT, project_id=PROJECT) == ()
            )
        fts_rows = connection.execute("SELECT * FROM code_symbol_fts").fetchall()
        assert len(fts_rows) == 1

        # Replacing the file removes stale FTS rows and can re-index clean data.
        counts = symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="app/main.py",
            symbols=(extracted_symbol("other", "other_fn", "app.main.other_fn"),),
        )
        assert counts.fts_rows == 1
        assert symbols.search_symbols("fetch_users", tenant_id=TENANT, project_id=PROJECT) == ()
        assert [
            hit.qualified_name
            for hit in symbols.search_symbols("other_fn", tenant_id=TENANT, project_id=PROJECT)
        ] == ["app.main.other_fn"]
    finally:
        connection.close()


def test_symbol_read_queries_by_id_and_qualified_name(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        _seed_project_and_file(connection)
        SqliteCodeFileRepository(connection).save_file(_file_record("app/other.py"))
        symbols = SqliteCodeSymbolRepository(connection)
        symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="app/main.py",
            symbols=_main_symbols(),
        )
        symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="app/other.py",
            symbols=(
                extracted_symbol(
                    "dup", "main", "app.main.main", kind=SymbolKind.FUNCTION, exported=True
                ),
            ),
        )

        identifier = symbol_id(TENANT, PROJECT, "app/main.py", SymbolKind.FUNCTION, "app.main.main")
        stored = symbols.get_symbol(identifier, tenant_id=TENANT, project_id=PROJECT)
        assert stored is not None
        assert stored.id == identifier
        assert stored.name == "main"
        assert stored.kind is SymbolKind.FUNCTION
        assert stored.file_path == "app/main.py"
        assert stored.start_line == 1
        assert stored.start_column == 1
        assert stored.end_line == 1
        assert stored.end_column == 10
        assert stored.exported is False
        assert stored.parent_symbol_id is None
        assert symbols.get_symbol(identifier, tenant_id="other", project_id=PROJECT) is None

        matches = symbols.find_symbols_by_qualified_name(
            "app.main.main", tenant_id=TENANT, project_id=PROJECT
        )
        assert [match.file_path for match in matches] == ["app/main.py", "app/other.py"]
        assert matches[1].exported is True
        assert (
            symbols.find_symbols_by_qualified_name(
                "app.main.main", tenant_id="other", project_id=PROJECT
            )
            == ()
        )
    finally:
        connection.close()


def test_replace_file_persists_parent_symbol_links(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        _seed_project_and_file(connection)
        symbols = SqliteCodeSymbolRepository(connection)
        counts = symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="app/main.py",
            symbols=(
                extracted_symbol(
                    "child",
                    "run",
                    "app.main.Worker.run",
                    kind=SymbolKind.METHOD,
                    parent_key="parent",
                    line=4,
                ),
                extracted_symbol(
                    "parent",
                    "Worker",
                    "app.main.Worker",
                    kind=SymbolKind.CLASS,
                ),
            ),
        )
        assert counts.symbols == 2
        parent = symbols.find_symbols_by_qualified_name(
            "app.main.Worker", tenant_id=TENANT, project_id=PROJECT
        )[0]
        child = symbols.find_symbols_by_qualified_name(
            "app.main.Worker.run", tenant_id=TENANT, project_id=PROJECT
        )[0]
        assert child.parent_symbol_id == parent.id
        assert parent.parent_symbol_id is None
    finally:
        connection.close()


def test_fts_search_uses_bm25_scope_filters_and_sanitizer(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        _seed_project_and_file(connection)
        _seed_project_and_file(connection, project_id="proj-2", relative_path="app/main.py")
        _seed_project_and_file(connection, tenant_id="other-tenant", relative_path="app/main.py")
        symbols = SqliteCodeSymbolRepository(connection)
        symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="app/main.py",
            symbols=(
                extracted_symbol("a", "parser_alpha", "app.main.parser_alpha"),
                extracted_symbol(
                    "b",
                    "loader",
                    "app.main.loader",
                    docstring="parser utilities for documents",
                    line=3,
                ),
            ),
        )
        symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id="proj-2",
            relative_path="app/main.py",
            symbols=(extracted_symbol("other", "parser_other", "app.main.parser_other"),),
        )
        symbols.replace_file_derived(
            tenant_id="other-tenant",
            project_id=PROJECT,
            relative_path="app/main.py",
            symbols=(extracted_symbol("third", "parser_third", "app.main.parser_third"),),
        )

        hits = symbols.search_symbols("parser", tenant_id=TENANT, project_id=PROJECT)
        assert {hit.qualified_name for hit in hits} == {
            "app.main.parser_alpha",
            "app.main.loader",
        }
        assert [hit.score for hit in hits] == sorted([hit.score for hit in hits], reverse=True)
        assert all(hit.tenant_id == TENANT and hit.project_id == PROJECT for hit in hits)

        # Sanitizer strips operators and punctuation so FTS syntax never breaks.
        for raw_query in ("(parser)!!!", '"parser"*', "[parser];--"):
            sanitized = symbols.search_symbols(raw_query, tenant_id=TENANT, project_id=PROJECT)
            assert {hit.qualified_name for hit in sanitized} == {
                "app.main.parser_alpha",
                "app.main.loader",
            }
        assert symbols.search_symbols('"', tenant_id=TENANT, project_id=PROJECT) == ()
        assert symbols.search_symbols("   ", tenant_id=TENANT, project_id=PROJECT) == ()
        assert (
            symbols.search_symbols("parser", tenant_id=TENANT, project_id=PROJECT, limit=1)
            == hits[:1]
        )
    finally:
        connection.close()


def test_edge_queries_list_incoming_and_outgoing(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        _seed_project_and_file(connection)
        SqliteCodeFileRepository(connection).save_file(_file_record("app/caller.py"))
        symbols = SqliteCodeSymbolRepository(connection)
        source, target = _main_edges(connection)
        other_source = symbol_id(
            TENANT, PROJECT, "app/caller.py", SymbolKind.FUNCTION, "app.caller.call"
        )
        symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="app/main.py",
            symbols=_main_symbols(),
        )
        symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="app/caller.py",
            symbols=(extracted_symbol("call", "call", "app.caller.call"),),
            edges=(
                resolved_edge(source, target),
                resolved_edge(
                    other_source,
                    target,
                    edge_kind=EdgeKind.REFERENCES,
                    strategy=ResolutionStrategy.LOCAL_DEFINITION,
                ),
                resolved_edge(target, other_source, edge_kind=EdgeKind.REFERENCES),
            ),
        )

        edges = SqliteCodeEdgeRepository(connection)
        outgoing = edges.list_outgoing(target, tenant_id=TENANT, project_id=PROJECT)
        assert [edge.target_symbol_id for edge in outgoing] == [other_source]
        assert outgoing[0].edge_kind is EdgeKind.REFERENCES
        main_outgoing = edges.list_outgoing(source, tenant_id=TENANT, project_id=PROJECT)
        assert [(edge.source_symbol_id, edge.target_symbol_id) for edge in main_outgoing] == [
            (source, target)
        ]
        assert main_outgoing[0].edge_kind is EdgeKind.CALLS
        assert main_outgoing[0].confidence is ResolutionConfidence.RESOLVED_EXACT
        assert main_outgoing[0].strategy is ResolutionStrategy.IMPORT_RESOLUTION
        assert main_outgoing[0].evidence_source == "python:call_expression"
        assert main_outgoing[0].ref_start_line == 3

        incoming = edges.list_incoming(target, tenant_id=TENANT, project_id=PROJECT)
        assert {edge.source_symbol_id for edge in incoming} == {other_source, source}
        assert incoming == edges.list_incoming(target, tenant_id=TENANT, project_id=PROJECT)
        assert edges.list_incoming(target, tenant_id=TENANT, project_id="proj-2") == ()
        assert edges.list_outgoing(source, tenant_id=TENANT, project_id="proj-2") == ()
    finally:
        connection.close()


def test_unresolved_refs_persist_candidates_and_deduplicate(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        _seed_project_and_file(connection)
        symbols = SqliteCodeSymbolRepository(connection)
        source, _ = _main_edges(connection)
        candidate_b = "id-b"
        candidate_a = "id-a"
        ambiguous = unresolved_reference(
            source,
            "shared",
            confidence=ResolutionConfidence.AMBIGUOUS,
            reason=UnresolvedReason.MULTIPLE_CANDIDATES,
            candidates=tuple(sorted((candidate_b, candidate_a))),
        )
        dynamic = unresolved_reference(
            source,
            "getattr",
            confidence=ResolutionConfidence.UNSUPPORTED_DYNAMIC,
            reason=UnresolvedReason.DYNAMIC_DISPATCH,
        )
        external = unresolved_reference(
            source,
            "requests.get",
            reference_kind=ReferenceKind.CALLS,
            reason=UnresolvedReason.EXTERNAL_DEPENDENCY,
        )
        counts = symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="app/main.py",
            symbols=_main_symbols(),
            unresolved=(ambiguous, dynamic, external, external),
        )
        assert counts.unresolved == 3

        repo = SqliteCodeUnresolvedRefRepository(connection)
        stored = repo.list_unresolved(TENANT, PROJECT, source_symbol_id=source)
        assert len(stored) == 3
        by_name = {item.name: item for item in stored}
        assert by_name["shared"].candidates == tuple(sorted((candidate_b, candidate_a)))
        assert by_name["shared"].confidence is ResolutionConfidence.AMBIGUOUS
        assert by_name["shared"].reason is UnresolvedReason.MULTIPLE_CANDIDATES
        assert by_name["getattr"].confidence is ResolutionConfidence.UNSUPPORTED_DYNAMIC
        assert by_name["requests.get"].reason is UnresolvedReason.EXTERNAL_DEPENDENCY
        for item in stored:
            assert item.retry_state == "PENDING"
            assert item.retry_count == 0
            assert item.last_attempt_at is None
            assert item.kind is ReferenceKind.CALLS
        assert repo.list_unresolved(TENANT, PROJECT, source_symbol_id="other") == ()
        assert repo.list_unresolved(TENANT, "proj-2") == ()
    finally:
        connection.close()


def test_index_runs_lifecycle_and_project_cascade(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        SqliteCodeProjectRepository(connection).upsert_project(_project_record())
        runs = SqliteCodeIndexRunRepository(connection)
        runs.start_run(
            run_id="run-1",
            tenant_id=TENANT,
            project_id=PROJECT,
            kind="index",
            started_at="2026-02-03T00:00:00+00:00",
        )
        started = runs.get_run("run-1", tenant_id=TENANT, project_id=PROJECT)
        assert started is not None
        assert started.kind == "index"
        assert started.status == "RUNNING"
        assert started.finished_at is None
        assert started.counts == CodeIndexRunCounts()
        assert started.error_summary is None

        counts = CodeIndexRunCounts(
            files_seen=10,
            files_created=8,
            files_modified=1,
            files_unchanged=0,
            files_deleted=0,
            files_moved=0,
            files_skipped=1,
            files_errored=0,
            symbols_indexed=42,
            edges_indexed=17,
            unresolved_indexed=3,
            duplicates_dropped=2,
            unsupported_constructs=1,
        )
        runs.finish_run(
            "run-1",
            tenant_id=TENANT,
            project_id=PROJECT,
            status="SUCCEEDED",
            finished_at="2026-02-03T00:00:05+00:00",
            counts=counts,
            duration_ms=5000,
        )
        finished = runs.get_run("run-1", tenant_id=TENANT, project_id=PROJECT)
        assert finished is not None
        assert finished.status == "SUCCEEDED"
        assert finished.finished_at == "2026-02-03T00:00:05+00:00"
        assert finished.counts == counts
        assert finished.duration_ms == 5000

        runs.start_run(
            run_id="run-2",
            tenant_id=TENANT,
            project_id=PROJECT,
            kind="sync",
            started_at="2026-02-03T01:00:00+00:00",
        )
        runs.finish_run(
            "run-2",
            tenant_id=TENANT,
            project_id=PROJECT,
            status="FAILED",
            finished_at="2026-02-03T01:00:01+00:00",
            error_summary="one file failed to parse",
        )
        listed = runs.list_runs(TENANT, PROJECT)
        assert [run.id for run in listed] == ["run-2", "run-1"]
        assert listed[0].error_summary == "one file failed to parse"
        assert runs.list_runs(TENANT, "proj-2") == ()

        with pytest.raises(sqlite3.IntegrityError):
            runs.start_run(
                run_id="run-missing-project",
                tenant_id=TENANT,
                project_id="missing",
                kind="sync",
                started_at="2026-02-03T02:00:00+00:00",
            )

        connection.execute(
            "DELETE FROM code_projects WHERE tenant_id = ? AND project_id = ?",
            (TENANT, PROJECT),
        )
        assert count_rows(connection, "code_index_runs") == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_index_run_partial_status_all_counts_and_duration_round_trip(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        SqliteCodeProjectRepository(connection).upsert_project(_project_record())
        runs = SqliteCodeIndexRunRepository(connection)
        runs.start_run(
            run_id="run-partial",
            tenant_id=TENANT,
            project_id=PROJECT,
            kind="sync",
            started_at="2026-02-03T00:00:00+00:00",
        )
        counts = CodeIndexRunCounts(
            files_seen=14,
            files_created=3,
            files_modified=4,
            files_unchanged=5,
            files_deleted=1,
            files_moved=1,
            files_skipped=2,
            files_errored=1,
            symbols_indexed=31,
            edges_indexed=12,
            unresolved_indexed=4,
            duplicates_dropped=6,
            unsupported_constructs=5,
        )
        runs.finish_run(
            "run-partial",
            tenant_id=TENANT,
            project_id=PROJECT,
            status="PARTIAL",
            finished_at="2026-02-03T00:00:02+00:00",
            counts=counts,
            error_summary="1 file(s) with errors",
            duration_ms=2345,
        )
        stored = runs.get_run("run-partial", tenant_id=TENANT, project_id=PROJECT)
        assert stored is not None
        assert stored.status == "PARTIAL"
        assert stored.counts == counts
        assert stored.duration_ms == 2345
        assert stored.error_summary == "1 file(s) with errors"
        assert runs.list_runs(TENANT, PROJECT) == (stored,)
        assert runs.list_running(TENANT, PROJECT) == ()
    finally:
        connection.close()


def test_index_runs_are_scoped_by_tenant_and_project(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        SqliteCodeProjectRepository(connection).upsert_project(_project_record())
        SqliteCodeProjectRepository(connection).upsert_project(_project_record(project_id="proj-2"))
        SqliteCodeProjectRepository(connection).upsert_project(
            _project_record(tenant_id="other-tenant", project_id=PROJECT)
        )
        runs = SqliteCodeIndexRunRepository(connection)
        runs.start_run(
            run_id="run-1",
            tenant_id=TENANT,
            project_id=PROJECT,
            kind="index",
            started_at="2026-02-03T00:00:00+00:00",
        )

        # Another tenant or project can neither read nor overwrite this run.
        assert runs.get_run("run-1", tenant_id="other-tenant", project_id=PROJECT) is None
        assert runs.get_run("run-1", tenant_id=TENANT, project_id="proj-2") is None
        cross_counts = CodeIndexRunCounts(files_seen=99)
        runs.finish_run(
            "run-1",
            tenant_id="other-tenant",
            project_id=PROJECT,
            status="FAILED",
            finished_at="2026-02-03T00:00:09+00:00",
            counts=cross_counts,
            error_summary="cross-tenant overwrite",
        )
        runs.finish_run(
            "run-1",
            tenant_id=TENANT,
            project_id="proj-2",
            status="FAILED",
            finished_at="2026-02-03T00:00:09+00:00",
            counts=cross_counts,
            error_summary="cross-project overwrite",
        )
        unchanged = runs.get_run("run-1", tenant_id=TENANT, project_id=PROJECT)
        assert unchanged is not None
        assert unchanged.status == "RUNNING"
        assert unchanged.finished_at is None
        assert unchanged.counts == CodeIndexRunCounts()
        assert unchanged.error_summary is None

        runs.finish_run(
            "run-1",
            tenant_id=TENANT,
            project_id=PROJECT,
            status="SUCCEEDED",
            finished_at="2026-02-03T00:00:05+00:00",
        )
        finished = runs.get_run("run-1", tenant_id=TENANT, project_id=PROJECT)
        assert finished is not None
        assert finished.status == "SUCCEEDED"
    finally:
        connection.close()
