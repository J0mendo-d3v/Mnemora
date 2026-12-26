"""Contract export tests: committed artifacts must match generated contracts."""

from typing import Any

import pytest

from mnemora.contracts.export import (
    CONTRACTS_DIR,
    SCHEMA_MODELS,
    build_openapi_document,
    find_drift,
    rendered_contracts,
)


def test_committed_contracts_match_generated_artifacts() -> None:
    expected = rendered_contracts()

    assert find_drift(CONTRACTS_DIR) == []

    for relative_path, content in expected.items():
        artifact = CONTRACTS_DIR / relative_path
        assert artifact.is_file(), f"missing contract artifact: {relative_path}"
        assert artifact.read_text(encoding="utf-8") == content


def test_generated_openapi_includes_system_endpoints() -> None:
    document: dict[str, Any] = build_openapi_document()

    paths = document["paths"]
    assert "get" in paths["/health"]
    assert "get" in paths["/diagnostics"]


def test_generated_openapi_includes_memory_endpoints() -> None:
    document: dict[str, Any] = build_openapi_document()

    paths = document["paths"]
    assert "post" in paths["/v1/memory/ingest"]
    assert "get" in paths["/v1/memory/search"]
    assert "get" in paths["/v1/memory/{memory_id}"]
    assert "get" in paths["/v1/memory/first-turn"]
    operation = paths["/v1/memory/first-turn"]["get"]
    assert "401" in operation["responses"]
    assert "403" in operation["responses"]
    assert "503" in operation["responses"]
    schema = document["components"]["schemas"]["FirstTurnSignalResponse"]
    assert set(schema["properties"]) == {
        "tenant_id",
        "project_id",
        "pending_proposals",
        "changed_anchored_memories",
    }


def test_every_schema_model_has_a_committed_schema_file() -> None:
    missing = [name for name in SCHEMA_MODELS if not (CONTRACTS_DIR / "schemas" / name).is_file()]
    assert missing == []


def test_openapi_declares_bearer_auth_and_tenant_error_responses() -> None:
    document: dict[str, Any] = build_openapi_document()

    schemes = document["components"]["securitySchemes"]
    assert any(scheme.get("scheme") == "bearer" for scheme in schemes.values())
    for path, methods in document["paths"].items():
        if not path.startswith("/v1/"):
            continue
        for method, operation in methods.items():
            if method not in {"get", "post", "put", "patch", "delete"}:
                continue
            assert operation.get("security"), (path, method)
            assert "401" in operation["responses"], (path, method)
            assert "403" in operation["responses"], (path, method)


def test_openapi_documents_get_memory_optional_tenant_scope() -> None:
    document: dict[str, Any] = build_openapi_document()

    operation = document["paths"]["/v1/memory/{memory_id}"]["get"]
    assert "401" in operation["responses"]
    assert "403" in operation["responses"]
    assert operation["responses"]["422"]["description"] == ("Malformed memory id or project scope")


def test_generated_openapi_includes_code_endpoints() -> None:
    document: dict[str, Any] = build_openapi_document()

    paths = document["paths"]
    prefix = "/v1/projects/{project_id}/code"
    assert "put" in paths[prefix]
    assert "post" in paths[f"{prefix}/index"]
    assert "post" in paths[f"{prefix}/sync"]
    assert "get" in paths[f"{prefix}/status"]
    assert "get" in paths[f"{prefix}/search"]
    assert "get" in paths[f"{prefix}/symbol"]
    assert "get" in paths[f"{prefix}/callers"]
    assert "get" in paths[f"{prefix}/callees"]
    assert "get" in paths[f"{prefix}/dependencies"]
    assert "get" in paths[f"{prefix}/inheritance"]
    assert "get" in paths[f"{prefix}/implementations"]
    assert "get" in paths[f"{prefix}/neighborhood"]
    assert "get" in paths[f"{prefix}/impact"]
    assert "post" in paths[f"{prefix}/explore"]


def test_openapi_export_does_not_use_default_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail() -> None:
        raise AssertionError("export must pass temporary settings, not process settings")

    monkeypatch.setattr("mnemora.api.app.get_settings", fail)

    document: dict[str, Any] = build_openapi_document()

    assert "/health" in document["paths"]


def test_generated_openapi_includes_advisor_profile_and_context_endpoints() -> None:
    document: dict[str, Any] = build_openapi_document()

    paths = document["paths"]
    assert "post" in paths["/v1/advisor/evaluate"]
    assert "get" in paths["/v1/advisor/verdicts"]
    assert "get" in paths["/v1/advisor/verdicts/{verdict_id}"]
    assert "post" in paths["/v1/advisor/verdicts/{verdict_id}/decision"]
    assert "get" in paths["/v1/projects/{project_id}/profile"]
    assert "put" in paths["/v1/projects/{project_id}/profile"]
    assert "post" in paths["/v1/context/build"]

    schemas = document["components"]["schemas"]
    for name in (
        "AdvisorEvaluateRequest",
        "AdvisorEvaluateResponse",
        "VerdictResponseModel",
        "VerdictListResponse",
        "DecisionRequest",
        "DecisionResponse",
        "ProfileUpdateRequest",
        "ProfileResponse",
        "ContextBuildRequest",
        "ContextBuildResponse",
    ):
        assert name in schemas

    description = (paths["/v1/context/build"]["post"].get("description") or "").lower()
    assert "provisional" in description


