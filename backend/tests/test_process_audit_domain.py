"""Domain tests for the process auditor models, bounds and lifecycle (S2, S9, S19)."""

from __future__ import annotations

import re
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from mnemora.process_audit import (
    BACKOFF_SCHEDULE_SECONDS,
    DEFAULT_PAGE_SIZE,
    ESCALATION_REPEAT_THRESHOLD,
    FINDING_CLASSES_PROTECTED,
    MAX_EVIDENCE_REFS,
    MAX_FINDINGS_PER_PROJECT,
    MAX_KEY_LENGTH,
    MAX_LOCATION_LENGTH,
    MAX_PAGE_SIZE,
    MAX_PENDING_DISPLAY_ITEMS,
    MAX_PENDING_UNCHANGED_REPEATS,
    MAX_RULE_ID_LENGTH,
    MAX_WARNINGS_PER_SESSION,
    RULE_ID_PATTERN,
    ActorKind,
    EvidenceKind,
    FindingClass,
    FindingConfidence,
    FindingInput,
    FindingSeverity,
    FindingStatus,
    IllegalTransitionError,
    LifecycleEvent,
    PendingItemInput,
    PendingSource,
    ProcessAuditLimitError,
    ProcessAuditValidationError,
    escalation_rule_id,
    stable_key_for,
    validate_transition,
)
from process_audit_support import finding_input_data, pending_input_data

PROTECTED = (FindingClass.SECURITY, FindingClass.UNVERIFIED_CLAIM, FindingClass.PENDING_ITEM)


def test_closed_enums_match_the_specification() -> None:
    assert {item.value for item in FindingSeverity} == {"blocker", "major", "minor"}
    assert {item.value for item in FindingConfidence} == {"high", "medium", "low"}
    assert {item.value for item in FindingStatus} == {
        "open",
        "acknowledged",
        "corrected",
        "waived",
        "disproven",
        "expired",
    }
    assert {item.value for item in ActorKind} == {"orchestrator", "check", "person", "model"}
    assert {item.value for item in PendingSource} == {
        "advisory",
        "deferred_hardening",
        "unapplied_migration",
        "needed_restart",
        "open_question",
    }
    assert FindingClass.SECURITY in FINDING_CLASSES_PROTECTED
    assert FindingClass.UNVERIFIED_CLAIM in FINDING_CLASSES_PROTECTED
    assert FindingClass.PENDING_ITEM in FINDING_CLASSES_PROTECTED
    assert FindingClass.PROCESS not in FINDING_CLASSES_PROTECTED


def test_declared_bounds_are_documented_constants() -> None:
    assert MAX_EVIDENCE_REFS == 8
    assert MAX_KEY_LENGTH == 210
    assert MAX_RULE_ID_LENGTH == 48
    assert MAX_LOCATION_LENGTH == 240
    assert MAX_FINDINGS_PER_PROJECT == 200
    assert DEFAULT_PAGE_SIZE == 20
    assert MAX_PAGE_SIZE == 50
    assert MAX_WARNINGS_PER_SESSION == 5
    assert ESCALATION_REPEAT_THRESHOLD == 6
    assert BACKOFF_SCHEDULE_SECONDS == (3600, 7200, 14400, 28800, 57600)
    assert MAX_PENDING_UNCHANGED_REPEATS == 6
    assert MAX_PENDING_DISPLAY_ITEMS == 5


def test_finding_input_builds_a_stable_key_from_rule_and_location() -> None:
    item = FindingInput.parse(finding_input_data())
    assert item.stable_key == "coverage.missing_status#odd/tasks/process-auditor.md"
    assert item.specification_ids == ("S3", "S19")
    assert item.evidence_refs[0].kind is EvidenceKind.TASK
    assert stable_key_for("rule.id", "path/to/file.py") == "rule.id#path/to/file.py"


def test_stable_key_is_unambiguous_when_rule_and_location_contain_colons() -> None:
    left = FindingInput.parse(finding_input_data(rule_id="a:b", location="c"))
    right = FindingInput.parse(finding_input_data(rule_id="a", location="b:c"))

    assert stable_key_for("a:b", "c") != stable_key_for("a", "b:c")
    assert left.stable_key != right.stable_key
    assert left.stable_key == stable_key_for("a:b", "c")
    assert right.stable_key == stable_key_for("a", "b:c")


