"""Section, citation, redaction, budget and determinism tests (S4, S5; D3, D4)."""

from __future__ import annotations

from datetime import timedelta

from context_engine_support import (
    NOW,
    OTHER_PROJECT,
    PROJECT,
    TENANT,
    add_memory,
    add_verdict,
    copy_corpus,
    open_database,
    settings_for,
)
from mnemora.context_engine import (
    BUDGET_OVERHEAD_BYTES,
    ContextItemKind,
    ContextRequest,
    compute_context_hash,
    measure_item_bytes,
)
from mnemora.infra.sqlite.context_channels import build_context_engine
from mnemora.memory.enums import MemoryKind, MemoryState


def _version_id(connection, memory_id: str) -> str:
    row = connection.execute(
        "SELECT current_version_id FROM memory_items WHERE id = ?", (memory_id,)
    ).fetchone()
    return str(row["current_version_id"])


def _kept_key() -> str:
    return "AKIA" + "ABCDEFGHIJKLMNOP"


def _kept_second_key() -> str:
    return "sk-" + "b" * 24


def test_sections_cover_constraints_memory_evidence_and_accepted_decisions(tmp_path) -> None:
    path = tmp_path / "sections.db"
    connection = open_database(path)
    try:
        constraint_id = add_memory(
            connection,
            "the wal mode service must validate scope first",
            reference="ref-must",
            kind=MemoryKind.CONSTRAINT,
        )
        memory_id = add_memory(
            connection,
            "wal mode keeps writes durable",
            reference="ref-wal",
        )
        uncertain_id = add_memory(
            connection,
            "wal mode claim needs confirmation",
            state=MemoryState.UNCERTAIN,
            reference="ref-uncertain",
            key="uncertain-claim",
        )
        add_verdict(
            connection,
            "verdict-new",
            created_at=NOW + timedelta(hours=1),
            question="Keep WAL?",
            recommendation="recommend a1",
        )
        add_verdict(
            connection,
            "verdict-old",
            created_at=NOW,
            question="Keep journal?",
            recommendation="recommend a2",
        )
        add_verdict(
            connection,
            "verdict-rejected",
            status="REJECTED",
            created_at=NOW + timedelta(hours=2),
        )
        add_verdict(
            connection,
            "verdict-proposed",
            status="PROPOSED",
            created_at=NOW + timedelta(hours=3),
        )
        add_verdict(
            connection,
            "verdict-elsewhere",
            project_id=OTHER_PROJECT,
            created_at=NOW + timedelta(hours=4),
        )
        service = build_context_engine(connection, settings_for(path))
        result = service.build_detailed(
            ContextRequest(tenant_id=TENANT, project_id=PROJECT, query="wal mode")
        )
        sections = result.package.items_by_section

        assert list(sections) == [
            ContextItemKind.CONSTRAINT,
            ContextItemKind.MEMORY,
            ContextItemKind.EVIDENCE,
            ContextItemKind.DECISION,
        ]
        assert [item.provenance.memory_id for item in sections[ContextItemKind.CONSTRAINT]] == [
            constraint_id
        ]
        assert [item.provenance.memory_id for item in sections[ContextItemKind.MEMORY]] == [
            memory_id
        ]
        assert all(
            item.provenance.memory_id != uncertain_id
            for items in sections.values()
            for item in items
        )
        assert [item.provenance.event_id for item in sections[ContextItemKind.DECISION]] == [
            "verdict-new",
            "verdict-old",
        ]
        assert [item.provenance.decision_id for item in sections[ContextItemKind.DECISION]] == [
            "verdict-new",
            "verdict-old",
        ]
        evidence = sections[ContextItemKind.EVIDENCE]
        assert len(evidence) == 2
        assert all(len(item.provenance.evidence_ids) == 1 for item in evidence)
        assert all(
            item.provenance.evidence_id == item.provenance.evidence_ids[0] for item in evidence
        )
        assert all(item.provenance.memory_id is None for item in evidence)
        citation_ids = [citation.citation_id for citation in result.package.citations]
        assert f"mem:{constraint_id}@{_version_id(connection, constraint_id)}" in citation_ids
        assert f"mem:{memory_id}@{_version_id(connection, memory_id)}" in citation_ids
        assert "dec:verdict-new" in citation_ids
        assert "dec:verdict-old" in citation_ids
        assert "dec:verdict-rejected" not in citation_ids
        assert "dec:verdict-proposed" not in citation_ids
        assert "dec:verdict-elsewhere" not in citation_ids
        assert sum(1 for value in citation_ids if value.startswith("evi:")) == 2
        assert result.diagnostics.scope_violations_dropped == 0
    finally:
        connection.close()


