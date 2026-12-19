"""Tests for the context engine validation translation convention (S11; D3, D4)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest
from pydantic import ValidationError

from mnemora.context_engine import ContextRequest, ContextValidationError
from mnemora.context_engine.validation import (
    translate_validation_error,
    validate_context_request,
)


def _raw(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "tenant_id": "default",
        "project_id": "proj-1",
        "query": "wal mode",
    }
    data.update(overrides)
    return data


def test_direct_model_construction_raises_pydantic_validation_error() -> None:
    with pytest.raises(ValidationError) as excinfo:
        ContextRequest(tenant_id="default", project_id="proj-1", query="q", budget_bytes=512)
    assert not isinstance(excinfo.value, ContextValidationError)
    assert excinfo.value.errors()[0]["loc"] == ("budget_bytes",)


def test_validate_context_request_returns_a_validated_request() -> None:
    raw: Mapping[str, Any] = _raw(budget_bytes=4096, focus_symbols=("app.models.User",))

    request = validate_context_request(raw)

    assert isinstance(request, ContextRequest)
    assert request.tenant_id == "default"
    assert request.project_id == "proj-1"
    assert request.query == "wal mode"
    assert request.budget_bytes == 4096
    assert request.focus_symbols == ("app.models.User",)
    assert validate_context_request(_raw()) == ContextRequest(
        tenant_id="default", project_id="proj-1", query="wal mode"
    )
    assert raw["budget_bytes"] == 4096


@pytest.mark.parametrize(
    ("overrides", "expected_fragment"),
    [
        ({"budget_bytes": 512}, "budget_bytes"),
        ({"state_filter": "DELETED"}, "state_filter"),
        ({"date_from": "2026-02-02T00:00:00Z", "date_to": "2026-02-01T00:00:00Z"}, "date_from"),
        ({"query": ""}, "query"),
        ({"unexpected_field": 1}, "unexpected_field"),
    ],
)
def test_validate_context_request_translates_to_typed_error(
    overrides: dict[str, Any], expected_fragment: str
) -> None:
    with pytest.raises(ContextValidationError) as excinfo:
        validate_context_request(_raw(**overrides))

    assert not isinstance(excinfo.value, ValidationError)
    assert isinstance(excinfo.value.__cause__, ValidationError)
    assert expected_fragment in str(excinfo.value)
    assert str(excinfo.value).startswith("invalid context request: ")


def test_validate_context_request_reports_missing_required_fields() -> None:
    with pytest.raises(ContextValidationError) as excinfo:
        validate_context_request({"project_id": "proj-1", "query": "q"})

    message = str(excinfo.value)
    assert "tenant_id" in message
    assert message.count(";") == 0


def test_translate_validation_error_uses_field_locations_and_label() -> None:
    with pytest.raises(ValidationError) as excinfo:
        ContextRequest(tenant_id="default", project_id="proj-1", query="q", budget_bytes=1)

    translated = translate_validation_error(excinfo.value, label="context request")

    assert isinstance(translated, ContextValidationError)
    assert str(translated).startswith("invalid context request: budget_bytes")
