"""Service and repository tests for the process auditor (P1, S2, S9, S10, S13, S19)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from mnemora.infra.sqlite.process_audit_uow import SqliteProcessAuditUnitOfWork
from mnemora.process_audit import (
    BACKOFF_SCHEDULE_SECONDS,
    ESCALATION_REPEAT_THRESHOLD,
    MAX_FINDINGS_PER_PROJECT,
    MAX_PAGE_SIZE,
    MAX_PENDING_DISPLAY_ITEMS,
    MAX_PENDING_UNCHANGED_REPEATS,
    MAX_WARNINGS_PER_SESSION,
    FindingClass,
    FindingConfidence,
    FindingSeverity,
    FindingStatus,
    IllegalTransitionError,
    ProcessAuditConflictError,
    ProcessAuditLimitError,
    ProcessAuditNotFoundError,
    ProcessAuditService,
    ProcessAuditValidationError,
    TransitionInput,
)
from process_audit_support import (
    OTHER_PROJECT,
    OTHER_TENANT,
    PROJECT,
    SESSION,
    TENANT,
    finding_input,
    finding_rows,
    open_database,
    pending_input,
)

BASE_TIME = datetime(2026, 2, 3, 12, 0, tzinfo=UTC)


@pytest.fixture
def connection(tmp_path: Path):
    conn = open_database(tmp_path / "process-audit.db")
    try:
        yield conn
    finally:
        conn.close()


def _service(connection: sqlite3.Connection) -> ProcessAuditService:
    return ProcessAuditService(unit_of_work=SqliteProcessAuditUnitOfWork(connection))


def _transition(
    service: ProcessAuditService,
    finding_id: str,
    status: str,
    *,
    actor_kind: str = "orchestrator",
    reason: str = "",
    evidence_ref: str | None = None,
    now: datetime = BASE_TIME,
    project_id: str = PROJECT,
):
    return service.transition_finding(
        TransitionInput.parse(
            {
                "tenant_id": TENANT,
                "project_id": project_id,
                "finding_id": finding_id,
                "status": status,
                "actor_kind": actor_kind,
                "reason": reason,
                "evidence_ref": evidence_ref,
            }
        ),
        now=now,
    )


def test_record_finding_is_idempotent_by_stable_key(connection: sqlite3.Connection) -> None:
    service = _service(connection)
    item = finding_input()

    first = service.record_finding(item, now=BASE_TIME)
    assert first.created is True
    assert first.duplicate is False
    assert first.finding.status is FindingStatus.OPEN
    assert first.finding.finding_id.startswith("pf-")
    assert first.finding.stable_key == item.stable_key
    assert first.finding.repeat_count == 0
    assert len(finding_rows(connection)) == 1

    later = BASE_TIME + timedelta(minutes=30)
    repeat = service.record_finding(finding_input(), now=later)
    assert repeat.created is False
    assert repeat.duplicate is True
    assert repeat.reverted is False
    assert repeat.escalation is None
    assert repeat.finding.finding_id == first.finding.finding_id
    assert repeat.finding.repeat_count == 1
    assert repeat.finding.updated_at == later
    assert repeat.finding.created_at == BASE_TIME
    assert len(finding_rows(connection)) == 1

    other_project = service.record_finding(finding_input(project_id=OTHER_PROJECT), now=later)
    assert other_project.created is True
    assert len(finding_rows(connection)) == 2


def test_colliding_rule_and_location_pairs_record_two_distinct_findings(
    connection: sqlite3.Connection,
) -> None:
    service = _service(connection)

    first = service.record_finding(finding_input(rule_id="a:b", location="c"), now=BASE_TIME)
    second = service.record_finding(finding_input(rule_id="a", location="b:c"), now=BASE_TIME)

    assert first.created is True
    assert second.created is True
    assert first.finding.stable_key != second.finding.stable_key
    assert first.finding.finding_id != second.finding.finding_id
    assert len(finding_rows(connection)) == 2

    repeat_first = service.record_finding(
        finding_input(rule_id="a:b", location="c"),
        now=BASE_TIME + timedelta(minutes=1),
    )
    assert repeat_first.created is False
    assert repeat_first.duplicate is True
    assert repeat_first.finding.finding_id == first.finding.finding_id
    assert repeat_first.finding.repeat_count == 1
    assert len(finding_rows(connection)) == 2

    repeat_second = service.record_finding(
        finding_input(rule_id="a", location="b:c"),
        now=BASE_TIME + timedelta(minutes=2),
    )
    assert repeat_second.created is False
    assert repeat_second.duplicate is True
    assert repeat_second.finding.finding_id == second.finding.finding_id
    assert repeat_second.finding.repeat_count == 1
    assert len(finding_rows(connection)) == 2


def test_repeat_of_acknowledged_finding_does_not_reset_acknowledgement(
    connection: sqlite3.Connection,
) -> None:
    service = _service(connection)
    created = service.record_finding(finding_input(), now=BASE_TIME)
    _transition(
        service,
        created.finding.finding_id,
        "acknowledged",
        actor_kind="orchestrator",
        now=BASE_TIME + timedelta(minutes=5),
    )

    repeat = service.record_finding(finding_input(), now=BASE_TIME + timedelta(minutes=10))

    assert repeat.finding.status is FindingStatus.ACKNOWLEDGED
    assert repeat.duplicate is True
    assert repeat.reverted is False
    assert repeat.finding.repeat_count == 1
    assert repeat.finding.updated_at == BASE_TIME + timedelta(minutes=10)
    assert len(finding_rows(connection)) == 1


def test_repeat_of_corrected_finding_reopens_once_and_flags_revert(
    connection: sqlite3.Connection,
) -> None:
    service = _service(connection)
    created = service.record_finding(finding_input(), now=BASE_TIME)
    finding_id = created.finding.finding_id
    _transition(
        service,
        finding_id,
        "corrected",
        actor_kind="check",
        evidence_ref="test:tests/test_process_audit_service.py",
        now=BASE_TIME + timedelta(minutes=1),
    )

    reverted = service.record_finding(finding_input(), now=BASE_TIME + timedelta(minutes=2))
    assert reverted.reverted is True
    assert reverted.duplicate is True
    assert reverted.finding.status is FindingStatus.OPEN
    assert reverted.finding.reverted is True
    assert reverted.finding.repeat_count == 0
    assert reverted.finding.updated_at == BASE_TIME + timedelta(minutes=2)

    again = service.record_finding(finding_input(), now=BASE_TIME + timedelta(minutes=3))
    assert again.reverted is False
    assert again.finding.status is FindingStatus.OPEN
    assert again.finding.repeat_count == 1

    assert len(finding_rows(connection)) == 1
    events = connection.execute(
        "SELECT from_status, to_status, actor_kind, reason FROM process_audit_events ORDER BY id"
    ).fetchall()
    assert [(row[0], row[1], row[2]) for row in events] == [
        ("open", "corrected", "check"),
        ("corrected", "open", "check"),
    ]
    assert "revert" in str(events[1][3])


def test_repeat_of_settled_finding_is_a_no_op(connection: sqlite3.Connection) -> None:
    service = _service(connection)
    waivered = service.record_finding(finding_input(), now=BASE_TIME)
    _transition(
        service,
        waivered.finding.finding_id,
        "waived",
        actor_kind="person",
        reason="accepted risk",
        now=BASE_TIME + timedelta(minutes=1),
    )
    repeat = service.record_finding(finding_input(), now=BASE_TIME + timedelta(minutes=2))
    assert repeat.finding.status is FindingStatus.WAIVED
    assert repeat.duplicate is True
    assert repeat.reverted is False
    assert repeat.escalation is None
    assert repeat.finding.updated_at == BASE_TIME + timedelta(minutes=1)
    assert repeat.finding.repeat_count == 0
    assert len(finding_rows(connection)) == 1

    expired = service.record_finding(finding_input(location="odd/tasks/other.md"), now=BASE_TIME)
    _transition(
        service,
        expired.finding.finding_id,
        "expired",
        actor_kind="check",
        now=BASE_TIME + timedelta(minutes=1),
    )
    repeat_expired = service.record_finding(
        finding_input(location="odd/tasks/other.md"), now=BASE_TIME + timedelta(minutes=2)
    )
    assert repeat_expired.finding.status is FindingStatus.EXPIRED
    assert repeat_expired.reverted is False
    assert repeat_expired.finding.repeat_count == 0


def test_settled_warnings_are_not_shown_again(connection: sqlite3.Connection) -> None:
    service = _service(connection)
    first = service.record_finding(finding_input(location="odd/a.md"), now=BASE_TIME)
    second = service.record_finding(finding_input(location="odd/b.md"), now=BASE_TIME)
    _transition(
        service,
        first.finding.finding_id,
        "acknowledged",
        actor_kind="orchestrator",
        now=BASE_TIME + timedelta(minutes=1),
    )

    selection = service.select_findings_for_display(
        tenant_id=TENANT,
        project_id=PROJECT,
        session_id=SESSION,
        now=BASE_TIME + timedelta(minutes=2),
    )

    assert [item.finding_id for item in selection.shown] == [second.finding.finding_id]
    assert selection.digest == ()
    assert selection.budget_remaining == MAX_WARNINGS_PER_SESSION - 1
    assert selection.shown[0].shown_count == 1
    assert selection.shown[0].last_shown_at == BASE_TIME + timedelta(minutes=2)

    other_session = service.select_findings_for_display(
        tenant_id=TENANT,
        project_id=PROJECT,
        session_id="session-2",
        now=BASE_TIME + timedelta(minutes=2),
    )
    assert second.finding.finding_id in [item.finding_id for item in other_session.shown]
    assert first.finding.finding_id not in [item.finding_id for item in other_session.shown]
    assert first.finding.finding_id not in [item.finding_id for item in other_session.digest]


def test_per_session_warning_budget_sends_overflow_to_digest(
    connection: sqlite3.Connection,
) -> None:
    service = _service(connection)
    created: list[str] = []
    severities = (
        "minor",
        "major",
        "blocker",
        "minor",
        "major",
        "blocker",
        "minor",
    )
    for index, severity in enumerate(severities):
        result = service.record_finding(
            finding_input(
                location=f"odd/tasks/item-{index}.md",
                severity=severity,
            ),
            now=BASE_TIME + timedelta(seconds=index),
        )
        created.append(result.finding.finding_id)

    selection = service.select_findings_for_display(
        tenant_id=TENANT,
        project_id=PROJECT,
        session_id=SESSION,
        now=BASE_TIME + timedelta(minutes=5),
    )
    assert len(selection.shown) == MAX_WARNINGS_PER_SESSION
    assert len(selection.digest) == 2
    assert selection.budget_remaining == 0
    assert len(selection.shown) + len(selection.digest) == len(created)
    assert set(created) == {item.finding_id for item in (*selection.shown, *selection.digest)}
    shown_severities = [item.severity for item in selection.shown]
    assert shown_severities[:2] == [FindingSeverity.BLOCKER, FindingSeverity.BLOCKER]
    assert shown_severities[2:4] == [FindingSeverity.MAJOR, FindingSeverity.MAJOR]
    assert shown_severities[4] is FindingSeverity.MINOR
    assert {item.severity for item in selection.digest} == {FindingSeverity.MINOR}

    second = service.select_findings_for_display(
        tenant_id=TENANT,
        project_id=PROJECT,
        session_id=SESSION,
        now=BASE_TIME + timedelta(minutes=6),
    )
    assert second.shown == ()
    assert len(second.digest) == 2
    assert second.budget_remaining == 0

    shown_counts = connection.execute(
        "SELECT COUNT(*) FROM process_audit_session_shown WHERE session_id = ?", (SESSION,)
    ).fetchone()[0]
    assert int(shown_counts) == MAX_WARNINGS_PER_SESSION

    with pytest.raises(ProcessAuditLimitError):
        service.select_findings_for_display(
            tenant_id=TENANT,
            project_id=PROJECT,
            session_id=SESSION,
            now=BASE_TIME + timedelta(minutes=7),
            budget=MAX_WARNINGS_PER_SESSION + 1,
        )
    with pytest.raises(ProcessAuditValidationError):
        service.select_findings_for_display(
            tenant_id=TENANT,
            project_id=PROJECT,
            session_id=SESSION,
            budget=0,
        )


def test_expired_findings_and_past_expiry_are_not_displayed(
    connection: sqlite3.Connection,
) -> None:
    service = _service(connection)
    expired = service.record_finding(finding_input(location="odd/a.md"), now=BASE_TIME)
    _transition(
        service,
        expired.finding.finding_id,
        "expired",
        actor_kind="orchestrator",
        now=BASE_TIME + timedelta(minutes=1),
    )
    past = service.record_finding(
        finding_input(
            location="odd/b.md",
            expires_at=BASE_TIME + timedelta(minutes=3),
        ),
        now=BASE_TIME,
    )
    live = service.record_finding(finding_input(location="odd/c.md"), now=BASE_TIME)

    selection = service.select_findings_for_display(
        tenant_id=TENANT,
        project_id=PROJECT,
        session_id=SESSION,
        now=BASE_TIME + timedelta(minutes=5),
    )
    shown_ids = [item.finding_id for item in selection.shown]
    assert shown_ids == [live.finding.finding_id]
    assert past.finding.finding_id not in shown_ids


def test_sixth_repeat_creates_one_escalation_finding(connection: sqlite3.Connection) -> None:
    service = _service(connection)
    item = finding_input()
    created = service.record_finding(item, now=BASE_TIME)
    finding_id = created.finding.finding_id

    escalations = []
    for repeat_index in range(1, ESCALATION_REPEAT_THRESHOLD + 1):
        result = service.record_finding(
            finding_input(), now=BASE_TIME + timedelta(minutes=repeat_index)
        )
        assert result.finding.repeat_count == repeat_index
        if repeat_index < ESCALATION_REPEAT_THRESHOLD:
            assert result.escalation is None
        else:
            escalations.append(result.escalation)

    escalation = escalations[0]
    assert escalation is not None
    assert escalation.rule_id == "coverage.missing_status.escalated"
    assert escalation.location == item.location
    assert escalation.stable_key == (
        "coverage.missing_status.escalated#odd/tasks/process-auditor.md"
    )
    assert escalation.status is FindingStatus.OPEN
    assert escalation.repeat_count == 0
    assert escalation.finding_id != finding_id
    assert len(finding_rows(connection)) == 2

    for later_index in range(3):
        later = service.record_finding(
            finding_input(),
            now=BASE_TIME + timedelta(minutes=ESCALATION_REPEAT_THRESHOLD + 10 + later_index),
        )
        assert later.escalation is None
        assert later.finding.repeat_count == ESCALATION_REPEAT_THRESHOLD + 1 + later_index
    assert len(finding_rows(connection)) == 2


def test_long_location_escalations_for_distinct_rule_ids_stay_distinct(
    connection: sqlite3.Connection,
) -> None:
    service = _service(connection)
    location = "a" * 207
    originals = {
        rule_id: service.record_finding(
            finding_input(rule_id=rule_id, location=location), now=BASE_TIME
        )
        for rule_id in ("ab", "cd")
    }
    assert all(result.created is True for result in originals.values())

    escalations = []
    minute = 1
    for rule_id in ("ab", "cd"):
        escalation = None
        for _ in range(ESCALATION_REPEAT_THRESHOLD):
            result = service.record_finding(
                finding_input(rule_id=rule_id, location=location),
                now=BASE_TIME + timedelta(minutes=minute),
            )
            minute += 1
            escalation = result.escalation
        assert escalation is not None
        escalations.append(escalation)

    first, second = escalations
    assert first.finding_id != second.finding_id
    assert first.rule_id != second.rule_id
    assert first.stable_key != second.stable_key
    assert len(finding_rows(connection)) == 4


def test_transition_finding_records_events_and_enforces_the_table(
    connection: sqlite3.Connection,
) -> None:
    service = _service(connection)
    protected = service.record_finding(
        finding_input(finding_class="security", location="backend/src/secret.py"),
        now=BASE_TIME,
    )
    finding_id = protected.finding.finding_id

    corrected = _transition(
        service,
        finding_id,
        "corrected",
        actor_kind="check",
        evidence_ref="test:tests/test_process_audit_service.py",
        now=BASE_TIME + timedelta(minutes=1),
    )
    assert corrected.finding.status is FindingStatus.CORRECTED
    assert corrected.event.from_status is FindingStatus.OPEN
    assert corrected.event.to_status is FindingStatus.CORRECTED
    assert corrected.event.actor_kind == "check"
    assert corrected.event.evidence_ref == "test:tests/test_process_audit_service.py"
    assert corrected.event.created_at == BASE_TIME + timedelta(minutes=1)

    before_events = len(connection.execute("SELECT id FROM process_audit_events").fetchall())
    with pytest.raises(IllegalTransitionError):
        _transition(service, finding_id, "acknowledged", actor_kind="check")
    with pytest.raises(IllegalTransitionError):
        _transition(service, finding_id, "disproven", actor_kind="check")
    with pytest.raises(ProcessAuditNotFoundError):
        _transition(service, "pf-missing", "acknowledged")

    blocked = service.record_finding(
        finding_input(finding_class="security", location="backend/src/other.py"),
        now=BASE_TIME,
    )
    with pytest.raises(IllegalTransitionError):
        _transition(
            service,
            blocked.finding.finding_id,
            "disproven",
            actor_kind="orchestrator",
            evidence_ref="record:contradiction",
        )
    with pytest.raises(IllegalTransitionError):
        _transition(
            service,
            blocked.finding.finding_id,
            "waived",
            actor_kind="orchestrator",
            reason="not a person",
        )
    with pytest.raises(IllegalTransitionError):
        _transition(
            service,
            blocked.finding.finding_id,
            "acknowledged",
            actor_kind="model",
        )
    assert (
        len(connection.execute("SELECT id FROM process_audit_events").fetchall()) == before_events
    )

    disproven = _transition(
        service,
        blocked.finding.finding_id,
        "disproven",
        actor_kind="person",
        evidence_ref="record:contradiction",
        now=BASE_TIME + timedelta(minutes=2),
    )
    assert disproven.finding.status is FindingStatus.DISPROVEN
    assert disproven.event.actor_kind == "person"
    assert disproven.event.evidence_ref == "record:contradiction"
    actors = [
        str(row[0])
        for row in connection.execute("SELECT actor_kind FROM process_audit_events").fetchall()
    ]
    assert actors == ["check", "person"]


def test_list_findings_applies_filters_and_page_size_bound(
    connection: sqlite3.Connection,
) -> None:
    service = _service(connection)
    service.record_finding(finding_input(location="odd/a.md", severity="blocker"), now=BASE_TIME)
    service.record_finding(
        finding_input(location="odd/b.md", finding_class="security", severity="minor"),
        now=BASE_TIME,
    )
    service.record_finding(
        finding_input(
            rule_id="coverage.other_rule",
            location="odd/c.md",
            severity="major",
        ),
        now=BASE_TIME,
    )

    everything = service.list_findings(tenant_id=TENANT, project_id=PROJECT, limit=MAX_PAGE_SIZE)
    assert everything.total == 3
    assert len(everything.findings) == 3
    assert everything.truncated is False

    page = service.list_findings(tenant_id=TENANT, project_id=PROJECT, limit=2)
    assert len(page.findings) == 2
    assert page.total == 3
    assert page.truncated is True

    blockers = service.list_findings(
        tenant_id=TENANT, project_id=PROJECT, severity=FindingSeverity.BLOCKER
    )
    assert len(blockers.findings) == 1
    assert blockers.findings[0].location == "odd/a.md"

    security = service.list_findings(
        tenant_id=TENANT, project_id=PROJECT, finding_class=FindingClass.SECURITY
    )
    assert len(security.findings) == 1
    assert security.findings[0].location == "odd/b.md"

    by_rule = service.list_findings(
        tenant_id=TENANT, project_id=PROJECT, rule_id="coverage.other_rule"
    )
    assert len(by_rule.findings) == 1
    assert by_rule.findings[0].location == "odd/c.md"

    by_id = service.list_findings(
        tenant_id=TENANT,
        project_id=PROJECT,
        finding_id=everything.findings[0].finding_id,
    )
    assert len(by_id.findings) == 1

    acknowledged = service.list_findings(
        tenant_id=TENANT, project_id=PROJECT, status=FindingStatus.ACKNOWLEDGED
    )
    assert acknowledged.findings == ()

    assert service.list_findings(tenant_id=TENANT, project_id=OTHER_PROJECT).findings == ()
    assert service.list_findings(tenant_id=OTHER_TENANT, project_id=PROJECT).findings == ()

    with pytest.raises(ProcessAuditLimitError):
        service.list_findings(tenant_id=TENANT, project_id=PROJECT, limit=MAX_PAGE_SIZE + 1)
    with pytest.raises(ProcessAuditValidationError):
        service.list_findings(tenant_id=TENANT, project_id=PROJECT, limit=0)
    with pytest.raises(ProcessAuditValidationError):
        service.list_findings(tenant_id="bad scope", project_id=PROJECT)


def test_findings_per_project_cap_evicts_the_oldest_expired_finding(
    connection: sqlite3.Connection,
) -> None:
    service = _service(connection)
    first = service.record_finding(
        finding_input(
            location="odd/fill-0.md",
            expires_at=BASE_TIME + timedelta(days=1),
        ),
        now=BASE_TIME,
    )
    second = service.record_finding(
        finding_input(
            location="odd/fill-1.md",
            expires_at=BASE_TIME + timedelta(days=2),
        ),
        now=BASE_TIME,
    )
    for index in range(2, MAX_FINDINGS_PER_PROJECT):
        service.record_finding(
            finding_input(location=f"odd/fill-{index}.md"),
            now=BASE_TIME + timedelta(seconds=index),
        )
    count = connection.execute("SELECT COUNT(*) FROM process_audit_findings").fetchone()[0]
    assert int(count) == MAX_FINDINGS_PER_PROJECT

    with pytest.raises(ProcessAuditLimitError, match="cap"):
        service.record_finding(finding_input(location="odd/overflow.md"), now=BASE_TIME)
    assert (
        connection.execute("SELECT COUNT(*) FROM process_audit_findings").fetchone()[0]
        == MAX_FINDINGS_PER_PROJECT
    )

    for finding in (first, second):
        _transition(
            service,
            finding.finding.finding_id,
            "expired",
            actor_kind="orchestrator",
            now=BASE_TIME + timedelta(minutes=1),
        )
    rotated = service.record_finding(finding_input(location="odd/rotated.md"), now=BASE_TIME)
    assert rotated.created is True
    ids = {
        str(row[0])
        for row in connection.execute("SELECT id FROM process_audit_findings").fetchall()
    }
    assert rotated.finding.finding_id in ids
    assert first.finding.finding_id not in ids
    assert second.finding.finding_id in ids
    assert len(ids) == MAX_FINDINGS_PER_PROJECT
    event_count = connection.execute(
        "SELECT COUNT(*) FROM process_audit_events WHERE finding_id = ?",
        (first.finding.finding_id,),
    ).fetchone()[0]
    assert int(event_count) == 1


def test_pending_register_add_is_idempotent_and_close_and_waive_are_scoped(
    connection: sqlite3.Connection,
) -> None:
    service = _service(connection)
    added = service.add_pending_item(pending_input(), now=BASE_TIME)
    assert added.created is True
    assert added.item.pending_id.startswith("pp-")
    assert added.item.is_open is True
    assert added.item.backoff_stage == 0
    assert added.item.opened_at == BASE_TIME

    replay = service.add_pending_item(pending_input(), now=BASE_TIME + timedelta(hours=1))
    assert replay.created is False
    assert replay.item.pending_id == added.item.pending_id
    assert replay.item.opened_at == BASE_TIME
    assert len(connection.execute("SELECT id FROM process_audit_pending").fetchall()) == 1

    other_project = service.add_pending_item(pending_input(project_id=OTHER_PROJECT), now=BASE_TIME)
    assert other_project.created is True
    assert other_project.item.pending_id != added.item.pending_id

    closed = service.close_pending_item(
        tenant_id=TENANT,
        project_id=PROJECT,
        pending_id=added.item.pending_id,
        closure_ref="commit:abc123",
        now=BASE_TIME + timedelta(hours=2),
    )
    assert closed.is_open is False
    assert closed.closed_at == BASE_TIME + timedelta(hours=2)
    assert closed.closure_ref == "commit:abc123"
    assert closed.waived_by is None

    with pytest.raises(ProcessAuditConflictError):
        service.close_pending_item(
            tenant_id=TENANT,
            project_id=PROJECT,
            pending_id=added.item.pending_id,
            closure_ref="commit:def456",
        )
    with pytest.raises(ProcessAuditConflictError):
        service.waive_pending_item(
            tenant_id=TENANT,
            project_id=PROJECT,
            pending_id=added.item.pending_id,
            waived_by="reviewer",
            waiver_reason="not needed",
        )
    with pytest.raises(ProcessAuditNotFoundError):
        service.close_pending_item(
            tenant_id=TENANT,
            project_id=OTHER_PROJECT,
            pending_id=added.item.pending_id,
            closure_ref="commit:abc123",
        )

    waive_me = service.add_pending_item(
        pending_input(key="pending-key-2", title="Deferred hardening"), now=BASE_TIME
    )
    waived = service.waive_pending_item(
        tenant_id=TENANT,
        project_id=PROJECT,
        pending_id=waive_me.item.pending_id,
        waived_by="reviewer",
        waiver_reason="accepted until next release",
        now=BASE_TIME + timedelta(hours=3),
    )
    assert waived.is_open is False
    assert waived.waiver_reason == "accepted until next release"
    assert waived.waived_by == "reviewer"
    assert waived.closure_ref is None

    with pytest.raises(ProcessAuditValidationError):
        service.close_pending_item(
            tenant_id=TENANT,
            project_id=PROJECT,
            pending_id=waive_me.item.pending_id,
            closure_ref="has a space",
        )
    with pytest.raises(ProcessAuditValidationError):
        service.waive_pending_item(
            tenant_id=TENANT,
            project_id=PROJECT,
            pending_id=waive_me.item.pending_id,
            waived_by="reviewer",
            waiver_reason="   ",
        )


def test_pending_due_follows_the_declared_backoff_schedule(
    connection: sqlite3.Connection,
) -> None:
    service = _service(connection)
    added = service.add_pending_item(pending_input(), now=BASE_TIME)
    pending_id = added.item.pending_id

    initial = service.due_pending(tenant_id=TENANT, project_id=PROJECT, now=BASE_TIME)
    assert [item.pending_id for item in initial.due] == [pending_id]
    assert initial.digest == ()

    moment = BASE_TIME
    for stage, delay in enumerate(BACKOFF_SCHEDULE_SECONDS, start=1):
        service.mark_pending_shown(
            tenant_id=TENANT,
            project_id=PROJECT,
            pending_id=pending_id,
            now=moment,
        )
        still_waiting = service.due_pending(
            tenant_id=TENANT,
            project_id=PROJECT,
            now=moment + timedelta(seconds=delay - 1),
        )
        assert still_waiting.due == ()
        due_again = service.due_pending(
            tenant_id=TENANT,
            project_id=PROJECT,
            now=moment + timedelta(seconds=delay),
        )
        assert [item.pending_id for item in due_again.due] == [pending_id]
        assert due_again.due[0].backoff_stage == stage
        moment = moment + timedelta(seconds=delay)

    assert stage == len(BACKOFF_SCHEDULE_SECONDS)
    service.mark_pending_shown(
        tenant_id=TENANT, project_id=PROJECT, pending_id=pending_id, now=moment
    )
    capped = service.due_pending(
        tenant_id=TENANT,
        project_id=PROJECT,
        now=moment + timedelta(days=30),
    )
    assert capped.due == ()
    assert [item.pending_id for item in capped.digest] == [pending_id]
    assert capped.digest[0].backoff_stage == MAX_PENDING_UNCHANGED_REPEATS


def test_pending_due_caps_display_and_sends_lower_priority_to_digest(
    connection: sqlite3.Connection,
) -> None:
    service = _service(connection)
    created: list[str] = []
    for index in range(MAX_PENDING_DISPLAY_ITEMS + 2):
        result = service.add_pending_item(
            pending_input(
                key=f"pending-key-{index}",
                title=f"Pending item {index}",
                opened_at=BASE_TIME + timedelta(minutes=index),
            ),
            now=BASE_TIME,
        )
        created.append(result.item.pending_id)

    display = service.due_pending(
        tenant_id=TENANT, project_id=PROJECT, now=BASE_TIME + timedelta(minutes=10)
    )
    assert len(display.due) == MAX_PENDING_DISPLAY_ITEMS
    assert len(display.digest) == 2
    assert display.truncated is False
    assert [item.pending_id for item in display.due] == created[:MAX_PENDING_DISPLAY_ITEMS]
    assert [item.pending_id for item in display.digest] == created[MAX_PENDING_DISPLAY_ITEMS:]

    closed = service.close_pending_item(
        tenant_id=TENANT,
        project_id=PROJECT,
        pending_id=created[0],
        closure_ref="commit:abc123",
        now=BASE_TIME + timedelta(minutes=20),
    )
    assert closed.is_open is False
    after_close = service.due_pending(
        tenant_id=TENANT, project_id=PROJECT, now=BASE_TIME + timedelta(minutes=21)
    )
    assert created[0] not in [item.pending_id for item in after_close.due]
    assert created[0] not in [item.pending_id for item in after_close.digest]


def test_rule_stats_counts_shown_acknowledged_waived_and_disproven(
    connection: sqlite3.Connection,
) -> None:
    service = _service(connection)
    rule_a = "coverage.missing_status"
    rule_b = "tier.unreviewed_unit"

    a1 = service.record_finding(finding_input(rule_id=rule_a, location="odd/a1.md"), now=BASE_TIME)
    a2 = service.record_finding(finding_input(rule_id=rule_a, location="odd/a2.md"), now=BASE_TIME)
    a3 = service.record_finding(finding_input(rule_id=rule_a, location="odd/a3.md"), now=BASE_TIME)
    b1 = service.record_finding(finding_input(rule_id=rule_b, location="odd/b1.md"), now=BASE_TIME)

    service.select_findings_for_display(
        tenant_id=TENANT,
        project_id=PROJECT,
        session_id=SESSION,
        now=BASE_TIME + timedelta(minutes=1),
        budget=MAX_WARNINGS_PER_SESSION,
    )

    _transition(
        service,
        a1.finding.finding_id,
        "acknowledged",
        actor_kind="orchestrator",
        now=BASE_TIME + timedelta(minutes=2),
    )
    _transition(
        service,
        a2.finding.finding_id,
        "waived",
        actor_kind="person",
        reason="accepted risk",
        now=BASE_TIME + timedelta(minutes=2),
    )
    _transition(
        service,
        a3.finding.finding_id,
        "disproven",
        actor_kind="person",
        evidence_ref="record:contradiction",
        now=BASE_TIME + timedelta(minutes=2),
    )

    report = service.rule_stats(tenant_id=TENANT, project_id=PROJECT)
    assert report.project_id == PROJECT
    by_rule = {stat.rule_id: stat for stat in report.rules}
    assert set(by_rule) == {rule_a, rule_b}
    assert by_rule[rule_a].shown == 3
    assert by_rule[rule_a].acknowledged == 1
    assert by_rule[rule_a].waived == 1
    assert by_rule[rule_a].later_disproven == 1
    assert by_rule[rule_b].shown == 1
    assert by_rule[rule_b].acknowledged == 0
    assert by_rule[rule_b].waived == 0
    assert by_rule[rule_b].later_disproven == 0

    filtered = service.rule_stats(tenant_id=TENANT, project_id=PROJECT, rule_id=rule_a)
    assert [stat.rule_id for stat in filtered.rules] == [rule_a]

    assert service.rule_stats(tenant_id=TENANT, project_id=OTHER_PROJECT).rules == ()
    with pytest.raises(ProcessAuditValidationError):
        service.rule_stats(tenant_id=TENANT, project_id=PROJECT, rule_id="Not A Rule")
    missing = service.rule_stats(tenant_id=TENANT, project_id=PROJECT, rule_id="missing.rule")
    assert missing.rules == ()
    assert b1.finding.rule_id == rule_b
    assert FindingConfidence.HIGH.value == "high"
