"""Repository ports for the memory context (hexagonal boundary)."""

from collections.abc import Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from mnemora.audit.ports import AuditEventRepository
from mnemora.config.tiering import Tier2ProjectConfig
from mnemora.memory.authorization import MemoryWriteCapability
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
)
from mnemora.memory.enums import FeedbackOutcome, MemoryState, MemoryType
from mnemora.memory.ingest import IngestRequest, IngestResult
from mnemora.proposals.enums import ProposalStatus
from mnemora.proposals.models import MemoryProposal, ProposalDecisionRecord, ProposalInverse


class MemoryItemRepository(Protocol):
    """Persistence port for memory items."""

    def add(self, item: MemoryItem) -> None: ...

    def get(self, memory_id: str) -> MemoryItem | None: ...

    def find_by_content_hash(
        self,
        *,
        tenant_id: str,
        project_id: str,
        memory_type: MemoryType,
        content_hash: str,
    ) -> MemoryItem | None: ...

    def list_current_for_scope(
        self, *, tenant_id: str, project_id: str, limit: int
    ) -> list[MemoryItem]: ...

    def update(self, item: MemoryItem) -> None: ...

    def clear_superseded_by(self, memory_id: str) -> int: ...


class MemoryVersionRepository(Protocol):
    """Persistence port for memory versions."""

    def add(self, version: MemoryVersion) -> None: ...

    def get(self, version_id: str) -> MemoryVersion | None: ...

    def list_for_memory(self, memory_id: str) -> list[MemoryVersion]: ...

    def delete_for_memory(self, memory_id: str) -> int: ...


class MemorySourceRepository(Protocol):
    """Persistence port for memory sources."""

    def add(self, source: MemorySource) -> None: ...

    def list_for_memory(self, memory_id: str) -> list[MemorySource]: ...

    def list_for_session(
        self, *, tenant_id: str, project_id: str, session_id: str
    ) -> list[MemorySource]: ...

    def delete_for_memory(self, memory_id: str) -> int: ...

    def delete_for_ids(self, source_ids: Sequence[str]) -> int: ...


class MemoryEvidenceRepository(Protocol):
    """Persistence port for memory evidence."""

    def add(self, evidence: MemoryEvidence) -> None: ...

    def list_for_memory(self, memory_id: str) -> list[MemoryEvidence]: ...

    def delete_for_memory(self, memory_id: str) -> int: ...

    def delete_for_ids(self, evidence_ids: Sequence[str]) -> int: ...


class MemoryEventRepository(Protocol):
    """Append-only persistence port for memory events."""

    def append(self, event: MemoryEvent) -> None: ...

    def list_for_memory(self, memory_id: str) -> list[MemoryEvent]: ...


class MemoryIndexRepository(Protocol):
    """Search-index writer kept inside the Curator transaction (D6)."""

    def index(
        self,
        *,
        memory_id: str,
        tenant_id: str,
        project_id: str,
        state: MemoryState,
        content: str,
    ) -> None: ...

    def update_state(self, memory_id: str, state: MemoryState) -> None: ...

    def remove(self, memory_id: str) -> int: ...


class MemoryEmbeddingCleanupRepository(Protocol):
    """Vector and cache cleanup kept inside the Curator delete transaction (S9, D6)."""

    def remove_for_memory(self, memory_id: str) -> tuple[int, int]: ...


class MemoryVersionIndexer(Protocol):
    """Optional hook that indexes one immutable memory version (D6, D9)."""

    def index_version(self, version: MemoryVersion) -> object: ...


class IdempotencyRepository(Protocol):
    """Persistence port for stored ingest results keyed by idempotency key (D4)."""

    def get(
        self, *, tenant_id: str, project_id: str, idempotency_key: str
    ) -> MemoryIdempotencyRecord | None: ...

    def add(self, record: MemoryIdempotencyRecord) -> None: ...


class MemoryApprovalRepository(Protocol):
    """Persistence port for append-only destructive-operation approvals (S5)."""

    def add(self, approval: MemoryApproval) -> None: ...

    def get(self, approval_id: str) -> MemoryApproval | None: ...


class MemoryOperationIdempotencyRepository(Protocol):
    """Persistence port for maintenance/delete idempotency results (S5, R4)."""

    def get(
        self, *, tenant_id: str, project_id: str, idempotency_key: str
    ) -> MemoryOperationIdempotencyRecord | None: ...

    def add(self, record: MemoryOperationIdempotencyRecord) -> None: ...


class MemorySupersedeRepository(Protocol):
    """Persistence port for supersede idempotency results."""

    def get(
        self, *, tenant_id: str, project_id: str, idempotency_key: str
    ) -> MemorySupersedeRecord | None: ...

    def add(self, record: MemorySupersedeRecord) -> None: ...

    def delete_for_memory(self, memory_id: str) -> int: ...


class MemoryProposalRepository(Protocol):
    """Persistence port for reviewable memory proposals (S5)."""

    def add(self, proposal: MemoryProposal) -> None: ...

    def get(self, proposal_id: str) -> MemoryProposal | None: ...

    def update(self, proposal: MemoryProposal) -> None: ...

    def list_for_scope(
        self,
        *,
        tenant_id: str,
        project_id: str | None,
        status: ProposalStatus | None,
    ) -> list[MemoryProposal]: ...

    def list_auto_applied_for_scope(
        self,
        *,
        tenant_id: str,
        project_id: str,
        not_before: datetime,
        limit: int,
    ) -> list[MemoryProposal]: ...


