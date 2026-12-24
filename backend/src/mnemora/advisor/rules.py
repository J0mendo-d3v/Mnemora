"""Deterministic advisor rules for scoring, confidence and intervention (S7; D5).

Every rule here is a pure function of its inputs so the same request, context
package and profile always yield a byte-identical dictamen.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from mnemora.advisor.enums import (
    Confidence,
    EvidenceStance,
    Impact,
    InterventionLevel,
    VerdictEvidenceKind,
)
from mnemora.advisor.errors import AdvisorValidationError
from mnemora.advisor.models import (
    AdvisorRequest,
    Alternative,
    AlternativeEvaluation,
    Dictamen,
    VerdictEvidenceRef,
)
from mnemora.code_intel.freshness import FreshnessStatus
from mnemora.config.pip import AdvisorMode, ProjectProfile
from mnemora.context_engine.enums import ContextItemKind
from mnemora.context_engine.models import ContextItem, ContextPackage

GENERATOR_ID = "rule-based"
GENERATOR_VERSION = "1"
ADVISOR_ACTOR = "advisor-service"
REASON_MAX_LENGTH = 1000
EVIDENCE_TEXT_LIMIT = 200

STATE_WEIGHT_ACTIVE = 1.0
STATE_WEIGHT_UNCERTAIN = 0.4
CONFIDENCE_WEIGHT_LOW = 0.5
CONFIDENCE_WEIGHT_MEDIUM = 0.75
CONFIDENCE_WEIGHT_HIGH = 1.0

MARGIN_RATIO = 0.15
OBJECTION_RATIO = 0.5
HIGH_SUPPORTING_ITEMS = 3
HIGH_MIN_SOURCES = 2
MEDIUM_SUPPORTING_ITEMS = 2

ESCALATING_IMPACTS = frozenset(
    {Impact.HIGH, Impact.IRREVERSIBLE, Impact.LEGAL, Impact.PRIVACY, Impact.SECURITY}
)
BLOCK_RECOMMENDED_IMPACTS = frozenset({Impact.IRREVERSIBLE, Impact.SECURITY})

INSUFFICIENT_RECOMMENDATION = "insufficient evidence to recommend"
GATHER_EVIDENCE_RECOMMENDATION = "gather evidence before deciding"
BLOCK_RECOMMENDATION_NOTE = "block recommended pending explicit user approval"

SECTION_ORDER: tuple[ContextItemKind, ...] = (
    ContextItemKind.CONSTRAINT,
    ContextItemKind.MEMORY,
    ContextItemKind.EVIDENCE,
    ContextItemKind.CODE_SYMBOL,
    ContextItemKind.DECISION,
    ContextItemKind.UNCERTAIN_FACT,
)

_TOKEN_PATTERN = re.compile(r"[^\W_]+")
_MIN_TERM_LENGTH = 3
_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "into",
        "are",
        "was",
        "were",
        "have",
        "has",
        "should",
        "would",
        "could",
        "will",
        "but",
        "not",
        "all",
        "any",
        "our",
        "todo",
        "para",
        "pero",
        "como",
        "cada",
        "sobre",
    }
)
_OPPOSING_MARKERS = frozenset(
    {
        "not",
        "never",
        "avoid",
        "avoided",
        "prohibited",
        "forbidden",
        "reject",
        "rejected",
        "denied",
        "disallow",
        "disallowed",
        "without",
        "against",
        "contrary",
        "no",
        "sin",
        "evitar",
        "prohibido",
        "prohibida",
        "nunca",
        "rechazar",
        "rechazado",
    }
)


def sha256_text(text: str) -> str:
    """Return the hex sha256 of a UTF-8 string."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def tokenize(text: str) -> tuple[str, ...]:
    """Split text into lowercase alphanumeric tokens."""
    return tuple(_TOKEN_PATTERN.findall(text.lower()))


