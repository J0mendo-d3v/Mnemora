"""Typed proposal operations, proposal entities and decision results (S5, S12).

Every free-text field in an operation, the proposal summary and a reject reason
passes the shared secret filter so credential-like text is rejected before it
can be stored.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated, Literal, Self, cast
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator, model_validator

from mnemora.code_intel.paths import validate_relative_path
from mnemora.ingestion.sanitization import contains_secret_like
from mnemora.memory.enums import Confidence, MemoryKind, MemoryType, SourceTrust
from mnemora.memory.ingest import MAX_EXCERPT_CHARS
from mnemora.memory.kinds import normalize_applies_to_terms
from mnemora.proposals.enums import (
    ProposalAutomationStatus,
    ProposalOrigin,
    ProposalStatus,
    ProposalTier,
)

MAX_PROPOSAL_OPERATIONS = 20
MAX_SUMMARY_CHARS = 1000
MAX_ACTOR_CHARS = 128
MAX_REASON_CHARS = 1000
MAX_TOPIC_KEY_CHARS = 200
MAX_EVIDENCE_REF_CHARS = 256
# Declared display budget for the approval digest (S6, S8): the short digest is a
# prefix of the 64-character digest and the one-line summary clips the proposal
# summary to 120 characters. Both are human-facing only and never enter the model
# context.
SHORT_OPERATIONS_DIGEST_CHARS = 12
MAX_APPLY_SUMMARY_CHARS = 120


def _no_secret(value: str | None) -> str | None:
    if value is not None and contains_secret_like(value):
        raise ValueError("must not contain credential-like content")
    return value


def ensure_proposal_text_safe(value: str | None, *, field: str) -> None:
    """Raise when free text contains credential-like content."""
    if value is not None and contains_secret_like(value):
        raise ValueError(f"{field} must not contain credential-like content")


class _FrozenOperation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class CreateFields(_FrozenOperation):
    """Ingest fields carried by a create or supersede replacement."""

    memory_type: MemoryType = MemoryType.PROJECT_MEMORY
    content: str = Field(min_length=1)
    kind: MemoryKind = MemoryKind.FACT
    topic_key: str | None = Field(default=None, min_length=1, max_length=MAX_TOPIC_KEY_CHARS)
    applies_to: tuple[str, ...] | None = None
    confidence: Confidence = Confidence.MEDIUM
    actor: str = Field(default="proposal", min_length=1, max_length=MAX_ACTOR_CHARS)
    session_id: str = Field(default="proposal", min_length=1)
    harness: str = Field(default="proposal", min_length=1)
    event_type: str = Field(default="observation", min_length=1)
    source_type: str = Field(default="session", min_length=1)
    artifact_ref: str | None = Field(default=None, min_length=1, max_length=MAX_EVIDENCE_REF_CHARS)
    evidence_type: str = Field(default="artifact", min_length=1)
    evidence_refs: tuple[str, ...] = ()
    excerpt: str | None = Field(default=None, min_length=1, max_length=MAX_EXCERPT_CHARS)
    timestamp: datetime | None = None
    anchor_path: str | None = Field(default=None, min_length=1)
    anchor_qualified_name: str = Field(default="", max_length=512)
    anchor_file_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @field_validator(
        "content",
        "topic_key",
        "actor",
        "session_id",
        "harness",
        "event_type",
        "source_type",
        "artifact_ref",
        "evidence_type",
        "excerpt",
        "anchor_path",
        "anchor_qualified_name",
    )
    @classmethod
    def _free_text_no_secret(cls, value: str | None) -> str | None:
        return _no_secret(value)

    @field_validator("evidence_refs")
    @classmethod
    def _evidence_refs_no_secret(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for ref in value:
            _no_secret(ref)
        return value

    @field_validator("applies_to")
    @classmethod
    def _normalize_applies_to(cls, value: tuple[str, ...] | None) -> tuple[str, ...] | None:
        return normalize_applies_to_terms(value)

    @model_validator(mode="after")
    def _validate_anchor_fields(self) -> Self:
        if (self.anchor_path is None) != (self.anchor_file_sha256 is None):
            raise ValueError("anchor_path and anchor_file_sha256 must be provided together")
        if self.anchor_path is None and self.anchor_qualified_name:
            raise ValueError("anchor_qualified_name requires anchor_path")
        if self.anchor_path is not None:
            try:
                validate_relative_path(self.anchor_path)
            except ValueError as exc:
                raise ValueError(f"invalid anchor_path: {exc}") from exc
            if "\x00" in self.anchor_qualified_name:
                raise ValueError("anchor_qualified_name must not contain NUL bytes")
        return self


class CreateOperation(CreateFields):
    """Create a new memory candidate."""

    op: Literal["create"]


class _ReferencedOperation(_FrozenOperation):
    memory_id: str = Field(min_length=1)
    version_id: str = Field(min_length=1)
    reason: str = Field(min_length=1, max_length=MAX_REASON_CHARS)

    @field_validator("memory_id", "version_id", "reason")
    @classmethod
    def _text_no_secret(cls, value: str) -> str:
        return _no_secret(value) or ""


class SupersedeOperation(CreateFields):
    """Replace one current memory with a new valid fact or an existing replacement."""

    op: Literal["supersede"]
    memory_id: str = Field(min_length=1)
    version_id: str = Field(min_length=1)
    since: datetime
    reason: str = Field(min_length=1, max_length=MAX_REASON_CHARS)
    replacement_memory_id: str | None = Field(default=None, min_length=1)
    replacement_version_id: str | None = Field(default=None, min_length=1)

    @field_validator(
        "memory_id",
        "version_id",
        "reason",
        "replacement_memory_id",
        "replacement_version_id",
    )
    @classmethod
    def _text_no_secret(cls, value: str | None) -> str | None:
        return _no_secret(value)

    @model_validator(mode="after")
    def _validate_existing_replacement(self) -> Self:
        if (self.replacement_memory_id is None) != (self.replacement_version_id is None):
            raise ValueError(
                "replacement_memory_id and replacement_version_id must be provided together"
            )
        return self


class PromoteOperation(_ReferencedOperation):
    """Promote one CANDIDATE memory to ACTIVE."""

    op: Literal["promote"]


class DeprecateOperation(_ReferencedOperation):
    """Deprecate one memory."""

    op: Literal["deprecate"]


class ReinforceOperation(_ReferencedOperation):
    """Add evidence or a confidence change to one memory without changing state."""

    op: Literal["reinforce"]
    evidence_ref: str | None = Field(default=None, min_length=1, max_length=MAX_EVIDENCE_REF_CHARS)
    evidence_type: str = Field(default="artifact", min_length=1)
    excerpt: str | None = Field(default=None, min_length=1, max_length=MAX_EXCERPT_CHARS)
    confidence: Confidence | None = None

    @field_validator("evidence_ref", "evidence_type", "excerpt")
    @classmethod
    def _optional_text_no_secret(cls, value: str | None) -> str | None:
        return _no_secret(value)


class MergeSource(BaseModel):
    """One source memory merged into a target memory."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    memory_id: str = Field(min_length=1)
    version_id: str = Field(min_length=1)

    @field_validator("memory_id", "version_id")
    @classmethod
    def _text_no_secret(cls, value: str) -> str:
        return _no_secret(value) or ""


