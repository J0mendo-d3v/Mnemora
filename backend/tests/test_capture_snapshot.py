"""Snapshot determinism, bounds and read-only tests (S7; D4)."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from advisor_support import insert_verdict as insert_advisor_verdict
from capture_support import (
    NOW,
    OTHER_PROJECT,
    OTHER_TENANT,
    PROJECT,
    SESSION,
    TENANT,
    batch,
    event,
    file_event,
    foreign_table_rows,
    insert_event_row,
    open_database,
    tool_event,
)
from mnemora.capture import (
    MAX_MODIFIED_FILES,
    MAX_TOP_TOOL_COUNTS,
    SNAPSHOT_ALGORITHM_VERSION,
    CaptureEventType,
    CaptureService,
    CaptureSnapshot,
    CaptureValidationError,
    build_snapshot,
)
from mnemora.capture.snapshot import SnapshotProjection
from mnemora.infra.sqlite.capture_uow import SqliteCaptureUnitOfWork
from mnemora.infra.sqlite.connection import transaction


def _service(connection) -> CaptureService:
    return CaptureService(unit_of_work=SqliteCaptureUnitOfWork(connection))


def _at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 2, 3, hour, minute, tzinfo=UTC)


def _projection() -> SnapshotProjection:
    return SnapshotProjection(
        event_counts={"TOOL_EXECUTED": 3},
        tool_counts={"bash": 1, "read": 1},
        tool_failure_counts={},
        modified_files=("a.py", "b.py"),
        modified_files_total=2,
        compaction_count=0,
        started_at=_at(9),
        ended_at=_at(11),
    )


def test_build_snapshot_is_deterministic_for_equivalent_projections() -> None:
    kwargs = {
        "tenant_id": TENANT,
        "project_id": PROJECT,
        "session_id": SESSION,
        "watermarks": {"pi": 3},
        "pending_verdicts": 2,
    }

    forward = build_snapshot(projection=_projection(), **kwargs)
    reordered_projection = SnapshotProjection(
        event_counts={"TOOL_EXECUTED": 3},
        tool_counts={"read": 1, "bash": 1},
        tool_failure_counts={},
        modified_files=("b.py", "a.py"),
        modified_files_total=2,
        compaction_count=0,
        started_at=_at(9),
        ended_at=_at(11),
    )
    reordered = build_snapshot(projection=reordered_projection, **kwargs)

    assert forward.snapshot_hash == reordered.snapshot_hash
    assert forward == reordered
    assert forward.algorithm_version == SNAPSHOT_ALGORITHM_VERSION
    assert len(forward.snapshot_hash) == 64
    payload = forward.model_dump(mode="json", exclude={"snapshot_hash"})
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert forward.snapshot_hash == hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def test_snapshot_hash_is_independent_of_insertion_order(tmp_path: Path) -> None:
    events = [
        event(seq=0, occurred_at=_at(9)),
        tool_event(1, "bash", occurred_at=_at(9, 30)),
        file_event(2, "src/a.py", occurred_at=_at(10)),
        event(
            seq=3,
            event_type=CaptureEventType.SESSION_COMPACTED,
            occurred_at=_at(10, 15),
        ),
        event(
            seq=4,
            event_type=CaptureEventType.SESSION_ENDED,
            occurred_at=_at(11),
        ),
    ]
    first = open_database(tmp_path / "first.sqlite")
    second = open_database(tmp_path / "second.sqlite")
    try:
        service_first = _service(first)
        service_second = _service(second)
        for item in events:
            service_first.ingest_batch(batch(item))
        for item in (events[3], events[0], events[4], events[2], events[1]):
            service_second.ingest_batch(batch(item))

        snapshot_first = service_first.get_snapshot(
            tenant_id=TENANT, project_id=PROJECT, session_id=SESSION
        )
        snapshot_second = service_second.get_snapshot(
            tenant_id=TENANT, project_id=PROJECT, session_id=SESSION
        )

        assert snapshot_first is not None
        assert snapshot_second is not None
        assert snapshot_first == snapshot_second
        assert snapshot_first.snapshot_hash == snapshot_second.snapshot_hash
    finally:
        first.close()
        second.close()


def test_snapshot_aggregates_counts_tools_files_compactions_and_watermarks(
    tmp_path: Path,
) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        service = _service(connection)
        service.ingest_batch(
            batch(
                event(seq=0, occurred_at=_at(9)),
                tool_event(1, "bash", occurred_at=_at(9, 10)),
                tool_event(2, "bash", occurred_at=_at(9, 20)),
                tool_event(3, "read", occurred_at=_at(9, 30)),
                tool_event(
                    4,
                    "bash",
                    event_type=CaptureEventType.TOOL_FAILED,
                    outcome="ERROR",
                    occurred_at=_at(9, 40),
                ),
                file_event(5, "b.py", "a.py", occurred_at=_at(9, 50)),
                file_event(6, "c.py", "b.py", occurred_at=_at(10)),
                event(
                    seq=7,
                    event_type=CaptureEventType.SESSION_COMPACTED,
                    occurred_at=_at(10, 30),
                ),
                event(
                    seq=8,
                    event_type=CaptureEventType.SESSION_ENDED,
                    occurred_at=_at(11),
                ),
            )
        )
        service.ingest_batch(batch(tool_event(0, "grep", source="shell", occurred_at=_at(10, 10))))

        snapshot = service.get_snapshot(tenant_id=TENANT, project_id=PROJECT, session_id=SESSION)

        assert snapshot is not None
        assert snapshot.algorithm_version == 1
        assert snapshot.session_id == SESSION
        assert snapshot.started_at == _at(9)
        assert snapshot.ended_at == _at(11)
        assert snapshot.event_counts == {
            "FILE_CHANGED": 2,
            "SESSION_COMPACTED": 1,
            "SESSION_ENDED": 1,
            "SESSION_STARTED": 1,
            "TOOL_EXECUTED": 4,
            "TOOL_FAILED": 1,
        }
        assert snapshot.tool_counts == {"bash": 2, "grep": 1, "read": 1}
        assert snapshot.tool_failure_counts == {"bash": 1}
        assert snapshot.modified_files == ("a.py", "b.py", "c.py")
        assert snapshot.modified_files_total == 3
        assert snapshot.compaction_count == 1
        assert snapshot.last_seq_by_source == {"pi": 8, "shell": 0}
        assert snapshot.sources_total == 2
        assert snapshot.sources_truncated is False
        assert snapshot.pending_verdicts == 0
    finally:
        connection.close()


def test_snapshot_bounds_top_tools_and_modified_files(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        service = _service(connection)
        seq = 0
        events = []
        for _ in range(3):
            events.append(tool_event(seq, "t00", occurred_at=_at(9)))
            seq += 1
        for index in range(1, 12):
            events.append(tool_event(seq, f"t{index:02d}", occurred_at=_at(9)))
            seq += 1
        for _ in range(3):
            events.append(
                tool_event(
                    seq,
                    "u11",
                    event_type=CaptureEventType.TOOL_FAILED,
                    outcome="ERROR",
                    occurred_at=_at(9),
                )
            )
            seq += 1
        for index in range(0, 11):
            events.append(
                tool_event(
                    seq,
                    f"u{index:02d}",
                    event_type=CaptureEventType.TOOL_FAILED,
                    outcome="ERROR",
                    occurred_at=_at(9),
                )
            )
            seq += 1
        all_paths = [f"dir/f{index:02d}.txt" for index in range(60)]
        for chunk in range(3):
            paths = tuple(all_paths[chunk * 20 : (chunk + 1) * 20])
            events.append(file_event(seq, *paths, occurred_at=_at(10)))
            seq += 1
        service.ingest_batch(batch(*events))

        snapshot = service.get_snapshot(tenant_id=TENANT, project_id=PROJECT, session_id=SESSION)

        assert snapshot is not None
        assert len(snapshot.tool_counts) == MAX_TOP_TOOL_COUNTS
        assert snapshot.tool_counts["t00"] == 3
        assert set(snapshot.tool_counts) == {"t00", *[f"t{i:02d}" for i in range(1, 10)]}
        assert len(snapshot.tool_failure_counts) == MAX_TOP_TOOL_COUNTS
        assert snapshot.tool_failure_counts["u11"] == 3
        assert len(snapshot.modified_files) == MAX_MODIFIED_FILES
        assert snapshot.modified_files == tuple(sorted(all_paths)[:MAX_MODIFIED_FILES])
        assert snapshot.modified_files_total == 60
    finally:
        connection.close()


def test_snapshot_counts_pending_advisor_verdicts_read_only_scoped(
    tmp_path: Path,
) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        insert_advisor_verdict(connection, "verdict-a")
        insert_advisor_verdict(connection, "verdict-b")
        insert_advisor_verdict(connection, "verdict-c")
        connection.execute("UPDATE advisor_verdicts SET status = 'ACCEPTED' WHERE id = 'verdict-c'")
        insert_advisor_verdict(connection, "verdict-other-project", project_id=OTHER_PROJECT)
        insert_advisor_verdict(connection, "verdict-other-tenant", tenant_id=OTHER_TENANT)
        service = _service(connection)
        service.ingest_batch(batch(event(seq=0)))
        service.ingest_batch(batch(event(project_id=OTHER_PROJECT, seq=0, session_id="sess-2")))

        snapshot = service.get_snapshot(tenant_id=TENANT, project_id=PROJECT, session_id=SESSION)
        other_snapshot = service.get_snapshot(
            tenant_id=TENANT, project_id=OTHER_PROJECT, session_id="sess-2"
        )
        missing_snapshot = service.get_snapshot(
            tenant_id=OTHER_TENANT, project_id=PROJECT, session_id=SESSION
        )

        assert snapshot is not None
        assert snapshot.pending_verdicts == 2
        assert other_snapshot is not None
        assert other_snapshot.pending_verdicts == 1
        assert missing_snapshot is None
        assert connection.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0] == 0
    finally:
        connection.close()


def test_capture_and_snapshot_never_modify_memory_embedding_code_or_advisor_tables(
    tmp_path: Path,
) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        connection.execute(
            """
            INSERT INTO memory_items (
                id, tenant_id, project_id, memory_type, state, confidence, content_hash,
                current_version_id, created_at, updated_at
            ) VALUES ('memory-1', 'default', 'proj-1', 'PROJECT_MEMORY', 'ACTIVE',
                      'MEDIUM', 'hash-1', NULL, ?, ?)
            """,
            (NOW, NOW),
        )
        connection.execute(
            """
            INSERT INTO audit_events (
                id, tenant_id, project_id, actor, action, subject_type, subject_id,
                event_type, payload, created_at
            ) VALUES ('evt-1', 'default', 'proj-1', 'local-user', 'advisor.evaluate',
                      'verdict', 'verdict-1', 'advisor.evaluate', '{}', ?)
            """,
            (NOW,),
        )
        insert_advisor_verdict(connection, "verdict-1")
        before = foreign_table_rows(connection)
        assert before["memory_items"]
        assert before["audit_events"]
        assert before["advisor_verdicts"]
        capture_before = {
            table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("capture_sessions", "capture_events", "capture_watermarks")
        }

        service = _service(connection)
        service.ingest_batch(batch(event(seq=0), tool_event(1, "bash")))
        snapshot = service.get_snapshot(tenant_id=TENANT, project_id=PROJECT, session_id=SESSION)
        sessions = service.list_sessions(tenant_id=TENANT, project_id=PROJECT)

        assert snapshot is not None
        assert snapshot.pending_verdicts == 1
        assert len(sessions) == 1
        assert foreign_table_rows(connection) == before
        capture_after = {
            table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("capture_sessions", "capture_events", "capture_watermarks")
        }
        assert capture_after["capture_events"] == 2
        assert capture_after["capture_sessions"] > capture_before["capture_sessions"]
    finally:
        connection.close()


def test_snapshot_model_rejects_free_text_fields() -> None:
    with pytest.raises(CaptureValidationError, match="snapshot_hash"):
        CaptureSnapshot.parse(_snapshot_payload(snapshot_hash="not-a-hash"))
    with pytest.raises(CaptureValidationError, match="Extra inputs"):
        CaptureSnapshot.parse({**_snapshot_payload(), "content": "free text"})


def _snapshot_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "tenant_id": TENANT,
        "project_id": PROJECT,
        "session_id": SESSION,
    }
    payload.update(overrides)
    return payload


def test_snapshot_caps_sources_with_total_and_truncation_flag(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        service = _service(connection)
        events = [
            event(seq=index, source=f"s{index:02d}", occurred_at=_at(9)) for index in range(25)
        ]
        service.ingest_batch(batch(*events))

        snapshot = service.get_snapshot(tenant_id=TENANT, project_id=PROJECT, session_id=SESSION)

        assert snapshot is not None
        assert snapshot.sources_total == 25
        assert snapshot.sources_truncated is True
        assert len(snapshot.last_seq_by_source) == 20
        expected = {f"s{index:02d}": index for index in range(5, 25)}
        assert snapshot.last_seq_by_source == expected
    finally:
        connection.close()


def test_snapshot_is_consistent_when_a_writer_commits_between_reads(
    tmp_path: Path,
) -> None:
    reader = open_database(tmp_path / "db.sqlite")
    writer = open_database(tmp_path / "db.sqlite")
    canonical = "2026-02-03T12:00:00.000000+00:00"
    try:
        _service(reader).ingest_batch(batch(event(seq=0)))
        fired = False

        def trace(statement: str) -> None:
            nonlocal fired
            if fired or "GROUP BY event_type" not in statement:
                return
            fired = True
            with transaction(writer):
                for seq in range(1, 6):
                    insert_event_row(
                        writer,
                        seq=seq,
                        event_type="TOOL_EXECUTED",
                        tool_name="bash",
                        occurred_at=canonical,
                        received_at=canonical,
                    )
                writer.execute(
                    "UPDATE capture_sessions SET event_count = 6, last_seen_at = ? "
                    "WHERE session_id = ?",
                    (canonical, SESSION),
                )
                writer.execute(
                    "UPDATE capture_watermarks SET last_seq = 5, last_contiguous_seq = 5, "
                    "updated_at = ? WHERE session_id = ?",
                    (canonical, SESSION),
                )

        reader.set_trace_callback(trace)
        try:
            snapshot = _service(reader).get_snapshot(
                tenant_id=TENANT, project_id=PROJECT, session_id=SESSION
            )
        finally:
            reader.set_trace_callback(None)

        assert fired is True
        assert snapshot is not None
        assert snapshot.event_counts == {"SESSION_STARTED": 1}
        assert snapshot.tool_counts == {}
        assert snapshot.last_seq_by_source == {"pi": 0}

        after = _service(reader).get_snapshot(
            tenant_id=TENANT, project_id=PROJECT, session_id=SESSION
        )
        assert after is not None
        assert after.event_counts == {"SESSION_STARTED": 1, "TOOL_EXECUTED": 5}
        assert after.tool_counts == {"bash": 5}
        assert after.last_seq_by_source == {"pi": 5}
    finally:
        reader.close()
        writer.close()
