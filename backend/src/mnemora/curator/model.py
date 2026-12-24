"""Harness-agnostic curator model port, profile and request/response contract (S15).

The curator model is optional: it only drafts reviewable proposals and never
applies anything, and the deterministic rules remain the fallback. A profile
pins provider, model, parameters and prompt version so a drafted proposal can
always be traced back to the exact configuration that produced it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from mnemora.embeddings.hashing import length_prefixed_sha256
from mnemora.ingestion.sanitization import contains_secret_like
from mnemora.memory.enums import MemoryKind

DEFAULT_CURATOR_MODEL_PROMPT_VERSION = "curator-prompt-v1"
DEFAULT_CURATOR_MODEL_TEMPERATURE = 0.0
DEFAULT_CURATOR_MODEL_MAX_TOKENS = 512
MAX_CURATOR_MODEL_TOKENS = 4096
MAX_CURATOR_MODEL_TEMPERATURE = 2.0
MAX_CURATOR_MODEL_CONTENT_CHARS = 2000
MAX_CURATOR_MODEL_CANDIDATES = 5
MAX_CURATOR_MODEL_EXCERPTS = 5
MAX_CURATOR_MODEL_EXCERPT_CHARS = 500
MAX_CURATOR_MODEL_REQUEST_CHARS = 16000
MAX_CURATOR_MODEL_RESPONSE_BYTES = 65536
MAX_CURATOR_MODEL_REASON_CHARS = 1000
REQUEST_TOO_LARGE_ERROR_TYPE = "curator_request_too_large"
MAX_CURATOR_MODEL_TOPIC_KEY_CHARS = 200

CuratorRelationKind = Literal["same", "replaces", "different"]


class CuratorModelError(Exception):
    """Base class for curator model errors."""


class CuratorModelValidationError(CuratorModelError):
    """Raised when a profile, request or response violates the fixed contract."""


class CuratorModelSecretBlockedError(CuratorModelError):
    """Raised when outbound text matches the secret filter; the call is blocked."""


class CuratorModelUnavailableError(CuratorModelError):
    """Raised when the model transport fails, times out or returns no usable answer."""


@dataclass(frozen=True, slots=True)
class CuratorModelProfile:
    """Configuration that produced a drafted proposal; pinned per model choice."""

    provider_id: str
    model_id: str
    prompt_version: str = DEFAULT_CURATOR_MODEL_PROMPT_VERSION
    temperature: float = DEFAULT_CURATOR_MODEL_TEMPERATURE
    max_tokens: int = DEFAULT_CURATOR_MODEL_MAX_TOKENS
    reasoning_effort: str | None = None

    def __post_init__(self) -> None:
        for name in ("provider_id", "model_id", "prompt_version"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise CuratorModelValidationError(f"profile.{name} must be a non-empty string")
        if (
            isinstance(self.temperature, bool)
            or not isinstance(self.temperature, (int, float))
            or not 0.0 <= float(self.temperature) <= MAX_CURATOR_MODEL_TEMPERATURE
        ):
            raise CuratorModelValidationError(
                f"profile.temperature must be between 0 and {MAX_CURATOR_MODEL_TEMPERATURE}"
            )
        if (
            isinstance(self.max_tokens, bool)
            or not isinstance(self.max_tokens, int)
            or not 1 <= self.max_tokens <= MAX_CURATOR_MODEL_TOKENS
        ):
            raise CuratorModelValidationError(
                f"profile.max_tokens must be between 1 and {MAX_CURATOR_MODEL_TOKENS}"
            )
        if self.reasoning_effort is not None and (
            not isinstance(self.reasoning_effort, str) or not self.reasoning_effort.strip()
        ):
            raise CuratorModelValidationError(
                "profile.reasoning_effort must be a non-empty string when present"
            )

    @property
    def profile_id(self) -> str:
        """Deterministic identity over every field that changes model output."""
        return length_prefixed_sha256(
            (
                self.provider_id,
                self.model_id,
                self.prompt_version,
                f"{float(self.temperature):.4f}",
                str(self.max_tokens),
                self.reasoning_effort or "",
            )
        )


class CuratorModelMemory(BaseModel):
    """Bounded memory text sent to the model: one memory or one candidate."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    memory_id: str = Field(min_length=1)
    content: str = Field(min_length=1, max_length=MAX_CURATOR_MODEL_CONTENT_CHARS)
    memory_type: str = Field(min_length=1)
    kind: MemoryKind = MemoryKind.FACT
    topic_key: str | None = Field(
        default=None, min_length=1, max_length=MAX_CURATOR_MODEL_TOPIC_KEY_CHARS
    )

    def payload(self) -> dict[str, object]:
        """Return the minimal JSON-ready representation sent to the model."""
        return {
            "memory_id": self.memory_id,
            "content": self.content,
            "memory_type": self.memory_type,
            "kind": self.kind.value,
            "topic_key": self.topic_key,
        }


