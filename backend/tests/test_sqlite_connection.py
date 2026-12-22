"""Tests for the SQLite connection factory, pragmas and transactions."""

import errno
import os
import sqlite3
import stat
import threading
import time
from pathlib import Path

import pytest
import structlog.testing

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


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.mark.skipif(os.name != "posix", reason="POSIX owner-only file modes")
def test_connect_creates_private_database_directory_and_files(tmp_path: Path) -> None:
    data_dir = tmp_path / "private-data"
    db = data_dir / "db.sqlite"

    connection = connect(db, busy_timeout_ms=1000)
    try:
        connection.execute("CREATE TABLE t (x INTEGER)")
        connection.execute("INSERT INTO t VALUES (1)")
        assert _mode(db) == 0o600
        assert _mode(data_dir) == 0o700
        for suffix in ("-wal", "-shm"):
            sidecar = Path(f"{db}{suffix}")
            if sidecar.exists():
                assert _mode(sidecar) == 0o600
    finally:
        connection.close()


@pytest.mark.skipif(os.name != "posix", reason="POSIX owner-only file modes")
def test_connect_tightens_existing_loose_database_and_sidecar_permissions(
    tmp_path: Path,
) -> None:
    db = tmp_path / "loose.sqlite"
    raw = sqlite3.connect(db)
    try:
        raw.execute("PRAGMA journal_mode = WAL")
        raw.execute("CREATE TABLE t (x INTEGER)")
        raw.execute("INSERT INTO t VALUES (1)")
        raw.commit()
        targets = (db, Path(f"{db}-wal"), Path(f"{db}-shm"))
        existing = [target for target in targets if target.exists()]
        assert existing
        for target in existing:
            os.chmod(target, 0o644)
        assert _mode(db) == 0o644

        connection = connect(db, busy_timeout_ms=1000)
        try:
            for target in targets:
                if target.exists():
                    assert _mode(target) == 0o600
        finally:
            connection.close()
    finally:
        raw.close()


@pytest.mark.skipif(os.name != "posix", reason="POSIX owner-only file modes")
@pytest.mark.parametrize(
    ("error_type", "error_number", "expected_type"),
    [
        (PermissionError, errno.EACCES, "PermissionError"),
        (OSError, errno.EROFS, "OSError"),
    ],
)
def test_connect_warns_redacted_and_continues_when_chmod_is_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error_type: type[OSError],
    error_number: int,
    expected_type: str,
) -> None:
    data_dir = tmp_path / "secret-owner-token"
    data_dir.mkdir()
    db = data_dir / "private.sqlite"
    raw = sqlite3.connect(db)
    try:
        raw.execute("PRAGMA journal_mode = WAL")
        raw.execute("CREATE TABLE t (x INTEGER)")
        raw.execute("INSERT INTO t VALUES (1)")
        raw.commit()
    finally:
        raw.close()

    def reject_chmod(target: object, mode: int) -> None:
        raise error_type(error_number, "chmod rejected", str(target))

    monkeypatch.setattr("mnemora.infra.sqlite.connection.os.chmod", reject_chmod)

    with structlog.testing.capture_logs() as logs:
        connection = connect(db, busy_timeout_ms=1000)
        try:
            assert connection.execute("SELECT x FROM t").fetchall()[0][0] == 1
            connection.execute("INSERT INTO t VALUES (2)")
        finally:
            connection.close()

    warnings = [
        entry for entry in logs if entry.get("event") == "sqlite.permission_tightening_skipped"
    ]
    assert warnings
    assert "database" in {str(entry.get("file")) for entry in warnings}
    assert {str(entry.get("file")) for entry in warnings} <= {"database", "wal", "shm"}
    for entry in warnings:
        assert entry.get("error_type") == expected_type
        assert entry.get("errno") == error_number
        assert entry.get("log_level") == "warning"
    rendered = repr(logs)
    assert "secret-owner-token" not in rendered
    assert "private.sqlite" not in rendered
    assert "chmod rejected" not in rendered