def test_finding_input_requires_at_least_one_evidence_reference() -> None:
    with pytest.raises(ProcessAuditValidationError, match="evidence"):
        FindingInput.parse(finding_input_data(evidence_refs=[]))
    with pytest.raises(ValidationError):
        FindingInput(**finding_input_data(evidence_refs=[]))


def test_finding_input_rejects_more_evidence_references_than_the_bound() -> None:
    refs = [{"kind": "task", "ref": f"odd/tasks/item-{index}.md"} for index in range(9)]
    assert MAX_EVIDENCE_REFS == 8
    with pytest.raises(ProcessAuditLimitError):
        FindingInput.parse(finding_input_data(evidence_refs=refs))
    accepted = FindingInput.parse(finding_input_data(evidence_refs=refs[:8]))
    assert len(accepted.evidence_refs) == 8


def test_finding_input_rejects_content_text_in_evidence_references() -> None:
    for bad_ref in (
        "this is content text with spaces",
        "line\nbreak",
        "x" * 257,
        "",
    ):
        with pytest.raises(ProcessAuditValidationError):
            FindingInput.parse(finding_input_data(evidence_refs=[{"kind": "task", "ref": bad_ref}]))
    with pytest.raises(ProcessAuditValidationError):
        FindingInput.parse(finding_input_data(evidence_refs=[{"kind": "conversation", "ref": "x"}]))


def test_finding_input_rejects_key_longer_than_the_bound() -> None:
    long_rule = "r" * MAX_RULE_ID_LENGTH
    location = "a" * 180
    assert len(long_rule) + 1 + len(location) > MAX_KEY_LENGTH
    with pytest.raises(ProcessAuditLimitError):
        FindingInput.parse(finding_input_data(rule_id=long_rule, location=location))


def test_finding_input_bounds_specification_ids() -> None:
    with pytest.raises(ProcessAuditLimitError):
        FindingInput.parse(finding_input_data(specification_ids=[f"S{i}" for i in range(17)]))
    with pytest.raises(ProcessAuditValidationError):
        FindingInput.parse(finding_input_data(specification_ids=["has space"]))
    with pytest.raises(ProcessAuditValidationError):
        FindingInput.parse(finding_input_data(severity="critical"))
    with pytest.raises(ProcessAuditValidationError):
        FindingInput.parse(finding_input_data(confidence="certain"))
    with pytest.raises(ProcessAuditValidationError):
        FindingInput.parse(finding_input_data(finding_class="opinion"))
    with pytest.raises(ProcessAuditValidationError):
        FindingInput.parse(finding_input_data(rule_id="Not A Rule"))
    with pytest.raises(ProcessAuditValidationError):
        FindingInput.parse(finding_input_data(location="has space"))


def test_finding_input_normalizes_aware_timestamps() -> None:
    item = FindingInput.parse(
        finding_input_data(expires_at=datetime(2026, 2, 4, 14, 0, tzinfo=UTC))
    )
    assert item.expires_at == datetime(2026, 2, 4, 14, 0, tzinfo=UTC)
    with pytest.raises(ProcessAuditValidationError):
        FindingInput.parse(finding_input_data(expires_at=datetime(2026, 2, 4, 14, 0)))


