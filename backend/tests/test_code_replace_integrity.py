"""Regression tests for derived-row replacement, FTS rowids and conflict handling.

Covers R1-001 (incoming edge preservation), R3-dup-symbol-identity,
R3/R4-fts-delete-scan and R3-insert-or-ignore-masks (items 1, 6, 7, 8).
"""

import sqlite3
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from code_persistence_support import (
    CODE_TABLES,
    NOW,
    PROJECT,
    TENANT,
    FailingConnection,
    count_rows,
    extracted_symbol,
    open_database,
    resolved_edge,
    unresolved_reference,
)
from mnemora.code_intel import (
    EdgeKind,
    Language,
    ReferenceKind,
    ResolutionConfidence,
    ResolutionStrategy,
    SourceSpan,
    SymbolKind,
    UnresolvedReason,
    symbol_id,
)
from mnemora.infra.sqlite.code_edges import SqliteCodeEdgeRepository
from mnemora.infra.sqlite.code_files import CodeFileRecord, SqliteCodeFileRepository
from mnemora.infra.sqlite.code_projects import CodeProjectRecord, SqliteCodeProjectRepository
from mnemora.infra.sqlite.code_symbols import SqliteCodeSymbolRepository
from mnemora.infra.sqlite.code_unresolved import SqliteCodeUnresolvedRefRepository
from mnemora.infra.sqlite.connection import transaction

CALLEE_PATH = "app/callee.py"
CALLER_PATH = "app/caller.py"


def _seed_files(connection: sqlite3.Connection, *paths: str) -> None:
    SqliteCodeProjectRepository(connection).upsert_project(
        CodeProjectRecord(
            tenant_id=TENANT,
            project_id=PROJECT,
            canonical_root="/tmp/authorized-project",
            languages=(),
            extra_ignores=(),
            created_at=NOW,
            updated_at=NOW,
        )
    )
    files = SqliteCodeFileRepository(connection)
    for path in paths:
        files.save_file(
            CodeFileRecord(
                tenant_id=TENANT,
                project_id=PROJECT,
                relative_path=path,
                language=Language.PYTHON,
                size=42,
                sha256="a" * 64,
                status="INDEXED",
                indexed_at=NOW,
            )
        )


def _callee_id(qualified_name: str = "app.callee.fetch") -> str:
    return symbol_id(TENANT, PROJECT, CALLEE_PATH, SymbolKind.FUNCTION, qualified_name)


def _caller_id() -> str:
    return symbol_id(TENANT, PROJECT, CALLER_PATH, SymbolKind.FUNCTION, "app.caller.call_site")


def _callee_symbols(
    qualified_name: str = "app.callee.fetch",
    *,
    name: str | None = None,
    line: int = 1,
    signature: str | None = None,
):
    return (
        extracted_symbol(
            "callee",
            name or qualified_name.rsplit(".", 1)[-1],
            qualified_name,
            line=line,
            signature=signature,
        ),
    )


def _caller_symbols():
    return (extracted_symbol("caller", "call_site", "app.caller.call_site", line=1),)


def _seed_caller_to_callee(connection: sqlite3.Connection, **callee_kwargs) -> None:
    _seed_files(connection, CALLEE_PATH, CALLER_PATH)
    symbols = SqliteCodeSymbolRepository(connection)
    symbols.replace_file_derived(
        tenant_id=TENANT,
        project_id=PROJECT,
        relative_path=CALLEE_PATH,
        symbols=_callee_symbols(**callee_kwargs),
    )
    symbols.replace_file_derived(
        tenant_id=TENANT,
        project_id=PROJECT,
        relative_path=CALLER_PATH,
        symbols=_caller_symbols(),
        edges=(resolved_edge(_caller_id(), _callee_id(), evidence="python:call_expression"),),
    )


def _target_removed_refs(connection: sqlite3.Connection):
    return SqliteCodeUnresolvedRefRepository(connection).list_unresolved(
        TENANT, PROJECT, source_symbol_id=_caller_id()
    )


