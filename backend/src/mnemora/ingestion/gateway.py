"""Ingestion Gateway: validate, normalize, hash, then call the Curator (S4, D5)."""

from mnemora.ingestion.observation import Observation
from mnemora.ingestion.sanitization import ensure_no_secrets
from mnemora.memory.entities import ensure_memory_scope
from mnemora.memory.errors import MemoryValidationError
from mnemora.memory.ingest import IngestRequest, IngestResult
from mnemora.memory.normalization import content_hash, normalize_content
from mnemora.memory.ports import CuratorPort


class IngestionGateway:
    """Deterministic processing stage; never writes memory storage itself."""

    def __init__(self, curator: CuratorPort) -> None:
        self._curator = curator

    def ingest(self, observation: Observation) -> IngestResult:
        ensure_no_secrets(
            (
                observation.content,
                observation.actor,
                observation.session_id,
                observation.harness,
                observation.idempotency_key,
                observation.artifact_ref,
                *observation.evidence_refs,
            )
        )
        ensure_memory_scope(observation.memory_type, observation.project_id)
        normalized = normalize_content(observation.content)
        if not normalized:
            raise MemoryValidationError("content is empty after normalization")

        request = IngestRequest(
            tenant_id=observation.tenant_id,
            project_id=observation.project_id,
            memory_type=observation.memory_type,
            content=observation.content.strip(),
            content_hash=content_hash(normalized),
            actor=observation.actor,
            session_id=observation.session_id,
            harness=observation.harness,
            event_type=observation.event_type,
            confidence=observation.confidence,
            source_type=observation.source_type,
            artifact_ref=observation.artifact_ref,
            evidence_type=observation.evidence_type,
            evidence_refs=observation.evidence_refs,
            observed_at=observation.timestamp,
            idempotency_key=observation.idempotency_key,
        )
        return self._curator.ingest(request)
