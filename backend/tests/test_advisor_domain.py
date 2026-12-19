"""Domain tests for the advisor context and PIP extension (S6, S7, S9; D1, D5, D6)."""

import hashlib
import json

import pytest
from pydantic import ValidationError

from mnemora.advisor import (
    AdvisorRequest,
    AdvisorValidationError,
    Alternative,
    AlternativeEvaluation,
    AuthorityRequired,
    Confidence,
    DecisionOutcome,
    DecisionRecord,
    Dictamen,
    DictamenGenerator,
    EvidenceStance,
    Impact,
    InterventionLevel,
    VerdictEvidenceKind,
    VerdictEvidenceRef,
    VerdictRecord,
    VerdictStatus,
    compute_output_hash,
)
from mnemora.config.pip import AdvisorMode, ProjectProfile
from mnemora.context_engine import (
    DEFAULT_CONTEXT_BUDGET_BYTES,
    HARD_MAX_CONTEXT_BUDGET_BYTES,
    MIN_CONTEXT_BUDGET_BYTES,
    RrfParams,
)
from mnemora.memory.enums import MemoryState

S7_FIELDS = {
    "question",
    "context_and_constraints",
    "alternatives_considered",
    "evidence_and_sources",
    "evaluation_and_risks",
    "recommendation",
    "confidence",
    "authority_required",
}
DICTAMEN_EXTRA_FIELDS = {
    "intervention_level",
    "pip_version",
    "effective_config",
    "context_hash",
    "generator_id",
    "generator_version",
}
CONTEXT_HASH = "a" * 64


def _dictamen(**overrides: object) -> Dictamen:
    data: dict[str, object] = {
        "question": "Should we add a cache?",
        "context_and_constraints": "Memory says yes; constraints allow it.",
        "alternatives_considered": (
            AlternativeEvaluation(
                alternative_id="a1",
                supporting_evidence_refs=("memory-1",),
                opposing_evidence_refs=("memory-2",),
                score=0.75,
                risks=("stale entries",),
            ),
        ),
        "evidence_and_sources": ("memory-1", "memory-2"),
        "evaluation_and_risks": "a1 leads on evidence with moderate risk.",
        "recommendation": "Adopt a1 with a TTL.",
        "confidence": Confidence.MEDIUM,
        "pip_version": 1,
        "effective_config": {"advisor_mode": "assisted_decision"},
        "context_hash": CONTEXT_HASH,
        "generator_id": "rule-based",
        "generator_version": "1",
    }
    data.update(overrides)
    return Dictamen(**data)


def _verdict(**overrides: object) -> VerdictRecord:
    embedded = _dictamen()
    data: dict[str, object] = {
        "tenant_id": "default",
        "project_id": "proj-1",
        "question": "Should we add a cache?",
        "impact": Impact.LOW,
        "confidence": Confidence.MEDIUM,
        "intervention_level": InterventionLevel.OBSERVATION,
        "dictamen": embedded,
        "context_hash": CONTEXT_HASH,
        "pip_version": 1,
        "effective_config": {"advisor_mode": "assisted_decision"},
        "generator_id": "rule-based",
        "generator_version": "1",
        "output_hash": compute_output_hash(embedded),
    }
    data.update(overrides)
    return VerdictRecord(**data)


def test_advisor_enums_match_d5_and_d6() -> None:
    assert [item.value for item in Confidence] == ["LOW", "MEDIUM", "HIGH"]
    assert [item.value for item in InterventionLevel] == [
        "OBSERVATION",
        "OBJECTION",
        "BLOCK",
        "ESCALATION",
    ]
    assert [item.value for item in Impact] == [
        "LOW",
        "MEDIUM",
        "HIGH",
        "IRREVERSIBLE",
        "LEGAL",
        "PRIVACY",
        "SECURITY",
    ]
    assert [item.value for item in VerdictStatus] == [
        "PROPOSED",
        "ACCEPTED",
        "REJECTED",
        "SUPERSEDED",
    ]
    assert [item.value for item in DecisionOutcome] == ["ACCEPT", "REJECT"]
    assert [item.value for item in AuthorityRequired] == ["USER"]
    assert [item.value for item in VerdictEvidenceKind] == [
        "MEMORY",
        "MEMORY_VERSION",
        "CODE_SYMBOL",
        "EVENT",
    ]
    assert [item.value for item in EvidenceStance] == ["SUPPORTS", "OPPOSES", "CONTEXT"]