def _assert_fts_delete_uses_rowid_lookup(connection: sqlite3.Connection, statement: str) -> None:
    plan = connection.execute(f"EXPLAIN QUERY PLAN {statement}").fetchall()
    details = [str(row["detail"]) for row in plan]
    virtual_table_steps = [
        detail
        for detail in details
        if "code_symbol_fts" in detail and "VIRTUAL TABLE INDEX 0:" in detail
    ]
    assert virtual_table_steps, (statement, details)
    # A rowid lookup carries a constraint after `INDEX 0:` (normally `=`),
    # whereas a `symbol_id`-only predicate does a full virtual table scan.
    assert any(
        "=" in detail.split("VIRTUAL TABLE INDEX 0:", 1)[1] for detail in virtual_table_steps
    ), (statement, details)


def _full_snapshot(connection: sqlite3.Connection) -> dict[str, list[tuple[object, ...]]]:
    return {
        table: sorted(
            tuple(row) for row in connection.execute(f"SELECT rowid, * FROM {table}").fetchall()
        )
        for table in CODE_TABLES
    }


def _fts_rowids(connection: sqlite3.Connection) -> list[int]:
    return [
        int(row[0])
        for row in connection.execute("SELECT rowid FROM code_symbol_fts ORDER BY rowid").fetchall()
    ]


def _symbol_rowids(connection: sqlite3.Connection) -> list[int]:
    return [
        int(row[0])
        for row in connection.execute("SELECT rowid FROM code_symbols ORDER BY rowid").fetchall()
    ]


def _seed_stage_fixture(connection: sqlite3.Connection) -> None:
    caller_path = "app/caller.py"
    callee_path = CALLEE_PATH
    util_path = "app/util.py"
    _seed_files(connection, caller_path, callee_path, util_path)
    symbols = SqliteCodeSymbolRepository(connection)
    util_id = symbol_id(TENANT, PROJECT, util_path, SymbolKind.FUNCTION, "app.util.helper")
    old_callee_id = symbol_id(TENANT, PROJECT, callee_path, SymbolKind.FUNCTION, "app.callee.fetch")
    caller_id = symbol_id(TENANT, PROJECT, caller_path, SymbolKind.FUNCTION, "app.caller.call_site")
    symbols.replace_file_derived(
        tenant_id=TENANT,
        project_id=PROJECT,
        relative_path=util_path,
        symbols=(extracted_symbol("util", "helper", "app.util.helper"),),
    )
    symbols.replace_file_derived(
        tenant_id=TENANT,
        project_id=PROJECT,
        relative_path=callee_path,
        symbols=(extracted_symbol("fetch", "fetch", "app.callee.fetch"),),
        edges=(resolved_edge(old_callee_id, util_id),),
        unresolved=(unresolved_reference(old_callee_id, "external_call"),),
    )
    symbols.replace_file_derived(
        tenant_id=TENANT,
        project_id=PROJECT,
        relative_path=caller_path,
        symbols=(extracted_symbol("call_site", "call_site", "app.caller.call_site"),),
        edges=(resolved_edge(caller_id, old_callee_id),),
    )


def _replace_callee(symbols: SqliteCodeSymbolRepository) -> None:
    util_id = symbol_id(TENANT, PROJECT, "app/util.py", SymbolKind.FUNCTION, "app.util.helper")
    fresh_id = symbol_id(
        TENANT, PROJECT, CALLEE_PATH, SymbolKind.FUNCTION, "app.callee.fetch_fresh"
    )
    symbols.replace_file_derived(
        tenant_id=TENANT,
        project_id=PROJECT,
        relative_path=CALLEE_PATH,
        symbols=(extracted_symbol("fresh", "fetch_fresh", "app.callee.fetch_fresh", line=3),),
        edges=(resolved_edge(fresh_id, util_id),),
        unresolved=(unresolved_reference(fresh_id, "new_external"),),
    )


