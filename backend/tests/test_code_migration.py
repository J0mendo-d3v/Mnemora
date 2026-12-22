"""Tests for migration 0009_code_graph.sql (S8, S12; D4, D6)."""

import hashlib
import shutil
import sqlite3
from pathlib import Path

import pytest

from code_persistence_support import (
    CODE_TABLES,
    NOW,
    TENANT,
    count_rows,
    index_names,
    save_edge,
    save_file,
    save_fts_row,
    save_project,
    save_symbol,
    save_unresolved,
    table_names,
)
from mnemora.api import create_app
from mnemora.code_intel import SymbolKind, symbol_id
from mnemora.config.settings import Settings
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import (
    MIGRATIONS_DIR,
    MigrationError,
    apply_migrations,
)

SCOPED_TABLES = (
    "code_projects",
    "code_files",
    "code_symbols",
    "code_edges",
    "code_unresolved_refs",
    "code_unresolved_candidates",
    "code_index_runs",
)

BASE_MIGRATIONS = tuple(
    sorted(
        path.name for path in MIGRATIONS_DIR.glob("000*.sql") if not path.name.startswith("0009")
    )
)

EXPECTED_0009_SHA256 = "4220b77f61f705b6f490cd3dcecbb6813246f28c8a384f9050e3aa63e882910b"

EXPECTED_INDEXES = {
    "idx_code_files_project",
    "idx_code_symbols_file",
    "idx_code_symbols_kind",
    "idx_code_symbols_name",
    "idx_code_symbols_qualified_name",
    "idx_code_edges_source",
    "idx_code_edges_target",
    "idx_code_edges_kind",
    "idx_code_unresolved_source",
    "idx_code_unresolved_name",
    "idx_code_unresolved_candidates_symbol",
    "idx_code_unresolved_candidates_qualified",
    "idx_code_unresolved_candidates_ref",
    "idx_code_index_runs_project",
    "idx_code_symbol_fts_content_symbol_id",
}


def _open(path: Path) -> sqlite3.Connection:
    return connect(path, busy_timeout_ms=1000)


def _code_schema_sql(connection: sqlite3.Connection) -> dict[str, str]:
    rows = connection.execute(
        """
        SELECT type, name, sql FROM sqlite_master
        WHERE name LIKE 'code_%' AND sql IS NOT NULL
        ORDER BY type, name
        """
    ).fetchall()
    return {f"{row['type']}:{row['name']}": str(row["sql"]) for row in rows}


def test_code_migration_applies_from_empty_database(tmp_path: Path) -> None:
    connection = _open(tmp_path / "db.sqlite")
    try:
        state = apply_migrations(connection)

        assert state.applied_count == 15
        assert state.latest_version == 15
        assert state.latest_name == "memory_superseded_index"
        assert set(CODE_TABLES) <= table_names(connection)
        assert index_names(connection) >= EXPECTED_INDEXES

        for table in SCOPED_TABLES:
            columns = {
                str(row[1]): bool(row[3])
                for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
            }
            assert columns["tenant_id"] is True
            assert columns["project_id"] is True

        fts_sql = str(
            connection.execute(
                "SELECT sql FROM sqlite_master WHERE name = 'code_symbol_fts'"
            ).fetchone()[0]
        )
        assert "fts5" in fts_sql.lower()
        assert "unicode61 remove_diacritics 2" in fts_sql
        for column in ("name", "qualified_name", "signature", "docstring", "path"):
            assert column in fts_sql
        for column in ("symbol_id", "tenant_id", "project_id"):
            assert f"{column} UNINDEXED" in fts_sql

        # No full file content column anywhere in the code graph tables.
        for table in ("code_files", "code_symbols"):
            columns = {
                str(row[1]) for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
            }
            assert "content" not in columns
    finally:
        connection.close()


def test_code_migration_applies_over_0008_base_and_preserves_data(tmp_path: Path) -> None:
    base_dir = tmp_path / "base-migrations"
    base_dir.mkdir()
    for name in BASE_MIGRATIONS:
        shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)

    connection = _open(tmp_path / "db.sqlite")
    try:
        base_state = apply_migrations(connection, migrations_dir=base_dir)
        assert base_state.applied_count == 8
        assert base_state.latest_version == 8
        connection.execute(
            """
            INSERT INTO audit_events (id, tenant_id, project_id, event_type, created_at)
            VALUES ('evt-1', 'default', 'proj-1', 'startup', ?)
            """,
            (NOW,),
        )

        state = apply_migrations(connection)

        assert state.applied_count == 15
        assert state.latest_version == 15
        assert state.latest_name == "memory_superseded_index"
        assert set(CODE_TABLES) <= table_names(connection)
        audit_ids = [
            str(row[0]) for row in connection.execute("SELECT id FROM audit_events").fetchall()
        ]
        assert audit_ids == ["evt-1"]
    finally:
        connection.close()


