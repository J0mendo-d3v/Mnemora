"""Domain model validation tests for the Phase 5 capture journal (S6, S7; D3)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from capture_support import (
    event,
    event_data,
    hex_token,
    identifier_credential_samples,
    ksuid_like,
    ulid_like,
)
from mnemora.capture import (
    MAX_BATCH_BYTES,
    CaptureBatch,
    CaptureEvent,
    CaptureEventType,
    CaptureLimitError,
    CaptureOutcome,
    CaptureValidationError,
    ensure_utc,
    serialized_bytes,
)

ACCEPTED_TYPES = (
    "SESSION_STARTED",
    "TOOL_EXECUTED",
    "TOOL_FAILED",
    "FILE_CHANGED",
    "SESSION_COMPACTED",
    "SESSION_ENDED",
)
REJECTED_TYPES = (
    "TASK_STARTED",
    "TASK_COMPLETED",
    "TEST_RESULT",
    "BUILD_RESULT",
    "VALIDATION_RESULT",
    "ERROR_OBSERVED",
    "ERROR_RESOLVED",
    "LEARNING_CANDIDATE",
    "USER_CORRECTION",
    "DECISION_ACCEPTED",
)


def test_event_parse_accepts_a_minimal_session_started_event() -> None:
    parsed = CaptureEvent.parse(event_data())

    assert parsed.event_type is CaptureEventType.SESSION_STARTED
    assert parsed.tenant_id == "default"
    assert parsed.project_id == "proj-1"
    assert parsed.session_id == "sess-1"
    assert parsed.source == "pi"
    assert parsed.seq == 0
    assert parsed.occurred_at.tzinfo is UTC
    assert parsed.tool_name is None
    assert parsed.outcome is None
    assert parsed.duration_ms is None
    assert parsed.path_refs == ()
    assert parsed.counts == {}
    assert parsed.evidence_ref is None


def test_event_parse_accepts_exactly_the_phase_five_event_types() -> None:
    for name in ACCEPTED_TYPES:
        assert CaptureEvent.parse(event_data(event_type=name)).event_type.value == name
    assert {item.value for item in CaptureEventType} == set(ACCEPTED_TYPES)
    for name in REJECTED_TYPES:
        with pytest.raises(CaptureValidationError, match="event_type"):
            CaptureEvent.parse(event_data(event_type=name))


def test_event_outcome_accepts_only_the_documented_values() -> None:
    for value in ("OK", "ERROR", "CANCELLED"):
        parsed = CaptureEvent.parse(event_data(outcome=value))
        assert parsed.outcome is CaptureOutcome(value)
    with pytest.raises(CaptureValidationError, match="outcome"):
        CaptureEvent.parse(event_data(outcome="MAYBE"))
    assert isinstance(CaptureLimitError("x"), CaptureValidationError)


def test_event_identifier_boundaries_are_enforced() -> None:
    assert CaptureEvent.parse(event_data(session_id="a")).session_id == "a"
    assert len(CaptureEvent.parse(event_data(session_id="s" * 128)).session_id) == 128
    assert CaptureEvent.parse(event_data(source="x")).source == "x"
    assert len(CaptureEvent.parse(event_data(source="x" * 32)).source) == 32
    assert CaptureEvent.parse(event_data(harness="h")).harness == "h"
    assert len(CaptureEvent.parse(event_data(harness="h" * 64)).harness) == 64
    assert CaptureEvent.parse(event_data(actor="a")).actor == "a"
    assert len(CaptureEvent.parse(event_data(actor="a" * 64)).actor) == 64
    invalid_values: list[dict[str, object]] = [
        {"session_id": ""},
        {"session_id": "s" * 129},
        {"session_id": "has space"},
        {"session_id": "a/b"},
        {"source": ""},
        {"source": "x" * 33},
        {"source": "bad source"},
        {"harness": ""},
        {"harness": "h" * 65},
        {"harness": "bad harness"},
        {"actor": ""},
        {"actor": "a" * 65},
        {"actor": "bad actor"},
    ]
    for overrides in invalid_values:
        with pytest.raises(CaptureValidationError):
            CaptureEvent.parse(event_data(**overrides))


def test_event_numeric_and_optional_field_boundaries_are_enforced() -> None:
    assert CaptureEvent.parse(event_data(seq=0)).seq == 0
    assert CaptureEvent.parse(event_data(seq=2**31)).seq == 2**31
    assert CaptureEvent.parse(event_data(tool_name="t" * 64)).tool_name == "t" * 64
    assert CaptureEvent.parse(event_data(evidence_ref="e" * 256)).evidence_ref == "e" * 256
    assert CaptureEvent.parse(event_data(duration_ms=0)).duration_ms == 0
    assert CaptureEvent.parse(event_data(duration_ms=86_400_000)).duration_ms == 86_400_000
    invalid_values: list[dict[str, object]] = [
        {"seq": -1},
        {"tool_name": ""},
        {"tool_name": "t" * 65},
        {"duration_ms": -1},
        {"duration_ms": 86_400_001},
        {"evidence_ref": ""},
        {"evidence_ref": "e" * 257},
    ]
    for overrides in invalid_values:
        with pytest.raises(CaptureValidationError):
            CaptureEvent.parse(event_data(**overrides))


def test_event_rejects_naive_datetimes_and_normalizes_aware_offsets() -> None:
    naive = datetime(2026, 2, 3, 12, 0)
    with pytest.raises(CaptureValidationError, match="occurred_at"):
        CaptureEvent.parse(event_data(occurred_at=naive))

    offset = datetime(2026, 2, 3, 14, 0, tzinfo=timezone(timedelta(hours=2)))
    parsed = CaptureEvent.parse(event_data(occurred_at=offset))
    assert parsed.occurred_at == datetime(2026, 2, 3, 12, 0, tzinfo=UTC)
    assert parsed.occurred_at.tzinfo is UTC


def test_event_paths_are_relative_and_normalized() -> None:
    parsed = CaptureEvent.parse(event_data(path_refs=("src/mod.py", "src\\win\\mod.py", "a" * 512)))
    assert parsed.path_refs == ("src/mod.py", "src/win/mod.py", "a" * 512)
    assert CaptureEvent.parse(event_data(path_refs=())).path_refs == ()


def test_event_rejects_absolute_dotdot_dot_nul_and_control_paths() -> None:
    invalid_paths = (
        "/etc/passwd",
        "\\root",
        "C:/windows",
        "C:\\windows",
        "../escape",
        "a/../b",
        "a/./b",
        "./a",
        "a//b",
        "a/",
        "",
        "a\x00b",
        "a\nb",
        "a" * 513,
    )
    for path in invalid_paths:
        with pytest.raises(CaptureValidationError, match="path_ref"):
            CaptureEvent.parse(event_data(path_refs=(path,)))


def test_event_path_and_count_collection_limits_raise_limit_errors() -> None:
    twenty = CaptureEvent.parse(event_data(path_refs=tuple(f"p{i}" for i in range(20))))
    assert len(twenty.path_refs) == 20
    with pytest.raises(CaptureLimitError, match="path_refs"):
        CaptureEvent.parse(event_data(path_refs=tuple(f"p{i}" for i in range(21))))
    ten_keys = {f"k{i}": i for i in range(10)}
    assert CaptureEvent.parse(event_data(counts=ten_keys)).counts == ten_keys
    eleven_keys = {f"k{i}": i for i in range(11)}
    with pytest.raises(CaptureLimitError, match="counts"):
        CaptureEvent.parse(event_data(counts=eleven_keys))


def test_event_counts_keys_are_short_identifiers() -> None:
    parsed = CaptureEvent.parse(event_data(counts={"files": 2, "a_b-c.d": 1}))
    assert parsed.counts == {"files": 2, "a_b-c.d": 1}
    for key in ("", "a b", "a/b", "k" * 33, "caf\u00e9"):
        with pytest.raises(CaptureValidationError, match="counts"):
            CaptureEvent.parse(event_data(counts={key: 1}))


def test_event_forbids_free_text_extra_fields() -> None:
    for field in ("content", "prompt", "output", "transcript", "tool_output"):
        with pytest.raises(CaptureValidationError, match="Extra inputs"):
            CaptureEvent.parse(event_data(**{field: "free text"}))
    with pytest.raises(ValidationError):
        CaptureEvent(**event_data(content="free text"))


def test_event_serialized_size_limit_raises_typed_limit_error() -> None:
    big_paths = tuple(f"{'a' * 500}{index}" for index in range(20))
    with pytest.raises(CaptureLimitError, match="serialized size"):
        CaptureEvent.parse(event_data(path_refs=big_paths))
    with pytest.raises(CaptureLimitError, match="serialized size"):
        CaptureEvent(**event_data(path_refs=big_paths))


def test_batch_requires_at_least_one_event_and_shared_scope() -> None:
    with pytest.raises(CaptureValidationError, match="events"):
        CaptureBatch.parse({"events": []})
    other_project = event(project_id="proj-2", seq=1)
    with pytest.raises(CaptureValidationError, match="project_id"):
        CaptureBatch.parse({"events": [event(seq=0), other_project]})
    other_tenant = event(tenant_id="other-tenant", seq=1)
    with pytest.raises(CaptureValidationError, match="tenant_id"):
        CaptureBatch.parse({"events": [event(seq=0), other_tenant]})
    parsed = CaptureBatch.parse({"events": [event(seq=0), event(seq=1, source="shell")]})
    assert len(parsed.events) == 2
    assert parsed.tenant_id == "default"
    assert parsed.project_id == "proj-1"


def test_batch_event_count_is_bounded_at_one_hundred() -> None:
    hundred = [event(seq=index) for index in range(100)]
    assert len(CaptureBatch.parse({"events": hundred}).events) == 100
    too_many = [event(seq=index) for index in range(101)]
    with pytest.raises(CaptureLimitError, match="at most 100 events"):
        CaptureBatch.parse({"events": too_many})


def test_batch_total_serialized_size_is_bounded_at_256_kib() -> None:
    heavy_paths = tuple("a" * 400 for _ in range(8))
    events = [event(seq=index, path_refs=heavy_paths) for index in range(80)]
    assert all(serialized_bytes(item) <= 4096 for item in events)
    assert sum(serialized_bytes(item) for item in events) > MAX_BATCH_BYTES
    with pytest.raises(CaptureLimitError, match="batch serialized size"):
        CaptureBatch.parse({"events": events})


def test_parse_translates_validation_errors_and_models_are_frozen() -> None:
    with pytest.raises(CaptureValidationError, match="CaptureEvent: occurred_at"):
        CaptureEvent.parse(event_data(occurred_at="not-a-timestamp"))
    parsed = event()
    assert parsed == event()
    with pytest.raises(ValidationError):
        parsed.seq = 5
    with pytest.raises(ValidationError):
        parsed.counts = {"a": 1}


def test_identifier_fields_reject_credential_shaped_values() -> None:
    fields = ("actor", "harness", "session_id", "source")
    for field in fields:
        for sample in identifier_credential_samples():
            with pytest.raises(CaptureValidationError, match=field):
                CaptureEvent.parse(event_data(**{field: sample}))


def test_identifier_fields_accept_uuid_ulid_ksuid_and_plain_hex() -> None:
    uuid_value = "2f1c8a14-7d2b-4f3c-9a6e-5b8d7c1e9f02"
    ulid = ulid_like()
    ksuid = ksuid_like()
    plain_hex = hex_token()
    for field in ("actor", "harness", "session_id"):
        for value in (uuid_value, ulid, ksuid, plain_hex):
            assert CaptureEvent.parse(event_data(**{field: value})).model_dump()[field] == value
    for value in (ulid, ksuid):
        assert CaptureEvent.parse(event_data(source=value)).source == value
    prefixed = "x" + "o" + "x" + "b" + "-" + plain_hex[5:]
    with pytest.raises(CaptureValidationError, match="actor"):
        CaptureEvent.parse(event_data(actor=prefixed))


def test_event_timestamp_overflow_is_a_typed_validation_error() -> None:
    for raw in ("0001-01-01T00:00:00+05:00", "9999-12-31T23:59:59-05:00"):
        with pytest.raises(CaptureValidationError, match="occurred_at"):
            CaptureEvent.parse(event_data(occurred_at=raw))
    with pytest.raises(ValueError, match="occurred_at"):
        parsed = datetime.fromisoformat("0001-01-01T00:00:00+05:00")
        ensure_utc(parsed, field="occurred_at")
