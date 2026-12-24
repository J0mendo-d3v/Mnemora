"""Draft memory proposals with the optional curator model, rules as fallback (S15).

The model only drafts reviewable proposals: every proposal is stored PENDING
with its origin and model profile, and nothing is ever applied. When the model
is off, unconfirmed, blocked by the secret filter, unavailable or answers
outside the fixed schema, the deterministic rules remain the fallback.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from mnemora.curator.model import (
    MAX_CURATOR_MODEL_CANDIDATES,
    MAX_CURATOR_MODEL_CONTENT_CHARS,
    CuratorModel,
    CuratorModelError,
    CuratorModelMemory,
    CuratorModelProfile,
    CuratorModelRequest,
    CuratorModelResponse,
    CuratorModelSecretBlockedError,
    CuratorModelValidationError,
    ensure_curator_request_safe,
)
from mnemora.curator.model_consent import CuratorModelConsentStore, confirmation_text
from mnemora.curator.relations import (
    RelationCandidate,
    RelationMemory,
    RelationSuggestion,
    build_relation_operation,
)
from mnemora.curator.service import CuratorModelReviewContext, CuratorService
from mnemora.memory.validity import as_utc
from mnemora.proposals.enums import ProposalOrigin
from mnemora.proposals.errors import ProposalValidationError
from mnemora.proposals.models import (
    MAX_SUMMARY_CHARS,
    MemoryProposal,
    ProposalOperation,
    SupersedeOperation,
)

CURATOR_MODEL_ACTOR = "system:curator-model"
BLOCK_SECRET_BLOCKED = "secret_blocked"
BLOCK_NO_CANDIDATES = "no_candidates"
BLOCK_REQUEST_TOO_LARGE = "request_too_large"
FALLBACK_MODEL_OFF = "model_off"
FALLBACK_CONSENT_REQUIRED = "consent_required"
FALLBACK_SECRET_BLOCKED = "secret_blocked"
FALLBACK_MODEL_FAILED = "model_failed"
FALLBACK_INVALID_RESPONSE = "invalid_response"
FALLBACK_NO_CANDIDATES = "no_candidates"
FALLBACK_REQUEST_TOO_LARGE = "request_too_large"


@dataclass(frozen=True)
class CuratorModelDraftResult:
    """Outcome of one model-assisted draft for one memory under review."""

    used_model: bool
    fallback_reason: str | None
    profile_id: str | None
    confirmation_required: str | None
    proposals: tuple[MemoryProposal, ...]


def _bounded_text(text: str, limit: int) -> str:
    """Return the bounded text sent for one memory without altering its meaning."""
    stripped = text.strip()
    if len(stripped) <= limit:
        return stripped
    return stripped[: limit - 3] + "..."


def _memory_payload(memory: RelationMemory) -> dict[str, object]:
    return {
        "memory_id": memory.memory_id,
        "content": _bounded_text(memory.content, MAX_CURATOR_MODEL_CONTENT_CHARS),
        "memory_type": memory.memory_type.value,
        "kind": memory.kind.value,
        "topic_key": memory.topic_key,
    }


def _model_summary(
    profile_id: str,
    relation: str,
    candidate: RelationMemory,
    memory: RelationMemory,
    reason: str,
) -> str:
    summary = (
        f"Curator model ({profile_id}) drafted relation {relation}: "
        f"{candidate.memory_id} and {memory.memory_id}; {reason}"
    )
    if len(summary) > MAX_SUMMARY_CHARS:
        return summary[: MAX_SUMMARY_CHARS - 3] + "..."
    return summary


def _relation_since(candidate: RelationMemory, memory: RelationMemory, now: datetime) -> datetime:
    older_from = candidate.valid_from if candidate.valid_from is not None else memory.valid_from
    if older_from is None or as_utc(now) > as_utc(older_from):
        return as_utc(now)
    return as_utc(older_from)


class CuratorModelBlockedError(Exception):
    """Raised when adapter-produced memory text may not leave the machine (S15)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class CuratorModelCuration:
    """The bounded request a harness model may draft from, with its profile id."""

    tenant_id: str
    project_id: str
    context: CuratorModelReviewContext
    request: CuratorModelRequest
    profile_id: str


def build_curation_request(context: CuratorModelReviewContext) -> CuratorModelRequest:
    """Build the bounded outbound request for one memory and its related candidates."""
    return CuratorModelRequest(
        memory=CuratorModelMemory.model_validate(_memory_payload(context.memory)),
        candidates=tuple(
            CuratorModelMemory.model_validate(_memory_payload(candidate))
            for candidate in context.candidates[:MAX_CURATOR_MODEL_CANDIDATES]
        ),
        excerpts=context.excerpts,
    )


