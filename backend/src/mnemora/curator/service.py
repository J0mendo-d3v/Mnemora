"""Curator service: the only writer of memory content and state (spec 7.3, D5)."""

import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import structlog

from mnemora.audit.models import AuditEvent
from mnemora.code_intel.paths import validate_relative_path
from mnemora.config.tiering import (
    DEFAULT_TIER2_DIGEST_LIMIT,
    DEFAULT_VETO_WINDOW,
    MAX_TIER2_DIGEST_LIMIT,
    TIER2_DIGEST_RECENT_PAST,
    Tier2AutoApplyConfig,
    Tier2ProjectConfig,
)
from mnemora.curator.model import (
    MAX_CURATOR_MODEL_CANDIDATES,
    MAX_CURATOR_MODEL_EXCERPT_CHARS,
    MAX_CURATOR_MODEL_EXCERPTS,
)
from mnemora.curator.proposals import (
    build_ingest_request,
    memory_snapshot,
    operation_names,
    proposal_originates_from_session,
    proposal_references_any_memory,
    redact_proposal_free_text,
    result_from_json,
    result_to_json,
    scrub_proposal_text,
)
from mnemora.curator.reflect import (
    confidence_proposal,
    existing_reflect_keys,
    group_feedback,
    reflect_operation_key,
    unused_proposal,
)
from mnemora.curator.relations import (
    MAX_RELATION_MEMORIES,
    MAX_SEMANTIC_RELATION_NEIGHBORS,
    RELATION_DETECTOR_ACTOR,
    RelationCandidate,
    RelationMemory,
    RelationPairKey,
    RelationSemanticCandidates,
    build_relation_operation,
    find_relation_candidates,
    pair_key,
    relation_candidate,
    relation_summary,
)
from mnemora.curator.reuse import (
    REUSE_RULE_EVIDENCE_TYPE,
    REUSE_RULE_SOURCE_TYPE,
    ReuseAnchorIndex,
    reuse_rule_content,
    reuse_rule_origin,
    reuse_rule_summary,
    validate_reuse_rule_input,
)
from mnemora.ingestion.sanitization import contains_secret_like
from mnemora.ingestion.trust import source_trust_for_channel
from mnemora.memory.authorization import issue_memory_write_capability
from mnemora.memory.entities import (
    MemoryAnchor,
    MemoryApproval,
    MemoryEvent,
    MemoryEvidence,
    MemoryFeedback,
    MemoryIdempotencyRecord,
    MemoryItem,
    MemoryOperationIdempotencyRecord,
    MemoryOriginDeleteRecord,
    MemorySource,
    MemorySupersedeRecord,
    MemoryVersion,
    ensure_memory_scope,
)
from mnemora.memory.enums import (
    FeedbackOutcome,
    IngestionChannel,
    MemoryKind,
    MemoryState,
    SourceTrust,
)
from mnemora.memory.errors import (
    InvalidMemoryTransitionError,
    MemoryConsentRequiredError,
    MemoryIdempotencyConflictError,
    MemoryNotFoundError,
    MemoryValidationError,
)
from mnemora.memory.feedback import (
    MAX_FEEDBACK_CONTENT_CHARS,
    MAX_FEEDBACK_SCAN,
    MAX_REFLECT_MEMORIES,
    MAX_REFLECT_PROPOSALS,
    REFLECT_ACTOR,
    FeedbackResult,
)
from mnemora.memory.ingest import (
    IngestRequest,
    IngestResult,
    OriginDeleteResult,
    SupersedeResult,
)
from mnemora.memory.kinds import suggest_memory_kind
from mnemora.memory.ports import MemoryRepositories, MemoryUnitOfWork, MemoryVersionIndexer
from mnemora.memory.redaction import scrub_json_value
from mnemora.memory.transitions import EVENT_TYPES, ensure_transition
from mnemora.memory.validity import as_utc, canonical_utc_text
from mnemora.proposals.enums import (
    ProposalAutomationStatus,
    ProposalOrigin,
    ProposalStatus,
    ProposalTier,
)
from mnemora.proposals.errors import (
    ProposalConflictError,
    ProposalNotFoundError,
    ProposalStaleError,
    ProposalValidationError,
)
from mnemora.proposals.models import (
    MAX_PROPOSAL_OPERATIONS,
    CreateOperation,
    DeprecateOperation,
    MemoryProposal,
    MergeOperation,
    PromoteOperation,
    ProposalDecisionRecord,
    ProposalDecisionResult,
    ProposalInverse,
    ProposalOperation,
    ReinforceOperation,
    SupersedeOperation,
    Tier2Digest,
    Tier2DigestEntry,
    referenced_memory_versions,
)
from mnemora.proposals.tiering import (
    MULTI_ORIGIN_KINDS,
    TierEvidence,
    TierMemory,
    classify_proposal_tier,
)

CREATED_EVENT = "MEMORY_CREATED"
SOURCE_ADDED_EVENT = "MEMORY_SOURCE_ADDED"
SUPERSEDED_EVENT = "MEMORY_SUPERSEDED"
SUPERSEDE_AUDIT_ACTION = "memory.supersede"
MAINTENANCE_AUDIT_ACTIONS: dict[MemoryState, str] = {
    MemoryState.ACTIVE: "memory.promote",
    MemoryState.UNCERTAIN: "memory.mark_uncertain",
    MemoryState.DEPRECATED: "memory.deprecate",
}
MAINTENANCE_OPERATIONS: dict[MemoryState, str] = {
    MemoryState.ACTIVE: "promote",
    MemoryState.UNCERTAIN: "mark_uncertain",
    MemoryState.DEPRECATED: "deprecate",
}
DELETE_OPERATION = "delete"
DELETE_APPROVAL_OPERATION = "DELETE"
APPROVAL_AUDIT_ACTION = "memory.delete_approved"
DELETE_AUDIT_ACTION = "memory.delete"
PROPOSAL_CREATED_AUDIT_ACTION = "memory.proposal_created"
PROPOSAL_APPLIED_AUDIT_ACTION = "memory.proposal_applied"
PROPOSAL_AUTO_APPLIED_AUDIT_ACTION = "memory.proposal_auto_applied"
PROPOSAL_REVERTED_AUDIT_ACTION = "memory.proposal_reverted"
PROPOSAL_REJECTED_AUDIT_ACTION = "memory.proposal_rejected"
PROPOSAL_STALE_AUDIT_ACTION = "memory.proposal_stale"
TIER2_CONFIG_AUDIT_ACTION = "memory.tier2_config_updated"
TIER2_SYSTEM_ACTOR = "system:tier2"
TIER2_IDEMPOTENCY_PREFIX = "tier2-auto-apply"
TIER2_UNDO_PREFIX = "tier2-undo"
PROPOSAL_INVALIDATED_SUMMARY = "referenced memory deleted; proposal invalidated"
ORIGIN_DELETE_AUDIT_ACTION = "memory.delete_by_origin"
ORIGIN_EVIDENCE_REMOVED_EVENT = "MEMORY_ORIGIN_EVIDENCE_REMOVED"
FEEDBACK_EVENT = "MEMORY_FEEDBACK_RECORDED"


def _bounded_excerpt(excerpt: str) -> str:
    """Return the bounded excerpt text sent to the curator model (S15)."""
    stripped = excerpt.strip()
    if len(stripped) <= MAX_CURATOR_MODEL_EXCERPT_CHARS:
        return stripped
    return stripped[: MAX_CURATOR_MODEL_EXCERPT_CHARS - 3] + "..."


@dataclass(frozen=True)
class PendingProposal:
    """One proposal to store inside a shared transaction."""

    summary: str
    actor: str
    operations: tuple[ProposalOperation, ...]


@dataclass(frozen=True)
class CuratorModelReviewContext:
    """Scoped memory text handed to the optional curator model (S15)."""

    memory: RelationMemory
    candidates: tuple[RelationMemory, ...]
    excerpts: tuple[str, ...]
    now: datetime


logger = structlog.get_logger("mnemora.curator.service")

_SOURCE_TRUST_RANK: dict[SourceTrust, int] = {
    SourceTrust.UNTRUSTED: 0,
    SourceTrust.AGENT: 1,
    SourceTrust.USER: 2,
}


def minimum_source_trust(values: Iterable[SourceTrust | str | None]) -> SourceTrust:
    """Return the least trusted cited value, or UNTRUSTED when nothing is cited."""
    resolved: list[SourceTrust] = []
    for value in values:
        if isinstance(value, SourceTrust):
            resolved.append(value)
            continue
        try:
            resolved.append(SourceTrust(str(value)))
        except (TypeError, ValueError):
            resolved.append(SourceTrust.UNTRUSTED)
    if not resolved:
        return SourceTrust.UNTRUSTED
    return min(resolved, key=lambda trust: _SOURCE_TRUST_RANK[trust])


def _evidence_refs(request: IngestRequest) -> tuple[str, ...]:
    """Artifact ref followed by explicit evidence refs, deduplicated in order."""
    ordered: list[str] = []
    for ref in (request.artifact_ref, *request.evidence_refs):
        if ref is not None and ref not in ordered:
            ordered.append(ref)
    return tuple(ordered)


def tier2_auto_apply_key(tenant_id: str, project_id: str, proposal_id: str) -> str:
    """Return the deterministic idempotency key for one Tier 2 decision."""
    return f"{TIER2_IDEMPOTENCY_PREFIX}:{tenant_id}:{project_id}:{proposal_id}"


def tier2_undo_key(tenant_id: str, project_id: str, proposal_id: str) -> str:
    """Return the deterministic idempotency key for undoing one Tier 2 decision."""
    return f"{TIER2_UNDO_PREFIX}:{tenant_id}:{project_id}:{proposal_id}"


def _origin_result_to_json(result: OriginDeleteResult, *, removed_spend_rows: int = 0) -> str:
    payload = result.model_dump(mode="json", exclude={"replayed"})
    payload["removed_spend_rows"] = removed_spend_rows
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _origin_result_from_json(value: object) -> OriginDeleteResult:
    parsed = OriginDeleteResult.model_validate(json.loads(str(value)))
    return parsed.model_copy(update={"replayed": True})


def _event(
    request: IngestRequest,
    memory_id: str,
    event_type: str,
    evidence_refs: tuple[str, ...],
    payload: dict[str, object],
) -> MemoryEvent:
    return MemoryEvent(
        tenant_id=request.tenant_id,
        project_id=request.project_id,
        memory_id=memory_id,
        event_type=event_type,
        actor=request.actor,
        session_id=request.session_id,
        harness=request.harness,
        confidence=request.confidence,
        evidence_refs=evidence_refs,
        payload=payload,
        created_at=request.observed_at,
    )