def _stage_predicate(stage: str):
    def should_fail(sql: str, parameters: Sequence[object] | Mapping[str, object]) -> bool:
        compact = " ".join(sql.upper().split())
        params = () if isinstance(parameters, Mapping) else tuple(parameters)
        if stage == "convert_ref_insert":
            return compact.startswith("INSERT INTO CODE_UNRESOLVED_REFS") and (
                "target_removed" in params
            )
        if stage == "symbol_upsert":
            return compact.startswith("INSERT INTO CODE_SYMBOLS")
        if stage == "edge_insert":
            return compact.startswith("INSERT INTO CODE_EDGES")
        if stage == "unresolved_insert":
            return (
                compact.startswith("INSERT INTO CODE_UNRESOLVED_REFS")
                and "target_removed" not in params
            )
        if stage == "old_edge_delete":
            return compact.startswith("DELETE FROM CODE_EDGES")
        if stage == "old_unresolved_delete":
            return compact.startswith("DELETE FROM CODE_UNRESOLVED_REFS")
        if stage == "fts_insert":
            return compact.startswith("INSERT INTO CODE_SYMBOL_FTS")
        if stage == "fts_delete":
            return compact.startswith("DELETE FROM CODE_SYMBOL_FTS")
        raise AssertionError(f"unknown stage {stage!r}")

    return should_fail


def test_incoming_edge_survives_callee_reindex_and_body_change(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        _seed_caller_to_callee(connection)
        symbols = SqliteCodeSymbolRepository(connection)
        edges = SqliteCodeEdgeRepository(connection)

        incoming = edges.list_incoming(_callee_id(), tenant_id=TENANT, project_id=PROJECT)
        assert [(edge.source_symbol_id, edge.target_symbol_id) for edge in incoming] == [
            (_caller_id(), _callee_id())
        ]

        # Same symbol re-indexed: the incoming edge from the other file survives.
        symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path=CALLEE_PATH,
            symbols=_callee_symbols(),
        )
        assert [
            edge.source_symbol_id
            for edge in edges.list_incoming(_callee_id(), tenant_id=TENANT, project_id=PROJECT)
        ] == [_caller_id()]

        # Body-only change: same identity (id), new line and signature; edge survives.
        symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path=CALLEE_PATH,
            symbols=_callee_symbols(line=12, signature="def fetch() -> int"),
        )
        assert [
            edge.source_symbol_id
            for edge in edges.list_incoming(_callee_id(), tenant_id=TENANT, project_id=PROJECT)
        ] == [_caller_id()]
        stored = symbols.get_symbol(_callee_id(), tenant_id=TENANT, project_id=PROJECT)
        assert stored is not None
        assert stored.start_line == 12
        assert stored.signature == "def fetch() -> int"
        assert _target_removed_refs(connection) == ()
    finally:
        connection.close()


def test_renamed_or_removed_callee_turns_incoming_edge_into_pending_ref(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        _seed_caller_to_callee(connection)
        symbols = SqliteCodeSymbolRepository(connection)
        edges = SqliteCodeEdgeRepository(connection)

        counts = symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path=CALLEE_PATH,
            symbols=_callee_symbols("app.callee.fetch_fresh", name="fetch_fresh", line=4),
        )
        assert counts.symbols == 1
        assert symbols.get_symbol(_callee_id(), tenant_id=TENANT, project_id=PROJECT) is None
        assert edges.list_incoming(_callee_id(), tenant_id=TENANT, project_id=PROJECT) == ()
        assert edges.list_outgoing(_caller_id(), tenant_id=TENANT, project_id=PROJECT) == ()

        refs = _target_removed_refs(connection)
        assert len(refs) == 1
        ref = refs[0]
        assert ref.source_symbol_id == _caller_id()
        assert ref.kind is ReferenceKind.CALLS
        assert ref.name == "app.callee.fetch"
        assert ref.confidence is ResolutionConfidence.UNRESOLVED
        assert ref.reason is UnresolvedReason.TARGET_REMOVED
        assert ref.candidates == ("app.callee.fetch",)
        assert ref.strategy is ResolutionStrategy.IMPORT_RESOLUTION
        assert ref.evidence_source == "python:call_expression"
        assert ref.ref_start_line == 3
        assert ref.retry_state == "PENDING"
        assert ref.retry_count == 0
        assert ref.last_attempt_at is None

        # Removing the symbol outright produces the same conversion (and no duplicate).
        symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path=CALLEE_PATH,
            symbols=(),
        )
        assert len(_target_removed_refs(connection)) == 1
        assert count_rows(connection, "code_symbols") == 1
        assert count_rows(connection, "code_edges") == 0
    finally:
        connection.close()


