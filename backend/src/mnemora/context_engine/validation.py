"""Validation translation convention for the context engine (S11).

Direct pydantic model construction keeps raising `pydantic.ValidationError`,
because the models are the schema. Untrusted input boundaries (API payloads,
stored JSON) go through a `validate_*` helper instead: it constructs the model
and translates any `ValidationError` into the typed `ContextValidationError`
with a compact `invalid <label>: <field>: <message>` summary, preserving the
original error as `__cause__`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError

from mnemora.context_engine.errors import ContextValidationError
from mnemora.context_engine.models import ContextRequest


def translate_validation_error(exc: ValidationError, *, label: str) -> ContextValidationError:
    """Translate a pydantic validation error into the typed domain error."""
    details: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"]) or label
        details.append(f"{location}: {error['msg']}")
    return ContextValidationError(f"invalid {label}: {'; '.join(details)}")


def validate_context_request(raw: Mapping[str, Any]) -> ContextRequest:
    """Build a ContextRequest from a raw mapping or raise ContextValidationError."""
    try:
        return ContextRequest.model_validate(dict(raw))
    except ValidationError as exc:
        raise translate_validation_error(exc, label="context request") from exc


__all__ = ["translate_validation_error", "validate_context_request"]
