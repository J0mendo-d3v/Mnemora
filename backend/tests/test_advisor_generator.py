"""Unit tests for the deterministic rule-based dictamen generator (S7; D5)."""

from __future__ import annotations

import pytest

from advisor_support import (
    alternative,
    cite,
    context_item,
    context_package,
    profile,
    request_for,
)
from mnemora.advisor import AuthorityRequired, Confidence, Impact, InterventionLevel
from mnemora.advisor.generator import RuleBasedDictamenGenerator
from mnemora.advisor.models import compute_output_hash, dictamen_canonical_json
from mnemora.code_intel.freshness import FreshnessStatus
from mnemora.context_engine import ContextItemKind, ContextPackage

GENERATOR = RuleBasedDictamenGenerator()
CACHE_TITLE = "Adopt an external cache tier"


def _generate(request, package, profile_obj=None):  # type: ignore[no-untyped-def]
    return GENERATOR.generate(request, package, profile_obj or profile())


def _wal_package(*, uncertain: bool = True) -> ContextPackage:
    """Package where WAL memory supports, evidence opposes, uncertain fact is weak."""
    sections: dict[ContextItemKind, tuple] = {
        ContextItemKind.MEMORY: (
            context_item(ContextItemKind.MEMORY, "use sqlite wal journaling", 1.0),
        ),
        ContextItemKind.EVIDENCE: (
            context_item(
                ContextItemKind.EVIDENCE,
                "avoid sqlite wal journaling under write contention",
                0.8,
                memory_id="memory-2",
                version_id=None,
                source_ids=(),
                evidence_ids=("evidence-2",),
            ),
        ),
    }
    citations = (
        cite("c1", ContextItemKind.MEMORY, "memory-1"),
        cite("c2", ContextItemKind.EVIDENCE, "memory-2"),
    )
    if uncertain:
        sections[ContextItemKind.UNCERTAIN_FACT] = (
            context_item(
                ContextItemKind.UNCERTAIN_FACT,
                "sqlite wal journaling load profile is unmeasured",
                1.0,
                memory_id="memory-3",
                version_id=None,
                source_ids=(),
                evidence_ids=("evidence-3",),
            ),
        )
        citations += (cite("c3", ContextItemKind.UNCERTAIN_FACT, "memory-3"),)
    return context_package(sections, citations=citations)


def _two_alt_package(second_score: float) -> ContextPackage:
    """WAL leader package plus a second alternative with a controllable weight."""
    base = _wal_package()
    sections = dict(base.items_by_section)
    sections[ContextItemKind.MEMORY] = (
        *sections[ContextItemKind.MEMORY],
        context_item(
            ContextItemKind.MEMORY,
            "external cache tier warms reads",
            second_score,
            memory_id="memory-4",
        ),
    )
    citations = (*base.citations, cite("c4", ContextItemKind.MEMORY, "memory-4"))
    return context_package(sections, citations=citations)


def test_evidence_weight_combines_score_state_and_confidence_weights() -> None:
    request = request_for(alternatives=(alternative("a1"),))
    dictamen = _generate(request, _wal_package())

    evaluation = dictamen.alternatives_considered[0]
    assert evaluation.alternative_id == "a1"
    assert evaluation.supporting_evidence_refs == ("c1", "c3")
    assert evaluation.opposing_evidence_refs == ("c2",)
    # 1.0 * 1.0 * 1.0 (memory) + 1.0 * 0.4 * 0.75 (uncertain) - 0.8 * 1.0 * 0.75
    assert evaluation.score == pytest.approx(0.7)
    assert evaluation.risks == (
        "opposing evidence [c2]: avoid sqlite wal journaling under write contention",
        "uncertain evidence [c3]: sqlite wal journaling load profile is unmeasured",
    )


def test_low_confidence_provenance_halves_the_item_weight() -> None:
    package = context_package(
        {
            ContextItemKind.MEMORY: (
                context_item(
                    ContextItemKind.MEMORY,
                    "use sqlite wal journaling",
                    1.0,
                    version_id=None,
                    source_ids=(),
                    evidence_ids=(),
                ),
            ),
        },
        citations=(cite("c1", ContextItemKind.MEMORY, "memory-1"),),
    )
    request = request_for(alternatives=(alternative("a1"),))

    evaluation = _generate(request, package).alternatives_considered[0]

    assert evaluation.score == pytest.approx(0.5)
    assert evaluation.supporting_evidence_refs == ("c1",)
    assert evaluation.opposing_evidence_refs == ()


def test_margin_rule_recommends_leader_above_threshold() -> None:
    request = request_for(alternatives=(alternative("a1"), alternative("a2", CACHE_TITLE)))

    dictamen = _generate(request, _two_alt_package(0.5))

    assert [ev.score for ev in dictamen.alternatives_considered] == [
        pytest.approx(0.7),
        pytest.approx(0.5),
    ]
    assert dictamen.recommendation.startswith("recommend a1")


