"""Integration test for the lazily loaded SQLite-Vector extension (spec 9.3)."""

import sqlite3
import struct

import pytest

from mnemora.infra.sqlite.sqlite_vector import (
    FULL_SCAN_MODULE,
    INIT_FUNCTION,
    TESTED_EXTENSION_VERSION,
    VERSION_FUNCTION,
    load_vector_extension,
    vector_version,
)


def test_sqlite_vector_extension_loads_and_reports_version() -> None:
    connection = sqlite3.connect(":memory:")
    try:
        try:
            load_vector_extension(connection)
        except (sqlite3.Error, OSError, ModuleNotFoundError) as exc:
            pytest.skip(f"SQLite-Vector extension cannot load on this host: {exc}")

        assert vector_version(connection) == TESTED_EXTENSION_VERSION
        assert VERSION_FUNCTION == "vector_version"
        assert INIT_FUNCTION == "vector_init"
        assert FULL_SCAN_MODULE == "vector_full_scan"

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


def test_sqlite_vector_full_scan_contract_is_frozen_for_tested_version() -> None:
    connection = sqlite3.connect(":memory:")
    try:
        try:
            load_vector_extension(connection)
        except (sqlite3.Error, OSError, ModuleNotFoundError) as exc:
            pytest.skip(f"SQLite-Vector extension cannot load on this host: {exc}")

        assert vector_version(connection) == TESTED_EXTENSION_VERSION
        connection.execute("CREATE TABLE vectors (id TEXT PRIMARY KEY, embedding BLOB NOT NULL)")
        connection.execute(
            "INSERT INTO vectors (id, embedding) VALUES ('a', ?)",
            (struct.pack("<2f", 1.0, 0.0),),
        )
        connection.execute(
            "INSERT INTO vectors (id, embedding) VALUES ('b', ?)",
            (struct.pack("<2f", 0.0, 1.0),),
        )
        connection.execute(
            f"SELECT {INIT_FUNCTION}('vectors', 'embedding', "
            "'type=FLOAT32,dimension=2,distance=COSINE')"
        )

        rows = connection.execute(
            f"SELECT id, distance FROM {FULL_SCAN_MODULE}('vectors', 'embedding', ?) "
            "ORDER BY distance",
            (struct.pack("<2f", 1.0, 0.0),),
        ).fetchall()

        assert [(int(row[0]), round(float(row[1]), 5)) for row in rows] == [
            (1, 0.0),
            (2, 1.0),
        ]
    finally:
        connection.close()