class MergeOperation(_ReferencedOperation):
    """Reinforce a target memory and retire the source memories merged into it."""

    op: Literal["merge"]
    sources: tuple[MergeSource, ...] = Field(min_length=1)

    @field_validator("sources")
    @classmethod
    def _sources_no_secret(cls, value: tuple[MergeSource, ...]) -> tuple[MergeSource, ...]:
        return value


type ProposalOperation = Annotated[
    CreateOperation
    | SupersedeOperation
    | PromoteOperation
    | DeprecateOperation
    | ReinforceOperation
    | MergeOperation,
    Field(discriminator="op"),
]

_OPERATION_ADAPTER: TypeAdapter[ProposalOperation] = TypeAdapter(ProposalOperation)


def referenced_memory_versions(operation: ProposalOperation) -> tuple[tuple[str, str], ...]:
    """Return `(memory_id, version_id)` pairs referenced by one operation."""
    if isinstance(operation, CreateOperation):
        return ()
    if isinstance(operation, MergeOperation):
        return (
            (operation.memory_id, operation.version_id),
            *((source.memory_id, source.version_id) for source in operation.sources),
        )
    if (
        isinstance(operation, SupersedeOperation)
        and operation.replacement_memory_id is not None
        and operation.replacement_version_id is not None
    ):
        return (
            (operation.memory_id, operation.version_id),
            (operation.replacement_memory_id, operation.replacement_version_id),
        )
    return ((operation.memory_id, operation.version_id),)


class MemoryProposal(BaseModel):
    """A grouped, versioned set of memory changes awaiting review."""

    model_config = ConfigDict(frozen=True)

    id: str = Field(default_factory=lambda: str(uuid4()), min_length=1)
    tenant_id: str = Field(default="default", min_length=1)
    project_id: str = Field(min_length=1)
    origin: ProposalOrigin = ProposalOrigin.AGENT
    status: ProposalStatus | ProposalAutomationStatus = ProposalStatus.PENDING
    tier: ProposalTier = ProposalTier.TIER_3
    summary: str = Field(min_length=1, max_length=MAX_SUMMARY_CHARS)
    operations: tuple[ProposalOperation, ...] = Field(max_length=MAX_PROPOSAL_OPERATIONS)
    base_versions: dict[str, str] = Field(default_factory=dict)
    base_states: dict[str, str] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    decided_at: datetime | None = None
    decided_by: str | None = None

    @field_validator("summary")
    @classmethod
    def _summary_no_secret(cls, value: str) -> str:
        return _no_secret(value) or ""

    @field_validator("decided_by")
    @classmethod
    def _decided_by_no_secret(cls, value: str | None) -> str | None:
        return _no_secret(value)

    @property
    def operations_digest(self) -> str:
        """Deterministic digest of the stored operations (S6)."""
        return operations_digest(self.operations)