def test_margin_rule_withholds_recommendation_below_threshold() -> None:
    request = request_for(alternatives=(alternative("a1"), alternative("a2", CACHE_TITLE)))

    dictamen = _generate(request, _two_alt_package(0.62))

    assert dictamen.recommendation.startswith("insufficient evidence to recommend")
    assert "decisive margin between alternatives" in dictamen.recommendation


def _supporting_package(
    count: int,
    *,
    freshness: FreshnessStatus | None = None,
    opposing_score: float | None = None,
) -> ContextPackage:
    """Package with `count` active supporting memories and optional opposing evidence."""
    items = tuple(
        context_item(
            ContextItemKind.MEMORY,
            f"sqlite wal journaling note {index}",
            1.0,
            memory_id=f"memory-{index}",
            version_id=f"version-{index}",
            source_ids=(f"source-{index}",),
            evidence_ids=(f"evidence-{index}",),
            freshness=freshness,
        )
        for index in range(1, count + 1)
    )
    citations = tuple(
        cite(f"c{index}", ContextItemKind.MEMORY, f"memory-{index}")
        for index in range(1, count + 1)
    )
    sections: dict[ContextItemKind, tuple] = {ContextItemKind.MEMORY: items}
    if opposing_score is not None:
        sections[ContextItemKind.EVIDENCE] = (
            context_item(
                ContextItemKind.EVIDENCE,
                "do not use sqlite wal journaling in shared storage",
                opposing_score,
                memory_id="memory-9",
                version_id="version-9",
                source_ids=("source-9",),
                evidence_ids=("evidence-9",),
            ),
        )
        citations = (*citations, cite("c9", ContextItemKind.EVIDENCE, "memory-9"))
    return context_package(sections, citations=citations)


def test_high_confidence_needs_three_active_items_two_sources_and_fresh_context() -> None:
    request = request_for(alternatives=(alternative("a1"),))

    fresh = _generate(request, _supporting_package(3))
    stale = _generate(request, _supporting_package(3, freshness=FreshnessStatus.DEGRADED))
    opposed = _generate(request, _supporting_package(3, opposing_score=2.0))

    assert fresh.confidence is Confidence.HIGH
    assert stale.confidence is Confidence.MEDIUM
    assert opposed.confidence is Confidence.MEDIUM


def test_medium_confidence_with_two_active_supporting_items() -> None:
    request = request_for(alternatives=(alternative("a1"),))

    dictamen = _generate(request, _supporting_package(2))

    assert dictamen.confidence is Confidence.MEDIUM
    assert dictamen.recommendation.startswith("recommend a1")


def test_low_confidence_with_one_supporting_item_or_no_recommendation() -> None:
    request = request_for(alternatives=(alternative("a1"),))

    one = _generate(request, _supporting_package(1))
    empty = _generate(request, context_package({}))
    assert one.confidence is Confidence.LOW
    assert empty.confidence is Confidence.LOW


def test_objection_raised_when_opposing_weight_reaches_half_of_support() -> None:
    request = request_for(alternatives=(alternative("a1"),))

    objected = _generate(request, _supporting_package(1, opposing_score=0.5))
    mild = _generate(request, _supporting_package(1, opposing_score=0.4))

    assert objected.intervention_level is InterventionLevel.OBJECTION
    assert mild.intervention_level is InterventionLevel.OBSERVATION


def test_escalation_wins_over_objection_and_block_is_only_recommended_text() -> None:
    irreversible = request_for(alternatives=(alternative("a1"),), impact=Impact.IRREVERSIBLE)
    high = request_for(alternatives=(alternative("a1"),), impact=Impact.HIGH)
    low = request_for(alternatives=(alternative("a1"),), impact=Impact.LOW)
    package = _supporting_package(1, opposing_score=0.5)

    irreversible_dictamen = _generate(irreversible, package)
    high_dictamen = _generate(high, package)
    low_dictamen = _generate(low, package)

    assert irreversible_dictamen.intervention_level is InterventionLevel.ESCALATION
    assert "block recommended pending explicit user approval" in (
        irreversible_dictamen.recommendation
    )
    assert high_dictamen.intervention_level is InterventionLevel.ESCALATION
    assert "block recommended" not in high_dictamen.recommendation
    assert low_dictamen.intervention_level is InterventionLevel.OBJECTION
    assert "block recommended" not in low_dictamen.recommendation