class MemoryTier2ConfigRepository(Protocol):
    """Persistence port for per-project Tier 2 auto-apply configuration (S16)."""

    def get(self, *, tenant_id: str, project_id: str) -> Tier2ProjectConfig | None: ...

    def upsert(self, config: Tier2ProjectConfig) -> None: ...


class MemoryOriginDeleteRepository(Protocol):
    """Persistence port for delete-by-origin idempotency results."""

    def get(
        self, *, tenant_id: str, project_id: str, idempotency_key: str
    ) -> MemoryOriginDeleteRecord | None: ...

    def add(self, record: MemoryOriginDeleteRecord) -> None: ...


class MemoryAnchorRepository(Protocol):
    """Persistence port for code-linked memory anchors (S9, S12)."""

    def upsert(self, anchor: MemoryAnchor) -> None: ...

    def list_for_memory(self, memory_id: str) -> list[MemoryAnchor]: ...

    def list_for_scope(self, *, tenant_id: str, project_id: str) -> list[MemoryAnchor]: ...

    def delete_for_memory(self, memory_id: str) -> int: ...


class MemoryFeedbackRepository(Protocol):
    """Persistence port for outcome feedback signals (S10, S12)."""

    def add(self, feedback: MemoryFeedback) -> None: ...

    def get(
        self,
        *,
        tenant_id: str,
        project_id: str,
        memory_id: str,
        session_id: str,
        outcome: FeedbackOutcome,
    ) -> MemoryFeedback | None: ...

    def list_for_memory(self, memory_id: str) -> list[MemoryFeedback]: ...

    def list_for_scope(
        self, *, tenant_id: str, project_id: str, limit: int
    ) -> list[MemoryFeedback]: ...

    def delete_for_memory(self, memory_id: str) -> int: ...

    def delete_for_session(self, *, tenant_id: str, project_id: str, session_id: str) -> int: ...


class MemorySpendLedgerPurgeRepository(Protocol):
    """Purge of spending ledger rows of one session, scoped by tenant and project.

    The spending ledger is operational telemetry with no content text, not
    memory: this port has no write capability and deletes only ledger rows.
    """

    def purge_for_session(self, *, tenant_id: str, project_id: str, session_id: str) -> int: ...


class MemoryVerdictCleanupRepository(Protocol):
    """Curator-owned cleanup of advisor verdicts that quote deleted memory text."""

    def scrub_text(self, *, tenant_id: str, project_id: str, texts: Sequence[str]) -> int: ...

    def delete_evidence_for_memory(
        self, *, tenant_id: str, project_id: str, memory_id: str
    ) -> int: ...


class MemoryProposalDecisionRepository(Protocol):
    """Persistence port for idempotent proposal decisions (S5)."""

    def get_by_key(
        self, *, tenant_id: str, project_id: str, idempotency_key: str
    ) -> ProposalDecisionRecord | None: ...

    def add(self, record: ProposalDecisionRecord) -> None: ...

    def delete_for_proposal(self, proposal_id: str) -> int: ...


class MemoryProposalInverseRepository(Protocol):
    """Persistence port for append-only proposal inverse snapshots (S16)."""

    def add(self, inverse: ProposalInverse) -> None: ...

    def list_for_proposal(
        self, *, tenant_id: str, project_id: str, proposal_id: str
    ) -> list[ProposalInverse]: ...

    def list_for_memory(
        self, *, tenant_id: str, project_id: str, memory_id: str
    ) -> list[ProposalInverse]: ...

    def delete_for_proposal(self, *, tenant_id: str, project_id: str, proposal_id: str) -> int: ...


@dataclass(frozen=True)
class MemoryRepositories:
    """All memory repositories bound to one open transaction."""

    items: MemoryItemRepository
    versions: MemoryVersionRepository
    sources: MemorySourceRepository
    evidence: MemoryEvidenceRepository
    events: MemoryEventRepository
    idempotency: IdempotencyRepository
    operation_idempotency: MemoryOperationIdempotencyRepository
    supersede: MemorySupersedeRepository
    origin_delete: MemoryOriginDeleteRepository
    proposals: MemoryProposalRepository
    proposal_decisions: MemoryProposalDecisionRepository
    proposal_inverses: MemoryProposalInverseRepository
    tier2_config: MemoryTier2ConfigRepository
    anchors: MemoryAnchorRepository
    feedback: MemoryFeedbackRepository
    approvals: MemoryApprovalRepository
    search_index: MemoryIndexRepository
    embeddings: MemoryEmbeddingCleanupRepository
    verdict_cleanup: MemoryVerdictCleanupRepository
    spend_ledger: MemorySpendLedgerPurgeRepository
    audit: AuditEventRepository


class MemoryUnitOfWork(Protocol):
    """Transactional boundary the Curator writes through (S6)."""

    def transaction(
        self, capability: MemoryWriteCapability | None = None
    ) -> AbstractContextManager[MemoryRepositories]: ...


class CuratorPort(Protocol):
    """Write port the Ingestion Gateway calls after deterministic processing."""

    def ingest(self, request: IngestRequest) -> IngestResult: ...
