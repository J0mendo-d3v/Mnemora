"""Acceptance tests for outcome feedback, decay and ranking adjustment (T16, S10)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from mnemora.context_engine import ContextRequest
from mnemora.curator.service import CuratorService
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.context_channels import SqliteLexicalMemoryChannel
from mnemora.infra.sqlite.memory_retrieval import SqliteMemoryRetrievalRepository
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.ingestion.gateway import IngestionGateway
from mnemora.ingestion.observation import Observation
from mnemora.memory.enums import (
    Confidence,
    FeedbackOutcome,
    IngestionChannel,
    MemoryState,
    MemoryType,
    SourceTrust,
)
from mnemora.memory.errors import MemoryNotFoundError, MemoryValidationError
from mnemora.memory.feedback import (
    FEEDBACK_RANK_CAP,
    SIGNAL_HALF_LIFE_DAYS,
    feedback_rank_adjustment,
    feedback_signal_weight,
    weighted_feedback,
)
from mnemora.proposals.enums import ProposalOrigin, ProposalStatus, ProposalTier
from mnemora.proposals.models import SupersedeOperation
from mnemora.retrieval.models import SearchQuery
from mnemora.retrieval.service import RetrievalService

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
TENANT = "default"
PROJECT = "proj-1"


class MutableClock:
    def __init__(self, current: datetime = NOW) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current

    def now(self) -> datetime:
        return self.current

    def advance(self, delta: timedelta) -> None:
        self.current = self.current + delta


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(tmp_path / "feedback.db", busy_timeout_ms=1000)
    apply_migrations(conn)
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture
def clock() -> MutableClock:
    return MutableClock(NOW)


@pytest.fixture
def curator(connection: sqlite3.Connection, clock: MutableClock) -> CuratorService:
    return CuratorService(SqliteMemoryUnitOfWork(connection), clock=clock)


def _ingest(
    curator: CuratorService,
    content: str,
    *,
    key: str = "key-1",
    session_id: str = "session-1",
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    kind: str = "fact",
    confidence: Confidence = Confidence.HIGH,
    channel: IngestionChannel = IngestionChannel.AGENT_ADAPTER,
) -> str:
    observation = Observation(
        tenant_id=tenant_id,
        project_id=project_id,
        memory_type=MemoryType.PROJECT_MEMORY,
        content=content,
        actor="developer",
        session_id=session_id,
        harness="pi",
        timestamp=curator._now(),
        event_type="observation",
        confidence=confidence,
        source_type="session",
        artifact_ref=f"artifact-{session_id}",
        evidence_refs=(f"artifact-{session_id}",),
        evidence_type="artifact",
        idempotency_key=key,
        kind=kind,  # type: ignore[arg-type]
    )
    return IngestionGateway(curator).ingest(observation, channel=channel).memory_id


def _active(curator: CuratorService, content: str, **kwargs: object) -> str:
    memory_id = _ingest(curator, content, **kwargs)
    curator.promote(memory_id, actor="reviewer")
    return memory_id


def _feedback(
    curator: CuratorService,
    memory_id: str,
    *,
    session_id: str = "session-1",
    outcome: FeedbackOutcome = FeedbackOutcome.USEFUL,
    channel: IngestionChannel = IngestionChannel.AGENT_ADAPTER,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    content: str | None = None,
):
    return curator.record_feedback(
        memory_id,
        tenant_id=tenant_id,
        project_id=project_id,
        session_id=session_id,
        outcome=outcome,
        actor="developer",
        channel=channel,
        content=content,
    )


def _count(connection: sqlite3.Connection, table: str) -> int:
    row = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
    assert row is not None
    return int(row[0])


def _item(connection: sqlite3.Connection, memory_id: str) -> sqlite3.Row:
    row = connection.execute(
        "SELECT state, confidence, current_version_id, valid_to FROM memory_items WHERE id = ?",
        (memory_id,),
    ).fetchone()
    assert row is not None
    return row


class _Row:
    def __init__(
        self,
        outcome: FeedbackOutcome,
        trust: SourceTrust,
        created: datetime,
        session_id: str = "session-1",
    ) -> None:
        self.outcome = outcome
        self.source_trust = trust
        self.created_at = created
        self.session_id = session_id


def test_signal_weight_halves_every_thirty_days_and_human_weighs_more() -> None:
    assert SIGNAL_HALF_LIFE_DAYS == 30.0
    zero = feedback_signal_weight(FeedbackOutcome.USEFUL, SourceTrust.AGENT, age=timedelta(0))
    thirty = feedback_signal_weight(
        FeedbackOutcome.USEFUL, SourceTrust.AGENT, age=timedelta(days=30)
    )
    sixty = feedback_signal_weight(
        FeedbackOutcome.USEFUL, SourceTrust.AGENT, age=timedelta(days=60)
    )
    assert zero == 1.0
    assert thirty == pytest.approx(0.5)
    assert sixty == pytest.approx(0.25)

    human = feedback_signal_weight(FeedbackOutcome.USEFUL, SourceTrust.USER, age=timedelta(0))
    agent = feedback_signal_weight(FeedbackOutcome.USEFUL, SourceTrust.AGENT, age=timedelta(0))
    untrusted = feedback_signal_weight(
        FeedbackOutcome.USEFUL, SourceTrust.UNTRUSTED, age=timedelta(0)
    )
    assert human == 2.0
    assert human > agent > untrusted
    assert untrusted == 0.0

    dead_end = feedback_signal_weight(FeedbackOutcome.DEAD_END, SourceTrust.AGENT, age=timedelta(0))
    corrected = feedback_signal_weight(
        FeedbackOutcome.CORRECTED, SourceTrust.AGENT, age=timedelta(0)
    )
    assert dead_end < 0 and corrected < 0


def test_weighted_feedback_and_rank_adjustment_have_a_small_cap() -> None:
    rows = [
        _Row(FeedbackOutcome.USEFUL, SourceTrust.USER, NOW - timedelta(days=30)) for _ in range(10)
    ]
    assert weighted_feedback(rows, NOW) == pytest.approx(10.0)
    assert feedback_rank_adjustment(rows, NOW) == FEEDBACK_RANK_CAP
    assert FEEDBACK_RANK_CAP == 2.0

    negative = [
        _Row(FeedbackOutcome.DEAD_END, SourceTrust.USER, NOW - timedelta(days=30))
        for _ in range(10)
    ]
    assert feedback_rank_adjustment(negative, NOW) == -FEEDBACK_RANK_CAP


def test_feedback_is_recorded_once_per_memory_session_and_outcome(
    connection: sqlite3.Connection, curator: CuratorService, clock: MutableClock
) -> None:
    memory = _active(curator, "Deploy uses WAL mode")
    before_events = _count(connection, "memory_events")

    first = _feedback(curator, memory, session_id="session-1")
    clock.advance(timedelta(minutes=1))
    replay = _feedback(curator, memory, session_id="session-1")
    other_outcome = _feedback(
        curator, memory, session_id="session-1", outcome=FeedbackOutcome.DEAD_END
    )
    other_session = _feedback(curator, memory, session_id="session-2")

    assert first.replayed is False
    assert first.feedback.outcome is FeedbackOutcome.USEFUL
    assert first.feedback.source_trust is SourceTrust.AGENT
    assert replay.replayed is True
    assert replay.feedback.id == first.feedback.id
    assert other_outcome.replayed is False
    assert other_session.replayed is False
    assert _count(connection, "memory_feedback") == 3
    assert _count(connection, "memory_events") == before_events + 3


def test_feedback_source_trust_is_server_assigned_from_channel(
    connection: sqlite3.Connection, curator: CuratorService
) -> None:
    memory = _active(curator, "Deploy uses WAL mode")

    human = _feedback(curator, memory, session_id="s-human", channel=IngestionChannel.HUMAN)
    agent = _feedback(curator, memory, session_id="s-agent", channel=IngestionChannel.AGENT_ADAPTER)
    unknown = _feedback(
        curator, memory, session_id="s-unknown", channel=IngestionChannel.TOOL_OUTPUT
    )

    assert human.feedback.source_trust is SourceTrust.USER
    assert agent.feedback.source_trust is SourceTrust.AGENT
    assert unknown.feedback.source_trust is SourceTrust.UNTRUSTED
    stored = {
        str(row["session_id"]): str(row["source_trust"])
        for row in connection.execute(
            "SELECT session_id, source_trust FROM memory_feedback"
        ).fetchall()
    }
    assert stored == {"s-human": "USER", "s-agent": "AGENT", "s-unknown": "UNTRUSTED"}


def test_feedback_rejects_invalid_input_without_writes(
    connection: sqlite3.Connection, curator: CuratorService
) -> None:
    memory = _active(curator, "Deploy uses WAL mode")
    before_feedback = _count(connection, "memory_feedback")
    before_events = _count(connection, "memory_events")
    before_proposals = _count(connection, "memory_proposals")

    with pytest.raises(MemoryNotFoundError):
        _feedback(curator, memory, tenant_id="other")
    with pytest.raises(MemoryNotFoundError):
        _feedback(curator, memory, project_id="proj-other")
    with pytest.raises(MemoryNotFoundError):
        _feedback(curator, "missing-memory")
    with pytest.raises(MemoryValidationError):
        _feedback(curator, memory, session_id="   ")
    with pytest.raises(MemoryValidationError):
        curator.record_feedback(
            memory,
            tenant_id=TENANT,
            project_id=PROJECT,
            session_id="session-1",
            outcome=FeedbackOutcome.USEFUL,
            actor="",
            channel=IngestionChannel.AGENT_ADAPTER,
        )
    with pytest.raises(MemoryValidationError):
        _feedback(curator, memory, session_id="sk-abcdefghijklmnopqrstuvwx")
    with pytest.raises(MemoryValidationError):
        _feedback(
            curator,
            memory,
            outcome=FeedbackOutcome.CORRECTED,
            content=None,
        )
    with pytest.raises(MemoryValidationError):
        _feedback(curator, memory, outcome=FeedbackOutcome.USEFUL, content="not allowed")
    with pytest.raises(MemoryValidationError):
        _feedback(
            curator,
            memory,
            outcome=FeedbackOutcome.CORRECTED,
            content="replace sk-abcdefghijklmnopqrstuvwx",
        )
    with pytest.raises(MemoryValidationError):
        _feedback(
            curator,
            memory,
            outcome=FeedbackOutcome.CORRECTED,
            content="x" * 2001,
        )
    with pytest.raises(ValueError):
        FeedbackOutcome("unknown")
    assert _count(connection, "memory_feedback") == before_feedback
    assert _count(connection, "memory_events") == before_events
    assert _count(connection, "memory_proposals") == before_proposals


def test_corrected_feedback_creates_one_replacement_proposal_only(
    connection: sqlite3.Connection, curator: CuratorService, clock: MutableClock
) -> None:
    memory = _active(curator, "Deploy uses MySQL")
    version_before = str(_item(connection, memory)["current_version_id"])

    first = _feedback(
        curator,
        memory,
        session_id="session-1",
        outcome=FeedbackOutcome.CORRECTED,
        content="Deploy uses PostgreSQL",
    )
    clock.advance(timedelta(minutes=1))
    replay = _feedback(
        curator,
        memory,
        session_id="session-1",
        outcome=FeedbackOutcome.CORRECTED,
        content="Deploy uses PostgreSQL",
    )

    assert first.replayed is False
    assert first.proposal is not None
    assert first.proposal.origin is ProposalOrigin.AGENT
    assert first.proposal.status is ProposalStatus.PENDING
    assert first.proposal.tier is ProposalTier.TIER_3
    assert replay.replayed is True
    assert replay.proposal is not None and replay.proposal.id == first.proposal.id
    assert _count(connection, "memory_feedback") == 1
    assert _count(connection, "memory_proposals") == 1
    operation = first.proposal.operations[0]
    assert isinstance(operation, SupersedeOperation)
    assert operation.memory_id == memory
    assert operation.version_id == version_before
    assert operation.content == "Deploy uses PostgreSQL"
    item = _item(connection, memory)
    assert str(item["current_version_id"]) == version_before
    assert str(item["state"]) == MemoryState.ACTIVE.value
    assert item["valid_to"] is None
    assert [
        (str(row["session_id"]), str(row["outcome"]), str(row["source_trust"]))
        for row in connection.execute(
            "SELECT session_id, outcome, source_trust FROM memory_feedback ORDER BY session_id"
        ).fetchall()
    ] == [("session-1", "corrected", "AGENT")]


def test_corrected_feedback_proposal_is_human_origin_when_feedback_is_human(
    connection: sqlite3.Connection, curator: CuratorService
) -> None:
    memory = _active(curator, "Deploy uses MySQL")
    result = _feedback(
        curator,
        memory,
        session_id="session-human",
        outcome=FeedbackOutcome.CORRECTED,
        channel=IngestionChannel.HUMAN,
        content="Deploy uses PostgreSQL",
    )
    assert result.feedback.source_trust is SourceTrust.USER
    assert result.proposal is not None
    assert result.proposal.origin is ProposalOrigin.HUMAN
    assert result.proposal.tier is ProposalTier.TIER_3


def test_corrected_feedback_requires_a_current_active_memory(
    connection: sqlite3.Connection, curator: CuratorService
) -> None:
    candidate = _ingest(curator, "Deploy uses MySQL", key="candidate")
    before_feedback = _count(connection, "memory_feedback")
    before_proposals = _count(connection, "memory_proposals")

    with pytest.raises(MemoryValidationError):
        _feedback(
            curator,
            candidate,
            outcome=FeedbackOutcome.CORRECTED,
            content="Deploy uses PostgreSQL",
        )
    assert _count(connection, "memory_feedback") == before_feedback
    assert _count(connection, "memory_proposals") == before_proposals


def test_ranking_adjusts_with_feedback_but_a_popular_memory_never_beats_a_constraint(
    connection: sqlite3.Connection, clock: MutableClock
) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection), clock=clock)
    plain = _active(curator, "deploy wal mode", key="plain")
    popular = _active(curator, "deploy wal mode " + "filler " * 20, key="popular")
    constraint = _active(
        curator,
        "deploy wal mode " + "filler " * 40,
        key="constraint",
        kind="constraint",
    )
    retrieval = RetrievalService(SqliteMemoryRetrievalRepository(connection, clock=clock))
    query = SearchQuery(tenant_id=TENANT, project_id=PROJECT, query="deploy wal mode")

    before = [result.memory_id for result in retrieval.search(query)]
    assert before[0] == constraint
    assert before.index(popular) > before.index(plain)

    for session in ("s1", "s2", "s3"):
        _feedback(
            curator,
            popular,
            session_id=session,
            channel=IngestionChannel.HUMAN,
        )

    after = [result.memory_id for result in retrieval.search(query)]
    assert after[0] == constraint
    assert after.index(popular) < after.index(plain)


def test_ranking_effect_decays_after_thirty_day_half_lives(
    connection: sqlite3.Connection, clock: MutableClock
) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection), clock=clock)
    plain = _active(curator, "deploy wal mode", key="plain")
    boosted = _active(curator, "deploy wal mode " + "filler " * 20, key="boosted")
    _feedback(curator, boosted, session_id="s1", channel=IngestionChannel.HUMAN)
    query = SearchQuery(tenant_id=TENANT, project_id=PROJECT, query="deploy wal mode")
    immediate = RetrievalService(SqliteMemoryRetrievalRepository(connection, clock=clock)).search(
        query
    )
    assert [result.memory_id for result in immediate] == [boosted, plain]

    clock.advance(timedelta(days=60))
    later = RetrievalService(SqliteMemoryRetrievalRepository(connection, clock=clock)).search(query)
    assert [result.memory_id for result in later] == [plain, boosted]


def test_ranking_pagination_is_exact_with_feedback_and_scoped(
    connection: sqlite3.Connection, clock: MutableClock
) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection), clock=clock)
    created = []
    for index in range(6):
        created.append(
            _active(
                curator,
                f"pagetoken item {index} " + "filler " * index,
                key=f"page-{index}",
            )
        )
    for session in ("s1", "s2"):
        _feedback(curator, created[5], session_id=session, channel=IngestionChannel.HUMAN)
    clock.advance(timedelta(days=60))
    retrieval = RetrievalService(SqliteMemoryRetrievalRepository(connection, clock=clock))
    query = SearchQuery(tenant_id=TENANT, project_id=PROJECT, query="pagetoken")
    full = [result.memory_id for result in retrieval.search(query)]
    paged: list[str] = []
    for offset in range(0, len(full), 2):
        page = retrieval.search(
            SearchQuery(
                tenant_id=TENANT,
                project_id=PROJECT,
                query="pagetoken",
                limit=2,
                offset=offset,
            )
        )
        paged.extend(result.memory_id for result in page)
    assert paged == full
    assert sorted(full) == sorted(created)

    other = _active(
        curator,
        "pagetoken item 5 " + "filler " * 5,
        key="other-project",
        project_id="proj-2",
    )
    other_results = retrieval.search(
        SearchQuery(tenant_id=TENANT, project_id="proj-2", query="pagetoken")
    )
    assert [result.memory_id for result in other_results] == [other]

    foreign = retrieval.search(
        SearchQuery(tenant_id="tenant-b", project_id=PROJECT, query="pagetoken")
    )
    assert foreign == []


def test_preferred_requires_two_useful_outcomes_from_distinct_sessions(
    connection: sqlite3.Connection, clock: MutableClock
) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection), clock=clock)
    memory = _active(curator, "Deploy uses WAL mode")
    retrieval = RetrievalService(SqliteMemoryRetrievalRepository(connection, clock=clock))
    query = SearchQuery(tenant_id=TENANT, project_id=PROJECT, query="deploy")

    assert retrieval.search(query)[0].preferred is False

    _feedback(curator, memory, session_id="s1")
    replay = _feedback(curator, memory, session_id="s1")
    assert replay.replayed is True
    assert retrieval.search(query)[0].preferred is False

    _feedback(curator, memory, session_id="s2")
    assert retrieval.search(query)[0].preferred is True

    untrusted_memory = _active(curator, "Deploy uses Redis", key="redis")
    for session in ("s3", "s4"):
        _feedback(
            curator,
            untrusted_memory,
            session_id=session,
            channel=IngestionChannel.TOOL_OUTPUT,
        )
    results = {result.memory_id: result for result in retrieval.search(query)}
    assert results[untrusted_memory].preferred is False


def test_time_never_changes_memory_state(
    connection: sqlite3.Connection, clock: MutableClock
) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection), clock=clock)
    memory = _active(curator, "Deploy uses WAL mode", confidence=Confidence.HIGH)
    _feedback(curator, memory, session_id="s1")
    clock.advance(timedelta(days=365))
    item = _item(connection, memory)
    assert str(item["state"]) == MemoryState.ACTIVE.value
    assert str(item["confidence"]) == Confidence.HIGH.value
    assert item["valid_to"] is None
    retrieval = RetrievalService(SqliteMemoryRetrievalRepository(connection, clock=clock))
    assert [
        result.memory_id
        for result in retrieval.search(
            SearchQuery(tenant_id=TENANT, project_id=PROJECT, query="deploy")
        )
    ] == [memory]


def test_lexical_context_channel_applies_feedback_ranking_after_constraints(
    connection: sqlite3.Connection, clock: MutableClock
) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection), clock=clock)
    plain = _active(curator, "deploy wal mode", key="plain")
    popular = _active(curator, "deploy wal mode " + "filler " * 20, key="popular")
    constraint = _active(
        curator,
        "deploy wal mode " + "filler " * 40,
        key="constraint",
        kind="constraint",
    )
    for session in ("s1", "s2", "s3"):
        _feedback(curator, popular, session_id=session, channel=IngestionChannel.HUMAN)
    channel = SqliteLexicalMemoryChannel(connection, clock=clock)
    request = ContextRequest(tenant_id=TENANT, project_id=PROJECT, query="deploy wal mode")

    ids = [candidate.memory_id for candidate in channel.search(request, limit=10)]

    assert ids.index(constraint) < ids.index(popular)
    assert ids.index(popular) < ids.index(plain)


def test_physical_delete_and_delete_by_origin_remove_feedback(
    connection: sqlite3.Connection, curator: CuratorService
) -> None:
    kept = _active(curator, "fact kept by other sessions", key="kept")
    _feedback(curator, kept, session_id="origin-session")
    _feedback(curator, kept, session_id="other-session")
    origin_only = _active(
        curator, "fact only from origin", key="origin", session_id="origin-session"
    )
    _feedback(curator, origin_only, session_id="another-session")

    result = curator.delete_by_origin(
        "origin-session",
        actor="reviewer",
        reason="remove origin",
        idempotency_key="origin-key",
        tenant_id=TENANT,
        project_id=PROJECT,
    )
    assert origin_only in result.deleted_memory_ids
    rows = [
        (str(row["session_id"]), str(row["outcome"]))
        for row in connection.execute(
            "SELECT session_id, outcome FROM memory_feedback ORDER BY session_id"
        ).fetchall()
    ]
    assert rows == [("other-session", "useful")]

    approval = curator.record_delete_approval(kept, actor="reviewer", reason="cleanup")
    curator.delete(kept, approval_id=approval.id)
    assert _count(connection, "memory_feedback") == 0