def test_lifecycle_table_allows_and_rejects_transitions() -> None:
    def allowed(**overrides: object) -> bool:
        kwargs: dict[str, object] = {
            "finding_class": FindingClass.PROCESS,
            "from_status": FindingStatus.OPEN,
            "to_status": FindingStatus.ACKNOWLEDGED,
            "actor_kind": ActorKind.ORCHESTRATOR,
            "reason": "",
            "evidence_ref": None,
        }
        kwargs.update(overrides)
        validate_transition(**kwargs)  # type: ignore[arg-type]
        return True

    assert allowed(to_status=FindingStatus.ACKNOWLEDGED, actor_kind=ActorKind.PERSON)
    assert allowed(
        to_status=FindingStatus.CORRECTED,
        actor_kind=ActorKind.CHECK,
        evidence_ref="test:tests/test_x.py",
    )
    assert allowed(
        to_status=FindingStatus.CORRECTED,
        actor_kind=ActorKind.ORCHESTRATOR,
        evidence_ref="commit:abc123",
    )
    assert allowed(
        to_status=FindingStatus.WAIVED,
        actor_kind=ActorKind.PERSON,
        reason="accepted risk",
    )
    assert allowed(
        to_status=FindingStatus.DISPROVEN,
        actor_kind=ActorKind.CHECK,
        evidence_ref="record:contradiction",
    )
    assert allowed(to_status=FindingStatus.EXPIRED, actor_kind=ActorKind.CHECK)
    assert allowed(
        from_status=FindingStatus.CORRECTED,
        to_status=FindingStatus.OPEN,
        actor_kind=ActorKind.CHECK,
    )
    assert allowed(
        from_status=FindingStatus.ACKNOWLEDGED,
        to_status=FindingStatus.OPEN,
        actor_kind=ActorKind.ORCHESTRATOR,
    )

    for overrides in (
        {"from_status": FindingStatus.EXPIRED, "to_status": FindingStatus.OPEN},
        {"from_status": FindingStatus.WAIVED, "to_status": FindingStatus.CORRECTED},
        {"from_status": FindingStatus.DISPROVEN, "to_status": FindingStatus.WAIVED},
        {"from_status": FindingStatus.CORRECTED, "to_status": FindingStatus.ACKNOWLEDGED},
        {"to_status": FindingStatus.OPEN},
    ):
        with pytest.raises(IllegalTransitionError):
            allowed(**overrides)


def test_lifecycle_requires_evidence_for_corrected_and_actors() -> None:
    base: dict[str, object] = {
        "finding_class": FindingClass.PROCESS,
        "from_status": FindingStatus.OPEN,
        "to_status": FindingStatus.CORRECTED,
        "actor_kind": ActorKind.CHECK,
        "reason": "",
        "evidence_ref": "test:tests/test_x.py",
    }
    for overrides in (
        {"actor_kind": ActorKind.PERSON},
        {"actor_kind": ActorKind.ORCHESTRATOR, "evidence_ref": None},
        {"actor_kind": ActorKind.ORCHESTRATOR, "evidence_ref": "   "},
        {"actor_kind": ActorKind.MODEL},
    ):
        with pytest.raises(IllegalTransitionError):
            validate_transition(**{**base, **overrides})  # type: ignore[arg-type]


def test_lifecycle_waived_requires_a_person_and_a_non_empty_reason() -> None:
    base: dict[str, object] = {
        "finding_class": FindingClass.PROCESS,
        "from_status": FindingStatus.OPEN,
        "to_status": FindingStatus.WAIVED,
        "actor_kind": ActorKind.PERSON,
        "reason": "accepted risk",
        "evidence_ref": None,
    }
    for overrides in (
        {"actor_kind": ActorKind.ORCHESTRATOR},
        {"actor_kind": ActorKind.CHECK},
        {"actor_kind": ActorKind.MODEL},
        {"reason": ""},
        {"reason": "   "},
    ):
        with pytest.raises(IllegalTransitionError):
            validate_transition(**{**base, **overrides})  # type: ignore[arg-type]


def test_lifecycle_protected_classes_can_only_be_disproven_by_a_person() -> None:
    for finding_class in PROTECTED:
        base: dict[str, object] = {
            "finding_class": finding_class,
            "from_status": FindingStatus.OPEN,
            "to_status": FindingStatus.DISPROVEN,
            "actor_kind": ActorKind.PERSON,
            "reason": "",
            "evidence_ref": "record:contradicting-record",
        }
        validate_transition(**base)  # type: ignore[arg-type]
        for actor_kind in (ActorKind.ORCHESTRATOR, ActorKind.CHECK, ActorKind.MODEL):
            with pytest.raises(IllegalTransitionError):
                validate_transition(**{**base, "actor_kind": actor_kind})  # type: ignore[arg-type]
        with pytest.raises(IllegalTransitionError):
            validate_transition(**{**base, "evidence_ref": None})  # type: ignore[arg-type]

    validate_transition(
        finding_class=FindingClass.PROCESS,
        from_status=FindingStatus.OPEN,
        to_status=FindingStatus.DISPROVEN,
        actor_kind=ActorKind.ORCHESTRATOR,
        reason="",
        evidence_ref="record:contradicting-record",
    )


