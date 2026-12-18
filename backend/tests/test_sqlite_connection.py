"""Tests for the SQLite connection factory, pragmas and transactions."""

import threading
import time
from pathlib import Path

import pytest

from mnemora.infra.sqlite.connection import connect, transaction

AUDIT_EVENTS_DDL = """
CREATE TABLE audit_events (
    id TEXT PRIMARY KEY,
    tenant_id TEXT,
    project_id TEXT,
    event_type TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
)
"""


def test_connect_applies_base_pragmas(tmp_path: Path) -> None:
    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=2500)
    try:
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert connection.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert connection.execute("PRAGMA busy_timeout").fetchone()[0] == 2500
    finally:
        connection.close()


def test_connect_enforces_foreign_keys(tmp_path: Path) -> None:
    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        connection.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
        connection.execute(
            "CREATE TABLE child (id INTEGER PRIMARY KEY, parent_id INTEGER REFERENCES parent(id))"
        )
        with pytest.raises(Exception, match="FOREIGN KEY constraint failed"):
            connection.execute("INSERT INTO child (id, parent_id) VALUES (1, 999)")
    finally:
        connection.close()


def test_transaction_commits_and_rolls_back(tmp_path: Path) -> None:
    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        connection.execute("CREATE TABLE items (id INTEGER PRIMARY KEY)")

        with transaction(connection):
            connection.execute("INSERT INTO items (id) VALUES (1)")

        assert [row[0] for row in connection.execute("SELECT id FROM items")] == [1]

        with pytest.raises(RuntimeError, match="boom"), transaction(connection):
            connection.execute("INSERT INTO items (id) VALUES (2)")
            raise RuntimeError("boom")

        assert [row[0] for row in connection.execute("SELECT id FROM items")] == [1]
    finally:
        connection.close()


def test_wal_reader_is_not_blocked_by_open_writer_and_second_writer_waits(
    tmp_path: Path,
) -> None:
    db = tmp_path / "concurrency.sqlite"
    setup = connect(db, busy_timeout_ms=5000)
    setup.execute(AUDIT_EVENTS_DDL)
    setup.close()

    writer = connect(db, busy_timeout_ms=5000)
    reader = connect(db, busy_timeout_ms=5000)
    try:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute(
            "INSERT INTO audit_events (id, event_type, created_at) VALUES (?, ?, ?)",
            ("e1", "first", "2026-01-01T00:00:00+00:00"),
        )

        # WAL lets the reader read the last committed snapshot while the writer
        # holds the write lock; if the reader were blocked this call would stall.
        assert [row[0] for row in reader.execute("SELECT id FROM audit_events")] == []

        outcomes: list[str] = []
        started = threading.Event()

        def run_second_writer() -> None:
            # sqlite3 connections are thread-bound: open inside the worker thread.
            connection = connect(db, busy_timeout_ms=5000)
            try:
                started.set()
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    "INSERT INTO audit_events (id, event_type, created_at) VALUES (?, ?, ?)",
                    ("e2", "second", "2026-01-01T00:00:01+00:00"),
                )
                connection.execute("COMMIT")
                outcomes.append("committed")
            except Exception as exc:  # pragma: no cover - surfaced through outcomes
                outcomes.append(f"error: {exc!r}")
            finally:
                connection.close()

        thread = threading.Thread(target=run_second_writer)
        thread.start()
        assert started.wait(1.0)
        time.sleep(0.2)
        # The second writer is blocked on busy_timeout while the first still holds
        # the write lock; the reader above was unaffected.
        assert thread.is_alive()
        assert outcomes == []

        writer.execute("COMMIT")
        thread.join(5.0)
        assert not thread.is_alive()
        assert outcomes == ["committed"]
        assert [row[0] for row in reader.execute("SELECT id FROM audit_events ORDER BY id")] == [
            "e1",
            "e2",
        ]
    finally:
        for connection in (writer, reader):
            connection.close()