def prepare_curation_request(
    curator: CuratorService,
    *,
    tenant_id: str,
    project_id: str,
    memory_id: str,
    profile: CuratorModelProfile,
    candidate_ids: tuple[str, ...] | None = None,
) -> CuratorModelCuration:
    """Resolve the scoped context and return the bounded request a harness may send.

    Raises `CuratorModelBlockedError` when the request would exceed the bound,
    carry credential-like text, or have no related candidate to compare with.
    """
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise ProposalValidationError("tenant_id is required")
    if not isinstance(project_id, str) or not project_id.strip():
        raise ProposalValidationError("project_id is required")
    if not isinstance(memory_id, str) or not memory_id.strip():
        raise ProposalValidationError("memory_id is required")
    context = curator.model_review_context(
        tenant_id=tenant_id,
        project_id=project_id,
        memory_id=memory_id,
        candidate_ids=candidate_ids,
    )
    try:
        request = build_curation_request(context)
    except ValueError as exc:
        raise CuratorModelBlockedError(BLOCK_REQUEST_TOO_LARGE) from exc
    try:
        ensure_curator_request_safe(request)
    except CuratorModelSecretBlockedError as exc:
        raise CuratorModelBlockedError(BLOCK_SECRET_BLOCKED) from exc
    if not context.candidates:
        raise CuratorModelBlockedError(BLOCK_NO_CANDIDATES)
    return CuratorModelCuration(
        tenant_id=tenant_id,
        project_id=project_id,
        context=context,
        request=request,
        profile_id=profile.profile_id,
    )


def validate_curation_response(
    context: CuratorModelReviewContext, response: CuratorModelResponse
) -> None:
    """Reject model output that repeats or references candidates it was not sent."""
    allowed = {candidate.memory_id for candidate in context.candidates}
    seen: set[str] = set()
    for relation in response.relations:
        if relation.memory_id not in allowed:
            raise CuratorModelValidationError(
                "curator model response references an unknown candidate"
            )
        if relation.memory_id in seen:
            raise CuratorModelValidationError("curator model response repeats a candidate relation")
        seen.add(relation.memory_id)


def store_curation_response(
    curator: CuratorService,
    curation: CuratorModelCuration,
    response: CuratorModelResponse,
) -> tuple[MemoryProposal, ...]:
    """Store validated model relations as pending proposals; never applies anything."""
    validate_curation_response(curation.context, response)
    allowed = {candidate.memory_id: candidate for candidate in curation.context.candidates}
    return tuple(
        _store_relation(
            curator,
            tenant_id=curation.tenant_id,
            project_id=curation.project_id,
            profile_id=curation.profile_id,
            memory=curation.context.memory,
            candidate=allowed[relation.memory_id],
            relation=relation.relation,
            reason=relation.reason,
            kind=response.kind,
            topic_key=response.topic_key,
            now=curation.context.now,
        )
        for relation in response.relations
        if relation.relation != "different"
    )