def test_uncertain_facts_appear_only_when_the_request_asks(tmp_path) -> None:
    path = tmp_path / "uncertain.db"
    connection = open_database(path)
    try:
        active_id = add_memory(connection, "wal mode keeps writes durable")
        uncertain_id = add_memory(
            connection,
            "wal mode claim needs confirmation",
            state=MemoryState.UNCERTAIN,
            key="uncertain-claim",
        )
        service = build_context_engine(connection, settings_for(path))

        default_request = ContextRequest(tenant_id=TENANT, project_id=PROJECT, query="wal mode")
        default_result = service.build_detailed(default_request)
        assert ContextItemKind.UNCERTAIN_FACT not in default_result.package.items_by_section

        uncertain_request = ContextRequest(
            tenant_id=TENANT,
            project_id=PROJECT,
            query="wal mode",
            state_filter=MemoryState.UNCERTAIN,
        )
        uncertain_result = service.build_detailed(uncertain_request)
        sections = uncertain_result.package.items_by_section
        assert list(sections) == [
            ContextItemKind.EVIDENCE,
            ContextItemKind.UNCERTAIN_FACT,
        ]
        uncertain_items = sections[ContextItemKind.UNCERTAIN_FACT]
        assert [item.provenance.memory_id for item in uncertain_items] == [uncertain_id]
        assert uncertain_items[0].text.startswith("UNCERTAIN: ")
        assert all(
            item.provenance.memory_id != active_id for items in sections.values() for item in items
        )
    finally:
        connection.close()


def test_credential_like_text_is_redacted_and_counted(tmp_path) -> None:
    path = tmp_path / "redaction.db"
    connection = open_database(path)
    try:
        raw_one = _kept_key()
        raw_two = _kept_second_key()
        add_memory(
            connection,
            f"the deploy key {raw_one} and {raw_two} must stay local",
            reference="ref-deploy",
            kind=MemoryKind.CONSTRAINT,
        )
        service = build_context_engine(connection, settings_for(path))

        result = service.build_detailed(
            ContextRequest(tenant_id=TENANT, project_id=PROJECT, query="deploy key")
        )
        items = result.package.items_by_section[ContextItemKind.CONSTRAINT]

        assert result.diagnostics.redactions == 2
        assert len(items) == 1
        assert items[0].text.count("[REDACTED]") == 2
        dumped = result.package.model_dump_json()
        assert raw_one not in dumped
        assert raw_two not in dumped
        assert raw_one not in items[0].text
        assert raw_two not in items[0].text
    finally:
        connection.close()


BUDGETS = (2048, 4096, 16384, 65536, 131072)


def _dense_corpus(connection) -> None:
    for index in range(16):
        keyword = "must remain consistent" if index % 4 == 0 else "keeps writes durable"
        content = f"wal mode rule {index} {keyword} " + (
            "detalle tecnico repetido del corpus denso " * (4 + index % 5)
        )
        add_memory(
            connection,
            content,
            reference=f"ref-{index:02d}-" + ("x" * 40),
            source_type="session" if index % 2 == 0 else "documentation",
        )
    for index in range(6):
        add_verdict(
            connection,
            f"verdict-{index:02d}",
            created_at=NOW + timedelta(hours=index),
            question=f"Should rule {index} keep wal mode?",
            recommendation="recommend a1 with bounded risk",
        )


