"""Capture 422 error-detail sanitization and allow-list tests (S9; D3)."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from capture_api_support import event_payload, post_events
from mnemora.api import create_app
from mnemora.api.capture_schemas import CaptureEventRequest, CaptureEventsRequest
from mnemora.api.routers.capture import _KNOWN_CAPTURE_FIELDS, _capture_error_detail
from mnemora.capture.errors import CaptureValidationError
from mnemora.capture.models import CaptureBatch, CaptureEvent
from mnemora.capture.service import CaptureService
from mnemora.config.settings import Settings


def _with_cause(errors: list[dict[str, object]]) -> CaptureValidationError:
    validation_error = ValidationError.from_exception_data("CaptureEvent", errors)
    exc = CaptureValidationError("CaptureEvent: synthetic")
    exc.__cause__ = validation_error
    return exc


def test_allow_list_covers_all_capture_model_fields() -> None:
    for model in (CaptureEventRequest, CaptureEventsRequest, CaptureEvent, CaptureBatch):
        missing = set(model.model_fields) - set(_KNOWN_CAPTURE_FIELDS)
        assert missing == set(), (model.__name__, missing)


def test_each_capture_event_field_is_reported_by_name_never_as_input() -> None:
    marker = "field-marker-value"
    for field in CaptureEventRequest.model_fields:
        exc = _with_cause([{"type": "missing", "loc": (field,), "input": marker}])
        detail = _capture_error_detail(exc)
        assert detail == f"{field}: missing"
        assert marker not in detail


def test_capture_error_detail_keeps_constraint_codes_without_echoing_values(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(database_path=tmp_path / "detail.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    marker = "secret-like-marker-value"
    cause = _with_cause(
        [
            {
                "type": "string_too_long",
                "loc": ("session_id",),
                "input": marker,
                "ctx": {"max_length": 4},
            },
            {"type": "missing", "loc": ("source",), "input": marker},
            {
                "type": "enum",
                "loc": ("event_type",),
                "input": marker,
                "ctx": {"expected": marker},
            },
            {
                "type": "literal_error",
                "loc": ("outcome",),
                "input": marker,
                "ctx": {"expected": marker},
            },
            {
                "type": "value_error",
                "loc": ("occurred_at",),
                "input": marker,
                "ctx": {"error": ValueError(marker)},
            },
            {"type": "extra_forbidden", "loc": ("content",), "input": marker},
        ]
    )

    def fail_ingest(self: object, batch: object) -> object:
        del self, batch
        raise cause

    monkeypatch.setattr(CaptureService, "ingest_batch", fail_ingest)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = post_events(client, event_payload(seq=0))

    assert response.status_code == 422, response.text
    assert response.json() == {
        "detail": (
            "session_id: string_too_long; "
            "source: missing; "
            "event_type: enum; "
            "outcome: literal_error; "
            "occurred_at: value_error; "
            "input: extra_forbidden"
        )
    }
    assert marker not in response.text


def test_capture_error_detail_lists_multiple_errors_on_same_field_bounded(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(database_path=tmp_path / "bounded.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    marker = "bounded-marker-value"
    codes = ["missing", "string_too_long"] * 6
    errors: list[dict[str, object]] = []
    for code in codes:
        item: dict[str, object] = {
            "type": code,
            "loc": ("seq",),
            "input": marker,
        }
        if code == "string_too_long":
            item["ctx"] = {"max_length": 1}
        errors.append(item)
    cause = _with_cause(errors)

    def fail_ingest(self: object, batch: object) -> object:
        del self, batch
        raise cause

    monkeypatch.setattr(CaptureService, "ingest_batch", fail_ingest)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = post_events(client, event_payload(seq=0))

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    entries = detail.split("; ")
    assert len(entries) == 10
    assert entries == [f"seq: {code}" for code in codes[:10]]
    assert marker not in response.text


def test_capture_domain_validation_error_never_echoes_rejected_path_value(
    tmp_path: Any,
) -> None:
    settings = Settings(database_path=tmp_path / "path.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    marker = "path-marker-value"

    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = post_events(
            client,
            event_payload(seq=0, path_refs=[f"src/../{marker}.py"]),
        )

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail == "events.0.path_refs: value_error"
    assert marker not in response.text
