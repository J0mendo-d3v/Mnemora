"""HTTP tests for the process auditor endpoints (P1, S2, S9, S13, S19)."""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from mnemora.api import create_app
from mnemora.api.auth import HUMAN_CREDENTIAL_REQUIRED_DETAIL
from mnemora.config.settings import Settings
from mnemora.process_audit import (
    MAX_PROCESS_AUDIT_REQUEST_BYTES,
    MAX_WARNINGS_PER_SESSION,
)
from process_audit_support import (
    OTHER_PROJECT,
    OTHER_TENANT,
    PROJECT,
    open_database,
)

API_TOKEN = "fixture-api-token-1234"
HUMAN_TOKEN = "fixture-human-token-1234"
PREFIX = "/v1/audit/process"


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _finding_body(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "project_id": PROJECT,
        "rule_id": "coverage.missing_status",
        "location": "odd/tasks/process-auditor.md",
        "severity": "major",
        "confidence": "high",
        "finding_class": "coverage",
        "specification_ids": ["S3", "S19"],
        "evidence_refs": [{"kind": "task", "ref": "odd/tasks/process-auditor.md"}],
    }
    base.update(overrides)
    return base


def _record(client: TestClient, **overrides: object):
    return client.post(f"{PREFIX}/findings", json=_finding_body(**overrides))


def _transition(
    client: TestClient,
    finding_id: str,
    *,
    status: str,
    actor_kind: str = "orchestrator",
    reason: str = "",
    evidence_ref: str | None = None,
    headers: dict[str, str] | None = None,
    project_id: str = PROJECT,
):
    body: dict[str, object] = {
        "project_id": project_id,
        "status": status,
        "actor_kind": actor_kind,
        "reason": reason,
        "evidence_ref": evidence_ref,
    }
    return client.post(f"{PREFIX}/findings/{finding_id}/transition", json=body, headers=headers)


def _pending_body(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "project_id": PROJECT,
        "key": "pending-key-1",
        "title": "Apply migration 0026",
        "source": "unapplied_migration",
    }
    base.update(overrides)
    return base


def _count(settings: Settings, table: str) -> int:
    connection = open_database(settings.database_path)
    try:
        return int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
    finally:
        connection.close()


def test_record_finding_is_idempotent_and_bounded(
    client: TestClient, tmp_settings: Settings
) -> None:
    first = _record(client)
    assert first.status_code == 200, first.text
    payload = first.json()
    assert payload["created"] is True
    assert payload["duplicate"] is False
    assert payload["reverted"] is False
    assert payload["escalation"] is None
    finding = payload["finding"]
    assert finding["status"] == "open"
    assert finding["stable_key"] == "coverage.missing_status#odd/tasks/process-auditor.md"
    assert finding["evidence_refs"] == [{"kind": "task", "ref": "odd/tasks/process-auditor.md"}]
    assert finding["specification_ids"] == ["S3", "S19"]
    assert finding["shown_count"] == 0
    assert _count(tmp_settings, "process_audit_findings") == 1

    replay = _record(client)
    assert replay.status_code == 200, replay.text
    assert replay.json()["created"] is False
    assert replay.json()["duplicate"] is True
    assert replay.json()["finding"]["finding_id"] == finding["finding_id"]
    assert _count(tmp_settings, "process_audit_findings") == 1

    for bad_body in (
        _finding_body(evidence_refs=[]),
        _finding_body(
            evidence_refs=[
                {"kind": "task", "ref": f"odd/tasks/item-{index}.md"} for index in range(9)
            ]
        ),
        _finding_body(evidence_refs=[{"kind": "task", "ref": "text with spaces"}]),
        _finding_body(evidence_refs=[{"kind": "conversation", "ref": "x"}]),
        _finding_body(severity="critical"),
        _finding_body(confidence="certain"),
        _finding_body(finding_class="opinion"),
        _finding_body(rule_id="Not A Rule"),
        _finding_body(specification_ids=["has space"]),
        _finding_body(unknown_field="x"),
    ):
        response = client.post(f"{PREFIX}/findings", json=bad_body)
        assert response.status_code == 422, response.text
    assert _count(tmp_settings, "process_audit_findings") == 1

    foreign = client.post(f"{PREFIX}/findings", json=_finding_body(tenant_id=OTHER_TENANT))
    assert foreign.status_code == 403, foreign.text
    assert foreign.json() == {"detail": "tenant not allowed"}
    foreign_query = client.get(
        f"{PREFIX}/findings", params={"project_id": PROJECT, "tenant_id": OTHER_TENANT}
    )
    assert foreign_query.status_code == 403


