"""Pins the FTS5 shadow-table mapping and fallback behavior (R3-fts-shadow)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
import structlog.testing

from code_index_support import (
    FixedClock,
    build_services,
    open_database,
    register_project,
)
from code_persistence_support import (
    PROJECT,
    TENANT,
    FailingConnection,
    count_rows,
    extracted_symbol,
    save_file,
    save_project,
)
from code_persistence_support import open_database as open_persistence_database
from mnemora.infra.sqlite.code_symbols import SqliteCodeSymbolRepository

SHADOW_INDEX = "idx_code_symbol_fts_content_symbol_id"
OTHER_TENANT = "other-tenant"
OTHER_PROJECT = "proj-2"
FTS_DDL = """
CREATE VIRTUAL TABLE code_symbol_fts USING fts5(
    symbol_id UNINDEXED,
    tenant_id UNINDEXED,
    project_id UNINDEXED,
    name,
    qualified_name,
    signature,
    docstring,
    path,
    tokenize = 'unicode61 remove_diacritics 2'
)
"""


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _assert_shadow_mapping(connection: sqlite3.Connection) -> None:
    public = [
        (int(row[0]), str(row[1]))
        for row in connection.execute(
            "SELECT rowid, symbol_id FROM code_symbol_fts ORDER BY rowid"
        ).fetchall()
    ]
    shadow = [
        (int(row[0]), str(row[1]))
        for row in connection.execute(
            "SELECT id, c0 FROM code_symbol_fts_content ORDER BY id"
        ).fetchall()
    ]
    assert shadow == public
    assert public


def _seed_project(connection: sqlite3.Connection) -> None:
    save_project(connection)
    save_file(connection, "app/a.py")
    save_file(connection, "app/b.py")
    repository = SqliteCodeSymbolRepository(connection)
    repository.replace_file_derived(
        tenant_id=TENANT,
        project_id=PROJECT,
        relative_path="app/a.py",
        symbols=(
            extracted_symbol("a1", "alpha", "app.a.alpha", line=1),
            extracted_symbol("a2", "removed_me", "app.a.removed_me", line=5),
        ),
    )
    repository.replace_file_derived(
        tenant_id=TENANT,
        project_id=PROJECT,
        relative_path="app/b.py",
        symbols=(extracted_symbol("b1", "beta", "app.b.beta", line=1),),
    )


@pytest.mark.parametrize("scenario", ["missing_index", "missing_shadow_table"])
def test_rebuild_symbol_fts_restores_index_and_shadow_table(tmp_path: Path, scenario: str) -> None:
    connection = open_persistence_database(tmp_path / "db.sqlite")
    try:
        _seed_project(connection)
        if scenario == "missing_index":
            connection.execute(f"DROP INDEX {SHADOW_INDEX}")
        else:
            connection.execute("DROP TABLE code_symbol_fts_content")

        counts = SqliteCodeSymbolRepository(connection).rebuild_symbol_fts(TENANT, PROJECT)

        assert counts.symbols == 3
        assert counts.fts_rows == 3
        assert counts.fts_redacted == 0
        index_row = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = ?",
            (SHADOW_INDEX,),
        ).fetchone()
        assert index_row is not None
        _assert_shadow_mapping(connection)
        hits = SqliteCodeSymbolRepository(connection).search_symbols(
            "alpha", tenant_id=TENANT, project_id=PROJECT
        )
        assert [hit.qualified_name for hit in hits] == ["app.a.alpha"]
    finally:
        connection.close()


def test_replace_self_heals_missing_shadow_index_once_and_keeps_fts_exact(
    tmp_path: Path,
) -> None:
    connection = open_persistence_database(tmp_path / "db.sqlite")
    try:
        _seed_project(connection)
        connection.execute(f"DROP INDEX {SHADOW_INDEX}")
        repository = SqliteCodeSymbolRepository(connection)
        with structlog.testing.capture_logs() as logs:
            repository.replace_file_derived(
                tenant_id=TENANT,
                project_id=PROJECT,
                relative_path="app/a.py",
                symbols=(extracted_symbol("a1", "alpha", "app.a.alpha", line=1),),
            )
            for index in range(8):
                relative = f"app/new_{index}.py"
                save_file(connection, relative)
                repository.replace_file_derived(
                    tenant_id=TENANT,
                    project_id=PROJECT,
                    relative_path=relative,
                    symbols=(
                        extracted_symbol(
                            f"new{index}",
                            f"new_symbol_{index}",
                            f"app.new_{index}.new_symbol_{index}",
                            line=1,
                        ),
                    ),
                )
        warnings = [item for item in logs if item.get("log_level") == "warning"]
        assert len(warnings) == 1
        assert warnings[0]["event"] == "code_fts_shadow_index_recreated"
        index_row = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = ?",
            (SHADOW_INDEX,),
        ).fetchone()
        assert index_row is not None
        _assert_shadow_mapping(connection)
        assert count_rows(connection, "code_symbol_fts") == 10
        mappings = connection.execute(
            """
            SELECT f.rowid, f.symbol_id, s.rowid, s.id
            FROM code_symbol_fts f
            JOIN code_symbols s ON s.rowid = f.rowid
            WHERE f.tenant_id = ? AND f.project_id = ?
            """,
            (TENANT, PROJECT),
        ).fetchall()
        assert len(mappings) == 10
        assert all(int(row[0]) == int(row[2]) and str(row[1]) == str(row[3]) for row in mappings)
        assert repository.search_symbols("removed_me", tenant_id=TENANT, project_id=PROJECT) == ()
        hits = repository.search_symbols("new_symbol_7", tenant_id=TENANT, project_id=PROJECT)
        assert [hit.qualified_name for hit in hits] == ["app.new_7.new_symbol_7"]
    finally:
        connection.close()


def _fails_shadow_index_creation(sql: str, parameters: object) -> bool:
    del parameters
    normalized = " ".join(sql.upper().split())
    return normalized.startswith("CREATE INDEX") and SHADOW_INDEX.upper() in normalized


def test_replace_falls_back_once_when_shadow_index_recreation_fails(
    tmp_path: Path,
) -> None:
    connection = open_persistence_database(tmp_path / "db.sqlite")
    try:
        _seed_project(connection)
        connection.execute(f"DROP INDEX {SHADOW_INDEX}")
        proxy = FailingConnection(connection, _fails_shadow_index_creation)
        repository = SqliteCodeSymbolRepository(proxy)  # type: ignore[arg-type]
        with structlog.testing.capture_logs() as logs:
            repository.replace_file_derived(
                tenant_id=TENANT,
                project_id=PROJECT,
                relative_path="app/a.py",
                symbols=(extracted_symbol("a1", "alpha", "app.a.alpha", line=1),),
            )
            for index in range(6):
                relative = f"app/fallback_{index}.py"
                save_file(connection, relative)
                repository.replace_file_derived(
                    tenant_id=TENANT,
                    project_id=PROJECT,
                    relative_path=relative,
                    symbols=(
                        extracted_symbol(
                            f"fallback{index}",
                            f"fallback_symbol_{index}",
                            f"app.fallback_{index}.fallback_symbol_{index}",
                            line=1,
                        ),
                    ),
                )
        warnings = [item for item in logs if item.get("log_level") == "warning"]
        assert len(warnings) == 1
        assert warnings[0]["event"] == "code_fts_shadow_lookup_fallback"
        assert proxy.injected == 1
        index_row = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = ?",
            (SHADOW_INDEX,),
        ).fetchone()
        assert index_row is None
        _assert_shadow_mapping(connection)
        assert count_rows(connection, "code_symbol_fts") == 8
        hits = repository.search_symbols("fallback_symbol_5", tenant_id=TENANT, project_id=PROJECT)
        assert [hit.qualified_name for hit in hits] == ["app.fallback_5.fallback_symbol_5"]
        assert repository.search_symbols("removed_me", tenant_id=TENANT, project_id=PROJECT) == ()
    finally:
        connection.close()


def test_replace_recovers_when_shadow_table_is_missing(tmp_path: Path) -> None:
    connection = open_persistence_database(tmp_path / "db.sqlite")
    try:
        _seed_project(connection)
        connection.execute("DROP TABLE code_symbol_fts_content")
        repository = SqliteCodeSymbolRepository(connection)
        with structlog.testing.capture_logs() as logs:
            repository.replace_file_derived(
                tenant_id=TENANT,
                project_id=PROJECT,
                relative_path="app/a.py",
                symbols=(extracted_symbol("a1", "alpha", "app.a.alpha", line=1),),
            )
        assert any(item["event"] == "code_fts_shadow_lookup_fallback" for item in logs)
        _assert_shadow_mapping(connection)
        hits = repository.search_symbols("beta", tenant_id=TENANT, project_id=PROJECT)
        assert {hit.qualified_name for hit in hits} == {"app.b.beta"}
    finally:
        connection.close()


def test_rebuilt_fts_table_falls_back_and_rebuild_restores_rows(tmp_path: Path) -> None:
    connection = open_persistence_database(tmp_path / "db.sqlite")
    try:
        _seed_project(connection)
        connection.execute("DROP TABLE code_symbol_fts")
        connection.execute(FTS_DDL)
        repository = SqliteCodeSymbolRepository(connection)
        with structlog.testing.capture_logs() as logs:
            repository.replace_file_derived(
                tenant_id=TENANT,
                project_id=PROJECT,
                relative_path="app/a.py",
                symbols=(extracted_symbol("a1", "alpha", "app.a.alpha", line=1),),
            )
        assert any(item["event"] == "code_fts_shadow_index_recreated" for item in logs)

        repository.rebuild_symbol_fts(TENANT, PROJECT)
        index_row = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = ?",
            (SHADOW_INDEX,),
        ).fetchone()
        assert index_row is not None
        _assert_shadow_mapping(connection)
        hits = repository.search_symbols("beta", tenant_id=TENANT, project_id=PROJECT)
        assert {hit.qualified_name for hit in hits} == {"app.b.beta"}
    finally:
        connection.close()


def test_rebuild_symbol_fts_recreates_missing_public_table_for_requested_project_only(
    tmp_path: Path,
) -> None:
    connection = open_persistence_database(tmp_path / "db.sqlite")
    try:
        save_project(connection)
        save_project(connection, tenant_id=OTHER_TENANT, project_id=PROJECT)
        save_project(connection, tenant_id=TENANT, project_id=OTHER_PROJECT)
        save_file(connection, "app/a.py")
        save_file(connection, "app/b.py", tenant_id=OTHER_TENANT)
        save_file(connection, "app/c.py", project_id=OTHER_PROJECT)
        repository = SqliteCodeSymbolRepository(connection)
        repository.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="app/a.py",
            symbols=(
                extracted_symbol("a1", "needle_a1", "app.a.needle_a1", line=1),
                extracted_symbol(
                    "a2",
                    "needle_secret",
                    "app.a.needle_secret",
                    line=2,
                    docstring="password=supersecret123",
                ),
            ),
        )
        repository.replace_file_derived(
            tenant_id=OTHER_TENANT,
            project_id=PROJECT,
            relative_path="app/b.py",
            symbols=(extracted_symbol("b1", "needle_b1", "app.b.needle_b1", line=1),),
        )
        repository.replace_file_derived(
            tenant_id=TENANT,
            project_id=OTHER_PROJECT,
            relative_path="app/c.py",
            symbols=(extracted_symbol("c1", "needle_c1", "app.c.needle_c1", line=1),),
        )
        connection.execute("DROP TABLE code_symbol_fts")

        counts = repository.rebuild_symbol_fts(TENANT, PROJECT)

        assert counts.symbols == 2
        assert counts.fts_rows == 1
        assert counts.fts_redacted == 1
        index_row = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = ?",
            (SHADOW_INDEX,),
        ).fetchone()
        assert index_row is not None
        expected = [
            (int(row["rowid"]), str(row["id"]))
            for row in connection.execute(
                """
                SELECT rowid, id FROM code_symbols
                WHERE tenant_id = ? AND project_id = ? AND name = 'needle_a1'
                """,
                (TENANT, PROJECT),
            ).fetchall()
        ]
        assert len(expected) == 1
        public_rows = [
            (int(row[0]), str(row[1]))
            for row in connection.execute(
                "SELECT rowid, symbol_id FROM code_symbol_fts ORDER BY rowid"
            ).fetchall()
        ]
        assert public_rows == expected
        _assert_shadow_mapping(connection)
        assert count_rows(connection, "code_symbols") == 4
        assert (
            repository.search_symbols("needle_a1", tenant_id=TENANT, project_id=PROJECT)[
                0
            ].qualified_name
            == "app.a.needle_a1"
        )
        assert (
            repository.search_symbols("needle_b1", tenant_id=OTHER_TENANT, project_id=PROJECT) == ()
        )
        assert (
            repository.search_symbols("needle_c1", tenant_id=TENANT, project_id=OTHER_PROJECT) == ()
        )
        other_counts = repository.rebuild_symbol_fts(OTHER_TENANT, PROJECT)
        assert other_counts.symbols == 1
        assert other_counts.fts_rows == 1
        assert (
            repository.search_symbols("needle_b1", tenant_id=OTHER_TENANT, project_id=PROJECT)[
                0
            ].qualified_name
            == "app.b.needle_b1"
        )
    finally:
        connection.close()


def test_shadow_and_public_lookup_match_on_mid_size_project(tmp_path: Path) -> None:
    connection = open_persistence_database(tmp_path / "db.sqlite")
    try:
        save_project(connection)
        repository = SqliteCodeSymbolRepository(connection)
        for file_index in range(10):
            relative = f"pkg/mod_{file_index:02d}.py"
            save_file(connection, relative)
            symbols = tuple(
                extracted_symbol(
                    f"s{file_index}_{symbol_index}",
                    f"symbol_{file_index:02d}_{symbol_index:02d}",
                    f"pkg.mod_{file_index:02d}.symbol_{file_index:02d}_{symbol_index:02d}",
                    line=symbol_index * 3 + 1,
                )
                for symbol_index in range(25)
            )
            repository.replace_file_derived(
                tenant_id=TENANT,
                project_id=PROJECT,
                relative_path=relative,
                symbols=symbols,
            )
        symbol_ids = [
            str(row[0]) for row in connection.execute("SELECT id FROM code_symbols").fetchall()
        ]
        assert len(symbol_ids) == 250
        for offset in range(0, len(symbol_ids), 100):
            chunk = symbol_ids[offset : offset + 100]
            placeholders = ", ".join("?" for _ in chunk)
            public_rowids = {
                int(row[0])
                for row in connection.execute(
                    f"SELECT rowid FROM code_symbol_fts WHERE symbol_id IN ({placeholders})",
                    chunk,
                ).fetchall()
            }
            shadow_rowids = {
                int(row[0])
                for row in connection.execute(
                    f"SELECT id FROM code_symbol_fts_content WHERE c0 IN ({placeholders})",
                    chunk,
                ).fetchall()
            }
            assert shadow_rowids == public_rowids
    finally:
        connection.close()


def test_index_sync_and_rebuild_keep_shadow_mapping_and_unique_search_results(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repo"
    _write(
        root / "pkg" / "a.py",
        "def alpha():\n    return 1\n\ndef removed_symbol():\n    return 2\n",
    )
    _write(root / "pkg" / "b.py", "def beta():\n    return 3\n")
    registered = register_project(root, project_id="fts-shadow", languages=())
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())
        indexer.index(registered)
        _assert_shadow_mapping(connection)
        repository = SqliteCodeSymbolRepository(connection)

        _write(
            root / "pkg" / "a.py",
            "def alpha_renamed():\n    return 1\n",
        )
        _write(root / "pkg" / "b.py", "")
        indexer.sync(registered)
        _assert_shadow_mapping(connection)
        renamed = repository.search_symbols(
            "alpha_renamed", tenant_id=TENANT, project_id="fts-shadow"
        )
        assert [hit.qualified_name for hit in renamed] == ["pkg.a.alpha_renamed"]
        assert (
            repository.search_symbols("removed_symbol", tenant_id=TENANT, project_id="fts-shadow")
            == ()
        )
        assert repository.search_symbols("beta", tenant_id=TENANT, project_id="fts-shadow") == ()

        (root / "pkg" / "a.py").unlink()
        (root / "pkg" / "b.py").unlink()
        indexer.sync(registered)
        _assert_shadow_mapping_may_be_empty(connection)

        repository.rebuild_symbol_fts(TENANT, "fts-shadow")
        _assert_shadow_mapping_may_be_empty(connection)
    finally:
        connection.close()


def _assert_shadow_mapping_may_be_empty(connection: sqlite3.Connection) -> None:
    public = [
        (int(row[0]), str(row[1]))
        for row in connection.execute(
            "SELECT rowid, symbol_id FROM code_symbol_fts ORDER BY rowid"
        ).fetchall()
    ]
    shadow = [
        (int(row[0]), str(row[1]))
        for row in connection.execute(
            "SELECT id, c0 FROM code_symbol_fts_content ORDER BY id"
        ).fetchall()
    ]
    assert shadow == public
