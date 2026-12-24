"""HTTP tests for advisor evaluation, verdict lookup and decisions (T5, S10)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from advisor_api_support import (
    evaluate_payload,
    row_count,
    seed_advisor_corpus,
    seed_foreign_verdict,
)
from mnemora.api import create_app
from mnemora.config.settings import Settings

DICTAMEN_FIELDS = {
    "question",
    "context_and_constraints",
    "alternatives_considered",
    "evidence_and_sources",
    "evaluation_and_risks",
    "recommendation",
    "confidence",
    "authority_required",
    "intervention_level",
    "pip_version",
    "effective_config",
    "context_hash",
    "generator_id",
    "generator_version",
}


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def test_evaluate_without_alternatives_returns_full_dictamen(
    client: TestClient, tmp_settings: Settings
) -> None:
    seed_advisor_corpus(tmp_settings)
    body = evaluate_payload(alternatives=[])

    response = client.post("/v1/advisor/evaluate", json=body)

    assert response.status_code == 200, response.text
    payload = response.json()
    assert set(payload) == {
        "verdict_id",
        "status",
        "dictamen",
        "intervention_level",
        "context_hash",
        "citations",
        "pip_version",
        "generator_id",
        "generator_version",
        "context_diagnostics_unavailable",
        "diagnostics",
    }
    assert payload["status"] == "PROPOSED"
    assert payload["context_diagnostics_unavailable"] is False
    assert payload["intervention_level"] == "OBSERVATION"
    assert len(payload["context_hash"]) == 64
    assert payload["pip_version"] == 1
    assert payload["generator_id"] == "rule-based"
    assert payload["generator_version"] == "1"
    dictamen = payload["dictamen"]
    assert set(dictamen) == DICTAMEN_FIELDS
    assert dictamen["question"] == body["question"]
    assert dictamen["alternatives_considered"] == []
    assert dictamen["confidence"] == "LOW"
    assert dictamen["authority_required"] == "USER"
    assert dictamen["intervention_level"] == "OBSERVATION"
    assert dictamen["recommendation"].startswith("gather evidence before deciding")
    assert "alternatives" in dictamen["recommendation"]
    assert payload["citations"]
    assert {"citation_id", "kind", "label", "locator"} == set(payload["citations"][0])
    diagnostics = payload["diagnostics"]
    assert {"channels_unavailable", "scope_violations_dropped", "truncated"} <= set(diagnostics)
    assert "semantic" in {item["channel"] for item in diagnostics["channels_unavailable"]}
    assert diagnostics["scope_violations_dropped"] == 0
    assert diagnostics["truncated"] is False
    assert diagnostics["dropped_items"] == 0


def test_evaluate_survives_missing_last_build_capture(
    client: TestClient, tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_advisor_corpus(tmp_settings)

    def fail_last_result(self: object) -> object:
        del self
        raise RuntimeError("context build result unavailable")

    monkeypatch.setattr(
        "mnemora.api.dependencies.CapturingContextBuilder.require_last_result",
        fail_last_result,
    )

    response = client.post("/v1/advisor/evaluate", json=evaluate_payload())

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["diagnostics"] is None
    assert payload["context_diagnostics_unavailable"] is True
    assert payload["citations"]
    assert row_count(tmp_settings, "advisor_verdicts") == 1
    assert row_count(tmp_settings, "audit_events") == 1


def test_evaluate_with_alternative_recommends_leader(
    client: TestClient, tmp_settings: Settings
) -> None:
    seed_advisor_corpus(tmp_settings)

    response = client.post("/v1/advisor/evaluate", json=evaluate_payload())

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["intervention_level"] == "OBSERVATION"
    alternatives = payload["dictamen"]["alternatives_considered"]
    assert len(alternatives) == 1
    assert alternatives[0]["alternative_id"] == "a1"
    assert alternatives[0]["supporting_evidence_refs"]
    assert payload["dictamen"]["recommendation"].startswith("recommend a1")


@pytest.mark.parametrize("impact", ["HIGH", "IRREVERSIBLE", "LEGAL", "PRIVACY", "SECURITY"])
def test_evaluate_escalating_impact_forces_escalation(
    client: TestClient, tmp_settings: Settings, impact: str
) -> None:
    seed_advisor_corpus(tmp_settings)

    response = client.post("/v1/advisor/evaluate", json=evaluate_payload(impact=impact))

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["intervention_level"] == "ESCALATION"
    assert payload["dictamen"]["intervention_level"] == "ESCALATION"
    assert payload["dictamen"]["authority_required"] == "USER"


def test_evaluate_contradicting_memory_raises_objection(
    client: TestClient, tmp_settings: Settings
) -> None:
    seed_advisor_corpus(tmp_settings, contradiction=True)

    response = client.post("/v1/advisor/evaluate", json=evaluate_payload())

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["intervention_level"] == "OBJECTION"
    assert payload["dictamen"]["intervention_level"] == "OBJECTION"
    evaluation = payload["dictamen"]["alternatives_considered"][0]
    assert evaluation["opposing_evidence_refs"]
    assert any("opposing evidence" in risk for risk in evaluation["risks"])


def test_evaluate_is_deterministic_for_identical_inputs(
    client: TestClient, tmp_settings: Settings
) -> None:
    seed_advisor_corpus(tmp_settings)

    first = client.post("/v1/advisor/evaluate", json=evaluate_payload())
    second = client.post("/v1/advisor/evaluate", json=evaluate_payload())

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    first_body = first.json()
    second_body = second.json()
    assert first_body["verdict_id"] != second_body["verdict_id"]
    assert first_body["dictamen"] == second_body["dictamen"]
    assert first_body["context_hash"] == second_body["context_hash"]
    assert first_body["generator_id"] == second_body["generator_id"]
    assert first_body["generator_version"] == second_body["generator_version"]


def test_verdict_is_retrievable_and_listed(client: TestClient, tmp_settings: Settings) -> None:
    seed_advisor_corpus(tmp_settings)
    evaluated = client.post("/v1/advisor/evaluate", json=evaluate_payload())
    assert evaluated.status_code == 200, evaluated.text
    payload = evaluated.json()
    verdict_id = payload["verdict_id"]

    retrieved = client.get(f"/v1/advisor/verdicts/{verdict_id}", params={"project_id": "proj-1"})
    assert retrieved.status_code == 200, retrieved.text
    verdict = retrieved.json()
    assert verdict["id"] == verdict_id
    assert verdict["status"] == "PROPOSED"
    assert verdict["dictamen"] == payload["dictamen"]
    assert verdict["context_hash"] == payload["context_hash"]
    assert verdict["intervention_level"] == payload["intervention_level"]
    assert verdict["pip_version"] == payload["pip_version"]

    listed = client.get("/v1/advisor/verdicts", params={"project_id": "proj-1"})
    assert listed.status_code == 200, listed.text
    listed_body = listed.json()
    assert [item["id"] for item in listed_body["results"]] == [verdict_id]
    assert listed_body["limit"] == 20
    assert listed_body["offset"] == 0

    filtered = client.get(
        "/v1/advisor/verdicts",
        params={"project_id": "proj-1", "status": "ACCEPTED"},
    )
    assert filtered.status_code == 200, filtered.text
    assert filtered.json()["results"] == []

    proposed = client.get(
        "/v1/advisor/verdicts",
        params={"project_id": "proj-1", "status": "PROPOSED"},
    )
    assert proposed.status_code == 200, proposed.text
    assert [item["id"] for item in proposed.json()["results"]] == [verdict_id]


def test_verdict_list_filters_status_paginates_and_caps_offset(
    client: TestClient, tmp_settings: Settings
) -> None:
    seed_advisor_corpus(tmp_settings)
    evaluated = [client.post("/v1/advisor/evaluate", json=evaluate_payload()) for _ in range(3)]
    assert all(response.status_code == 200 for response in evaluated)
    ids = [response.json()["verdict_id"] for response in evaluated]
    accepted = client.post(
        f"/v1/advisor/verdicts/{ids[0]}/decision",
        params={"project_id": "proj-1"},
        json={"outcome": "ACCEPT", "reason": "evidence is sufficient"},
    )
    assert accepted.status_code == 200, accepted.text

    first = client.get(
        "/v1/advisor/verdicts", params={"project_id": "proj-1", "limit": 2, "offset": 0}
    )
    assert first.status_code == 200, first.text
    first_body = first.json()
    assert first_body["total"] == 3
    assert len(first_body["results"]) == 2
    second = client.get(
        "/v1/advisor/verdicts", params={"project_id": "proj-1", "limit": 2, "offset": 2}
    )
    assert second.status_code == 200, second.text
    second_body = second.json()
    assert second_body["total"] == 3
    assert len(second_body["results"]) == 1
    page_ids = [item["id"] for item in first_body["results"] + second_body["results"]]
    assert sorted(page_ids) == sorted(ids)

    filtered = client.get(
        "/v1/advisor/verdicts",
        params={"project_id": "proj-1", "status": "PROPOSED"},
    )
    assert filtered.status_code == 200, filtered.text
    filtered_body = filtered.json()
    assert filtered_body["total"] == 2
    assert sorted(item["id"] for item in filtered_body["results"]) == sorted(ids[1:])

    at_cap = client.get("/v1/advisor/verdicts", params={"project_id": "proj-1", "offset": 10_000})
    assert at_cap.status_code == 200, at_cap.text
    assert at_cap.json()["results"] == []
    above_cap = client.get(
        "/v1/advisor/verdicts", params={"project_id": "proj-1", "offset": 10_001}
    )
    assert above_cap.status_code == 422, above_cap.text
    assert set(above_cap.json()) == {"detail"}


def test_verdict_list_is_scoped_by_tenant_and_project(
    client: TestClient, tmp_settings: Settings
) -> None:
    seed_advisor_corpus(tmp_settings)
    own = client.post("/v1/advisor/evaluate", json=evaluate_payload())
    assert own.status_code == 200, own.text
    own_id = own.json()["verdict_id"]
    seed_foreign_verdict(tmp_settings, tenant_id="other-tenant", project_id="proj-1")
    seed_foreign_verdict(tmp_settings, tenant_id="default", project_id="proj-2")

    listed = client.get("/v1/advisor/verdicts", params={"project_id": "proj-1"})

    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["total"] == 1
    assert [item["id"] for item in body["results"]] == [own_id]


def test_decision_accept_once_then_second_decision_conflicts(
    client: TestClient, tmp_settings: Settings
) -> None:
    seed_advisor_corpus(tmp_settings)
    verdict_id = client.post("/v1/advisor/evaluate", json=evaluate_payload()).json()["verdict_id"]

    accepted = client.post(
        f"/v1/advisor/verdicts/{verdict_id}/decision",
        params={"project_id": "proj-1"},
        json={"outcome": "ACCEPT", "reason": "evidence is sufficient"},
    )

    assert accepted.status_code == 200, accepted.text
    decision = accepted.json()
    assert decision["outcome"] == "ACCEPT"
    assert decision["verdict_id"] == verdict_id
    assert decision["decided_by"] == "api-user"
    assert decision["reason"] == "evidence is sufficient"
    assert decision["project_id"] == "proj-1"
    assert row_count(tmp_settings, "advisor_decisions") == 1

    retrieved = client.get(f"/v1/advisor/verdicts/{verdict_id}", params={"project_id": "proj-1"})
    assert retrieved.json()["status"] == "ACCEPTED"

    second = client.post(
        f"/v1/advisor/verdicts/{verdict_id}/decision",
        params={"project_id": "proj-1"},
        json={"outcome": "REJECT", "reason": "changed mind"},
    )
    assert second.status_code == 409, second.text
    assert set(second.json()) == {"detail"}
    assert isinstance(second.json()["detail"], str)
    assert row_count(tmp_settings, "advisor_decisions") == 1


def test_decision_reject_transitions_and_unknown_verdict_is_404(
    client: TestClient, tmp_settings: Settings
) -> None:
    seed_advisor_corpus(tmp_settings)
    verdict_id = client.post("/v1/advisor/evaluate", json=evaluate_payload()).json()["verdict_id"]

    rejected = client.post(
        f"/v1/advisor/verdicts/{verdict_id}/decision",
        params={"project_id": "proj-1"},
        json={"outcome": "REJECT", "reason": "not enough evidence"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["outcome"] == "REJECT"
    assert rejected.json()["decided_by"] == "api-user"
    retrieved = client.get(f"/v1/advisor/verdicts/{verdict_id}", params={"project_id": "proj-1"})
    assert retrieved.json()["status"] == "REJECTED"

    missing = client.post(
        "/v1/advisor/verdicts/missing-verdict/decision",
        params={"project_id": "proj-1"},
        json={"outcome": "ACCEPT", "reason": "no such verdict"},
    )
    assert missing.status_code == 404, missing.text
    assert set(missing.json()) == {"detail"}
    assert isinstance(missing.json()["detail"], str)


def test_verdict_get_and_decision_are_scoped_by_tenant_and_project(
    client: TestClient, tmp_settings: Settings
) -> None:
    seed_advisor_corpus(tmp_settings)
    verdict_id = client.post("/v1/advisor/evaluate", json=evaluate_payload()).json()["verdict_id"]
    foreign_id = seed_foreign_verdict(tmp_settings, tenant_id="other-tenant", project_id="proj-1")

    wrong_project = client.get(
        f"/v1/advisor/verdicts/{verdict_id}", params={"project_id": "proj-2"}
    )
    assert wrong_project.status_code == 404, wrong_project.text
    assert set(wrong_project.json()) == {"detail"}

    foreign_tenant = client.get(
        f"/v1/advisor/verdicts/{foreign_id}", params={"project_id": "proj-1"}
    )
    assert foreign_tenant.status_code == 404, foreign_tenant.text
    assert set(foreign_tenant.json()) == {"detail"}

    wrong_decision_project = client.post(
        f"/v1/advisor/verdicts/{verdict_id}/decision",
        params={"project_id": "proj-2"},
        json={"outcome": "ACCEPT"},
    )
    assert wrong_decision_project.status_code == 404, wrong_decision_project.text
    assert row_count(tmp_settings, "advisor_decisions") == 0


@pytest.mark.parametrize(
    "overrides",
    [
        {"question": "x" * 4001},
        {"question": ""},
        {"alternatives": [{"id": f"a{i}", "title": "t"} for i in range(11)]},
        {"alternatives": [{"id": "a" * 201, "title": "t"}]},
        {"alternatives": [{"id": "a1", "title": "t" * 201}]},
        {"alternatives": [{"id": "a1", "title": "t", "description": "d" * 2001}]},
        {"context_budget_bytes": 2047},
        {"context_budget_bytes": 131073},
        {"impact": "EXTREME"},
        {"unexpected_field": True},
    ],
)
def test_evaluate_limits_and_unknown_fields_return_422(
    client: TestClient, tmp_settings: Settings, overrides: dict[str, object]
) -> None:
    seed_advisor_corpus(tmp_settings)

    response = client.post("/v1/advisor/evaluate", json=evaluate_payload(**overrides))

    assert response.status_code == 422, response.text
    assert set(response.json()) == {"detail"}
    assert isinstance(response.json()["detail"], str)
    assert row_count(tmp_settings, "advisor_verdicts") == 0


def test_decision_limits_and_server_identity_return_422(
    client: TestClient, tmp_settings: Settings
) -> None:
    seed_advisor_corpus(tmp_settings)
    verdict_id = client.post("/v1/advisor/evaluate", json=evaluate_payload()).json()["verdict_id"]
    invalid_bodies = [
        {"outcome": "ACCEPT", "reason": "r" * 1001},
        {"outcome": "MAYBE"},
        {"outcome": "ACCEPT", "decided_by": "caller-supplied"},
        {"outcome": "ACCEPT", "unexpected": 1},
    ]

    for body in invalid_bodies:
        response = client.post(
            f"/v1/advisor/verdicts/{verdict_id}/decision",
            params={"project_id": "proj-1"},
            json=body,
        )
        assert response.status_code == 422, (body, response.text)
        assert set(response.json()) == {"detail"}
        assert isinstance(response.json()["detail"], str)

    assert row_count(tmp_settings, "advisor_decisions") == 0
    retrieved = client.get(f"/v1/advisor/verdicts/{verdict_id}", params={"project_id": "proj-1"})
    assert retrieved.json()["status"] == "PROPOSED"
