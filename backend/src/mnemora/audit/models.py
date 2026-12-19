"""Append-only audit event model (S9, D6)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Self
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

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
    if isinstance(value, dict):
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


class AuditEvent(BaseModel):
    """One append-only governance/traceability event.

    `payload` carries identifiers and metadata only; secrets and content never
    belong in audit events.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(default_factory=_new_id, min_length=1)
    tenant_id: str = Field(default="default", min_length=1)
    project_id: str = Field(min_length=1)
    actor: str = Field(min_length=1)
    action: str = Field(min_length=1)
    subject_type: str = Field(min_length=1)
    subject_id: str = Field(min_length=1)
    payload: dict[str, object] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=_utc_now)

    @model_validator(mode="after")
    def _validate_payload_keys(self) -> Self:
        found = _forbidden_key(self.payload)
        if found is not None:
            raise AuditValidationError(
                f"audit payload must not include secrets or content key {found!r}"
            )
        return self


__all__ = ["AuditEvent"]
