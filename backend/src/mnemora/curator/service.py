"""Curator service: the only writer of memory content and state (spec 7.3, D5)."""

from datetime import UTC, datetime
from uuid import uuid4

from mnemora.memory.entities import (
    MemoryEvent,
    MemoryEvidence,
    MemoryIdempotencyRecord,
    MemoryItem,
    MemorySource,
    MemoryVersion,
    ensure_memory_scope,
)
from mnemora.memory.enums import MemoryState
from mnemora.memory.errors import MemoryNotFoundError
from mnemora.memory.ingest import IngestRequest, IngestResult
from mnemora.memory.ports import MemoryRepositories, MemoryUnitOfWork, MemoryVersionIndexer
from mnemora.memory.transitions import EVENT_TYPES, ensure_transition

CREATED_EVENT = "MEMORY_CREATED"
SOURCE_ADDED_EVENT = "MEMORY_SOURCE_ADDED"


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

    def ingest(self, request: IngestRequest) -> IngestResult:
        ensure_memory_scope(request.memory_type, request.project_id)
        with self._unit_of_work.transaction() as repos:
            replay = repos.idempotency.get(
                tenant_id=request.tenant_id,
                project_id=request.project_id,
                idempotency_key=request.idempotency_key,
            )
            if replay is not None:
                return IngestResult(
                    memory_id=replay.memory_id,
                    version_id=replay.version_id,
                    created=replay.created,
                    state=replay.state,
                    replayed=True,
                )

            existing = repos.items.find_by_content_hash(
                tenant_id=request.tenant_id,
                project_id=request.project_id,
                memory_type=request.memory_type,
                content_hash=request.content_hash,
            )
            if existing is None:
                result = self._create_candidate(repos, request)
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
            return result

    def promote(
        self,
        memory_id: str,
        *,
        actor: str,
        session_id: str | None = None,
        harness: str | None = None,
    ) -> MemoryItem:
        return self._transition(
            memory_id,
            MemoryState.ACTIVE,
            actor=actor,
            session_id=session_id,
            harness=harness,
        )

    def mark_uncertain(
        self,
        memory_id: str,
        *,
        actor: str,
        session_id: str | None = None,
        harness: str | None = None,
    ) -> MemoryItem:
        return self._transition(
            memory_id,
            MemoryState.UNCERTAIN,
            actor=actor,
            session_id=session_id,
            harness=harness,
        )

    def deprecate(
        self,
        memory_id: str,
        *,
        actor: str,
        session_id: str | None = None,
        harness: str | None = None,
    ) -> MemoryItem:
        return self._transition(
            memory_id,
            MemoryState.DEPRECATED,
            actor=actor,
            session_id=session_id,
            harness=harness,
        )

    def delete(
        self,
        memory_id: str,
        *,
        actor: str,
        session_id: str | None = None,
        harness: str | None = None,
    ) -> MemoryItem:
        return self._transition(
            memory_id,
            MemoryState.DELETED,
            actor=actor,
            session_id=session_id,
            harness=harness,
        )

    def _create_candidate(self, repos: MemoryRepositories, request: IngestRequest) -> IngestResult:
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
        if self._embedding_index is not None:
            self._embedding_index.index_version(version)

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
        return IngestResult(
            memory_id=item.id,
            version_id=version.id,
            created=True,
            state=item.state,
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

    def _transition(
        self,
        memory_id: str,
        target: MemoryState,
        *,
        actor: str,
        session_id: str | None,
        harness: str | None,
    ) -> MemoryItem:
        with self._unit_of_work.transaction() as repos:
            item = repos.items.get(memory_id)
            if item is None:
                raise MemoryNotFoundError(f"memory {memory_id!r} does not exist")
            ensure_transition(item.state, target)
            updated = item.model_copy(update={"state": target, "updated_at": datetime.now(UTC)})
            repos.items.update(updated)
            if target is MemoryState.DELETED:
                repos.search_index.remove(item.id)
                repos.embeddings.remove_for_memory(item.id)
            else:
                repos.search_index.update_state(item.id, target)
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
                    payload={"from_state": item.state.value, "to_state": target.value},
                )
            )
            return updated
