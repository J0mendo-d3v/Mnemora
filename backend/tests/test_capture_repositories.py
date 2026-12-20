"""Persistence and service tests for the capture journal (S6, S7; D3, D4)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from capture_support import (
    OTHER_PROJECT,
    OTHER_SESSION,
    OTHER_TENANT,
    PROJECT,
    SESSION,
    SOURCE,
    TENANT,
    batch,
    event,
    key_block,
    open_database,
    token_like,
    tool_event,
)
from mnemora.capture import (
    REDACTION_MARKER,
    CaptureBatch,
    CaptureEvent,
    CaptureEventType,
    CaptureLimitError,
    CaptureService,
    CaptureValidationError,
)
from mnemora.infra.sqlite.capture_uow import SqliteCaptureUnitOfWork


def _service(connection) -> CaptureService:
    return CaptureService(unit_of_work=SqliteCaptureUnitOfWork(connection))


def test_service_ingest_persists_session_event_watermark_and_redactions(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        service = _service(connection)
        secret = token_like(seed=31)
        block = key_block(seed=32)
        result = service.ingest_batch(
            batch(
                tool_event(
                    0,
                    "read",
                    event_type=CaptureEventType.FILE_CHANGED,
                    path_refs=(f"src/{secret}.py",),
                    evidence_ref=f"log {block} end",
                )
            )
        )

        assert result.accepted == 1
        assert result.duplicate == 0
        assert result.redactions == 2
        assert result.gaps == ()
        assert result.out_of_order == ()

        session_row = connection.execute(
            "SELECT harness, first_seen_at, last_seen_at, ended_at, event_count "
            "FROM capture_sessions WHERE session_id = ?",
            (SESSION,),
        ).fetchone()
        assert session_row is not None
        assert str(session_row["harness"]) == "pi"
        assert str(session_row["first_seen_at"]) == "2026-02-03T12:00:00.000000+00:00"
        assert str(session_row["last_seen_at"]) == "2026-02-03T12:00:00.000000+00:00"
        assert session_row["ended_at"] is None
        assert int(session_row["event_count"]) == 1

        event_row = connection.execute(
            "SELECT * FROM capture_events WHERE session_id = ? AND source = ? AND seq = 0",
            (SESSION, SOURCE),
        ).fetchone()
        assert event_row is not None
        assert str(event_row["event_type"]) == "FILE_CHANGED"
        assert str(event_row["occurred_at"]) == "2026-02-03T12:00:00.000000+00:00"
        assert len(str(event_row["received_at"])) == 32
        assert datetime.fromisoformat(str(event_row["received_at"])).tzinfo is not None
        assert str(event_row["tool_name"]) == "read"
        assert str(event_row["outcome"]) == "OK"
        assert int(event_row["duration_ms"]) == 25
        assert json.loads(str(event_row["path_refs"])) == [f"src/{REDACTION_MARKER}.py"]
        assert json.loads(str(event_row["counts"])) == {}
        assert str(event_row["evidence_ref"]) == f"log {REDACTION_MARKER} end"
        assert int(event_row["redactions"]) == 2
        assert secret not in json.dumps(tuple(event_row))

        watermark = connection.execute(
            "SELECT last_seq, last_contiguous_seq, updated_at FROM capture_watermarks "
            "WHERE session_id = ? AND source = ?",
            (SESSION, SOURCE),
        ).fetchone()
        assert watermark is not None
        assert int(watermark["last_seq"]) == 0
        assert int(watermark["last_contiguous_seq"]) == 0
        assert len(str(watermark["updated_at"])) == 32
        assert connection.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0] == 0
    finally:
        connection.close()


def test_resending_the_same_batch_is_idempotent(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        service = _service(connection)
        first = service.ingest_batch(batch(event(seq=0), tool_event(1, "bash")))
        snapshot_before = connection.execute(
            "SELECT harness, first_seen_at, last_seen_at, event_count FROM capture_sessions"
        ).fetchall()

        second = service.ingest_batch(batch(event(seq=0), tool_event(1, "bash")))
        third = service.ingest_batch(
            batch(event(seq=0), tool_event(1, "bash"), tool_event(1, "bash"))
        )

        assert (first.accepted, first.duplicate) == (2, 0)
        assert (second.accepted, second.duplicate) == (0, 2)
        assert (third.accepted, third.duplicate) == (0, 3)
        assert connection.execute("SELECT COUNT(*) FROM capture_events").fetchone()[0] == 2
        assert [
            tuple(row)
            for row in connection.execute(
                "SELECT harness, first_seen_at, last_seen_at, event_count FROM capture_sessions"
            )
        ] == [tuple(row) for row in snapshot_before]
        watermark = connection.execute(
            "SELECT last_seq, last_contiguous_seq FROM capture_watermarks "
            "WHERE session_id = ? AND source = ?",
            (SESSION, SOURCE),
        ).fetchone()
        assert watermark is not None
        assert (int(watermark["last_seq"]), int(watermark["last_contiguous_seq"])) == (1, 1)
    finally:
        connection.close()


def test_gap_is_accepted_and_reported_with_watermarks(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        service = _service(connection)
        gap_result = service.ingest_batch(batch(event(seq=2)))

        assert gap_result.accepted == 1
        assert gap_result.duplicate == 0
        assert len(gap_result.gaps) == 1
        report = gap_result.gaps[0]
        assert (report.source, report.seq, report.last_seq_before) == (SOURCE, 2, -1)
        assert report.last_contiguous_seq == -1
        uow = SqliteCaptureUnitOfWork(connection)
        with uow.read() as repos:
            stored = repos.events.list_watermarks(
                tenant_id=TENANT, project_id=PROJECT, session_id=SESSION
            )
        assert len(stored) == 1
        assert stored[0].source == SOURCE
        assert stored[0].last_seq == 2
        assert stored[0].last_contiguous_seq == -1
        assert stored[0].updated_at.tzinfo is UTC

        fill = service.ingest_batch(batch(event(seq=0), event(seq=1)))
        assert fill.accepted == 2
        assert fill.gaps == ()
        assert [item.seq for item in fill.out_of_order] == [0, 1]
        with uow.read() as repos:
            filled = repos.events.list_watermarks(
                tenant_id=TENANT, project_id=PROJECT, session_id=SESSION
            )
        assert (filled[0].last_seq, filled[0].last_contiguous_seq) == (2, 2)
    finally:
        connection.close()


def test_out_of_order_seq_is_accepted_and_reported(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        service = _service(connection)
        result = service.ingest_batch(batch(event(seq=1), event(seq=0, source="shell")))

        assert result.accepted == 2
        assert [(item.source, item.seq) for item in result.gaps] == [(SOURCE, 1)]
        assert result.out_of_order == ()

        same_source = service.ingest_batch(batch(event(seq=0)))
        assert same_source.accepted == 1
        assert same_source.gaps == ()
        assert [
            (item.source, item.seq, item.last_seq_before) for item in same_source.out_of_order
        ] == [(SOURCE, 0, 1)]

        with SqliteCaptureUnitOfWork(connection).read() as repos:
            watermarks = repos.events.list_watermarks(
                tenant_id=TENANT, project_id=PROJECT, session_id=SESSION
            )
        by_source = {item.source: item for item in watermarks}
        assert (by_source[SOURCE].last_seq, by_source[SOURCE].last_contiguous_seq) == (1, 1)
        assert (by_source["shell"].last_seq, by_source["shell"].last_contiguous_seq) == (0, 0)
    finally:
        connection.close()


def test_failed_batch_rolls_back_completely(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        service = _service(connection)
        good = event(seq=0)
        bad = CaptureEvent.model_construct(**{**good.model_dump(), "seq": -1})
        broken = CaptureBatch.model_construct(events=(good, bad))

        with pytest.raises(CaptureValidationError):
            service.ingest_batch(broken)

        assert connection.execute("SELECT COUNT(*) FROM capture_events").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM capture_sessions").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM capture_watermarks").fetchone()[0] == 0

        recovered = service.ingest_batch(batch(event(seq=0)))
        assert recovered.accepted == 1
        assert connection.execute("SELECT COUNT(*) FROM capture_events").fetchone()[0] == 1
    finally:
        connection.close()


def test_tenant_and_project_isolation_is_enforced(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        service = _service(connection)
        for project, tenant in (
            (PROJECT, TENANT),
            (OTHER_PROJECT, TENANT),
            (PROJECT, OTHER_TENANT),
        ):
            result = service.ingest_batch(batch(event(project_id=project, tenant_id=tenant, seq=0)))
            assert result.accepted == 1

        with SqliteCaptureUnitOfWork(connection).read() as repos:
            scoped = repos.events.list_events(
                tenant_id=TENANT, project_id=PROJECT, session_id=SESSION
            )
            sessions = repos.events.list_sessions(
                tenant_id=TENANT, project_id=PROJECT, limit=10, offset=0
            )
        assert len(scoped) == 1
        assert scoped[0].event.tenant_id == TENANT
        assert scoped[0].event.project_id == PROJECT
        assert len(sessions) == 1
        assert sessions[0].project_id == PROJECT
        assert sessions[0].tenant_id == TENANT
        assert connection.execute("SELECT COUNT(*) FROM capture_events").fetchone()[0] == 3
    finally:
        connection.close()


def test_list_sessions_orders_by_recent_activity_and_paginates(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        service = _service(connection)
        service.ingest_batch(
            batch(
                event(
                    session_id="sess-a",
                    seq=0,
                    occurred_at=datetime(2026, 2, 3, 10, 0, tzinfo=UTC),
                )
            )
        )
        service.ingest_batch(
            batch(
                event(
                    session_id="sess-b",
                    seq=0,
                    occurred_at=datetime(2026, 2, 3, 9, 0, tzinfo=UTC),
                ),
                event(
                    session_id="sess-b",
                    seq=1,
                    event_type=CaptureEventType.SESSION_ENDED,
                    occurred_at=datetime(2026, 2, 3, 11, 0, tzinfo=UTC),
                ),
            )
        )

        first_page = service.list_sessions(tenant_id=TENANT, project_id=PROJECT, limit=1)
        second_page = service.list_sessions(tenant_id=TENANT, project_id=PROJECT, limit=1, offset=1)

        assert [item.session_id for item in first_page] == ["sess-b"]
        assert [item.session_id for item in second_page] == ["sess-a"]
        ended = first_page[0]
        assert ended.event_count == 2
        assert ended.ended_at == datetime(2026, 2, 3, 11, 0, tzinfo=UTC)
        assert ended.first_seen_at == datetime(2026, 2, 3, 9, 0, tzinfo=UTC)
        assert ended.last_seen_at == datetime(2026, 2, 3, 11, 0, tzinfo=UTC)
        assert second_page[0].ended_at is None
    finally:
        connection.close()


def test_list_sessions_and_snapshot_validate_paging_and_scope(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        service = _service(connection)
        with pytest.raises(CaptureValidationError, match="limit"):
            service.list_sessions(tenant_id=TENANT, project_id=PROJECT, limit=0)
        with pytest.raises(CaptureLimitError, match="limit"):
            service.list_sessions(tenant_id=TENANT, project_id=PROJECT, limit=101)
        with pytest.raises(CaptureValidationError, match="offset"):
            service.list_sessions(tenant_id=TENANT, project_id=PROJECT, offset=-1)
        with pytest.raises(CaptureValidationError, match="offset"):
            service.list_sessions(tenant_id=TENANT, project_id=PROJECT, offset=10_001)
        with pytest.raises(CaptureValidationError, match="tenant_id"):
            service.list_sessions(tenant_id="", project_id=PROJECT)
        with pytest.raises(CaptureValidationError, match="session_id"):
            service.get_snapshot(tenant_id=TENANT, project_id=PROJECT, session_id="")
        assert (
            service.get_snapshot(tenant_id=TENANT, project_id=PROJECT, session_id=OTHER_SESSION)
            is None
        )
    finally:
        connection.close()


def test_duplicate_resend_does_not_recount_redactions(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        service = _service(connection)
        sample = token_like(seed=41)
        payload = batch(event(seq=0, evidence_ref=f"ref {sample}"))

        first = service.ingest_batch(payload)
        second = service.ingest_batch(payload)

        assert (first.accepted, first.duplicate, first.redactions) == (1, 0, 1)
        assert (second.accepted, second.duplicate, second.redactions) == (0, 1, 0)
        row = connection.execute("SELECT redactions FROM capture_events").fetchone()
        assert row is not None
        assert int(row["redactions"]) == 1
    finally:
        connection.close()


def _watermark_pair(connection) -> tuple[int, int]:
    row = connection.execute(
        "SELECT last_seq, last_contiguous_seq FROM capture_watermarks "
        "WHERE tenant_id = ? AND project_id = ? AND session_id = ? AND source = ?",
        (TENANT, PROJECT, SESSION, SOURCE),
    ).fetchone()
    assert row is not None
    return (int(row["last_seq"]), int(row["last_contiguous_seq"]))


def test_gap_fill_extends_prefix_across_stored_later_events(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        service = _service(connection)
        service.ingest_batch(batch(event(seq=2), event(seq=3), event(seq=4)))
        assert _watermark_pair(connection) == (4, -1)

        service.ingest_batch(batch(event(seq=0)))
        assert _watermark_pair(connection) == (4, 0)
        fill = service.ingest_batch(batch(event(seq=1)))

        assert fill.accepted == 1
        assert fill.gaps == ()
        assert [item.seq for item in fill.out_of_order] == [1]
        assert _watermark_pair(connection) == (4, 4)
    finally:
        connection.close()


def test_out_of_order_and_duplicates_keep_prefix_consistent(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        service = _service(connection)
        mixed = service.ingest_batch(batch(event(seq=2), event(seq=0)))
        assert mixed.accepted == 2
        assert [item.seq for item in mixed.out_of_order] == [0]
        assert _watermark_pair(connection) == (2, 0)

        gap_fill = service.ingest_batch(batch(event(seq=1), event(seq=1)))
        assert (gap_fill.accepted, gap_fill.duplicate) == (1, 1)
        assert _watermark_pair(connection) == (2, 2)

        resend = service.ingest_batch(batch(event(seq=0), event(seq=1), event(seq=2)))
        assert (resend.accepted, resend.duplicate) == (0, 3)
        assert _watermark_pair(connection) == (2, 2)
        assert connection.execute("SELECT COUNT(*) FROM capture_events").fetchone()[0] == 3
    finally:
        connection.close()
