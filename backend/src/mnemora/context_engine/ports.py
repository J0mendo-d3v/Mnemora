"""Ports for the context engine context (D2, D3)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Protocol

from mnemora.code_intel.freshness import FreshnessStatus
from mnemora.code_intel.kinds import Language
from mnemora.context_engine.models import ContextPackage, ContextRequest
from mnemora.memory.enums import Confidence, MemoryKind, MemoryScope, MemoryState

if TYPE_CHECKING:
    from mnemora.config.pip import ProjectProfile


class ContextBuilder(Protocol):
    """Builds one deterministic, budgeted context package from a request (S4, S5)."""

    def build(self, request: ContextRequest) -> ContextPackage: ...


@dataclass(frozen=True, slots=True)
class MemoryCandidate:
    """One ranked memory hit carrying the payload the service needs."""

    memory_id: str
    version_id: str | None
    tenant_id: str
    project_id: str
    state: MemoryState
    confidence: Confidence
    text: str
    score: float
    kind: MemoryKind = MemoryKind.FACT
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    supersedes_text: str | None = None
    applies_to: tuple[str, ...] = ()

    @property
    def scope(self) -> MemoryScope:
        return MemoryScope.GLOBAL if self.project_id == "*" else MemoryScope.PROJECT


@dataclass(frozen=True, slots=True)
class CodeSymbolCandidate:
    """One ranked code symbol hit with its span, freshness and stale flag.

    `verified` is False when the channel hit its verification budget for the
    build: such items are packaged with an explicit `[UNVERIFIED] ` marker and
    reported in the diagnostics counter instead of being checked.
    """

    symbol_id: str
    tenant_id: str
    project_id: str
    qualified_name: str
    name: str
    file_path: str
    language: Language
    start_line: int
    start_column: int
    end_line: int
    end_column: int
    signature: str | None
    score: float
    freshness: FreshnessStatus
    stale: bool
    verified: bool = True


@dataclass(frozen=True, slots=True)
class EvidenceRecord:
    """One evidence row attached to a memory item."""

    evidence_id: str
    evidence_type: str
    reference: str


@dataclass(frozen=True, slots=True)
class MemoryProvenance:
    """Lineage rows of one memory: sources, evidence and latest event id."""

    memory_id: str
    source_ids: tuple[str, ...] = ()
    origin_keys: tuple[str, ...] = ()
    evidence: tuple[EvidenceRecord, ...] = ()
    event_id: str | None = None

    @property
    def evidence_ids(self) -> tuple[str, ...]:
        return tuple(record.evidence_id for record in self.evidence)


@dataclass(frozen=True, slots=True)
class DecisionCandidate:
    """One ACCEPTED advisor verdict of the project."""

    verdict_id: str
    tenant_id: str
    project_id: str
    question: str
    recommendation: str
    created_at: datetime


class LexicalMemoryChannel(Protocol):
    """BM25 memory channel over the lexical index (S2)."""

    def search(self, request: ContextRequest, *, limit: int) -> tuple[MemoryCandidate, ...]: ...


class SemanticMemoryChannel(Protocol):
    """Vector memory channel; only wired when a provider and store exist (S2)."""

    def search(self, request: ContextRequest, *, limit: int) -> tuple[MemoryCandidate, ...]: ...


class CodeSymbolChannel(Protocol):
    """Structural code-symbol channel over the indexed code graph (S2)."""

    def search(self, request: ContextRequest, *, limit: int) -> tuple[CodeSymbolCandidate, ...]: ...


class MemoryProvenanceReader(Protocol):
    """Reads sources, evidence and latest event per selected memory (S4)."""

    def provenance_for(
        self, memory_ids: Sequence[str], *, tenant_id: str, project_id: str
    ) -> Mapping[str, MemoryProvenance]: ...


class AcceptedDecisionReader(Protocol):
    """Lists ACCEPTED advisor verdicts of one tenant/project, newest first (S4).

    When given, `date_from` and `date_to` bound the verdict creation time
    inclusively; naive bounds and naive stored values are treated as UTC.
    """

    def list_accepted(
        self,
        *,
        tenant_id: str,
        project_id: str,
        limit: int,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
    ) -> tuple[DecisionCandidate, ...]: ...


class ProfileReader(Protocol):
    """Loads the stored PIP profile for one tenant/project, if any (D3)."""

    def get(self, tenant_id: str, project_id: str) -> ProjectProfile | None: ...


class ReuseRuleSymbolReader(Protocol):
    """Finds anchored reuse rules whose symbol is missing from the index (S5)."""

    def symbol_missing_memory_ids(
        self, *, tenant_id: str, project_id: str, memory_ids: Sequence[str]
    ) -> frozenset[str]: ...


__all__ = [
    "AcceptedDecisionReader",
    "CodeSymbolCandidate",
    "CodeSymbolChannel",
    "ContextBuilder",
    "DecisionCandidate",
    "EvidenceRecord",
    "LexicalMemoryChannel",
    "MemoryCandidate",
    "MemoryProvenance",
    "MemoryProvenanceReader",
    "ProfileReader",
    "ReuseRuleSymbolReader",
    "SemanticMemoryChannel",
]
