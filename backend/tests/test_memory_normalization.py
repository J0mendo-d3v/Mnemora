"""Tests for deterministic memory normalization and content hashing (D3)."""

import hashlib

from mnemora.memory.normalization import content_hash, normalize_content


def test_normalize_content_applies_nfkc_casefold_and_collapsed_whitespace() -> None:
    assert normalize_content("  Hello   WORLD \n\tfoo  ") == "hello world foo"
    assert normalize_content("Cafe\u0301") == "caf\u00e9"
    assert normalize_content("\uff46\uff49\uff4c\uff45") == "file"
    assert normalize_content("STRASSE") == normalize_content("stra\u00dfe")


def test_normalize_content_is_idempotent() -> None:
    normalized = normalize_content("  Multi\tLine\r\nContent  ")
    assert normalize_content(normalized) == normalized


def test_content_hash_is_sha256_of_normalized_content() -> None:
    expected = hashlib.sha256(b"hello world").hexdigest()

    assert content_hash("  Hello   WORLD ") == expected
    assert content_hash("hello world") == expected
    assert len(content_hash("anything")) == 64
    assert content_hash("one") != content_hash("two")
