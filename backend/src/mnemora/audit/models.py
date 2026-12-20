"""Append-only audit event model (S9, D6).

Direct model construction raises ``pydantic.ValidationError``. Trust boundaries
use ``AuditEvent.parse(...)`` (or ``validate_audit_payload`` before persistence)
to receive the typed ``AuditValidationError`` while keeping messages intact.
"""

from __future__ import annotations

import copy
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from typing import Self
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from mnemora.audit.errors import AuditValidationError

_FORBIDDEN_PAYLOAD_KEYS = frozenset(
    {
        "content",
        "prompt",
        "reasoning",
        "secret",
        "secrets",
        "password",
        "api_key",
        "private_key",
        "credentials",
    }
)


def _new_id() -> str:
    return str(uuid4())


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _forbidden_key(value: object) -> str | None:
    if isinstance(value, Mapping):
        for key, nested in value.items():
            if isinstance(key, str) and key.lower() in _FORBIDDEN_PAYLOAD_KEYS:
                return key
            found = _forbidden_key(nested)
            if found is not None:
                return found
    elif isinstance(value, (list, tuple)):
        for item in value:
            found = _forbidden_key(item)
            if found is not None:
                return found
    return None


def validate_audit_payload(payload: object) -> None:
    """Reject payloads containing forbidden secret or content keys."""
    found = _forbidden_key(payload)
    if found is not None:
        raise AuditValidationError(
            f"audit payload must not include secrets or content key {found!r}"
        )


class FrozenMapping(Mapping[str, object]):
    """Read-only mapping snapshot used for audit event payloads."""

    __slots__ = ("_data",)
    _data: dict[str, object]

    def __init__(self, data: Mapping[str, object] | None = None) -> None:
        object.__setattr__(self, "_data", dict(data or {}))

    def __getitem__(self, key: str) -> object:
        return self._data[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._data)

    def __len__(self) -> int:
        return len(self._data)

    def __setattr__(self, name: str, value: object) -> None:
        raise TypeError("audit payload mapping is immutable")

    def __delattr__(self, name: str) -> None:
        raise TypeError("audit payload mapping is immutable")

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Mapping):
            return dict(self._data) == dict(other)
        return NotImplemented

    def __repr__(self) -> str:
        return f"FrozenMapping({self._data!r})"


def _detach_and_freeze(value: object) -> object:
    if isinstance(value, Mapping):
        return FrozenMapping({key: _detach_and_freeze(nested) for key, nested in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_detach_and_freeze(item) for item in value)
    return copy.deepcopy(value)


def thaw_payload(payload: object) -> object:
    """Convert a frozen payload snapshot back into JSON-serializable containers."""
    if isinstance(payload, Mapping):
        return {key: thaw_payload(value) for key, value in payload.items()}
    if isinstance(payload, (tuple, list)):
        return [thaw_payload(item) for item in payload]
    return payload


def _audit_validation_error(exc: ValidationError) -> AuditValidationError:
    parts: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"])
        message = str(error["msg"])
        parts.append(f"{location}: {message}" if location else message)
    return AuditValidationError("; ".join(parts))


class AuditEvent(BaseModel):
    """One append-only governance/traceability event.

    `payload` carries identifiers and metadata only; secrets and content never
    belong in audit events. The payload is deep-copied into an immutable
    snapshot at construction and revalidated at the repository boundary.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)

    id: str = Field(default_factory=_new_id, min_length=1)
    tenant_id: str = Field(default="default", min_length=1)
    project_id: str = Field(min_length=1)
    actor: str = Field(min_length=1)
    action: str = Field(min_length=1)
    subject_type: str = Field(min_length=1)
    subject_id: str = Field(min_length=1)
    payload: FrozenMapping = Field(default_factory=FrozenMapping)
    created_at: datetime = Field(default_factory=_utc_now)

    @field_validator("payload", mode="before")
    @classmethod
    def _snapshot_payload(cls, value: object) -> FrozenMapping:
        frozen = _detach_and_freeze(value)
        if not isinstance(frozen, FrozenMapping):
            raise ValueError("audit payload must be a mapping")
        return frozen

    @model_validator(mode="after")
    def _validate_payload_keys(self) -> Self:
        validate_audit_payload(self.payload)
        return self

    @classmethod
    def parse(cls, data: object) -> Self:
        """Build an event, translating pydantic errors into AuditValidationError."""
        try:
            return cls.model_validate(data)
        except ValidationError as exc:
            raise _audit_validation_error(exc) from exc


__all__ = [
    "AuditEvent",
    "FrozenMapping",
    "thaw_payload",
    "validate_audit_payload",
]