def alternative_terms(alternative: Alternative) -> tuple[str, ...]:
    """Return the ordered unique matching terms of one caller alternative."""
    terms: list[str] = []
    for token in tokenize(f"{alternative.title} {alternative.description}"):
        if len(token) < _MIN_TERM_LENGTH or token in _STOPWORDS or token in terms:
            continue
        terms.append(token)
    return tuple(terms)


def item_terms(item: ContextItem) -> frozenset[str]:
    """Return the token set of one context item text."""
    return frozenset(tokenize(item.text))


def state_weight(item: ContextItem) -> float:
    """ACTIVE evidence weighs 1.0; UNCERTAIN facts weigh 0.4 (D5)."""
    if item.kind is ContextItemKind.UNCERTAIN_FACT:
        return STATE_WEIGHT_UNCERTAIN
    return STATE_WEIGHT_ACTIVE


def memory_confidence_weight(item: ContextItem) -> float:
    """Derive the memory confidence weight from provenance completeness."""
    provenance = item.provenance
    if provenance.code_symbol_id is not None or (provenance.source_ids and provenance.evidence_ids):
        return CONFIDENCE_WEIGHT_HIGH
    if provenance.source_ids or provenance.evidence_ids or provenance.version_id:
        return CONFIDENCE_WEIGHT_MEDIUM
    return CONFIDENCE_WEIGHT_LOW


def evidence_weight(item: ContextItem) -> float:
    """Evidence weight = item score x state weight x memory confidence weight."""
    return round(item.score * state_weight(item) * memory_confidence_weight(item), 6)


def item_polarity(item: ContextItem) -> EvidenceStance:
    """Constraints oppose; other items oppose when they carry a negation marker."""
    if item.kind is ContextItemKind.CONSTRAINT:
        return EvidenceStance.OPPOSES
    if item_terms(item) & _OPPOSING_MARKERS:
        return EvidenceStance.OPPOSES
    return EvidenceStance.SUPPORTS


