"""Shared helpers for HTTP-level advisor, profile and context tests."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from advisor_support import ScriptedContextBuilder, request_for
from context_engine_support import (
    OTHER_PROJECT,
    OTHER_TENANT,
    PROJECT,
    add_memory,
    open_database,
)
from mnemora.advisor import AdvisorService, RuleBasedDictamenGenerator
from mnemora.config.settings import Settings
from mnemora.infra.sqlite.advisor_uow import SqliteAdvisorUnitOfWork
from mnemora.infra.sqlite.connection import connect
from mnemora.memory.enums import MemoryState

READONLY_PREFIXES = ("memory_", "embedding_", "code_")
QUESTION = "Should we adopt sqlite wal journaling?"
ALTERNATIVE = {"id": "a1", "title": "Adopt SQLite WAL journaling"}
REASON_LIMIT = 1000


@contextmanager
def connection(settings: Settings) -> Iterator[sqlite3.Connection]:
    conn = connect(settings.database_path, busy_timeout_ms=1000)
    try:
        yield conn
    finally:
        conn.close()


def evaluate_payload(**overrides: object) -> dict[str, Any]:
    body: dict[str, Any] = {
        "project_id": PROJECT,
        "question": QUESTION,
        "alternatives": [dict(ALTERNATIVE)],
    }
    body.update(overrides)
    return body


def context_payload(**overrides: object) -> dict[str, Any]:
    body: dict[str, Any] = {"project_id": PROJECT, "query": "wal mode"}
    body.update(overrides)
    return body


def seed_advisor_corpus(settings: Settings, *, contradiction: bool = False) -> dict[str, str]:
    conn = open_database(settings.database_path)
    try:
        ids: dict[str, str] = {}
        ids["support"] = add_memory(
            conn,
            "should we adopt sqlite wal journaling for durable writes in production",
            reference="ref-support",
            source_type="session",
        )
        if contradiction:
            ids["oppose"] = add_memory(
                conn,
                "should we adopt sqlite wal journaling avoid forbidden",
                reference="ref-oppose",
                source_type="documentation",
            )
        return ids
    finally:
        conn.close()


def seed_filter_corpus(settings: Settings) -> dict[str, str]:
    conn = open_database(settings.database_path)
    try:
        ids: dict[str, str] = {}
        ids["active_session"] = add_memory(
            conn,
            "wal mode active session note",
            reference="ref-active-session",
            source_type="session",
            observed_at=datetime(2026, 2, 3, 12, 0, tzinfo=UTC),
        )
        ids["active_doc"] = add_memory(
            conn,
            "wal mode active documentation note",
            reference="ref-active-doc",
            source_type="documentation",
            observed_at=datetime(2026, 2, 1, 12, 0, tzinfo=UTC),
        )
        ids["uncertain"] = add_memory(
            conn,
            "wal mode uncertain claim",
            state=MemoryState.UNCERTAIN,
            reference="ref-uncertain",
            source_type="session",
            observed_at=datetime(2026, 2, 3, 12, 0, tzinfo=UTC),
        )
        ids["deprecated"] = add_memory(
            conn,
            "wal mode deprecated note",
            state=MemoryState.DEPRECATED,
            reference="ref-deprecated",
            source_type="session",
            observed_at=datetime(2026, 2, 3, 12, 0, tzinfo=UTC),
        )
        ids["other_project"] = add_memory(
            conn,
            "wal mode other project distractor",
            project_id=OTHER_PROJECT,
            reference="ref-other-project",
            source_type="session",
            observed_at=datetime(2026, 2, 3, 12, 0, tzinfo=UTC),
        )
        ids["other_tenant"] = add_memory(
            conn,
            "wal mode other tenant distractor",
            tenant_id=OTHER_TENANT,
            reference="ref-other-tenant",
            source_type="session",
            observed_at=datetime(2026, 2, 3, 12, 0, tzinfo=UTC),
        )
        return ids
    finally:
        conn.close()


def table_snapshot(
    settings: Settings, prefixes: tuple[str, ...] = READONLY_PREFIXES
) -> dict[str, list[tuple[object, ...]]]:
    conn = open_database(settings.database_path)
    try:
        names = [
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            if str(row[0]).startswith(prefixes)
        ]
        return {
            name: sorted(tuple(row) for row in conn.execute(f'SELECT * FROM "{name}"'))
            for name in names
        }
    finally:
        conn.close()


def audit_rows(settings: Settings) -> list[dict[str, Any]]:
    conn = open_database(settings.database_path)
    try:
        rows = conn.execute(
            "SELECT action, actor, subject_type, subject_id, payload FROM audit_events "
            "ORDER BY created_at ASC, id ASC"
        ).fetchall()
        return [
            {
                "action": str(row["action"]),
                "actor": str(row["actor"]),
                "subject_type": str(row["subject_type"]),
                "subject_id": str(row["subject_id"]),
                "payload": str(row["payload"]),
            }
            for row in rows
        ]
    finally:
        conn.close()


def row_count(settings: Settings, table: str) -> int:
    conn = open_database(settings.database_path)
    try:
        row = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
        assert row is not None
        return int(row[0])
    finally:
        conn.close()


def seed_foreign_verdict(
    settings: Settings, *, tenant_id: str = OTHER_TENANT, project_id: str = PROJECT
) -> str:
    conn = open_database(settings.database_path)
    try:
        service = AdvisorService(
            unit_of_work=SqliteAdvisorUnitOfWork(conn),
            context_builder=ScriptedContextBuilder(),
            generator=RuleBasedDictamenGenerator(),
        )
        result = service.evaluate(request_for(tenant_id=tenant_id, project_id=project_id))
        return result.verdict.id
    finally:
        conn.close()


def payload_markers(settings: Settings) -> str:
    return json.dumps(audit_rows(settings), sort_keys=True, ensure_ascii=False)
