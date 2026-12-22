"""Tests for the SQLite memory unit of work and idempotency storage (S6, D4)."""

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_uow import (
    SqliteIdempotencyRepository,
    SqliteMemoryUnitOfWork,
)
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.infra.sqlite.repository import Repository
from mnemora.memory.authorization import issue_memory_write_capability
from mnemora.memory.entities import MemoryIdempotencyRecord, MemoryItem
from mnemora.memory.enums import MemoryType

NOW = datetime(2026, 1, 1, tzinfo=UTC)
CAPABILITY = issue_memory_write_capability()


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = connect(tmp_path / "uow.db", busy_timeout_ms=1000)
    apply_migrations(connection)
    try:
        yield connection
    finally:
        connection.close()


def test_idempotency_repository_owns_its_table_and_round_trips(
    connection: sqlite3.Connection,
) -> None:
    assert issubclass(SqliteIdempotencyRepository, Repository)
    assert SqliteIdempotencyRepository.tables == ("memory_idempotency",)

    with SqliteMemoryUnitOfWork(connection).transaction(CAPABILITY) as repos:
        repos.items.add(
            MemoryItem(
                id="memory-1",
                project_id="proj-1",
                memory_type=MemoryType.PROJECT_MEMORY,
                content_hash="hash-1",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        record = MemoryIdempotencyRecord(
            id="idem-1",
            project_id="proj-1",
            idempotency_key="key-1",
            memory_id="memory-1",
            version_id=None,
            created=True,
            created_at=NOW,
        )
        repos.idempotency.add(record)

    with SqliteMemoryUnitOfWork(connection).transaction(CAPABILITY) as repos:
        loaded = repos.idempotency.get(
            tenant_id="default", project_id="proj-1", idempotency_key="key-1"
        )

    assert loaded == record


def test_idempotency_is_unique_per_tenant_project_and_key(
    connection: sqlite3.Connection,
) -> None:
    with SqliteMemoryUnitOfWork(connection).transaction(CAPABILITY) as repos:
        repos.items.add(
            MemoryItem(
                id="memory-1",
                project_id="proj-1",
                memory_type=MemoryType.PROJECT_MEMORY,
                content_hash="hash-1",
                created_at=NOW,
                updated_at=NOW,
            )
        )

    with (
        pytest.raises(sqlite3.IntegrityError, match="UNIQUE"),
        SqliteMemoryUnitOfWork(connection).transaction(CAPABILITY) as repos,
    ):
        for record_id in ("idem-1", "idem-2"):
            repos.idempotency.add(
                MemoryIdempotencyRecord(
                    id=record_id,
                    project_id="proj-1",
                    idempotency_key="key-1",
                    memory_id="memory-1",
                    version_id=None,
                    created=True,
                    created_at=NOW,
                )
            )

    row = connection.execute("SELECT COUNT(*) FROM memory_idempotency").fetchone()
    assert row is not None and int(row[0]) == 0


def test_transaction_rolls_back_every_repository_on_error(
    connection: sqlite3.Connection,
) -> None:
    class Boom(RuntimeError):
        pass

    with (
        pytest.raises(Boom),
        SqliteMemoryUnitOfWork(connection).transaction(CAPABILITY) as repos,
    ):
        repos.items.add(
            MemoryItem(
                id="memory-1",
                project_id="proj-1",
                memory_type=MemoryType.PROJECT_MEMORY,
                content_hash="hash-1",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        raise Boom

    count = connection.execute("SELECT COUNT(*) FROM memory_items").fetchone()
    assert count is not None and int(count[0]) == 0