def test_typed_advisor_validation_error_is_a_value_error() -> None:
    assert issubclass(AdvisorValidationError, ValueError)


def test_confidence_verified_is_impossible() -> None:
    assert "VERIFIED" not in {item.value for item in Confidence}
    with pytest.raises(ValueError):
        Confidence("VERIFIED")
    with pytest.raises(ValidationError):
        _dictamen(confidence="VERIFIED")


def test_dictamen_has_exactly_s7_fields_plus_traceability_fields() -> None:
    assert set(Dictamen.model_fields) == S7_FIELDS | DICTAMEN_EXTRA_FIELDS
    dictamen = _dictamen()

    assert dictamen.authority_required is AuthorityRequired.USER
    assert dictamen.intervention_level is InterventionLevel.OBSERVATION
    assert dictamen.pip_version == 1
    assert dictamen.generator_id == "rule-based"
    assert dictamen.generator_version == "1"
    assert dictamen.effective_config["advisor_mode"] == "assisted_decision"


def test_dictamen_rejects_extra_fields_and_bad_hashes() -> None:
    with pytest.raises(ValidationError):
        Dictamen(**_dictamen().model_dump(), unexpected_field="x")
    with pytest.raises(ValidationError):
        _dictamen(context_hash="not-a-sha256")
    with pytest.raises(ValidationError):
        _dictamen(pip_version=0)
    with pytest.raises(ValidationError):
        _dictamen(authority_required="AUTONOMOUS")


def test_advisor_request_defaults_and_budget_bounds() -> None:
    request = AdvisorRequest(
        tenant_id="default",
        project_id="proj-1",
        question="Should we add a cache?",
        alternatives=(Alternative(id="a1", title="Cache", description="Add a bounded cache."),),
    )

    assert request.impact is Impact.LOW
    assert request.context_budget_bytes == DEFAULT_CONTEXT_BUDGET_BYTES
    assert request.alternatives[0].description == "Add a bounded cache."
    assert (
        AdvisorRequest(
            tenant_id="default",
            project_id="proj-1",
            question="q",
            context_budget_bytes=MIN_CONTEXT_BUDGET_BYTES,
        ).context_budget_bytes
        == MIN_CONTEXT_BUDGET_BYTES
    )
    assert (
        AdvisorRequest(
            tenant_id="default",
            project_id="proj-1",
            question="q",
            context_budget_bytes=HARD_MAX_CONTEXT_BUDGET_BYTES,
        ).context_budget_bytes
        == HARD_MAX_CONTEXT_BUDGET_BYTES
    )

    for budget in (MIN_CONTEXT_BUDGET_BYTES - 1, HARD_MAX_CONTEXT_BUDGET_BYTES + 1):
        with pytest.raises(ValidationError, match="context_budget_bytes"):
            AdvisorRequest(
                tenant_id="default",
                project_id="proj-1",
                question="q",
                context_budget_bytes=budget,
            )


def test_alternative_evaluation_requires_finite_score() -> None:
    evaluation = AlternativeEvaluation(
        alternative_id="a1",
        supporting_evidence_refs=("memory-1",),
        opposing_evidence_refs=(),
        score=0.5,
        risks=("risk",),
    )
    assert evaluation.supporting_evidence_refs == ("memory-1",)
    assert evaluation.risks == ("risk",)

    with pytest.raises(ValidationError):
        AlternativeEvaluation(alternative_id="a1", score=float("nan"))


def test_verdict_record_defaults_to_proposed_with_uuid_and_hash() -> None:
    verdict = _verdict()
    again = _verdict()

    assert verdict.status is VerdictStatus.PROPOSED
    assert verdict.id and verdict.id != again.id
    assert verdict.created_at.tzinfo is not None
    assert verdict.output_hash == compute_output_hash(verdict.dictamen)
    assert len(verdict.output_hash) == 64

    with pytest.raises(ValidationError):
        _verdict(output_hash="short")


def test_compute_output_hash_is_canonical_json_sha256_of_dictamen() -> None:
    dictamen = _dictamen()
    canonical = json.dumps(
        dictamen.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    expected = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    assert compute_output_hash(dictamen) == expected
    left = _dictamen(effective_config={"b": 2, "a": 1})
    right = _dictamen(effective_config={"a": 1, "b": 2})
    assert compute_output_hash(left) == compute_output_hash(right)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("confidence", Confidence.HIGH),
        ("intervention_level", InterventionLevel.ESCALATION),
        ("context_hash", "c" * 64),
        ("pip_version", 2),
        ("effective_config", {"advisor_mode": "other"}),
        ("generator_id", "other-generator"),
        ("generator_version", "2"),
    ],
)
def test_verdict_record_rejects_denormalized_field_disagreement(field: str, value: object) -> None:
    with pytest.raises(ValidationError, match=field):
        _verdict(**{field: value})