def test_block_never_appears_for_security_without_objection_and_always_user() -> None:
    security = request_for(alternatives=(alternative("a1"),), impact=Impact.SECURITY)
    legal = request_for(alternatives=(alternative("a1"),), impact=Impact.LEGAL)

    blocked_impact = _generate(security, _supporting_package(1, opposing_score=0.5))
    clean = _generate(security, _supporting_package(3))
    legal_dictamen = _generate(legal, context_package({}))

    assert "block recommended pending explicit user approval" in blocked_impact.recommendation
    assert "block recommended" not in clean.recommendation
    assert clean.intervention_level is InterventionLevel.ESCALATION
    assert legal_dictamen.intervention_level is InterventionLevel.ESCALATION
    for dictamen in (blocked_impact, clean, legal_dictamen):
        assert dictamen.authority_required is AuthorityRequired.USER
        assert dictamen.intervention_level is not InterventionLevel.BLOCK


def test_no_alternatives_recommends_gathering_evidence_with_missing_kinds() -> None:
    request = request_for(alternatives=())
    package = context_package(
        {ContextItemKind.MEMORY: (context_item(ContextItemKind.MEMORY, "sqlite wal journaling"),)},
        citations=(cite("c1", ContextItemKind.MEMORY, "memory-1"),),
    )

    dictamen = _generate(request, package)

    assert dictamen.alternatives_considered == ()
    assert dictamen.recommendation.startswith("gather evidence before deciding")
    for missing in ("alternatives", "evidence", "constraint"):
        assert missing in dictamen.recommendation
    assert "supporting active evidence" not in dictamen.recommendation
    assert dictamen.confidence is Confidence.LOW


def test_empty_context_package_reports_insufficient_evidence_and_no_sources() -> None:
    request = request_for(alternatives=(alternative("a1"),))

    dictamen = _generate(request, context_package({}))

    assert dictamen.recommendation.startswith("insufficient evidence to recommend")
    for missing in (
        "active memory",
        "evidence",
        "constraint",
        "supporting active evidence",
        "decisive margin between alternatives",
    ):
        assert missing in dictamen.recommendation
    assert dictamen.evidence_and_sources == ()
    assert dictamen.context_and_constraints == "constraints: none; decisions: none"
    assert dictamen.alternatives_considered[0].score == 0.0


def test_same_inputs_yield_byte_identical_dictamen_and_output_hash() -> None:
    request = request_for(alternatives=(alternative("a1"), alternative("a2", CACHE_TITLE)))
    package = _two_alt_package(0.5)

    first = _generate(request, package)
    second = _generate(request, package)

    assert dictamen_canonical_json(first) == dictamen_canonical_json(second)
    assert compute_output_hash(first) == compute_output_hash(second)


def test_dictamen_exposes_s7_fields_and_traceability_from_inputs() -> None:
    package = context_package(
        {
            ContextItemKind.CONSTRAINT: (
                context_item(
                    ContextItemKind.CONSTRAINT,
                    "storage budget is fixed for this phase",
                    0.9,
                    memory_id="memory-10",
                ),
            ),
            ContextItemKind.MEMORY: (
                context_item(ContextItemKind.MEMORY, "use sqlite wal journaling", 1.0),
            ),
            ContextItemKind.DECISION: (
                context_item(
                    ContextItemKind.DECISION,
                    "decision: keep sqlite as the primary store",
                    0.7,
                    memory_id="memory-11",
                ),
            ),
        },
        citations=(
            cite("c0", ContextItemKind.CONSTRAINT, "memory-10"),
            cite("c1", ContextItemKind.MEMORY, "memory-1"),
            cite("c2", ContextItemKind.DECISION, "memory-11"),
        ),
    )
    request = request_for(alternatives=(alternative("a1"),))
    profile_obj = profile(profile_version=3)

    dictamen = _generate(request, package, profile_obj)

    assert dictamen.question == request.question
    assert dictamen.context_and_constraints == (
        "constraints: [c0] storage budget is fixed for this phase; "
        "decisions: [c2] decision: keep sqlite as the primary store"
    )
    assert dictamen.evidence_and_sources[0] == (
        "[c0] CONSTRAINT score=0.9000 weight=0.9000 memory=memory-10 version=version-1 "
        "sources=source-1 evidence=evidence-1"
    )
    assert (
        "[c1] MEMORY score=1.0000 weight=1.0000 memory=memory-1"
        in (dictamen.evidence_and_sources[1])
    )
    assert dictamen.evaluation_and_risks.startswith("a1: score=1.0000 supporting=1 opposing=0")
    assert dictamen.recommendation.startswith("recommend a1")
    assert dictamen.pip_version == 3
    assert dictamen.effective_config == profile_obj.model_dump(
        mode="json", exclude={"tenant_id", "project_id", "profile_version"}
    )
    assert dictamen.context_hash == package.context_hash
    assert dictamen.generator_id == "rule-based"
    assert dictamen.generator_version == "1"
    assert dictamen.authority_required is AuthorityRequired.USER
