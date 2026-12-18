"""Regression tests for FTS5 rowid/symbol integrity and project-scoped rebuilds."""

import sqlite3
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from code_persistence_support import (
    PROJECT,
    TENANT,
    FailingConnection,
    count_rows,
    extracted_symbol,
    open_database,
    save_file,
    save_project,
)
from mnemora.code_intel import SymbolKind, symbol_id
from mnemora.infra.sqlite.code_files import SqliteCodeFileRepository
from mnemora.infra.sqlite.code_symbols import SqliteCodeSymbolRepository

OTHER_TENANT = "other-tenant"


def _symbol_identifier(*, tenant_id: str, path: str, kind: SymbolKind, qualified_name: str) -> str:
    return symbol_id(tenant_id, PROJECT, path, kind, qualified_name)


def _seed_two_tenants(
    connection: sqlite3.Connection,
) -> tuple[dict[str, str], dict[str, int]]:
    save_project(connection)
    save_project(connection, tenant_id=OTHER_TENANT, project_id=PROJECT)
    save_file(connection, "app/a.py")
    save_file(connection, "app/b.py", tenant_id=OTHER_TENANT)
    symbols = SqliteCodeSymbolRepository(connection)
    symbols.replace_file_derived(
        tenant_id=TENANT,
        project_id=PROJECT,
        relative_path="app/a.py",
        symbols=(
            extracted_symbol("a1", "needle_a1", "app.a.needle_a1", line=1),
            extracted_symbol("a2", "needle_a2", "app.a.needle_a2", line=2),
            extracted_symbol(
                "secret",
                "issue_token",
                "app.a.issue_token",
                line=3,
                docstring="password=supersecret123",
            ),
        ),
    )
    symbols.replace_file_derived(
        tenant_id=OTHER_TENANT,
        project_id=PROJECT,
        relative_path="app/b.py",
        symbols=(
            extracted_symbol("b1", "needle_b1", "app.b.needle_b1", line=1),
            extracted_symbol("b2", "needle_b2", "app.b.needle_b2", line=2),
        ),
    )
    identifiers = {
        "a1": _symbol_identifier(
            tenant_id=TENANT,
            path="app/a.py",
            kind=SymbolKind.FUNCTION,
            qualified_name="app.a.needle_a1",
        ),
        "a2": _symbol_identifier(
            tenant_id=TENANT,
            path="app/a.py",
            kind=SymbolKind.FUNCTION,
            qualified_name="app.a.needle_a2",
        ),
        "secret": _symbol_identifier(
            tenant_id=TENANT,
            path="app/a.py",
            kind=SymbolKind.FUNCTION,
            qualified_name="app.a.issue_token",
        ),
        "b1": _symbol_identifier(
            tenant_id=OTHER_TENANT,
            path="app/b.py",
            kind=SymbolKind.FUNCTION,
            qualified_name="app.b.needle_b1",
        ),
        "b2": _symbol_identifier(
            tenant_id=OTHER_TENANT,
            path="app/b.py",
            kind=SymbolKind.FUNCTION,
            qualified_name="app.b.needle_b2",
        ),
    }
    rowids = {
        str(row["id"]): int(row["rowid"])
        for row in connection.execute("SELECT id, rowid FROM code_symbols").fetchall()
    }
    return identifiers, rowids


def _corrupt_fts(
    connection: sqlite3.Connection,
    identifiers: dict[str, str],
    rowids: dict[str, int],
) -> None:
    # Remove project A's rows and one other-tenant row, leaving B2 intact.
    connection.execute(
        "DELETE FROM code_symbol_fts WHERE tenant_id = ? AND project_id = ?",
        (TENANT, PROJECT),
    )
    connection.execute(
        "DELETE FROM code_symbol_fts WHERE symbol_id = ?",
        (identifiers["b1"],),
    )
    insert = """
        INSERT INTO code_symbol_fts (
            rowid, symbol_id, tenant_id, project_id, name, qualified_name,
            signature, docstring, path
        ) VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?)
    """
    # Misaligned rowid: A1's rowid claims A2's symbol id.
    connection.execute(
        insert,
        (
            rowids[identifiers["a1"]],
            identifiers["a2"],
            TENANT,
            PROJECT,
            "needle_corrupt_a",
            "app.a.needle_a2",
            "app/a.py",
        ),
    )
    # Another tenant's rowid under this tenant's scope: a rowid-only join
    # would return B1 (another tenant's symbol) to tenant A.
    connection.execute(
        insert,
        (
            rowids[identifiers["b1"]],
            identifiers["a1"],
            TENANT,
            PROJECT,
            "needle_leak_b",
            "app.a.needle_a1",
            "app/a.py",
        ),
    )
    # Stale orphan rowid with no matching code_symbols row.
    connection.execute(
        insert,
        (
            max(rowids.values()) + 10_000,
            identifiers["a2"],
            TENANT,
            PROJECT,
            "needle_orphan",
            "app.a.needle_a2",
            "app/a.py",
        ),
    )