def test_delete_file_converts_incoming_edges_and_removes_own_rows(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        _seed_caller_to_callee(connection)
        symbols = SqliteCodeSymbolRepository(connection)
        edges = SqliteCodeEdgeRepository(connection)
        files = SqliteCodeFileRepository(connection)

        # The callee file also owns an outgoing unresolved ref and an FTS row.
        callee_symbols = _callee_symbols()
        first = symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path=CALLEE_PATH,
            symbols=callee_symbols,
            unresolved=(unresolved_reference(_callee_id(), "external_dependency_call"),),
        )
        assert first.unresolved == 1
        assert files.delete_file(TENANT, PROJECT, CALLEE_PATH) is True

        assert files.get_file(TENANT, PROJECT, CALLEE_PATH) is None
        assert count_rows(connection, "code_files") == 1
        assert count_rows(connection, "code_symbols") == 1
        assert edges.list_incoming(_callee_id(), tenant_id=TENANT, project_id=PROJECT) == ()
        assert edges.list_outgoing(_caller_id(), tenant_id=TENANT, project_id=PROJECT) == ()
        assert (
            SqliteCodeUnresolvedRefRepository(connection).list_unresolved(
                TENANT, PROJECT, source_symbol_id=_callee_id()
            )
            == ()
        )
        refs = _target_removed_refs(connection)
        assert len(refs) == 1
        assert refs[0].reason is UnresolvedReason.TARGET_REMOVED
        assert refs[0].name == "app.callee.fetch"
        assert refs[0].candidates == ("app.callee.fetch",)
        assert refs[0].retry_state == "PENDING"

        # FTS rows mirror exactly the remaining symbols.
        fts_rowids = [
            int(row[0])
            for row in connection.execute(
                "SELECT rowid FROM code_symbol_fts ORDER BY rowid"
            ).fetchall()
        ]
        symbol_rowids = [
            int(row[0])
            for row in connection.execute(
                "SELECT rowid FROM code_symbols ORDER BY rowid"
            ).fetchall()
        ]
        assert fts_rowids == symbol_rowids
        assert files.delete_file(TENANT, PROJECT, CALLEE_PATH) is False
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_replace_conversion_rolls_back_atomically_when_mid_replace_fails(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        _seed_caller_to_callee(connection)
        symbols = SqliteCodeSymbolRepository(connection)
        before = {
            table: connection.execute(f"SELECT * FROM {table}").fetchall()
            for table in ("code_symbols", "code_edges", "code_unresolved_refs", "code_symbol_fts")
        }

        with transaction(connection), pytest.raises(sqlite3.IntegrityError):
            symbols.replace_file_derived(
                tenant_id=TENANT,
                project_id=PROJECT,
                relative_path=CALLEE_PATH,
                symbols=_callee_symbols("app.callee.fetch_fresh", name="fetch_fresh", line=4),
                # Unknown target violates the FK after the replacement started.
                edges=(resolved_edge(_callee_id(), "missing-symbol-id"),),
            )

        after = {
            table: connection.execute(f"SELECT * FROM {table}").fetchall()
            for table in ("code_symbols", "code_edges", "code_unresolved_refs", "code_symbol_fts")
        }
        assert {table: [tuple(row) for row in rows] for table, rows in after.items()} == {
            table: [tuple(row) for row in rows] for table, rows in before.items()
        }
        assert len(_target_removed_refs(connection)) == 0
    finally:
        connection.close()


def test_replace_preserves_incoming_edge_idempotently(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        _seed_caller_to_callee(connection)
        symbols = SqliteCodeSymbolRepository(connection)
        arguments = {
            "tenant_id": TENANT,
            "project_id": PROJECT,
            "relative_path": CALLEE_PATH,
            "symbols": _callee_symbols(),
        }
        before_edges = [
            tuple(row)
            for row in connection.execute(
                "SELECT * FROM code_edges ORDER BY source_symbol_id, target_symbol_id"
            ).fetchall()
        ]
        before_fts = [
            tuple(row) for row in connection.execute("SELECT * FROM code_symbol_fts").fetchall()
        ]

        first = symbols.replace_file_derived(**arguments)
        second = symbols.replace_file_derived(**arguments)

        after_edges = [
            tuple(row)
            for row in connection.execute(
                "SELECT * FROM code_edges ORDER BY source_symbol_id, target_symbol_id"
            ).fetchall()
        ]
        after_fts = [
            tuple(row) for row in connection.execute("SELECT * FROM code_symbol_fts").fetchall()
        ]
        assert first == second
        assert after_edges == before_edges
        assert after_fts == before_fts
        assert count_rows(connection, "code_symbols") == 2
        assert count_rows(connection, "code_edges") == 1
        assert count_rows(connection, "code_symbol_fts") == 2
    finally:
        connection.close()


def test_duplicate_symbols_keep_first_count_dropped_and_keep_edges(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        _seed_files(connection, "app/main.py", "app/other.py")
        symbols = SqliteCodeSymbolRepository(connection)
        property_kept = extracted_symbol(
            "prop_get",
            "value",
            "app.main.Worker.value",
            kind=SymbolKind.PROPERTY,
            line=3,
            signature="@property",
        )
        property_dropped = extracted_symbol(
            "prop_set",
            "value",
            "app.main.Worker.value",
            kind=SymbolKind.PROPERTY,
            line=7,
            signature="@value.setter",
        )
        overload_kept = extracted_symbol(
            "overload_int",
            "parse",
            "app.main.parse",
            kind=SymbolKind.FUNCTION,
            line=11,
            signature="def parse(x: int) -> int",
        )
        overload_dropped = extracted_symbol(
            "overload_str",
            "parse",
            "app.main.parse",
            kind=SymbolKind.FUNCTION,
            line=15,
            signature="def parse(x: str) -> str",
        )
        other_id = symbol_id(TENANT, PROJECT, "app/other.py", SymbolKind.FUNCTION, "app.other.call")
        symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="app/other.py",
            symbols=(extracted_symbol("call", "call", "app.other.call"),),
        )
        counts = symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="app/main.py",
            symbols=(property_dropped, overload_dropped, property_kept, overload_kept),
            edges=(
                # The caller resolves the duplicate identity to its deterministic id,
                # which is the kept symbol's id.
                resolved_edge(
                    other_id,
                    symbol_id(
                        TENANT,
                        PROJECT,
                        "app/main.py",
                        SymbolKind.PROPERTY,
                        "app.main.Worker.value",
                    ),
                ),
            ),
        )

        assert counts.symbols == 2
        assert counts.duplicates_dropped == 2
        assert counts.edges == 1
        assert count_rows(connection, "code_symbols") == 3
        kept_property = symbols.find_symbols_by_qualified_name(
            "app.main.Worker.value", tenant_id=TENANT, project_id=PROJECT
        )
        assert [item.start_line for item in kept_property] == [3]
        assert kept_property[0].signature == "@property"
        kept_function = symbols.find_symbols_by_qualified_name(
            "app.main.parse", tenant_id=TENANT, project_id=PROJECT
        )
        assert [item.start_line for item in kept_function] == [11]
        assert kept_function[0].signature == "def parse(x: int) -> int"

        edges = SqliteCodeEdgeRepository(connection)
        incoming = edges.list_incoming(kept_property[0].id, tenant_id=TENANT, project_id=PROJECT)
        assert [edge.source_symbol_id for edge in incoming] == [other_id]
    finally:
        connection.close()


def test_duplicate_parent_symbol_reparents_kept_children(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        _seed_files(connection, "app/main.py")
        symbols = SqliteCodeSymbolRepository(connection)
        counts = symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="app/main.py",
            symbols=(
                extracted_symbol(
                    "cls_first",
                    "Worker",
                    "app.main.Worker",
                    kind=SymbolKind.CLASS,
                    line=1,
                ),
                extracted_symbol(
                    "cls_second",
                    "Worker",
                    "app.main.Worker",
                    kind=SymbolKind.CLASS,
                    line=20,
                    docstring="conditional redefinition",
                ),
                extracted_symbol(
                    "method",
                    "run",
                    "app.main.Worker.run",
                    kind=SymbolKind.METHOD,
                    line=25,
                    parent_key="cls_second",
                ),
            ),
        )
        assert counts.symbols == 2
        assert counts.duplicates_dropped == 1
        parent = symbols.find_symbols_by_qualified_name(
            "app.main.Worker", tenant_id=TENANT, project_id=PROJECT
        )
        assert len(parent) == 1
        assert parent[0].start_line == 1
        assert parent[0].docstring is None
        child = symbols.find_symbols_by_qualified_name(
            "app.main.Worker.run", tenant_id=TENANT, project_id=PROJECT
        )
        assert child[0].parent_symbol_id == parent[0].id
    finally:
        connection.close()


def test_fts_rows_match_symbols_and_deletes_use_rowid_index(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        _seed_files(connection, "app/main.py")
        symbols = SqliteCodeSymbolRepository(connection)
        symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="app/main.py",
            symbols=(
                extracted_symbol("a", "alpha", "app.main.alpha", line=1),
                extracted_symbol("b", "beta", "app.main.beta", line=4),
                extracted_symbol(
                    "secret",
                    "issue_token",
                    "app.main.issue_token",
                    line=8,
                    docstring="password=supersecret123",
                ),
            ),
        )
        rows = connection.execute(
            """
            SELECT code_symbols.rowid AS rowid, code_symbols.id AS id
            FROM code_symbols ORDER BY code_symbols.rowid
            """
        ).fetchall()
        fts_rows = connection.execute(
            "SELECT rowid, symbol_id FROM code_symbol_fts ORDER BY rowid"
        ).fetchall()
        non_redacted = {str(row["id"]) for row in rows} - {
            symbol_id(TENANT, PROJECT, "app/main.py", SymbolKind.FUNCTION, "app.main.issue_token")
        }
        assert {str(row["symbol_id"]) for row in fts_rows} == non_redacted
        assert {int(row["rowid"]) for row in fts_rows} == {
            int(row["rowid"]) for row in rows if str(row["id"]) in non_redacted
        }

        statements: list[str] = []
        connection.set_trace_callback(statements.append)
        try:
            symbols.replace_file_derived(
                tenant_id=TENANT,
                project_id=PROJECT,
                relative_path="app/main.py",
                symbols=(extracted_symbol("a", "alpha", "app.main.alpha", line=1),),
            )
        finally:
            connection.set_trace_callback(None)
        fts_deletes = [
            statement
            for statement in statements
            if statement.lstrip().upper().startswith("DELETE FROM CODE_SYMBOL_FTS")
        ]
        assert fts_deletes, "replacement must delete stale FTS rows"
        for statement in fts_deletes:
            _assert_fts_delete_uses_rowid_lookup(connection, statement)

        symbol_rowids = [
            int(row[0])
            for row in connection.execute(
                "SELECT rowid FROM code_symbols ORDER BY rowid"
            ).fetchall()
        ]
        assert [
            int(row[0])
            for row in connection.execute(
                "SELECT rowid FROM code_symbol_fts ORDER BY rowid"
            ).fetchall()
        ] == symbol_rowids

        SqliteCodeFileRepository(connection).delete_file(TENANT, PROJECT, "app/main.py")
        assert count_rows(connection, "code_symbol_fts") == 0
        assert count_rows(connection, "code_symbols") == 0
    finally:
        connection.close()


@pytest.mark.parametrize(
    "stage",
    (
        "convert_ref_insert",
        "symbol_upsert",
        "edge_insert",
        "unresolved_insert",
        "old_edge_delete",
        "old_unresolved_delete",
        "fts_insert",
        "fts_delete",
    ),
)
def test_replace_atomic_at_every_stage(tmp_path: Path, stage: str) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        _seed_stage_fixture(connection)
        before = _full_snapshot(connection)
        proxy = FailingConnection(connection, _stage_predicate(stage))
        failing_symbols = SqliteCodeSymbolRepository(proxy)  # type: ignore[arg-type]

        with pytest.raises(sqlite3.OperationalError, match="injected failure"):
            _replace_callee(failing_symbols)

        assert proxy.injected == 1
        assert _full_snapshot(connection) == before
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert _fts_rowids(connection) == _symbol_rowids(connection)
    finally:
        connection.close()


def test_replace_in_large_project_with_20k_symbols_updates_only_target_rows(
    tmp_path: Path,
) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        SqliteCodeProjectRepository(connection).upsert_project(
            CodeProjectRecord(
                tenant_id=TENANT,
                project_id=PROJECT,
                canonical_root="/tmp/authorized-project",
                languages=(),
                extra_ignores=(),
                created_at=NOW,
                updated_at=NOW,
            )
        )
        files = SqliteCodeFileRepository(connection)
        symbols = SqliteCodeSymbolRepository(connection)
        target_path = "app/target.py"
        files.save_file(
            CodeFileRecord(
                tenant_id=TENANT,
                project_id=PROJECT,
                relative_path=target_path,
                language=Language.PYTHON,
                size=42,
                sha256="a" * 64,
                status="INDEXED",
                indexed_at=NOW,
            )
        )
        with transaction(connection):
            for index in range(200):
                path = f"app/pkg{index % 20}/mod{index}.py"
                files.save_file(
                    CodeFileRecord(
                        tenant_id=TENANT,
                        project_id=PROJECT,
                        relative_path=path,
                        language=Language.PYTHON,
                        size=42,
                        sha256="a" * 64,
                        status="INDEXED",
                        indexed_at=NOW,
                    )
                )
                connection.executemany(
                    """
                    INSERT INTO code_symbols (
                        id, tenant_id, project_id, file_path, kind, name,
                        qualified_name, signature, docstring, start_line,
                        start_column, end_line, end_column, exported,
                        parent_symbol_id
                    ) VALUES (?, ?, ?, ?, 'function', ?, ?, NULL, NULL, ?, 1, ?, 10, 0, NULL)
                    """,
                    [
                        (
                            symbol_id(
                                TENANT,
                                PROJECT,
                                path,
                                SymbolKind.FUNCTION,
                                f"{path[:-3].replace('/', '.')}.fn{symbol_index}",
                            ),
                            TENANT,
                            PROJECT,
                            path,
                            f"fn{symbol_index}",
                            f"{path[:-3].replace('/', '.')}.fn{symbol_index}",
                            symbol_index + 1,
                            symbol_index + 1,
                        )
                        for symbol_index in range(100)
                    ],
                )
                connection.execute(
                    """
                    INSERT INTO code_symbol_fts (
                        rowid, symbol_id, tenant_id, project_id, name,
                        qualified_name, signature, docstring, path
                    )
                    SELECT rowid, id, tenant_id, project_id, name,
                           qualified_name, signature, docstring, file_path
                    FROM code_symbols WHERE tenant_id = ? AND project_id = ? AND file_path = ?
                    """,
                    (TENANT, PROJECT, path),
                )
        assert count_rows(connection, "code_symbols") == 20000

        target_symbols = tuple(
            extracted_symbol(f"t{i}", f"target_fn_{i}", f"app.target.target_fn_{i}", line=i + 1)
            for i in range(50)
        )
        counts = symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path=target_path,
            symbols=target_symbols,
        )
        assert counts.symbols == 50
        assert count_rows(connection, "code_symbol_fts") == 20000 + 50
        target_fts = connection.execute(
            """
            SELECT COUNT(*) FROM code_symbol_fts
            JOIN code_symbols ON code_symbols.rowid = code_symbol_fts.rowid
            WHERE code_symbols.tenant_id = ? AND code_symbols.project_id = ?
              AND code_symbols.file_path = ?
            """,
            (TENANT, PROJECT, target_path),
        ).fetchone()
        assert target_fts is not None
        assert int(target_fts[0]) == 50
    finally:
        connection.close()


