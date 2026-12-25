"""Context Engine service: filters, RRF fusion, sections, redaction, budget (S2-S5).

Every channel receives the already-validated `ContextRequest` scope and filters
so filtering happens before retrieval. Whatever a channel returns is re-checked
for tenant, project, state and date range before packaging, and each violator is
dropped and counted in `scope_violations_dropped`. Every optional channel and
reader (lexical, semantic, code, provenance, decisions) degrades independently
on any `Exception`, reporting `used=False` with a sanitized
`unavailable:<ErrorClass>` reason and logging one sanitized
`context.channel_unavailable` warning per failed stage; when every enabled
retrieval channel fails the build raises `ContextBuildError`. The semantic
channel may instead report a configured-but-unrunnable adapter through a
`SemanticChannelUnavailableError`, which yields `used=False` with its stable
reason (for example `provider_unavailable` or a missing vector store) without
logging a per-build warning or failing the build. The service never queries
storage itself: it only talks to the injected ports.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict

from mnemora.code_intel.reuse_rules import REUSE_RULE_SYMBOL_MISSING_MARKER
from mnemora.context_engine.budget import ContextBudgetManager
from mnemora.context_engine.enums import ContextItemKind
from mnemora.context_engine.errors import ContextBuildError, SemanticChannelUnavailableError
from mnemora.context_engine.logging import log_channel_unavailable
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
    MemoryProvenance,
    MemoryProvenanceReader,
    ProfileReader,
    ReuseRuleSymbolReader,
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
from mnemora.memory.enums import MemoryKind, MemoryState

if TYPE_CHECKING:
    from mnemora.config.pip import ProjectProfile

CHANNEL_LEXICAL = "lexical"
CHANNEL_SEMANTIC = "semantic"
CHANNEL_CODE = "code"
CHANNEL_PROVENANCE = "provenance"
CHANNEL_DECISIONS = "decisions"
DECISION_SOURCE_KIND = "decision"
MEMORY_KEY_PREFIX = "mem:"
CODE_KEY_PREFIX = "code:"
REASON_DISABLED_BY_REQUEST = "disabled_by_request"
REASON_DISABLED_BY_PROFILE = "disabled_by_profile"
REASON_NO_ADAPTER = "provider_unavailable"
REASON_SOURCE_KINDS_EXCLUDED = "source_kinds_excludes_decision"
REASON_UNAVAILABLE_PREFIX = "unavailable:"
# Accepted decisions are ranked by term overlap before recency, so the reader
# scans a bounded multiple of `candidate_limit` (recency ordered) to give the
# ranking candidates to choose from.
DECISION_SCAN_FACTOR = 10

_TERM_PATTERN = re.compile(r"\w+")

_FROZEN = ConfigDict(frozen=True, extra="forbid")


class ChannelDiagnostic(BaseModel):
    """Whether one retrieval channel ran, why not, and its candidate count."""

    model_config = _FROZEN

    channel: str
    used: bool
    reason: str | None = None
    candidates: int = 0


class BuildDiagnostics(BaseModel):
    """Deterministic diagnostics block of one context build (S4, S5).

    `channels` reports the three retrieval channels followed by the provenance
    and decisions readers. A failing stage is reported with `used=False` and a
    sanitized `unavailable:<ErrorClass>` reason. `decision_filters` lists which
    filters ran over accepted decisions (`tenant`, `project`, `date_from`,
    `date_to` when bounded, `source_kind` when `source_kinds` is set, then
    `term_overlap_rank` and `candidate_limit`). `code_hits_unverified` counts
    code hits left unverified after the per-build verification budget.
    Decisions honor the request date range on the verdict creation time and are
    skipped when `source_kinds` is set without the `decision` pseudo kind; they
    are never filtered by query relevance, only ranked by term overlap with the
    query and then recency, and capped at `candidate_limit`.
    """

    model_config = _FROZEN

    algorithm_version: str
    pip_version: int
    channels: tuple[ChannelDiagnostic, ...]
    fused_candidates: int
    scope_violations_dropped: int
    redactions: int
    code_hits_unverified: int = 0
    decision_filters: tuple[str, ...] = ()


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


def _failure_reason(exc: Exception) -> str:
    """Return a sanitized failure reason carrying only the error class name."""
    return f"{REASON_UNAVAILABLE_PREFIX}{type(exc).__name__}"


def _as_utc(value: datetime) -> datetime:
    """Normalize a datetime to UTC; naive values are treated as UTC."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _utc_micros(value: datetime) -> int:
    delta = _as_utc(value) - datetime(1970, 1, 1, tzinfo=UTC)
    return delta.days * 86400 * 1_000_000 + delta.seconds * 1_000_000 + delta.microseconds