def test_verdict_record_rejects_output_hash_mismatch() -> None:
    with pytest.raises(ValidationError, match="output_hash"):
        _verdict(output_hash="c" * 64)


def test_parse_wrapper_translates_validation_errors_keeping_messages() -> None:
    bad_request = {
        "tenant_id": "default",
        "project_id": "proj-1",
        "question": "q",
        "context_budget_bytes": MIN_CONTEXT_BUDGET_BYTES - 1,
    }
    with pytest.raises(ValidationError, match="context_budget_bytes"):
        AdvisorRequest(**bad_request)
    with pytest.raises(AdvisorValidationError, match="context_budget_bytes"):
        AdvisorRequest.parse(bad_request)

    bad_dictamen = _dictamen().model_dump()
    bad_dictamen["context_hash"] = "short"
    with pytest.raises(ValidationError, match="context_hash"):
        Dictamen(**bad_dictamen)
    with pytest.raises(AdvisorValidationError, match="context_hash"):
        Dictamen.parse(bad_dictamen)


def test_verdict_evidence_ref_and_decision_record_defaults() -> None:
    ref = VerdictEvidenceRef(
        kind=VerdictEvidenceKind.MEMORY_VERSION,
        ref_id="version-1",
        memory_id="memory-1",
        stance=EvidenceStance.SUPPORTS,
        position=2,
    )
    decision = DecisionRecord(
        tenant_id="default",
        project_id="proj-1",
        verdict_id="verdict-1",
        outcome=DecisionOutcome.ACCEPT,
        reason="evidence is sufficient",
    )

    assert ref.position == 2
    assert ref.stance is EvidenceStance.SUPPORTS
    assert decision.decided_by == "local-user"
    assert decision.created_at.tzinfo is not None


def test_dictamen_generator_port_exposes_generate() -> None:
    assert hasattr(DictamenGenerator, "generate")


def test_project_profile_keeps_backward_compatible_defaults() -> None:
    profile = ProjectProfile(tenant_id="tenant-a", project_id="project-a")

    assert profile.profile_version == 1
    assert isinstance(profile.profile_version, int)
    assert profile.advisor_mode is AdvisorMode.ASSISTED
    assert profile.external_models_allowed is False
    assert profile.context_budget_bytes == DEFAULT_CONTEXT_BUDGET_BYTES
    assert profile.rrf == RrfParams()
    assert profile.rrf.k == 60
    assert profile.rrf.weights.lexical == 1.0
    assert profile.rrf.weights.semantic == 1.0
    assert profile.rrf.weights.code == 1.0
    assert profile.rrf.candidate_limit == 50
    assert profile.channels.lexical is True
    assert profile.channels.semantic is False
    assert profile.channels.code is True
    assert profile.default_state_filter is MemoryState.ACTIVE
    schema = ProjectProfile.model_json_schema()
    assert schema["properties"]["profile_version"]["type"] == "integer"


def test_project_profile_rejects_autonomous_mode_with_exact_message() -> None:
    with pytest.raises(ValidationError, match="autonomous_decision is not available in this phase"):
        ProjectProfile(
            tenant_id="tenant-a",
            project_id="project-a",
            advisor_mode=AdvisorMode.AUTONOMOUS,
        )


def test_project_profile_rejects_external_models_in_phase_four() -> None:
    with pytest.raises(
        ValidationError, match="external_models_allowed must be False in this phase"
    ):
        ProjectProfile(
            tenant_id="tenant-a",
            project_id="project-a",
            external_models_allowed=True,
        )


def test_project_profile_rejects_out_of_bounds_context_budget() -> None:
    for budget in (MIN_CONTEXT_BUDGET_BYTES - 1, HARD_MAX_CONTEXT_BUDGET_BYTES + 1):
        with pytest.raises(ValidationError, match="context_budget_bytes"):
            ProjectProfile(
                tenant_id="tenant-a",
                project_id="project-a",
                context_budget_bytes=budget,
            )