class CuratorService:
    """Applies memory decisions and records one lineage event per change."""

    def __init__(
        self,
        unit_of_work: MemoryUnitOfWork,
        *,
        embedding_index: MemoryVersionIndexer | None = None,
        tier2_config: Tier2AutoApplyConfig | None = None,
        semantic_relations: RelationSemanticCandidates | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._embedding_index = embedding_index
        self._tier2_override = tier2_config
        self._semantic_relations = semantic_relations
        self._clock = clock if clock is not None else lambda: datetime.now(UTC)
        self._capability = issue_memory_write_capability()

    def _now(self) -> datetime:
        return as_utc(self._clock())

    def ingest(self, request: IngestRequest) -> IngestResult:
        ensure_memory_scope(request.memory_type, request.project_id)
        suggested_kind = suggest_memory_kind(request.content)
        new_version: MemoryVersion | None = None
        with self._unit_of_work.transaction(self._capability) as repos:
            replay = repos.idempotency.get(
                tenant_id=request.tenant_id,
                project_id=request.project_id,
                idempotency_key=request.idempotency_key,
            )
            if replay is not None:
                stored = repos.items.get(replay.memory_id)
                if stored is not None and stored.content_hash != request.content_hash:
                    raise MemoryIdempotencyConflictError(
                        "idempotency key already used for a different request"
                    )
                result = IngestResult(
                    memory_id=replay.memory_id,
                    version_id=replay.version_id,
                    created=replay.created,
                    state=replay.state,
                    replayed=True,
                    suggested_kind=suggested_kind,
                )
            else:
                existing = repos.items.find_by_content_hash(
                    tenant_id=request.tenant_id,
                    project_id=request.project_id,
                    memory_type=request.memory_type,
                    content_hash=request.content_hash,
                )
                if existing is None:
                    result, new_version = self._create_candidate(repos, request)
                else:
                    result = self._record_duplicate(repos, request, existing)
                result = result.model_copy(update={"suggested_kind": suggested_kind})

                repos.idempotency.add(
                    MemoryIdempotencyRecord(
                        tenant_id=request.tenant_id,
                        project_id=request.project_id,
                        idempotency_key=request.idempotency_key,
                        memory_id=result.memory_id,
                        version_id=result.version_id,
                        created=result.created,
                        state=result.state,
                        created_at=request.observed_at,
                    )
                )
        if new_version is not None:
            self._index_version_best_effort(new_version)
        return result

    def add_anchor(
        self,
        memory_id: str,
        *,
        relative_path: str,
        qualified_name: str = "",
        file_sha256: str,
        tenant_id: str | None = None,
        project_id: str | None = None,
    ) -> MemoryAnchor:
        """Link one memory to a repository-relative file and symbol (S9)."""
        try:
            checked_path = validate_relative_path(relative_path)
        except ValueError as exc:
            raise MemoryValidationError(f"invalid anchor path: {exc}") from exc
        normalized_name = qualified_name.strip() if isinstance(qualified_name, str) else ""
        if "\x00" in normalized_name or len(normalized_name) > 512:
            raise MemoryValidationError("invalid anchor qualified_name")
        with self._unit_of_work.transaction(self._capability) as repos:
            item = self._require_item(repos, memory_id, tenant_id, project_id)
            try:
                anchor = MemoryAnchor(
                    memory_id=item.id,
                    tenant_id=item.tenant_id,
                    project_id=item.project_id,
                    relative_path=checked_path,
                    qualified_name=normalized_name,
                    file_sha256=file_sha256,
                    created_at=self._now(),
                )
            except ValueError as exc:
                raise MemoryValidationError(str(exc)) from exc
            repos.anchors.upsert(anchor)
            return anchor

    def list_anchors(
        self,
        memory_id: str,
        *,
        tenant_id: str | None = None,
        project_id: str | None = None,
    ) -> tuple[MemoryAnchor, ...]:
        """List anchors of one memory inside its tenant and project scope."""
        with self._unit_of_work.transaction(self._capability) as repos:
            self._require_item(repos, memory_id, tenant_id, project_id)
            return tuple(repos.anchors.list_for_memory(memory_id))

    def record_feedback(
        self,
        memory_id: str,
        *,
        tenant_id: str,
        project_id: str,
        session_id: str,
        outcome: FeedbackOutcome,
        actor: str,
        channel: IngestionChannel,
        content: str | None = None,
    ) -> FeedbackResult:
        """Record one outcome signal once per memory, session and outcome (S10)."""
        if not isinstance(session_id, str) or not session_id.strip():
            raise MemoryValidationError("session_id is required")
        if not isinstance(actor, str) or not actor.strip():
            raise MemoryValidationError("actor is required")
        try:
            resolved_outcome = (
                outcome if isinstance(outcome, FeedbackOutcome) else FeedbackOutcome(str(outcome))
            )
        except ValueError as exc:
            raise MemoryValidationError("invalid feedback outcome") from exc
        clean_session = session_id.strip()
        clean_actor = actor.strip()
        if contains_secret_like(clean_session) or contains_secret_like(clean_actor):
            raise MemoryValidationError("feedback text looks like a secret and cannot be stored")
        replacement: str | None = None
        if resolved_outcome is FeedbackOutcome.CORRECTED:
            if not isinstance(content, str) or not content.strip():
                raise MemoryValidationError("corrected feedback requires replacement content")
            replacement = content.strip()
            if len(replacement) > MAX_FEEDBACK_CONTENT_CHARS:
                raise MemoryValidationError(
                    f"feedback content must be at most {MAX_FEEDBACK_CONTENT_CHARS} characters"
                )
            if contains_secret_like(replacement):
                raise MemoryValidationError("content looks like a secret and cannot be ingested")
        elif content is not None:
            raise MemoryValidationError("content is only allowed for corrected feedback")
        trust = source_trust_for_channel(channel)
        now = self._now()
        with self._unit_of_work.transaction(self._capability) as repos:
            item = self._require_item(repos, memory_id, tenant_id, project_id)
            if item.state is MemoryState.DELETED:
                raise MemoryNotFoundError(f"memory {memory_id!r} does not exist")
            existing = repos.feedback.get(
                tenant_id=item.tenant_id,
                project_id=item.project_id,
                memory_id=item.id,
                session_id=clean_session,
                outcome=resolved_outcome,
            )
            if existing is not None:
                marker = f"Corrected feedback {existing.id}:"
                proposal = next(
                    (
                        stored
                        for stored in repos.proposals.list_for_scope(
                            tenant_id=item.tenant_id,
                            project_id=item.project_id,
                            status=None,
                        )
                        if stored.summary.startswith(marker)
                    ),
                    None,
                )
                return FeedbackResult(feedback=existing, proposal=proposal, replayed=True)
            proposal = None
            if resolved_outcome is FeedbackOutcome.CORRECTED and (
                item.state is not MemoryState.ACTIVE
                or item.valid_to is not None
                or item.current_version_id is None
            ):
                raise MemoryValidationError("corrected feedback requires a current ACTIVE memory")
            feedback = MemoryFeedback(
                tenant_id=item.tenant_id,
                project_id=item.project_id,
                memory_id=item.id,
                session_id=clean_session,
                outcome=resolved_outcome,
                source_trust=trust,
                created_at=now,
            )
            repos.feedback.add(feedback)
            if resolved_outcome is FeedbackOutcome.CORRECTED:
                assert replacement is not None
                assert item.current_version_id is not None
                operation = SupersedeOperation(
                    op="supersede",
                    memory_id=item.id,
                    version_id=item.current_version_id,
                    content=replacement,
                    memory_type=item.memory_type,
                    kind=item.kind,
                    topic_key=item.topic_key,
                    applies_to=item.applies_to,
                    since=now,
                    reason=f"corrected feedback in session {clean_session}",
                    actor=clean_actor,
                    session_id=clean_session,
                )
                proposal = self._store_proposal(
                    repos,
                    tenant_id=item.tenant_id,
                    project_id=item.project_id,
                    origin=(
                        ProposalOrigin.HUMAN if trust is SourceTrust.USER else ProposalOrigin.AGENT
                    ),
                    summary=(
                        f"Corrected feedback {feedback.id}: review replacement for memory {item.id}"
                    ),
                    actor=clean_actor,
                    operations=(operation,),
                )
            repos.events.append(
                MemoryEvent(
                    tenant_id=item.tenant_id,
                    project_id=item.project_id,
                    memory_id=item.id,
                    event_type=FEEDBACK_EVENT,
                    actor=clean_actor,
                    session_id=clean_session,
                    confidence=item.confidence,
                    payload={
                        "feedback_id": feedback.id,
                        "outcome": resolved_outcome.value,
                        "source_trust": trust.value,
                    },
                    created_at=now,
                )
            )
            return FeedbackResult(feedback=feedback, proposal=proposal)

    def _index_version_best_effort(self, version: MemoryVersion) -> None:
        indexer = self._embedding_index
        if indexer is None:
            return
        try:
            with self._unit_of_work.transaction(self._capability):
                indexer.index_version(version)
        except Exception as exc:
            logger.warning(
                "embedding.index_failed",
                memory_id=version.memory_id,
                version_id=version.id,
                error_type=type(exc).__name__,
            )

    def promote(
        self,
        memory_id: str,
        *,
        actor: str,
        session_id: str | None = None,
        harness: str | None = None,
        tenant_id: str | None = None,
        project_id: str | None = None,
        reason: str | None = None,
        evidence_ref: str | None = None,
        idempotency_key: str | None = None,
    ) -> MemoryItem:
        return self._transition(
            memory_id,
            MemoryState.ACTIVE,
            operation=MAINTENANCE_OPERATIONS[MemoryState.ACTIVE],
            actor=actor,
            session_id=session_id,
            harness=harness,
            tenant_id=tenant_id,
            project_id=project_id,
            reason=reason,
            evidence_ref=evidence_ref,
            idempotency_key=idempotency_key,
        )

    def mark_uncertain(
        self,
        memory_id: str,
        *,
        actor: str,
        session_id: str | None = None,
        harness: str | None = None,
        tenant_id: str | None = None,
        project_id: str | None = None,
        reason: str | None = None,
        evidence_ref: str | None = None,
        idempotency_key: str | None = None,
    ) -> MemoryItem:
        return self._transition(
            memory_id,
            MemoryState.UNCERTAIN,
            operation=MAINTENANCE_OPERATIONS[MemoryState.UNCERTAIN],
            actor=actor,
            session_id=session_id,
            harness=harness,
            tenant_id=tenant_id,
            project_id=project_id,
            reason=reason,
            evidence_ref=evidence_ref,
            idempotency_key=idempotency_key,
        )

    def deprecate(
        self,
        memory_id: str,
        *,
        actor: str,
        session_id: str | None = None,
        harness: str | None = None,
        tenant_id: str | None = None,
        project_id: str | None = None,
        reason: str | None = None,
        evidence_ref: str | None = None,
        idempotency_key: str | None = None,
    ) -> MemoryItem:
        return self._transition(
            memory_id,
            MemoryState.DEPRECATED,
            operation=MAINTENANCE_OPERATIONS[MemoryState.DEPRECATED],
            actor=actor,
            session_id=session_id,
            harness=harness,
            tenant_id=tenant_id,
            project_id=project_id,
            reason=reason,
            evidence_ref=evidence_ref,
            idempotency_key=idempotency_key,
        )

    def record_delete_approval(
        self,
        memory_id: str,
        *,
        actor: str,
        reason: str,
        tenant_id: str | None = None,
        project_id: str | None = None,
    ) -> MemoryApproval:
        with self._unit_of_work.transaction(self._capability) as repos:
            item = self._require_item(repos, memory_id, tenant_id, project_id)
            ensure_transition(item.state, MemoryState.DELETED)
            return self._append_delete_approval(
                repos,
                item=item,
                actor=actor,
                reason=reason,
                approved_at=datetime.now(UTC),
            )

    def _append_delete_approval(
        self,
        repos: MemoryRepositories,
        *,
        item: MemoryItem,
        actor: str,
        reason: str,
        approved_at: datetime,
    ) -> MemoryApproval:
        approval_id = str(uuid4())
        audit_event_id = str(uuid4())
        repos.audit.append(
            AuditEvent.parse(
                {
                    "id": audit_event_id,
                    "tenant_id": item.tenant_id,
                    "project_id": item.project_id,
                    "actor": actor,
                    "action": APPROVAL_AUDIT_ACTION,
                    "subject_type": "memory",
                    "subject_id": item.id,
                    "payload": {
                        "memory_id": item.id,
                        "approval_id": approval_id,
                        "operation": DELETE_APPROVAL_OPERATION,
                        "reason": reason,
                    },
                    "created_at": approved_at,
                }
            )
        )
        approval = MemoryApproval(
            id=approval_id,
            tenant_id=item.tenant_id,
            project_id=item.project_id,
            memory_id=item.id,
            operation=DELETE_APPROVAL_OPERATION,
            actor=actor,
            reason=reason,
            approved_at=approved_at,
            audit_event_id=audit_event_id,
        )
        repos.approvals.add(approval)
        return approval

    def delete(
        self,
        memory_id: str,
        *,
        approval_id: str | None = None,
        idempotency_key: str | None = None,
        session_id: str | None = None,
        harness: str | None = None,
        tenant_id: str | None = None,
        project_id: str | None = None,
    ) -> MemoryItem:
        with self._unit_of_work.transaction(self._capability) as repos:
            item = self._require_item(repos, memory_id, tenant_id, project_id)
            if approval_id is None:
                raise MemoryConsentRequiredError("delete consent required")
            replay = self._replay_operation(
                repos,
                item=item,
                operation=DELETE_OPERATION,
                idempotency_key=idempotency_key,
                approval_id=approval_id,
            )
            if replay is not None:
                return replay
            found = repos.approvals.get(approval_id)
            if (
                found is None
                or found.tenant_id != item.tenant_id
                or found.project_id != item.project_id
                or found.memory_id != item.id
                or found.operation != DELETE_APPROVAL_OPERATION
            ):
                raise MemoryConsentRequiredError("delete consent required")
            approval = found
            ensure_transition(item.state, MemoryState.DELETED)
            updated_at = datetime.now(UTC)
            purge_texts = self._memory_texts(repos, item.id)
            updated = item.model_copy(
                update={
                    "state": MemoryState.DELETED,
                    "current_version_id": None,
                    "updated_at": updated_at,
                }
            )
            repos.items.update(updated)
            repos.items.clear_superseded_by(item.id)
            repos.supersede.delete_for_memory(item.id)
            # Embedding cache cleanup inspects version content, so it runs before
            # versions are physically removed in the same transaction.
            embedding_vectors, embedding_cache = repos.embeddings.remove_for_memory(item.id)
            fts_count = repos.search_index.remove(item.id)
            evidence_count = repos.evidence.delete_for_memory(item.id)
            source_count = repos.sources.delete_for_memory(item.id)
            version_count = repos.versions.delete_for_memory(item.id)
            anchor_count = repos.anchors.delete_for_memory(item.id)
            feedback_count = repos.feedback.delete_for_memory(item.id)
            (
                updated_proposals,
                updated_verdicts,
                removed_verdict_evidence,
            ) = self._cleanup_deleted_content(
                repos,
                tenant_id=item.tenant_id,
                project_id=item.project_id,
                texts=purge_texts,
                deleted_memory_ids=(item.id,),
                decided_at=updated_at,
                actor=approval.actor,
            )
            repos.events.append(
                MemoryEvent(
                    tenant_id=item.tenant_id,
                    project_id=item.project_id,
                    memory_id=item.id,
                    event_type=EVENT_TYPES[MemoryState.DELETED],
                    actor=approval.actor,
                    session_id=session_id,
                    harness=harness,
                    confidence=item.confidence,
                    payload={
                        "from_state": item.state.value,
                        "to_state": MemoryState.DELETED.value,
                        "approval_id": approval.id,
                    },
                    created_at=updated_at,
                )
            )
            purged: dict[str, object] = {
                "memory_versions": version_count,
                "memory_sources": source_count,
                "memory_evidence": evidence_count,
                "memory_fts": fts_count,
                "embedding_vectors": embedding_vectors,
                "embedding_cache": embedding_cache,
            }
            if anchor_count:
                purged["memory_anchors"] = anchor_count
            if feedback_count:
                purged["memory_feedback"] = feedback_count
            if updated_proposals:
                purged["memory_proposals"] = updated_proposals
            if updated_verdicts:
                purged["advisor_verdicts"] = updated_verdicts
            if removed_verdict_evidence:
                purged["advisor_verdict_evidence"] = removed_verdict_evidence
            repos.audit.append(
                AuditEvent.parse(
                    {
                        "tenant_id": item.tenant_id,
                        "project_id": item.project_id,
                        "actor": approval.actor,
                        "action": DELETE_AUDIT_ACTION,
                        "subject_type": "memory",
                        "subject_id": item.id,
                        "payload": {
                            "memory_id": item.id,
                            "approval_id": approval.id,
                            "from_state": item.state.value,
                            "to_state": MemoryState.DELETED.value,
                            "reason": approval.reason,
                            "purged": purged,
                        },
                        "created_at": updated_at,
                    }
                )
            )
            self._record_operation(
                repos,
                item=updated,
                operation=DELETE_OPERATION,
                idempotency_key=idempotency_key,
                state=MemoryState.DELETED,
                approval_id=approval.id,
                created_at=updated_at,
            )
            return updated

    def delete_by_origin(
        self,
        session_id: str,
        *,
        actor: str,
        reason: str,
        idempotency_key: str,
        tenant_id: str | None = None,
        project_id: str | None = None,
    ) -> OriginDeleteResult:
        """Delete every memory contribution of one session in scope."""
        if not session_id or not session_id.strip():
            raise MemoryValidationError("session_id is required")
        if tenant_id is None or project_id is None:
            raise MemoryValidationError("tenant_id and project_id are required")
        with self._unit_of_work.transaction(self._capability) as repos:
            replay = repos.origin_delete.get(
                tenant_id=tenant_id,
                project_id=project_id,
                idempotency_key=idempotency_key,
            )
            if replay is not None:
                if (
                    replay.session_id != session_id
                    or replay.actor != actor
                    or replay.reason != reason
                ):
                    raise MemoryIdempotencyConflictError(
                        "idempotency key already used for a different request"
                    )
                return _origin_result_from_json(replay.result_json)
            origin_sources = repos.sources.list_for_session(
                tenant_id=tenant_id,
                project_id=project_id,
                session_id=session_id,
            )
            touched_ids = sorted({source.memory_id for source in origin_sources})
            deleted_ids: list[str] = []
            kept_ids: list[str] = []
            removed_evidence = 0
            removed_sources = 0
            removed_supersede = 0
            removed_anchors = 0
            removed_feedback = repos.feedback.delete_for_session(
                tenant_id=tenant_id, project_id=project_id, session_id=session_id
            )
            removed_spend_rows = repos.spend_ledger.purge_for_session(
                tenant_id=tenant_id, project_id=project_id, session_id=session_id
            )
            removed_texts: set[str] = set()
            now = datetime.now(UTC)
            for memory_id in touched_ids:
                item = repos.items.get(memory_id)
                if item is None or item.tenant_id != tenant_id or item.project_id != project_id:
                    continue
                sources = repos.sources.list_for_memory(memory_id)
                evidence_rows = repos.evidence.list_for_memory(memory_id)
                source_sessions = {source.id: source.session_id for source in sources}
                origin_source_ids = {
                    source.id for source in sources if source.session_id == session_id
                }
                origin_evidence = [
                    row for row in evidence_rows if row.source_id in origin_source_ids
                ]
                other_evidence = [
                    row
                    for row in evidence_rows
                    if row.source_id is not None
                    and source_sessions.get(row.source_id) not in (None, session_id)
                ]
                other_sources = [source for source in sources if source.session_id != session_id]
                if item.state is MemoryState.DELETED:
                    for row in origin_evidence:
                        if row.excerpt:
                            removed_texts.add(row.excerpt)
                    removed_evidence += repos.evidence.delete_for_ids(
                        [row.id for row in origin_evidence]
                    )
                    removed_sources += repos.sources.delete_for_ids(
                        [source.id for source in sources if source.id in origin_source_ids]
                    )
                    removed_anchors += repos.anchors.delete_for_memory(memory_id)
                    removed_feedback += repos.feedback.delete_for_memory(memory_id)
                    continue
                if other_evidence or other_sources:
                    kept_ids.append(memory_id)
                    for row in origin_evidence:
                        if row.excerpt:
                            removed_texts.add(row.excerpt)
                    evidence_count = repos.evidence.delete_for_ids(
                        [row.id for row in origin_evidence]
                    )
                    source_count = repos.sources.delete_for_ids(
                        [source.id for source in sources if source.id in origin_source_ids]
                    )
                    removed_evidence += evidence_count
                    removed_sources += source_count
                    if evidence_count or source_count:
                        repos.events.append(
                            MemoryEvent(
                                tenant_id=item.tenant_id,
                                project_id=item.project_id,
                                memory_id=item.id,
                                event_type=ORIGIN_EVIDENCE_REMOVED_EVENT,
                                actor=actor,
                                session_id=session_id,
                                confidence=item.confidence,
                                payload={
                                    "reason": reason,
                                    "origin_session_id": session_id,
                                    "removed_evidence": evidence_count,
                                    "removed_sources": source_count,
                                },
                                created_at=now,
                            )
                        )
                    continue
                versions = repos.versions.list_for_memory(memory_id)
                for version in versions:
                    removed_texts.add(version.content)
                for row in evidence_rows:
                    if row.excerpt:
                        removed_texts.add(row.excerpt)
                ensure_transition(item.state, MemoryState.DELETED)
                updated = item.model_copy(
                    update={
                        "state": MemoryState.DELETED,
                        "current_version_id": None,
                        "updated_at": now,
                    }
                )
                repos.items.update(updated)
                repos.items.clear_superseded_by(memory_id)
                removed_supersede += repos.supersede.delete_for_memory(memory_id)
                repos.embeddings.remove_for_memory(memory_id)
                repos.search_index.remove(memory_id)
                removed_evidence += repos.evidence.delete_for_memory(memory_id)
                removed_sources += repos.sources.delete_for_memory(memory_id)
                removed_anchors += repos.anchors.delete_for_memory(memory_id)
                removed_feedback += repos.feedback.delete_for_memory(memory_id)
                repos.versions.delete_for_memory(memory_id)
                deleted_ids.append(memory_id)
                repos.events.append(
                    MemoryEvent(
                        tenant_id=item.tenant_id,
                        project_id=item.project_id,
                        memory_id=item.id,
                        event_type=EVENT_TYPES[MemoryState.DELETED],
                        actor=actor,
                        session_id=session_id,
                        confidence=item.confidence,
                        payload={
                            "from_state": item.state.value,
                            "to_state": MemoryState.DELETED.value,
                            "reason": reason,
                            "origin_session_id": session_id,
                        },
                        created_at=now,
                    )
                )
            sorted_deleted = tuple(sorted(deleted_ids))
            sorted_kept = tuple(sorted(kept_ids))
            (
                updated_proposals,
                updated_verdicts,
                removed_verdict_evidence,
            ) = self._cleanup_deleted_content(
                repos,
                tenant_id=tenant_id,
                project_id=project_id,
                texts=tuple(sorted(removed_texts, key=len, reverse=True)),
                deleted_memory_ids=sorted_deleted,
                session_id=session_id,
                decided_at=now,
                actor=actor,
            )
            audit_event_id = str(uuid4())
            repos.audit.append(
                AuditEvent.parse(
                    {
                        "id": audit_event_id,
                        "tenant_id": tenant_id,
                        "project_id": project_id,
                        "actor": actor,
                        "action": ORIGIN_DELETE_AUDIT_ACTION,
                        "subject_type": "memory_origin",
                        "subject_id": session_id,
                        "payload": {
                            "session_id": session_id,
                            "reason": reason,
                            "deleted_memory_ids": list(sorted_deleted),
                            "kept_memory_ids": list(sorted_kept),
                            "removed_evidence": removed_evidence,
                            "removed_sources": removed_sources,
                            "updated_proposals": updated_proposals,
                            "updated_verdicts": updated_verdicts,
                            "removed_verdict_evidence": removed_verdict_evidence,
                            "removed_supersede_rows": removed_supersede,
                            "removed_anchors": removed_anchors,
                            "removed_feedback": removed_feedback,
                            "removed_spend_rows": removed_spend_rows,
                        },
                        "created_at": now,
                    }
                )
            )
            result = OriginDeleteResult(
                session_id=session_id,
                tenant_id=tenant_id,
                project_id=project_id,
                deleted_memory_ids=sorted_deleted,
                kept_memory_ids=sorted_kept,
                removed_evidence=removed_evidence,
                removed_sources=removed_sources,
                updated_proposals=updated_proposals,
                updated_verdicts=updated_verdicts,
                removed_verdict_evidence=removed_verdict_evidence,
                removed_supersede_rows=removed_supersede,
                audit_event_id=audit_event_id,
            )
            repos.origin_delete.add(
                MemoryOriginDeleteRecord(
                    tenant_id=tenant_id,
                    project_id=project_id,
                    session_id=session_id,
                    idempotency_key=idempotency_key,
                    actor=actor,
                    reason=reason,
                    result_json=_origin_result_to_json(
                        result, removed_spend_rows=removed_spend_rows
                    ),
                    created_at=now,
                )
            )
            return result

    def _memory_texts(self, repos: MemoryRepositories, memory_id: str) -> tuple[str, ...]:
        texts = {version.content for version in repos.versions.list_for_memory(memory_id)}
        texts.update(
            row.excerpt for row in repos.evidence.list_for_memory(memory_id) if row.excerpt
        )
        return tuple(sorted(texts, key=len, reverse=True))

    def _invalidate_proposal(
        self,
        repos: MemoryRepositories,
        proposal: MemoryProposal,
        *,
        decided_at: datetime,
        actor: str,
    ) -> None:
        updated = MemoryProposal(
            id=proposal.id,
            tenant_id=proposal.tenant_id,
            project_id=proposal.project_id,
            origin=proposal.origin,
            status=ProposalStatus.REJECTED,
            tier=proposal.tier,
            summary=PROPOSAL_INVALIDATED_SUMMARY,
            operations=(),
            base_versions={},
            base_states={},
            created_at=proposal.created_at,
            decided_at=decided_at,
            decided_by=actor,
        )
        repos.proposals.update(updated)
        repos.proposal_decisions.delete_for_proposal(proposal.id)
        repos.proposal_inverses.delete_for_proposal(
            tenant_id=proposal.tenant_id,
            project_id=proposal.project_id,
            proposal_id=proposal.id,
        )

    def _cleanup_deleted_content(
        self,
        repos: MemoryRepositories,
        *,
        tenant_id: str,
        project_id: str,
        texts: tuple[str, ...],
        deleted_memory_ids: tuple[str, ...],
        decided_at: datetime,
        actor: str,
        session_id: str | None = None,
    ) -> tuple[int, int, int]:
        proposals = repos.proposals.list_for_scope(
            tenant_id=tenant_id,
            project_id=project_id,
            status=None,
        )
        updated_proposals = 0
        for proposal in proposals:
            inverse_rows = repos.proposal_inverses.list_for_proposal(
                tenant_id=tenant_id,
                project_id=project_id,
                proposal_id=proposal.id,
            )
            inverse_quotes_deleted_text = bool(texts) and any(
                scrub_json_value(row.before_snapshot, texts) != row.before_snapshot
                for row in inverse_rows
            )
            if (
                proposal_references_any_memory(proposal, deleted_memory_ids)
                or (
                    session_id is not None
                    and proposal_originates_from_session(proposal, session_id)
                )
                or inverse_quotes_deleted_text
            ):
                self._invalidate_proposal(
                    repos,
                    proposal,
                    decided_at=decided_at,
                    actor=actor,
                )
                updated_proposals += 1
            elif texts:
                scrubbed = scrub_proposal_text(proposal, texts)
                if scrubbed is None:
                    self._invalidate_proposal(repos, proposal, decided_at=decided_at, actor=actor)
                    updated_proposals += 1
                    continue
                updated_proposal, changed = scrubbed
                if changed:
                    repos.proposals.update(updated_proposal)
                    updated_proposals += 1
        updated_verdicts = (
            repos.verdict_cleanup.scrub_text(
                tenant_id=tenant_id,
                project_id=project_id,
                texts=texts,
            )
            if texts
            else 0
        )
        if texts:
            repos.evidence.scrub_excerpts(  # type: ignore[attr-defined]
                tenant_id=tenant_id,
                project_id=project_id,
                texts=texts,
            )
        removed_verdict_evidence = 0
        for memory_id in deleted_memory_ids:
            removed_verdict_evidence += repos.verdict_cleanup.delete_evidence_for_memory(
                tenant_id=tenant_id,
                project_id=project_id,
                memory_id=memory_id,
            )
        return updated_proposals, updated_verdicts, removed_verdict_evidence

    def _create_candidate(
        self,
        repos: MemoryRepositories,
        request: IngestRequest,
        *,
        state: MemoryState = MemoryState.CANDIDATE,
        valid_from: datetime | None = None,
        topic_key: str | None = None,
        extra_payload: dict[str, object] | None = None,
    ) -> tuple[IngestResult, MemoryVersion]:
        observed_at = request.observed_at
        resolved_topic_key = topic_key if topic_key is not None else request.topic_key
        resolved_valid_from = valid_from if valid_from is not None else request.valid_from
        item = MemoryItem(
            tenant_id=request.tenant_id,
            project_id=request.project_id,
            memory_type=request.memory_type,
            state=state,
            confidence=request.confidence,
            content_hash=request.content_hash,
            created_at=observed_at,
            updated_at=observed_at,
            kind=request.kind,
            topic_key=resolved_topic_key,
            valid_from=resolved_valid_from,
            applies_to=request.applies_to,
            source_trust=request.source_trust,
        )
        # The item is inserted before its version because current_version_id
        # references memory_versions(id); the link is set right after.
        repos.items.add(item)
        version = MemoryVersion(
            id=str(uuid4()),
            tenant_id=request.tenant_id,
            project_id=request.project_id,
            memory_id=item.id,
            version_number=1,
            content=request.content,
            content_hash=request.content_hash,
            actor=request.actor,
            created_at=observed_at,
        )
        repos.versions.add(version)
        item = item.model_copy(update={"current_version_id": version.id})
        repos.items.update(item)
        repos.search_index.index(
            memory_id=item.id,
            tenant_id=item.tenant_id,
            project_id=item.project_id,
            state=item.state,
            content=version.content,
        )

        source = MemorySource(
            tenant_id=request.tenant_id,
            project_id=request.project_id,
            memory_id=item.id,
            source_type=request.source_type,
            actor=request.actor,
            session_id=request.session_id,
            harness=request.harness,
            artifact_ref=request.artifact_ref,
            created_at=observed_at,
        )
        repos.sources.add(source)
        refs = _evidence_refs(request)
        for ref in refs:
            repos.evidence.add(
                MemoryEvidence(
                    tenant_id=request.tenant_id,
                    project_id=request.project_id,
                    memory_id=item.id,
                    source_id=source.id,
                    evidence_type=request.evidence_type,
                    reference=ref,
                    excerpt=request.excerpt,
                    source_trust=request.source_trust,
                    created_at=observed_at,
                )
            )
        payload: dict[str, object] = {
            "memory_type": request.memory_type.value,
            "state": item.state.value,
            "content_hash": request.content_hash,
            "observation_event_type": request.event_type,
            "kind": request.kind.value,
        }
        if extra_payload:
            payload.update(extra_payload)
        repos.events.append(
            _event(
                request,
                item.id,
                CREATED_EVENT,
                refs,
                payload,
            )
        )
        return (
            IngestResult(
                memory_id=item.id,
                version_id=version.id,
                created=True,
                state=item.state,
            ),
            version,
        )

    def supersede(
        self,
        previous: str,
        new: IngestRequest,
        since: datetime,
        reason: str,
        actor: str,
        idempotency_key: str,
        tenant_id: str | None = None,
        project_id: str | None = None,
    ) -> SupersedeResult:
        ensure_memory_scope(new.memory_type, new.project_id)
        since_utc = as_utc(since)
        if new.valid_from is not None and as_utc(new.valid_from) != since_utc:
            raise MemoryValidationError("valid_from must match since for supersede")
        new_version: MemoryVersion | None = None
        result: SupersedeResult | None = None
        with self._unit_of_work.transaction(self._capability) as repos:
            item = self._require_item(repos, previous, tenant_id, project_id)
            replay = repos.supersede.get(
                tenant_id=item.tenant_id,
                project_id=item.project_id,
                idempotency_key=idempotency_key,
            )
            if replay is not None:
                replacement = repos.items.get(replay.new_memory_id)
                resolved_topic = new.topic_key if new.topic_key is not None else item.topic_key
                if (
                    replay.previous_id != item.id
                    or replay.new_content_hash != new.content_hash
                    or replay.since != since_utc
                    or replay.reason != reason
                    or replacement is None
                    or replacement.kind is not new.kind
                    or replacement.topic_key != resolved_topic
                    or replacement.applies_to != new.applies_to
                ):
                    raise MemoryIdempotencyConflictError(
                        "idempotency key already used for a different request"
                    )
                result = SupersedeResult(
                    previous_id=replay.previous_id,
                    new_memory_id=replay.new_memory_id,
                    new_version_id=replay.new_version_id,
                    since=replay.since,
                    state=replay.state,
                    replayed=True,
                )
            else:
                result, new_version = self._apply_supersede(
                    repos,
                    item=item,
                    new=new,
                    since_utc=since_utc,
                    reason=reason,
                    actor=actor,
                    idempotency_key=idempotency_key,
                )
        if new_version is not None:
            self._index_version_best_effort(new_version)
        assert result is not None
        return result

    def _apply_supersede(
        self,
        repos: MemoryRepositories,
        *,
        item: MemoryItem,
        new: IngestRequest,
        since_utc: datetime,
        reason: str,
        actor: str,
        idempotency_key: str | None,
    ) -> tuple[SupersedeResult, MemoryVersion]:
        if new.tenant_id != item.tenant_id or new.project_id != item.project_id:
            raise MemoryValidationError(
                "supersede replacement must stay in the same tenant and project"
            )
        if item.state is not MemoryState.ACTIVE or item.valid_to is not None:
            raise InvalidMemoryTransitionError(
                f"cannot supersede memory in state {item.state.value}"
            )
        if item.valid_from is not None and since_utc <= as_utc(item.valid_from):
            raise MemoryValidationError("since must be after previous valid_from")

        closed = item.model_copy(update={"valid_to": since_utc, "updated_at": since_utc})
        repos.items.update(closed)
        resolved_topic = new.topic_key if new.topic_key is not None else item.topic_key
        created, new_version = self._create_candidate(
            repos,
            new,
            state=MemoryState.ACTIVE,
            valid_from=since_utc,
            topic_key=resolved_topic,
            extra_payload={
                "supersedes": item.id,
                "reason": reason,
                "since": canonical_utc_text(since_utc),
            },
        )
        linked = closed.model_copy(update={"superseded_by": created.memory_id})
        repos.items.update(linked)
        repos.events.append(
            MemoryEvent(
                tenant_id=item.tenant_id,
                project_id=item.project_id,
                memory_id=item.id,
                event_type=SUPERSEDED_EVENT,
                actor=actor,
                confidence=item.confidence,
                payload={
                    "valid_to": canonical_utc_text(since_utc),
                    "superseded_by": created.memory_id,
                    "reason": reason,
                },
                created_at=since_utc,
            )
        )
        repos.audit.append(
            AuditEvent.parse(
                {
                    "tenant_id": item.tenant_id,
                    "project_id": item.project_id,
                    "actor": actor,
                    "action": SUPERSEDE_AUDIT_ACTION,
                    "subject_type": "memory",
                    "subject_id": item.id,
                    "payload": {
                        "previous_id": item.id,
                        "new_memory_id": created.memory_id,
                        "since": canonical_utc_text(since_utc),
                        "reason": reason,
                        "kind": new.kind.value,
                        "topic_key": resolved_topic,
                    },
                    "created_at": since_utc,
                }
            )
        )
        if idempotency_key is not None:
            repos.supersede.add(
                MemorySupersedeRecord(
                    tenant_id=item.tenant_id,
                    project_id=item.project_id,
                    idempotency_key=idempotency_key,
                    previous_id=item.id,
                    new_memory_id=created.memory_id,
                    new_version_id=created.version_id,
                    new_content_hash=new.content_hash,
                    since=since_utc,
                    reason=reason,
                    actor=actor,
                    state=created.state,
                    created_at=since_utc,
                )
            )
        result = SupersedeResult(
            previous_id=item.id,
            new_memory_id=created.memory_id,
            new_version_id=created.version_id,
            since=since_utc,
            state=created.state,
        )
        return result, new_version

    def _apply_supersede_replacement(
        self,
        repos: MemoryRepositories,
        *,
        proposal: MemoryProposal,
        operation: SupersedeOperation,
        actor: str,
    ) -> list[str]:
        previous = self._proposal_item(repos, operation.memory_id, proposal)
        replacement_id = operation.replacement_memory_id
        replacement_version_id = operation.replacement_version_id
        if replacement_id is None or replacement_version_id is None:
            raise ProposalValidationError("replacement memory reference is required")
        replacement = self._proposal_item(repos, replacement_id, proposal)
        if replacement.id == previous.id:
            raise ProposalValidationError("replacement memory must be another memory")
        if (
            replacement.current_version_id != replacement_version_id
            or replacement.valid_to is not None
            or replacement.state is MemoryState.DELETED
            or replacement.state is MemoryState.DEPRECATED
        ):
            raise ProposalConflictError("replacement memory is not current")
        if previous.valid_to is not None or previous.state in (
            MemoryState.DELETED,
            MemoryState.DEPRECATED,
        ):
            raise InvalidMemoryTransitionError(
                f"cannot supersede memory in state {previous.state.value}"
            )
        since_utc = as_utc(operation.since)
        if previous.valid_from is not None and since_utc <= as_utc(previous.valid_from):
            raise MemoryValidationError("since must be after previous valid_from")
        closed = previous.model_copy(update={"valid_to": since_utc, "updated_at": since_utc})
        repos.items.update(closed)
        linked = closed.model_copy(update={"superseded_by": replacement.id})
        repos.items.update(linked)
        repos.events.append(
            MemoryEvent(
                tenant_id=previous.tenant_id,
                project_id=previous.project_id,
                memory_id=previous.id,
                event_type=SUPERSEDED_EVENT,
                actor=actor,
                confidence=previous.confidence,
                payload={
                    "valid_to": canonical_utc_text(since_utc),
                    "superseded_by": replacement.id,
                    "reason": operation.reason,
                },
                created_at=since_utc,
            )
        )
        repos.audit.append(
            AuditEvent.parse(
                {
                    "tenant_id": previous.tenant_id,
                    "project_id": previous.project_id,
                    "actor": actor,
                    "action": SUPERSEDE_AUDIT_ACTION,
                    "subject_type": "memory",
                    "subject_id": previous.id,
                    "payload": {
                        "previous_id": previous.id,
                        "new_memory_id": replacement.id,
                        "since": canonical_utc_text(since_utc),
                        "reason": operation.reason,
                        "kind": replacement.kind.value,
                        "topic_key": replacement.topic_key or previous.topic_key,
                    },
                    "created_at": since_utc,
                }
            )
        )
        return [previous.id, replacement.id]

    def _record_duplicate(
        self,
        repos: MemoryRepositories,
        request: IngestRequest,
        existing: MemoryItem,
    ) -> IngestResult:
        observed_at = request.observed_at
        existing_sources = repos.sources.list_for_memory(existing.id)
        source = next(
            (
                candidate
                for candidate in existing_sources
                if (
                    candidate.source_type,
                    candidate.actor,
                    candidate.session_id,
                    candidate.harness,
                    candidate.artifact_ref,
                )
                == (
                    request.source_type,
                    request.actor,
                    request.session_id,
                    request.harness,
                    request.artifact_ref,
                )
            ),
            None,
        )
        changed = False
        if source is None:
            source = MemorySource(
                tenant_id=request.tenant_id,
                project_id=request.project_id,
                memory_id=existing.id,
                source_type=request.source_type,
                actor=request.actor,
                session_id=request.session_id,
                harness=request.harness,
                artifact_ref=request.artifact_ref,
                created_at=observed_at,
            )
            repos.sources.add(source)
            changed = True

        source_sessions: dict[str | None, str | None] = {
            row.id: row.session_id for row in existing_sources
        }
        if source is not None:
            source_sessions[source.id] = source.session_id
        known = {
            (source_sessions.get(row.source_id), row.evidence_type, row.reference)
            for row in repos.evidence.list_for_memory(existing.id)
        }
        refs = _evidence_refs(request)
        for ref in refs:
            key = (request.session_id, request.evidence_type, ref)
            if key in known:
                continue
            repos.evidence.add(
                MemoryEvidence(
                    tenant_id=request.tenant_id,
                    project_id=request.project_id,
                    memory_id=existing.id,
                    source_id=source.id,
                    evidence_type=request.evidence_type,
                    reference=ref,
                    excerpt=request.excerpt,
                    source_trust=request.source_trust,
                    created_at=observed_at,
                )
            )
            known.add(key)
            changed = True

        if changed:
            repos.events.append(
                _event(
                    request,
                    existing.id,
                    SOURCE_ADDED_EVENT,
                    refs,
                    {
                        "duplicate_of": existing.id,
                        "content_hash": existing.content_hash,
                        "observation_event_type": request.event_type,
                    },
                )
            )
        return IngestResult(
            memory_id=existing.id,
            version_id=existing.current_version_id,
            created=False,
            state=existing.state,
        )

    def _require_item(
        self,
        repos: MemoryRepositories,
        memory_id: str,
        tenant_id: str | None,
        project_id: str | None,
    ) -> MemoryItem:
        item = repos.items.get(memory_id)
        if (
            item is None
            or (tenant_id is not None and item.tenant_id != tenant_id)
            or (project_id is not None and item.project_id != project_id)
        ):
            raise MemoryNotFoundError(f"memory {memory_id!r} does not exist")
        return item

    def _replay_operation(
        self,
        repos: MemoryRepositories,
        *,
        item: MemoryItem,
        operation: str,
        idempotency_key: str | None,
        approval_id: str | None = None,
    ) -> MemoryItem | None:
        if idempotency_key is None:
            return None
        record = repos.operation_idempotency.get(
            tenant_id=item.tenant_id,
            project_id=item.project_id,
            idempotency_key=idempotency_key,
        )
        if record is None:
            return None
        if (
            record.operation != operation
            or record.memory_id != item.id
            or (operation == DELETE_OPERATION and record.approval_id != approval_id)
        ):
            raise MemoryIdempotencyConflictError(
                "idempotency key already used for a different request"
            )
        return item.model_copy(update={"state": record.state})

    def _record_operation(
        self,
        repos: MemoryRepositories,
        *,
        item: MemoryItem,
        operation: str,
        idempotency_key: str | None,
        state: MemoryState,
        approval_id: str | None,
        created_at: datetime,
    ) -> None:
        if idempotency_key is None:
            return
        repos.operation_idempotency.add(
            MemoryOperationIdempotencyRecord(
                tenant_id=item.tenant_id,
                project_id=item.project_id,
                idempotency_key=idempotency_key,
                operation=operation,
                memory_id=item.id,
                state=state,
                approval_id=approval_id,
                created_at=created_at,
            )
        )

    def _transition(
        self,
        memory_id: str,
        target: MemoryState,
        *,
        operation: str,
        actor: str,
        session_id: str | None,
        harness: str | None,
        tenant_id: str | None = None,
        project_id: str | None = None,
        reason: str | None = None,
        evidence_ref: str | None = None,
        idempotency_key: str | None = None,
    ) -> MemoryItem:
        with self._unit_of_work.transaction(self._capability) as repos:
            item = self._require_item(repos, memory_id, tenant_id, project_id)
            replay = self._replay_operation(
                repos,
                item=item,
                operation=operation,
                idempotency_key=idempotency_key,
            )
            if replay is not None:
                return replay
            return self._apply_transition(
                repos,
                item=item,
                target=target,
                operation=operation,
                actor=actor,
                session_id=session_id,
                harness=harness,
                reason=reason,
                evidence_ref=evidence_ref,
                idempotency_key=idempotency_key,
                created_at=datetime.now(UTC),
            )

    def _apply_transition(
        self,
        repos: MemoryRepositories,
        *,
        item: MemoryItem,
        target: MemoryState,
        operation: str,
        actor: str,
        session_id: str | None,
        harness: str | None,
        reason: str | None,
        evidence_ref: str | None,
        idempotency_key: str | None,
        created_at: datetime,
    ) -> MemoryItem:
        ensure_transition(item.state, target)
        updated_at = created_at
        updated = item.model_copy(update={"state": target, "updated_at": updated_at})
        repos.items.update(updated)
        repos.search_index.update_state(item.id, target)
        event_payload: dict[str, object] = {
            "from_state": item.state.value,
            "to_state": target.value,
        }
        if reason is not None:
            event_payload["reason"] = reason
        if evidence_ref is not None:
            event_payload["evidence_ref"] = evidence_ref
        repos.events.append(
            MemoryEvent(
                tenant_id=item.tenant_id,
                project_id=item.project_id,
                memory_id=item.id,
                event_type=EVENT_TYPES[target],
                actor=actor,
                session_id=session_id,
                harness=harness,
                confidence=item.confidence,
                evidence_refs=(evidence_ref,) if evidence_ref is not None else (),
                payload=event_payload,
                created_at=updated_at,
            )
        )
        audit_action = MAINTENANCE_AUDIT_ACTIONS.get(target)
        if audit_action is not None and reason is not None:
            repos.audit.append(
                AuditEvent.parse(
                    {
                        "tenant_id": item.tenant_id,
                        "project_id": item.project_id,
                        "actor": actor,
                        "action": audit_action,
                        "subject_type": "memory",
                        "subject_id": item.id,
                        "payload": {
                            "memory_id": item.id,
                            "from_state": item.state.value,
                            "to_state": target.value,
                            "reason": reason,
                            "evidence_ref": evidence_ref,
                        },
                        "created_at": updated_at,
                    }
                )
            )
        self._record_operation(
            repos,
            item=updated,
            operation=operation,
            idempotency_key=idempotency_key,
            state=target,
            approval_id=None,
            created_at=updated_at,
        )
        return updated

    def create_reuse_rule(
        self,
        *,
        tenant_id: str,
        project_id: str,
        domain_label: str,
        entry_path: str,
        symbol: str | None,
        guidance: str,
        actor: str,
        channel: IngestionChannel,
        anchor_index: ReuseAnchorIndex,
    ) -> MemoryProposal:
        """Draft one Tier 3 reuse-rule convention proposal anchored to indexed code (S5)."""
        fields = validate_reuse_rule_input(
            tenant_id=tenant_id,
            project_id=project_id,
            domain_label=domain_label,
            entry_path=entry_path,
            symbol=symbol,
            guidance=guidance,
            actor=actor,
        )
        facts = anchor_index.resolve(
            tenant_id=fields.tenant_id,
            project_id=fields.project_id,
            entry_path=fields.entry_path,
            qualified_name=fields.symbol,
        )
        if not facts.project_found:
            raise ProposalNotFoundError("project not found")
        if facts.file_sha256 is None:
            raise ProposalValidationError("entry file is not indexed in this project")
        if fields.symbol and facts.symbol_found is not True:
            raise ProposalValidationError("symbol not found in the indexed entry file")
        operation = CreateOperation(
            op="create",
            content=reuse_rule_content(
                fields.entry_path, fields.symbol, fields.domain_label, fields.guidance
            ),
            kind=MemoryKind.CONVENTION,
            actor=fields.actor,
            source_type=REUSE_RULE_SOURCE_TYPE,
            artifact_ref=fields.entry_path,
            evidence_type=REUSE_RULE_EVIDENCE_TYPE,
            evidence_refs=(fields.entry_path,),
            anchor_path=fields.entry_path,
            anchor_qualified_name=fields.symbol,
            anchor_file_sha256=facts.file_sha256,
        )
        return self.create_proposal(
            tenant_id=fields.tenant_id,
            project_id=fields.project_id,
            origin=reuse_rule_origin(channel),
            summary=reuse_rule_summary(fields.domain_label, fields.entry_path, fields.symbol),
            actor=fields.actor,
            operations=(operation,),
            allow_auto_apply=False,
        )

    def create_proposal(
        self,
        *,
        tenant_id: str,
        project_id: str,
        origin: ProposalOrigin,
        summary: str,
        actor: str,
        operations: Sequence[ProposalOperation],
        model_profile: str | None = None,
        allow_auto_apply: bool = True,
    ) -> MemoryProposal:
        """Validate references, classify the tier, store versions and audit the draft."""
        with self._unit_of_work.transaction(self._capability) as repos:
            proposal = self._store_proposal(
                repos,
                tenant_id=tenant_id,
                project_id=project_id,
                origin=origin,
                summary=summary,
                actor=actor,
                operations=operations,
                model_profile=model_profile,
            )
        if (
            allow_auto_apply
            and proposal.tier is ProposalTier.TIER_2
            and self._tier2_enabled_for(tenant_id, project_id)
        ):
            auto_applied = self._try_auto_apply_tier2(proposal)
            if auto_applied is not None:
                return auto_applied
        return proposal

    def create_proposals(
        self,
        *,
        tenant_id: str,
        project_id: str,
        origin: ProposalOrigin,
        entries: Sequence[PendingProposal],
        model_profile: str | None = None,
        allow_auto_apply: bool = True,
    ) -> tuple[MemoryProposal, ...]:
        """Store every proposal in one transaction: all of them or none."""
        with self._unit_of_work.transaction(self._capability) as repos:
            proposals = tuple(
                self._store_proposal(
                    repos,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    origin=origin,
                    summary=entry.summary,
                    actor=entry.actor,
                    operations=entry.operations,
                    model_profile=model_profile,
                )
                for entry in entries
            )
        if allow_auto_apply:
            decided: list[MemoryProposal] = []
            for proposal in proposals:
                if proposal.tier is ProposalTier.TIER_2 and self._tier2_enabled_for(
                    tenant_id, project_id
                ):
                    auto_applied = self._try_auto_apply_tier2(proposal)
                    decided.append(auto_applied if auto_applied is not None else proposal)
                    continue
                decided.append(proposal)
            return tuple(decided)
        return proposals

    def _store_proposal(
        self,
        repos: MemoryRepositories,
        *,
        tenant_id: str,
        project_id: str,
        origin: ProposalOrigin,
        summary: str,
        actor: str,
        operations: Sequence[ProposalOperation],
        model_profile: str | None = None,
    ) -> MemoryProposal:
        ops = tuple(operations)
        if not 1 <= len(ops) <= MAX_PROPOSAL_OPERATIONS:
            raise ProposalValidationError(
                f"proposal must contain between 1 and {MAX_PROPOSAL_OPERATIONS} operations"
            )
        base_versions: dict[str, str] = {}
        base_states: dict[str, str] = {}
        items: dict[str, MemoryItem] = {}
        for operation in ops:
            for memory_id, version_id in referenced_memory_versions(operation):
                item = repos.items.get(memory_id)
                if item is None or item.tenant_id != tenant_id or item.project_id != project_id:
                    raise ProposalNotFoundError(f"referenced memory {memory_id!r} not found")
                if item.current_version_id != version_id:
                    raise ProposalConflictError(
                        f"proposal base version for memory {memory_id!r} is stale"
                    )
                known = base_versions.get(memory_id)
                if known is not None and known != version_id:
                    raise ProposalConflictError(f"conflicting versions for memory {memory_id!r}")
                base_versions[memory_id] = version_id
                base_states[memory_id] = memory_snapshot(item)
                items[memory_id] = item
        tier = self._classify_proposal_tier(repos, operations=ops, items=items)
        created_at = self._now()
        proposal = MemoryProposal(
            tenant_id=tenant_id,
            project_id=project_id,
            origin=origin,
            status=ProposalStatus.PENDING,
            tier=tier,
            summary=summary,
            operations=ops,
            base_versions=base_versions,
            base_states=base_states,
            created_at=created_at,
        )
        repos.proposals.add(proposal)
        audit_payload: dict[str, object] = {
            "proposal_id": proposal.id,
            "operations": operation_names(ops),
            "origin": origin.value,
        }
        if model_profile is not None:
            audit_payload["model_profile"] = model_profile
        repos.audit.append(
            AuditEvent.parse(
                {
                    "tenant_id": tenant_id,
                    "project_id": project_id,
                    "actor": actor,
                    "action": PROPOSAL_CREATED_AUDIT_ACTION,
                    "subject_type": "memory_proposal",
                    "subject_id": proposal.id,
                    "payload": audit_payload,
                    "created_at": created_at,
                }
            )
        )
        return proposal

    def model_review_context(
        self,
        *,
        tenant_id: str,
        project_id: str,
        memory_id: str,
        candidate_ids: Sequence[str] | None = None,
    ) -> CuratorModelReviewContext:
        """Return the bounded scoped text the curator model may receive (S15)."""
        with self._unit_of_work.transaction(self._capability) as repos:
            item = self._require_item(repos, memory_id, tenant_id, project_id)
            if item.state is MemoryState.DELETED:
                raise MemoryNotFoundError(f"memory {memory_id!r} does not exist")
            if item.current_version_id is None:
                raise MemoryNotFoundError(f"memory {memory_id!r} has no current version")
            version = repos.versions.get(item.current_version_id)
            if version is None:
                raise MemoryNotFoundError(f"memory {memory_id!r} has no current version")
            memory = RelationMemory(
                memory_id=item.id,
                version_id=version.id,
                content=version.content,
                memory_type=item.memory_type,
                kind=item.kind,
                topic_key=item.topic_key,
                created_at=item.created_at,
                valid_from=item.valid_from,
            )
            excerpts = tuple(
                _bounded_excerpt(row.excerpt)
                for row in repos.evidence.list_for_memory(item.id)
                if row.excerpt
            )[:MAX_CURATOR_MODEL_EXCERPTS]
            if candidate_ids is not None:
                candidates = self._explicit_relation_candidates(
                    repos,
                    memory=memory,
                    candidate_ids=candidate_ids,
                    tenant_id=tenant_id,
                    project_id=project_id,
                )
            else:
                candidates = self._model_relation_candidates(
                    repos,
                    memory=memory,
                    tenant_id=tenant_id,
                    project_id=project_id,
                )
        return CuratorModelReviewContext(
            memory=memory,
            candidates=candidates,
            excerpts=excerpts,
            now=self._now(),
        )

    def _model_relation_candidates(
        self,
        repos: MemoryRepositories,
        *,
        memory: RelationMemory,
        tenant_id: str,
        project_id: str,
    ) -> tuple[RelationMemory, ...]:
        """Return only the few related current memories compared with `memory` (S15)."""
        others = sorted(
            (
                candidate
                for candidate in self._relation_memories(
                    repos, tenant_id=tenant_id, project_id=project_id
                )
                if candidate.memory_id != memory.memory_id
            ),
            key=lambda candidate: (candidate.created_at, candidate.memory_id),
        )
        existing = self._existing_relation_keys(repos, tenant_id=tenant_id, project_id=project_id)
        related: list[tuple[float, str, RelationMemory]] = []
        for candidate in others:
            older, newer = (
                (candidate, memory)
                if (candidate.created_at, candidate.memory_id)
                <= (memory.created_at, memory.memory_id)
                else (memory, candidate)
            )
            relation = relation_candidate(older, newer, excluded_keys=existing)
            if relation is None:
                continue
            score = relation.similarity if relation.similarity is not None else 0.0
            related.append((score, candidate.memory_id, candidate))
        related.sort(key=lambda item: (-item[0], item[1]))
        return tuple(candidate for _score, _id, candidate in related)[:MAX_CURATOR_MODEL_CANDIDATES]

    def _explicit_relation_candidates(
        self,
        repos: MemoryRepositories,
        *,
        memory: RelationMemory,
        candidate_ids: Sequence[str],
        tenant_id: str,
        project_id: str,
    ) -> tuple[RelationMemory, ...]:
        """Scope requested candidate ids by the same relation triggers as auto selection."""
        seen: set[str] = set()
        requested: list[RelationMemory] = []
        for candidate_id in candidate_ids:
            if candidate_id in seen or candidate_id == memory.memory_id:
                continue
            seen.add(candidate_id)
            candidate = self._scoped_relation_memory(
                repos, candidate_id, tenant_id=tenant_id, project_id=project_id
            )
            if candidate is not None:
                requested.append(candidate)
        existing = self._existing_relation_keys(repos, tenant_id=tenant_id, project_id=project_id)
        related: list[tuple[float, str, RelationMemory]] = []
        for candidate in requested:
            older, newer = (
                (candidate, memory)
                if (candidate.created_at, candidate.memory_id)
                <= (memory.created_at, memory.memory_id)
                else (memory, candidate)
            )
            relation = relation_candidate(older, newer, excluded_keys=existing)
            if relation is None:
                continue
            score = relation.similarity if relation.similarity is not None else 0.0
            related.append((score, candidate.memory_id, candidate))
        related.sort(key=lambda item: (-item[0], item[1]))
        return tuple(candidate for _score, _id, candidate in related)[:MAX_CURATOR_MODEL_CANDIDATES]

    def detect_relations_for_memory(
        self,
        *,
        tenant_id: str,
        project_id: str,
        memory_id: str,
        candidate_ids: Sequence[str] | None = None,
    ) -> tuple[MemoryProposal, ...]:
        """Draft deterministic relation proposals scoped to one memory, never the project."""
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            raise ProposalValidationError("tenant_id is required")
        if not isinstance(project_id, str) or not project_id.strip():
            raise ProposalValidationError("project_id is required")
        if not isinstance(memory_id, str) or not memory_id.strip():
            raise ProposalValidationError("memory_id is required")
        context = self.model_review_context(
            tenant_id=tenant_id,
            project_id=project_id,
            memory_id=memory_id,
            candidate_ids=candidate_ids,
        )
        with self._unit_of_work.transaction(self._capability) as repos:
            excluded = self._existing_relation_keys(
                repos, tenant_id=tenant_id, project_id=project_id
            )
            detected: list[RelationCandidate] = []
            for candidate in context.candidates:
                older, newer = (
                    (candidate, context.memory)
                    if (candidate.created_at, candidate.memory_id)
                    <= (context.memory.created_at, context.memory.memory_id)
                    else (context.memory, candidate)
                )
                relation = relation_candidate(older, newer, excluded_keys=excluded)
                if relation is not None:
                    detected.append(relation)
            detected.sort(
                key=lambda candidate: (
                    -(candidate.similarity if candidate.similarity is not None else 0.0),
                    candidate.older.memory_id,
                    candidate.newer.memory_id,
                )
            )
            created: list[MemoryProposal] = []
            now = self._now()
            for detected_candidate in detected:
                operation = build_relation_operation(
                    detected_candidate, since=self._relation_since(detected_candidate, now)
                )
                created.append(
                    self._store_proposal(
                        repos,
                        tenant_id=tenant_id,
                        project_id=project_id,
                        origin=ProposalOrigin.REFLECT,
                        summary=relation_summary(detected_candidate),
                        actor=RELATION_DETECTOR_ACTOR,
                        operations=(operation,),
                    )
                )
        return tuple(created)

    def _scoped_relation_memory(
        self,
        repos: MemoryRepositories,
        memory_id: str,
        *,
        tenant_id: str,
        project_id: str,
    ) -> RelationMemory | None:
        item = self._require_item(repos, memory_id, tenant_id, project_id)
        if item.state is MemoryState.DELETED or item.current_version_id is None:
            return None
        version = repos.versions.get(item.current_version_id)
        if version is None:
            return None
        return RelationMemory(
            memory_id=item.id,
            version_id=version.id,
            content=version.content,
            memory_type=item.memory_type,
            kind=item.kind,
            topic_key=item.topic_key,
            created_at=item.created_at,
            valid_from=item.valid_from,
        )

    def _relation_memories(
        self, repos: MemoryRepositories, *, tenant_id: str, project_id: str
    ) -> list[RelationMemory]:
        result: list[RelationMemory] = []
        items = repos.items.list_current_for_scope(
            tenant_id=tenant_id,
            project_id=project_id,
            limit=MAX_RELATION_MEMORIES,
        )
        for item in items:
            if item.current_version_id is None:
                continue
            version = repos.versions.get(item.current_version_id)
            if version is None:
                continue
            result.append(
                RelationMemory(
                    memory_id=item.id,
                    version_id=version.id,
                    content=version.content,
                    memory_type=item.memory_type,
                    kind=item.kind,
                    topic_key=item.topic_key,
                    created_at=item.created_at,
                    valid_from=item.valid_from,
                )
            )
        return result

    @staticmethod
    def _existing_relation_keys(
        repos: MemoryRepositories, *, tenant_id: str, project_id: str
    ) -> set[RelationPairKey]:
        keys: set[RelationPairKey] = set()
        for proposal in repos.proposals.list_for_scope(
            tenant_id=tenant_id, project_id=project_id, status=None
        ):
            if proposal.status is ProposalStatus.STALE:
                continue
            for operation in proposal.operations:
                if isinstance(operation, MergeOperation):
                    for source in operation.sources:
                        keys.add(
                            pair_key(
                                operation.memory_id,
                                operation.version_id,
                                source.memory_id,
                                source.version_id,
                            )
                        )
                elif (
                    isinstance(operation, SupersedeOperation)
                    and operation.replacement_memory_id is not None
                    and operation.replacement_version_id is not None
                ):
                    keys.add(
                        pair_key(
                            operation.memory_id,
                            operation.version_id,
                            operation.replacement_memory_id,
                            operation.replacement_version_id,
                        )
                    )
        return keys

    def _semantic_relation_pairs(
        self,
        memories: Sequence[RelationMemory],
        *,
        tenant_id: str,
        project_id: str,
    ) -> set[tuple[str, str]]:
        finder = self._semantic_relations
        if finder is None:
            return set()
        known = {memory.memory_id for memory in memories}
        pairs: set[tuple[str, str]] = set()
        for memory in memories:
            try:
                others = finder.candidate_memory_ids(
                    tenant_id=tenant_id,
                    project_id=project_id,
                    text=memory.content,
                    limit=MAX_SEMANTIC_RELATION_NEIGHBORS,
                )
            except Exception as exc:
                logger.warning(
                    "relation.semantic_candidates_failed",
                    error_type=type(exc).__name__,
                )
                continue
            for other in others:
                if other == memory.memory_id or other not in known:
                    continue
                pairs.add(
                    (memory.memory_id, other)
                    if memory.memory_id <= other
                    else (other, memory.memory_id)
                )
        return pairs

    def detect_relations(self, *, tenant_id: str, project_id: str) -> tuple[MemoryProposal, ...]:
        """Create deterministic relation proposals without applying or merging anything."""
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            raise ProposalValidationError("tenant_id is required")
        if not isinstance(project_id, str) or not project_id.strip():
            raise ProposalValidationError("project_id is required")
        with self._unit_of_work.transaction(self._capability) as repos:
            snapshot = self._relation_memories(repos, tenant_id=tenant_id, project_id=project_id)
        semantic_pairs = self._semantic_relation_pairs(
            snapshot, tenant_id=tenant_id, project_id=project_id
        )
        created: list[MemoryProposal] = []
        with self._unit_of_work.transaction(self._capability) as repos:
            current = self._relation_memories(repos, tenant_id=tenant_id, project_id=project_id)
            excluded = self._existing_relation_keys(
                repos, tenant_id=tenant_id, project_id=project_id
            )
            candidates = find_relation_candidates(
                current, semantic_pairs=semantic_pairs, excluded_keys=excluded
            )
            now = self._now()
            for candidate in candidates:
                operation = build_relation_operation(
                    candidate, since=self._relation_since(candidate, now)
                )
                proposal = self._store_proposal(
                    repos,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    origin=ProposalOrigin.REFLECT,
                    summary=relation_summary(candidate),
                    actor=RELATION_DETECTOR_ACTOR,
                    operations=(operation,),
                )
                created.append(proposal)
        return tuple(created)

    def reflect(self, *, tenant_id: str, project_id: str) -> tuple[MemoryProposal, ...]:
        """Draft confidence, conflict and unused-review proposals without applying any (S10)."""
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            raise ProposalValidationError("tenant_id is required")
        if not isinstance(project_id, str) or not project_id.strip():
            raise ProposalValidationError("project_id is required")
        created = list(self.detect_relations(tenant_id=tenant_id, project_id=project_id))
        if len(created) >= MAX_REFLECT_PROPOSALS:
            return tuple(created)
        now = self._now()
        with self._unit_of_work.transaction(self._capability) as repos:
            items = repos.items.list_current_for_scope(
                tenant_id=tenant_id, project_id=project_id, limit=MAX_REFLECT_MEMORIES
            )
            feedback_rows = repos.feedback.list_for_scope(
                tenant_id=tenant_id, project_id=project_id, limit=MAX_FEEDBACK_SCAN
            )
            grouped = group_feedback(feedback_rows)
            existing_keys = existing_reflect_keys(
                repos.proposals.list_for_scope(
                    tenant_id=tenant_id, project_id=project_id, status=None
                )
            )
            for item in items:
                if len(created) >= MAX_REFLECT_PROPOSALS:
                    break
                if (
                    item.state is not MemoryState.ACTIVE
                    or item.valid_to is not None
                    or item.current_version_id is None
                ):
                    continue
                item_rows = grouped.get(item.id, [])
                confidence = confidence_proposal(item, item_rows, now)
                if confidence is not None:
                    confidence_operation, summary = confidence
                    key = reflect_operation_key(confidence_operation)
                    if key is not None and key not in existing_keys:
                        created.append(
                            self._store_proposal(
                                repos,
                                tenant_id=tenant_id,
                                project_id=project_id,
                                origin=ProposalOrigin.REFLECT,
                                summary=summary,
                                actor=REFLECT_ACTOR,
                                operations=(confidence_operation,),
                            )
                        )
                        existing_keys.add(key)
                    continue
                unused = unused_proposal(item, item_rows, now)
                if unused is None:
                    continue
                unused_operation, unused_summary = unused
                unused_key = reflect_operation_key(unused_operation)
                if unused_key is None or unused_key in existing_keys:
                    continue
                created.append(
                    self._store_proposal(
                        repos,
                        tenant_id=tenant_id,
                        project_id=project_id,
                        origin=ProposalOrigin.REFLECT,
                        summary=unused_summary,
                        actor=REFLECT_ACTOR,
                        operations=(unused_operation,),
                    )
                )
                existing_keys.add(unused_key)
        return tuple(created)

    @staticmethod
    def _relation_since(candidate: RelationCandidate, now: datetime) -> datetime:
        older_from = candidate.older.valid_from
        if older_from is None or as_utc(now) > as_utc(older_from):
            return as_utc(now)
        return as_utc(older_from) + timedelta(microseconds=1)

    def _resolve_tier2_config(
        self,
        repos: MemoryRepositories,
        *,
        tenant_id: str,
        project_id: str,
    ) -> Tier2ProjectConfig:
        if self._tier2_override is not None:
            return Tier2ProjectConfig(
                tenant_id=tenant_id,
                project_id=project_id,
                enabled=self._tier2_override.enabled_for(tenant_id, project_id),
                veto_window=self._tier2_override.veto_window_for(tenant_id, project_id),
            )
        stored = repos.tier2_config.get(tenant_id=tenant_id, project_id=project_id)
        if stored is not None:
            return stored
        return Tier2ProjectConfig(tenant_id=tenant_id, project_id=project_id)

    def _tier2_enabled_for(self, tenant_id: str, project_id: str) -> bool:
        if self._tier2_override is not None:
            return self._tier2_override.enabled_for(tenant_id, project_id)
        with self._unit_of_work.transaction(self._capability) as repos:
            stored = repos.tier2_config.get(tenant_id=tenant_id, project_id=project_id)
        return stored.enabled if stored is not None else False

    def get_tier2_config(self, *, tenant_id: str, project_id: str) -> Tier2ProjectConfig:
        """Return the persisted per-project config, defaulting to disabled."""
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            raise ProposalValidationError("tenant_id is required")
        if not isinstance(project_id, str) or not project_id.strip():
            raise ProposalValidationError("project_id is required")
        with self._unit_of_work.transaction(self._capability) as repos:
            stored = repos.tier2_config.get(tenant_id=tenant_id, project_id=project_id)
        if stored is not None:
            return stored
        return Tier2ProjectConfig(tenant_id=tenant_id, project_id=project_id)

    def set_tier2_config(
        self,
        *,
        tenant_id: str,
        project_id: str,
        enabled: bool,
        veto_window: timedelta,
        actor: str,
    ) -> Tier2ProjectConfig:
        """Persist one project's Tier 2 config and audit every real change."""
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            raise ProposalValidationError("tenant_id is required")
        if not isinstance(project_id, str) or not project_id.strip():
            raise ProposalValidationError("project_id is required")
        normalized_actor = actor.strip() if isinstance(actor, str) else ""
        if not normalized_actor:
            raise ProposalValidationError("actor is required")
        try:
            requested = Tier2ProjectConfig(
                tenant_id=tenant_id,
                project_id=project_id,
                enabled=enabled,
                veto_window=veto_window,
            )
        except (TypeError, ValueError) as exc:
            raise ProposalValidationError(str(exc)) from exc
        now = self._now()
        with self._unit_of_work.transaction(self._capability) as repos:
            existing = repos.tier2_config.get(tenant_id=tenant_id, project_id=project_id)
            current_enabled = existing.enabled if existing is not None else False
            current_window = existing.veto_window if existing is not None else DEFAULT_VETO_WINDOW
            if existing is not None and (
                current_enabled == requested.enabled and current_window == requested.veto_window
            ):
                return existing
            if (
                existing is None
                and not requested.enabled
                and requested.veto_window == DEFAULT_VETO_WINDOW
            ):
                return requested
            saved = Tier2ProjectConfig(
                tenant_id=tenant_id,
                project_id=project_id,
                enabled=requested.enabled,
                veto_window=requested.veto_window,
                updated_at=now,
                updated_by=normalized_actor,
            )
            repos.tier2_config.upsert(saved)
            repos.audit.append(
                AuditEvent.parse(
                    {
                        "tenant_id": tenant_id,
                        "project_id": project_id,
                        "actor": normalized_actor,
                        "action": TIER2_CONFIG_AUDIT_ACTION,
                        "subject_type": "memory_tier2_config",
                        "subject_id": f"{tenant_id}:{project_id}",
                        "payload": {
                            "project_id": project_id,
                            "enabled": saved.enabled,
                            "veto_window_seconds": int(saved.veto_window.total_seconds()),
                            "previous_enabled": current_enabled,
                            "previous_veto_window_seconds": int(current_window.total_seconds()),
                        },
                        "created_at": now,
                    }
                )
            )
            return saved

    def _classify_proposal_tier(
        self,
        repos: MemoryRepositories,
        *,
        operations: Sequence[ProposalOperation],
        items: dict[str, MemoryItem],
    ) -> ProposalTier:
        try:
            if any(item.kind in MULTI_ORIGIN_KINDS for item in items.values()):
                return ProposalTier.TIER_3
            memories = [
                TierMemory(
                    memory_id=item.id,
                    kind=item.kind,
                    source_trust=item.source_trust,
                )
                for item in items.values()
            ]
            evidence: list[TierEvidence] = []
            for memory_id in items:
                rows = repos.evidence.list_for_memory(memory_id)
                if not rows:
                    continue
                sources = repos.sources.list_for_memory(memory_id)
                sessions = {source.id: source.session_id for source in sources}
                evidence.extend(
                    TierEvidence(
                        memory_id=row.memory_id,
                        source_trust=row.source_trust,
                        origin=(sessions.get(row.source_id) if row.source_id is not None else None),
                    )
                    for row in rows
                )
            return classify_proposal_tier(
                tuple(operations),
                evidence=evidence,
                memories=memories,
            )
        except Exception as exc:
            logger.warning(
                "proposal.tier_classification_failed",
                error_type=type(exc).__name__,
            )
            return ProposalTier.TIER_3

    def _try_auto_apply_tier2(self, proposal: MemoryProposal) -> MemoryProposal | None:
        try:
            result = self.auto_apply_tier2_proposal(
                proposal.id,
                tenant_id=proposal.tenant_id,
                project_id=proposal.project_id,
            )
        except Exception as exc:
            logger.warning(
                "proposal.tier2_auto_apply_failed",
                proposal_id=proposal.id,
                tenant_id=proposal.tenant_id,
                project_id=proposal.project_id,
                error_type=type(exc).__name__,
            )
            return None
        return result.proposal

    def auto_apply_tier2_proposal(
        self,
        proposal_id: str,
        *,
        tenant_id: str,
        project_id: str,
    ) -> ProposalDecisionResult:
        """Apply one Tier 2 proposal as the system actor (internal service call only).

        The per-project switch, Tier 2 class and tenant/project scope are
        re-checked here. Any failure rolls the whole transaction back and leaves
        the proposal PENDING for a human.
        """
        new_versions: list[MemoryVersion] = []
        result: ProposalDecisionResult | None = None
        with self._unit_of_work.transaction(self._capability) as repos:
            if not self._resolve_tier2_config(
                repos, tenant_id=tenant_id, project_id=project_id
            ).enabled:
                raise ProposalConflictError("tier 2 auto-apply is disabled for this project")
            proposal = self._require_proposal(repos, proposal_id, tenant_id, project_id)
            if proposal.tier is not ProposalTier.TIER_2:
                raise ProposalConflictError("proposal is not eligible for tier 2 auto-apply")
            idempotency_key = tier2_auto_apply_key(tenant_id, project_id, proposal.id)
            existing = repos.proposal_decisions.get_by_key(
                tenant_id=tenant_id,
                project_id=project_id,
                idempotency_key=idempotency_key,
            )
            if existing is not None:
                if existing.proposal_id != proposal.id or existing.action != "apply":
                    raise ProposalConflictError(
                        "idempotency key already used for a different request"
                    )
                if existing.status is ProposalStatus.STALE:
                    raise ProposalStaleError(existing.stale_memory_id or "unknown")
                return result_from_json(existing.result_json)
            if proposal.status is not ProposalStatus.PENDING:
                if proposal.status is ProposalStatus.STALE:
                    raise ProposalConflictError("proposal is stale")
                raise ProposalConflictError(f"proposal already {proposal.status.value.lower()}")
            stale_memory_id = self._find_stale_memory(repos, proposal)
            if stale_memory_id is not None:
                raise ProposalStaleError(stale_memory_id)
            current_items: dict[str, MemoryItem] = {}
            for operation in proposal.operations:
                for memory_id, _version_id in referenced_memory_versions(operation):
                    if memory_id not in current_items:
                        current_items[memory_id] = self._proposal_item(repos, memory_id, proposal)
            if (
                self._classify_proposal_tier(
                    repos,
                    operations=proposal.operations,
                    items=current_items,
                )
                is not ProposalTier.TIER_2
            ):
                raise ProposalConflictError("proposal no longer classifies as tier 2")
            decided_at = self._now()
            self._write_tier2_inverses(repos, proposal=proposal, created_at=decided_at)
            changed = self._apply_proposal_operations(
                repos,
                proposal=proposal,
                actor=TIER2_SYSTEM_ACTOR,
                new_versions=new_versions,
            )
            updated = proposal.model_copy(
                update={
                    "status": ProposalAutomationStatus.AUTO_APPLIED,
                    "decided_at": decided_at,
                    "decided_by": TIER2_SYSTEM_ACTOR,
                }
            )
            repos.proposals.update(updated)
            result = ProposalDecisionResult(
                proposal=updated,
                changed_memory_ids=tuple(changed),
            )
            # The decisions table still constrains status to APPLIED/REJECTED/STALE;
            # the proposal's AUTO_APPLIED outcome is carried in result_json.
            repos.proposal_decisions.add(
                ProposalDecisionRecord(
                    tenant_id=tenant_id,
                    project_id=project_id,
                    proposal_id=proposal.id,
                    action="apply",
                    idempotency_key=idempotency_key,
                    status=ProposalStatus.APPLIED,
                    actor=TIER2_SYSTEM_ACTOR,
                    result_json=result_to_json(result),
                    created_at=decided_at,
                )
            )
            repos.audit.append(
                AuditEvent.parse(
                    {
                        "tenant_id": tenant_id,
                        "project_id": project_id,
                        "actor": TIER2_SYSTEM_ACTOR,
                        "action": PROPOSAL_AUTO_APPLIED_AUDIT_ACTION,
                        "subject_type": "memory_proposal",
                        "subject_id": proposal.id,
                        "payload": {
                            "proposal_id": proposal.id,
                            "operations": operation_names(proposal.operations),
                            "changed_memory_ids": changed,
                            "tier": ProposalTier.TIER_2.value,
                        },
                        "created_at": decided_at,
                    }
                )
            )
        if result is not None:
            for version in new_versions:
                self._index_version_best_effort(version)
            return result
        raise ProposalConflictError("proposal decision produced no result")

    def _write_tier2_inverses(
        self,
        repos: MemoryRepositories,
        *,
        proposal: MemoryProposal,
        created_at: datetime,
    ) -> None:
        """Write one before-snapshot per operation before any memory change."""
        for index, operation in enumerate(proposal.operations):
            if not isinstance(operation, ReinforceOperation):
                raise ProposalValidationError(
                    "tier 2 auto-apply only supports reinforce operations"
                )
            item = self._proposal_item(repos, operation.memory_id, proposal)
            evidence_rows = repos.evidence.list_for_memory(item.id)
            evidence_ids = sorted(row.id for row in evidence_rows)
            evidence_trust = {row.id: row.source_trust.value for row in evidence_rows}
            before_snapshot: dict[str, object] = {
                "memory_id": item.id,
                "state": item.state.value,
                "confidence": item.confidence.value,
                "kind": item.kind.value,
                "valid_from": (
                    None if item.valid_from is None else canonical_utc_text(item.valid_from)
                ),
                "valid_to": (None if item.valid_to is None else canonical_utc_text(item.valid_to)),
                "superseded_by": item.superseded_by,
                "source_trust": item.source_trust.value,
                "current_version_id": item.current_version_id,
                "evidence_ids": evidence_ids,
                "evidence_trust": evidence_trust,
            }
            repos.proposal_inverses.add(
                ProposalInverse(
                    tenant_id=proposal.tenant_id,
                    project_id=proposal.project_id,
                    proposal_id=proposal.id,
                    operation_index=index,
                    operation_name=operation.op,
                    memory_id=item.id,
                    before_snapshot=before_snapshot,
                    created_at=created_at,
                )
            )

    def undo_tier2_proposal(
        self,
        proposal_id: str,
        *,
        tenant_id: str,
        project_id: str,
        actor: str,
        reason: str | None = None,
        idempotency_key: str | None = None,
    ) -> ProposalDecisionResult:
        """Revert an AUTO_APPLIED proposal inside its veto window as a human actor."""
        normalized_actor = actor.strip() if isinstance(actor, str) else ""
        if not normalized_actor:
            raise ProposalValidationError("undo requires a human actor")
        if normalized_actor == TIER2_SYSTEM_ACTOR or normalized_actor.startswith("system:"):
            raise ProposalValidationError("the system actor cannot undo a tier 2 proposal")
        normalized_reason = reason.strip() if isinstance(reason, str) else None
        if reason is not None and not normalized_reason:
            raise ProposalValidationError("undo reason must not be blank")
        requested_key: str | None = None
        if idempotency_key is not None:
            requested_key = idempotency_key.strip() if isinstance(idempotency_key, str) else ""
            if not requested_key:
                raise ProposalValidationError("undo requires an idempotency key")
        now = self._now()
        with self._unit_of_work.transaction(self._capability) as repos:
            proposal = self._require_proposal(repos, proposal_id, tenant_id, project_id)
            undo_key = (
                requested_key
                if requested_key is not None
                else tier2_undo_key(tenant_id, project_id, proposal.id)
            )
            existing = repos.proposal_decisions.get_by_key(
                tenant_id=tenant_id,
                project_id=project_id,
                idempotency_key=undo_key,
            )
            if existing is not None:
                if existing.proposal_id != proposal.id or existing.action != "reject":
                    raise ProposalConflictError(
                        "idempotency key already used for a different request"
                    )
                replay = result_from_json(existing.result_json)
                if replay.proposal.status is not ProposalAutomationStatus.REVERTED:
                    raise ProposalConflictError(
                        "idempotency key already used for a different request"
                    )
                return replay
            if proposal.status is not ProposalAutomationStatus.AUTO_APPLIED:
                if proposal.status is ProposalStatus.STALE:
                    raise ProposalConflictError("proposal is stale")
                raise ProposalConflictError(
                    f"proposal is not AUTO_APPLIED: {proposal.status.value.lower()}"
                )
            if proposal.decided_at is None:
                raise ProposalConflictError("proposal has no auto-apply time")
            applied_at = as_utc(proposal.decided_at)
            window = self._resolve_tier2_config(
                repos, tenant_id=tenant_id, project_id=project_id
            ).veto_window
            if now >= applied_at + window:
                raise ProposalConflictError("veto window for tier 2 undo has expired")
            stale_memory_id = self._find_stale_memory(repos, proposal)
            if stale_memory_id is not None:
                raise ProposalStaleError(stale_memory_id)
            inverse_rows = repos.proposal_inverses.list_for_proposal(
                tenant_id=tenant_id,
                project_id=project_id,
                proposal_id=proposal.id,
            )
            self._validate_tier2_inverses(proposal, inverse_rows)
            applied_by = proposal.decided_by
            reverted_memory_ids = self._revert_tier2_inverses(
                repos,
                proposal=proposal,
                inverse_rows=inverse_rows,
            )
            # Keep the original auto-apply time and actor on the proposal row:
            # they remain the veto-window anchor and the auto-apply audit trail.
            # The human undo actor and time live on the decision row and audit.
            updated = proposal.model_copy(update={"status": ProposalAutomationStatus.REVERTED})
            repos.proposals.update(updated)
            result = ProposalDecisionResult(
                proposal=updated,
                changed_memory_ids=tuple(reverted_memory_ids),
            )
            repos.proposal_decisions.add(
                ProposalDecisionRecord(
                    tenant_id=tenant_id,
                    project_id=project_id,
                    proposal_id=proposal.id,
                    action="reject",
                    idempotency_key=undo_key,
                    status=ProposalStatus.REJECTED,
                    actor=normalized_actor,
                    reason=normalized_reason,
                    result_json=result_to_json(result),
                    created_at=now,
                )
            )
            repos.audit.append(
                AuditEvent.parse(
                    {
                        "tenant_id": tenant_id,
                        "project_id": project_id,
                        "actor": normalized_actor,
                        "action": PROPOSAL_REVERTED_AUDIT_ACTION,
                        "subject_type": "memory_proposal",
                        "subject_id": proposal.id,
                        "payload": {
                            "proposal_id": proposal.id,
                            "operations": operation_names(proposal.operations),
                            "reverted_memory_ids": reverted_memory_ids,
                            "tier": ProposalTier.TIER_2.value,
                            "applied_at": canonical_utc_text(applied_at),
                            "applied_by": applied_by,
                            **(
                                {"reason": normalized_reason}
                                if normalized_reason is not None
                                else {}
                            ),
                        },
                        "created_at": now,
                    }
                )
            )
            return result

    def _validate_tier2_inverses(
        self,
        proposal: MemoryProposal,
        inverse_rows: Sequence[ProposalInverse],
    ) -> None:
        if not inverse_rows or len(inverse_rows) != len(proposal.operations):
            raise ProposalConflictError("proposal inverse rows are missing")
        for index, (row, operation) in enumerate(
            zip(inverse_rows, proposal.operations, strict=True)
        ):
            if not isinstance(operation, ReinforceOperation):
                raise ProposalValidationError("tier 2 undo only supports reinforce operations")
            if (
                row.operation_index != index
                or row.operation_name != operation.op
                or row.memory_id != operation.memory_id
                or row.tenant_id != proposal.tenant_id
                or row.project_id != proposal.project_id
            ):
                raise ProposalConflictError("proposal inverse rows are invalid")

    def _revert_tier2_inverses(
        self,
        repos: MemoryRepositories,
        *,
        proposal: MemoryProposal,
        inverse_rows: Sequence[ProposalInverse],
    ) -> list[str]:
        expected_additions: dict[str, list[tuple[str, str]]] = {}
        for operation in proposal.operations:
            if not isinstance(operation, ReinforceOperation):
                raise ProposalValidationError("tier 2 undo only supports reinforce operations")
            if operation.evidence_ref is not None:
                expected_additions.setdefault(operation.memory_id, []).append(
                    (operation.evidence_ref, operation.evidence_type)
                )
        snapshots: dict[str, dict[str, object]] = {}
        for row in inverse_rows:
            if row.memory_id is None:
                raise ProposalConflictError("proposal inverse rows are missing memory scope")
            snapshots.setdefault(row.memory_id, row.before_snapshot)
        reverted: list[str] = []
        for memory_id, snapshot in snapshots.items():
            item = repos.items.get(memory_id)
            if (
                item is None
                or item.tenant_id != proposal.tenant_id
                or item.project_id != proposal.project_id
            ):
                raise ProposalStaleError(memory_id)
            current_rows = repos.evidence.list_for_memory(memory_id)
            before_ids, before_trust = self._validate_before_snapshot(item, snapshot, current_rows)
            unexpected = [row for row in current_rows if row.id not in before_ids]
            expected = sorted(expected_additions.get(memory_id, []))
            inherited_trust = minimum_source_trust(before_trust.values())
            actual = sorted(
                (row.reference, row.evidence_type, row.source_trust.value)
                for row in unexpected
                if row.source_id is None
            )
            expected_trusted = sorted(
                (reference, evidence_type, inherited_trust.value)
                for reference, evidence_type in expected
            )
            if len(actual) != len(unexpected) or actual != expected_trusted:
                raise ProposalStaleError(memory_id)
            if unexpected:
                repos.evidence.delete_for_ids([row.id for row in unexpected])
            reverted.append(memory_id)
        return reverted

    def _validate_before_snapshot(
        self,
        item: MemoryItem,
        snapshot: dict[str, object],
        current_rows: Sequence[MemoryEvidence],
    ) -> tuple[set[str], dict[str, SourceTrust]]:
        required = {
            "memory_id",
            "state",
            "confidence",
            "kind",
            "valid_from",
            "valid_to",
            "superseded_by",
            "source_trust",
            "current_version_id",
            "evidence_ids",
        }
        if not required.issubset(snapshot):
            raise ProposalConflictError("proposal inverse snapshot is invalid")
        raw_evidence_ids = snapshot["evidence_ids"]
        if not isinstance(raw_evidence_ids, list) or not all(
            isinstance(value, str) for value in raw_evidence_ids
        ):
            raise ProposalConflictError("proposal inverse snapshot is invalid")
        legacy_snapshot = "evidence_trust" not in snapshot
        raw_evidence_trust = snapshot.get("evidence_trust", {})
        if not isinstance(raw_evidence_trust, dict) or not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in raw_evidence_trust.items()
        ):
            raise ProposalConflictError("proposal inverse snapshot is invalid")
        evidence_ids = {str(value) for value in raw_evidence_ids}
        if not legacy_snapshot and set(raw_evidence_trust) != evidence_ids:
            raise ProposalConflictError("proposal inverse snapshot is invalid")
        before_trust: dict[str, SourceTrust] = {}
        for evidence_id in () if legacy_snapshot else raw_evidence_ids:
            try:
                before_trust[str(evidence_id)] = SourceTrust(
                    str(raw_evidence_trust[str(evidence_id)])
                )
            except ValueError as exc:
                raise ProposalConflictError("proposal inverse snapshot is invalid") from exc
        current_by_id = {row.id: row for row in current_rows}
        for evidence_id in evidence_ids:
            row = current_by_id.get(evidence_id)
            if (
                row is None
                or row.tenant_id != item.tenant_id
                or row.project_id != item.project_id
                or (not legacy_snapshot and row.source_trust is not before_trust[evidence_id])
            ):
                raise ProposalStaleError(item.id)
        if legacy_snapshot:
            before_trust = {
                evidence_id: current_by_id[evidence_id].source_trust for evidence_id in evidence_ids
            }
        expected_valid_from = (
            None if item.valid_from is None else canonical_utc_text(item.valid_from)
        )
        expected_valid_to = None if item.valid_to is None else canonical_utc_text(item.valid_to)
        expected = {
            "memory_id": item.id,
            "state": item.state.value,
            "confidence": item.confidence.value,
            "kind": item.kind.value,
            "valid_from": expected_valid_from,
            "valid_to": expected_valid_to,
            "superseded_by": item.superseded_by,
            "source_trust": item.source_trust.value,
            "current_version_id": item.current_version_id,
        }
        for key, expected_value in expected.items():
            value = snapshot[key]
            if value is not None and not isinstance(value, str):
                raise ProposalConflictError("proposal inverse snapshot is invalid")
            if value != expected_value:
                raise ProposalStaleError(item.id)
        return evidence_ids, before_trust

    def list_tier2_digest(
        self,
        *,
        tenant_id: str,
        project_id: str,
        limit: int = DEFAULT_TIER2_DIGEST_LIMIT,
    ) -> Tier2Digest:
        """List auto-applied Tier 2 proposals still inside or recently past the window."""
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            raise ProposalValidationError("tenant_id is required")
        if not isinstance(project_id, str) or not project_id.strip():
            raise ProposalValidationError("project_id is required")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or limit < 1
            or limit > MAX_TIER2_DIGEST_LIMIT
        ):
            raise ProposalValidationError(f"limit must be between 1 and {MAX_TIER2_DIGEST_LIMIT}")
        now = self._now()
        entries: list[Tier2DigestEntry] = []
        with self._unit_of_work.transaction(self._capability) as repos:
            window = self._resolve_tier2_config(
                repos, tenant_id=tenant_id, project_id=project_id
            ).veto_window
            not_before = now - window - TIER2_DIGEST_RECENT_PAST
            proposals = repos.proposals.list_auto_applied_for_scope(
                tenant_id=tenant_id,
                project_id=project_id,
                not_before=not_before,
                limit=limit,
            )
            for proposal in proposals:
                if proposal.decided_at is None:
                    continue
                applied_at = as_utc(proposal.decided_at)
                window_end = applied_at + window
                redacted = redact_proposal_free_text(proposal)
                entries.append(
                    Tier2DigestEntry(
                        proposal_id=proposal.id,
                        summary=redacted.summary,
                        operations=redacted.operations,
                        evidence_trust=self._digest_evidence_trust(repos, proposal),
                        applied_at=applied_at,
                        window_end=window_end,
                        undo_available=now < window_end,
                    )
                )
        return Tier2Digest(
            tenant_id=tenant_id,
            project_id=project_id,
            generated_at=now,
            limit=limit,
            entries=tuple(entries),
        )

    def _digest_evidence_trust(
        self,
        repos: MemoryRepositories,
        proposal: MemoryProposal,
    ) -> tuple[SourceTrust, ...]:
        trusts: set[SourceTrust] = set()
        seen: set[str] = set()
        for operation in proposal.operations:
            for memory_id, _version_id in referenced_memory_versions(operation):
                if memory_id in seen:
                    continue
                seen.add(memory_id)
                item = repos.items.get(memory_id)
                if (
                    item is None
                    or item.tenant_id != proposal.tenant_id
                    or item.project_id != proposal.project_id
                ):
                    continue
                for row in repos.evidence.list_for_memory(memory_id):
                    if row.tenant_id != proposal.tenant_id or row.project_id != proposal.project_id:
                        continue
                    trusts.add(row.source_trust)
        return tuple(sorted(trusts, key=lambda trust: trust.value))

    def list_proposals(
        self,
        *,
        tenant_id: str,
        project_id: str | None,
        status: ProposalStatus | None,
    ) -> list[MemoryProposal]:
        """Return proposals in the requested tenant/project scope."""
        with self._unit_of_work.transaction(self._capability) as repos:
            return repos.proposals.list_for_scope(
                tenant_id=tenant_id,
                project_id=project_id,
                status=status,
            )

    def get_proposal(
        self,
        proposal_id: str,
        *,
        tenant_id: str,
        project_id: str | None,
    ) -> MemoryProposal:
        """Return one proposal or raise when it is outside the scope."""
        with self._unit_of_work.transaction(self._capability) as repos:
            return self._require_proposal(repos, proposal_id, tenant_id, project_id)

    def _require_proposal(
        self,
        repos: MemoryRepositories,
        proposal_id: str,
        tenant_id: str,
        project_id: str | None,
    ) -> MemoryProposal:
        proposal = repos.proposals.get(proposal_id)
        if (
            proposal is None
            or proposal.tenant_id != tenant_id
            or (project_id is not None and proposal.project_id != project_id)
        ):
            raise ProposalNotFoundError("proposal not found")
        return proposal

    def apply_proposal(
        self,
        proposal_id: str,
        *,
        tenant_id: str,
        project_id: str,
        actor: str,
        idempotency_key: str,
        expected_operations_digest: str | None = None,
    ) -> ProposalDecisionResult:
        """Apply every operation in one transaction after re-reading base memories.

        When the caller supplies the digest it showed for confirmation, the
        proposal operations must still hash to it; otherwise nothing changes and
        the apply is refused (S6).
        """
        new_versions: list[MemoryVersion] = []
        stale_memory_id: str | None = None
        result: ProposalDecisionResult | None = None
        with self._unit_of_work.transaction(self._capability) as repos:
            proposal = self._require_proposal(repos, proposal_id, tenant_id, project_id)
            existing = repos.proposal_decisions.get_by_key(
                tenant_id=tenant_id,
                project_id=project_id,
                idempotency_key=idempotency_key,
            )
            if existing is not None:
                if existing.proposal_id != proposal.id or existing.action != "apply":
                    raise ProposalConflictError(
                        "idempotency key already used for a different request"
                    )
                if existing.status is ProposalStatus.STALE:
                    raise ProposalStaleError(existing.stale_memory_id or "unknown")
                return result_from_json(existing.result_json)
            if proposal.status is not ProposalStatus.PENDING:
                if proposal.status is ProposalStatus.STALE:
                    raise ProposalConflictError("proposal is stale")
                raise ProposalConflictError(f"proposal already {proposal.status.value.lower()}")
            if (
                expected_operations_digest is not None
                and proposal.operations_digest != expected_operations_digest
            ):
                raise ProposalConflictError("proposal changed since the digest was shown")
            stale_memory_id = self._find_stale_memory(repos, proposal)
            if stale_memory_id is not None:
                decided_at = datetime.now(UTC)
                updated = proposal.model_copy(
                    update={
                        "status": ProposalStatus.STALE,
                        "decided_at": decided_at,
                        "decided_by": actor,
                    }
                )
                repos.proposals.update(updated)
                stale_result = ProposalDecisionResult(
                    proposal=updated,
                    stale_memory_id=stale_memory_id,
                )
                repos.proposal_decisions.add(
                    ProposalDecisionRecord(
                        tenant_id=tenant_id,
                        project_id=project_id,
                        proposal_id=proposal.id,
                        action="apply",
                        idempotency_key=idempotency_key,
                        status=ProposalStatus.STALE,
                        actor=actor,
                        stale_memory_id=stale_memory_id,
                        result_json=result_to_json(stale_result),
                        created_at=decided_at,
                    )
                )
                repos.audit.append(
                    AuditEvent.parse(
                        {
                            "tenant_id": tenant_id,
                            "project_id": project_id,
                            "actor": actor,
                            "action": PROPOSAL_STALE_AUDIT_ACTION,
                            "subject_type": "memory_proposal",
                            "subject_id": proposal.id,
                            "payload": {
                                "proposal_id": proposal.id,
                                "operations": operation_names(proposal.operations),
                                "stale_memory_id": stale_memory_id,
                            },
                            "created_at": decided_at,
                        }
                    )
                )
            else:
                changed = self._apply_proposal_operations(
                    repos,
                    proposal=proposal,
                    actor=actor,
                    new_versions=new_versions,
                )
                decided_at = datetime.now(UTC)
                updated = proposal.model_copy(
                    update={
                        "status": ProposalStatus.APPLIED,
                        "decided_at": decided_at,
                        "decided_by": actor,
                    }
                )
                repos.proposals.update(updated)
                result = ProposalDecisionResult(
                    proposal=updated,
                    changed_memory_ids=tuple(changed),
                )
                repos.proposal_decisions.add(
                    ProposalDecisionRecord(
                        tenant_id=tenant_id,
                        project_id=project_id,
                        proposal_id=proposal.id,
                        action="apply",
                        idempotency_key=idempotency_key,
                        status=ProposalStatus.APPLIED,
                        actor=actor,
                        result_json=result_to_json(result),
                        created_at=decided_at,
                    )
                )
                repos.audit.append(
                    AuditEvent.parse(
                        {
                            "tenant_id": tenant_id,
                            "project_id": project_id,
                            "actor": actor,
                            "action": PROPOSAL_APPLIED_AUDIT_ACTION,
                            "subject_type": "memory_proposal",
                            "subject_id": proposal.id,
                            "payload": {
                                "proposal_id": proposal.id,
                                "operations": operation_names(proposal.operations),
                                "changed_memory_ids": changed,
                            },
                            "created_at": decided_at,
                        }
                    )
                )
        if stale_memory_id is not None:
            raise ProposalStaleError(stale_memory_id)
        if result is not None:
            for version in new_versions:
                self._index_version_best_effort(version)
            return result
        raise ProposalConflictError("proposal decision produced no result")

    def reject_proposal(
        self,
        proposal_id: str,
        *,
        tenant_id: str,
        project_id: str,
        actor: str,
        idempotency_key: str,
        reason: str | None = None,
    ) -> ProposalDecisionResult:
        """Reject a pending proposal without applying any operation."""
        with self._unit_of_work.transaction(self._capability) as repos:
            proposal = self._require_proposal(repos, proposal_id, tenant_id, project_id)
            existing = repos.proposal_decisions.get_by_key(
                tenant_id=tenant_id,
                project_id=project_id,
                idempotency_key=idempotency_key,
            )
            if existing is not None:
                if existing.proposal_id != proposal.id or existing.action != "reject":
                    raise ProposalConflictError(
                        "idempotency key already used for a different request"
                    )
                if existing.status is ProposalStatus.STALE:
                    raise ProposalStaleError(existing.stale_memory_id or "unknown")
                return result_from_json(existing.result_json)
            if proposal.status is not ProposalStatus.PENDING:
                if proposal.status is ProposalStatus.STALE:
                    raise ProposalConflictError("proposal is stale")
                raise ProposalConflictError(f"proposal already {proposal.status.value.lower()}")
            decided_at = datetime.now(UTC)
            updated = proposal.model_copy(
                update={
                    "status": ProposalStatus.REJECTED,
                    "decided_at": decided_at,
                    "decided_by": actor,
                }
            )
            repos.proposals.update(updated)
            result = ProposalDecisionResult(proposal=updated)
            repos.proposal_decisions.add(
                ProposalDecisionRecord(
                    tenant_id=tenant_id,
                    project_id=project_id,
                    proposal_id=proposal.id,
                    action="reject",
                    idempotency_key=idempotency_key,
                    status=ProposalStatus.REJECTED,
                    actor=actor,
                    reason=reason,
                    result_json=result_to_json(result),
                    created_at=decided_at,
                )
            )
            payload: dict[str, object] = {
                "proposal_id": proposal.id,
                "operations": operation_names(proposal.operations),
            }
            if reason is not None:
                payload["reason"] = reason
            repos.audit.append(
                AuditEvent.parse(
                    {
                        "tenant_id": tenant_id,
                        "project_id": project_id,
                        "actor": actor,
                        "action": PROPOSAL_REJECTED_AUDIT_ACTION,
                        "subject_type": "memory_proposal",
                        "subject_id": proposal.id,
                        "payload": payload,
                        "created_at": decided_at,
                    }
                )
            )
            return result

    def _find_stale_memory(self, repos: MemoryRepositories, proposal: MemoryProposal) -> str | None:
        for memory_id, version_id in proposal.base_versions.items():
            item = repos.items.get(memory_id)
            if (
                item is None
                or item.tenant_id != proposal.tenant_id
                or item.project_id != proposal.project_id
                or item.current_version_id != version_id
            ):
                return memory_id
            expected = proposal.base_states.get(memory_id)
            if expected is not None and memory_snapshot(item) != expected:
                return memory_id
        for operation in proposal.operations:
            for memory_id, version_id in referenced_memory_versions(operation):
                if proposal.base_versions.get(memory_id) == version_id:
                    continue
                item = repos.items.get(memory_id)
                if item is None or item.current_version_id != version_id:
                    return memory_id
        return None

    def _proposal_item(
        self,
        repos: MemoryRepositories,
        memory_id: str,
        proposal: MemoryProposal,
    ) -> MemoryItem:
        item = repos.items.get(memory_id)
        if (
            item is None
            or item.tenant_id != proposal.tenant_id
            or item.project_id != proposal.project_id
        ):
            raise ProposalNotFoundError(f"referenced memory {memory_id!r} not found")
        return item

    def _apply_proposal_operations(
        self,
        repos: MemoryRepositories,
        *,
        proposal: MemoryProposal,
        actor: str,
        new_versions: list[MemoryVersion],
    ) -> list[str]:
        changed: list[str] = []
        for index, operation in enumerate(proposal.operations):
            for memory_id in self._apply_proposal_operation(
                repos,
                proposal=proposal,
                operation=operation,
                index=index,
                actor=actor,
                new_versions=new_versions,
            ):
                if memory_id not in changed:
                    changed.append(memory_id)
        return changed

    def _apply_proposal_operation(
        self,
        repos: MemoryRepositories,
        *,
        proposal: MemoryProposal,
        operation: ProposalOperation,
        index: int,
        actor: str,
        new_versions: list[MemoryVersion],
    ) -> list[str]:
        if isinstance(operation, CreateOperation):
            observed_at = (
                operation.timestamp if operation.timestamp is not None else datetime.now(UTC)
            )
            request = build_ingest_request(
                operation,
                proposal=proposal,
                index=index,
                observed_at=observed_at,
            )
            created_result, version = self._create_candidate(repos, request)
            new_versions.append(version)
            if operation.anchor_path is not None and operation.anchor_file_sha256 is not None:
                repos.anchors.upsert(
                    MemoryAnchor(
                        memory_id=created_result.memory_id,
                        tenant_id=proposal.tenant_id,
                        project_id=proposal.project_id,
                        relative_path=operation.anchor_path,
                        qualified_name=operation.anchor_qualified_name,
                        file_sha256=operation.anchor_file_sha256,
                        created_at=self._now(),
                    )
                )
            return [created_result.memory_id]
        if isinstance(operation, SupersedeOperation):
            if operation.replacement_memory_id is not None:
                return self._apply_supersede_replacement(
                    repos, proposal=proposal, operation=operation, actor=actor
                )
            observed_at = (
                operation.timestamp if operation.timestamp is not None else operation.since
            )
            item = self._proposal_item(repos, operation.memory_id, proposal)
            inherited_trust = self._inherited_evidence_trust(repos, item.id)
            request = build_ingest_request(
                operation,
                proposal=proposal,
                index=index,
                observed_at=observed_at,
                source_trust=inherited_trust,
            )
            supersede_result, version = self._apply_supersede(
                repos,
                item=item,
                new=request,
                since_utc=as_utc(operation.since),
                reason=operation.reason,
                actor=actor,
                idempotency_key=None,
            )
            new_versions.append(version)
            return [item.id, supersede_result.new_memory_id]
        if isinstance(operation, (PromoteOperation, DeprecateOperation)):
            item = self._proposal_item(repos, operation.memory_id, proposal)
            target = (
                MemoryState.ACTIVE
                if isinstance(operation, PromoteOperation)
                else MemoryState.DEPRECATED
            )
            updated = self._apply_transition(
                repos,
                item=item,
                target=target,
                operation=operation.op,
                actor=actor,
                session_id=None,
                harness=None,
                reason=operation.reason,
                evidence_ref=None,
                idempotency_key=None,
                created_at=datetime.now(UTC),
            )
            return [updated.id]
        if isinstance(operation, ReinforceOperation):
            return [self._apply_reinforce(repos, proposal, operation, actor)]
        if isinstance(operation, MergeOperation):
            return self._apply_merge(repos, proposal, operation, actor)
        raise ProposalValidationError(f"unsupported operation {operation!r}")

    def _inherited_evidence_trust(self, repos: MemoryRepositories, memory_id: str) -> SourceTrust:
        rows = repos.evidence.list_for_memory(memory_id)
        return minimum_source_trust(row.source_trust for row in rows)

    def _apply_reinforce(
        self,
        repos: MemoryRepositories,
        proposal: MemoryProposal,
        operation: ReinforceOperation,
        actor: str,
    ) -> str:
        item = self._proposal_item(repos, operation.memory_id, proposal)
        now = self._now()
        refs: list[str] = []
        payload: dict[str, object] = {"reason": operation.reason}
        effective_confidence = item.confidence
        if operation.confidence is not None and operation.confidence is not item.confidence:
            payload["confidence_from"] = item.confidence.value
            payload["confidence_to"] = operation.confidence.value
            updated_item = item.model_copy(
                update={"confidence": operation.confidence, "updated_at": now}
            )
            repos.items.update(updated_item)
            effective_confidence = operation.confidence
        if operation.evidence_ref is not None:
            inherited_trust = self._inherited_evidence_trust(repos, item.id)
            repos.evidence.add(
                MemoryEvidence(
                    tenant_id=item.tenant_id,
                    project_id=item.project_id,
                    memory_id=item.id,
                    source_id=None,
                    evidence_type=operation.evidence_type,
                    reference=operation.evidence_ref,
                    excerpt=operation.excerpt,
                    source_trust=inherited_trust,
                    created_at=now,
                )
            )
            refs.append(operation.evidence_ref)
        if operation.evidence_ref is not None:
            payload["evidence_ref"] = operation.evidence_ref
        repos.events.append(
            MemoryEvent(
                tenant_id=item.tenant_id,
                project_id=item.project_id,
                memory_id=item.id,
                event_type="MEMORY_REINFORCED",
                actor=actor,
                confidence=effective_confidence,
                evidence_refs=tuple(refs),
                payload=payload,
                created_at=now,
            )
        )
        return item.id

    def _apply_merge(
        self,
        repos: MemoryRepositories,
        proposal: MemoryProposal,
        operation: MergeOperation,
        actor: str,
    ) -> list[str]:
        target = self._proposal_item(repos, operation.memory_id, proposal)
        now = datetime.now(UTC)
        known_refs = {row.reference for row in repos.evidence.list_for_memory(target.id)}
        changed = [target.id]
        source_items: list[MemoryItem] = []
        for source in operation.sources:
            source_item = self._proposal_item(repos, source.memory_id, proposal)
            source_items.append(source_item)
            for evidence in repos.evidence.list_for_memory(source_item.id):
                if evidence.reference in known_refs:
                    continue
                repos.evidence.add(
                    MemoryEvidence(
                        tenant_id=target.tenant_id,
                        project_id=target.project_id,
                        memory_id=target.id,
                        source_id=None,
                        evidence_type=evidence.evidence_type,
                        reference=evidence.reference,
                        excerpt=evidence.excerpt,
                        source_trust=evidence.source_trust,
                        created_at=now,
                    )
                )
                known_refs.add(evidence.reference)
        repos.events.append(
            MemoryEvent(
                tenant_id=target.tenant_id,
                project_id=target.project_id,
                memory_id=target.id,
                event_type="MEMORY_REINFORCED",
                actor=actor,
                confidence=target.confidence,
                payload={
                    "reason": operation.reason,
                    "merged_sources": [item.id for item in source_items],
                },
                created_at=now,
            )
        )
        for source_item in source_items:
            updated = self._apply_transition(
                repos,
                item=source_item,
                target=MemoryState.DEPRECATED,
                operation="deprecate",
                actor=actor,
                session_id=None,
                harness=None,
                reason=operation.reason,
                evidence_ref=None,
                idempotency_key=None,
                created_at=now,
            )
            changed.append(updated.id)
        return changed
