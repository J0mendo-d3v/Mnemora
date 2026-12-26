"""HTTP tests for the spending ledger endpoints (W1, S2, S8, S11)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mnemora.api import create_app
from mnemora.api.body_limit import DEFAULT_MUTATION_BODY_LIMIT
from mnemora.config.settings import Settings
from mnemora.spend import (
    MAX_BATCH_BYTES,
    MAX_SUMMARY_BYTES,
    MAX_SUMMARY_ESTIMATED_TOKENS,
    MAX_SUMMARY_REFUSAL_CODES,
    canonical_json,
)
from spend_support import (
    OTHER_PROJECT,
    OTHER_TENANT,
    PROJECT,
    SESSION,
    insert_ledger_row,
    insert_refusal_row,
    ledger_rows,
    open_database,
    refusal_rows,
)

TOKEN = "fixture-api-token-1234"


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _entry(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "entry_id": "entry-1",
        "session_id": SESSION,
        "source": "injection",
        "feature": "session_index",
        "reason_code": "session_start_index",
        "characters": 400,
        "created_at": "2026-02-03T12:00:00+00:00",
    }
    base.update(overrides)
    return base


def _post(client: TestClient, *entries: dict[str, object], **kwargs: Any):
    body: dict[str, object] = {"project_id": kwargs.pop("project_id", PROJECT)}
    body["entries"] = [dict(item) for item in entries]
    return client.post("/v1/spend", json=body, **kwargs)


def _rows(settings: Settings) -> list[tuple[object, ...]]:
    connection = open_database(settings.database_path)
    try:
        return ledger_rows(connection)
    finally:
        connection.close()


def _refusals(settings: Settings) -> list[tuple[object, ...]]:
    connection = open_database(settings.database_path)
    try:
        return refusal_rows(connection)
    finally:
        connection.close()


def test_post_spend_accepts_batch_and_is_idempotent(
    client: TestClient, tmp_settings: Settings
) -> None:
    first = _post(
        client,
        _entry(entry_id="e1"),
        _entry(
            entry_id="e2",
            source="tool_result",
            feature="tool_search",
            reason_code="tool_search",
            characters=800,
            actual_tokens=150,
        ),
    )
    assert first.status_code == 200, first.text
    assert first.json() == {"accepted": 2, "duplicates": 0}
    assert len(_rows(tmp_settings)) == 2

    replay = _post(
        client,
        _entry(entry_id="e1"),
        _entry(
            entry_id="e2",
            source="tool_result",
            feature="tool_search",
            reason_code="tool_search",
            characters=800,
            actual_tokens=150,
        ),
    )
    assert replay.status_code == 200, replay.text
    assert replay.json() == {"accepted": 0, "duplicates": 2}
    assert len(_rows(tmp_settings)) == 2
    stored = {row[2]: (row[4], row[6], row[7], row[8]) for row in _rows(tmp_settings)}
    assert stored["e1"] == ("injection", "session_start_index", 100, None)
    assert stored["e2"] == ("tool_result", "tool_search", 200, 150)


def test_post_spend_unknown_reason_code_returns_422_and_counts_refusal(
    client: TestClient, tmp_settings: Settings
) -> None:
    before = _rows(tmp_settings)
    response = _post(client, _entry(entry_id="bad", reason_code="invented_code"))

    assert response.status_code == 422, response.text
    assert response.json() == {"detail": "entries.0.reason_code: unknown reason code"}
    assert _rows(tmp_settings) == before
    connection = open_database(tmp_settings.database_path)
    try:
        count = connection.execute("SELECT COUNT(*) FROM spend_refusals").fetchone()[0]
        codes = [
            str(row[0])
            for row in connection.execute("SELECT refusal_code FROM spend_refusals").fetchall()
        ]
    finally:
        connection.close()
    assert count == 1
    assert codes == ["invented_code"]


def test_post_spend_bounds_batch_size_and_fields(
    client: TestClient, tmp_settings: Settings
) -> None:
    too_many = _post(client, *(_entry(entry_id=f"e{index}") for index in range(51)))
    assert too_many.status_code == 422, too_many.text
    empty = _post(client)
    assert empty.status_code == 422, empty.text
    assert _rows(tmp_settings) == []

    bad = _post(client, _entry(entry_id="e1", source="free_text"))
    assert bad.status_code == 422, bad.text
    assert "entries.0.source" in bad.json()["detail"]
    assert _rows(tmp_settings) == []


def test_post_spend_tenant_is_server_authoritative(client: TestClient) -> None:
    foreign = _post(client, _entry(entry_id="e1"), params={"tenant_id": OTHER_TENANT})
    assert foreign.status_code == 403, foreign.text
    assert foreign.json() == {"detail": "tenant not allowed"}

    mismatch = _post(client, _entry(entry_id="e1", tenant_id=OTHER_TENANT))
    assert mismatch.status_code == 403, mismatch.text

    project_mismatch = _post(client, _entry(entry_id="e1", project_id=OTHER_PROJECT))
    assert project_mismatch.status_code == 422, project_mismatch.text
    assert project_mismatch.json() == {"detail": "entries.0.project_id: must match project_id"}


def test_post_spend_requires_bearer_token_when_configured(tmp_path) -> None:
    settings = Settings(
        database_path=tmp_path / "auth.db",
        sqlite_busy_timeout_ms=1000,
        api_token=TOKEN,
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        for bad_headers in (
            None,
            {"Authorization": "Bearer wrong-token-value"},
            {"Authorization": "Basic Zml4dHVyZQ=="},
        ):
            response = _post(client, _entry(), headers=bad_headers)
            assert response.status_code == 401, response.text
            assert response.json() == {"detail": "authentication required"}
            assert response.headers["WWW-Authenticate"] == "Bearer"
        accepted = _post(client, _entry(), headers={"Authorization": f"Bearer {TOKEN}"})
        assert accepted.status_code == 200, accepted.text


def test_get_spend_summary_returns_bounded_aggregates(
    client: TestClient, tmp_settings: Settings
) -> None:
    connection = open_database(tmp_settings.database_path)
    try:
        insert_ledger_row(
            connection,
            entry_id="e1",
            source="injection",
            reason_code="session_start_index",
            estimated_tokens=100,
            created_at="2026-02-02T10:00:00.000000+00:00",
        )
        insert_ledger_row(
            connection,
            entry_id="e2",
            source="tool_result",
            reason_code="tool_search",
            estimated_tokens=60,
            actual_tokens=50,
            used=1,
            created_at="2026-02-03T10:00:00.000000+00:00",
        )
        insert_refusal_row(connection, created_at="2026-02-03T11:00:00.000000+00:00")
    finally:
        connection.close()

    response = client.get(
        "/v1/spend/summary",
        params={
            "project_id": PROJECT,
            "since": "2026-02-01T00:00:00+00:00",
            "until": "2026-02-04T00:00:00+00:00",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["project_id"] == PROJECT
    assert body["registry_version"] == 1
    assert body["estimated_only"] is False
    assert body["estimate"] == {
        "label": "estimate",
        "method": "characters_divided_by_ratio",
        "chars_per_token": 4,
    }
    assert body["totals"] == {
        "entries": 2,
        "estimated_tokens": 160,
        "actual_tokens": 50,
        "used_entries": 1,
    }
    assert body["by_source"]["injection"]["estimated_tokens"] == 100
    assert body["by_source"]["tool_result"]["actual_tokens"] == 50
    assert body["by_day"]["2026-02-02"]["estimated_tokens"] == 100
    assert body["by_reason_code"]["tool_search"]["estimated_tokens"] == 60
    assert body["refusals"]["count"] == 1
    assert body["refusals"]["by_code"] == {"unknown_reason_code": 1}
    assert body["days_total"] == 2
    assert body["days_truncated"] is False


def test_get_spend_summary_is_scoped_and_marks_estimated_only(
    client: TestClient, tmp_settings: Settings
) -> None:
    connection = open_database(tmp_settings.database_path)
    try:
        insert_ledger_row(connection, entry_id="e1", estimated_tokens=100)
        insert_ledger_row(connection, entry_id="e2", tenant_id=OTHER_TENANT, estimated_tokens=999)
        insert_ledger_row(connection, entry_id="e3", project_id=OTHER_PROJECT, estimated_tokens=999)
    finally:
        connection.close()

    response = client.get(
        "/v1/spend/summary",
        params={
            "project_id": PROJECT,
            "since": "2026-02-01T00:00:00+00:00",
            "until": "2026-02-04T00:00:00+00:00",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["totals"]["entries"] == 1
    assert body["totals"]["estimated_tokens"] == 100
    assert body["totals"]["actual_tokens"] == 0
    assert body["estimated_only"] is True


def test_get_spend_summary_validates_window_and_bounds_bytes(
    client: TestClient, tmp_settings: Settings
) -> None:
    too_wide = client.get(
        "/v1/spend/summary",
        params={
            "project_id": PROJECT,
            "since": "2026-01-01T00:00:00+00:00",
            "until": "2026-02-01T00:00:00+00:00",
        },
    )
    assert too_wide.status_code == 422, too_wide.text

    inverted = client.get(
        "/v1/spend/summary",
        params={
            "project_id": PROJECT,
            "since": "2026-02-05T00:00:00+00:00",
            "until": "2026-02-01T00:00:00+00:00",
        },
    )
    assert inverted.status_code == 422, inverted.text

    connection = open_database(tmp_settings.database_path)
    try:
        for day in range(1, 8):
            for source in ("injection", "tool_result", "curator_model", "consultant"):
                for code in (
                    "session_start_index",
                    "post_compaction_reshow",
                    "first_turn_signal",
                    "tool_search",
                    "tool_guide",
                    "tool_context",
                    "curator_draft",
                    "explicit_user_request",
                ):
                    insert_ledger_row(
                        connection,
                        entry_id=f"{day}-{source}-{code}",
                        source=source,
                        reason_code=code,
                        estimated_tokens=999_999_999,
                        actual_tokens=999_999_999,
                        used=1,
                        created_at=f"2026-02-{day:02d}T10:00:00.000000+00:00",
                    )
            insert_refusal_row(
                connection,
                refusal_code=f"unknown_code_{day}",
                created_at=f"2026-02-{day:02d}T11:00:00.000000+00:00",
            )
    finally:
        connection.close()

    response = client.get(
        "/v1/spend/summary",
        params={
            "project_id": PROJECT,
            "since": "2026-02-01T00:00:00+00:00",
            "until": "2026-02-07T23:59:59+00:00",
        },
    )
    assert response.status_code == 200, response.text
    raw = canonical_json(response.json()).encode("utf-8")
    assert len(raw) <= MAX_SUMMARY_BYTES, len(raw)
    assert MAX_SUMMARY_BYTES // 4 == MAX_SUMMARY_ESTIMATED_TOKENS


def test_post_spend_respects_body_limit(tmp_path) -> None:
    settings = Settings(database_path=tmp_path / "body.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.post(
            "/v1/spend",
            content=b"x" * (DEFAULT_MUTATION_BODY_LIMIT + 1),
            headers={"Content-Type": "application/json"},
        )
    assert response.status_code == 413, response.text


def test_spend_routes_are_documented_in_openapi() -> None:
    from mnemora.contracts.export import build_openapi_document

    document = build_openapi_document()
    assert "post" in document["paths"]["/v1/spend"]
    assert "get" in document["paths"]["/v1/spend/summary"]
    operation = document["paths"]["/v1/spend/summary"]["get"]
    assert operation["responses"]["422"]["description"]
    schemas = document["components"]["schemas"]
    assert "SpendEntriesRequest" in schemas
    assert "SpendSummaryResponse" in schemas
    assert "SpendEstimateInfo" in schemas
    assert "reason_codes_truncated" in schemas["SpendSummaryResponse"]["properties"]


def test_post_spend_sanitizes_refusal_codes_and_never_fails_the_insert(
    client: TestClient, tmp_settings: Settings
) -> None:
    for reason_code in ("invented_code\n", "bad code!", "bad\ncode"):
        response = _post(client, _entry(entry_id="bad", reason_code=reason_code))
        assert response.status_code == 422, response.text
        assert response.json() == {"detail": "entries.0.reason_code: unknown reason code"}

    assert _rows(tmp_settings) == []
    codes = [row[2] for row in _refusals(tmp_settings)]
    assert codes == ["invalid_reason_code"] * 3


def test_post_spend_checks_entry_scope_before_writing_any_refusal(
    client: TestClient, tmp_settings: Settings
) -> None:
    foreign = _post(
        client, _entry(entry_id="bad", tenant_id=OTHER_TENANT, reason_code="invented_code")
    )
    assert foreign.status_code == 403, foreign.text
    assert foreign.json() == {"detail": "tenant not allowed"}

    mismatch = _post(
        client, _entry(entry_id="bad", project_id=OTHER_PROJECT, reason_code="invented_code")
    )
    assert mismatch.status_code == 422, mismatch.text
    assert mismatch.json() == {"detail": "entries.0.project_id: must match project_id"}

    assert _refusals(tmp_settings) == []
    assert _rows(tmp_settings) == []


def test_post_spend_aggregates_refusal_writes_per_request(
    client: TestClient, tmp_settings: Settings
) -> None:
    entries = [_entry(entry_id=f"e{index}", reason_code="same_unknown") for index in range(20)]
    entries += [
        _entry(entry_id=f"d{index}", reason_code=f"distinct_unknown_{index}") for index in range(10)
    ]
    response = _post(client, *entries)

    assert response.status_code == 422, response.text
    assert response.json() == {"detail": "entries.0.reason_code: unknown reason code"}
    refusals = _refusals(tmp_settings)
    assert len(refusals) <= MAX_SUMMARY_REFUSAL_CODES
    assert refusals[0][2] == "same_unknown"
    assert len({row[2] for row in refusals}) == len(refusals)
    assert _rows(tmp_settings) == []


def test_post_spend_resent_entry_id_with_different_content_keeps_first_row(
    client: TestClient, tmp_settings: Settings
) -> None:
    first = _post(client, _entry(entry_id="e1", characters=400))
    assert first.status_code == 200, first.text

    resent = _post(
        client,
        _entry(
            entry_id="e1",
            characters=800,
            source="tool_result",
            feature="tool_search",
            reason_code="tool_search",
        ),
    )

    assert resent.status_code == 200, resent.text
    assert resent.json() == {"accepted": 0, "duplicates": 1}
    rows = _rows(tmp_settings)
    assert len(rows) == 1
    assert rows[0][4] == "injection"
    assert rows[0][6] == "session_start_index"
    assert rows[0][7] == 100


def test_post_spend_refuses_a_mixed_batch_atomically(
    client: TestClient, tmp_settings: Settings
) -> None:
    seed = _post(client, _entry(entry_id="e1"))
    assert seed.status_code == 200, seed.text

    mixed_unknown = _post(
        client,
        _entry(entry_id="e1"),
        _entry(entry_id="e2"),
        _entry(entry_id="e3", reason_code="invented_code"),
    )
    assert mixed_unknown.status_code == 422, mixed_unknown.text
    assert mixed_unknown.json() == {"detail": "entries.2.reason_code: unknown reason code"}
    assert [row[2] for row in _rows(tmp_settings)] == ["e1"]

    mixed_invalid = _post(client, _entry(entry_id="e1"), _entry(entry_id="e4", source="free_text"))
    assert mixed_invalid.status_code == 422, mixed_invalid.text
    assert "entries.1.source" in mixed_invalid.json()["detail"]
    assert [row[2] for row in _rows(tmp_settings)] == ["e1"]


def test_get_spend_summary_reports_reason_code_and_day_truncation(
    client: TestClient, tmp_settings: Settings
) -> None:
    connection = open_database(tmp_settings.database_path)
    try:
        for day in range(1, 9):
            insert_ledger_row(
                connection,
                entry_id=f"day-{day}",
                estimated_tokens=day,
                created_at=f"2026-02-{day:02d}T10:00:00.000000+00:00",
            )
        insert_ledger_row(
            connection,
            entry_id="day-boundary",
            estimated_tokens=1,
            created_at="2026-02-08T00:00:00.000000+00:00",
        )
        for index, code in enumerate(
            (
                "session_start_index",
                "post_compaction_reshow",
                "first_turn_signal",
                "tool_search",
                "tool_guide",
                "tool_context",
            )
        ):
            insert_ledger_row(
                connection,
                entry_id=f"code-{index}",
                reason_code=code,
                estimated_tokens=1000 - index,
                created_at="2026-02-03T11:00:00.000000+00:00",
            )
    finally:
        connection.close()

    response = client.get(
        "/v1/spend/summary",
        params={
            "project_id": PROJECT,
            "since": "2026-02-01T00:00:00+00:00",
            "until": "2026-02-08T00:00:00+00:00",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert list(body["by_day"]) == [f"2026-02-{day:02d}" for day in range(1, 8)]
    assert body["days_total"] == 7
    assert body["days_truncated"] is True
    assert list(body["by_reason_code"]) == [
        "session_start_index",
        "post_compaction_reshow",
        "first_turn_signal",
        "tool_search",
    ]
    assert body["reason_codes_truncated"] is True


def test_get_spend_summary_rejects_window_one_day_over_the_limit(
    client: TestClient,
) -> None:
    response = client.get(
        "/v1/spend/summary",
        params={
            "project_id": PROJECT,
            "since": "2026-02-01T00:00:00+00:00",
            "until": "2026-02-08T00:00:01+00:00",
        },
    )
    assert response.status_code == 422, response.text
    assert response.json() == {"detail": "summary window must be at most 7 days"}


def test_get_spend_summary_turns_minimum_date_underflow_into_422(
    client: TestClient,
) -> None:
    response = client.get(
        "/v1/spend/summary",
        params={"project_id": PROJECT, "until": "0001-01-01T00:00:00+00:00"},
    )
    assert response.status_code == 422, response.text
    assert response.json() == {"detail": "query: until is out of range for the requested days"}


def test_post_spend_accepts_body_at_exact_64_kib_limit(tmp_path) -> None:
    settings = Settings(database_path=tmp_path / "body-edge.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    body = canonical_json({"project_id": PROJECT, "entries": [_entry(entry_id="e1")]}).encode(
        "utf-8"
    )
    assert len(body) < MAX_BATCH_BYTES
    exact = body + b" " * (MAX_BATCH_BYTES - len(body))
    assert len(exact) == MAX_BATCH_BYTES
    over = exact + b" "

    with TestClient(app, base_url="http://127.0.0.1") as client:
        accepted = client.post(
            "/v1/spend", content=exact, headers={"Content-Type": "application/json"}
        )
        assert accepted.status_code == 200, accepted.text
        assert accepted.json() == {"accepted": 1, "duplicates": 0}

        rejected = client.post(
            "/v1/spend", content=over, headers={"Content-Type": "application/json"}
        )
        assert rejected.status_code == 413, rejected.text
        assert rejected.json() == {"detail": "request body too large"}
    assert len(_rows(settings)) == 1


@contextmanager
def _hold_write_lock(settings: Settings) -> Iterator[None]:
    connection = sqlite3.connect(settings.database_path, isolation_level=None, timeout=0.05)
    try:
        connection.execute("BEGIN IMMEDIATE")
        yield
    finally:
        with suppress(sqlite3.OperationalError):
            connection.execute("ROLLBACK")
        connection.close()


def test_spend_busy_storage_returns_503_with_retry_after(tmp_path) -> None:
    settings = Settings(database_path=tmp_path / "busy.db", sqlite_busy_timeout_ms=50)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client, _hold_write_lock(settings):
        response = _post(client, _entry(entry_id="e1"))

    assert response.status_code == 503, response.text
    assert response.json() == {"detail": "memory storage is busy; retry later"}
    assert response.headers["Retry-After"] == "1"
    assert _rows(settings) == []