def _decision_filters(request: ContextRequest) -> tuple[str, ...]:
    filters = ["tenant", "project"]
    if request.date_from is not None:
        filters.append("date_from")
    if request.date_to is not None:
        filters.append("date_to")
    if request.source_kinds:
        filters.append("source_kind")
    filters.extend(["term_overlap_rank", "candidate_limit"])
    return tuple(filters)


def _terms(text: str) -> frozenset[str]:
    return frozenset(_TERM_PATTERN.findall(text.casefold()))


def _decision_overlap(decision: DecisionCandidate, query_terms: frozenset[str]) -> int:
    return len(query_terms & _terms(f"{decision.question} {decision.recommendation}"))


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
        reuse_rules: ReuseRuleSymbolReader | None = None,
    ) -> None:
        self._lexical = lexical
        self._provenance = provenance
        self._decisions = decisions
        self._profile = profile
        self._code = code
        self._semantic = semantic
        self._reuse_rules = reuse_rules

    def bind_reuse_rules(self, reader: ReuseRuleSymbolReader | None) -> None:
        """Attach the anchored reuse-rule symbol reader composed by the API layer."""
        self._reuse_rules = reader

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
        failed_channels: list[str] = []
        succeeded_channels: list[str] = []
        code_hits_unverified = 0
        lexical_raw: Sequence[MemoryCandidate] = ()
        raw_semantic: Sequence[MemoryCandidate] = ()
        code_raw: Sequence[CodeSymbolCandidate] = ()

        lexical_enabled, lexical_reason = _channel_state(
            validated.channels.lexical, profile_channels.lexical
        )
        lexical_error: Exception | None = None
        if lexical_enabled:
            try:
                lexical_raw = self._lexical.search(validated, limit=limit)
            except Exception as exc:
                lexical_enabled = False
                lexical_reason = _failure_reason(exc)
                failed_channels.append(f"{CHANNEL_LEXICAL}:{type(exc).__name__}")
                lexical_error = exc
            else:
                succeeded_channels.append(CHANNEL_LEXICAL)
        if lexical_enabled:
            keys, candidates, dropped = self._collect_memory_ranking(lexical_raw, validated)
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
            if lexical_error is not None:
                log_channel_unavailable(
                    channel=CHANNEL_LEXICAL,
                    exc=lexical_error,
                    tenant_id=validated.tenant_id,
                    project_id=validated.project_id,
                )

        semantic_enabled, semantic_reason = _channel_state(
            validated.channels.semantic, profile_channels.semantic
        )
        if semantic_enabled and self._semantic is None:
            semantic_enabled, semantic_reason = False, REASON_NO_ADAPTER
        semantic_error: Exception | None = None
        if semantic_enabled:
            assert self._semantic is not None
            try:
                raw_semantic = self._semantic.search(validated, limit=limit)
            except SemanticChannelUnavailableError as exc:
                semantic_enabled = False
                semantic_reason = exc.reason
            except Exception as exc:
                semantic_enabled = False
                semantic_reason = _failure_reason(exc)
                failed_channels.append(f"{CHANNEL_SEMANTIC}:{type(exc).__name__}")
                semantic_error = exc
            else:
                succeeded_channels.append(CHANNEL_SEMANTIC)
        if semantic_enabled:
            keys, candidates, dropped = self._collect_memory_ranking(raw_semantic, validated)
            rankings[CHANNEL_SEMANTIC] = keys
            payloads.update(candidates)
            violations += dropped
            channel_diagnostics.append(
                ChannelDiagnostic(channel=CHANNEL_SEMANTIC, used=True, candidates=len(keys))
            )
        else:
            channel_diagnostics.append(
                ChannelDiagnostic(channel=CHANNEL_SEMANTIC, used=False, reason=semantic_reason)
            )
            if semantic_error is not None:
                log_channel_unavailable(
                    channel=CHANNEL_SEMANTIC,
                    exc=semantic_error,
                    tenant_id=validated.tenant_id,
                    project_id=validated.project_id,
                )

        code_enabled, code_reason = _channel_state(validated.channels.code, profile_channels.code)
        if code_enabled and self._code is None:
            code_enabled, code_reason = False, REASON_NO_ADAPTER
        code_error: Exception | None = None
        if code_enabled:
            assert self._code is not None
            try:
                code_raw = self._code.search(validated, limit=limit)
            except Exception as exc:
                code_enabled = False
                code_reason = _failure_reason(exc)
                failed_channels.append(f"{CHANNEL_CODE}:{type(exc).__name__}")
                code_error = exc
            else:
                succeeded_channels.append(CHANNEL_CODE)
        if code_enabled:
            code_keys, code_candidates, dropped = self._collect_code_ranking(code_raw, validated)
            rankings[CHANNEL_CODE] = code_keys
            payloads.update(code_candidates)
            violations += dropped
            code_hits_unverified = sum(
                1 for candidate in code_candidates.values() if not candidate.verified
            )
            channel_diagnostics.append(
                ChannelDiagnostic(channel=CHANNEL_CODE, used=True, candidates=len(code_keys))
            )
        else:
            channel_diagnostics.append(
                ChannelDiagnostic(channel=CHANNEL_CODE, used=False, reason=code_reason)
            )
            if code_error is not None:
                log_channel_unavailable(
                    channel=CHANNEL_CODE,
                    exc=code_error,
                    tenant_id=validated.tenant_id,
                    project_id=validated.project_id,
                )

        if failed_channels and not succeeded_channels:
            raise ContextBuildError("all retrieval channels failed: " + ", ".join(failed_channels))

        entries = reciprocal_rank_fusion(rankings, effective.rrf) if rankings else []
        selected_memory: list[tuple[FusedEntry, MemoryCandidate, ContextItemKind]] = []
        selected_code: list[tuple[FusedEntry, CodeSymbolCandidate]] = []
        for entry in entries:
            candidate = payloads.get(entry.item_key)
            if isinstance(candidate, MemoryCandidate):
                kind = memory_kind_for(
                    candidate.state,
                    candidate.text,
                    effective.constraint_keywords,
                    candidate.kind,
                )
                if kind is not None:
                    selected_memory.append((entry, candidate, kind))
            elif isinstance(candidate, CodeSymbolCandidate):
                selected_code.append((entry, candidate))

        resolved_provenance: Mapping[str, MemoryProvenance] = {}
        if selected_memory:
            try:
                resolved_provenance = self._provenance.provenance_for(
                    tuple(candidate.memory_id for _, candidate, _ in selected_memory),
                    tenant_id=validated.tenant_id,
                    project_id=validated.project_id,
                )
            except Exception as exc:
                channel_diagnostics.append(
                    ChannelDiagnostic(
                        channel=CHANNEL_PROVENANCE,
                        used=False,
                        reason=_failure_reason(exc),
                    )
                )
                log_channel_unavailable(
                    channel=CHANNEL_PROVENANCE,
                    exc=exc,
                    tenant_id=validated.tenant_id,
                    project_id=validated.project_id,
                )
            else:
                channel_diagnostics.append(
                    ChannelDiagnostic(
                        channel=CHANNEL_PROVENANCE,
                        used=True,
                        candidates=len(selected_memory),
                    )
                )
        else:
            channel_diagnostics.append(
                ChannelDiagnostic(channel=CHANNEL_PROVENANCE, used=True, candidates=0)
            )

        missing_symbol_ids = self._missing_reuse_symbol_ids(validated, selected_memory)
        channel_items: list[ContextItem] = []
        evidence_items: list[ContextItem] = []
        for entry, candidate, kind in selected_memory:
            resolved = resolved_provenance.get(candidate.memory_id)
            item = build_memory_item(kind, candidate, entry, resolved)
            if candidate.memory_id in missing_symbol_ids:
                item = item.model_copy(
                    update={
                        "text": f"{item.text} ({REUSE_RULE_SYMBOL_MISSING_MARKER})",
                    }
                )
            channel_items.append(item)
            if resolved is not None:
                evidence_items.extend(build_evidence_items(item, resolved))
        for entry, candidate in selected_code:
            channel_items.append(build_code_item(candidate, entry))

        decision_items: list[ContextItem] = []
        decision_filters = _decision_filters(validated)
        if validated.source_kinds and DECISION_SOURCE_KIND not in validated.source_kinds:
            channel_diagnostics.append(
                ChannelDiagnostic(
                    channel=CHANNEL_DECISIONS,
                    used=False,
                    reason=REASON_SOURCE_KINDS_EXCLUDED,
                )
            )
        else:
            try:
                accepted = self._decisions.list_accepted(
                    tenant_id=validated.tenant_id,
                    project_id=validated.project_id,
                    limit=limit * DECISION_SCAN_FACTOR,
                    date_from=validated.date_from,
                    date_to=validated.date_to,
                )
            except Exception as exc:
                channel_diagnostics.append(
                    ChannelDiagnostic(
                        channel=CHANNEL_DECISIONS,
                        used=False,
                        reason=_failure_reason(exc),
                    )
                )
                log_channel_unavailable(
                    channel=CHANNEL_DECISIONS,
                    exc=exc,
                    tenant_id=validated.tenant_id,
                    project_id=validated.project_id,
                )
            else:
                query_terms = _terms(validated.query)
                in_scope_decisions: list[DecisionCandidate] = []
                for decision in accepted:
                    if not self._decision_in_scope(decision, validated):
                        violations += 1
                        continue
                    in_scope_decisions.append(decision)
                ranked_decisions = sorted(
                    in_scope_decisions,
                    key=lambda decision: (
                        -_decision_overlap(decision, query_terms),
                        -_utc_micros(decision.created_at),
                        decision.verdict_id,
                    ),
                )[:limit]
                decision_items = [build_decision_item(item) for item in ranked_decisions]
                channel_diagnostics.append(
                    ChannelDiagnostic(
                        channel=CHANNEL_DECISIONS,
                        used=True,
                        candidates=len(decision_items),
                    )
                )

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
            code_hits_unverified=code_hits_unverified,
            decision_filters=decision_filters,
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

    def _missing_reuse_symbol_ids(
        self,
        request: ContextRequest,
        selected: Sequence[tuple[FusedEntry, MemoryCandidate, ContextItemKind]],
    ) -> frozenset[str]:
        if self._reuse_rules is None:
            return frozenset()
        candidate_ids = tuple(
            candidate.memory_id
            for _, candidate, _ in selected
            if candidate.kind is MemoryKind.CONVENTION
        )
        if not candidate_ids:
            return frozenset()
        try:
            return self._reuse_rules.symbol_missing_memory_ids(
                tenant_id=request.tenant_id,
                project_id=request.project_id,
                memory_ids=candidate_ids,
            )
        except Exception:
            return frozenset()

    def _memory_in_scope(self, candidate: MemoryCandidate, request: ContextRequest) -> bool:
        if candidate.tenant_id != request.tenant_id:
            return False
        if candidate.project_id != request.project_id and not (
            candidate.project_id == "*" and candidate.state is MemoryState.ACTIVE
        ):
            return False
        if candidate.state in (MemoryState.DEPRECATED, MemoryState.DELETED):
            return False
        if candidate.valid_to is not None:
            return False
        return candidate.state is request.state_filter

    def _code_in_scope(self, candidate: CodeSymbolCandidate, request: ContextRequest) -> bool:
        return (
            candidate.tenant_id == request.tenant_id and candidate.project_id == request.project_id
        )

    def _decision_in_scope(self, candidate: DecisionCandidate, request: ContextRequest) -> bool:
        if candidate.tenant_id != request.tenant_id or candidate.project_id != request.project_id:
            return False
        created = _as_utc(candidate.created_at)
        if request.date_from is not None and created < _as_utc(request.date_from):
            return False
        return not (request.date_to is not None and created > _as_utc(request.date_to))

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
    "CHANNEL_DECISIONS",
    "CHANNEL_LEXICAL",
    "CHANNEL_PROVENANCE",
    "CHANNEL_SEMANTIC",
    "DECISION_SOURCE_KIND",
    "REASON_SOURCE_KINDS_EXCLUDED",
    "BuildDiagnostics",
    "ChannelDiagnostic",
    "ContextBuildResult",
    "ContextEngineService",
]