class _RawEdge:
    """Duck-typed edge bypassing domain validation to reach the SQL CHECK boundary."""

    def __init__(
        self,
        *,
        source_symbol_id: str,
        target_symbol_id: str,
        edge_kind: EdgeKind = EdgeKind.CALLS,
        confidence: ResolutionConfidence = ResolutionConfidence.RESOLVED_EXACT,
        strategy: ResolutionStrategy = ResolutionStrategy.IMPORT_RESOLUTION,
        line: int = 3,
    ) -> None:
        self.edge_kind = edge_kind
        self.source_symbol_id = source_symbol_id
        self.target_symbol_id = target_symbol_id
        self.confidence = confidence
        self.strategy = strategy
        self.evidence = "python:call_expression"
        self.reference_span = SourceSpan(line, 1, line, 20)


class _RawUnresolved:
    """Duck-typed unresolved ref bypassing domain validation."""

    def __init__(
        self,
        *,
        source_symbol_id: str,
        target: str,
        confidence: ResolutionConfidence = ResolutionConfidence.UNRESOLVED,
        reason: UnresolvedReason = UnresolvedReason.NO_DEFINITION,
        candidates: tuple[str, ...] = (),
        line: int = 4,
    ) -> None:
        self.reference_kind = ReferenceKind.CALLS
        self.source_symbol_id = source_symbol_id
        self.target = target
        self.confidence = confidence
        self.reason = reason
        self.candidates = candidates
        self.evidence = "python:call_expression"
        self.strategy = ResolutionStrategy.NAME_ONLY
        from mnemora.code_intel import SourceSpan

        self.reference_span = SourceSpan(line, 1, line, 20)