class ProposalDecisionRecord(BaseModel):
    """Stored apply/reject result replayed for a repeated idempotency key."""

    model_config = ConfigDict(frozen=True)

    id: str = Field(default_factory=lambda: str(uuid4()), min_length=1)
    tenant_id: str = Field(default="default", min_length=1)
    project_id: str = Field(min_length=1)
    proposal_id: str = Field(min_length=1)
    action: Literal["apply", "reject"]
    idempotency_key: str = Field(min_length=1)
    status: ProposalStatus
    actor: str = Field(min_length=1)
    reason: str | None = None
    stale_memory_id: str | None = None
    result_json: str = Field(min_length=2)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ProposalDecisionResult(BaseModel):
    """Outcome of applying or rejecting one proposal."""

    model_config = ConfigDict(frozen=True)

    proposal: MemoryProposal
    changed_memory_ids: tuple[str, ...] = ()
    stale_memory_id: str | None = None
    replayed: bool = False


class ProposalInverse(BaseModel):
    """One append-only before-snapshot for a proposal operation (S16)."""

    model_config = ConfigDict(frozen=True)

    id: str = Field(default_factory=lambda: str(uuid4()), min_length=1)
    tenant_id: str = Field(default="default", min_length=1)
    project_id: str = Field(min_length=1)
    proposal_id: str = Field(min_length=1)
    operation_index: int = Field(ge=0)
    operation_name: str = Field(min_length=1)
    memory_id: str | None = Field(default=None, min_length=1)
    before_snapshot: dict[str, object] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class Tier2DigestEntry(BaseModel):
    """One auto-applied Tier 2 proposal in the human review digest (S16)."""

    model_config = ConfigDict(frozen=True)

    proposal_id: str = Field(min_length=1)
    summary: str
    operations: tuple[ProposalOperation, ...]
    evidence_trust: tuple[SourceTrust, ...]
    applied_at: datetime
    window_end: datetime
    undo_available: bool


class Tier2Digest(BaseModel):
    """Read-only, bounded digest of auto-applied Tier 2 proposals (S16)."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    generated_at: datetime
    limit: int = Field(ge=1)
    entries: tuple[Tier2DigestEntry, ...]


def operations_to_json(operations: Sequence[ProposalOperation]) -> str:
    """Serialize proposal operations deterministically for storage."""
    return json.dumps(
        [operation.model_dump(mode="json") for operation in operations],
        ensure_ascii=False,
        separators=(",", ":"),
    )


def operations_from_json(value: object) -> tuple[ProposalOperation, ...]:
    """Parse stored proposal operations back into typed models."""
    raw = json.loads(str(value))
    if not isinstance(raw, list):
        raise ValueError("stored operations must be a JSON array")
    return tuple(_OPERATION_ADAPTER.validate_python(item) for item in raw)


def operations_digest(operations: Sequence[ProposalOperation]) -> str:
    """Return the deterministic sha256 digest of the canonical operations JSON."""
    return hashlib.sha256(operations_to_json(operations).encode("utf-8")).hexdigest()


def base_versions_to_json(base_versions: dict[str, str]) -> str:
    """Serialize stored base versions deterministically."""
    return json.dumps(base_versions, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def base_versions_from_json(value: object) -> dict[str, str]:
    """Parse stored base versions as a string-to-string mapping."""
    raw = json.loads(str(value))
    if not isinstance(raw, dict):
        raise ValueError("stored base_versions must be a JSON object")
    parsed: dict[str, str] = {}
    for key, item in cast(dict[object, object], raw).items():
        if not isinstance(key, str) or not isinstance(item, str):
            raise ValueError("stored base_versions must map strings to strings")
        parsed[key] = item
    return parsed


__all__ = [
    "MAX_APPLY_SUMMARY_CHARS",
    "MAX_PROPOSAL_OPERATIONS",
    "MAX_TOPIC_KEY_CHARS",
    "SHORT_OPERATIONS_DIGEST_CHARS",
    "CreateFields",
    "CreateOperation",
    "DeprecateOperation",
    "MemoryProposal",
    "MergeOperation",
    "MergeSource",
    "PromoteOperation",
    "ProposalDecisionRecord",
    "ProposalDecisionResult",
    "ProposalInverse",
    "ProposalOperation",
    "ReinforceOperation",
    "SupersedeOperation",
    "Tier2Digest",
    "Tier2DigestEntry",
    "base_versions_from_json",
    "base_versions_to_json",
    "ensure_proposal_text_safe",
    "operations_digest",
    "operations_from_json",
    "operations_to_json",
    "referenced_memory_versions",
]