class CuratorModelRequest(BaseModel):
    """Exactly what leaves the machine: one memory, a few candidates, excerpts."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    memory: CuratorModelMemory
    candidates: tuple[CuratorModelMemory, ...] = Field(
        default=(), max_length=MAX_CURATOR_MODEL_CANDIDATES
    )
    excerpts: tuple[str, ...] = Field(default=(), max_length=MAX_CURATOR_MODEL_EXCERPTS)

    @field_validator("candidates")
    @classmethod
    def _candidates_distinct(
        cls, value: tuple[CuratorModelMemory, ...]
    ) -> tuple[CuratorModelMemory, ...]:
        ids = [candidate.memory_id for candidate in value]
        if len(set(ids)) != len(ids):
            raise ValueError("candidates must have distinct memory ids")
        return value

    @field_validator("excerpts")
    @classmethod
    def _bounded_excerpts(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for excerpt in value:
            if not excerpt.strip():
                raise ValueError("excerpts must not be empty")
            if len(excerpt) > MAX_CURATOR_MODEL_EXCERPT_CHARS:
                raise ValueError(
                    f"excerpt must be at most {MAX_CURATOR_MODEL_EXCERPT_CHARS} characters"
                )
        return value

    @model_validator(mode="after")
    def _validate(self) -> CuratorModelRequest:
        if any(candidate.memory_id == self.memory.memory_id for candidate in self.candidates):
            raise ValueError("candidates must not include the memory under review")
        if self.payload_chars > MAX_CURATOR_MODEL_REQUEST_CHARS:
            raise PydanticCustomError(
                REQUEST_TOO_LARGE_ERROR_TYPE,
                "request must serialize to at most {limit} characters",
                {"limit": MAX_CURATOR_MODEL_REQUEST_CHARS},
            )
        return self

    @property
    def candidate_ids(self) -> tuple[str, ...]:
        """Return the candidate ids the response may reference."""
        return tuple(candidate.memory_id for candidate in self.candidates)

    def prompt_payload(self) -> dict[str, object]:
        """Return the bounded JSON structure sent as the model's user message."""
        return {
            "task": "draft_memory_relation_proposals",
            "memory": self.memory.payload(),
            "candidates": [candidate.payload() for candidate in self.candidates],
            "excerpts": list(self.excerpts),
        }

    @property
    def payload_chars(self) -> int:
        """Return the serialized character count of the outbound payload."""
        return len(json.dumps(self.prompt_payload(), ensure_ascii=False))


class CuratorModelRelation(BaseModel):
    """One relation the model drafted between the memory under review and a candidate."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    memory_id: str = Field(min_length=1)
    relation: CuratorRelationKind
    reason: str = Field(min_length=1, max_length=MAX_CURATOR_MODEL_REASON_CHARS)

    @field_validator("memory_id", "reason")
    @classmethod
    def _no_secret(cls, value: str) -> str:
        if contains_secret_like(value):
            raise ValueError("must not contain credential-like content")
        return value


class CuratorModelResponse(BaseModel):
    """Fixed response schema; anything that does not validate is discarded."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    relations: tuple[CuratorModelRelation, ...] = Field(
        default=(), max_length=MAX_CURATOR_MODEL_CANDIDATES
    )
    kind: MemoryKind | None = None
    topic_key: str | None = Field(
        default=None, min_length=1, max_length=MAX_CURATOR_MODEL_TOPIC_KEY_CHARS
    )

    @field_validator("topic_key")
    @classmethod
    def _topic_key_no_secret(cls, value: str | None) -> str | None:
        if value is not None and contains_secret_like(value):
            raise ValueError("must not contain credential-like content")
        return value


def ensure_curator_request_safe(request: CuratorModelRequest) -> None:
    """Block the call when any outbound text matches the secret filter (S15)."""
    values: list[str | None] = [request.memory.content, request.memory.topic_key]
    values.extend(request.excerpts)
    for candidate in request.candidates:
        values.extend((candidate.content, candidate.topic_key))
    if any(value and contains_secret_like(value) for value in values):
        raise CuratorModelSecretBlockedError(
            "curator model request contains credential-like content; call blocked"
        )


class CuratorModel(Protocol):
    """Port a harness or transport implements to draft proposals (S15)."""

    def get_profile(self) -> CuratorModelProfile: ...

    def draft(self, request: CuratorModelRequest) -> CuratorModelResponse: ...


class CuratorModelConsent(Protocol):
    """Confirmation store consulted before any memory text leaves the machine."""

    def is_confirmed(self, *, provider: str, model: str) -> bool: ...


__all__ = [
    "DEFAULT_CURATOR_MODEL_MAX_TOKENS",
    "DEFAULT_CURATOR_MODEL_PROMPT_VERSION",
    "DEFAULT_CURATOR_MODEL_TEMPERATURE",
    "MAX_CURATOR_MODEL_CANDIDATES",
    "MAX_CURATOR_MODEL_CONTENT_CHARS",
    "MAX_CURATOR_MODEL_EXCERPTS",
    "MAX_CURATOR_MODEL_EXCERPT_CHARS",
    "MAX_CURATOR_MODEL_REASON_CHARS",
    "MAX_CURATOR_MODEL_REQUEST_CHARS",
    "MAX_CURATOR_MODEL_RESPONSE_BYTES",
    "MAX_CURATOR_MODEL_TEMPERATURE",
    "MAX_CURATOR_MODEL_TOKENS",
    "MAX_CURATOR_MODEL_TOPIC_KEY_CHARS",
    "CuratorModel",
    "CuratorModelConsent",
    "CuratorModelError",
    "CuratorModelMemory",
    "CuratorModelProfile",
    "CuratorModelRelation",
    "CuratorModelRequest",
    "CuratorModelResponse",
    "CuratorModelSecretBlockedError",
    "CuratorModelUnavailableError",
    "CuratorModelValidationError",
    "CuratorRelationKind",
    "ensure_curator_request_safe",
]
