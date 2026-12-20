"""Scale and statement-budget tests for the capture journal (S6, S7)."""

from __future__ import annotations

from pathlib import Path

from capture_support import (
    NOW,
    PROJECT,
    SESSION,
    SOURCE,
    TENANT,
    batch,
    open_database,
    seed_capture_rows,
    tool_event,
)
from mnemora.capture import CaptureService
from mnemora.infra.sqlite.capture_events import SqliteCaptureEventRepository
from mnemora.infra.sqlite.capture_uow import SqliteCaptureUnitOfWork


def _service(connection) -> CaptureService:
    return CaptureService(unit_of_work=SqliteCaptureUnitOfWork(connection))


def test_append_batch_into_long_session_uses_bounded_statements(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        seed_capture_rows(connection, count=5000)
        service = _service(connection)
        statements: list[str] = []
        connection.set_trace_callback(statements.append)
        try:
            result = service.ingest_batch(
                batch(*(tool_event(seq, "bash", occurred_at=NOW) for seq in range(5000, 5100)))
            )
        finally:
            connection.set_trace_callback(None)

        assert (result.accepted, result.duplicate) == (100, 0)
        assert len(statements) <= 8 * 100 + 20
        normalized = [" ".join(statement.split()) for statement in statements]
        assert not any(
            statement.startswith("SELECT seq FROM capture_events") for statement in normalized
        )
        lookup = next(
            statement
            for statement in normalized
            if statement.startswith("SELECT 1 FROM capture_events")
        )
        plan = connection.execute(f"EXPLAIN QUERY PLAN {lookup}").fetchall()
        details = " | ".join(str(row["detail"]) for row in plan).lower()
        assert "search capture_events" in details
        assert "primary key" in details or "sqlite_autoindex_capture_events" in details
        assert "scan capture_events" not in details
        watermark = connection.execute(
            "SELECT last_seq, last_contiguous_seq FROM capture_watermarks "
            "WHERE tenant_id = ? AND project_id = ? AND session_id = ? AND source = ?",
            (TENANT, PROJECT, SESSION, SOURCE),
        ).fetchone()
        assert watermark is not None
        assert (int(watermark["last_seq"]), int(watermark["last_contiguous_seq"])) == (5099, 5099)
    finally:
        connection.close()


def test_snapshot_of_twenty_thousand_events_is_bounded(tmp_path: Path, monkeypatch) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        seed_capture_rows(connection, count=20_000)
        service = _service(connection)

        def fail_list_events(*args, **kwargs):
            raise AssertionError("snapshot must not materialize every event row")

        monkeypatch.setattr(SqliteCaptureEventRepository, "list_events", fail_list_events)
        statements: list[str] = []
        connection.set_trace_callback(statements.append)
        try:
            snapshot = service.get_snapshot(
                tenant_id=TENANT, project_id=PROJECT, session_id=SESSION
            )
        finally:
            connection.set_trace_callback(None)

        assert snapshot is not None
        assert snapshot.event_counts == {"TOOL_EXECUTED": 20_000}
        assert snapshot.tool_counts == {"bash": 20_000}
        assert snapshot.last_seq_by_source == {SOURCE: 19_999}
        assert snapshot.sources_total == 1
        assert snapshot.sources_truncated is False
        assert len(statements) <= 20
    finally:
        connection.close()
