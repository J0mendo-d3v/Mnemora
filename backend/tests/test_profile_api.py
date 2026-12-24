"""HTTP tests for project profiles: effective defaults and guarded updates."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from advisor_api_support import audit_rows, row_count
from mnemora.api import create_app
from mnemora.config.settings import Settings

PROFILE_PATH = "/v1/projects/proj-1/profile"


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def test_get_profile_returns_effective_default_with_stored_false(
    client: TestClient, tmp_settings: Settings
) -> None:
    response = client.get(PROFILE_PATH)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["tenant_id"] == "default"
    assert body["project_id"] == "proj-1"
    assert body["profile_version"] == 1
    assert body["advisor_mode"] == "assisted_decision"
    assert body["external_models_allowed"] is False
    assert body["context_budget_bytes"] == 32768
    assert body["default_state_filter"] == "ACTIVE"
    assert body["channels"] == {"lexical": True, "semantic": False, "code": True}
    assert body["rrf"]["k"] == 60
    assert body["rrf"]["weights"] == {"lexical": 1.0, "semantic": 1.0, "code": 1.0}
    assert body["stored"] is False
    assert row_count(tmp_settings, "advisor_project_profiles") == 0


def test_put_profile_increments_version_and_writes_audit_event(
    client: TestClient, tmp_settings: Settings
) -> None:
    first = client.put(PROFILE_PATH, json={"context_budget_bytes": 4096})
    assert first.status_code == 200, first.text
    first_body = first.json()
    assert first_body["profile_version"] == 1
    assert first_body["stored"] is True
    assert first_body["context_budget_bytes"] == 4096

    second = client.put(
        PROFILE_PATH,
        json={
            "context_budget_bytes": 8192,
            "channels": {"lexical": True, "semantic": False, "code": False},
        },
    )
    assert second.status_code == 200, second.text
    second_body = second.json()
    assert second_body["profile_version"] == 2
    assert second_body["context_budget_bytes"] == 8192
    assert second_body["channels"]["code"] is False
    assert row_count(tmp_settings, "advisor_project_profiles") == 1

    fetched = client.get(PROFILE_PATH)
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["profile_version"] == 2
    assert fetched.json()["stored"] is True
    assert fetched.json()["context_budget_bytes"] == 8192

    events = audit_rows(tmp_settings)
    assert [event["action"] for event in events] == [
        "advisor.profile_updated",
        "advisor.profile_updated",
    ]
    assert [event["subject_type"] for event in events] == ["advisor_profile"] * 2
    assert [event["actor"] for event in events] == ["api-user"] * 2
    assert "profile_version" in events[0]["payload"]
    assert "content" not in events[0]["payload"]


def test_put_profile_rejects_autonomous_mode_without_writes(
    client: TestClient, tmp_settings: Settings
) -> None:
    response = client.put(PROFILE_PATH, json={"advisor_mode": "autonomous_decision"})

    assert response.status_code == 422, response.text
    assert response.json() == {"detail": "autonomous_decision is not available in this phase"}
    assert row_count(tmp_settings, "advisor_project_profiles") == 0
    assert audit_rows(tmp_settings) == []


def test_put_profile_rejects_external_models_without_writes(
    client: TestClient, tmp_settings: Settings
) -> None:
    response = client.put(PROFILE_PATH, json={"external_models_allowed": True})

    assert response.status_code == 422, response.text
    assert set(response.json()) == {"detail"}
    assert "external_models_allowed must be False in this phase" in response.json()["detail"]
    assert row_count(tmp_settings, "advisor_project_profiles") == 0
    assert audit_rows(tmp_settings) == []


@pytest.mark.parametrize(
    "body",
    [
        {"context_budget_bytes": 2047},
        {"context_budget_bytes": 131073},
        {"default_state_filter": "DELETED"},
        {"default_state_filter": "DEPRECATED"},
        {"rrf": {"k": 0}},
        {"unexpected_field": True},
    ],
)
def test_put_profile_validation_errors_return_422_without_writes(
    client: TestClient, tmp_settings: Settings, body: dict[str, object]
) -> None:
    response = client.put(PROFILE_PATH, json=body)

    assert response.status_code == 422, response.text
    assert set(response.json()) == {"detail"}
    assert isinstance(response.json()["detail"], str)
    assert row_count(tmp_settings, "advisor_project_profiles") == 0
    assert audit_rows(tmp_settings) == []
