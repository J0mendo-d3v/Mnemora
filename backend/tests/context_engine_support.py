"""Shared corpus and wiring helpers for Context Engine tests (S2-S5)."""

from __future__ import annotations

import json
import random
import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from mnemora.config.settings import Settings
from mnemora.curator.service import CuratorService
from mnemora.infra.sqlite.advisor_verdicts import canonical_utc_text
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.memory.enums import Confidence, MemoryKind, MemoryState, MemoryType
from mnemora.memory.ingest import IngestRequest
from mnemora.memory.normalization import content_hash
from mnemora.memory.ports import MemoryVersionIndexer

TENANT = "default"
OTHER_TENANT = "other-tenant"
PROJECT = "proj-1"
OTHER_PROJECT = "proj-2"
NOW = datetime(2026, 2, 3, 12, 0, tzinfo=UTC)

_STATE_ACTIONS = {
    MemoryState.ACTIVE: "promote",
    MemoryState.UNCERTAIN: "mark_uncertain",
    MemoryState.DEPRECATED: "deprecate",
    MemoryState.DELETED: "delete",
}

_VERDICT_COLUMNS = (
    "id, tenant_id, project_id, created_at, question, impact, status, confidence, "
    "intervention_level, dictamen, context_hash, pip_version, effective_config, "
    "generator_id, generator_version, output_hash"
)


def open_database(path: Path) -> sqlite3.Connection:
    """Open a migrated throwaway SQLite database."""
    connection = connect(path, busy_timeout_ms=1000)
    apply_migrations(connection)
    return connection


def settings_for(path: Path) -> Settings:
    """Settings bound to one throwaway database file."""
    return Settings(database_path=path, sqlite_busy_timeout_ms=1000)


def add_memory(
    connection: sqlite3.Connection,
    content: str,
    *,
    state: MemoryState = MemoryState.ACTIVE,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    source_type: str = "session",
    observed_at: datetime = NOW,
    confidence: Confidence = Confidence.HIGH,
    reference: str | None = None,
    key: str | None = None,
    embedding_index: MemoryVersionIndexer | None = None,
    kind: MemoryKind = MemoryKind.FACT,
    applies_to: tuple[str, ...] | None = None,
) -> str:
    """Ingest one memory through the Curator and move it to the requested state."""
    curator = CuratorService(SqliteMemoryUnitOfWork(connection), embedding_index=embedding_index)
    digest = content_hash(content)
    artifact = reference or f"artifact-{digest[:12]}"
    request = IngestRequest(
        tenant_id=tenant_id,
        project_id=project_id,
        memory_type=MemoryType.PROJECT_MEMORY,
        content=content,
        content_hash=digest,
        actor="tester",
        session_id="session-1",
        harness="pi",
        event_type="observation",
        confidence=confidence,
        source_type=source_type,
        artifact_ref=artifact,
        evidence_type="artifact",
        evidence_refs=(artifact,),
        observed_at=observed_at,
        idempotency_key=key or f"key-{tenant_id}-{project_id}-{source_type}-{digest[:12]}",
        kind=kind,
        applies_to=applies_to,
    )
    result = curator.ingest(request)
    action = _STATE_ACTIONS.get(state)
    if action is not None and result.state is not state:
        if action == "delete":
            approval = curator.record_delete_approval(
                result.memory_id, actor="tester", reason="test fixture state"
            )
            curator.delete(result.memory_id, approval_id=approval.id)
        else:
            getattr(curator, action)(result.memory_id, actor="tester")
    return result.memory_id


