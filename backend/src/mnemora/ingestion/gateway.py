"""Ingestion Gateway: validate, normalize, hash, then call the Curator (S4, D5)."""

from collections.abc import Iterable
from datetime import datetime

from mnemora.ingestion.observation import Observation
from mnemora.ingestion.sanitization import ensure_no_secrets
from mnemora.ingestion.trust import source_trust_for_channel
from mnemora.memory.entities import ensure_memory_scope
from mnemora.memory.enums import Confidence, IngestionChannel, MemoryKind, MemoryType
from mnemora.memory.errors import MemoryValidationError
from mnemora.memory.ingest import MAX_EXCERPT_CHARS, IngestRequest, IngestResult
from mnemora.memory.kinds import normalize_applies_to_terms
from mnemora.memory.normalization import content_hash, normalize_content
from mnemora.memory.ports import CuratorPort


class IngestionGateway:
    """Deterministic processing stage; never writes memory storage itself."""

    def __init__(self, curator: CuratorPort) -> None:
        self._curator = curator

    def ingest(
        self,
        observation: Observation,
        *,
        channel: IngestionChannel = IngestionChannel.UNKNOWN,
    ) -> IngestResult:
        request = self.prepare_request(
            tenant_id=observation.tenant_id,
            project_id=observation.project_id,
            memory_type=observation.memory_type,
            content=observation.content,
            actor=observation.actor,
            session_id=observation.session_id,
            harness=observation.harness,
            timestamp=observation.timestamp,
            event_type=observation.event_type,
            confidence=observation.confidence,
            source_type=observation.source_type,
            artifact_ref=observation.artifact_ref,
            evidence_type=observation.evidence_type,
            evidence_refs=observation.evidence_refs,
            excerpt=observation.excerpt,
            idempotency_key=observation.idempotency_key,
            kind=observation.kind,
            topic_key=observation.topic_key,
            valid_from=observation.valid_from,
            applies_to=observation.applies_to,
            channel=channel,
        )
        return self._curator.ingest(request)

    def prepare_request(
        self,
        *,
        tenant_id: str,
        project_id: str,
        memory_type: MemoryType,
        content: str,
        actor: str,
        session_id: str,
        harness: str,
        timestamp: datetime,
        event_type: str,
        confidence: Confidence,
        source_type: str,
        artifact_ref: str | None,
        evidence_type: str,
        evidence_refs: Iterable[str],
        excerpt: str | None = None,
        idempotency_key: str,
        kind: MemoryKind = MemoryKind.FACT,
        topic_key: str | None = None,
        valid_from: datetime | None = None,
        applies_to: tuple[str, ...] | None = None,
        channel: IngestionChannel = IngestionChannel.UNKNOWN,
    ) -> IngestRequest:
        """Validate, redact-check, normalize and hash one new memory payload."""
        refs = tuple(evidence_refs)
        cleaned_excerpt = excerpt.strip() if excerpt is not None else None
        if cleaned_excerpt == "":
            raise MemoryValidationError("excerpt is empty after trimming")
        if cleaned_excerpt is not None and len(cleaned_excerpt) > MAX_EXCERPT_CHARS:
            raise MemoryValidationError(f"excerpt must be at most {MAX_EXCERPT_CHARS} characters")
        try:
            terms = normalize_applies_to_terms(applies_to)
        except ValueError as exc:
            raise MemoryValidationError(str(exc)) from exc
        ensure_no_secrets(
            (
                content,
                actor,
                session_id,
                harness,
                idempotency_key,
                artifact_ref,
                topic_key,
                cleaned_excerpt,
                *(terms or ()),
                *refs,
            )
        )
        ensure_memory_scope(memory_type, project_id)
        normalized = normalize_content(content)
        if not normalized:
            raise MemoryValidationError("content is empty after normalization")
        return IngestRequest(
            tenant_id=tenant_id,
            project_id=project_id,
            memory_type=memory_type,
            content=content.strip(),
            content_hash=content_hash(normalized),
            actor=actor,
            session_id=session_id,
            harness=harness,
            event_type=event_type,
            confidence=confidence,
            source_type=source_type,
            artifact_ref=artifact_ref,
            evidence_type=evidence_type,
            evidence_refs=refs,
            excerpt=cleaned_excerpt,
            observed_at=timestamp,
            idempotency_key=idempotency_key,
            kind=kind,
            topic_key=topic_key,
            valid_from=valid_from,
            applies_to=terms,
            source_trust=source_trust_for_channel(channel),
        )