def test_list_findings_applies_filters_and_page_bound(client: TestClient) -> None:
    assert _record(client, location="odd/a.md", severity="blocker").status_code == 200
    assert (
        _record(client, location="odd/b.md", finding_class="security", severity="minor").status_code
        == 200
    )
    assert (
        _record(
            client,
            rule_id="coverage.other_rule",
            location="odd/c.md",
            severity="major",
        ).status_code
        == 200
    )

    everything = client.get(f"{PREFIX}/findings", params={"project_id": PROJECT})
    assert everything.status_code == 200, everything.text
    body = everything.json()
    assert body["project_id"] == PROJECT
    assert body["total"] == 3
    assert len(body["findings"]) == 3
    assert body["truncated"] is False

    page = client.get(f"{PREFIX}/findings", params={"project_id": PROJECT, "limit": 2})
    assert len(page.json()["findings"]) == 2
    assert page.json()["truncated"] is True

    blockers = client.get(
        f"{PREFIX}/findings",
        params={"project_id": PROJECT, "severity": "blocker"},
    ).json()
    assert len(blockers["findings"]) == 1
    assert blockers["findings"][0]["location"] == "odd/a.md"

    security = client.get(
        f"{PREFIX}/findings",
        params={"project_id": PROJECT, "finding_class": "security"},
    ).json()
    assert len(security["findings"]) == 1
    assert security["findings"][0]["location"] == "odd/b.md"

    by_rule = client.get(
        f"{PREFIX}/findings",
        params={"project_id": PROJECT, "rule_id": "coverage.other_rule"},
    ).json()
    assert len(by_rule["findings"]) == 1

    finding_id = body["findings"][0]["finding_id"]
    by_id = client.get(
        f"{PREFIX}/findings",
        params={"project_id": PROJECT, "finding_id": finding_id},
    ).json()
    assert len(by_id["findings"]) == 1
    assert by_id["findings"][0]["finding_id"] == finding_id

    acknowledged = client.get(
        f"{PREFIX}/findings",
        params={"project_id": PROJECT, "status": "acknowledged"},
    ).json()
    assert acknowledged["findings"] == []

    other_project = client.get(f"{PREFIX}/findings", params={"project_id": OTHER_PROJECT}).json()
    assert other_project["findings"] == []

    assert (
        client.get(f"{PREFIX}/findings", params={"project_id": PROJECT, "limit": 51}).status_code
        == 422
    )
    assert (
        client.get(f"{PREFIX}/findings", params={"project_id": PROJECT, "limit": 0}).status_code
        == 422
    )
    assert client.get(f"{PREFIX}/findings").status_code == 422


def test_transition_route_enforces_lifecycle_and_bounds(client: TestClient) -> None:
    created = _record(client)
    finding_id = created.json()["finding"]["finding_id"]

    corrected = _transition(
        client,
        finding_id,
        status="corrected",
        actor_kind="check",
        evidence_ref="test:tests/test_process_audit_api.py",
    )
    assert corrected.status_code == 200, corrected.text
    body = corrected.json()
    assert body["finding"]["status"] == "corrected"
    assert body["event"]["from_status"] == "open"
    assert body["event"]["to_status"] == "corrected"
    assert body["event"]["actor_kind"] == "check"
    assert body["event"]["evidence_ref"] == "test:tests/test_process_audit_api.py"

    missing_evidence = _transition(client, finding_id, status="corrected", actor_kind="check")
    assert missing_evidence.status_code == 409, missing_evidence.text

    second = _record(client, location="odd/other.md").json()["finding"]["finding_id"]
    model_actor = _transition(client, second, status="acknowledged", actor_kind="model")
    assert model_actor.status_code == 409, model_actor.text
    assert "model" in model_actor.json()["detail"]

    waive_orchestrator = _transition(
        client, second, status="waived", actor_kind="orchestrator", reason="not a person"
    )
    assert waive_orchestrator.status_code == 409, waive_orchestrator.text

    missing = _transition(client, "pf-none", status="acknowledged")
    assert missing.status_code == 404, missing.text

    protected = _record(client, finding_class="security", location="backend/src/secret.py").json()[
        "finding"
    ]["finding_id"]
    protected_disprove = _transition(
        client,
        protected,
        status="disproven",
        actor_kind="orchestrator",
        evidence_ref="record:contradiction",
    )
    assert protected_disprove.status_code == 409, protected_disprove.text

    bad_evidence = _transition(
        client,
        second,
        status="disproven",
        actor_kind="person",
        evidence_ref="has a space",
    )
    assert bad_evidence.status_code == 422, bad_evidence.text


