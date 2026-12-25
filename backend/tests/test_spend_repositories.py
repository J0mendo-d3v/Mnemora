"""Repository and service tests for the spending ledger (W1, S2, S11)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mnemora.infra.sqlite.spend_ledger import SqliteSpendLedgerRepository
from mnemora.infra.sqlite.spend_uow import SqliteSpendUnitOfWork
from mnemora.spend import (
    MAX_SUMMARY_DAY_BUCKETS,
    MAX_SUMMARY_REASON_CODES,
    SpendBatch,
    SpendService,
    SpendSource,
    SpendValidationError,
)
from spend_support import (
    OTHER_PROJECT,
    OTHER_TENANT,
    PROJECT,
    SESSION,
    TENANT,
    entry,
    insert_ledger_row,
    insert_refusal_row,
    ledger_rows,
    open_database,
)

SINCE = datetime(2026, 2, 1, tzinfo=UTC)
UNTIL = datetime(2026, 2, 4, tzinfo=UTC)


@pytest.fixture
def connection(tmp_path: Path):
    conn = open_database(tmp_path / "spend.db")
    try:
        yield conn
    finally:
        conn.close()


def _service(connection: sqlite3.Connection) -> SpendService:
    return SpendService(unit_of_work=SqliteSpendUnitOfWork(connection))


def test_append_batch_is_idempotent_per_client_entry_id(connection: sqlite3.Connection) -> None:
    service = _service(connection)
    first_entry = entry(entry_id="e1", characters=400)
    second_entry = entry(entry_id="e2", source=SpendSource.TOOL_RESULT, characters=800)
    batch = SpendBatch.parse({"entries": [first_entry, second_entry]})

    first = service.record_batch(batch)
    assert (first.accepted, first.duplicates) == (2, 0)
    assert len(ledger_rows(connection)) == 2

    replay = service.record_batch(batch)
    assert (replay.accepted, replay.duplicates) == (0, 2)
    assert len(ledger_rows(connection)) == 2
    stored = {row[2]: (row[4], row[6], row[7], row[8], row[9]) for row in ledger_rows(connection)}
    assert stored["e1"] == ("injection", "session_start_index", 100, None, None)
    assert stored["e2"] == ("tool_result", "session_start_index", 200, None, None)

    mixed = SpendBatch.parse(
        {"entries": [first_entry, entry(entry_id="e3", actual_tokens=90, used=True)]}
    )
    third = service.record_batch(mixed)
    assert (third.accepted, third.duplicates) == (1, 1)


def test_append_batch_records_optional_actual_tokens_and_used(
    connection: sqlite3.Connection,
) -> None:
    service = _service(connection)
    service.record_batch(
        SpendBatch.parse({"entries": [entry(entry_id="e1", characters=400, actual_tokens=120)]})
    )
    service.record_batch(
        SpendBatch.parse({"entries": [entry(entry_id="e2", characters=400, used=True)]})
    )
    rows = {row[2]: row for row in ledger_rows(connection)}
    assert rows["e1"][8] == 120
    assert rows["e1"][9] is None
    assert rows["e2"][8] is None
    assert rows["e2"][9] == 1


def test_unknown_reason_code_records_refusal_and_refuses_batch(
    connection: sqlite3.Connection,
) -> None:
    service = _service(connection)
    refused = service.record_refusals(
        tenant_id=TENANT,
        project_id=PROJECT,
        codes=("invented_code",),
        created_at=datetime(2026, 2, 2, tzinfo=UTC),
    )
    assert refused == 1
    assert ledger_rows(connection) == []
    count = connection.execute("SELECT COUNT(*) FROM spend_refusals").fetchone()[0]
    assert count == 1
    assert (
        SqliteSpendLedgerRepository(connection)
        .summary(tenant_id=TENANT, project_id=PROJECT, since=SINCE, until=UNTIL)
        .refusals.count
        == 1
    )


def test_summary_aggregates_by_source_day_and_reason_with_separate_totals(
    connection: sqlite3.Connection,
) -> None:
    insert_ledger_row(
        connection,
        entry_id="e1",
        source="injection",
        reason_code="session_start_index",
        estimated_tokens=100,
        created_at="2026-02-02T10:00:00.000000+00:00",
    )
    insert_ledger_row(
        connection,
        entry_id="e2",
        source="injection",
        reason_code="first_turn_signal",
        estimated_tokens=40,
        actual_tokens=35,
        used=1,
        created_at="2026-02-03T09:00:00.000000+00:00",
    )
    insert_ledger_row(
        connection,
        entry_id="e3",
        source="tool_result",
        reason_code="tool_search",
        estimated_tokens=60,
        created_at="2026-02-03T11:00:00.000000+00:00",
    )
    insert_refusal_row(connection, created_at="2026-02-03T12:00:00.000000+00:00")
    insert_refusal_row(connection, created_at="2026-01-01T00:00:00.000000+00:00")

    summary = _service(connection).summary(
        tenant_id=TENANT, project_id=PROJECT, since=SINCE, until=UNTIL
    )

    assert summary.registry_version == 1
    assert summary.estimated_only is False
    assert summary.totals.entries == 3
    assert summary.totals.estimated_tokens == 200
    assert summary.totals.actual_tokens == 35
    assert summary.totals.used_entries == 1
    assert summary.by_source["injection"].estimated_tokens == 140
    assert summary.by_source["injection"].actual_tokens == 35
    assert summary.by_source["tool_result"].estimated_tokens == 60
    assert summary.by_source["tool_result"].actual_tokens == 0
    assert summary.by_day["2026-02-02"].estimated_tokens == 100
    assert summary.by_day["2026-02-03"].estimated_tokens == 100
    assert summary.by_day["2026-02-03"].actual_tokens == 35
    assert summary.days_total == 2
    assert summary.days_truncated is False
    assert summary.by_reason_code["session_start_index"].estimated_tokens == 100
    assert summary.by_reason_code["tool_search"].estimated_tokens == 60
    assert summary.refusals.count == 1
    assert summary.estimate.label == "estimate"
    assert summary.estimate.chars_per_token == 4


def test_summary_sets_estimated_only_when_no_real_usage_exists(
    connection: sqlite3.Connection,
) -> None:
    insert_ledger_row(connection, entry_id="e1", estimated_tokens=100)
    summary = _service(connection).summary(
        tenant_id=TENANT, project_id=PROJECT, since=SINCE, until=UNTIL
    )
    assert summary.estimated_only is True
    assert summary.totals.actual_tokens == 0


def test_summary_is_scoped_and_bounds_day_buckets(connection: sqlite3.Connection) -> None:
    for day in range(1, 12):
        insert_ledger_row(
            connection,
            entry_id=f"e{day}",
            estimated_tokens=10,
            created_at=f"2026-01-{day:02d}T00:00:00.000000+00:00",
        )
    insert_ledger_row(
        connection,
        entry_id="other-tenant",
        tenant_id=OTHER_TENANT,
        estimated_tokens=500,
        created_at="2026-01-05T00:00:00.000000+00:00",
    )
    insert_ledger_row(
        connection,
        entry_id="other-project",
        project_id=OTHER_PROJECT,
        estimated_tokens=700,
        created_at="2026-01-05T00:00:00.000000+00:00",
    )
    insert_refusal_row(connection, tenant_id=OTHER_TENANT)

    summary = _service(connection).summary(
        tenant_id=TENANT,
        project_id=PROJECT,
        since=datetime(2026, 1, 5, tzinfo=UTC),
        until=datetime(2026, 1, 11, 23, 59, tzinfo=UTC),
    )

    assert summary.totals.entries == 7
    assert summary.totals.estimated_tokens == 70
    assert summary.days_total == 7
    assert summary.days_truncated is False
    assert list(summary.by_day) == [f"2026-01-{day:02d}" for day in range(5, 12)]
    assert summary.refusals.count == 0


def test_purge_for_session_and_for_project_are_scoped(connection: sqlite3.Connection) -> None:
    insert_ledger_row(connection, entry_id="e1", session_id=SESSION)
    insert_ledger_row(connection, entry_id="e2", session_id="session-2")
    insert_ledger_row(connection, entry_id="e3", tenant_id=OTHER_TENANT, session_id=SESSION)
    insert_ledger_row(connection, entry_id="e4", project_id=OTHER_PROJECT, session_id=SESSION)

    repo = SqliteSpendLedgerRepository(connection)
    assert repo.purge_for_session(tenant_id=TENANT, project_id=PROJECT, session_id=SESSION) == 1
    assert [row[2] for row in ledger_rows(connection)] == ["e2", "e3", "e4"]

    assert repo.purge_for_project(tenant_id=TENANT, project_id=PROJECT) == 1
    assert [row[2] for row in ledger_rows(connection)] == ["e3", "e4"]
    assert repo.purge_for_project(tenant_id=OTHER_TENANT, project_id=PROJECT) == 1
    assert [row[2] for row in ledger_rows(connection)] == ["e4"]
    assert repo.purge_for_project(tenant_id=TENANT, project_id=OTHER_PROJECT) == 1
    assert ledger_rows(connection) == []


def test_service_exposes_purge_helpers_with_tenant_project_scoping(
    connection: sqlite3.Connection,
) -> None:
    insert_ledger_row(connection, entry_id="e1", session_id=SESSION)
    insert_ledger_row(connection, entry_id="e2", session_id="session-2")
    service = _service(connection)

    assert service.purge_for_session(tenant_id=TENANT, project_id=PROJECT, session_id=SESSION) == 1
    assert [row[2] for row in ledger_rows(connection)] == ["e2"]
    assert service.purge_for_project(tenant_id=TENANT, project_id=PROJECT) == 1
    assert ledger_rows(connection) == []
    with pytest.raises(SpendValidationError):
        service.purge_for_project(tenant_id="", project_id=PROJECT)
    with pytest.raises(SpendValidationError):
        service.purge_for_session(tenant_id=TENANT, project_id=PROJECT, session_id="")


def test_append_batch_rolls_back_the_whole_batch_mid_way(
    connection: sqlite3.Connection,
) -> None:
    connection.execute(
        """
        CREATE TRIGGER spend_ledger_fail_second
        BEFORE INSERT ON spend_ledger
        WHEN NEW.entry_id = 'boom'
        BEGIN
            SELECT RAISE(ABORT, 'simulated mid-batch failure');
        END
        """
    )
    service = _service(connection)
    batch = SpendBatch.parse(
        {
            "entries": [
                entry(entry_id="first"),
                entry(entry_id="boom"),
                entry(entry_id="third"),
            ]
        }
    )

    with pytest.raises(sqlite3.IntegrityError):
        service.record_batch(batch)

    assert ledger_rows(connection) == []


def test_purge_for_project_also_deletes_refusal_rows(connection: sqlite3.Connection) -> None:
    insert_refusal_row(connection, refusal_code="invented_code")
    insert_refusal_row(connection, tenant_id=OTHER_TENANT, refusal_code="invented_code")
    insert_refusal_row(connection, project_id=OTHER_PROJECT, refusal_code="invented_code")

    repo = SqliteSpendLedgerRepository(connection)
    assert repo.purge_for_project(tenant_id=TENANT, project_id=PROJECT) == 0

    remaining = [
        tuple(row)
        for row in connection.execute(
            "SELECT tenant_id, project_id FROM spend_refusals ORDER BY id"
        ).fetchall()
    ]
    assert remaining == [(OTHER_TENANT, PROJECT), (TENANT, OTHER_PROJECT)]


def test_summary_bounds_day_and_reason_buckets_and_reports_truncation(
    connection: sqlite3.Connection,
) -> None:
    for day in range(1, 9):
        insert_ledger_row(
            connection,
            entry_id=f"e{day}",
            estimated_tokens=10 + day,
            created_at=f"2026-01-{day:02d}T00:00:00.000000+00:00",
        )
    codes = (
        "session_start_index",
        "post_compaction_reshow",
        "first_turn_signal",
        "tool_search",
        "tool_guide",
        "tool_context",
    )
    for index, code in enumerate(codes):
        insert_ledger_row(
            connection,
            entry_id=f"code-{index}",
            reason_code=code,
            estimated_tokens=1000 - index,
            created_at="2026-01-01T00:00:00.000000+00:00",
        )

    summary = _service(connection).summary(
        tenant_id=TENANT,
        project_id=PROJECT,
        since=datetime(2026, 1, 1, tzinfo=UTC),
        until=datetime(2026, 1, 8, tzinfo=UTC),
    )

    assert list(summary.by_day) == [
        f"2026-01-{day:02d}" for day in range(1, MAX_SUMMARY_DAY_BUCKETS + 1)
    ]
    assert summary.days_total == MAX_SUMMARY_DAY_BUCKETS
    assert summary.days_truncated is True
    assert list(summary.by_reason_code) == list(codes[:MAX_SUMMARY_REASON_CODES])
    assert summary.reason_codes_truncated is True


def test_summary_does_not_report_truncation_when_every_bucket_fits(
    connection: sqlite3.Connection,
) -> None:
    insert_ledger_row(connection, entry_id="e1", reason_code="tool_search")
    summary = _service(connection).summary(
        tenant_id=TENANT, project_id=PROJECT, since=SINCE, until=UNTIL
    )
    assert summary.days_truncated is False
    assert summary.reason_codes_truncated is False