def _normalize_match(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    stripped = "".join(char for char in decomposed if not unicodedata.combining(char))
    return re.sub(r"\s+", " ", stripped).strip()


def applies_to_hits(terms: Sequence[str], alternative: Alternative) -> bool:
    """True when any constraint scope term hits the alternative or its id."""
    haystack = _normalize_match(f"{alternative.id} {alternative.title} {alternative.description}")
    for term in terms:
        normalized = _normalize_match(term)
        if not normalized:
            continue
        pattern = rf"(?<!\w){re.escape(normalized)}(?!\w)"
        if re.search(pattern, haystack):
            return True
    return False


def describe_provenance(item: ContextItem) -> str:
    """Render one item provenance as a deterministic citation suffix."""
    provenance = item.provenance
    parts: list[str] = []
    if provenance.memory_id is not None:
        parts.append(f"memory={provenance.memory_id}")
    if provenance.version_id is not None:
        parts.append(f"version={provenance.version_id}")
    if provenance.source_ids:
        parts.append("sources=" + ",".join(provenance.source_ids))
    if provenance.evidence_ids:
        parts.append("evidence=" + ",".join(provenance.evidence_ids))
    if provenance.event_id is not None:
        parts.append(f"event={provenance.event_id}")
    if provenance.code_symbol_id is not None:
        parts.append(f"symbol={provenance.code_symbol_id}")
    if provenance.path is not None:
        parts.append(f"path={provenance.path}")
    if provenance.freshness is not None:
        parts.append(f"freshness={provenance.freshness.value}")
    return " ".join(parts) or "no-provenance"


EVIDENCE_SECTIONS: tuple[ContextItemKind, ...] = (
    ContextItemKind.CONSTRAINT,
    ContextItemKind.MEMORY,
    ContextItemKind.EVIDENCE,
    ContextItemKind.CODE_SYMBOL,
    ContextItemKind.UNCERTAIN_FACT,
)


def _item_identifiers(item: ContextItem) -> set[str]:
    provenance = item.provenance
    values = [
        provenance.memory_id,
        provenance.version_id,
        provenance.event_id,
        provenance.code_symbol_id,
        provenance.path,
        *provenance.source_ids,
        *provenance.evidence_ids,
    ]
    return {value for value in values if value}


def citation_ids(package: ContextPackage) -> dict[tuple[ContextItemKind, int], str]:
    """Resolve one citation id per packaged item, deterministically."""
    resolved: dict[tuple[ContextItemKind, int], str] = {}
    for kind in SECTION_ORDER:
        items = package.items_by_section.get(kind, ())
        same_kind = [citation for citation in package.citations if citation.kind is kind]
        for index, item in enumerate(items):
            identifiers = _item_identifiers(item)
            chosen: str | None = None
            for citation in same_kind:
                if citation.label in identifiers or (
                    citation.locator is not None and citation.locator in identifiers
                ):
                    chosen = citation.citation_id
                    break
            if chosen is None and index < len(same_kind):
                chosen = same_kind[index].citation_id
            if chosen is None:
                chosen = (
                    item.provenance.memory_id
                    or item.provenance.code_symbol_id
                    or item.provenance.event_id
                    or item.provenance.version_id
                    or f"{kind.value.lower()}-{index}"
                )
            resolved[(kind, index)] = chosen
    return resolved


@dataclass(frozen=True)
class AlternativeEvidence:
    evaluation: AlternativeEvaluation
    supporting_weight: float
    opposing_weight: float
    active_supporting_refs: tuple[str, ...]
    uncertain_supporting_refs: tuple[str, ...]
    opposing_weights: tuple[float, ...]
    source_ids: tuple[str, ...]
    vetoed: bool = False

    @property
    def alternative_id(self) -> str:
        return self.evaluation.alternative_id


def _supporting_sources(items: Sequence[ContextItem]) -> tuple[str, ...]:
    """Distinct session origins backing active supporting items."""
    sources: list[str] = []
    for item in items:
        provenance = item.provenance
        fallback = (
            provenance.memory_id,
            provenance.code_symbol_id,
            provenance.event_id,
            provenance.version_id,
        )
        values = (
            provenance.origin_keys
            or provenance.source_ids
            or tuple(value for value in fallback if value is not None)
        )
        for value in values:
            if value is not None and value not in sources:
                sources.append(value)
    return tuple(sources)


def evaluate_alternative(
    alternative: Alternative,
    package: ContextPackage,
    resolved: dict[tuple[ContextItemKind, int], str],
) -> AlternativeEvidence:
    """Match one alternative against package evidence by term overlap and constraint scope."""
    terms = set(alternative_terms(alternative))
    supporting: list[tuple[str, ContextItem]] = []
    opposing: list[tuple[str, ContextItem, bool]] = []
    for kind in EVIDENCE_SECTIONS:
        for index, item in enumerate(package.items_by_section.get(kind, ())):
            ref = resolved[(kind, index)]
            if kind is ContextItemKind.CONSTRAINT:
                if item.applies_to:
                    matched = applies_to_hits(item.applies_to, alternative)
                    veto = matched
                else:
                    matched = bool(terms and item_terms(item) & terms)
                    veto = False
                if matched:
                    opposing.append((ref, item, veto))
                continue
            if not terms or not (item_terms(item) & terms):
                continue
            if item_polarity(item) is EvidenceStance.OPPOSES:
                opposing.append((ref, item, False))
            else:
                supporting.append((ref, item))

    active_support = [
        pair for pair in supporting if pair[1].kind is not ContextItemKind.UNCERTAIN_FACT
    ]
    uncertain_support = [
        pair for pair in supporting if pair[1].kind is ContextItemKind.UNCERTAIN_FACT
    ]
    supporting_weight = round(sum(evidence_weight(item) for _, item in supporting), 6)
    opposing_weights = tuple(evidence_weight(item) for _, item, _ in opposing)
    opposing_weight = round(sum(opposing_weights), 6)
    score = round(supporting_weight - opposing_weight, 6)
    vetoed = any(veto for _, _, veto in opposing)

    risks: list[str] = []
    for ref, item, veto in opposing:
        if veto:
            memory_id = item.provenance.memory_id or ref
            risks.append(
                f"vetoed by constraint [{ref}] memory={memory_id}: "
                f"{item.text[:EVIDENCE_TEXT_LIMIT]}"
            )
        else:
            risks.append(f"opposing evidence [{ref}]: {item.text[:EVIDENCE_TEXT_LIMIT]}")
    risks.extend(
        f"uncertain evidence [{ref}]: {item.text[:EVIDENCE_TEXT_LIMIT]}"
        for ref, item in uncertain_support
    )
    if not supporting:
        risks.append("no supporting evidence found")

    evaluation = AlternativeEvaluation(
        alternative_id=alternative.id,
        supporting_evidence_refs=tuple(ref for ref, _ in supporting),
        opposing_evidence_refs=tuple(ref for ref, _, _ in opposing),
        score=score,
        risks=tuple(risks),
    )
    return AlternativeEvidence(
        evaluation=evaluation,
        supporting_weight=supporting_weight,
        opposing_weight=opposing_weight,
        active_supporting_refs=tuple(ref for ref, _ in active_support),
        uncertain_supporting_refs=tuple(ref for ref, _ in uncertain_support),
        opposing_weights=opposing_weights,
        source_ids=_supporting_sources([item for _, item in active_support]),
        vetoed=vetoed,
    )


def rank_alternatives(
    evaluations: Sequence[AlternativeEvidence],
) -> tuple[AlternativeEvidence, ...]:
    """Rank eligible alternatives by descending score, keeping caller order on ties."""
    eligible = [entry for entry in evaluations if not entry.vetoed]
    return tuple(sorted(eligible, key=lambda entry: -entry.evaluation.score))


def margin_satisfied(
    leader: AlternativeEvidence | None, runner: AlternativeEvidence | None
) -> bool:
    """Leader margin over the runner-up is at least 15% of the leader score."""
    if leader is None:
        return False
    leader_score = leader.evaluation.score
    if leader_score <= 0:
        return False
    runner_score = 0.0 if runner is None else runner.evaluation.score
    return (leader_score - runner_score) >= MARGIN_RATIO * leader_score


def objection_raised(leader: AlternativeEvidence | None) -> bool:
    """Objection when opposing weight reaches half of the leader support."""
    if leader is None or leader.supporting_weight <= 0:
        return False
    return leader.opposing_weight >= OBJECTION_RATIO * leader.supporting_weight


def decide_intervention(impact: Impact, *, objection: bool) -> InterventionLevel:
    """Escalation wins over objection; the Advisor never emits BLOCK."""
    if impact in ESCALATING_IMPACTS:
        return InterventionLevel.ESCALATION
    if objection:
        return InterventionLevel.OBJECTION
    return InterventionLevel.OBSERVATION


def context_is_fresh(package: ContextPackage) -> bool:
    """Fresh when every packaged item is unmarked or SYNCED."""
    for kind in SECTION_ORDER:
        for item in package.items_by_section.get(kind, ()):
            freshness = item.provenance.freshness
            if freshness is not None and freshness is not FreshnessStatus.SYNCED:
                return False
    return True


def high_confidence_supported(leader: AlternativeEvidence, package: ContextPackage) -> bool:
    """HIGH also needs two sources, no heavy opponent and fresh context."""
    if leader.uncertain_supporting_refs:
        return False
    if len(leader.source_ids) < HIGH_MIN_SOURCES:
        return False
    max_opposing = max(leader.opposing_weights, default=0.0)
    if max_opposing > OBJECTION_RATIO * leader.supporting_weight:
        return False
    return context_is_fresh(package)


def decide_confidence(
    leader: AlternativeEvidence | None, *, recommended: bool, package: ContextPackage
) -> Confidence:
    """LOW by default; MEDIUM needs two active items, HIGH needs three plus checks."""
    if leader is None or not recommended:
        return Confidence.LOW
    active = len(leader.active_supporting_refs)
    if active >= HIGH_SUPPORTING_ITEMS and high_confidence_supported(leader, package):
        return Confidence.HIGH
    if active >= MEDIUM_SUPPORTING_ITEMS:
        return Confidence.MEDIUM
    return Confidence.LOW


def missing_evidence_kinds(
    request: AdvisorRequest,
    package: ContextPackage,
    leader: AlternativeEvidence | None,
    *,
    has_margin: bool,
) -> tuple[str, ...]:
    """List the evidence kinds absent from the package or the comparison."""
    missing: list[str] = []
    if not request.alternatives:
        missing.append("alternatives")
    if not package.items_by_section.get(ContextItemKind.MEMORY):
        missing.append("active memory")
    if not package.items_by_section.get(ContextItemKind.EVIDENCE):
        missing.append("evidence")
    if not package.items_by_section.get(ContextItemKind.CONSTRAINT):
        missing.append("constraint")
    if request.alternatives:
        if leader is None or not leader.active_supporting_refs:
            missing.append("supporting active evidence")
        if not has_margin:
            missing.append("decisive margin between alternatives")
    return tuple(missing)


def build_recommendation(
    leader: AlternativeEvidence | None,
    *,
    has_alternatives: bool,
    recommended: bool,
    missing: tuple[str, ...],
    block_recommended: bool,
) -> str:
    """Render the observable recommendation text of the dictamen."""
    if not has_alternatives:
        return f"{GATHER_EVIDENCE_RECOMMENDATION}; missing evidence: {', '.join(missing)}"
    if not recommended or leader is None:
        return f"{INSUFFICIENT_RECOMMENDATION}; missing evidence: {', '.join(missing)}"
    text = f"recommend {leader.alternative_id} (score {leader.evaluation.score:.4f})"
    if block_recommended:
        text = f"{text}; {BLOCK_RECOMMENDATION_NOTE}"
    return text


def summarize_context(
    package: ContextPackage, resolved: dict[tuple[ContextItemKind, int], str]
) -> str:
    """Summarize CONSTRAINT and DECISION sections with their citation ids."""
    constraints = [
        f"[{resolved[(ContextItemKind.CONSTRAINT, index)]}] {item.text}"
        for index, item in enumerate(package.items_by_section.get(ContextItemKind.CONSTRAINT, ()))
    ]
    decisions = [
        f"[{resolved[(ContextItemKind.DECISION, index)]}] {item.text}"
        for index, item in enumerate(package.items_by_section.get(ContextItemKind.DECISION, ()))
    ]
    return (
        f"constraints: {'; '.join(constraints) or 'none'}; "
        f"decisions: {'; '.join(decisions) or 'none'}"
    )


def evidence_and_sources_lines(
    package: ContextPackage, resolved: dict[tuple[ContextItemKind, int], str]
) -> tuple[str, ...]:
    """Render every packaged item with its citation id and provenance."""
    lines: list[str] = []
    for kind in SECTION_ORDER:
        for index, item in enumerate(package.items_by_section.get(kind, ())):
            citation = resolved[(kind, index)]
            lines.append(
                f"[{citation}] {kind.value} score={item.score:.4f} "
                f"weight={evidence_weight(item):.4f} {describe_provenance(item)}"
            )
    return tuple(lines)


def evaluation_summary(evaluations: Sequence[AlternativeEvidence], package: ContextPackage) -> str:
    """Summarize per-alternative scores, uncertainty and truncation."""
    parts = [
        f"{entry.alternative_id}: score={entry.evaluation.score:.4f} "
        f"supporting={len(entry.evaluation.supporting_evidence_refs)} "
        f"opposing={len(entry.evaluation.opposing_evidence_refs)}"
        for entry in evaluations
    ]
    uncertain = len(package.items_by_section.get(ContextItemKind.UNCERTAIN_FACT, ()))
    if uncertain:
        parts.append(f"uncertain items: {uncertain}")
    if package.budget.truncated:
        sections = ",".join(kind.value for kind in package.budget.truncated_sections) or "none"
        parts.append(f"context truncated sections: {sections}")
    return "; ".join(parts) if parts else "no alternatives evaluated"


def _evidence_identity(item: ContextItem, citation: str) -> tuple[VerdictEvidenceKind, str]:
    provenance = item.provenance
    if item.kind is ContextItemKind.CODE_SYMBOL or provenance.code_symbol_id is not None:
        return VerdictEvidenceKind.CODE_SYMBOL, provenance.code_symbol_id or citation
    if provenance.memory_id is not None:
        return VerdictEvidenceKind.MEMORY, provenance.memory_id
    if provenance.event_id is not None:
        return VerdictEvidenceKind.EVENT, provenance.event_id
    return VerdictEvidenceKind.MEMORY, citation


def evidence_refs_for(
    package: ContextPackage,
    dictamen: Dictamen,
    resolved: dict[tuple[ContextItemKind, int], str],
) -> tuple[VerdictEvidenceRef, ...]:
    """Build deduplicated traceability rows in package order (R3-003).

    Rows are deduplicated by (kind, ref_id), keeping the first occurrence in
    package order. Conflicting stances for one reference merge with
    OPPOSES > SUPPORTS > CONTEXT precedence.
    """
    precedence = {
        EvidenceStance.CONTEXT: 0,
        EvidenceStance.SUPPORTS: 1,
        EvidenceStance.OPPOSES: 2,
    }
    stances: dict[str, EvidenceStance] = {}
    for evaluation in dictamen.alternatives_considered:
        for ref in evaluation.supporting_evidence_refs:
            stances.setdefault(ref, EvidenceStance.SUPPORTS)
        for ref in evaluation.opposing_evidence_refs:
            stances[ref] = EvidenceStance.OPPOSES
    refs: list[VerdictEvidenceRef] = []
    indexed: dict[tuple[VerdictEvidenceKind, str], int] = {}
    for kind in SECTION_ORDER:
        for index, item in enumerate(package.items_by_section.get(kind, ())):
            citation = resolved[(kind, index)]
            evidence_kind, ref_id = _evidence_identity(item, citation)
            stance = stances.get(citation, EvidenceStance.CONTEXT)
            key = (evidence_kind, ref_id)
            existing_index = indexed.get(key)
            if existing_index is None:
                indexed[key] = len(refs)
                refs.append(
                    VerdictEvidenceRef(
                        kind=evidence_kind,
                        ref_id=ref_id,
                        memory_id=item.provenance.memory_id,
                        stance=stance,
                    )
                )
                continue
            existing = refs[existing_index]
            if precedence[stance] > precedence[existing.stance]:
                refs[existing_index] = existing.model_copy(update={"stance": stance})
    return tuple(refs)


def effective_config(profile: ProjectProfile) -> dict[str, object]:
    """Copy the profile configuration carried by a dictamen and verdict."""
    payload = profile.model_dump(
        mode="json", exclude={"tenant_id", "project_id", "profile_version"}
    )
    return {str(key): value for key, value in payload.items()}


def default_profile(tenant_id: str, project_id: str) -> ProjectProfile:
    """Return the built-in assisted profile used when none is persisted."""
    return ProjectProfile(tenant_id=tenant_id, project_id=project_id)


def ensure_profile_allowed(profile: ProjectProfile) -> None:
    """Reject autonomous or external-model profiles in this phase (D1, D7)."""
    if profile.advisor_mode is AdvisorMode.AUTONOMOUS:
        raise AdvisorValidationError("autonomous_decision is not available in this phase")
    if profile.external_models_allowed:
        raise AdvisorValidationError("external_models_allowed must be False in this phase")


def revalidate_request(request: AdvisorRequest) -> AdvisorRequest:
    """Re-run request validation so trust boundaries raise typed errors."""
    return AdvisorRequest.parse(request.model_dump())
