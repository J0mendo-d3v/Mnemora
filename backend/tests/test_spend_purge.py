"""Tests for the delete-by-origin purge of spending ledger rows (W1, S2)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from memory_api_support import connection, curator, payload
from mnemora.api import create_app
from mnemora.config.settings import Settings
from spend_support import (
    OTHER_PROJECT,
    OTHER_TENANT,
    PROJECT,
    SESSION,
    insert_ledger_row,
    insert_refusal_row,
    ledger_rows,
    refusal_rows,
)

API_TOKEN = "fixture-api-token-1234"
HUMAN_TOKEN = "fixture-human-token-1234"


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _ingest(
    client: TestClient,
    *,
    content: str = "session fact",
    key: str = "k1",
    session_id: str = SESSION,
    project_id: str = PROJECT,
    headers: dict[str, str] | None = None,
) -> str:
    body = payload(
        content=content,
        idempotency_key=key,
        session_id=session_id,
        project_id=project_id,
    )
    response = client.post("/v1/memory/ingest", json=body, headers=headers)
    assert response.status_code in {200, 201}, response.text
    return str(response.json()["memory_id"])


def _origin_delete(
    client: TestClient,
    session_id: str = SESSION,
    *,
    key: str = "origin-key",
    project_id: str = PROJECT,
    headers: dict[str, str] | None = None,
    reason: str = "remove this session",
):
    return client.request(
        "DELETE",
        f"/v1/memory/origin/{session_id}",
        params={"project_id": project_id},
        json={"actor": "reviewer", "reason": reason, "idempotency_key": key},
        headers=headers,
    )


def _seed(settings: Settings) -> None:
    with connection(settings) as conn:
        insert_ledger_row(conn, entry_id="e1", session_id=SESSION)
        insert_ledger_row(conn, entry_id="e2", session_id="session-2")
        insert_ledger_row(conn, entry_id="e3", tenant_id=OTHER_TENANT, session_id=SESSION)
        insert_ledger_row(conn, entry_id="e4", project_id=OTHER_PROJECT, session_id=SESSION)


def _ledger(settings: Settings) -> list[tuple[object, ...]]:
    with connection(settings) as conn:
        return ledger_rows(conn)


def _refusals(settings: Settings) -> list[tuple[object, ...]]:
    with connection(settings) as conn:
        return refusal_rows(conn)


def _audit_payload(settings: Settings) -> dict[str, object]:
    with connection(settings) as conn:
        row = conn.execute(
            "SELECT payload FROM audit_events WHERE action = 'memory.delete_by_origin'"
        ).fetchone()
    assert row is not None
    parsed = json.loads(str(row["payload"]))
    assert isinstance(parsed, dict)
    return parsed


def test_delete_by_origin_removes_only_that_sessions_ledger_rows(
    client: TestClient, tmp_settings: Settings
) -> None:
    _ingest(client, content="origin fact", key="k1")
    _seed(tmp_settings)

    response = _origin_delete(client)

    assert response.status_code == 200, response.text
    assert [row[2] for row in _ledger(tmp_settings)] == ["e2", "e3", "e4"]
    payload_json = _audit_payload(tmp_settings)
    assert payload_json["removed_spend_rows"] == 1
    assert "spend" not in json.dumps(response.json())


def test_delete_by_origin_replay_does_not_redelete_ledger_rows(
    client: TestClient, tmp_settings: Settings
) -> None:
    _ingest(client, content="origin fact", key="k1")
    _seed(tmp_settings)

    first = _origin_delete(client, key="origin-idem")
    assert first.status_code == 200, first.text
    after_first = _ledger(tmp_settings)
    assert [row[2] for row in after_first] == ["e2", "e3", "e4"]

    # A new ledger row for the same session appears between the call and replay.
    with connection(tmp_settings) as conn:
        insert_ledger_row(conn, entry_id="e5", session_id=SESSION)

    replay = _origin_delete(client, key="origin-idem")

    assert replay.status_code == 200, replay.text
    assert replay.json() == first.json()
    assert [row[2] for row in _ledger(tmp_settings)] == ["e2", "e3", "e4", "e5"]
    assert _audit_payload(tmp_settings)["removed_spend_rows"] == 1


def test_delete_by_origin_rejected_calls_leave_ledger_untouched(
    tmp_path,
) -> None:
    settings = Settings(
        database_path=tmp_path / "origin-auth.db",
        sqlite_busy_timeout_ms=1000,
        allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
        api_token=API_TOKEN,
        human_token=HUMAN_TOKEN,
    )
    api_headers = {"Authorization": f"Bearer {API_TOKEN}"}
    human_headers = {**api_headers, "X-Mnemora-Human": HUMAN_TOKEN}
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        _ingest(client, content="auth fact", key="k-auth", headers=api_headers)
        _seed(settings)
        before = _ledger(settings)

        no_token = _origin_delete(client)
        assert no_token.status_code == 401, no_token.text

        no_human = _origin_delete(client, key="k-auth", headers=api_headers)
        assert no_human.status_code == 403, no_human.text
        assert no_human.json() == {"detail": "human action requires the human credential"}

        wrong_human = _origin_delete(
            client,
            key="k-auth",
            headers={**api_headers, "X-Mnemora-Human": "wrong-human-token-1234"},
        )
        assert wrong_human.status_code == 403, wrong_human.text

        missing_consent = client.request(
            "DELETE",
            f"/v1/memory/origin/{SESSION}",
            params={"project_id": PROJECT},
            json={"actor": "human", "reason": "cleanup"},
            headers=human_headers,
        )
        assert missing_consent.status_code == 422, missing_consent.text
        assert _ledger(settings) == before

        allowed = _origin_delete(client, key="k-auth", headers=human_headers)
        assert allowed.status_code == 200, allowed.text
        assert [row[2] for row in _ledger(settings)] == ["e2", "e3", "e4"]


def test_delete_by_origin_unknown_session_without_memories_clears_ledger(
    client: TestClient, tmp_settings: Settings
) -> None:
    _seed(tmp_settings)

    response = _origin_delete(client, key="unknown-session")

    assert response.status_code == 200, response.text
    assert [row[2] for row in _ledger(tmp_settings)] == ["e2", "e3", "e4"]


def test_delete_by_origin_stores_removed_spend_rows_in_the_idempotency_result(
    client: TestClient, tmp_settings: Settings
) -> None:
    _ingest(client, content="origin fact", key="k1")
    _seed(tmp_settings)
    with connection(tmp_settings) as conn:
        insert_refusal_row(
            conn,
            refusal_code="invented_code",
            created_at="2026-02-03T00:00:00.000000+00:00",
        )

    response = _origin_delete(client, key="origin-stored")

    assert response.status_code == 200, response.text
    with connection(tmp_settings) as conn:
        row = conn.execute(
            "SELECT result_json FROM memory_origin_delete_idempotency "
            "WHERE idempotency_key = 'origin-stored'"
        ).fetchone()
    assert row is not None
    stored = json.loads(str(row["result_json"]))
    assert stored["removed_spend_rows"] == 1
    assert _audit_payload(tmp_settings)["removed_spend_rows"] == 1
    # Refusals carry no session, so delete by origin leaves them for a project purge.
    assert [row[2] for row in _refusals(tmp_settings)] == ["invented_code"]


def test_delete_by_origin_rolls_back_the_ledger_purge_when_the_delete_fails(
    client: TestClient, tmp_settings: Settings
) -> None:
    _ingest(client, content="origin fact", key="k1")
    _seed(tmp_settings)
    with connection(tmp_settings) as conn:
        conn.execute(
            """
            CREATE TRIGGER spend_ledger_fail_delete
            BEFORE DELETE ON spend_ledger
            WHEN OLD.entry_id = 'e1'
            BEGIN
                SELECT RAISE(ABORT, 'simulated purge failure');
            END
            """
        )
    before = _ledger(tmp_settings)

    with curator(tmp_settings) as service, pytest.raises(sqlite3.IntegrityError):
        service.delete_by_origin(
            SESSION,
            actor="reviewer",
            reason="remove this session",
            idempotency_key="origin-rollback",
            tenant_id="default",
            project_id=PROJECT,
        )

    assert _ledger(tmp_settings) == before
    with connection(tmp_settings) as conn:
        stored = conn.execute("SELECT COUNT(*) FROM memory_origin_delete_idempotency").fetchone()[0]
        memories = conn.execute("SELECT COUNT(*) FROM memory_items").fetchone()[0]
    assert stored == 0
    assert memories == 1
