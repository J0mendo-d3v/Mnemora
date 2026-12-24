"""Filter-before-retrieval and scope defense tests (S2, S3; D3)."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta, timezone

from advisor_support import decision_record, verdict_record
from context_engine_support import (
    NOW,
    OTHER_PROJECT,
    OTHER_TENANT,
    PROJECT,
    TENANT,
    RecordingConnection,
    add_memory,
    add_verdict,
    open_database,
    settings_for,
)
from mnemora.code_intel.freshness import FreshnessStatus
from mnemora.code_intel.kinds import Language
from mnemora.config.pip import ProjectProfile
from mnemora.context_engine import (
    CodeSymbolCandidate,
    ContextEngineService,
    ContextItemKind,
    ContextRequest,
    MemoryCandidate,
    RrfParams,
)
from mnemora.infra.sqlite.advisor_decisions import SqliteAdvisorDecisionRepository
from mnemora.infra.sqlite.advisor_profiles import SqliteAdvisorProfileRepository
from mnemora.infra.sqlite.advisor_verdicts import (
    SqliteAdvisorVerdictRepository,
    canonical_utc_text,
)
from mnemora.infra.sqlite.connection import transaction
from mnemora.infra.sqlite.context_channels import (
    SqliteLexicalMemoryChannel,
    build_context_engine,
)
from mnemora.infra.sqlite.context_decisions import SqliteAcceptedDecisionReader
from mnemora.infra.sqlite.context_provenance import SqliteMemoryProvenanceReader
from mnemora.memory.enums import Confidence, MemoryState


class FixedMemoryClock:
    """Clock returning the deterministic fixture timestamp."""

    def now(self) -> datetime:
        return NOW


class FaultyMemoryChannel:
    """Channel that returns prepared candidates regardless of the request scope."""

    def __init__(self, candidates: tuple[MemoryCandidate, ...]) -> None:
        self._candidates = candidates

    def search(self, request: ContextRequest, *, limit: int) -> tuple[MemoryCandidate, ...]:
        return self._candidates[:limit]


class FaultyCodeChannel:
    """Code channel that returns prepared candidates regardless of scope."""

    def __init__(self, candidates: tuple[CodeSymbolCandidate, ...]) -> None:
        self._candidates = candidates

    def search(self, request: ContextRequest, *, limit: int) -> tuple[CodeSymbolCandidate, ...]:
        return self._candidates[:limit]


def _memory(
    memory_id: str,
    text: str,
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    state: MemoryState = MemoryState.ACTIVE,
    score: float = 1.0,
) -> MemoryCandidate:
    return MemoryCandidate(
        memory_id=memory_id,
        version_id=f"version-{memory_id}",
        tenant_id=tenant_id,
        project_id=project_id,
        state=state,
        confidence=Confidence.HIGH,
        text=text,
        score=score,
    )


def _symbol(
    symbol_id: str,
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
) -> CodeSymbolCandidate:
    return CodeSymbolCandidate(
        symbol_id=symbol_id,
        tenant_id=tenant_id,
        project_id=project_id,
        qualified_name="pkg.models.User",
        name="User",
        file_path="pkg/models.py",
        language=Language.PYTHON,
        start_line=1,
        start_column=1,
        end_line=4,
        end_column=1,
        signature="class User",
        score=1.0,
        freshness=FreshnessStatus.SYNCED,
        stale=False,
    )


def test_lexical_channel_pushes_every_filter_into_sql(tmp_path) -> None:
    connection = open_database(tmp_path / "filters.db")
    try:
        in_scope = add_memory(connection, "wal mode keeps writes durable", reference="ref-1")
        add_memory(
            connection,
            "wal mode documented separately",
            source_type="documentation",
            reference="ref-2",
        )
        spy = RecordingConnection(connection)
        channel = SqliteLexicalMemoryChannel(spy, clock=FixedMemoryClock())  # type: ignore[arg-type]
        request = ContextRequest(
            tenant_id=TENANT,
            project_id=PROJECT,
            query="wal mode",
            source_kinds=("session",),
            date_from=NOW - timedelta(days=1),
            date_to=NOW + timedelta(days=1),
        )

        results = channel.search(request, limit=5)

        assert [candidate.memory_id for candidate in results] == [in_scope]
        assert len(spy.statements) == 1
        sql, params = spy.statements[0]
        assert "memory_fts MATCH ?" in sql
        assert "memory_fts.tenant_id = ?" in sql
        assert "memory_fts.project_id = ?" in sql
        assert "memory_fts.state IN (?)" in sql
        assert "memory_sources" in sql
        assert "strftime('%s', memory_items.created_at)" in sql
        assert ">= ?" in sql and "<= ?" in sql
        assert params == (
            "wal",
            "mode",
            "wal mode",
            canonical_utc_text(NOW),
            '"wal" OR "mode"',
            TENANT,
            PROJECT,
            "ACTIVE",
            canonical_utc_text(NOW),
            canonical_utc_text(NOW),
            "session",
            _epoch_micros(NOW - timedelta(days=1)),
            _epoch_micros(NOW + timedelta(days=1)),
            5,
        )
    finally:
        connection.close()


def test_distractor_corpus_never_appears_and_drops_nothing(tmp_path) -> None:
    path = tmp_path / "distractors.db"
    connection = open_database(path)
    try:
        settings = settings_for(path)
        keep = add_memory(connection, "wal mode keeps writes durable", reference="ref-keep")
        add_memory(
            connection,
            "wal mode foreign tenant copy",
            tenant_id=OTHER_TENANT,
            reference="ref-a",
        )
        add_memory(
            connection,
            "wal mode foreign project copy",
            project_id=OTHER_PROJECT,
            reference="ref-b",
        )
        add_memory(
            connection,
            "wal mode documented elsewhere",
            source_type="documentation",
            reference="ref-c",
        )
        add_memory(
            connection,
            "wal mode observed long ago",
            observed_at=NOW - timedelta(days=30),
            reference="ref-d",
            key="old-observation",
        )
        add_memory(
            connection,
            "wal mode uncertain claim",
            state=MemoryState.UNCERTAIN,
            reference="ref-e",
            key="uncertain-observation",
        )
        retired = add_memory(
            connection,
            "wal mode deprecated claim",
            state=MemoryState.DEPRECATED,
            reference="ref-f",
            key="deprecated-observation",
        )
        deleted = add_memory(
            connection,
            "wal mode deleted claim",
            state=MemoryState.DELETED,
            reference="ref-g",
            key="deleted-observation",
        )
        add_verdict(connection, "verdict-other", tenant_id=OTHER_TENANT)

        service = build_context_engine(connection, settings)
        request = ContextRequest(
            tenant_id=TENANT,
            project_id=PROJECT,
            query="wal mode",
            source_kinds=("session",),
            date_from=NOW - timedelta(days=1),
            date_to=NOW + timedelta(days=1),
        )

        result = service.build_detailed(request)

        assert result.diagnostics.scope_violations_dropped == 0
        memory_items = result.package.items_by_section.get(ContextItemKind.MEMORY, ())
        assert [item.provenance.memory_id for item in memory_items] == [keep]
        text = " ".join(
            item.text for items in result.package.items_by_section.values() for item in items
        )
        assert "ref-a" not in text and "ref-b" not in text and "ref-c" not in text
        assert "ref-d" not in text and "ref-e" not in text and "ref-f" not in text
        identifiers = {
            item.provenance.memory_id
            for items in result.package.items_by_section.values()
            for item in items
        }
        assert retired not in identifiers and deleted not in identifiers
    finally:
        connection.close()


def test_faulty_channels_foreign_items_are_dropped_and_counted(tmp_path) -> None:
    connection = open_database(tmp_path / "faulty.db")
    try:
        add_memory(connection, "wal mode keeps writes durable")
        service = ContextEngineService(
            lexical=FaultyMemoryChannel(
                (
                    _memory("mem-good", "wal mode keeps writes durable"),
                    _memory("mem-tenant", "foreign tenant", tenant_id=OTHER_TENANT),
                    _memory("mem-project", "foreign project", project_id=OTHER_PROJECT),
                    _memory("mem-uncertain", "wrong state", state=MemoryState.UNCERTAIN),
                    _memory("mem-retired", "retired", state=MemoryState.DEPRECATED),
                    _memory("mem-gone", "deleted", state=MemoryState.DELETED),
                )
            ),
            code=FaultyCodeChannel(
                (
                    _symbol("sym-good"),
                    _symbol("sym-tenant", tenant_id=OTHER_TENANT),
                )
            ),
            provenance=SqliteMemoryProvenanceReader(connection),
            decisions=SqliteAcceptedDecisionReader(connection),
            profile=SqliteAdvisorProfileRepository(connection),
        )
        request = ContextRequest(
            tenant_id=TENANT,
            project_id=PROJECT,
            query="wal mode",
            channels={"lexical": True, "semantic": False, "code": True},
        )

        result = service.build_detailed(request)

        sections = result.package.items_by_section
        assert [item.provenance.memory_id for item in sections["MEMORY"]] == ["mem-good"]
        assert [item.provenance.code_symbol_id for item in sections["CODE_SYMBOL"]] == ["sym-good"]
        assert result.diagnostics.scope_violations_dropped == 6
    finally:
        connection.close()


def _epoch_micros(value: datetime) -> int:
    delta = value - datetime(1970, 1, 1, tzinfo=UTC)
    return delta.days * 86400 * 1_000_000 + delta.seconds * 1_000_000 + delta.microseconds


def test_lexical_date_range_normalizes_offsets_naive_and_includes_bounds(tmp_path) -> None:
    connection = open_database(tmp_path / "dates.db")
    try:
        instant = datetime(2026, 2, 3, 12, 0, tzinfo=UTC)
        keep = add_memory(connection, "wal mode keeps writes durable", observed_at=instant)
        stored_offset = datetime(2026, 2, 3, 14, 0, tzinfo=timezone(timedelta(hours=2)))
        offset_id = add_memory(connection, "wal mode stored with offset", observed_at=stored_offset)
        naive_id = add_memory(
            connection, "wal mode stored naive", observed_at=datetime(2026, 2, 3, 12, 0)
        )
        channel = SqliteLexicalMemoryChannel(connection)
        base = {"tenant_id": TENANT, "project_id": PROJECT, "query": "wal mode"}

        offset_instant = datetime(2026, 2, 3, 14, 0, tzinfo=timezone(timedelta(hours=2)))
        expected = {keep, offset_id, naive_id}
        assert {
            item.memory_id
            for item in channel.search(
                ContextRequest(**base, date_from=offset_instant, date_to=offset_instant), limit=5
            )
        } == expected
        naive_instant = datetime(2026, 2, 3, 12, 0)
        assert {
            item.memory_id
            for item in channel.search(
                ContextRequest(**base, date_from=naive_instant, date_to=naive_instant), limit=5
            )
        } == expected
        later = offset_instant + timedelta(microseconds=1)
        earlier = offset_instant - timedelta(microseconds=1)
        assert channel.search(ContextRequest(**base, date_from=later), limit=5) == ()
        assert channel.search(ContextRequest(**base, date_to=earlier), limit=5) == ()
    finally:
        connection.close()


def test_lexical_query_sanitizes_fts_syntax_nul_unicode_and_long_text(tmp_path) -> None:
    connection = open_database(tmp_path / "sanitize.db")
    try:
        first = add_memory(connection, "wal mode keeps writes durable", reference="ref-one")
        second = add_memory(
            connection,
            "configuraci\u00f3n \u00f1and\u00fa tolera b\u00fasqueda",
            reference="ref-two",
        )
        channel = SqliteLexicalMemoryChannel(connection)
        base = {"tenant_id": TENANT, "project_id": PROJECT}
        syntax = ContextRequest(**base, query='wal "mode" ((( *')
        assert [item.memory_id for item in channel.search(syntax, limit=5)] == [first]
        with_nul = ContextRequest(**base, query="wal\x00 mode")
        assert [item.memory_id for item in channel.search(with_nul, limit=5)] == [first]
        unicode_query = ContextRequest(**base, query="configuraci\u00f3n \u00f1and\u00fa")
        assert [item.memory_id for item in channel.search(unicode_query, limit=5)] == [second]
        long_query = ContextRequest(**base, query="wal " + "-" * 4000 + " mode")
        assert first in [item.memory_id for item in channel.search(long_query, limit=5)]
    finally:
        connection.close()


def test_lexical_channel_never_interpolates_request_values_into_sql(tmp_path) -> None:
    connection = open_database(tmp_path / "params.db")
    try:
        add_memory(connection, "wal mode keeps writes durable", reference="ref-params")
        spy = RecordingConnection(connection)
        channel = SqliteLexicalMemoryChannel(spy)  # type: ignore[arg-type]
        request = ContextRequest(
            tenant_id="tenant-marker-9f",
            project_id="project-marker-9f",
            query='wal " marker-9f',
        )
        channel.search(request, limit=3)
        sql, params = spy.statements[0]
        assert "tenant-marker-9f" not in sql
        assert "project-marker-9f" not in sql
        assert 'wal " marker-9f' not in sql
        assert "tenant-marker-9f" in params
        assert "project-marker-9f" in params
    finally:
        connection.close()


class _CountingCursor:
    def __init__(self, cursor, fetched: list[int]) -> None:  # type: ignore[no-untyped-def]
        self._cursor = cursor
        self._fetched = fetched

    def fetchall(self):  # type: ignore[no-untyped-def]
        rows = self._cursor.fetchall()
        self._fetched.append(len(rows))
        return rows

    def __getattr__(self, name: str):  # type: ignore[no-untyped-def]
        return getattr(self._cursor, name)


class _CountingConnection:
    def __init__(self, connection) -> None:  # type: ignore[no-untyped-def]
        self._connection = connection
        self.statements: list[tuple[str, tuple[object, ...]]] = []
        self.fetched: list[int] = []

    def execute(self, sql: str, params: tuple[object, ...] = ()):  # type: ignore[no-untyped-def]
        self.statements.append((sql, tuple(params)))
        cursor = self._connection.execute(sql, params)
        return _CountingCursor(cursor, self.fetched)


def test_lexical_query_applies_limit_in_sql_over_five_thousand_memories(tmp_path) -> None:
    connection = open_database(tmp_path / "large.db")
    try:
        now = NOW.isoformat()
        count = 5000
        with transaction(connection):
            for index in range(count):
                memory_id = f"bulk-memory-{index:05d}"
                version_id = f"bulk-version-{index:05d}"
                content = f"wal mode bulk memory {index:05d}"
                digest = f"{index:064x}"
                connection.execute(
                    "INSERT INTO memory_items (id, tenant_id, project_id, memory_type, "
                    "state, confidence, content_hash, current_version_id, created_at, "
                    "updated_at) VALUES (?, ?, ?, 'PROJECT_MEMORY', 'ACTIVE', 'HIGH', ?, "
                    "NULL, ?, ?)",
                    (memory_id, TENANT, PROJECT, digest, now, now),
                )
                connection.execute(
                    "INSERT INTO memory_versions (id, tenant_id, project_id, memory_id, "
                    "version_number, content, content_hash, actor, created_at) "
                    "VALUES (?, ?, ?, ?, 1, ?, ?, 'tester', ?)",
                    (version_id, TENANT, PROJECT, memory_id, content, digest, now),
                )
                connection.execute(
                    "UPDATE memory_items SET current_version_id = ? WHERE id = ?",
                    (version_id, memory_id),
                )
                connection.execute(
                    "INSERT INTO memory_fts (memory_id, tenant_id, project_id, state, content) "
                    "VALUES (?, ?, ?, 'ACTIVE', ?)",
                    (memory_id, TENANT, PROJECT, content),
                )
        spy = _CountingConnection(connection)
        channel = SqliteLexicalMemoryChannel(spy)  # type: ignore[arg-type]
        request = ContextRequest(tenant_id=TENANT, project_id=PROJECT, query="wal mode")

        results = channel.search(request, limit=50)

        assert len(results) == 50
        assert len(spy.statements) == 1
        sql, params = spy.statements[0]
        assert "LIMIT ?" in sql
        assert params[-1] == 50
        assert spy.fetched == [50]
    finally:
        connection.close()


def test_decisions_honor_request_date_range(tmp_path) -> None:
    path = tmp_path / "decision_dates.db"
    connection = open_database(path)
    try:
        add_verdict(
            connection,
            "verdict-old",
            created_at=NOW - timedelta(days=5),
            question="Keep wal mode?",
        )
        add_verdict(connection, "verdict-mid", created_at=NOW, question="Keep wal mode?")
        add_verdict(
            connection,
            "verdict-new",
            created_at=NOW + timedelta(days=5),
            question="Keep wal mode?",
        )
        reader = SqliteAcceptedDecisionReader(connection)
        window = (NOW - timedelta(days=1), NOW + timedelta(days=1))

        listed = reader.list_accepted(
            tenant_id=TENANT,
            project_id=PROJECT,
            limit=10,
            date_from=window[0],
            date_to=window[1],
        )
        assert [decision.verdict_id for decision in listed] == ["verdict-mid"]
        exact = reader.list_accepted(
            tenant_id=TENANT,
            project_id=PROJECT,
            limit=10,
            date_from=NOW,
            date_to=NOW,
        )
        assert [decision.verdict_id for decision in exact] == ["verdict-mid"]

        service = build_context_engine(connection, settings_for(path))
        result = service.build_detailed(
            ContextRequest(
                tenant_id=TENANT,
                project_id=PROJECT,
                query="wal mode",
                date_from=window[0],
                date_to=window[1],
            )
        )
        decisions = result.package.items_by_section.get(ContextItemKind.DECISION, ())
        assert [item.provenance.decision_id for item in decisions] == ["verdict-mid"]
        assert result.diagnostics.scope_violations_dropped == 0
    finally:
        connection.close()


def test_decisions_are_skipped_when_source_kinds_excludes_decision(tmp_path) -> None:
    path = tmp_path / "decision_kinds.db"
    connection = open_database(path)
    try:
        add_verdict(connection, "verdict-1", question="Keep wal mode?")
        service = build_context_engine(connection, settings_for(path))

        excluded = service.build_detailed(
            ContextRequest(
                tenant_id=TENANT,
                project_id=PROJECT,
                query="wal mode",
                source_kinds=("session",),
            )
        )
        excluded_decision = next(
            entry for entry in excluded.diagnostics.channels if entry.channel == "decisions"
        )
        assert excluded_decision.used is False
        assert excluded_decision.reason == "source_kinds_excludes_decision"
        assert ContextItemKind.DECISION not in excluded.package.items_by_section
        assert excluded.diagnostics.decision_filters == (
            "tenant",
            "project",
            "source_kind",
            "term_overlap_rank",
            "candidate_limit",
        )

        included = service.build_detailed(
            ContextRequest(
                tenant_id=TENANT,
                project_id=PROJECT,
                query="wal mode",
                source_kinds=("session", "decision"),
            )
        )
        included_items = included.package.items_by_section.get(ContextItemKind.DECISION, ())
        assert [item.provenance.decision_id for item in included_items] == ["verdict-1"]
        assert included.diagnostics.decision_filters == excluded.diagnostics.decision_filters
    finally:
        connection.close()


def test_decisions_rank_by_query_overlap_then_recency_and_candidate_limit(tmp_path) -> None:
    path = tmp_path / "decision_rank.db"
    connection = open_database(path)
    try:
        add_verdict(
            connection,
            "verdict-weak",
            created_at=NOW + timedelta(hours=2),
            question="Unrelated topic",
            recommendation="none",
        )
        add_verdict(
            connection,
            "verdict-strong-old",
            created_at=NOW - timedelta(hours=2),
            question="wal mode journal",
            recommendation="keep wal",
        )
        add_verdict(
            connection,
            "verdict-strong-new",
            created_at=NOW,
            question="wal mode journal",
            recommendation="keep wal",
        )
        add_verdict(
            connection,
            "verdict-mid",
            created_at=NOW + timedelta(hours=1),
            question="journal durability",
            recommendation="keep wal",
        )
        SqliteAdvisorProfileRepository(connection).upsert(
            ProjectProfile(
                tenant_id=TENANT,
                project_id=PROJECT,
                rrf=RrfParams(candidate_limit=2),
            )
        )
        service = build_context_engine(connection, settings_for(path))

        result = service.build_detailed(
            ContextRequest(tenant_id=TENANT, project_id=PROJECT, query="wal mode journal")
        )

        decisions = result.package.items_by_section[ContextItemKind.DECISION]
        assert [item.provenance.decision_id for item in decisions] == [
            "verdict-strong-new",
            "verdict-strong-old",
        ]
        assert result.diagnostics.decision_filters == (
            "tenant",
            "project",
            "term_overlap_rank",
            "candidate_limit",
        )
    finally:
        connection.close()


def _insert_raw_memory(
    connection,
    memory_id: str,
    created_at: str,
    content: str,  # type: ignore[no-untyped-def]
) -> None:
    version_id = f"version-{memory_id}"
    digest = hashlib.sha256(memory_id.encode("utf-8")).hexdigest()
    connection.execute(
        "INSERT INTO memory_items (id, tenant_id, project_id, memory_type, state, "
        "confidence, content_hash, current_version_id, created_at, updated_at) "
        "VALUES (?, ?, ?, 'PROJECT_MEMORY', 'ACTIVE', 'HIGH', ?, NULL, ?, ?)",
        (memory_id, TENANT, PROJECT, digest, created_at, created_at),
    )
    connection.execute(
        "INSERT INTO memory_versions (id, tenant_id, project_id, memory_id, version_number, "
        "content, content_hash, actor, created_at) VALUES (?, ?, ?, ?, 1, ?, ?, 'tester', ?)",
        (version_id, TENANT, PROJECT, memory_id, content, digest, created_at),
    )
    connection.execute(
        "UPDATE memory_items SET current_version_id = ? WHERE id = ?",
        (version_id, memory_id),
    )
    connection.execute(
        "INSERT INTO memory_fts (memory_id, tenant_id, project_id, state, content) "
        "VALUES (?, ?, ?, 'ACTIVE', ?)",
        (memory_id, TENANT, PROJECT, content),
    )


def test_lexical_date_range_compares_mixed_stored_timestamp_formats(tmp_path) -> None:
    connection = open_database(tmp_path / "mixed_formats.db")
    try:
        formats = {
            "id-z": "2026-02-03T12:00:00Z",
            "id-offset": "2026-02-03T12:00:00+00:00",
            "id-naive": "2026-02-03 12:00:00",
            "id-micros": "2026-02-03T12:00:00.500000+00:00",
            "id-short": "2026-02-03T12:00:00.5+00:00",
        }
        for memory_id, created_at in formats.items():
            _insert_raw_memory(connection, memory_id, created_at, f"wal mode {memory_id}")
        channel = SqliteLexicalMemoryChannel(connection)
        base = {"tenant_id": TENANT, "project_id": PROJECT, "query": "wal mode"}
        instant = datetime(2026, 2, 3, 12, 0, tzinfo=UTC)

        exact = {
            item.memory_id
            for item in channel.search(
                ContextRequest(**base, date_from=instant, date_to=instant), limit=10
            )
        }
        assert exact == {"id-z", "id-offset", "id-naive"}

        whole_second = {
            item.memory_id
            for item in channel.search(
                ContextRequest(**base, date_from=instant, date_to=instant + timedelta(seconds=1)),
                limit=10,
            )
        }
        assert whole_second == set(formats)

        after = instant + timedelta(microseconds=1)
        later = {
            item.memory_id
            for item in channel.search(ContextRequest(**base, date_from=after), limit=10)
        }
        assert later == {"id-micros", "id-short"}
        before = instant - timedelta(microseconds=1)
        assert channel.search(ContextRequest(**base, date_to=before), limit=10) == ()
    finally:
        connection.close()


def test_provenance_reader_chunks_more_than_four_hundred_ids(tmp_path) -> None:
    connection = open_database(tmp_path / "provenance_chunks.db")
    try:
        memory_ids = [f"mem-{index:04d}" for index in range(450)]
        stamp = "2026-02-03T12:00:00+00:00"
        for memory_id in memory_ids:
            connection.execute(
                "INSERT INTO memory_items (id, tenant_id, project_id, memory_type, state, "
                "confidence, content_hash, current_version_id, created_at, updated_at) "
                "VALUES (?, ?, ?, 'PROJECT_MEMORY', 'ACTIVE', 'HIGH', ?, NULL, ?, ?)",
                (
                    memory_id,
                    TENANT,
                    PROJECT,
                    hashlib.sha256(memory_id.encode("utf-8")).hexdigest(),
                    stamp,
                    stamp,
                ),
            )
            connection.execute(
                "INSERT INTO memory_sources (id, tenant_id, project_id, memory_id, "
                "source_type, actor, created_at) VALUES (?, ?, ?, ?, 'session', 'tester', ?)",
                (f"src-{memory_id}", TENANT, PROJECT, memory_id, stamp),
            )
            connection.execute(
                "INSERT INTO memory_evidence (id, tenant_id, project_id, memory_id, "
                "source_id, evidence_type, reference, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'artifact', ?, ?)",
                (
                    f"evi-{memory_id}",
                    TENANT,
                    PROJECT,
                    memory_id,
                    f"src-{memory_id}",
                    f"ref-{memory_id}",
                    stamp,
                ),
            )
        reader = SqliteMemoryProvenanceReader(connection)

        resolved = reader.provenance_for(memory_ids, tenant_id=TENANT, project_id=PROJECT)

        assert len(resolved) == 450
        assert resolved["mem-0000"].source_ids == ("src-mem-0000",)
        assert resolved["mem-0399"].evidence_ids == ("evi-mem-0399",)
        assert resolved["mem-0400"].source_ids == ("src-mem-0400",)
        assert resolved["mem-0449"].evidence[0].reference == "ref-mem-0449"
    finally:
        connection.close()


def test_decisions_reader_orders_and_filters_on_raw_canonical_text(tmp_path) -> None:
    connection = open_database(tmp_path / "decision_raw.db")
    try:
        lower = datetime(2026, 1, 2, 3, 4, 5, 123456, tzinfo=UTC)
        upper = lower + timedelta(seconds=2)
        add_verdict(
            connection,
            "verdict-before",
            created_at=lower - timedelta(microseconds=1),
            question="Keep wal mode?",
        )
        add_verdict(connection, "verdict-lower", created_at=lower, question="Keep wal mode?")
        add_verdict(
            connection,
            "verdict-middle",
            created_at=lower + timedelta(seconds=1),
            question="Keep wal mode?",
        )
        add_verdict(connection, "verdict-upper", created_at=upper, question="Keep wal mode?")
        add_verdict(
            connection,
            "verdict-after",
            created_at=upper + timedelta(microseconds=1),
            question="Keep wal mode?",
        )
        spy = RecordingConnection(connection)
        reader = SqliteAcceptedDecisionReader(spy)  # type: ignore[arg-type]

        listed = reader.list_accepted(
            tenant_id=TENANT,
            project_id=PROJECT,
            limit=10,
            date_from=lower,
            date_to=upper,
        )

        assert [decision.verdict_id for decision in listed] == [
            "verdict-upper",
            "verdict-middle",
            "verdict-lower",
        ]
        assert len(spy.statements) == 1
        sql, params = spy.statements[0]
        assert "ORDER BY created_at DESC, id DESC" in sql
        assert "created_at >= ?" in sql
        assert "created_at <= ?" in sql
        assert "strftime" not in sql
        assert "substr" not in sql
        assert params == (
            TENANT,
            PROJECT,
            "ACCEPTED",
            canonical_utc_text(lower),
            canonical_utc_text(upper),
            10,
        )
    finally:
        connection.close()


def test_decisions_reader_bounds_through_repository_match_datetime_order(tmp_path) -> None:
    connection = open_database(tmp_path / "decision_repo_bounds.db")
    try:
        verdicts = SqliteAdvisorVerdictRepository(connection)
        decisions = SqliteAdvisorDecisionRepository(connection)
        lower = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
        upper = lower + timedelta(seconds=2)
        rows = (
            ("verdict-before", lower - timedelta(microseconds=1)),
            ("verdict-lower", lower),
            ("verdict-middle-naive", datetime(2026, 1, 2, 3, 4, 6)),
            (
                "verdict-middle-offset",
                datetime(2026, 1, 2, 5, 4, 6, tzinfo=timezone(timedelta(hours=2))),
            ),
            ("verdict-upper", upper),
            ("verdict-after", upper + timedelta(microseconds=1)),
        )
        for verdict_id, created_at in rows:
            verdicts.add(verdict_record(verdict_id, created_at=created_at))
            decisions.append(
                decision_record(
                    f"decision-{verdict_id}",
                    verdict_id=verdict_id,
                    created_at=created_at,
                )
            )
        stored = {
            str(row["id"]): str(row["created_at"])
            for row in connection.execute("SELECT id, created_at FROM advisor_verdicts")
        }
        for verdict_id, created_at in rows:
            assert stored[verdict_id] == canonical_utc_text(created_at)

        def _as_utc(value: datetime) -> datetime:
            return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

        expected = [
            verdict_id
            for verdict_id, created_at in sorted(
                (
                    (verdict_id, _as_utc(created_at))
                    for verdict_id, created_at in rows
                    if lower <= _as_utc(created_at) <= upper
                ),
                key=lambda item: (item[1], item[0]),
                reverse=True,
            )
        ]
        reader = SqliteAcceptedDecisionReader(connection)
        for date_from, date_to in (
            (lower, upper),
            (datetime(2026, 1, 2, 3, 4, 5), datetime(2026, 1, 2, 3, 4, 7)),
            (
                datetime(2026, 1, 2, 5, 4, 5, tzinfo=timezone(timedelta(hours=2))),
                datetime(2026, 1, 2, 5, 4, 7, tzinfo=timezone(timedelta(hours=2))),
            ),
        ):
            listed = reader.list_accepted(
                tenant_id=TENANT,
                project_id=PROJECT,
                limit=10,
                date_from=date_from,
                date_to=date_to,
            )
            assert [decision.verdict_id for decision in listed] == expected
        assert expected == [
            "verdict-upper",
            "verdict-middle-offset",
            "verdict-middle-naive",
            "verdict-lower",
        ]
    finally:
        connection.close()


def test_decisions_query_plan_uses_an_index(tmp_path) -> None:
    connection = open_database(tmp_path / "decision_plan.db")
    try:
        for index in range(20):
            add_verdict(
                connection,
                f"verdict-{index:02d}",
                created_at=NOW + timedelta(minutes=index),
            )
        spy = RecordingConnection(connection)
        SqliteAcceptedDecisionReader(spy).list_accepted(  # type: ignore[arg-type]
            tenant_id=TENANT,
            project_id=PROJECT,
            limit=10,
            date_from=NOW,
            date_to=NOW + timedelta(minutes=5),
        )
        sql, params = spy.statements[0]

        plan = connection.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()
        details = " ".join(str(row["detail"]) for row in plan)

        assert "advisor_verdicts" in details
        assert "USING INDEX" in details or "USING COVERING INDEX" in details
    finally:
        connection.close()


def test_decisions_scan_is_bounded_over_five_thousand_accepted_verdicts(tmp_path) -> None:
    path = tmp_path / "decision_scan.db"
    connection = open_database(path)
    try:
        with transaction(connection):
            for index in range(5000):
                add_verdict(
                    connection,
                    f"verdict-{index:05d}",
                    created_at=NOW + timedelta(seconds=index),
                    question=f"Keep wal mode? item {index}",
                )
        SqliteAdvisorProfileRepository(connection).upsert(
            ProjectProfile(
                tenant_id=TENANT,
                project_id=PROJECT,
                rrf=RrfParams(candidate_limit=5),
            )
        )
        spy = _CountingConnection(connection)
        service = build_context_engine(spy, settings_for(path))  # type: ignore[arg-type]

        result = service.build_detailed(
            ContextRequest(
                tenant_id=TENANT,
                project_id=PROJECT,
                query="wal mode",
                channels={"lexical": False, "semantic": False, "code": False},
            )
        )

        decisions = result.package.items_by_section[ContextItemKind.DECISION]
        assert len(decisions) == 5
        statement_sql, statement_params = next(
            (sql, params)
            for sql, params in spy.statements
            if "FROM advisor_verdicts" in sql and "ORDER BY" in sql
        )
        assert "strftime" not in statement_sql
        assert "substr" not in statement_sql
        assert "ORDER BY created_at DESC, id DESC" in statement_sql
        assert statement_params[-1] == 50
        assert spy.fetched
        assert max(spy.fetched) <= 50
        assert 50 in spy.fetched
    finally:
        connection.close()