def _fts_snapshot(connection: sqlite3.Connection) -> list[tuple[object, ...]]:
    return sorted(
        tuple(row) for row in connection.execute("SELECT rowid, * FROM code_symbol_fts").fetchall()
    )


def _scoped_fts_rows(connection: sqlite3.Connection) -> list[tuple[int, str]]:
    return [
        (int(row["rowid"]), str(row["symbol_id"]))
        for row in connection.execute(
            """
            SELECT rowid, symbol_id FROM code_symbol_fts
            WHERE tenant_id = ? AND project_id = ?
            ORDER BY rowid
            """,
            (TENANT, PROJECT),
        ).fetchall()
    ]


def test_search_symbols_rejects_misaligned_and_cross_tenant_fts_rows(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        identifiers, rowids = _seed_two_tenants(connection)
        _corrupt_fts(connection, identifiers, rowids)
        symbols = SqliteCodeSymbolRepository(connection)

        assert symbols.search_symbols("needle", tenant_id=TENANT, project_id=PROJECT) == ()

        other_hits = symbols.search_symbols("needle", tenant_id=OTHER_TENANT, project_id=PROJECT)
        assert {hit.symbol_id for hit in other_hits} == {identifiers["b2"]}
        assert all(
            hit.tenant_id == OTHER_TENANT and hit.project_id == PROJECT for hit in other_hits
        )
    finally:
        connection.close()


def test_rebuild_symbol_fts_restores_corrupt_project_rows_with_counts(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        identifiers, rowids = _seed_two_tenants(connection)
        _corrupt_fts(connection, identifiers, rowids)
        symbols = SqliteCodeSymbolRepository(connection)

        counts = symbols.rebuild_symbol_fts(TENANT, PROJECT)

        assert counts.symbols == 3
        assert counts.fts_rows == 2
        assert counts.fts_redacted == 1
        hits = symbols.search_symbols("needle", tenant_id=TENANT, project_id=PROJECT)
        assert {hit.symbol_id for hit in hits} == {identifiers["a1"], identifiers["a2"]}
        assert all(hit.tenant_id == TENANT and hit.project_id == PROJECT for hit in hits)
        for forbidden in ("issue_token", "supersecret123"):
            assert symbols.search_symbols(forbidden, tenant_id=TENANT, project_id=PROJECT) == ()

        expected_rows = sorted(
            [
                (rowids[identifiers["a1"]], identifiers["a1"]),
                (rowids[identifiers["a2"]], identifiers["a2"]),
            ]
        )
        assert _scoped_fts_rows(connection) == expected_rows
        for rowid_value, symbol_id_value in expected_rows:
            symbol_row = connection.execute(
                "SELECT rowid, id FROM code_symbols WHERE rowid = ?", (rowid_value,)
            ).fetchone()
            assert symbol_row is not None
            assert str(symbol_row["id"]) == symbol_id_value
        # B2's untouched row survives and stays searchable in its own scope.
        assert count_rows(connection, "code_symbol_fts") == 3
        other_hits = symbols.search_symbols("needle", tenant_id=OTHER_TENANT, project_id=PROJECT)
        assert {hit.symbol_id for hit in other_hits} == {identifiers["b2"]}
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []

        after_first = _fts_snapshot(connection)
        repeated = symbols.rebuild_symbol_fts(TENANT, PROJECT)
        assert repeated == counts
        assert _fts_snapshot(connection) == after_first
    finally:
        connection.close()


def test_rebuild_symbol_fts_is_atomic_when_insert_fails(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        identifiers, rowids = _seed_two_tenants(connection)
        _corrupt_fts(connection, identifiers, rowids)
        before = _fts_snapshot(connection)

        def should_fail(sql: str, parameters: Sequence[object] | Mapping[str, object]) -> bool:
            del parameters
            return " ".join(sql.upper().split()).startswith("INSERT INTO CODE_SYMBOL_FTS")

        proxy = FailingConnection(connection, should_fail)
        failing_symbols = SqliteCodeSymbolRepository(proxy)  # type: ignore[arg-type]
        with pytest.raises(sqlite3.OperationalError, match="injected failure"):
            failing_symbols.rebuild_symbol_fts(TENANT, PROJECT)

        assert proxy.injected == 1
        assert _fts_snapshot(connection) == before
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_fts_rowid_deletes_are_guarded_by_symbol_id(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        save_project(connection)
        save_file(connection, "app/a.py")
        save_file(connection, "app/b.py")
        symbols = SqliteCodeSymbolRepository(connection)
        symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="app/a.py",
            symbols=(
                extracted_symbol("a1", "first", "app.a.first", line=1),
                extracted_symbol("a2", "second", "app.a.second", line=4),
            ),
        )
        first_id = _symbol_identifier(
            tenant_id=TENANT,
            path="app/a.py",
            kind=SymbolKind.FUNCTION,
            qualified_name="app.a.first",
        )
        second_id = _symbol_identifier(
            tenant_id=TENANT,
            path="app/a.py",
            kind=SymbolKind.FUNCTION,
            qualified_name="app.a.second",
        )
        first_rowid = int(
            connection.execute(
                "SELECT rowid FROM code_symbols WHERE id = ?", (first_id,)
            ).fetchone()[0]
        )
        # Corrupt A1's FTS row so it claims A2's symbol id.
        connection.execute(
            "UPDATE code_symbol_fts SET symbol_id = ? WHERE rowid = ?",
            (second_id, first_rowid),
        )

        symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="app/a.py",
            symbols=(extracted_symbol("a2", "second", "app.a.second", line=4),),
        )
        corrupt_row = connection.execute(
            "SELECT symbol_id FROM code_symbol_fts WHERE rowid = ?", (first_rowid,)
        ).fetchone()
        assert corrupt_row is None
        assert _scoped_fts_rows(connection) == [
            (
                int(
                    connection.execute(
                        "SELECT rowid FROM code_symbols WHERE id = ?", (second_id,)
                    ).fetchone()[0]
                ),
                second_id,
            )
        ]

        symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="app/b.py",
            symbols=(extracted_symbol("b1", "thing", "app.b.thing", line=1),),
        )
        b_id = _symbol_identifier(
            tenant_id=TENANT,
            path="app/b.py",
            kind=SymbolKind.FUNCTION,
            qualified_name="app.b.thing",
        )
        b_rowid = int(
            connection.execute("SELECT rowid FROM code_symbols WHERE id = ?", (b_id,)).fetchone()[0]
        )
        connection.execute(
            "UPDATE code_symbol_fts SET symbol_id = ? WHERE rowid = ?",
            ("foreign-symbol-id", b_rowid),
        )

        assert SqliteCodeFileRepository(connection).delete_file(TENANT, PROJECT, "app/b.py")
        kept = connection.execute(
            "SELECT symbol_id FROM code_symbol_fts WHERE rowid = ?", (b_rowid,)
        ).fetchone()
        assert kept is not None
        assert str(kept["symbol_id"]) == "foreign-symbol-id"
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_replace_heals_corrupt_live_fts_rows_without_touching_other_projects(
    tmp_path: Path,
) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        identifiers, rowids = _seed_two_tenants(connection)
        symbols = SqliteCodeSymbolRepository(connection)
        a1_rowid = rowids[identifiers["a1"]]
        # Foreign FTS row occupying A1's live symbol rowid, plus a stray row
        # carrying A1's symbol_id at another rowid.
        connection.execute(
            "UPDATE code_symbol_fts SET symbol_id = ? WHERE rowid = ?",
            (identifiers["b1"], a1_rowid),
        )
        connection.execute(
            """
            INSERT INTO code_symbol_fts (
                rowid, symbol_id, tenant_id, project_id, name, qualified_name,
                signature, docstring, path
            ) VALUES (?, ?, ?, ?, 'stray', 'app.a.needle_a1', NULL, NULL, 'app/a.py')
            """,
            (max(rowids.values()) + 500, identifiers["a1"], TENANT, PROJECT),
        )

        symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="app/a.py",
            symbols=(
                extracted_symbol("a1", "needle_a1", "app.a.needle_a1", line=1),
                extracted_symbol("a2", "needle_a2", "app.a.needle_a2", line=2),
            ),
        )

        assert _scoped_fts_rows(connection) == sorted(
            [
                (rowids[identifiers["a1"]], identifiers["a1"]),
                (rowids[identifiers["a2"]], identifiers["a2"]),
            ]
        )
        for rowid_value, symbol_id_value in _scoped_fts_rows(connection):
            row = connection.execute(
                """
                SELECT s.rowid AS symbol_rowid, s.id AS symbol_id,
                       f.tenant_id AS fts_tenant, f.project_id AS fts_project
                FROM code_symbol_fts f
                JOIN code_symbols s ON s.rowid = f.rowid
                WHERE f.rowid = ?
                """,
                (rowid_value,),
            ).fetchone()
            assert row is not None
            assert int(row["symbol_rowid"]) == rowid_value
            assert str(row["symbol_id"]) == symbol_id_value
            assert str(row["fts_tenant"]) == TENANT
            assert str(row["fts_project"]) == PROJECT

        other_hits = symbols.search_symbols("needle_b", tenant_id=OTHER_TENANT, project_id=PROJECT)
        assert {hit.symbol_id for hit in other_hits} == {
            identifiers["b1"],
            identifiers["b2"],
        }
        other_rowids = {
            int(row["rowid"]): str(row["symbol_id"])
            for row in connection.execute(
                "SELECT rowid, symbol_id FROM code_symbol_fts WHERE tenant_id = ?",
                (OTHER_TENANT,),
            ).fetchall()
        }
        assert other_rowids == {
            rowids[identifiers["b1"]]: identifiers["b1"],
            rowids[identifiers["b2"]]: identifiers["b2"],
        }
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()