def add_verdict(
    connection: sqlite3.Connection,
    verdict_id: str,
    *,
    status: str = "ACCEPTED",
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    question: str = "Should the project keep WAL mode?",
    recommendation: str = "recommend a1",
    created_at: datetime = NOW,
) -> None:
    """Insert one advisor verdict row and set its lifecycle status."""
    dictamen = json.dumps(
        {"question": question, "recommendation": recommendation},
        sort_keys=True,
        separators=(",", ":"),
    )
    connection.execute(
        f"INSERT INTO advisor_verdicts ({_VERDICT_COLUMNS}) "
        "VALUES (?, ?, ?, ?, ?, 'LOW', 'PROPOSED', 'MEDIUM', 'OBSERVATION', ?, ?, 1, "
        "'{}', 'rule-based', '1', ?)",
        (
            verdict_id,
            tenant_id,
            project_id,
            canonical_utc_text(created_at),
            question,
            dictamen,
            "c" * 64,
            "d" * 64,
        ),
    )
    if status != "PROPOSED":
        connection.execute(
            "UPDATE advisor_verdicts SET status = ? WHERE id = ?",
            (status, verdict_id),
        )


class RecordingConnection:
    """Proxy over one connection that records every executed statement."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection
        self.statements: list[tuple[str, tuple[object, ...]]] = []

    def execute(self, sql: str, params: Sequence[object] = ()) -> sqlite3.Cursor:
        self.statements.append((sql, tuple(params)))
        return self._connection.execute(sql, params)

    def close(self) -> None:
        self._connection.close()


def _columns(connection: sqlite3.Connection, table: str) -> list[str]:
    return [str(row[1]) for row in connection.execute(f"PRAGMA table_info({table})").fetchall()]


def _shuffled_rows(rng: random.Random, rows: list[tuple[object, ...]]) -> list[tuple[object, ...]]:
    ordered = list(rows)
    rng.shuffle(ordered)
    return ordered


def copy_corpus(source: sqlite3.Connection, target: sqlite3.Connection, *, seed: int) -> None:
    """Copy a seeded corpus into an empty database with shuffled insertion order."""
    rng = random.Random(seed)

    item_columns = _columns(source, "memory_items")
    version_columns = _columns(source, "memory_versions")
    item_rows = [tuple(row) for row in source.execute("SELECT * FROM memory_items").fetchall()]
    version_rows = [
        tuple(row) for row in source.execute("SELECT * FROM memory_versions").fetchall()
    ]

    boot_columns = [name for name in item_columns if name != "current_version_id"]
    boot_indexes = [item_columns.index(name) for name in boot_columns]
    for row in _shuffled_rows(rng, item_rows):
        target.execute(
            f"INSERT INTO memory_items ({', '.join(boot_columns)}) "
            f"VALUES ({', '.join('?' for _ in boot_columns)})",
            [row[index] for index in boot_indexes],
        )
    for row in _shuffled_rows(rng, version_rows):
        target.execute(
            f"INSERT INTO memory_versions ({', '.join(version_columns)}) "
            f"VALUES ({', '.join('?' for _ in version_columns)})",
            row,
        )
    for row in item_rows:
        target.execute(
            "UPDATE memory_items SET current_version_id = ? WHERE id = ?",
            (row[item_columns.index("current_version_id")], row[item_columns.index("id")]),
        )
    for table in ("memory_sources", "memory_evidence", "memory_events", "memory_fts"):
        columns = _columns(source, table)
        rows = [tuple(row) for row in source.execute(f"SELECT * FROM {table}").fetchall()]
        for row in _shuffled_rows(rng, rows):
            target.execute(
                f"INSERT INTO {table} ({', '.join(columns)}) "
                f"VALUES ({', '.join('?' for _ in columns)})",
                row,
            )

    verdict_columns = _columns(source, "advisor_verdicts")
    status_index = verdict_columns.index("status")
    verdict_rows = [
        tuple(row) for row in source.execute("SELECT * FROM advisor_verdicts").fetchall()
    ]
    for row in _shuffled_rows(rng, verdict_rows):
        proposed = list(row)
        proposed[status_index] = "PROPOSED"
        target.execute(
            f"INSERT INTO advisor_verdicts ({', '.join(verdict_columns)}) "
            f"VALUES ({', '.join('?' for _ in verdict_columns)})",
            proposed,
        )
        if row[status_index] != "PROPOSED":
            target.execute(
                "UPDATE advisor_verdicts SET status = ? WHERE id = ?",
                (row[status_index], row[verdict_columns.index("id")]),
            )