def test_transition_and_pending_waive_require_the_human_credential(
    tmp_path,
) -> None:
    settings = Settings(
        database_path=tmp_path / "auth.db",
        sqlite_busy_timeout_ms=1000,
        api_token=API_TOKEN,
        human_token=HUMAN_TOKEN,
    )
    app = create_app(settings)
    bearer = {"Authorization": f"Bearer {API_TOKEN}"}
    human = {**bearer, "X-Mnemora-Human": HUMAN_TOKEN}
    wrong_human = {**bearer, "X-Mnemora-Human": "wrong-human-token-value"}
    with TestClient(app, base_url="http://127.0.0.1") as client:
        created = client.post(
            f"{PREFIX}/findings",
            json=_finding_body(finding_class="security", location="backend/src/secret.py"),
            headers=bearer,
        )
        assert created.status_code == 200, created.text
        finding_id = created.json()["finding"]["finding_id"]

        assert (
            _transition(
                client,
                finding_id,
                status="waived",
                actor_kind="person",
                reason="accepted risk",
                headers=bearer,
            ).status_code
            == 403
        )
        wrong = _transition(
            client,
            finding_id,
            status="waived",
            actor_kind="person",
            reason="accepted risk",
            headers=wrong_human,
        )
        assert wrong.status_code == 403
        assert wrong.json() == {"detail": HUMAN_CREDENTIAL_REQUIRED_DETAIL}

        waived = _transition(
            client,
            finding_id,
            status="waived",
            actor_kind="person",
            reason="accepted risk",
            headers=human,
        )
        assert waived.status_code == 200, waived.text
        assert waived.json()["finding"]["status"] == "waived"

        second = client.post(
            f"{PREFIX}/findings",
            json=_finding_body(finding_class="security", location="backend/src/other.py"),
            headers=bearer,
        ).json()["finding"]["finding_id"]
        disproved = _transition(
            client,
            second,
            status="disproven",
            actor_kind="person",
            evidence_ref="record:contradiction",
            headers=human,
        )
        assert disproved.status_code == 200, disproved.text
        assert disproved.json()["finding"]["status"] == "disproven"

        pending = client.post(f"{PREFIX}/pending", json=_pending_body(), headers=bearer)
        assert pending.status_code == 200, pending.text
        pending_id = pending.json()["item"]["pending_id"]
        waive_body = {
            "project_id": PROJECT,
            "waived_by": "reviewer",
            "waiver_reason": "accepted until next release",
        }
        assert (
            client.post(
                f"{PREFIX}/pending/{pending_id}/waive",
                json=waive_body,
                headers=bearer,
            ).status_code
            == 403
        )
        waived_pending = client.post(
            f"{PREFIX}/pending/{pending_id}/waive", json=waive_body, headers=human
        )
        assert waived_pending.status_code == 200, waived_pending.text
        assert waived_pending.json()["waived_by"] == "reviewer"


