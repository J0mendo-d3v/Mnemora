"""Repository tests for Phase 4 advisor persistence (S7, S9; D6)."""

from __future__ import annotations

import sqlite3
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
        with pytest.raises(sqlite3.IntegrityError):
            evidence.add_many(
                TENANT,
                PROJECT,
                "verdict-1",
                (evidence_ref(2), evidence_ref(1)),
            )
        assert evidence.list_for_verdict("verdict-1", tenant_id=TENANT, project_id=PROJECT) == refs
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
