"""Domain tests for identifier segmentation used by symbol search (S3, C2)."""

from __future__ import annotations

from mnemora.code_intel.identifier_segments import (
    MAX_SEGMENT_CHARS,
    MAX_SEGMENTS_PER_SYMBOL,
    identifier_segments,
    symbol_segment_terms,
    symbol_segment_text,
)


def test_identifier_segments_splits_camel_pascal_snake_kebab_and_digits() -> None:
    assert identifier_segments("SpendReporter") == ("spend", "reporter")
    assert identifier_segments("spendReporter") == ("spend", "reporter")
    assert identifier_segments("register_root") == ("register", "root")
    assert identifier_segments("register-root") == ("register", "root")
    assert identifier_segments("register root") == ("register", "root")
    assert identifier_segments("HTTPServer") == ("http", "server")
    assert identifier_segments("XMLHttpRequest2") == ("xml", "http", "request", "2")
    assert identifier_segments("sha256sum") == ("sha", "256", "sum")
    assert identifier_segments("snake_case_v2") == ("snake", "case", "v", "2")


def test_identifier_segments_is_lowercase_deterministic_and_drops_punctuation() -> None:
    assert identifier_segments("  --Spend::Reporter__v2--  ") == (
        "spend",
        "reporter",
        "v",
        "2",
    )
    assert identifier_segments("SpendReporter") == identifier_segments("SpendReporter")
    assert identifier_segments("") == ()
    assert identifier_segments("___---") == ()


def _letter_segments(count: int) -> list[str]:
    return [
        f"seg{chr(ord('a') + index // 26)}{chr(ord('a') + index % 26)}" for index in range(count)
    ]


def test_identifier_segments_is_bounded_by_segment_count_and_segment_length() -> None:
    labels = _letter_segments(MAX_SEGMENTS_PER_SYMBOL + 8)
    raw = "_".join(labels)
    segments = identifier_segments(raw)
    assert len(segments) == MAX_SEGMENTS_PER_SYMBOL
    assert segments == tuple(labels[:MAX_SEGMENTS_PER_SYMBOL])

    overlong = "a" * (MAX_SEGMENT_CHARS + 25)
    assert identifier_segments(overlong) == ("a" * MAX_SEGMENT_CHARS,)
    assert len(identifier_segments(overlong, max_segments=1)[0]) == MAX_SEGMENT_CHARS


def test_symbol_segment_terms_combine_name_and_qualified_name_bounded() -> None:
    assert symbol_segment_terms("SpendReporter", "src/spend.SpendReporter") == (
        "spend",
        "reporter",
        "src",
    )
    assert symbol_segment_text("SpendReporter", "src/spend.SpendReporter") == "spend reporter src"

    labels = [f"name{label}" for label in _letter_segments(MAX_SEGMENTS_PER_SYMBOL + 4)]
    raw_name = "_".join(labels)
    terms = symbol_segment_terms(raw_name, "src/any.Module")
    assert len(terms) == MAX_SEGMENTS_PER_SYMBOL
    assert terms[0] == labels[0]