def test_new_phase4_contract_models_are_exported() -> None:
    for name in (
        "advisor-evaluate-request.json",
        "advisor-evaluate-response.json",
        "advisor-verdict-response.json",
        "advisor-verdict-list-response.json",
        "advisor-decision-request.json",
        "advisor-decision-response.json",
        "project-profile-update-request.json",
        "project-profile-response.json",
        "context-build-request.json",
        "context-build-response.json",
    ):
        assert name in SCHEMA_MODELS
        assert (CONTRACTS_DIR / "schemas" / name).is_file()


def test_generated_openapi_includes_capture_and_ready_endpoints() -> None:
    document: dict[str, Any] = build_openapi_document()

    paths = document["paths"]
    assert "post" in paths["/v1/capture/events"]
    assert "get" in paths["/v1/capture/sessions"]
    assert "get" in paths["/v1/capture/sessions/{session_id}/snapshot"]
    assert "get" in paths["/ready"]
    assert "get" in paths["/health"]

    schemas = document["components"]["schemas"]
    for name in (
        "CaptureEventsRequest",
        "CaptureEventsResponse",
        "CaptureSessionListResponse",
        "CaptureSnapshotResponse",
        "ReadyResponse",
        "NotReadyResponse",
    ):
        assert name in schemas


def test_new_phase5_contract_models_are_exported() -> None:
    for name in (
        "capture-events-request.json",
        "capture-events-response.json",
        "capture-session-list-response.json",
        "capture-snapshot-response.json",
        "ready-response.json",
        "ready-not-ready-response.json",
    ):
        assert name in SCHEMA_MODELS
        assert (CONTRACTS_DIR / "schemas" / name).is_file()


def test_generated_openapi_includes_console_endpoints() -> None:
    document: dict[str, Any] = build_openapi_document()

    paths = document["paths"]
    assert "get" in paths["/v1/console/overview"]
    assert "get" in paths["/v1/console/projects"]
    assert "get" in paths["/v1/console/projects/{project_id}/index"]
    assert "get" in paths["/v1/console/memories"]
    assert "get" in paths["/v1/console/evaluation/latest"]
    for path, methods in paths.items():
        if path.startswith("/v1/console"):
            assert set(methods) == {"get"}, (path, methods)

    schemas = document["components"]["schemas"]
    for name in (
        "ConsoleOverviewResponse",
        "ConsoleProjectListResponse",
        "ConsoleProjectIndexResponse",
        "ConsoleMemoryListResponse",
        "ConsoleEvaluationResponse",
    ):
        assert name in schemas


def test_new_phase6_contract_models_are_exported() -> None:
    for name in (
        "console-overview-response.json",
        "console-project-list-response.json",
        "console-project-index-response.json",
        "console-memory-list-response.json",
        "console-evaluation-response.json",
    ):
        assert name in SCHEMA_MODELS
        assert (CONTRACTS_DIR / "schemas" / name).is_file()


def test_generated_openapi_includes_process_audit_endpoints() -> None:
    document: dict[str, Any] = build_openapi_document()

    paths = document["paths"]
    prefix = "/v1/audit/process"
    assert "get" in paths[f"{prefix}/findings"]
    assert "post" in paths[f"{prefix}/findings"]
    assert "post" in paths[f"{prefix}/findings/{{finding_id}}/transition"]
    assert "get" in paths[f"{prefix}/pending"]
    assert "post" in paths[f"{prefix}/pending"]
    assert "post" in paths[f"{prefix}/pending/{{pending_id}}/close"]
    assert "post" in paths[f"{prefix}/pending/{{pending_id}}/waive"]
    assert "get" in paths[f"{prefix}/stats"]

    schemas = document["components"]["schemas"]
    for name in (
        "RecordFindingRequest",
        "RecordFindingResponse",
        "FindingResponse",
        "FindingListResponse",
        "TransitionFindingRequest",
        "TransitionFindingResponse",
        "AddPendingRequest",
        "AddPendingResponse",
        "PendingItemResponse",
        "PendingDueResponse",
        "RuleStatsResponse",
    ):
        assert name in schemas


def test_process_audit_contract_models_are_exported() -> None:
    for name in (
        "process-audit-finding-list-response.json",
        "process-audit-finding-record-response.json",
        "process-audit-finding-request.json",
        "process-audit-finding-response.json",
        "process-audit-finding-transition-request.json",
        "process-audit-finding-transition-response.json",
        "process-audit-lifecycle-event-response.json",
        "process-audit-pending-add-response.json",
        "process-audit-pending-close-request.json",
        "process-audit-pending-due-response.json",
        "process-audit-pending-item-response.json",
        "process-audit-pending-request.json",
        "process-audit-pending-waive-request.json",
        "process-audit-rule-stat-response.json",
        "process-audit-stats-response.json",
    ):
        assert name in SCHEMA_MODELS
        assert (CONTRACTS_DIR / "schemas" / name).is_file()
