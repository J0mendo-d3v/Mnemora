"""Tests for the SQLite fault-injection helpers used by the evaluation harness."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.error_translation import (
    is_busy_or_locked_error as public_is_busy_or_locked_error,
)
from mnemora.infra.sqlite.fault_injection import (
    hold_write_lock,
    is_busy_or_locked_error,
    raw_operational_error,
)


def test_fault_injection_exposes_the_public_classifier() -> None:
    assert is_busy_or_locked_error is public_is_busy_or_locked_error


def _prepare(path: Path) -> None:
    connection = connect(path, busy_timeout_ms=200)
    try:
        connection.execute("CREATE TABLE IF NOT EXISTS items (id INTEGER PRIMARY KEY, name TEXT)")
    finally:
        connection.close()


def test_hold_write_lock_blocks_another_writer_until_released(tmp_path: Path) -> None:
    path = tmp_path / "fault.db"
    _prepare(path)
    writer = connect(path, busy_timeout_ms=50)
    try:
        with hold_write_lock(path, busy_timeout_ms=50):
            with pytest.raises(sqlite3.OperationalError) as exc_info:
                writer.execute("INSERT INTO items (name) VALUES ('blocked')")
            assert is_busy_or_locked_error(exc_info.value)
        writer.execute("INSERT INTO items (name) VALUES ('accepted')")
        count = writer.execute("SELECT COUNT(*) FROM items").fetchone()[0]
        assert count == 1
    finally:
        writer.close()


def test_raw_operational_error_carries_the_busy_message() -> None:
    error = raw_operational_error("database is locked")
    assert isinstance(error, sqlite3.OperationalError)
    assert str(error) == "database is locked"


def test_is_busy_or_locked_error_matches_only_busy_or_locked_messages() -> None:
    assert is_busy_or_locked_error(raw_operational_error("database is locked")) is True
    assert is_busy_or_locked_error(raw_operational_error("database table is locked")) is True
    assert is_busy_or_locked_error(raw_operational_error("database is busy")) is True
    assert is_busy_or_locked_error(raw_operational_error("no such table: items")) is False
    assert is_busy_or_locked_error(RuntimeError("database is locked")) is False
