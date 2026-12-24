"""One-time human confirmation before memory text leaves the machine (S15).

The confirmation names the provider and model the text will be sent to. It is
stored outside the memory database so the memory database never holds provider
configuration or credentials. A missing, unreadable or malformed file means no
confirmation exists; the curator model stays off and the deterministic rules run.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import cast

from mnemora.curator.model import MAX_CURATOR_MODEL_EXCERPT_CHARS, MAX_CURATOR_MODEL_EXCERPTS


def confirmation_text(*, provider: str, model: str) -> str:
    """Return the human-readable confirmation naming the provider and model."""
    return (
        "Confirm that Mnemora may send the text of the memory under review, a few related "
        f"candidates and up to {MAX_CURATOR_MODEL_EXCERPTS} evidence excerpts of up to "
        f"{MAX_CURATOR_MODEL_EXCERPT_CHARS} characters each to provider {provider!r} with "
        f"model {model!r} to draft reviewable memory proposals. Nothing is applied automatically."
    )


_DISCLOSURE = hashlib.sha256(confirmation_text(provider="", model="").encode()).hexdigest()


class CuratorModelConsentStore:
    """Persistent record of confirmed `(provider, model)` pairs."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    def _read(self) -> list[tuple[str, str]]:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(raw, dict):
            return []
        entries = cast(dict[str, object], raw).get("confirmations")
        if not isinstance(entries, list):
            return []
        pairs: list[tuple[str, str]] = []
        for entry in cast(list[object], entries):
            if not isinstance(entry, dict):
                continue
            mapping = cast(dict[str, object], entry)
            if mapping.get("disclosure") != _DISCLOSURE:
                continue  # confirmed for another disclosure: a new confirmation is needed
            provider = mapping.get("provider")
            model = mapping.get("model")
            if isinstance(provider, str) and provider and isinstance(model, str) and model:
                pairs.append((provider, model))
        return pairs

    def is_confirmed(self, *, provider: str, model: str) -> bool:
        """Return True only when this exact provider and model were confirmed."""
        return (provider, model) in self._read()

    def confirm(self, *, provider: str, model: str) -> None:
        """Record an explicit one-time confirmation for provider and model."""
        if not isinstance(provider, str) or not provider.strip():
            raise ValueError("provider is required")
        if not isinstance(model, str) or not model.strip():
            raise ValueError("model is required")
        existing = self._read()
        if (provider, model) not in existing:
            existing.append((provider, model))
        payload = {
            "confirmations": [
                {"provider": item_provider, "model": item_model, "disclosure": _DISCLOSURE}
                for item_provider, item_model in existing
            ]
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(
            json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )


__all__ = ["CuratorModelConsentStore", "confirmation_text"]
