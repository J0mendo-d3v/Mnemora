"""Deterministic helpers for drafting and translating memory proposals (S5)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from typing import cast

from pydantic import BaseModel

from mnemora.ingestion.sanitization import ensure_no_secrets
from mnemora.memory.entities import MemoryItem, ensure_memory_scope
from mnemora.memory.enums import SourceTrust
from mnemora.memory.errors import MemoryValidationError
from mnemora.memory.ingest import IngestRequest
from mnemora.memory.kinds import normalize_applies_to_terms
from mnemora.memory.normalization import content_hash, normalize_content
from mnemora.memory.redaction import REDACTED_MARKER, scrub_text
from mnemora.memory.validity import canonical_utc_text
from mnemora.proposals.models import (
    CreateFields,
    MemoryProposal,
    ProposalDecisionResult,
    ProposalOperation,
    operations_from_json,
    operations_to_json,
    referenced_memory_versions,
)
from mnemora.security import SECRET_PATTERNS, redact_secret_spans

_STRUCTURAL_OPERATION_KEYS = frozenset(
    {
        "op",
        "memory_id",
        "version_id",
        "memory_type",
        "kind",
        "confidence",
        "since",
        "timestamp",
        "replacement_memory_id",
        "replacement_version_id",
    }
)


def memory_snapshot(item: MemoryItem) -> str:
    """Serialize the mutable memory facts a proposal depends on."""
    valid_to = "" if item.valid_to is None else canonical_utc_text(item.valid_to)
    return f"{item.state.value}|{valid_to}|{item.superseded_by or ''}"


def operation_names(operations: tuple[ProposalOperation, ...]) -> list[str]:
    """Return the operation discriminators in proposal order."""
    return [operation.op for operation in operations]


def proposal_references_memory(proposal: MemoryProposal, memory_id: str) -> bool:
    """Return True when any stored operation or base version names the memory."""
    if memory_id in proposal.base_versions:
        return True
    return any(
        referenced == memory_id
        for operation in proposal.operations
        for referenced, _version in referenced_memory_versions(operation)
    )


def proposal_references_any_memory(proposal: MemoryProposal, memory_ids: Sequence[str]) -> bool:
    """Return True when the proposal references any of the given memory ids."""
    return any(proposal_references_memory(proposal, memory_id) for memory_id in memory_ids)


def proposal_originates_from_session(proposal: MemoryProposal, session_id: str) -> bool:
    """Return True when a create-like operation was drafted from the session."""
    return any(
        getattr(operation, "session_id", None) == session_id for operation in proposal.operations
    )


def _redact_free_text(value: str) -> str:
    redacted, _ = redact_secret_spans(value, SECRET_PATTERNS, REDACTED_MARKER)
    return redacted


def _redact_model_value(value: object, *, key: str) -> object:
    if isinstance(value, str):
        if key in _STRUCTURAL_OPERATION_KEYS:
            return value
        return _redact_free_text(value)
    if isinstance(value, BaseModel):
        return _redact_model(value)
    if isinstance(value, tuple):
        return tuple(_redact_model_value(item, key=key) for item in value)
    if isinstance(value, list):
        return [_redact_model_value(item, key=key) for item in value]
    if isinstance(value, dict):
        return {
            str(item_key): _redact_model_value(item_value, key=str(item_key))
            for item_key, item_value in value.items()
        }
    return value


def _redact_model(model: BaseModel) -> BaseModel:
    updates: dict[str, object] = {}
    for field_name in type(model).model_fields:
        current = getattr(model, field_name)
        redacted = _redact_model_value(current, key=field_name)
        if redacted != current:
            updates[field_name] = redacted
    if not updates:
        return model
    return model.model_copy(update=updates)


def redact_proposal_free_text(proposal: MemoryProposal) -> MemoryProposal:
    """Return a copy with credential-like spans redacted from all free text.

    Redaction never re-validates the redacted operations, so growing a value
    past a field length limit cannot fail the digest.
    """
    redacted_operations = tuple(
        cast(ProposalOperation, _redact_model(operation)) for operation in proposal.operations
    )
    summary = _redact_free_text(proposal.summary)
    if summary == proposal.summary and redacted_operations == proposal.operations:
        return proposal
    return proposal.model_copy(update={"summary": summary, "operations": redacted_operations})


def scrub_proposal_text(
    proposal: MemoryProposal, targets: Sequence[str]
) -> tuple[MemoryProposal, bool] | None:
    """Remove deleted text from a proposal summary and free-text operation fields."""
    raw_operations = json.loads(operations_to_json(proposal.operations))
    changed = False
    for item in raw_operations:
        for field in ("content", "topic_key", "reason", "excerpt"):
            value = item.get(field)
            if isinstance(value, str):
                cleaned = scrub_text(value, targets).replace(REDACTED_MARKER, "*")
                if cleaned != value:
                    item[field] = cleaned
                    changed = True
    operations = proposal.operations
    if changed:
        try:
            operations = operations_from_json(json.dumps(raw_operations, ensure_ascii=False))
        except ValueError:
            return None
    summary = scrub_text(proposal.summary, targets).replace(REDACTED_MARKER, "*")
    if operations == proposal.operations and summary == proposal.summary:
        return proposal, False
    return proposal.model_copy(update={"summary": summary, "operations": operations}), True


def build_ingest_request(
    operation: CreateFields,
    *,
    proposal: MemoryProposal,
    index: int,
    observed_at: datetime,
    source_trust: SourceTrust = SourceTrust.UNTRUSTED,
) -> IngestRequest:
    """Translate one create-like proposal operation into a Curator request."""
    refs = tuple(operation.evidence_refs)
    terms = normalize_applies_to_terms(operation.applies_to)
    ensure_no_secrets(
        (
            operation.content,
            operation.actor,
            operation.session_id,
            operation.harness,
            operation.topic_key,
            operation.artifact_ref,
            operation.excerpt,
            *(terms or ()),
            *refs,
        )
    )
    ensure_memory_scope(operation.memory_type, proposal.project_id)
    normalized = normalize_content(operation.content)
    if not normalized:
        raise MemoryValidationError("content is empty after normalization")
    return IngestRequest(
        tenant_id=proposal.tenant_id,
        project_id=proposal.project_id,
        memory_type=operation.memory_type,
        content=operation.content.strip(),
        content_hash=content_hash(normalized),
        actor=operation.actor,
        session_id=operation.session_id,
        harness=operation.harness,
        event_type=operation.event_type,
        confidence=operation.confidence,
        source_type=operation.source_type,
        artifact_ref=operation.artifact_ref,
        evidence_type=operation.evidence_type,
        evidence_refs=refs,
        excerpt=operation.excerpt,
        observed_at=observed_at,
        idempotency_key=f"proposal:{proposal.id}:{index}",
        kind=operation.kind,
        topic_key=operation.topic_key,
        valid_from=None,
        applies_to=terms,
        source_trust=source_trust,
    )


def result_to_json(result: ProposalDecisionResult) -> str:
    """Serialize a decision result for idempotent replay."""
    payload = {
        "proposal": result.proposal.model_dump(mode="json"),
        "changed_memory_ids": list(result.changed_memory_ids),
        "stale_memory_id": result.stale_memory_id,
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def result_from_json(value: object) -> ProposalDecisionResult:
    """Parse a stored decision result back into its typed model."""
    raw = json.loads(str(value))
    if not isinstance(raw, dict):
        raise ValueError("stored decision result must be a JSON object")
    mapping = cast(dict[str, object], raw)
    proposal = MemoryProposal.model_validate(mapping.get("proposal"))
    raw_changed = mapping.get("changed_memory_ids", [])
    changed = (
        tuple(str(item) for item in cast(list[object], raw_changed))
        if isinstance(raw_changed, list)
        else ()
    )
    raw_stale = mapping.get("stale_memory_id")
    stale_id = None if raw_stale is None else str(raw_stale)
    return ProposalDecisionResult(
        proposal=proposal,
        changed_memory_ids=changed,
        stale_memory_id=stale_id,
        replayed=True,
    )
