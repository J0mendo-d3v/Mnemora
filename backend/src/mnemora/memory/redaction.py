"""Deterministic removal of deleted text from stored free-text quotes."""

from __future__ import annotations

from collections.abc import Iterable

REDACTED_MARKER = "[REDACTED]"


def _targets(targets: Iterable[str]) -> tuple[str, ...]:
    return tuple(
        sorted(
            {target for target in targets if target and target != REDACTED_MARKER},
            key=len,
            reverse=True,
        )
    )


def scrub_text(text: str, targets: Iterable[str]) -> str:
    """Replace every occurrence of the target texts with the redaction marker."""
    cleaned = text
    for target in _targets(targets):
        if target in cleaned:
            cleaned = cleaned.replace(target, REDACTED_MARKER)
    return cleaned


def scrub_json_value(value: object, targets: Iterable[str]) -> object:
    """Recursively scrub string values in a JSON-like structure."""
    cleaned_targets = _targets(targets)
    if isinstance(value, str):
        return scrub_text(value, cleaned_targets)
    if isinstance(value, list):
        return [scrub_json_value(item, cleaned_targets) for item in value]
    if isinstance(value, dict):
        return {key: scrub_json_value(item, cleaned_targets) for key, item in value.items()}
    return value


__all__ = ["REDACTED_MARKER", "scrub_json_value", "scrub_text"]
