"""Redaction tests for the capture journal (S6, S7; D3)."""

from __future__ import annotations

import re

from capture_support import event, key_block, random_token, token_like
from mnemora.capture import (
    REDACTION_MARKER,
    SECRET_PATTERNS,
    CaptureEventType,
    redact_event,
    redact_text,
)
from mnemora.capture import redaction as capture_redaction
from mnemora.context_engine import scrub as context_scrub


def _signature(pattern: re.Pattern[str]) -> tuple[str, int]:
    return (pattern.pattern, pattern.flags)


def test_capture_patterns_match_context_engine_scrub_exactly() -> None:
    assert capture_redaction.REDACTION_MARKER == context_scrub.REDACTION_MARKER
    assert [_signature(item) for item in capture_redaction.SINGLE_LINE_SECRET_PATTERNS] == [
        _signature(item) for item in context_scrub.SINGLE_LINE_SECRET_PATTERNS
    ]
    assert [_signature(item) for item in capture_redaction.BLOCK_SECRET_PATTERNS] == [
        _signature(item) for item in context_scrub.BLOCK_SECRET_PATTERNS
    ]
    assert [_signature(item) for item in capture_redaction.SECRET_PATTERNS] == [
        _signature(item) for item in context_scrub.SECRET_PATTERNS
    ]
    assert len(SECRET_PATTERNS) == len(context_scrub.SECRET_PATTERNS)


def test_redact_text_replaces_token_like_runs_and_counts_spans() -> None:
    first = token_like(seed=2)
    second = token_like(seed=3)
    result = redact_text(f"ref {first} and {second} and {first}")

    assert result.redactions == 3
    assert first not in result.text
    assert second not in result.text
    assert result.text == f"ref {REDACTION_MARKER} and {REDACTION_MARKER} and {REDACTION_MARKER}"


def test_redact_text_replaces_whole_private_key_blocks_once() -> None:
    block = key_block(seed=5, body_count=3)
    result = redact_text(f"before {block} after")

    assert result.redactions == 1
    assert result.text == f"before {REDACTION_MARKER} after"
    for index in range(3):
        assert random_token(5 + index, 48) not in result.text


def test_redact_event_scrubs_paths_evidence_tool_names_and_count_keys() -> None:
    path_token = token_like(seed=11)
    evidence_token = token_like(seed=12)
    tool_token = token_like(seed=13)
    key_one = token_like(seed=14)
    key_two = token_like(seed=15)
    original = event(
        seq=1,
        event_type=CaptureEventType.TOOL_FAILED,
        tool_name=f"bash {tool_token}",
        path_refs=(f"config/{path_token}.txt", "src/mod.py"),
        counts={key_one: 2, key_two: 3, "files": 1},
        evidence_ref=f"artifact {evidence_token}",
    )

    redacted, redactions = redact_event(original)

    assert redactions == 5
    assert redacted.tool_name == f"bash {REDACTION_MARKER}"
    assert redacted.path_refs == (f"config/{REDACTION_MARKER}.txt", "src/mod.py")
    assert redacted.evidence_ref == f"artifact {REDACTION_MARKER}"
    assert redacted.counts == {REDACTION_MARKER: 5, "files": 1}
    for sample in (path_token, evidence_token, tool_token, key_one, key_two):
        assert sample not in redacted.model_dump_json()


def test_redact_event_scrubs_one_whole_key_block_in_evidence_ref() -> None:
    block = key_block(seed=21, body_count=2)
    original = event(
        seq=2,
        event_type=CaptureEventType.TOOL_EXECUTED,
        tool_name="read",
        evidence_ref=f"log {block} tail",
    )

    redacted, redactions = redact_event(original)

    assert redactions == 1
    assert redacted.evidence_ref == f"log {REDACTION_MARKER} tail"
    assert original.evidence_ref is not None and block in original.evidence_ref


def test_redact_event_is_idempotent_for_clean_events() -> None:
    original = event(
        seq=3,
        event_type=CaptureEventType.FILE_CHANGED,
        path_refs=("src/app.py",),
        counts={"lines": 4},
        evidence_ref="artifact-1",
    )

    redacted, redactions = redact_event(original)

    assert redactions == 0
    assert redacted == original
    again, second_redactions = redact_event(redacted)
    assert second_redactions == 0
    assert again == redacted