def test_budget_is_guaranteed_across_budgets_on_a_dense_corpus(tmp_path) -> None:
    path = tmp_path / "budget.db"
    connection = open_database(path)
    try:
        _dense_corpus(connection)
        service = build_context_engine(connection, settings_for(path))
        totals = []
        for budget in BUDGETS:
            result = service.build_detailed(
                ContextRequest(
                    tenant_id=TENANT,
                    project_id=PROJECT,
                    query="wal mode",
                    budget_bytes=budget,
                )
            )
            package = result.package
            measured = BUDGET_OVERHEAD_BYTES + sum(
                measure_item_bytes(item)
                for items in package.items_by_section.values()
                for item in items
            )
            assert package.budget.budget_bytes == budget
            assert package.budget.bytes_used == measured <= budget
            assert package.budget.token_estimate == package.budget.bytes_used // 4
            assert package.context_hash == compute_context_hash(package)
            if package.budget.truncated:
                assert package.recoverable_pointers
            totals.append(sum(len(items) for items in package.items_by_section.values()))
        assert totals[0] < totals[-1]
        smallest = service.build_detailed(
            ContextRequest(
                tenant_id=TENANT,
                project_id=PROJECT,
                query="wal mode",
                budget_bytes=BUDGETS[0],
            )
        )
        assert smallest.package.budget.truncated is True
        assert smallest.package.recoverable_pointers
        largest = service.build_detailed(
            ContextRequest(
                tenant_id=TENANT,
                project_id=PROJECT,
                query="wal mode",
                budget_bytes=BUDGETS[-1],
            )
        )
        assert largest.package.budget.truncated is False
        assert largest.package.recoverable_pointers == ()
        assert totals[-1] == 16 + 16 + 6
    finally:
        connection.close()


def test_empty_package_corpus_only_keeps_decisions_and_no_truncation(tmp_path) -> None:
    path = tmp_path / "decisions_only.db"
    connection = open_database(path)
    try:
        add_verdict(connection, "verdict-only", question="Keep WAL?", recommendation="yes")
        service = build_context_engine(connection, settings_for(path))

        result = service.build_detailed(
            ContextRequest(tenant_id=TENANT, project_id=PROJECT, query="wal mode")
        )

        sections = result.package.items_by_section
        assert list(sections) == [ContextItemKind.DECISION]
        assert result.package.budget.truncated is False
        assert result.diagnostics.scope_violations_dropped == 0
        assert result.diagnostics.fused_candidates == 0
    finally:
        connection.close()


def test_package_and_hash_are_deterministic_across_insertion_order(tmp_path) -> None:
    source_path = tmp_path / "source.db"
    source = open_database(source_path)
    try:
        add_memory(
            source,
            "the wal mode service must validate scope",
            reference="ref-must",
            kind=MemoryKind.CONSTRAINT,
        )
        add_memory(source, "wal mode keeps writes durable", reference="ref-wal")
        add_memory(
            source,
            "wal mode claim needs confirmation",
            state=MemoryState.UNCERTAIN,
            key="uncertain-claim",
        )
        add_memory(source, "wal mode foreign copy", project_id=OTHER_PROJECT)
        add_verdict(source, "verdict-2", created_at=NOW + timedelta(hours=2))
        add_verdict(source, "verdict-1", created_at=NOW + timedelta(hours=1))
        add_verdict(source, "verdict-rejected", status="REJECTED")
        request = ContextRequest(tenant_id=TENANT, project_id=PROJECT, query="wal mode")
        first_service = build_context_engine(source, settings_for(source_path))
        first = first_service.build(request)
        again = first_service.build(request)
        assert first == again
        assert first.context_hash == again.context_hash

        shuffled_path = tmp_path / "shuffled.db"
        shuffled = open_database(shuffled_path)
        try:
            copy_corpus(source, shuffled, seed=11)
            second_service = build_context_engine(shuffled, settings_for(shuffled_path))
            second = second_service.build(request)
            assert second == first
            assert second.context_hash == first.context_hash
        finally:
            shuffled.close()
    finally:
        source.close()