def test_edge_and_unresolved_conflicts_only_ignore_duplicate_identity(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        _seed_files(connection, "app/main.py")
        symbols = SqliteCodeSymbolRepository(connection)
        symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="app/main.py",
            symbols=(
                extracted_symbol("a", "main", "app.main.main", line=1),
                extracted_symbol("b", "helper", "app.main.helper", line=5),
            ),
        )
        source = symbol_id(TENANT, PROJECT, "app/main.py", SymbolKind.FUNCTION, "app.main.main")
        target = symbol_id(TENANT, PROJECT, "app/main.py", SymbolKind.FUNCTION, "app.main.helper")
        edges = SqliteCodeEdgeRepository(connection)
        edge = resolved_edge(source, target)

        assert edges.add_many(TENANT, PROJECT, (edge,)) == 1
        assert edges.add_many(TENANT, PROJECT, (edge,)) == 0
        assert count_rows(connection, "code_edges") == 1

        # CHECK violations must not be swallowed by the conflict clause.
        with pytest.raises(sqlite3.IntegrityError):
            edges.add_many(
                TENANT,
                PROJECT,
                (
                    _RawEdge(  # type: ignore[arg-type]
                        source_symbol_id=source,
                        target_symbol_id=target,
                        strategy=ResolutionStrategy.NAME_ONLY,
                        line=10,
                    ),
                ),
            )
        with pytest.raises(sqlite3.IntegrityError):
            edges.add_many(
                TENANT,
                PROJECT,
                (
                    _RawEdge(  # type: ignore[arg-type]
                        source_symbol_id=source,
                        target_symbol_id=target,
                        confidence=ResolutionConfidence.AMBIGUOUS,
                        line=11,
                    ),
                ),
            )
        # FK violations still raise too.
        with pytest.raises(sqlite3.IntegrityError):
            edges.add_many(
                TENANT,
                PROJECT,
                (
                    _RawEdge(  # type: ignore[arg-type]
                        source_symbol_id=source,
                        target_symbol_id="missing-symbol-id",
                        line=12,
                    ),
                ),
            )

        unresolved_repo = SqliteCodeUnresolvedRefRepository(connection)
        reference = unresolved_reference(source, "external_call")
        assert unresolved_repo.add_many(TENANT, PROJECT, (reference,)) == 1
        assert unresolved_repo.add_many(TENANT, PROJECT, (reference,)) == 0
        before = {
            table: [tuple(row) for row in connection.execute(f"SELECT * FROM {table}").fetchall()]
            for table in ("code_edges", "code_unresolved_refs")
        }
        with pytest.raises(sqlite3.IntegrityError):
            unresolved_repo.add_many(
                TENANT,
                PROJECT,
                (
                    _RawUnresolved(  # type: ignore[arg-type]
                        source_symbol_id=source,
                        target="invalid_confidence",
                        confidence=ResolutionConfidence.RESOLVED_EXACT,
                    ),
                ),
            )
        with pytest.raises(sqlite3.IntegrityError):
            unresolved_repo.add_many(
                TENANT,
                PROJECT,
                (
                    _RawUnresolved(  # type: ignore[arg-type]
                        source_symbol_id="missing-symbol-id",
                        target="missing_source",
                    ),
                ),
            )

        after = {
            table: [tuple(row) for row in connection.execute(f"SELECT * FROM {table}").fetchall()]
            for table in ("code_edges", "code_unresolved_refs")
        }
        assert {key: sorted(value) for key, value in after.items()} == {
            key: sorted(value) for key, value in before.items()
        }
    finally:
        connection.close()
