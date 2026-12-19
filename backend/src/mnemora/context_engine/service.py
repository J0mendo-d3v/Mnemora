"""Context Engine service: filters, RRF fusion, sections, redaction, budget (S2-S5).

Every channel receives the already-validated `ContextRequest` scope and filters
so filtering happens before retrieval. Whatever a channel returns is re-checked
for tenant, project and memory state before packaging, and each violator is
dropped and counted in `scope_violations_dropped`. The service never queries
storage itself: it only talks to the injected ports.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict

from mnemora.context_engine.budget import ContextBudgetManager
from mnemora.context_engine.enums import ContextItemKind
from mnemora.context_engine.models import (
    ALGORITHM_VERSION,
    ChannelSelection,
    ContextItem,
    ContextPackage,
    ContextRequest,
    RrfParams,
    compute_context_hash,
)
from mnemora.context_engine.ports import (
    AcceptedDecisionReader,
    CodeSymbolCandidate,
    CodeSymbolChannel,
    DecisionCandidate,
    LexicalMemoryChannel,
    MemoryCandidate,
    MemoryProvenanceReader,
    ProfileReader,
    SemanticMemoryChannel,
)
from mnemora.context_engine.rrf import FusedEntry, reciprocal_rank_fusion
from mnemora.context_engine.scrub import scrub_text
from mnemora.context_engine.sections import (
    DEFAULT_CONSTRAINT_KEYWORDS,
    SECTION_ORDER,
    build_citations,
    build_code_item,
    build_decision_item,
    build_evidence_items,
    build_memory_item,
    memory_kind_for,
)
from mnemora.context_engine.validation import validate_context_request
from mnemora.embeddings.errors import EmbeddingDomainError
from mnemora.memory.enums import MemoryState

if TYPE_CHECKING:
    from mnemora.config.pip import ProjectProfile

CHANNEL_LEXICAL = "lexical"
CHANNEL_SEMANTIC = "semantic"
CHANNEL_CODE = "code"
MEMORY_KEY_PREFIX = "mem:"
CODE_KEY_PREFIX = "code:"
REASON_DISABLED_BY_REQUEST = "disabled_by_request"
REASON_DISABLED_BY_PROFILE = "disabled_by_profile"
REASON_NO_ADAPTER = "provider_unavailable"

_FROZEN = ConfigDict(frozen=True, extra="forbid")


class ChannelDiagnostic(BaseModel):
    """Whether one retrieval channel ran, why not, and its candidate count."""

    model_config = _FROZEN

    channel: str
    used: bool
    reason: str | None = None
    candidates: int = 0


class BuildDiagnostics(BaseModel):
    """Deterministic diagnostics block of one context build (S5)."""

    model_config = _FROZEN

    algorithm_version: str
    pip_version: int
    channels: tuple[ChannelDiagnostic, ...]
    fused_candidates: int
    scope_violations_dropped: int
    redactions: int


class ContextBuildResult(BaseModel):
    """One package together with the diagnostics of the build that produced it."""

    model_config = _FROZEN

    package: ContextPackage
    diagnostics: BuildDiagnostics


@dataclass(frozen=True, slots=True)
class _EffectiveProfile:
    profile_version: int
    rrf: RrfParams
    budget_bytes: int
    constraint_keywords: tuple[str, ...]


def _channel_state(request_flag: bool, profile_flag: bool) -> tuple[bool, str | None]:
    if not request_flag:
        return False, REASON_DISABLED_BY_REQUEST
    if not profile_flag:
        return False, REASON_DISABLED_BY_PROFILE
    return True, None


class ContextEngineService:
    """Builds filtered, fused, redacted and budgeted context packages (S4, S5)."""

    def __init__(
        self,
        *,
        lexical: LexicalMemoryChannel,
        provenance: MemoryProvenanceReader,
        decisions: AcceptedDecisionReader,
        profile: ProfileReader,
        code: CodeSymbolChannel | None = None,
        semantic: SemanticMemoryChannel | None = None,
    ) -> None:
        self._lexical = lexical
        self._provenance = provenance
        self._decisions = decisions
        self._profile = profile
        self._code = code
        self._semantic = semantic

    def build(self, request: ContextRequest) -> ContextPackage:
        """Return the context package for one validated request (ContextBuilder port)."""
        return self.build_detailed(request).package

    def build_detailed(self, request: ContextRequest) -> ContextBuildResult:
        """Return the package plus the diagnostics block of the same build."""
        validated = validate_context_request(request.model_dump())
        stored = self._profile.get(validated.tenant_id, validated.project_id)
        effective = self._effective_profile(validated, stored)
        profile_channels = stored.channels if stored is not None else ChannelSelection()
        limit = effective.rrf.candidate_limit

        rankings: dict[str, list[str]] = {}
        payloads: dict[str, MemoryCandidate | CodeSymbolCandidate] = {}
        violations = 0
        channel_diagnostics: list[ChannelDiagnostic] = []

        lexical_enabled, lexical_reason = _channel_state(
            validated.channels.lexical, profile_channels.lexical
        )
        if lexical_enabled:
            keys, candidates, dropped = self._collect_memory_ranking(
                self._lexical.search(validated, limit=limit), validated
            )
            rankings[CHANNEL_LEXICAL] = keys
            payloads.update(candidates)
            violations += dropped
            channel_diagnostics.append(
                ChannelDiagnostic(channel=CHANNEL_LEXICAL, used=True, candidates=len(keys))
            )
        else:
            channel_diagnostics.append(
                ChannelDiagnostic(channel=CHANNEL_LEXICAL, used=False, reason=lexical_reason)
            )

        semantic_enabled, semantic_reason = _channel_state(
            validated.channels.semantic, profile_channels.semantic
        )
        if semantic_enabled and self._semantic is None:
            semantic_enabled, semantic_reason = False, REASON_NO_ADAPTER
        if semantic_enabled:
            assert self._semantic is not None
            try:
                raw_semantic = self._semantic.search(validated, limit=limit)
            except EmbeddingDomainError as exc:
                semantic_enabled = False
                semantic_reason = f"unavailable:{type(exc).__name__}"
                raw_semantic = ()
            if semantic_enabled:
                keys, candidates, dropped = self._collect_memory_ranking(raw_semantic, validated)
                rankings[CHANNEL_SEMANTIC] = keys
                payloads.update(candidates)
                violations += dropped
                channel_diagnostics.append(
                    ChannelDiagnostic(channel=CHANNEL_SEMANTIC, used=True, candidates=len(keys))
                )
        if not semantic_enabled:
            channel_diagnostics.append(
                ChannelDiagnostic(channel=CHANNEL_SEMANTIC, used=False, reason=semantic_reason)
            )

        code_enabled, code_reason = _channel_state(validated.channels.code, profile_channels.code)
        if code_enabled and self._code is None:
            code_enabled, code_reason = False, REASON_NO_ADAPTER
        if code_enabled:
            assert self._code is not None
            code_keys, code_candidates, dropped = self._collect_code_ranking(
                self._code.search(validated, limit=limit), validated
            )
            rankings[CHANNEL_CODE] = code_keys
            payloads.update(code_candidates)
            violations += dropped
            channel_diagnostics.append(
                ChannelDiagnostic(channel=CHANNEL_CODE, used=True, candidates=len(code_keys))
            )
        else:
            channel_diagnostics.append(
                ChannelDiagnostic(channel=CHANNEL_CODE, used=False, reason=code_reason)
            )

        entries = reciprocal_rank_fusion(rankings, effective.rrf) if rankings else []
        selected_memory: list[tuple[FusedEntry, MemoryCandidate, ContextItemKind]] = []
        selected_code: list[tuple[FusedEntry, CodeSymbolCandidate]] = []
        for entry in entries:
            candidate = payloads.get(entry.item_key)
            if isinstance(candidate, MemoryCandidate):
                kind = memory_kind_for(
                    candidate.state, candidate.text, effective.constraint_keywords
                )
                if kind is not None:
                    selected_memory.append((entry, candidate, kind))
            elif isinstance(candidate, CodeSymbolCandidate):
                selected_code.append((entry, candidate))

        resolved_provenance = (
            self._provenance.provenance_for(
                tuple(candidate.memory_id for _, candidate, _ in selected_memory),
                tenant_id=validated.tenant_id,
                project_id=validated.project_id,
            )
            if selected_memory
            else {}
        )

        channel_items: list[ContextItem] = []
        evidence_items: list[ContextItem] = []
        for entry, candidate, kind in selected_memory:
            resolved = resolved_provenance.get(candidate.memory_id)
            item = build_memory_item(kind, candidate, entry, resolved)
            channel_items.append(item)
            if resolved is not None:
                evidence_items.extend(build_evidence_items(item, resolved))
        for entry, candidate in selected_code:
            channel_items.append(build_code_item(candidate, entry))

        decision_items: list[ContextItem] = []
        accepted = self._decisions.list_accepted(
            tenant_id=validated.tenant_id, project_id=validated.project_id, limit=limit
        )
        for decision in accepted:
            if not self._decision_in_scope(decision, validated):
                violations += 1
                continue
            decision_items.append(build_decision_item(decision))

        redactions = 0
        scrubbed: list[ContextItem] = []
        for item in (*channel_items, *evidence_items, *decision_items):
            scrub = scrub_text(item.text)
            if scrub.redactions:
                redactions += scrub.redactions
                item = item.model_copy(update={"text": scrub.text})
            scrubbed.append(item)

        fitted = ContextBudgetManager().fit(scrubbed, effective.budget_bytes)
        items_by_section: dict[ContextItemKind, tuple[ContextItem, ...]] = {}
        for kind in SECTION_ORDER:
            same_kind = tuple(item for item in fitted.items if item.kind is kind)
            if same_kind:
                items_by_section[kind] = same_kind
        pointers = tuple(dict.fromkeys(pointer.item_key for pointer in fitted.pointers))
        package = ContextPackage(
            items_by_section=items_by_section,
            citations=build_citations(items_by_section),
            budget=fitted.report,
            recoverable_pointers=pointers,
            algorithm_version=ALGORITHM_VERSION,
            pip_version=effective.profile_version,
        )
        hashed = package.model_copy(update={"context_hash": compute_context_hash(package)})
        diagnostics = BuildDiagnostics(
            algorithm_version=ALGORITHM_VERSION,
            pip_version=effective.profile_version,
            channels=tuple(channel_diagnostics),
            fused_candidates=len(entries),
            scope_violations_dropped=violations,
            redactions=redactions,
        )
        return ContextBuildResult(package=hashed, diagnostics=diagnostics)

    def _effective_profile(
        self, request: ContextRequest, stored: ProjectProfile | None
    ) -> _EffectiveProfile:
        if stored is None:
            return _EffectiveProfile(
                profile_version=1,
                rrf=RrfParams(),
                budget_bytes=request.budget_bytes,
                constraint_keywords=DEFAULT_CONSTRAINT_KEYWORDS,
            )
        return _EffectiveProfile(
            profile_version=stored.profile_version,
            rrf=stored.rrf,
            budget_bytes=min(request.budget_bytes, stored.context_budget_bytes),
            constraint_keywords=DEFAULT_CONSTRAINT_KEYWORDS,
        )

    def _memory_in_scope(self, candidate: MemoryCandidate, request: ContextRequest) -> bool:
        if candidate.tenant_id != request.tenant_id or candidate.project_id != request.project_id:
            return False
        if candidate.state in (MemoryState.DEPRECATED, MemoryState.DELETED):
            return False
        return candidate.state is request.state_filter

    def _code_in_scope(self, candidate: CodeSymbolCandidate, request: ContextRequest) -> bool:
        return (
            candidate.tenant_id == request.tenant_id and candidate.project_id == request.project_id
        )

    def _decision_in_scope(self, candidate: DecisionCandidate, request: ContextRequest) -> bool:
        return (
            candidate.tenant_id == request.tenant_id and candidate.project_id == request.project_id
        )

    def _collect_memory_ranking(
        self, raw: Sequence[MemoryCandidate], request: ContextRequest
    ) -> tuple[list[str], dict[str, MemoryCandidate], int]:
        keys: list[str] = []
        seen: set[str] = set()
        payloads: dict[str, MemoryCandidate] = {}
        violations = 0
        for candidate in raw:
            if not self._memory_in_scope(candidate, request):
                violations += 1
                continue
            key = f"{MEMORY_KEY_PREFIX}{candidate.memory_id}"
            if key in seen:
                continue
            seen.add(key)
            keys.append(key)
            payloads[key] = candidate
        return keys, payloads, violations

    def _collect_code_ranking(
        self, raw: Sequence[CodeSymbolCandidate], request: ContextRequest
    ) -> tuple[list[str], dict[str, CodeSymbolCandidate], int]:
        keys: list[str] = []
        seen: set[str] = set()
        payloads: dict[str, CodeSymbolCandidate] = {}
        violations = 0
        for candidate in raw:
            if not self._code_in_scope(candidate, request):
                violations += 1
                continue
            key = f"{CODE_KEY_PREFIX}{candidate.symbol_id}"
            if key in seen:
                continue
            seen.add(key)
            keys.append(key)
            payloads[key] = candidate
        return keys, payloads, violations


__all__ = [
    "CHANNEL_CODE",
    "CHANNEL_LEXICAL",
    "CHANNEL_SEMANTIC",
    "BuildDiagnostics",
    "ChannelDiagnostic",
    "ContextBuildResult",
    "ContextEngineService",
]