class CuratorModelDrafter:
    """Drafts proposals for one memory with the curator model or the rules."""

    def __init__(
        self,
        curator: CuratorService,
        *,
        model: CuratorModel | None,
        consent: CuratorModelConsentStore,
    ) -> None:
        self._curator = curator
        self._model = model
        self._consent = consent

    def _fallback(
        self,
        tenant_id: str,
        project_id: str,
        reason: str,
        *,
        confirmation_required: str | None = None,
    ) -> CuratorModelDraftResult:
        rules = self._curator.detect_relations(tenant_id=tenant_id, project_id=project_id)
        return CuratorModelDraftResult(
            used_model=False,
            fallback_reason=reason,
            profile_id=None,
            confirmation_required=confirmation_required,
            proposals=rules,
        )

    def _build_request(self, context: CuratorModelReviewContext) -> CuratorModelRequest:
        return build_curation_request(context)

    def draft_for_memory(
        self,
        *,
        tenant_id: str,
        project_id: str,
        memory_id: str,
        candidate_ids: tuple[str, ...] | None = None,
    ) -> CuratorModelDraftResult:
        """Draft pending proposals for one memory; never applies anything."""
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            raise ProposalValidationError("tenant_id is required")
        if not isinstance(project_id, str) or not project_id.strip():
            raise ProposalValidationError("project_id is required")
        if not isinstance(memory_id, str) or not memory_id.strip():
            raise ProposalValidationError("memory_id is required")
        context = self._curator.model_review_context(
            tenant_id=tenant_id,
            project_id=project_id,
            memory_id=memory_id,
            candidate_ids=candidate_ids,
        )
        model = self._model
        if model is None:
            return self._fallback(tenant_id, project_id, FALLBACK_MODEL_OFF)
        profile: CuratorModelProfile = model.get_profile()
        try:
            request = self._build_request(context)
        except ValueError:
            return self._fallback(tenant_id, project_id, FALLBACK_REQUEST_TOO_LARGE)
        try:
            ensure_curator_request_safe(request)
        except CuratorModelSecretBlockedError:
            return self._fallback(tenant_id, project_id, FALLBACK_SECRET_BLOCKED)
        if not context.candidates:
            return self._fallback(tenant_id, project_id, FALLBACK_NO_CANDIDATES)
        if not self._consent.is_confirmed(provider=profile.provider_id, model=profile.model_id):
            return self._fallback(
                tenant_id,
                project_id,
                FALLBACK_CONSENT_REQUIRED,
                confirmation_required=confirmation_text(
                    provider=profile.provider_id,
                    model=profile.model_id,
                ),
            )
        try:
            response = model.draft(request)
        except CuratorModelValidationError:
            return self._fallback(tenant_id, project_id, FALLBACK_INVALID_RESPONSE)
        except CuratorModelError:
            return self._fallback(tenant_id, project_id, FALLBACK_MODEL_FAILED)
        allowed = {candidate.memory_id: candidate for candidate in context.candidates}
        if any(relation.memory_id not in allowed for relation in response.relations):
            return self._fallback(tenant_id, project_id, FALLBACK_INVALID_RESPONSE)
        proposals = tuple(
            self._store_relation(
                tenant_id=tenant_id,
                project_id=project_id,
                profile_id=profile.profile_id,
                memory=context.memory,
                candidate=allowed[relation.memory_id],
                relation=relation.relation,
                reason=relation.reason,
                kind=response.kind,
                topic_key=response.topic_key,
                now=context.now,
            )
            for relation in response.relations
            if relation.relation != "different"
        )
        return CuratorModelDraftResult(
            used_model=True,
            fallback_reason=None,
            profile_id=profile.profile_id,
            confirmation_required=None,
            proposals=proposals,
        )

    def _store_relation(
        self,
        *,
        tenant_id: str,
        project_id: str,
        profile_id: str,
        memory: RelationMemory,
        candidate: RelationMemory,
        relation: str,
        reason: str,
        kind: object | None,
        topic_key: str | None,
        now: datetime,
    ) -> MemoryProposal:
        return _store_relation(
            self._curator,
            tenant_id=tenant_id,
            project_id=project_id,
            profile_id=profile_id,
            memory=memory,
            candidate=candidate,
            relation=relation,
            reason=reason,
            kind=kind,
            topic_key=topic_key,
            now=now,
        )


def _store_relation(
    curator: CuratorService,
    *,
    tenant_id: str,
    project_id: str,
    profile_id: str,
    memory: RelationMemory,
    candidate: RelationMemory,
    relation: str,
    reason: str,
    kind: object | None,
    topic_key: str | None,
    now: datetime,
) -> MemoryProposal:
    suggestion: RelationSuggestion = "replaces" if relation == "replaces" else "same"
    built = build_relation_operation(
        RelationCandidate(
            older=candidate,
            newer=memory,
            similarity=None,
            triggers=("model",),
            same_topic_key=(
                candidate.topic_key is not None and candidate.topic_key == memory.topic_key
            ),
            semantic=False,
            suggestion=suggestion,
        ),
        since=_relation_since(candidate, memory, now),
    )
    if isinstance(built, SupersedeOperation):
        updates: dict[str, object] = {"reason": reason}
        if kind is not None:
            updates["kind"] = kind
        if topic_key is not None:
            updates["topic_key"] = topic_key
        operation: ProposalOperation = built.model_copy(update=updates)
    else:
        operation = built.model_copy(update={"reason": reason})
    return curator.create_proposal(
        tenant_id=tenant_id,
        project_id=project_id,
        origin=ProposalOrigin.REFLECT,
        summary=_model_summary(profile_id, relation, candidate, memory, reason),
        actor=CURATOR_MODEL_ACTOR,
        operations=(operation,),
        model_profile=profile_id,
        allow_auto_apply=False,
    )


__all__ = [
    "BLOCK_NO_CANDIDATES",
    "BLOCK_REQUEST_TOO_LARGE",
    "BLOCK_SECRET_BLOCKED",
    "CURATOR_MODEL_ACTOR",
    "FALLBACK_CONSENT_REQUIRED",
    "FALLBACK_INVALID_RESPONSE",
    "FALLBACK_MODEL_FAILED",
    "FALLBACK_MODEL_OFF",
    "FALLBACK_NO_CANDIDATES",
    "FALLBACK_REQUEST_TOO_LARGE",
    "FALLBACK_SECRET_BLOCKED",
    "CuratorModelBlockedError",
    "CuratorModelCuration",
    "CuratorModelDraftResult",
    "CuratorModelDrafter",
    "build_curation_request",
    "prepare_curation_request",
    "store_curation_response",
    "validate_curation_response",
]
