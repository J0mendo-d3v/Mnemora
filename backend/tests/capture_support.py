"""Shared builders and SQL helpers for Phase 5 capture journal tests."""

from __future__ import annotations

import random
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from mnemora.capture import (
    CaptureBatch,
    CaptureEvent,
    CaptureEventType,
    CaptureOutcome,
)
from mnemora.infra.sqlite.connection import connect, transaction
from mnemora.infra.sqlite.migrations import apply_migrations

TENANT = "default"
OTHER_TENANT = "other-tenant"
PROJECT = "proj-1"
OTHER_PROJECT = "proj-2"
SESSION = "sess-1"
OTHER_SESSION = "sess-2"
SOURCE = "pi"
NOW = "2026-02-03T00:00:00.000000+00:00"

CAPTURE_TABLES = ("capture_sessions", "capture_events", "capture_watermarks")

_FILLER = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
_UPPER_DIGITS = "ABCDEFGHJKLMNPQRSTUVWXYZ0123456789"
_HEX_DIGITS = "0123456789abcdef"


def open_database(path: Path) -> sqlite3.Connection:
    connection = connect(path, busy_timeout_ms=1000)
    apply_migrations(connection)
    return connection


def table_names(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {str(row[0]) for row in rows}


def index_names(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {str(row[0]) for row in rows}


def trigger_names(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'").fetchall()
    return {str(row[0]) for row in rows}


def random_token(seed: int, length: int = 24) -> str:
    rng = random.Random(seed)
    return "".join(rng.choice(_FILLER) for _ in range(length))


def token_like(seed: int = 1) -> str:
    """Build one runtime secret-looking token without a literal in source."""
    return "s" + "k" + "-" + random_token(seed, 24)


def random_from(seed: int, alphabet: str, length: int) -> str:
    """Build a deterministic random string over a restricted alphabet."""
    rng = random.Random(seed)
    return "".join(rng.choice(alphabet) for _ in range(length))


def ulid_like(seed: int = 51) -> str:
    """Build a 26-character identifier shaped like a ULID."""
    return random_token(seed, 26)


def ksuid_like(seed: int = 52) -> str:
    """Build a 27-character identifier shaped like a KSUID."""
    return random_token(seed, 27)


def hex_token(seed: int = 53, length: int = 40) -> str:
    """Build a lowercase hexadecimal run of the requested length."""
    return random_from(seed, _HEX_DIGITS, length)


def identifier_credential_samples() -> tuple[str, ...]:
    """Build runtime credential-shaped values valid in identifier alphabets."""
    return (
        "A" + "K" + "I" + "A" + random_from(61, _UPPER_DIGITS, 16),
        "s" + "k" + "-" + random_token(62, 24),
        "x" + "o" + "x" + "b" + "-" + random_token(63, 14),
        "e" + "y" + "J" + random_token(64, 12) + "." + "e" + "y" + "J" + random_token(65, 12),
    )


def key_block(seed: int = 7, newline: str = "\n", body_count: int = 2) -> str:
    """Build one runtime private-key-shaped block without literals in source."""
    begin = "-----BEGIN " + "PRIVATE KEY-----"
    end = "-----END " + "PRIVATE KEY-----"
    body = [random_token(seed + index, 48) for index in range(body_count)]
    return newline.join([begin, *body, end])


def event_data(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "tenant_id": TENANT,
        "project_id": PROJECT,
        "session_id": SESSION,
        "source": SOURCE,
        "seq": 0,
        "event_type": CaptureEventType.SESSION_STARTED,
        "occurred_at": datetime(2026, 2, 3, 12, 0, tzinfo=UTC),
        "harness": "pi",
        "actor": "developer",
    }
    base.update(overrides)
    return base


def event(**overrides: object) -> CaptureEvent:
    return CaptureEvent.parse(event_data(**overrides))


def batch(*events: CaptureEvent) -> CaptureBatch:
    return CaptureBatch.parse({"events": list(events)})


def tool_event(seq: int, tool_name: str, **overrides: object) -> CaptureEvent:
    data: dict[str, object] = {
        "seq": seq,
        "event_type": CaptureEventType.TOOL_EXECUTED,
        "tool_name": tool_name,
        "outcome": CaptureOutcome.OK,
        "duration_ms": 25,
    }
    data.update(overrides)
    return event(**data)


def file_event(seq: int, *paths: str, **overrides: object) -> CaptureEvent:
    data: dict[str, object] = {
        "seq": seq,
        "event_type": CaptureEventType.FILE_CHANGED,
        "path_refs": paths,
    }
    data.update(overrides)
    return event(**data)


def foreign_table_rows(connection: sqlite3.Connection) -> dict[str, list[tuple[object, ...]]]:
    """Snapshot every non-capture, non-migration table for read-only checks."""
    names = sorted(
        name
        for name in table_names(connection)
        if not name.startswith("capture_") and name != "schema_migrations"
    )
    return {
        name: [tuple(row) for row in connection.execute(f"SELECT * FROM {name}").fetchall()]
        for name in names
    }


def insert_session(
    connection: sqlite3.Connection,
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    session_id: str = SESSION,
    harness: str = "pi",
    first_seen_at: str = NOW,
    last_seen_at: str = NOW,
    ended_at: str | None = None,
    event_count: int = 1,
) -> None:
    connection.execute(
        """
        INSERT INTO capture_sessions (
            tenant_id, project_id, session_id, harness,
            first_seen_at, last_seen_at, ended_at, event_count
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            tenant_id,
            project_id,
            session_id,
            harness,
            first_seen_at,
            last_seen_at,
            ended_at,
            event_count,
        ),
    )


def insert_event_row(
    connection: sqlite3.Connection,
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    session_id: str = SESSION,
    source: str = SOURCE,
    seq: int = 0,
    event_type: str = "TOOL_EXECUTED",
    occurred_at: str = NOW,
    received_at: str = NOW,
    harness: str = "pi",
    actor: str = "developer",
    tool_name: str | None = "bash",
    outcome: str | None = "OK",
    duration_ms: int | None = 10,
    path_refs: str = "[]",
    counts: str = "{}",
    evidence_ref: str | None = None,
    redactions: int = 0,
) -> None:
    connection.execute(
        """
        INSERT INTO capture_events (
            tenant_id, project_id, session_id, source, seq, event_type,
            occurred_at, received_at, harness, actor, tool_name, outcome,
            duration_ms, path_refs, counts, evidence_ref, redactions
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            tenant_id,
            project_id,
            session_id,
            source,
            seq,
            event_type,
            occurred_at,
            received_at,
            harness,
            actor,
            tool_name,
            outcome,
            duration_ms,
            path_refs,
            counts,
            evidence_ref,
            redactions,
        ),
    )


def seed_capture_rows(
    connection: sqlite3.Connection,
    *,
    count: int,
    session_id: str = SESSION,
    source: str = SOURCE,
    start_seq: int = 0,
    event_type: str = "TOOL_EXECUTED",
    tool_name: str = "bash",
    watermark: bool = True,
) -> None:
    """Insert a session plus many event rows cheaply for scale tests."""
    with transaction(connection):
        insert_session(
            connection,
            session_id=session_id,
            event_count=start_seq + count,
        )
        if watermark:
            insert_watermark(
                connection,
                session_id=session_id,
                source=source,
                last_seq=start_seq + count - 1,
                last_contiguous_seq=start_seq + count - 1,
            )
        connection.executemany(
            """
            INSERT INTO capture_events (
                tenant_id, project_id, session_id, source, seq, event_type,
                occurred_at, received_at, harness, actor, tool_name, outcome,
                duration_ms, path_refs, counts, evidence_ref, redactions
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                (
                    TENANT,
                    PROJECT,
                    session_id,
                    source,
                    seq,
                    event_type,
                    NOW,
                    NOW,
                    "pi",
                    "developer",
                    tool_name,
                    "OK",
                    10,
                    "[]",
                    "{}",
                    None,
                    0,
                )
                for seq in range(start_seq, start_seq + count)
            ),
        )


def insert_watermark(
    connection: sqlite3.Connection,
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    session_id: str = SESSION,
    source: str = SOURCE,
    last_seq: int = 0,
    last_contiguous_seq: int = 0,
    updated_at: str = NOW,
) -> None:
    connection.execute(
        """
        INSERT INTO capture_watermarks (
            tenant_id, project_id, session_id, source,
            last_seq, last_contiguous_seq, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            tenant_id,
            project_id,
            session_id,
            source,
            last_seq,
            last_contiguous_seq,
            updated_at,
        ),
    )
