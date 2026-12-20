"""Integration test for the lazily loaded SQLite-Vector extension (spec 9.3)."""

import sqlite3

import pytest

from mnemora.infra.sqlite.sqlite_vector import load_vector_extension, vector_version


def test_sqlite_vector_extension_loads_and_reports_version() -> None:
    connection = sqlite3.connect(":memory:")
    try:
        try:
            load_vector_extension(connection)
        except (sqlite3.Error, OSError, ModuleNotFoundError) as exc:
            pytest.skip(f"SQLite-Vector extension cannot load on this host: {exc}")

        assert vector_version(connection)

        compile_options = {row[0] for row in connection.execute("PRAGMA compile_options")}
        assert "ENABLE_FTS5" in compile_options

        connection.execute("CREATE VIRTUAL TABLE notes_fts USING fts5(body)")
        connection.execute("INSERT INTO notes_fts (body) VALUES ('hola mundo')")
        matches = connection.execute(
            "SELECT body FROM notes_fts WHERE notes_fts MATCH 'mundo'"
        ).fetchall()
        assert [row[0] for row in matches] == ["hola mundo"]
    finally:
        connection.close()
