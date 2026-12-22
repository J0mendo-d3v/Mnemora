"""NFKC-aware secret scanning and redaction shared by backend consumers (S6)."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence


def normalize_for_scan(text: str) -> str:
    """Return the NFKC-normalized form used for compatibility-character scans."""
    return unicodedata.normalize("NFKC", text)


def _mapped_nfkc(text: str) -> tuple[str, tuple[int, ...], tuple[int, ...]] | None:
    """Return compatibility-normalized text plus each normalized index's source span."""
    if text.isascii():
        return None
    parts: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    for index, char in enumerate(text):
        normalized_char = unicodedata.normalize("NFKC", char)
        if not normalized_char:
            continue
        parts.append(normalized_char)
        starts.extend([index] * len(normalized_char))
        ends.extend([index + 1] * len(normalized_char))
    normalized = "".join(parts)
    if normalized == text:
        return None
    return normalized, tuple(starts), tuple(ends)


def contains_secret_pattern(text: str, patterns: Sequence[re.Pattern[str]]) -> bool:
    """Return True when raw or NFKC-normalized text matches any pattern."""
    if any(pattern.search(text) for pattern in patterns):
        return True
    normalized = normalize_for_scan(text)
    return normalized != text and any(pattern.search(normalized) for pattern in patterns)


def redact_secret_spans(
    text: str,
    patterns: Sequence[re.Pattern[str]],
    marker: str,
) -> tuple[str, int]:
    """Redact every pattern match in raw and NFKC-normalized text with stable counts."""
    redacted = text
    redactions = 0
    for pattern in patterns:
        redacted, replaced = pattern.subn(marker, redacted)
        redactions += replaced
        mapping = _mapped_nfkc(redacted)
        if mapping is None:
            continue
        normalized, starts, ends = mapping
        spans: list[tuple[int, int]] = []
        for match in pattern.finditer(normalized):
            if match.start() == match.end():
                continue
            start = starts[match.start()]
            end = ends[match.end() - 1]
            if spans and start <= spans[-1][1]:
                spans[-1] = (spans[-1][0], max(spans[-1][1], end))
            else:
                spans.append((start, end))
        for start, end in reversed(spans):
            redacted = f"{redacted[:start]}{marker}{redacted[end:]}"
        redactions += len(spans)
    return redacted, redactions
