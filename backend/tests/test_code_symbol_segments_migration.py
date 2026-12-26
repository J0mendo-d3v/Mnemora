"""Migration 0025 adds the identifier-segment FTS index and backfills it (S3, S10)."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from code_persistence_support import (
    PROJECT,
    TENANT,
    count_rows,
    open_database,
    save_file,
    save_project,
    save_symbol,
)
from mnemora.code_intel.kinds import SymbolKind
from mnemora.infra.sqlite.code_queries import SqliteCodeQueryReadPort
from mnemora.infra.sqlite.code_symbols import SqliteCodeSymbolRepository
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import MIGRATIONS_DIR, apply_migrations

LATEST_VERSION = 26
LATEST_NAME = "process_audit"


def _open(path: Path) -> sqlite3.Connection:
    return connect(path, busy_timeout_ms=1000)


def _pre_0025_dir(tmp_path: Path) -> Path:
    base_dir = tmp_path / "pre-0025-migrations"
    base_dir.mkdir()
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if path.name.startswith(("0025", "0026")):
            continue
        shutil.copyfile(path, base_dir / path.name)
    return base_dir


def test_migration_0025_adds_segment_index_and_backfills_existing_symbols(
    tmp_path: Path,
) -> None:
    base_dir = _pre_0025_dir(tmp_path)
    upgraded = _open(tmp_path / "upgraded.sqlite")
    try:
        base_state = apply_migrations(upgraded, migrations_dir=base_dir)
        assert base_state.latest_version == 24
        save_project(upgraded)
        save_file(upgraded, "src/spend.ts", language="typescript")
        normal_id = save_symbol(
            upgraded,
            relative_path="src/spend.ts",
            kind=SymbolKind.CLASS,
            name="SpendReporter",
            qualified_name="src/spend.SpendReporter",
            line=1,
        )
        secret_id = save_symbol(
            upgraded,
            relative_path="src/spend.ts",
            name="issue_token",
            qualified_name="src/spend.issue_token",
            docstring="password=supersecret123",
            line=10,
        )
        assert normal_id != secret_id

        state = apply_migrations(upgraded)

        assert state.applied_count == LATEST_VERSION
        assert state.latest_version == LATEST_VERSION
        assert state.latest_name == LATEST_NAME
        tables = {
            str(row[0])
            for row in upgraded.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert "code_symbol_segment_fts" in tables
        assert count_rows(upgraded, "code_symbols") == 2
        assert count_rows(upgraded, "code_symbol_segment_fts") == 1
        row = upgraded.execute(
            "SELECT segments FROM code_symbol_segment_fts WHERE symbol_id = ?",
            (normal_id,),
        ).fetchone()
        assert row is not None
        assert "spend" in str(row["segments"]).split()
        assert "reporter" in str(row["segments"]).split()

        hits = SqliteCodeQueryReadPort(upgraded).search_symbols(
            "spend reporter", tenant_id=TENANT, project_id=PROJECT
        )
        assert [hit.symbol.qualified_name for hit in hits] == ["src/spend.SpendReporter"]
    finally:
        upgraded.close()


def test_migration_0025_runs_on_fresh_database_and_segment_repository_maintains_it(
    tmp_path: Path,
) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        state = apply_migrations(connection)
        assert state.applied_count == LATEST_VERSION
        assert state.latest_version == LATEST_VERSION
        assert state.latest_name == LATEST_NAME
        indexes = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            ).fetchall()
        }
        assert "idx_code_symbol_segment_fts_content_symbol_id" in indexes

        save_project(connection)
        save_file(connection, "src/spend.ts", language="typescript")
        repository = SqliteCodeSymbolRepository(connection)
        from code_persistence_support import extracted_symbol

        repository.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="src/spend.ts",
            symbols=(
                extracted_symbol(
                    "spend",
                    "SpendReporter",
                    "src/spend.SpendReporter",
                ),
            ),
        )
        assert count_rows(connection, "code_symbol_segment_fts") == 1

        repository.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="src/spend.ts",
            symbols=(
                extracted_symbol(
                    "other",
                    "OtherThing",
                    "src/spend.OtherThing",
                ),
            ),
        )
        assert count_rows(connection, "code_symbol_segment_fts") == 1
        hits = SqliteCodeQueryReadPort(connection).search_symbols(
            "spend reporter", tenant_id=TENANT, project_id=PROJECT
        )
        assert hits == ()

        connection.execute("DELETE FROM code_symbol_segment_fts")
        connection.commit()
        repository.rebuild_symbol_fts(TENANT, PROJECT)
        hits = SqliteCodeQueryReadPort(connection).search_symbols(
            "other thing", tenant_id=TENANT, project_id=PROJECT
        )
        assert [hit.symbol.qualified_name for hit in hits] == ["src/spend.OtherThing"]

        from mnemora.infra.sqlite.code_files import SqliteCodeFileRepository

        assert SqliteCodeFileRepository(connection).delete_file(TENANT, PROJECT, "src/spend.ts")
        assert count_rows(connection, "code_symbol_segment_fts") == 0
    finally:
        connection.close()
