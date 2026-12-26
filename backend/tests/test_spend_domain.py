"""Domain tests for the spending ledger, reason registry and estimation (W1, S2, S3)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from mnemora.spend import (
    CHARS_PER_TOKEN,
    DEFAULT_SUMMARY_DAYS,
    ESTIMATE_LABEL,
    ESTIMATE_METHOD,
    INVALID_REFUSAL_CODE,
    MAX_BATCH_BYTES,
    MAX_BATCH_ENTRIES,
    MAX_SUMMARY_BYTES,
    MAX_SUMMARY_DAY_BUCKETS,
    MAX_SUMMARY_DAYS,
    MAX_SUMMARY_ESTIMATED_TOKENS,
    MAX_SUMMARY_REASON_CODES,
    MAX_SUMMARY_REFUSAL_CODE_CHARS,
    REASON_CODES,
    REASON_REGISTRY_VERSION,
    SpendBatch,
    SpendEntry,
    SpendLimitError,
    SpendSource,
    SpendValidationError,
    estimate_tokens,
    is_known_reason_code,
    sanitize_refusal_code,
)
from spend_support import entry_data

EXPECTED_CODES = (
    "session_start_index",
    "post_compaction_reshow",
    "first_turn_signal",
    "tool_search",
    "tool_guide",
    "tool_context",
    "curator_draft",
    "explicit_user_request",
)


def test_reason_registry_is_closed_and_versioned() -> None:
    assert REASON_REGISTRY_VERSION == 1
    assert REASON_CODES == EXPECTED_CODES
    for code in EXPECTED_CODES:
        assert is_known_reason_code(code) is True
    for unknown in ("unknown", "SESSION_START_INDEX", "session_start_index ", "", "x" * 200):
        assert is_known_reason_code(unknown) is False


def test_estimation_helper_divides_characters_by_documented_ratio() -> None:
    assert CHARS_PER_TOKEN == 4
    assert ESTIMATE_LABEL == "estimate"
    assert ESTIMATE_METHOD == "characters_divided_by_ratio"
    assert estimate_tokens(0) == 0
    assert estimate_tokens(1) == 1
    assert estimate_tokens(4) == 1
    assert estimate_tokens(5) == 2
    assert estimate_tokens(400) == 100


def test_sources_are_a_closed_set() -> None:
    assert {source.value for source in SpendSource} == {
        "injection",
        "tool_result",
        "curator_model",
        "consultant",
    }


def test_entry_rejects_unknown_reason_code_with_typed_error() -> None:
    with pytest.raises(SpendValidationError, match="unknown reason code"):
        SpendEntry.parse(entry_data(reason_code="invented_code"))
    with pytest.raises(ValidationError):
        SpendEntry(**entry_data(reason_code="invented_code"))


def test_entry_computes_estimated_tokens_and_rejects_bad_values() -> None:
    item = SpendEntry.parse(entry_data(characters=401, actual_tokens=120, used=True))
    assert item.estimated_tokens == 101
    assert item.actual_tokens == 120
    assert item.used is True

    for overrides in (
        {"source": "free_text"},
        {"characters": -1},
        {"characters": 10_000_001},
        {"actual_tokens": -1},
        {"session_id": "bad session"},
        {"feature": "bad feature"},
        {"entry_id": ""},
        {"entry_id": "x" * 129},
    ):
        with pytest.raises(SpendValidationError):
            SpendEntry.parse(entry_data(**overrides))

    with pytest.raises(SpendValidationError):
        SpendEntry.parse(entry_data(used="maybe"))
    with pytest.raises(ValidationError):
        SpendEntry(**entry_data(used="maybe"))


def test_batch_bounds_entries_to_fifty_and_single_scope() -> None:
    entries = [
        SpendEntry.parse(entry_data(entry_id=f"entry-{index}"))
        for index in range(MAX_BATCH_ENTRIES)
    ]
    batch = SpendBatch.parse({"entries": entries})
    assert len(batch.entries) == MAX_BATCH_ENTRIES
    assert batch.tenant_id == "default"
    assert batch.project_id == "proj-1"

    with pytest.raises(SpendLimitError, match="at most 50"):
        SpendBatch.parse(
            {
                "entries": [
                    SpendEntry.parse(entry_data(entry_id=f"entry-{index}"))
                    for index in range(MAX_BATCH_ENTRIES + 1)
                ]
            }
        )
    with pytest.raises(SpendValidationError):
        SpendBatch.parse({"entries": []})
    with pytest.raises(SpendValidationError, match="share project_id"):
        SpendBatch.parse(
            {
                "entries": [
                    SpendEntry.parse(entry_data(entry_id="a")),
                    SpendEntry.parse(entry_data(entry_id="b", project_id="proj-2")),
                ]
            }
        )


def test_declared_response_budgets_are_documented_constants() -> None:
    assert MAX_SUMMARY_BYTES == 2048
    assert MAX_SUMMARY_ESTIMATED_TOKENS == MAX_SUMMARY_BYTES // CHARS_PER_TOKEN
    assert DEFAULT_SUMMARY_DAYS == 7
    assert MAX_SUMMARY_DAYS == 7
    assert MAX_BATCH_BYTES == 64 * 1024
    assert MAX_SUMMARY_REASON_CODES == 4
    assert MAX_SUMMARY_DAY_BUCKETS == MAX_SUMMARY_DAYS


def test_refusal_code_sanitizer_requires_a_strict_full_match() -> None:
    assert sanitize_refusal_code("invented_code") == "invented_code"
    assert sanitize_refusal_code("invented_code\n") == INVALID_REFUSAL_CODE
    assert sanitize_refusal_code("bad code!") == INVALID_REFUSAL_CODE
    assert sanitize_refusal_code("bad\ncode") == INVALID_REFUSAL_CODE
    assert sanitize_refusal_code("") == INVALID_REFUSAL_CODE
    assert sanitize_refusal_code("a" * 40) == "a" * MAX_SUMMARY_REFUSAL_CODE_CHARS