def test_code_migration_0009_schema_is_identical_from_empty_and_0008_base(
    tmp_path: Path,
) -> None:
    base_dir = tmp_path / "base-migrations"
    base_dir.mkdir()
    for name in BASE_MIGRATIONS:
        shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)

    fresh = _open(tmp_path / "fresh.sqlite")
    upgraded = _open(tmp_path / "upgraded.sqlite")
    try:
        apply_migrations(fresh)
        fresh_schema = _code_schema_sql(fresh)

        base_state = apply_migrations(upgraded, migrations_dir=base_dir)
        assert base_state.latest_version == 8
        upgraded_state = apply_migrations(upgraded)
        assert upgraded_state.latest_version == 15
        assert _code_schema_sql(upgraded) == fresh_schema
        assert any(key.startswith("table:code_") for key in fresh_schema)

        # Fresh-DB checksum recording remains stable on a repeated apply.
        assert apply_migrations(fresh).applied_count == 15
    finally:
        fresh.close()
        upgraded.close()


def test_code_graph_cascade_deletes_derived_rows_without_orphans(tmp_path: Path) -> None:
    connection = _open(tmp_path / "db.sqlite")
    try:
        apply_migrations(connection)
        save_project(connection)
        save_file(connection, "app/main.py")
        save_file(connection, "app/other.py")
        main = save_symbol(connection, relative_path="app/main.py")
        other = save_symbol(
            connection,
            relative_path="app/other.py",
            name="helper",
            qualified_name="app.other.helper",
        )
        save_edge(connection, main, other)
        save_edge(connection, other, main, edge_kind="REFERENCES")
        save_unresolved(connection, main, "external_call")
        save_unresolved(connection, other, "other_external")
        save_fts_row(connection, main, path="app/main.py")
        save_fts_row(
            connection, other, name="helper", qualified_name="app.other.helper", path="app/other.py"
        )

        connection.execute(
            "DELETE FROM code_files WHERE tenant_id = ? AND project_id = ? AND relative_path = ?",
            (TENANT, "proj-1", "app/main.py"),
        )

        assert count_rows(connection, "code_files") == 1
        assert count_rows(connection, "code_symbols") == 1
        # Edges on both sides of the deleted symbol cascade away.
        assert count_rows(connection, "code_edges") == 0
        # Only the deleted symbol's unresolved reference cascades away.
        remaining = connection.execute("SELECT name FROM code_unresolved_refs").fetchall()
        assert [str(row[0]) for row in remaining] == ["other_external"]
        leftover_symbols = connection.execute("SELECT id FROM code_symbols").fetchall()
        assert [str(row[0]) for row in leftover_symbols] == [other]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []

        connection.execute(
            "DELETE FROM code_projects WHERE tenant_id = ? AND project_id = ?",
            (TENANT, "proj-1"),
        )
        assert count_rows(connection, "code_projects") == 0
        assert count_rows(connection, "code_files") == 0
        assert count_rows(connection, "code_symbols") == 0
        assert count_rows(connection, "code_edges") == 0
        assert count_rows(connection, "code_unresolved_refs") == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_code_graph_check_constraints_reject_invalid_kinds_and_keep_data(tmp_path: Path) -> None:
    connection = _open(tmp_path / "db.sqlite")
    try:
        apply_migrations(connection)
        save_project(connection)
        save_file(connection, "app/main.py")
        main = save_symbol(connection)
        other = save_symbol(
            connection,
            relative_path="app/main.py",
            name="helper",
            qualified_name="app.main.helper",
        )
        save_edge(connection, main, other)
        save_unresolved(connection, main, "external")
        before = {
            table: connection.execute(f"SELECT * FROM {table}").fetchall()
            for table in ("code_symbols", "code_edges", "code_unresolved_refs")
        }

        invalid_statements = [
            # Definitive edges cannot carry non-definitive confidence (S7).
            (
                """
                INSERT INTO code_edges (
                    tenant_id, project_id, source_symbol_id, target_symbol_id, edge_kind,
                    confidence, evidence_source, ref_start_line, ref_start_column,
                    ref_end_line, ref_end_column, strategy
                ) VALUES (?, ?, ?, ?, 'CALLS', ?, 'ev', 9, 1, 9, 2, 'import_resolution')
                """,
                (TENANT, "proj-1", main, other, "AMBIGUOUS"),
            ),
            (
                """
                INSERT INTO code_edges (
                    tenant_id, project_id, source_symbol_id, target_symbol_id, edge_kind,
                    confidence, evidence_source, ref_start_line, ref_start_column,
                    ref_end_line, ref_end_column, strategy
                ) VALUES (?, ?, ?, ?, 'CALLS', ?, 'ev', 10, 1, 10, 2, 'import_resolution')
                """,
                (TENANT, "proj-1", main, other, "UNRESOLVED"),
            ),
            # Unknown edge kind, symbol kind and file language.
            (
                """
                INSERT INTO code_edges (
                    tenant_id, project_id, source_symbol_id, target_symbol_id, edge_kind,
                    confidence, evidence_source, ref_start_line, ref_start_column,
                    ref_end_line, ref_end_column, strategy
                ) VALUES (?, ?, ?, ?, 'INVENTED', 'RESOLVED_EXACT', 'ev', 11, 1, 11, 2, 'x')
                """,
                (TENANT, "proj-1", main, other),
            ),
            (
                """
                INSERT INTO code_symbols (
                    id, tenant_id, project_id, file_path, kind, name, qualified_name,
                    start_line, start_column, end_line, end_column
                ) VALUES ('bad-kind', ?, ?, 'app/main.py', 'parameter', 'p', 'p', 1, 1, 1, 2)
                """,
                (TENANT, "proj-1"),
            ),
            (
                """
                INSERT INTO code_files (
                    tenant_id, project_id, relative_path, language, size, sha256,
                    status, indexed_at
                ) VALUES (?, ?, 'bad.rb', 'ruby', 1, ?, 'INDEXED', ?)
                """,
                (TENANT, "proj-1", "b" * 64, NOW),
            ),
            (
                """
                INSERT INTO code_files (
                    tenant_id, project_id, relative_path, language, size, sha256,
                    status, indexed_at
                ) VALUES (?, ?, 'bad.rb', 'python', 1, ?, 'BROKEN_STATUS', ?)
                """,
                (TENANT, "proj-1", "b" * 64, NOW),
            ),
            # Unresolved refs cannot carry definitive confidence or unknown reason.
            (
                """
                INSERT INTO code_unresolved_refs (
                    tenant_id, project_id, source_symbol_id, kind, name, confidence,
                    reason, candidates, evidence_source, strategy,
                    ref_start_line, ref_start_column, ref_end_line, ref_end_column
                ) VALUES (?, ?, ?, 'CALLS', 'x', 'RESOLVED_EXACT', 'no_definition',
                          '[]', 'ev', 'name_only', 1, 1, 1, 2)
                """,
                (TENANT, "proj-1", main),
            ),
            (
                """
                INSERT INTO code_unresolved_refs (
                    tenant_id, project_id, source_symbol_id, kind, name, confidence,
                    reason, candidates, evidence_source, strategy,
                    ref_start_line, ref_start_column, ref_end_line, ref_end_column
                ) VALUES (?, ?, ?, 'CALLS', 'y', 'UNRESOLVED', 'made_up_reason',
                          '[]', 'ev', 'name_only', 1, 1, 1, 2)
                """,
                (TENANT, "proj-1", main),
            ),
            # resolution_pending only accepts 0/1.
            (
                """
                UPDATE code_files SET resolution_pending = 2
                WHERE tenant_id = ? AND project_id = ? AND relative_path = 'app/main.py'
                """,
                (TENANT, "proj-1"),
            ),
            # Unknown run kind and status.
            (
                """
                INSERT INTO code_index_runs (
                    id, tenant_id, project_id, kind, status, started_at
                ) VALUES ('run-bad', ?, ?, 'rebuild', 'SUCCEEDED', ?)
                """,
                (TENANT, "proj-1", NOW),
            ),
            (
                """
                INSERT INTO code_index_runs (
                    id, tenant_id, project_id, kind, status, started_at
                ) VALUES ('run-bad-status', ?, ?, 'index', 'MAYBE', ?)
                """,
                (TENANT, "proj-1", NOW),
            ),
        ]
        for sql, params in invalid_statements:
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(sql, params)

        after = {
            table: connection.execute(f"SELECT * FROM {table}").fetchall()
            for table in ("code_symbols", "code_edges", "code_unresolved_refs")
        }
        assert {table: [tuple(row) for row in rows] for table, rows in after.items()} == {
            table: [tuple(row) for row in rows] for table, rows in before.items()
        }
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_code_index_runs_supports_partial_status_and_count_constraints(tmp_path: Path) -> None:
    connection = _open(tmp_path / "db.sqlite")
    try:
        apply_migrations(connection)
        save_project(connection)
        columns = {
            str(row[1])
            for row in connection.execute("PRAGMA table_info(code_index_runs)").fetchall()
        }
        assert {
            "status",
            "files_created",
            "files_modified",
            "files_unchanged",
            "files_moved",
            "files_errored",
            "duplicates_dropped",
            "unsupported_constructs",
            "duration_ms",
        } <= columns
        file_columns = {
            str(row[1]) for row in connection.execute("PRAGMA table_info(code_files)").fetchall()
        }
        assert "resolution_pending" in file_columns

        connection.execute(
            """
            INSERT INTO code_index_runs (
                id, tenant_id, project_id, kind, status, started_at, finished_at,
                files_seen, files_created, files_modified, files_unchanged,
                files_deleted, files_moved, files_skipped, files_errored,
                symbols_indexed, edges_indexed, unresolved_indexed,
                duplicates_dropped, unsupported_constructs, duration_ms, error_summary
            ) VALUES ('run-partial', ?, ?, 'index', 'PARTIAL', ?, ?, 9, 4, 2, 1, 1, 1, 3,
                      1, 20, 10, 2, 1, 2, 250, 'one file failed')
            """,
            (TENANT, "proj-1", NOW, NOW),
        )
        row = connection.execute(
            """
            SELECT status, files_created, duration_ms
            FROM code_index_runs WHERE id = 'run-partial'
            """
        ).fetchone()
        assert row is not None
        assert str(row["status"]) == "PARTIAL"
        assert int(row["files_created"]) == 4
        assert int(row["duration_ms"]) == 250

        for column in (
            "files_seen",
            "files_created",
            "files_modified",
            "files_unchanged",
            "files_deleted",
            "files_moved",
            "files_skipped",
            "files_errored",
            "symbols_indexed",
            "edges_indexed",
            "unresolved_indexed",
            "duplicates_dropped",
            "unsupported_constructs",
            "duration_ms",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(
                    f"INSERT INTO code_index_runs (id, tenant_id, project_id, kind, status, "
                    f"started_at, {column}) VALUES ('neg-{column}', ?, 'proj-1', 'index', "
                    f"'RUNNING', ?, -1)",
                    (TENANT, NOW),
                )
        assert count_rows(connection, "code_index_runs") == 1
    finally:
        connection.close()


def test_symbol_id_matches_d4_identity_in_code_symbols(tmp_path: Path) -> None:
    connection = _open(tmp_path / "db.sqlite")
    try:
        apply_migrations(connection)
        save_project(connection)
        save_file(connection, "app/models.py")
        expected = symbol_id(
            TENANT,
            "proj-1",
            "app/models.py",
            SymbolKind.CLASS,
            "app.models.User",
        )
        stored = save_symbol(
            connection,
            relative_path="app/models.py",
            kind=SymbolKind.CLASS,
            name="User",
            qualified_name="app.models.User",
        )
        assert stored == expected
        row = connection.execute("SELECT id FROM code_symbols WHERE id = ?", (stored,)).fetchone()
        assert str(row[0]) == expected
    finally:
        connection.close()


def test_code_graph_rejects_cross_project_and_cross_tenant_symbol_links(tmp_path: Path) -> None:
    connection = _open(tmp_path / "db.sqlite")
    try:
        apply_migrations(connection)
        save_project(connection)
        save_project(connection, project_id="proj-2")
        save_project(connection, tenant_id="other-tenant", project_id="proj-1")
        save_file(connection, "app/main.py")
        save_file(connection, "app/main.py", project_id="proj-2")
        save_file(connection, "app/main.py", tenant_id="other-tenant")
        main = save_symbol(connection)
        other_project = save_symbol(
            connection, project_id="proj-2", qualified_name="app.main.other"
        )
        other_tenant = save_symbol(
            connection, tenant_id="other-tenant", qualified_name="app.main.third"
        )

        invalid_statements = [
            # Symbol parent from another project is rejected.
            (
                """
                INSERT INTO code_symbols (
                    id, tenant_id, project_id, file_path, kind, name, qualified_name,
                    start_line, start_column, end_line, end_column, parent_symbol_id
                ) VALUES ('bad-parent', ?, ?, 'app/main.py', 'function', 'p', 'app.main.p',
                          1, 1, 1, 2, ?)
                """,
                (TENANT, "proj-1", other_project),
            ),
            # Edge row scoped to proj-1 whose target lives in proj-2.
            (
                """
                INSERT INTO code_edges (
                    tenant_id, project_id, source_symbol_id, target_symbol_id, edge_kind,
                    confidence, evidence_source, ref_start_line, ref_start_column,
                    ref_end_line, ref_end_column, strategy
                ) VALUES (?, 'proj-1', ?, ?, 'CALLS', 'RESOLVED_EXACT', 'ev',
                          1, 1, 1, 2, 'import_resolution')
                """,
                (TENANT, main, other_project),
            ),
            # Edge row scoped to proj-1 whose source lives in another tenant.
            (
                """
                INSERT INTO code_edges (
                    tenant_id, project_id, source_symbol_id, target_symbol_id, edge_kind,
                    confidence, evidence_source, ref_start_line, ref_start_column,
                    ref_end_line, ref_end_column, strategy
                ) VALUES (?, 'proj-1', ?, ?, 'CALLS', 'RESOLVED_EXACT', 'ev',
                          2, 1, 2, 2, 'import_resolution')
                """,
                (TENANT, other_tenant, main),
            ),
            # Edge row whose tenant does not match both symbols.
            (
                """
                INSERT INTO code_edges (
                    tenant_id, project_id, source_symbol_id, target_symbol_id, edge_kind,
                    confidence, evidence_source, ref_start_line, ref_start_column,
                    ref_end_line, ref_end_column, strategy
                ) VALUES ('other-tenant', 'proj-1', ?, ?, 'CALLS', 'RESOLVED_EXACT', 'ev',
                          3, 1, 3, 2, 'import_resolution')
                """,
                (main, main),
            ),
            # Unresolved ref scoped to proj-1 pointing at another project's symbol.
            (
                """
                INSERT INTO code_unresolved_refs (
                    tenant_id, project_id, source_symbol_id, kind, name, confidence,
                    reason, candidates, evidence_source, strategy,
                    ref_start_line, ref_start_column, ref_end_line, ref_end_column
                ) VALUES (?, 'proj-1', ?, 'CALLS', 'x', 'UNRESOLVED', 'no_definition',
                          '[]', 'ev', 'name_only', 1, 1, 1, 2)
                """,
                (TENANT, other_project),
            ),
            # Unresolved ref whose tenant does not match the symbol.
            (
                """
                INSERT INTO code_unresolved_refs (
                    tenant_id, project_id, source_symbol_id, kind, name, confidence,
                    reason, candidates, evidence_source, strategy,
                    ref_start_line, ref_start_column, ref_end_line, ref_end_column
                ) VALUES ('other-tenant', 'proj-1', ?, 'CALLS', 'y', 'UNRESOLVED',
                          'no_definition', '[]', 'ev', 'name_only', 1, 1, 1, 2)
                """,
                (main,),
            ),
        ]
        for sql, params in invalid_statements:
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(sql, params)

        assert count_rows(connection, "code_symbols") == 3
        assert count_rows(connection, "code_edges") == 0
        assert count_rows(connection, "code_unresolved_refs") == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []

        # `target_removed` is an accepted unresolved reason for removed targets.
        save_unresolved(
            connection,
            main,
            "app.callee.fetch",
            reason="target_removed",
            candidates='["app.callee.fetch"]',
        )
        saved = connection.execute("SELECT reason, candidates FROM code_unresolved_refs").fetchone()
        assert saved is not None
        assert str(saved["reason"]) == "target_removed"
        assert str(saved["candidates"]) == '["app.callee.fetch"]'
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_packaged_0009_migration_checksum_matches_released_bytes() -> None:
    checksum = hashlib.sha256((MIGRATIONS_DIR / "0009_code_graph.sql").read_bytes()).hexdigest()
    assert checksum == EXPECTED_0009_SHA256


def test_app_startup_rejects_amended_0009_checksum_with_actionable_error(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "dev.sqlite"
    settings = Settings(database_path=database_path, sqlite_busy_timeout_ms=1000)
    create_app(settings)

    connection = _open(database_path)
    try:
        connection.execute(
            "UPDATE schema_migrations SET checksum = ? WHERE version = 9",
            ("0" * 64,),
        )
    finally:
        connection.close()

    with pytest.raises(MigrationError) as excinfo:
        create_app(settings)

    message = str(excinfo.value)
    assert message.startswith("checksum drift for migration 0009_code_graph: applied ")
    assert "recorded checksum differs from the packaged file" in message
    assert "restore" in message
    assert "back up" in message
    assert "memory" in message
    assert "embedding" in message
    assert "audit" in message
    assert "delete" not in message.lower()