def test_no_transition_is_allowed_by_a_model_actor() -> None:
    for target, extra in (
        (FindingStatus.ACKNOWLEDGED, {}),
        (FindingStatus.CORRECTED, {"evidence_ref": "test:tests/test_x.py"}),
        (FindingStatus.WAIVED, {"reason": "reason"}),
        (FindingStatus.DISPROVEN, {"evidence_ref": "record:x"}),
        (FindingStatus.EXPIRED, {}),
    ):
        with pytest.raises(IllegalTransitionError, match="model"):
            validate_transition(
                finding_class=FindingClass.PROCESS,
                from_status=FindingStatus.OPEN,
                to_status=target,
                actor_kind=ActorKind.MODEL,
                reason=str(extra.get("reason", "")),
                evidence_ref=str(extra.get("evidence_ref")) if extra else None,
            )


def test_lifecycle_event_rejects_a_model_actor_and_non_utc_time() -> None:
    with pytest.raises(ProcessAuditValidationError):
        LifecycleEvent.parse(
            {
                "finding_id": "pf-1",
                "from_status": "open",
                "to_status": "acknowledged",
                "actor_kind": "model",
                "reason": "self resolved",
                "evidence_ref": None,
                "created_at": datetime(2026, 2, 3, 12, 0, tzinfo=UTC),
            }
        )
    with pytest.raises(ProcessAuditValidationError):
        LifecycleEvent.parse(
            {
                "finding_id": "pf-1",
                "from_status": "open",
                "to_status": "acknowledged",
                "actor_kind": "orchestrator",
                "reason": "reviewed",
                "evidence_ref": None,
                "created_at": datetime(2026, 2, 3, 12, 0),
            }
        )


def test_pending_item_input_bounds_title_and_source() -> None:
    item = PendingItemInput.parse(pending_input_data())
    assert item.key == "pending-key-1"
    assert item.source is PendingSource.UNAPPLIED_MIGRATION
    for overrides in (
        {"title": ""},
        {"title": "t" * 201},
        {"title": "line\nbreak"},
        {"source": "rumor"},
        {"key": "has space"},
        {"key": "k" * 257},
    ):
        with pytest.raises(ProcessAuditValidationError):
            PendingItemInput.parse(pending_input_data(**overrides))


def test_escalation_rule_id_is_bounded_and_distinct() -> None:
    assert escalation_rule_id("coverage.missing", "path/a.py") == "coverage.missing.escalated"
    for rule_id, location in (
        ("r" * 48, "a" * 180),
        ("x", "a" * 200),
        ("e." + "a" * 20, "a" * 180),
    ):
        derived = escalation_rule_id(rule_id, location)
        assert derived != rule_id
        assert 1 <= len(derived) <= MAX_RULE_ID_LENGTH
        assert len(stable_key_for(derived, location)) <= MAX_KEY_LENGTH
        assert escalation_rule_id(rule_id, location) == derived


def test_escalation_rule_id_is_injective_for_short_rule_ids_at_a_long_location() -> None:
    location = "a" * 207
    first = escalation_rule_id("ab", location)
    second = escalation_rule_id("cd", location)

    assert first != second
    for rule_id, derived in (("ab", first), ("cd", second)):
        assert derived != rule_id
        assert re.fullmatch(RULE_ID_PATTERN, derived) is not None
        assert 1 <= len(derived) <= MAX_RULE_ID_LENGTH
        assert len(stable_key_for(derived, location)) <= MAX_KEY_LENGTH
        assert escalation_rule_id(rule_id, location) == derived
