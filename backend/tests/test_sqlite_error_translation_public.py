"""Contract tests for the public SQLite busy/locked classifier."""

from __future__ import annotations

import sqlite3

import pytest

from mnemora.infra.sqlite import error_translation
from mnemora.infra.sqlite.error_translation import (
    is_busy_or_locked_error,
    translate_storage_errors,
)
from mnemora.memory.errors import MemoryStorageUnavailableError


class _CodedOperationalError(sqlite3.OperationalError):
    def __init__(self, message: str, code: int) -> None:
        super().__init__(message)
        self.sqlite_errorcode = code


def test_public_classifier_name_and_message_matching() -> None:
    assert hasattr(error_translation, "is_busy_or_locked_error")
    assert is_busy_or_locked_error(sqlite3.OperationalError("database is locked")) is True
    assert is_busy_or_locked_error(sqlite3.OperationalError("database table is locked")) is True
    assert is_busy_or_locked_error(sqlite3.OperationalError("database is busy")) is True
    assert is_busy_or_locked_error(sqlite3.OperationalError("no such table: items")) is False
    assert is_busy_or_locked_error(RuntimeError("database is locked")) is False


def test_public_classifier_uses_sqlite_errorcode_busy_and_locked() -> None:
    assert is_busy_or_locked_error(_CodedOperationalError("other", sqlite3.SQLITE_BUSY)) is True
    assert is_busy_or_locked_error(_CodedOperationalError("other", sqlite3.SQLITE_LOCKED)) is True
    assert is_busy_or_locked_error(_CodedOperationalError("other", sqlite3.SQLITE_ERROR)) is False


def test_translate_storage_errors_uses_public_classifier() -> None:
    with (
        pytest.raises(MemoryStorageUnavailableError, match="memory storage is busy"),
        translate_storage_errors(),
    ):
        raise sqlite3.OperationalError("database is locked")

    with (
        pytest.raises(sqlite3.OperationalError, match="no such table"),
        translate_storage_errors(),
    ):
        raise sqlite3.OperationalError("no such table: items")