def test_pending_routes_add_list_close_and_waive(
    client: TestClient, tmp_settings: Settings
) -> None:
    added = client.post(f"{PREFIX}/pending", json=_pending_body())
    assert added.status_code == 200, added.text
    body = added.json()
    assert body["created"] is True
    item = body["item"]
    assert item["key"] == "pending-key-1"
    assert item["title"] == "Apply migration 0026"
    assert item["source"] == "unapplied_migration"
    assert item["backoff_stage"] == 0
    assert item["closed_at"] is None
    assert _count(tmp_settings, "process_audit_pending") == 1

    replay = client.post(f"{PREFIX}/pending", json=_pending_body())
    assert replay.status_code == 200, replay.text
    assert replay.json()["created"] is False
    assert replay.json()["item"]["pending_id"] == item["pending_id"]
    assert _count(tmp_settings, "process_audit_pending") == 1

    due = client.get(f"{PREFIX}/pending", params={"project_id": PROJECT})
    assert due.status_code == 200, due.text
    due_body = due.json()
    assert due_body["project_id"] == PROJECT
    assert [entry["pending_id"] for entry in due_body["due"]] == [item["pending_id"]]
    assert due_body["digest"] == []
    assert due_body["truncated"] is False

    closed = client.post(
        f"{PREFIX}/pending/{item['pending_id']}/close",
        json={"project_id": PROJECT, "closure_ref": "commit:abc123"},
    )
    assert closed.status_code == 200, closed.text
    assert closed.json()["closure_ref"] == "commit:abc123"
    assert closed.json()["closed_at"] is not None

    assert (
        client.post(
            f"{PREFIX}/pending/{item['pending_id']}/close",
            json={"project_id": PROJECT, "closure_ref": "commit:def456"},
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"{PREFIX}/pending/{item['pending_id']}/waive",
            json={
                "project_id": PROJECT,
                "waived_by": "reviewer",
                "waiver_reason": "reason",
            },
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"{PREFIX}/pending/pp-none/close",
            json={"project_id": PROJECT, "closure_ref": "commit:abc123"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"{PREFIX}/pending/{item['pending_id']}/close",
            json={"project_id": OTHER_PROJECT, "closure_ref": "commit:abc123"},
        ).status_code
        == 404
    )

    for bad_body in (
        _pending_body(key="has space"),
        _pending_body(title=""),
        _pending_body(title="t" * 201),
        _pending_body(title="line\nbreak"),
        _pending_body(source="rumor"),
        _pending_body(unknown_field="x"),
    ):
        assert client.post(f"{PREFIX}/pending", json=bad_body).status_code == 422
    assert (
        client.post(
            f"{PREFIX}/pending/{item['pending_id']}/close",
            json={"project_id": PROJECT, "closure_ref": "has space"},
        ).status_code
        == 422
    )
    assert client.get(f"{PREFIX}/pending", params={"project_id": OTHER_PROJECT}).json()["due"] == []


def test_stats_route_returns_per_rule_counts(client: TestClient, tmp_settings: Settings) -> None:
    first = _record(client, rule_id="coverage.missing_status", location="odd/a.md").json()[
        "finding"
    ]
    second = _record(client, rule_id="coverage.missing_status", location="odd/b.md").json()[
        "finding"
    ]
    third = _record(client, rule_id="tier.unreviewed_unit", location="odd/c.md").json()["finding"]

    connection = open_database(tmp_settings.database_path)
    try:
        connection.execute(
            "UPDATE process_audit_findings SET shown_count = 2 WHERE id = ?",
            (first["finding_id"],),
        )
    finally:
        connection.close()

    assert _transition(client, second["finding_id"], status="acknowledged").status_code == 200
    assert (
        _transition(
            client,
            third["finding_id"],
            status="waived",
            actor_kind="person",
            reason="accepted risk",
        ).status_code
        == 200
    )

    report = client.get(f"{PREFIX}/stats", params={"project_id": PROJECT})
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["project_id"] == PROJECT
    by_rule = {row["rule_id"]: row for row in body["rules"]}
    assert set(by_rule) == {"coverage.missing_status", "tier.unreviewed_unit"}
    assert by_rule["coverage.missing_status"] == {
        "rule_id": "coverage.missing_status",
        "shown": 2,
        "acknowledged": 1,
        "waived": 0,
        "later_disproven": 0,
    }
    assert by_rule["tier.unreviewed_unit"] == {
        "rule_id": "tier.unreviewed_unit",
        "shown": 0,
        "acknowledged": 0,
        "waived": 1,
        "later_disproven": 0,
    }

    filtered = client.get(
        f"{PREFIX}/stats",
        params={"project_id": PROJECT, "rule_id": "tier.unreviewed_unit"},
    ).json()
    assert [row["rule_id"] for row in filtered["rules"]] == ["tier.unreviewed_unit"]

    assert client.get(f"{PREFIX}/stats", params={"project_id": OTHER_PROJECT}).json()["rules"] == []
    assert (
        client.get(
            f"{PREFIX}/stats",
            params={"project_id": PROJECT, "rule_id": "Not A Rule"},
        ).status_code
        == 422
    )


def test_process_audit_routes_require_bearer_token_when_configured(tmp_path) -> None:
    settings = Settings(
        database_path=tmp_path / "auth.db",
        sqlite_busy_timeout_ms=1000,
        api_token=API_TOKEN,
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        requests = (
            ("get", f"{PREFIX}/findings", {"params": {"project_id": PROJECT}}),
            ("post", f"{PREFIX}/findings", {"json": _finding_body()}),
            (
                "post",
                f"{PREFIX}/findings/pf-1/transition",
                {"json": {"project_id": PROJECT, "status": "open", "actor_kind": "check"}},
            ),
            ("get", f"{PREFIX}/pending", {"params": {"project_id": PROJECT}}),
            ("post", f"{PREFIX}/pending", {"json": _pending_body()}),
            (
                "post",
                f"{PREFIX}/pending/pp-1/close",
                {"json": {"project_id": PROJECT, "closure_ref": "commit:abc"}},
            ),
            (
                "post",
                f"{PREFIX}/pending/pp-1/waive",
                {
                    "json": {
                        "project_id": PROJECT,
                        "waived_by": "reviewer",
                        "waiver_reason": "reason",
                    }
                },
            ),
            ("get", f"{PREFIX}/stats", {"params": {"project_id": PROJECT}}),
        )
        for method, path, kwargs in requests:
            response = client.request(method, path, **kwargs)
            assert response.status_code == 401, (path, response.text)
            assert response.json() == {"detail": "authentication required"}

        authorized = client.get(
            f"{PREFIX}/findings",
            params={"project_id": PROJECT},
            headers={"Authorization": f"Bearer {API_TOKEN}"},
        )
        assert authorized.status_code == 200, authorized.text


def test_process_audit_request_bodies_are_bounded(client: TestClient) -> None:
    oversized = b'{"padding":"' + b"x" * (MAX_PROCESS_AUDIT_REQUEST_BYTES + 16) + b'"}'
    for path in (f"{PREFIX}/findings", f"{PREFIX}/pending"):
        response = client.post(
            path,
            content=oversized,
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == 413, (path, response.text)
        assert response.json() == {"detail": "request body too large"}

    long_reason = "r" * 501
    created = _record(client).json()["finding"]["finding_id"]
    response = client.post(
        f"{PREFIX}/findings/{created}/transition",
        json={
            "project_id": PROJECT,
            "status": "acknowledged",
            "actor_kind": "orchestrator",
            "reason": long_reason,
        },
    )
    assert response.status_code == 422, response.text

    max_size_body = _finding_body(
        location="odd/tasks/largest.md",
        specification_ids=[f"S{index}" for index in range(16)],
        evidence_refs=[
            {"kind": "task", "ref": f"odd/tasks/{'a' * 200}-{index}.md"} for index in range(8)
        ],
    )
    serialized = len(json.dumps(max_size_body).encode("utf-8"))
    assert serialized < MAX_PROCESS_AUDIT_REQUEST_BYTES
    assert client.post(f"{PREFIX}/findings", json=max_size_body).status_code == 200
    too_many = _finding_body(
        location="odd/tasks/too-many.md",
        evidence_refs=[{"kind": "task", "ref": f"odd/tasks/ref-{index}.md"} for index in range(9)],
    )
    assert client.post(f"{PREFIX}/findings", json=too_many).status_code == 422


def test_display_budget_bound_is_declared() -> None:
    assert MAX_WARNINGS_PER_SESSION == 5
