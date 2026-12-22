"""HTTP tests for the Phase 5 capture journal endpoints (S6, S7; D3, D4)."""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from advisor_api_support import evaluate_payload
from capture_api_support import (
    PROJECT,
    SESSION,
    capture_counts,
    event_payload,
    events_body,
    forced_write_lock,
    post_events,
    row_count,
    scalar,
    table_snapshot,
)
from capture_support import key_block, token_like
from memory_api_support import payload as memory_payload
from mnemora.api import create_app
from mnemora.capture import MAX_BATCH_BYTES
from mnemora.capture.errors import CaptureLimitError, CaptureValidationError
from mnemora.capture.service import CaptureService
from mnemora.config.settings import Settings


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def test_post_capture_events_accepts_batch_and_reports_watermarks(
    client: TestClient, tmp_settings: Settings
) -> None:
    response = post_events(
        client,
        event_payload(seq=0, source="pi"),
        event_payload(seq=0, source="shell"),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["accepted"] == 2
    assert body["duplicates"] == 0
    assert body["redactions"] == 0
    assert body["gaps"] == []
    assert body["out_of_order"] == []
    watermarks = {item["source"]: item for item in body["watermarks"]}
    assert set(watermarks) == {"pi", "shell"}
    for item in watermarks.values():
        assert item["session_id"] == SESSION
        assert item["last_seq"] == 0
        assert item["last_contiguous_seq"] == 0
    assert capture_counts(tmp_settings) == {
        "capture_sessions": 1,
        "capture_events": 2,
        "capture_watermarks": 2,
    }
    assert (
        scalar(
            tmp_settings,
            "SELECT event_count FROM capture_sessions WHERE session_id = ?",
            (SESSION,),
        )
        == 2
    )


def test_post_capture_events_duplicate_resend_is_idempotent(
    client: TestClient, tmp_settings: Settings
) -> None:
    events = (event_payload(seq=0), event_payload(seq=1))
    first = post_events(client, *events)
    assert first.status_code == 200, first.text
    assert first.json()["accepted"] == 2
    before = capture_counts(tmp_settings)

    second = post_events(client, *events)

    assert second.status_code == 200, second.text
    body = second.json()
    assert body["accepted"] == 0
    assert body["duplicates"] == 2
    assert body["redactions"] == 0
    assert body["gaps"] == []
    assert body["out_of_order"] == []
    assert capture_counts(tmp_settings) == before
    assert row_count(tmp_settings, "capture_events") == 2


def test_post_capture_events_reports_gap_and_out_of_order(
    client: TestClient,
) -> None:
    gap = post_events(client, event_payload(seq=5))
    assert gap.status_code == 200, gap.text
    gap_body = gap.json()
    assert gap_body["gaps"]
    assert gap_body["out_of_order"] == []
    report = gap_body["gaps"][0]
    assert report["seq"] == 5
    assert report["last_seq_before"] == -1
    assert report["last_contiguous_seq"] == -1
    assert gap_body["watermarks"][0]["last_seq"] == 5
    assert gap_body["watermarks"][0]["last_contiguous_seq"] == -1

    late = post_events(client, event_payload(seq=3))
    assert late.status_code == 200, late.text
    late_body = late.json()
    assert late_body["gaps"] == []
    assert late_body["out_of_order"]
    report = late_body["out_of_order"][0]
    assert report["seq"] == 3
    assert report["last_seq_before"] == 5
    assert report["last_contiguous_seq"] == -1
    assert late_body["watermarks"][0]["last_seq"] == 5
    assert late_body["watermarks"][0]["last_contiguous_seq"] == -1
    assert row_count(client.app.state.settings, "capture_events") == 2


def test_post_capture_events_redacts_counts_without_echoing_values(
    client: TestClient, tmp_settings: Settings
) -> None:
    sample = token_like(seed=71)
    block = key_block(seed=72)
    response = post_events(
        client,
        event_payload(
            seq=0,
            path_refs=[f"src/{sample}.py"],
            evidence_ref=f"ref {block} end",
        ),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["redactions"] >= 2
    assert sample not in response.text
    assert "PRIVATE KEY" not in response.text
    assert body["watermarks"][0]["last_seq"] == 0
    stored_paths = scalar(
        tmp_settings,
        "SELECT path_refs FROM capture_events WHERE seq = 0",
    )
    stored_redactions = scalar(
        tmp_settings,
        "SELECT redactions FROM capture_events WHERE seq = 0",
    )
    assert isinstance(stored_paths, str)
    assert "[REDACTED]" in stored_paths
    assert sample not in stored_paths
    assert stored_redactions == body["redactions"]


def test_post_capture_events_validation_rejects_with_sanitized_field_messages(
    client: TestClient, tmp_settings: Settings
) -> None:
    too_many = post_events(client, *[event_payload(seq=index) for index in range(101)])
    assert too_many.status_code == 422
    assert "events" in too_many.json()["detail"]

    marker = "oversized" + "z" * 32
    heavy_paths = [f"{marker}/{index:02d}/" + "a" * 380 for index in range(12)]
    oversized = post_events(client, event_payload(seq=0, path_refs=heavy_paths))
    assert oversized.status_code == 422
    oversized_detail = oversized.json()["detail"]
    assert "event" in oversized_detail.lower()
    assert marker not in oversized.text

    extra_marker = "extra text marker"
    unknown = post_events(client, event_payload(seq=0, content=extra_marker))
    assert unknown.status_code == 422
    assert "content" in unknown.json()["detail"]
    assert extra_marker not in unknown.text

    absolute = post_events(client, event_payload(seq=0, path_refs=["/etc/passwd"]))
    assert absolute.status_code == 422
    assert "path_ref" in absolute.json()["detail"]
    assert "/etc/passwd" not in absolute.text

    escape = post_events(client, event_payload(seq=0, path_refs=["src/../escape.py"]))
    assert escape.status_code == 422
    assert "path_ref" in escape.json()["detail"]
    assert "escape.py" not in escape.text

    naive = post_events(client, event_payload(seq=0, occurred_at="2026-02-03T12:00:00"))
    assert naive.status_code == 422
    assert "occurred_at" in naive.json()["detail"]
    assert capture_counts(tmp_settings) == {
        "capture_sessions": 0,
        "capture_events": 0,
        "capture_watermarks": 0,
    }


def test_post_capture_events_rejects_oversized_body_with_413(
    client: TestClient, tmp_settings: Settings
) -> None:
    events = [
        event_payload(
            seq=index,
            path_refs=[f"{index:02d}/{part}/" + "a" * 395 for part in range(7)],
        )
        for index in range(100)
    ]
    raw = json.dumps(events_body(*events)).encode("utf-8")
    assert len(raw) > MAX_BATCH_BYTES

    response = client.post(
        "/v1/capture/events",
        content=raw,
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413, response.text
    assert response.json() == {"detail": "request body too large"}

    streamed = client.post(
        "/v1/capture/events",
        content=iter([raw]),
        headers={"Content-Type": "application/json"},
    )
    assert streamed.status_code == 413, streamed.text
    assert streamed.json() == {"detail": "request body too large"}
    assert capture_counts(tmp_settings) == {
        "capture_sessions": 0,
        "capture_events": 0,
        "capture_watermarks": 0,
    }


def test_get_capture_sessions_lists_project_sessions_and_validates_paging(
    client: TestClient,
) -> None:
    first = post_events(
        client,
        event_payload(
            session_id="sess-a",
            seq=0,
            occurred_at="2026-02-03T12:00:00+00:00",
        ),
    )
    assert first.status_code == 200, first.text
    second = post_events(
        client,
        event_payload(
            session_id="sess-b",
            seq=0,
            occurred_at="2026-02-03T13:00:00+00:00",
        ),
    )
    assert second.status_code == 200, second.text

    listed = client.get("/v1/capture/sessions", params={"project_id": PROJECT})
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["project_id"] == PROJECT
    assert body["limit"] == 20
    assert body["offset"] == 0
    assert [item["session_id"] for item in body["results"]] == ["sess-b", "sess-a"]
    assert body["results"][0]["event_count"] == 1
    assert body["results"][1]["ended_at"] is None

    page = client.get(
        "/v1/capture/sessions",
        params={"project_id": PROJECT, "limit": 1, "offset": 1},
    )
    assert page.status_code == 200, page.text
    assert [item["session_id"] for item in page.json()["results"]] == ["sess-a"]

    for params in (
        {"project_id": PROJECT, "limit": 0},
        {"project_id": PROJECT, "limit": 101},
        {"project_id": PROJECT, "offset": -1},
        {"project_id": PROJECT, "offset": 10001},
        {},
    ):
        invalid = client.get("/v1/capture/sessions", params=params)
        assert invalid.status_code == 422, (params, invalid.text)


def test_get_capture_snapshot_returns_deterministic_compact_document(
    client: TestClient,
) -> None:
    events = (
        event_payload(seq=0, occurred_at="2026-02-03T12:00:00+00:00"),
        event_payload(
            seq=1,
            event_type="TOOL_EXECUTED",
            outcome="OK",
            duration_ms=25,
            tool_name="bash",
            occurred_at="2026-02-03T12:01:00+00:00",
        ),
        event_payload(
            seq=2,
            event_type="FILE_CHANGED",
            path_refs=["b.py", "a.py"],
            occurred_at="2026-02-03T12:02:00+00:00",
        ),
        event_payload(
            seq=3,
            event_type="SESSION_COMPACTED",
            occurred_at="2026-02-03T12:03:00+00:00",
        ),
        event_payload(
            seq=4,
            event_type="SESSION_ENDED",
            occurred_at="2026-02-03T12:04:00+00:00",
        ),
    )
    posted = post_events(client, *events)
    assert posted.status_code == 200, posted.text

    first = client.get(
        f"/v1/capture/sessions/{SESSION}/snapshot",
        params={"project_id": PROJECT},
    )
    second = client.get(
        f"/v1/capture/sessions/{SESSION}/snapshot",
        params={"project_id": PROJECT},
    )
    assert first.status_code == 200, first.text
    assert first.json() == second.json()
    snapshot = first.json()
    assert snapshot["algorithm_version"] == 1
    assert len(snapshot["snapshot_hash"]) == 64
    assert snapshot["project_id"] == PROJECT
    assert snapshot["session_id"] == SESSION
    assert snapshot["event_counts"] == {
        "FILE_CHANGED": 1,
        "SESSION_COMPACTED": 1,
        "SESSION_ENDED": 1,
        "SESSION_STARTED": 1,
        "TOOL_EXECUTED": 1,
    }
    assert snapshot["tool_counts"] == {"bash": 1}
    assert snapshot["tool_failure_counts"] == {}
    assert snapshot["modified_files"] == ["a.py", "b.py"]
    assert snapshot["modified_files_total"] == 2
    assert snapshot["compaction_count"] == 1
    assert snapshot["last_seq_by_source"] == {"pi": 4}
    assert snapshot["sources_total"] == 1
    assert snapshot["sources_truncated"] is False
    assert snapshot["pending_verdicts"] == 0


def test_get_capture_snapshot_hash_is_stable_across_arrival_orders(
    tmp_path,
) -> None:
    events = (
        event_payload(seq=0, occurred_at="2026-02-03T12:00:00+00:00"),
        event_payload(
            seq=1,
            event_type="TOOL_EXECUTED",
            outcome="OK",
            tool_name="bash",
            occurred_at="2026-02-03T12:01:00+00:00",
        ),
        event_payload(
            seq=2,
            event_type="FILE_CHANGED",
            path_refs=["src/mod.py"],
            occurred_at="2026-02-03T12:02:00+00:00",
        ),
    )
    snapshots = []
    for name, ordered in (("first", events), ("second", tuple(reversed(events)))):
        settings = Settings(database_path=tmp_path / f"{name}.db", sqlite_busy_timeout_ms=1000)
        app = create_app(settings)
        with TestClient(app, base_url="http://127.0.0.1") as client:
            assert post_events(client, *ordered).status_code == 200
            response = client.get(
                f"/v1/capture/sessions/{SESSION}/snapshot",
                params={"project_id": PROJECT},
            )
            assert response.status_code == 200, response.text
            snapshots.append(response.json())
    assert snapshots[0] == snapshots[1]
    assert snapshots[0]["snapshot_hash"] == snapshots[1]["snapshot_hash"]


def test_get_capture_snapshot_unknown_or_cross_project_returns_404(
    client: TestClient,
) -> None:
    posted = post_events(client, event_payload(seq=0))
    assert posted.status_code == 200, posted.text

    cross_project = client.get(
        f"/v1/capture/sessions/{SESSION}/snapshot",
        params={"project_id": "other-project"},
    )
    assert cross_project.status_code == 404, cross_project.text
    assert cross_project.json() == {"detail": "capture session not found"}

    unknown = client.get(
        "/v1/capture/sessions/missing-session/snapshot",
        params={"project_id": PROJECT},
    )
    assert unknown.status_code == 404, unknown.text
    assert unknown.json() == {"detail": "capture session not found"}

    missing_scope = client.get(f"/v1/capture/sessions/{SESSION}/snapshot")
    assert missing_scope.status_code == 422


def test_post_capture_events_busy_lock_returns_503_with_retry_after(
    tmp_path,
) -> None:
    settings = Settings(database_path=tmp_path / "lock.db", sqlite_busy_timeout_ms=50)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client, forced_write_lock(settings):
        response = post_events(client, event_payload(seq=0))
    assert response.status_code == 503, response.text
    assert response.json() == {"detail": "memory storage is busy; retry later"}
    assert response.headers["Retry-After"] == "1"
    assert capture_counts(settings) == {
        "capture_sessions": 0,
        "capture_events": 0,
        "capture_watermarks": 0,
    }


def test_capture_requests_leave_memory_code_and_advisor_tables_unchanged(
    client: TestClient, tmp_settings: Settings
) -> None:
    ingested = client.post("/v1/memory/ingest", json=memory_payload())
    assert ingested.status_code == 201, ingested.text
    evaluated = client.post("/v1/advisor/evaluate", json=evaluate_payload())
    assert evaluated.status_code == 200, evaluated.text
    before = table_snapshot(tmp_settings)

    posted = post_events(client, event_payload(seq=0), event_payload(seq=1))
    assert posted.status_code == 200, posted.text
    snapshot = client.get(
        f"/v1/capture/sessions/{SESSION}/snapshot",
        params={"project_id": PROJECT},
    )
    assert snapshot.status_code == 200, snapshot.text
    listed = client.get("/v1/capture/sessions", params={"project_id": PROJECT})
    assert listed.status_code == 200, listed.text

    assert table_snapshot(tmp_settings) == before


def test_post_capture_events_maps_service_validation_error_to_422(
    client: TestClient, tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = "rejected" + "-value-42"

    def fail_ingest(self: object, batch: object) -> object:
        del self, batch
        raise CaptureValidationError(f"events.0.evidence_ref: rejected {marker}")

    monkeypatch.setattr(CaptureService, "ingest_batch", fail_ingest)
    response = post_events(client, event_payload(seq=0))

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert "evidence_ref" in detail
    assert marker not in response.text
    assert capture_counts(tmp_settings) == {
        "capture_sessions": 0,
        "capture_events": 0,
        "capture_watermarks": 0,
    }


def test_post_capture_events_maps_service_limit_error_to_422(
    client: TestClient, tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = "oversized" + "-payload-77"

    def fail_ingest(self: object, batch: object) -> object:
        del self, batch
        raise CaptureLimitError(f"batch serialized size {marker} exceeds limit")

    monkeypatch.setattr(CaptureService, "ingest_batch", fail_ingest)
    response = post_events(client, event_payload(seq=0))

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert "batch" in detail
    assert marker not in response.text
    assert capture_counts(tmp_settings) == {
        "capture_sessions": 0,
        "capture_events": 0,
        "capture_watermarks": 0,
    }
