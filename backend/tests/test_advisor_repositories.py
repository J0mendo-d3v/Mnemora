"""Repository tests for Phase 4 advisor persistence (S7, S9; D6)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from advisor_support import (
    OTHER_PROJECT,
    OTHER_TENANT,
    PROJECT,
    TENANT,
    decision_record,
    evidence_ref,
    open_database,
    utc_time,
    verdict_record,
)
from mnemora.advisor import (
    AdvisorNotFoundError,
    AdvisorValidationError,
    DecisionOutcome,
    EvidenceStance,
    InvalidVerdictTransitionError,
    VerdictEvidenceKind,
    VerdictStatus,
)
from mnemora.config.pip import ProjectProfile
from mnemora.context_engine import ChannelSelection
from mnemora.infra.sqlite.advisor_decisions import SqliteAdvisorDecisionRepository
from mnemora.infra.sqlite.advisor_profiles import SqliteAdvisorProfileRepository
from mnemora.infra.sqlite.advisor_verdicts import (
    SqliteAdvisorVerdictEvidenceRepository,
    SqliteAdvisorVerdictRepository,
    canonical_utc_text,
)
from mnemora.memory.enums import MemoryState


def _connection(tmp_path: Path) -> sqlite3.Connection:
    return open_database(tmp_path / "advisor.db")


def test_profile_upsert_increments_version_and_isolates_scope(tmp_path: Path) -> None:
    connection = _connection(tmp_path)
    try:
        repository = SqliteAdvisorProfileRepository(connection)
        base = ProjectProfile(tenant_id=TENANT, project_id=PROJECT)

        stored = repository.upsert(base)
        assert stored.profile_version == 1
        assert repository.get(TENANT, PROJECT) == base
        assert repository.get(OTHER_TENANT, PROJECT) is None

        changed = ProjectProfile(
            tenant_id=TENANT,
            project_id=PROJECT,
            context_budget_bytes=4096,
            channels=ChannelSelection(lexical=True, semantic=True, code=False),
            default_state_filter=MemoryState.UNCERTAIN,
        )
        second = repository.upsert(changed)
        assert second.profile_version == 2
        loaded = repository.get(TENANT, PROJECT)
        assert loaded == second
        assert loaded is not None
        assert loaded.context_budget_bytes == 4096
        assert loaded.channels.semantic is True
        assert loaded.default_state_filter is MemoryState.UNCERTAIN

        other = repository.upsert(
            ProjectProfile(tenant_id=OTHER_TENANT, project_id=PROJECT, context_budget_bytes=8192)
        )
        assert other.profile_version == 1
        loaded_again = repository.get(TENANT, PROJECT)
        assert loaded_again is not None and loaded_again.profile_version == 2
    finally:
        connection.close()


def test_verdict_add_get_list_pagination_and_scope(tmp_path: Path) -> None:
    connection = _connection(tmp_path)
    try:
        repository = SqliteAdvisorVerdictRepository(connection)
        first = verdict_record("verdict-1", created_at=utc_time(1))
        second = verdict_record("verdict-2", created_at=utc_time(2))
        third = verdict_record("verdict-3", created_at=utc_time(3))
        for verdict in (first, second, third):
            repository.add(verdict)
        repository.add(
            verdict_record("other-project", project_id=OTHER_PROJECT, created_at=utc_time(4))
        )
        repository.add(
            verdict_record("other-tenant", tenant_id=OTHER_TENANT, created_at=utc_time(5))
        )

        assert repository.get("verdict-2", tenant_id=TENANT, project_id=PROJECT) == second
        assert repository.get("other-project", tenant_id=TENANT, project_id=PROJECT) is None
        assert repository.get("other-tenant", tenant_id=TENANT, project_id=PROJECT) is None

        page = repository.list_by_project(tenant_id=TENANT, project_id=PROJECT, limit=10, offset=0)
        assert [verdict.id for verdict in page] == ["verdict-3", "verdict-2", "verdict-1"]
        assert page[1].dictamen == second.dictamen
        assert page[1].effective_config == second.effective_config

        assert [
            verdict.id
            for verdict in repository.list_by_project(
                tenant_id=TENANT, project_id=PROJECT, limit=1, offset=1
            )
        ] == ["verdict-2"]
        assert [
            verdict.id
            for verdict in repository.list_by_project(
                tenant_id=TENANT, project_id=PROJECT, limit=2, offset=2
            )
        ] == ["verdict-1"]
        assert (
            repository.list_by_project(tenant_id=TENANT, project_id=PROJECT, limit=2, offset=3)
            == ()
        )
        assert [
            verdict.id
            for verdict in repository.list_by_project(
                tenant_id=TENANT, project_id=OTHER_PROJECT, limit=10, offset=0
            )
        ] == ["other-project"]
        assert (
            repository.list_by_project(
                tenant_id=TENANT, project_id="missing-project", limit=10, offset=0
            )
            == ()
        )
        assert [
            verdict.id
            for verdict in repository.list_by_project(
                tenant_id=OTHER_TENANT, project_id=PROJECT, limit=10, offset=0
            )
        ] == ["other-tenant"]
        assert (
            repository.list_by_project(
                tenant_id=OTHER_TENANT, project_id=OTHER_PROJECT, limit=10, offset=0
            )
            == ()
        )

        with pytest.raises(AdvisorValidationError):
            repository.list_by_project(tenant_id=TENANT, project_id=PROJECT, limit=0)
        with pytest.raises(AdvisorValidationError):
            repository.list_by_project(tenant_id=TENANT, project_id=PROJECT, offset=-1)
    finally:
        connection.close()


def test_list_for_project_filters_by_status_and_counts(tmp_path: Path) -> None:
    connection = _connection(tmp_path)
    try:
        repository = SqliteAdvisorVerdictRepository(connection)
        for verdict_id, hour, status in (
            ("proposed-1", 1, "PROPOSED"),
            ("accepted-1", 2, "ACCEPTED"),
            ("accepted-2", 3, "ACCEPTED"),
            ("rejected-1", 4, "REJECTED"),
        ):
            repository.add(verdict_record(verdict_id, created_at=utc_time(hour)))
            if status != "PROPOSED":
                connection.execute(
                    "UPDATE advisor_verdicts SET status = ? WHERE id = ?",
                    (status, verdict_id),
                )

        accepted = repository.list_for_project(
            tenant_id=TENANT,
            project_id=PROJECT,
            status=VerdictStatus.ACCEPTED,
            limit=10,
            offset=0,
        )
        assert [verdict.id for verdict in accepted] == ["accepted-2", "accepted-1"]
        assert (
            repository.count_for_project(
                tenant_id=TENANT, project_id=PROJECT, status=VerdictStatus.ACCEPTED
            )
            == 2
        )
        listed = repository.list_for_project(
            tenant_id=TENANT, project_id=PROJECT, status=None, limit=10, offset=0
        )
        assert [verdict.id for verdict in listed] == [
            "rejected-1",
            "accepted-2",
            "accepted-1",
            "proposed-1",
        ]
        assert repository.count_for_project(tenant_id=TENANT, project_id=PROJECT, status=None) == 4
    finally:
        connection.close()


def test_list_for_project_pagination_ties_scope_and_offset_cap(tmp_path: Path) -> None:
    connection = _connection(tmp_path)
    try:
        repository = SqliteAdvisorVerdictRepository(connection)
        repository.add(verdict_record("verdict-a", created_at=utc_time(2)))
        repository.add(verdict_record("verdict-b", created_at=utc_time(2)))
        repository.add(verdict_record("verdict-c", created_at=utc_time(1)))
        repository.add(
            verdict_record("other-project", project_id=OTHER_PROJECT, created_at=utc_time(3))
        )
        repository.add(
            verdict_record("other-tenant", tenant_id=OTHER_TENANT, created_at=utc_time(3))
        )

        page = repository.list_for_project(tenant_id=TENANT, project_id=PROJECT, limit=10)
        assert [verdict.id for verdict in page] == ["verdict-b", "verdict-a", "verdict-c"]
        assert [
            verdict.id
            for verdict in repository.list_for_project(
                tenant_id=TENANT, project_id=PROJECT, limit=2, offset=0
            )
        ] == ["verdict-b", "verdict-a"]
        assert [
            verdict.id
            for verdict in repository.list_for_project(
                tenant_id=TENANT, project_id=PROJECT, limit=2, offset=2
            )
        ] == ["verdict-c"]
        assert (
            repository.list_for_project(tenant_id=TENANT, project_id=PROJECT, limit=2, offset=3)
            == ()
        )
        assert (
            repository.list_for_project(
                tenant_id=TENANT, project_id=PROJECT, limit=2, offset=10_000
            )
            == ()
        )
        with pytest.raises(AdvisorValidationError):
            repository.list_for_project(
                tenant_id=TENANT, project_id=PROJECT, limit=2, offset=10_001
            )
        assert repository.count_for_project(tenant_id=TENANT, project_id=PROJECT) == 3
    finally:
        connection.close()


def test_list_for_project_query_plan_uses_an_index(tmp_path: Path) -> None:
    connection = _connection(tmp_path)
    try:
        rows = connection.execute(
            "EXPLAIN QUERY PLAN SELECT id FROM advisor_verdicts "
            "WHERE tenant_id = ? AND project_id = ? AND status = ? "
            "ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
            (TENANT, PROJECT, "PROPOSED", 20, 0),
        ).fetchall()
        plan = " ".join(str(row["detail"]) for row in rows)
        assert "INDEX" in plan.upper(), plan
    finally:
        connection.close()


def test_verdict_evidence_round_trip_batch_atomicity_and_scope(tmp_path: Path) -> None:
    connection = _connection(tmp_path)
    try:
        verdicts = SqliteAdvisorVerdictRepository(connection)
        evidence = SqliteAdvisorVerdictEvidenceRepository(connection)
        verdicts.add(verdict_record("verdict-1"))
        refs = (
            evidence_ref(
                0, kind=VerdictEvidenceKind.MEMORY, ref_id="memory-1", memory_id="memory-1"
            ),
            evidence_ref(
                1,
                kind=VerdictEvidenceKind.CODE_SYMBOL,
                ref_id="symbol-1",
                memory_id=None,
                stance=EvidenceStance.SUPPORTS,
            ),
        )

        evidence.add_many(TENANT, PROJECT, "verdict-1", refs)

        assert evidence.list_for_verdict("verdict-1", tenant_id=TENANT, project_id=PROJECT) == refs
        assert (
            evidence.list_for_verdict("verdict-1", tenant_id=OTHER_TENANT, project_id=PROJECT) == ()
        )
        assert (
            evidence.list_for_verdict("verdict-1", tenant_id=TENANT, project_id=OTHER_PROJECT) == ()
        )

        with pytest.raises(sqlite3.IntegrityError):
            evidence.add_many(TENANT, OTHER_PROJECT, "verdict-1", refs)
        with pytest.raises(AdvisorValidationError, match="position"):
            evidence.add_many(
                TENANT,
                PROJECT,
                "verdict-1",
                (evidence_ref(2), evidence_ref(1)),
            )
        assert evidence.list_for_verdict("verdict-1", tenant_id=TENANT, project_id=PROJECT) == refs
    finally:
        connection.close()


def test_evidence_add_many_rolls_back_partial_batch_on_database_failure(tmp_path: Path) -> None:
    connection = _connection(tmp_path)
    try:
        verdicts = SqliteAdvisorVerdictRepository(connection)
        evidence = SqliteAdvisorVerdictEvidenceRepository(connection)
        verdicts.add(verdict_record("verdict-1"))
        connection.execute(
            """
            CREATE TRIGGER test_abort_evidence_insert
            BEFORE INSERT ON advisor_verdict_evidence
            WHEN NEW.position = 1
            BEGIN
                SELECT RAISE(ABORT, 'evidence insert blocked for test');
            END
            """
        )

        with pytest.raises(sqlite3.IntegrityError, match="evidence insert blocked"):
            evidence.add_many(
                TENANT,
                PROJECT,
                "verdict-1",
                (evidence_ref(ref_id="memory-1"), evidence_ref(ref_id="memory-2")),
            )

        assert evidence.list_for_verdict("verdict-1", tenant_id=TENANT, project_id=PROJECT) == ()
    finally:
        connection.close()


def test_decision_append_transitions_proposed_once_and_lists(tmp_path: Path) -> None:
    connection = _connection(tmp_path)
    try:
        verdicts = SqliteAdvisorVerdictRepository(connection)
        decisions = SqliteAdvisorDecisionRepository(connection)
        verdicts.add(verdict_record("verdict-accept"))
        verdicts.add(verdict_record("verdict-reject"))

        accepted = decision_record(
            "decision-1", verdict_id="verdict-accept", outcome=DecisionOutcome.ACCEPT
        )
        decisions.append(accepted)

        accepted_verdict = verdicts.get("verdict-accept", tenant_id=TENANT, project_id=PROJECT)
        assert accepted_verdict is not None
        assert accepted_verdict.status is VerdictStatus.ACCEPTED
        assert decisions.list_for_verdict(
            "verdict-accept", tenant_id=TENANT, project_id=PROJECT
        ) == (accepted,)
        assert (
            decisions.list_for_verdict("verdict-accept", tenant_id=OTHER_TENANT, project_id=PROJECT)
            == ()
        )
        assert (
            decisions.list_for_verdict("verdict-accept", tenant_id=TENANT, project_id=OTHER_PROJECT)
            == ()
        )

        with pytest.raises(InvalidVerdictTransitionError, match="ACCEPTED"):
            decisions.append(
                decision_record(
                    "decision-2", verdict_id="verdict-accept", outcome=DecisionOutcome.REJECT
                )
            )
        assert decisions.list_for_verdict(
            "verdict-accept", tenant_id=TENANT, project_id=PROJECT
        ) == (accepted,)
        still_accepted = verdicts.get("verdict-accept", tenant_id=TENANT, project_id=PROJECT)
        assert still_accepted is not None and still_accepted.status is VerdictStatus.ACCEPTED

        rejected = decision_record(
            "decision-3", verdict_id="verdict-reject", outcome=DecisionOutcome.REJECT
        )
        decisions.append(rejected)
        rejected_verdict = verdicts.get("verdict-reject", tenant_id=TENANT, project_id=PROJECT)
        assert rejected_verdict is not None and rejected_verdict.status is VerdictStatus.REJECTED
        with pytest.raises(InvalidVerdictTransitionError, match="REJECTED"):
            decisions.append(
                decision_record(
                    "decision-4", verdict_id="verdict-reject", outcome=DecisionOutcome.ACCEPT
                )
            )

        with pytest.raises(AdvisorNotFoundError):
            decisions.append(
                decision_record("decision-5", verdict_id="missing", outcome=DecisionOutcome.ACCEPT)
            )
        with pytest.raises(AdvisorNotFoundError):
            decisions.append(
                decision_record(
                    "decision-6",
                    verdict_id="verdict-reject",
                    tenant_id=OTHER_TENANT,
                    outcome=DecisionOutcome.ACCEPT,
                )
            )
        with pytest.raises(AdvisorNotFoundError):
            decisions.append(
                decision_record(
                    "decision-7",
                    verdict_id="verdict-reject",
                    project_id=OTHER_PROJECT,
                    outcome=DecisionOutcome.ACCEPT,
                )
            )
    finally:
        connection.close()


def test_decision_append_rolls_back_status_and_row_on_failure(tmp_path: Path) -> None:
    connection = _connection(tmp_path)
    try:
        verdicts = SqliteAdvisorVerdictRepository(connection)
        decisions = SqliteAdvisorDecisionRepository(connection)
        verdicts.add(verdict_record("verdict-1"))
        connection.execute(
            """
            CREATE TRIGGER test_abort_verdict_update
            BEFORE UPDATE ON advisor_verdicts
            BEGIN
                SELECT RAISE(ABORT, 'update blocked for test');
            END
            """
        )

        with pytest.raises(sqlite3.IntegrityError, match="update blocked"):
            decisions.append(decision_record("decision-1", verdict_id="verdict-1"))

        assert decisions.list_for_verdict("verdict-1", tenant_id=TENANT, project_id=PROJECT) == ()
        verdict = verdicts.get("verdict-1", tenant_id=TENANT, project_id=PROJECT)
        assert verdict is not None and verdict.status is VerdictStatus.PROPOSED
    finally:
        connection.close()


def test_verdict_add_rejects_non_proposed_status_without_insert(tmp_path: Path) -> None:
    connection = _connection(tmp_path)
    try:
        verdicts = SqliteAdvisorVerdictRepository(connection)
        for status in (
            VerdictStatus.ACCEPTED,
            VerdictStatus.REJECTED,
            VerdictStatus.SUPERSEDED,
        ):
            with pytest.raises(InvalidVerdictTransitionError, match="PROPOSED"):
                verdicts.add(verdict_record(f"verdict-{status.value}", status=status))

        assert verdicts.list_by_project(tenant_id=TENANT, project_id=PROJECT) == ()
    finally:
        connection.close()


def test_verdict_supersede_transitions_proposed_and_returns_audit_payload(
    tmp_path: Path,
) -> None:
    connection = _connection(tmp_path)
    try:
        verdicts = SqliteAdvisorVerdictRepository(connection)
        old = verdict_record("verdict-old", created_at=utc_time(1))
        new = verdict_record("verdict-new", created_at=utc_time(2))
        verdicts.add(old)
        verdicts.add(new)

        result = verdicts.supersede(
            "verdict-old", "verdict-new", tenant_id=TENANT, project_id=PROJECT
        )

        assert result.tenant_id == TENANT
        assert result.project_id == PROJECT
        assert result.superseded_verdict_id == "verdict-old"
        assert result.superseding_verdict_id == "verdict-new"
        assert result.previous_status is VerdictStatus.PROPOSED
        assert result.new_status is VerdictStatus.SUPERSEDED
        assert result.model_dump(mode="json")["new_status"] == "SUPERSEDED"

        old_loaded = verdicts.get("verdict-old", tenant_id=TENANT, project_id=PROJECT)
        new_loaded = verdicts.get("verdict-new", tenant_id=TENANT, project_id=PROJECT)
        assert old_loaded is not None and old_loaded.status is VerdictStatus.SUPERSEDED
        assert new_loaded is not None and new_loaded.status is VerdictStatus.PROPOSED

        with pytest.raises(InvalidVerdictTransitionError, match="SUPERSEDED"):
            verdicts.supersede("verdict-old", "verdict-new", tenant_id=TENANT, project_id=PROJECT)
        with pytest.raises(AdvisorNotFoundError):
            verdicts.supersede("missing", "verdict-new", tenant_id=TENANT, project_id=PROJECT)
        with pytest.raises(AdvisorNotFoundError):
            verdicts.supersede("verdict-new", "missing", tenant_id=TENANT, project_id=PROJECT)
        with pytest.raises(AdvisorNotFoundError):
            verdicts.supersede(
                "verdict-new", "verdict-old", tenant_id=OTHER_TENANT, project_id=PROJECT
            )
        with pytest.raises(AdvisorValidationError):
            verdicts.supersede("verdict-new", "verdict-new", tenant_id=TENANT, project_id=PROJECT)
    finally:
        connection.close()


def test_evidence_add_many_assigns_default_positions_in_list_order(tmp_path: Path) -> None:
    connection = _connection(tmp_path)
    try:
        verdicts = SqliteAdvisorVerdictRepository(connection)
        evidence = SqliteAdvisorVerdictEvidenceRepository(connection)
        verdicts.add(verdict_record("verdict-1"))
        refs = (
            evidence_ref(ref_id="memory-1", memory_id="memory-1"),
            evidence_ref(
                kind=VerdictEvidenceKind.CODE_SYMBOL,
                ref_id="symbol-1",
                memory_id=None,
                stance=EvidenceStance.SUPPORTS,
            ),
            evidence_ref(
                kind=VerdictEvidenceKind.EVENT,
                ref_id="event-1",
                memory_id=None,
                stance=EvidenceStance.OPPOSES,
            ),
        )

        evidence.add_many(TENANT, PROJECT, "verdict-1", refs)

        listed = evidence.list_for_verdict("verdict-1", tenant_id=TENANT, project_id=PROJECT)
        assert [ref.position for ref in listed] == [0, 1, 2]
        assert [ref.ref_id for ref in listed] == ["memory-1", "symbol-1", "event-1"]
    finally:
        connection.close()


def test_evidence_add_many_rejects_duplicate_positions_with_typed_error(
    tmp_path: Path,
) -> None:
    connection = _connection(tmp_path)
    try:
        verdicts = SqliteAdvisorVerdictRepository(connection)
        evidence = SqliteAdvisorVerdictEvidenceRepository(connection)
        verdicts.add(verdict_record("verdict-1"))

        with pytest.raises(AdvisorValidationError, match="position"):
            evidence.add_many(
                TENANT,
                PROJECT,
                "verdict-1",
                (evidence_ref(1, ref_id="memory-1"), evidence_ref(1, ref_id="memory-2")),
            )
        with pytest.raises(AdvisorValidationError, match="position"):
            evidence.add_many(
                TENANT,
                PROJECT,
                "verdict-1",
                (evidence_ref(ref_id="memory-1"), evidence_ref(0, ref_id="memory-2")),
            )

        assert evidence.list_for_verdict("verdict-1", tenant_id=TENANT, project_id=PROJECT) == ()
    finally:
        connection.close()


def test_add_verdict_with_evidence_is_atomic_and_rolls_back_verdict(
    tmp_path: Path,
) -> None:
    connection = _connection(tmp_path)
    try:
        verdicts = SqliteAdvisorVerdictRepository(connection)
        evidence = SqliteAdvisorVerdictEvidenceRepository(connection)
        verdict = verdict_record("verdict-ok")
        verdicts.add_verdict_with_evidence(
            verdict,
            (evidence_ref(ref_id="memory-1"), evidence_ref(ref_id="memory-2")),
        )

        assert verdicts.get("verdict-ok", tenant_id=TENANT, project_id=PROJECT) == verdict
        assert [
            ref.position
            for ref in evidence.list_for_verdict("verdict-ok", tenant_id=TENANT, project_id=PROJECT)
        ] == [0, 1]

        with pytest.raises(AdvisorValidationError, match="position"):
            verdicts.add_verdict_with_evidence(
                verdict_record("verdict-rolled-back"),
                (evidence_ref(1, ref_id="memory-3"), evidence_ref(1, ref_id="memory-4")),
            )

        assert verdicts.get("verdict-rolled-back", tenant_id=TENANT, project_id=PROJECT) is None
        assert (
            evidence.list_for_verdict("verdict-rolled-back", tenant_id=TENANT, project_id=PROJECT)
            == ()
        )
    finally:
        connection.close()


def test_add_verdict_with_evidence_handles_large_evidence_lists(tmp_path: Path) -> None:
    connection = _connection(tmp_path)
    try:
        verdicts = SqliteAdvisorVerdictRepository(connection)
        evidence = SqliteAdvisorVerdictEvidenceRepository(connection)
        refs = tuple(
            evidence_ref(ref_id=f"memory-{index}", memory_id=f"memory-{index}")
            for index in range(300)
        )

        verdicts.add_verdict_with_evidence(verdict_record("verdict-large"), refs)

        listed = evidence.list_for_verdict("verdict-large", tenant_id=TENANT, project_id=PROJECT)
        assert len(listed) == 300
        assert [ref.position for ref in listed] == list(range(300))
    finally:
        connection.close()


def test_verdict_add_writes_created_at_in_canonical_utc_text(tmp_path: Path) -> None:
    connection = _connection(tmp_path)
    try:
        repository = SqliteAdvisorVerdictRepository(connection)
        cases = (
            ("naive", datetime(2026, 1, 2, 3, 4, 5)),
            ("offset", datetime(2026, 1, 2, 5, 4, 5, tzinfo=timezone(timedelta(hours=2)))),
            ("utc", datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)),
            ("micro-naive", datetime(2026, 1, 2, 3, 4, 5, 123456)),
            (
                "micro-offset",
                datetime(2026, 1, 2, 5, 4, 5, 123456, tzinfo=timezone(timedelta(hours=2))),
            ),
            ("micro-utc", datetime(2026, 1, 2, 3, 4, 5, 123456, tzinfo=UTC)),
        )
        for verdict_id, created_at in cases:
            repository.add(verdict_record(verdict_id, created_at=created_at))

        stored = {
            str(row["id"]): str(row["created_at"])
            for row in connection.execute("SELECT id, created_at FROM advisor_verdicts")
        }
        assert stored["naive"] == "2026-01-02T03:04:05.000000+00:00"
        assert stored["offset"] == "2026-01-02T03:04:05.000000+00:00"
        assert stored["utc"] == "2026-01-02T03:04:05.000000+00:00"
        assert stored["micro-naive"] == "2026-01-02T03:04:05.123456+00:00"
        assert stored["micro-offset"] == "2026-01-02T03:04:05.123456+00:00"
        assert stored["micro-utc"] == "2026-01-02T03:04:05.123456+00:00"

        loaded = repository.get("offset", tenant_id=TENANT, project_id=PROJECT)
        assert loaded is not None
        assert loaded.created_at == datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
        assert loaded.created_at.utcoffset() == timedelta(0)
    finally:
        connection.close()


def test_every_advisor_write_path_stores_canonical_timestamps(tmp_path: Path) -> None:
    connection = _connection(tmp_path)
    try:
        verdicts = SqliteAdvisorVerdictRepository(connection)
        decisions = SqliteAdvisorDecisionRepository(connection)
        profiles = SqliteAdvisorProfileRepository(connection)
        cases = (
            ("naive", datetime(2026, 1, 2, 3, 4, 5)),
            ("offset", datetime(2026, 1, 2, 5, 4, 5, tzinfo=timezone(timedelta(hours=2)))),
            ("utc", datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)),
            ("micro", datetime(2026, 1, 2, 3, 4, 5, 123456, tzinfo=UTC)),
        )

        for label, created_at in cases:
            verdicts.add_verdict_with_evidence(
                verdict_record(f"with-evidence-{label}", created_at=created_at),
                (evidence_ref(ref_id=f"memory-{label}"),),
            )
            verdicts.add(verdict_record(f"decision-verdict-{label}", created_at=created_at))
            decisions.append(
                decision_record(
                    f"decision-{label}",
                    verdict_id=f"decision-verdict-{label}",
                    created_at=created_at,
                )
            )

        verdicts.add(verdict_record("supersede-old", created_at=datetime(2026, 1, 2, 3, 4, 5)))
        verdicts.add(
            verdict_record(
                "supersede-new",
                created_at=datetime(2026, 1, 2, 5, 4, 5, tzinfo=timezone(timedelta(hours=2))),
            )
        )
        verdicts.supersede("supersede-old", "supersede-new", tenant_id=TENANT, project_id=PROJECT)

        verdict_text = {
            str(row["id"]): str(row["created_at"])
            for row in connection.execute("SELECT id, created_at FROM advisor_verdicts")
        }
        decision_text = {
            str(row["id"]): str(row["created_at"])
            for row in connection.execute("SELECT id, created_at FROM advisor_decisions")
        }
        for label, created_at in cases:
            expected = canonical_utc_text(created_at)
            assert verdict_text[f"with-evidence-{label}"] == expected
            assert verdict_text[f"decision-verdict-{label}"] == expected
            assert decision_text[f"decision-{label}"] == expected
        assert verdict_text["supersede-old"] == "2026-01-02T03:04:05.000000+00:00"
        assert verdict_text["supersede-new"] == "2026-01-02T03:04:05.000000+00:00"

        profile = ProjectProfile(tenant_id=TENANT, project_id=PROJECT)
        profiles.upsert(profile)
        inserted = str(
            connection.execute(
                "SELECT updated_at FROM advisor_project_profiles WHERE project_id = ?",
                (PROJECT,),
            ).fetchone()[0]
        )
        profiles.upsert(profile)
        updated = str(
            connection.execute(
                "SELECT updated_at FROM advisor_project_profiles WHERE project_id = ?",
                (PROJECT,),
            ).fetchone()[0]
        )
        for text in (inserted, updated):
            assert text == canonical_utc_text(datetime.fromisoformat(text))
    finally:
        connection.close()
