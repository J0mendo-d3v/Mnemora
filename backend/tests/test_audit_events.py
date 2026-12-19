"""Tests for the append-only audit event writer and port (S9; D6)."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from advisor_support import (
    OTHER_PROJECT,
    OTHER_TENANT,
    PROJECT,
    TENANT,
    open_database,
    utc_time,
)
from mnemora.audit import AuditDomainError, AuditEvent, AuditEventRepository, AuditValidationError
from mnemora.infra.sqlite.audit_events import SqliteAuditEventRepository


def _connection(tmp_path: Path) -> sqlite3.Connection:
    return open_database(tmp_path / "audit.db")


def _event(
    event_id: str = "evt-1",
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    action: str = "advisor.evaluate",
    created_at: object = None,
    payload: dict[str, object] | None = None,
) -> AuditEvent:
    data: dict[str, object] = {
        "id": event_id,
        "tenant_id": tenant_id,
        "project_id": project_id,
        "actor": "local-user",
        "action": action,
        "subject_type": "verdict",
        "subject_id": "verdict-1",
        "payload": payload if payload is not None else {"verdict_id": "verdict-1"},
        "created_at": utc_time(),
    }
    if created_at is not None:
        data["created_at"] = created_at
    return AuditEvent(**data)


def test_audit_types_are_typed_and_event_validates_required_fields() -> None:
    assert issubclass(AuditValidationError, AuditDomainError)
    assert hasattr(AuditEventRepository, "append")
    assert hasattr(AuditEventRepository, "list_for_project")

    with pytest.raises(ValidationError):
        _event(action="")
    with pytest.raises(ValidationError):
        AuditEvent(
            tenant_id=TENANT,
            project_id=PROJECT,
            actor="",
            action="advisor.evaluate",
            subject_type="verdict",
            subject_id="verdict-1",
        )


def test_audit_event_payload_rejects_secrets_and_content_keys() -> None:
    with pytest.raises(ValidationError, match="secrets or content"):
        _event(payload={"content": "memory body"})
    with pytest.raises(ValidationError, match="secrets or content"):
        _event(payload={"nested": [{"Secret": "value"}]})


@pytest.mark.parametrize(
    "payload",
    [
        {"a": {"password": 1}},
        {"a": [{"SeCrEt": "value"}]},
        {"a": {"API_KEY": "value"}},
        {"a": {"Private_Key": "value"}},
        {"nested": [{"reasoning": "private"}, "allowed"]},
        {"NESTED": [{"credentials": ["x"]}]},
    ],
)
def test_audit_event_rejects_nested_and_case_variant_forbidden_keys(
    payload: dict[str, object],
) -> None:
    with pytest.raises(ValidationError, match="secrets or content"):
        _event(payload=payload)
    with pytest.raises(AuditValidationError, match="secrets or content"):
        AuditEvent.parse(
            {
                "id": "evt-1",
                "tenant_id": TENANT,
                "project_id": PROJECT,
                "actor": "local-user",
                "action": "advisor.evaluate",
                "subject_type": "verdict",
                "subject_id": "verdict-1",
                "payload": payload,
            }
        )


def test_audit_event_payload_is_deeply_immutable_and_snapshotted() -> None:
    nested = {"a": 1}
    items = [{"b": 2}]
    source: dict[str, object] = {"nested": nested, "items": items}
    event = _event(payload=source)

    nested["a"] = 99
    items.append({"c": 3})
    items[0]["b"] = 99

    assert event.payload["nested"] == {"a": 1}
    assert event.payload["items"] == ({"b": 2},)
    assert isinstance(event.payload["items"], tuple)
    with pytest.raises(TypeError):
        event.payload["x"] = 1  # type: ignore[index]
    with pytest.raises(TypeError):
        event.payload["nested"]["a"] = 2  # type: ignore[index]
    with pytest.raises(AttributeError):
        event.payload["items"].append({"d": 4})  # type: ignore[union-attr]


def test_audit_append_revalidates_payload_keys_at_repository_boundary(tmp_path: Path) -> None:
    connection = _connection(tmp_path)
    try:
        repository = SqliteAuditEventRepository(connection)
        event = _event()
        object.__setattr__(event, "payload", {"a": {"password": 1}})

        with pytest.raises(AuditValidationError, match="secrets or content"):
            repository.append(event)

        assert repository.list_for_project(tenant_id=TENANT, project_id=PROJECT) == ()
    finally:
        connection.close()


def test_audit_event_parse_translates_validation_errors_and_direct_construction_raises() -> None:
    data: dict[str, object] = {
        "id": "evt-1",
        "tenant_id": TENANT,
        "project_id": PROJECT,
        "actor": "local-user",
        "action": "advisor.evaluate",
        "subject_type": "verdict",
        "subject_id": "verdict-1",
        "payload": {"a": {"password": 1}},
    }
    with pytest.raises(ValidationError, match="secrets or content"):
        AuditEvent(**data)
    with pytest.raises(AuditValidationError, match="secrets or content"):
        AuditEvent.parse(data)


def test_audit_event_append_and_list_round_trip_with_scope_and_pagination(tmp_path: Path) -> None:
    connection = _connection(tmp_path)
    try:
        repository = SqliteAuditEventRepository(connection)
        first = _event("evt-2", action="advisor.evaluate", created_at=utc_time(2))
        second = _event("evt-1", action="advisor.decision", created_at=utc_time(1))
        third = _event(
            "evt-3",
            action="advisor.evaluate",
            created_at=utc_time(3),
            payload={"verdict_id": "verdict-2", "nested": {"b": 2, "a": 1}},
        )
        repository.append(first)
        repository.append(second)
        repository.append(third)
        repository.append(_event("evt-other-project", project_id=OTHER_PROJECT))
        repository.append(_event("evt-other-tenant", tenant_id=OTHER_TENANT))

        page = repository.list_for_project(tenant_id=TENANT, project_id=PROJECT, limit=10)
        assert [event.id for event in page] == ["evt-1", "evt-2", "evt-3"]
        assert page[1] == first
        assert page[2].payload["nested"] == {"b": 2, "a": 1}
        assert page[0].action == "advisor.decision"

        assert [
            event.id
            for event in repository.list_for_project(
                tenant_id=TENANT, project_id=PROJECT, limit=1, offset=1
            )
        ] == ["evt-2"]
        assert (
            repository.list_for_project(tenant_id=TENANT, project_id=PROJECT, limit=1, offset=3)
            == ()
        )
        assert [
            event.id
            for event in repository.list_for_project(
                tenant_id=TENANT, project_id=OTHER_PROJECT, limit=10
            )
        ] == ["evt-other-project"]
        assert (
            repository.list_for_project(tenant_id=TENANT, project_id="missing-project", limit=10)
            == ()
        )
        assert [
            event.id
            for event in repository.list_for_project(
                tenant_id=OTHER_TENANT, project_id=PROJECT, limit=10
            )
        ] == ["evt-other-tenant"]
        assert (
            repository.list_for_project(tenant_id=OTHER_TENANT, project_id=OTHER_PROJECT, limit=10)
            == ()
        )

        stored = connection.execute(
            "SELECT event_type, action, payload FROM audit_events WHERE id = 'evt-3'"
        ).fetchone()
        assert stored is not None
        assert str(stored["event_type"]) == "advisor.evaluate"
        assert str(stored["action"]) == "advisor.evaluate"
        assert json.loads(str(stored["payload"])) == {
            "verdict_id": "verdict-2",
            "nested": {"b": 2, "a": 1},
        }
    finally:
        connection.close()


def test_audit_event_defaults_id_and_timestamp_and_is_append_only(tmp_path: Path) -> None:
    connection = _connection(tmp_path)
    try:
        repository = SqliteAuditEventRepository(connection)
        event = AuditEvent(
            tenant_id=TENANT,
            project_id=PROJECT,
            actor="local-user",
            action="advisor.evaluate",
            subject_type="verdict",
            subject_id="verdict-1",
        )
        repository.append(event)

        assert event.id
        assert event.created_at.tzinfo is not None
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "UPDATE audit_events SET actor = 'changed' WHERE id = ?", (event.id,)
            )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute("DELETE FROM audit_events WHERE id = ?", (event.id,))
        assert [row[0] for row in connection.execute("SELECT id FROM audit_events").fetchall()] == [
            event.id
        ]
    finally:
        connection.close()


def test_audit_append_writes_created_at_in_canonical_utc_text(tmp_path: Path) -> None:
    connection = _connection(tmp_path)
    try:
        repository = SqliteAuditEventRepository(connection)
        cases = (
            ("naive", datetime(2026, 1, 2, 3, 4, 5), "2026-01-02T03:04:05.000000+00:00"),
            (
                "offset",
                datetime(2026, 1, 2, 5, 4, 5, tzinfo=timezone(timedelta(hours=2))),
                "2026-01-02T03:04:05.000000+00:00",
            ),
            (
                "utc",
                datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
                "2026-01-02T03:04:05.000000+00:00",
            ),
            (
                "micro",
                datetime(2026, 1, 2, 3, 4, 5, 123456, tzinfo=UTC),
                "2026-01-02T03:04:05.123456+00:00",
            ),
        )
        for event_id, created_at, expected in cases:
            repository.append(_event(event_id, created_at=created_at))
            stored = connection.execute(
                "SELECT created_at FROM audit_events WHERE id = ?", (event_id,)
            ).fetchone()
            assert stored is not None
            assert str(stored[0]) == expected
    finally:
        connection.close()


def test_audit_event_rejects_non_serializable_payload_without_insert(tmp_path: Path) -> None:
    connection = _connection(tmp_path)
    try:
        repository = SqliteAuditEventRepository(connection)

        with pytest.raises(AuditValidationError):
            repository.append(_event(payload={"bad": object()}))

        assert repository.list_for_project(tenant_id=TENANT, project_id=PROJECT) == ()
    finally:
        connection.close()


def test_audit_list_reads_legacy_rows_with_defaults(tmp_path: Path) -> None:
    connection = _connection(tmp_path)
    try:
        connection.execute(
            """
            INSERT INTO audit_events (id, tenant_id, project_id, event_type, payload, created_at)
            VALUES ('legacy-1', ?, ?, 'startup', '{}', ?)
            """,
            (TENANT, PROJECT, utc_time().isoformat()),
        )
        events = SqliteAuditEventRepository(connection).list_for_project(
            tenant_id=TENANT, project_id=PROJECT
        )
        assert [event.id for event in events] == ["legacy-1"]
        assert events[0].action == "startup"
        assert events[0].actor != ""
        assert events[0].subject_type != ""
        assert events[0].subject_id != ""
    finally:
        connection.close()
