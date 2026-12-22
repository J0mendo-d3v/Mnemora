"""Curator service: the only writer of memory content and state (spec 7.3, D5)."""

from datetime import UTC, datetime
from uuid import uuid4

import structlog

from mnemora.audit.models import AuditEvent
from mnemora.memory.authorization import issue_memory_write_capability
from mnemora.memory.entities import (
    MemoryApproval,
    MemoryEvent,
    MemoryEvidence,
    MemoryIdempotencyRecord,
    MemoryItem,
    MemoryOperationIdempotencyRecord,
    MemorySource,
    MemoryVersion,
    ensure_memory_scope,
)
from mnemora.memory.enums import MemoryState
from mnemora.memory.errors import (
    MemoryConsentRequiredError,
    MemoryIdempotencyConflictError,
    MemoryNotFoundError,
)
from mnemora.memory.ingest import IngestRequest, IngestResult
from mnemora.memory.ports import MemoryRepositories, MemoryUnitOfWork, MemoryVersionIndexer
from mnemora.memory.transitions import EVENT_TYPES, ensure_transition

CREATED_EVENT = "MEMORY_CREATED"
SOURCE_ADDED_EVENT = "MEMORY_SOURCE_ADDED"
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

logger = structlog.get_logger("mnemora.curator.service")


def _evidence_refs(request: IngestRequest) -> tuple[str, ...]:
    """Artifact ref followed by explicit evidence refs, deduplicated in order."""
    ordered: list[str] = []
    for ref in (request.artifact_ref, *request.evidence_refs):
        if ref is not None and ref not in ordered:
            ordered.append(ref)
    return tuple(ordered)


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
    ) -> None:
        self._unit_of_work = unit_of_work
        self._embedding_index = embedding_index
        self._capability = issue_memory_write_capability()

    def ingest(self, request: IngestRequest) -> IngestResult:
        ensure_memory_scope(request.memory_type, request.project_id)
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
            updated = item.model_copy(
                update={
                    "state": MemoryState.DELETED,
                    "current_version_id": None,
                    "updated_at": updated_at,
                }
            )
            repos.items.update(updated)
            # Embedding cache cleanup inspects version content, so it runs before
            # versions are physically removed in the same transaction.
            embedding_vectors, embedding_cache = repos.embeddings.remove_for_memory(item.id)
            fts_count = repos.search_index.remove(item.id)
            evidence_count = repos.evidence.delete_for_memory(item.id)
            source_count = repos.sources.delete_for_memory(item.id)
            version_count = repos.versions.delete_for_memory(item.id)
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
                            "purged": {
                                "memory_versions": version_count,
                                "memory_sources": source_count,
                                "memory_evidence": evidence_count,
                                "memory_fts": fts_count,
                                "embedding_vectors": embedding_vectors,
                                "embedding_cache": embedding_cache,
                            },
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

    def _create_candidate(
        self, repos: MemoryRepositories, request: IngestRequest
    ) -> tuple[IngestResult, MemoryVersion]:
        observed_at = request.observed_at
        item = MemoryItem(
            tenant_id=request.tenant_id,
            project_id=request.project_id,
            memory_type=request.memory_type,
            state=MemoryState.CANDIDATE,
            confidence=request.confidence,
            content_hash=request.content_hash,
            created_at=observed_at,
            updated_at=observed_at,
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
                    created_at=observed_at,
                )
            )
        repos.events.append(
            _event(
                request,
                item.id,
                CREATED_EVENT,
                refs,
                {
                    "memory_type": request.memory_type.value,
                    "state": MemoryState.CANDIDATE.value,
                    "content_hash": request.content_hash,
                    "observation_event_type": request.event_type,
                },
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

    def _record_duplicate(
        self,
        repos: MemoryRepositories,
        request: IngestRequest,
        existing: MemoryItem,
    ) -> IngestResult:
        observed_at = request.observed_at
        source = next(
            (
                candidate
                for candidate in repos.sources.list_for_memory(existing.id)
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

        known = {
            (row.evidence_type, row.reference)
            for row in repos.evidence.list_for_memory(existing.id)
        }
        refs = _evidence_refs(request)
        for ref in refs:
            key = (request.evidence_type, ref)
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
            ensure_transition(item.state, target)
            updated_at = datetime.now(UTC)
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
