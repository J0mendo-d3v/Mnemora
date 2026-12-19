"""Shared builders and SQL helpers for Phase 4 advisor persistence tests."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from mnemora.advisor import (
    AdvisorRequest,
    Alternative,
    AlternativeEvaluation,
    Confidence,
    DecisionOutcome,
    DecisionRecord,
    Dictamen,
    EvidenceStance,
    Impact,
    InterventionLevel,
    VerdictEvidenceKind,
    VerdictEvidenceRef,
    VerdictRecord,
    compute_output_hash,
)
from mnemora.code_intel.freshness import FreshnessStatus
from mnemora.config.pip import ProjectProfile
from mnemora.context_engine import (
    DEFAULT_CONTEXT_BUDGET_BYTES,
    BudgetReport,
    Citation,
    ContextItem,
    ContextItemKind,
    ContextPackage,
    ContextRequest,
    Provenance,
    compute_context_hash,
)
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import apply_migrations

TENANT = "default"
OTHER_TENANT = "other-tenant"
PROJECT = "proj-1"
OTHER_PROJECT = "proj-2"
NOW = "2026-02-03T00:00:00.000000+00:00"
CONTEXT_HASH = "a" * 64
OUTPUT_HASH = "b" * 64

ADVISOR_TABLES = (
    "advisor_project_profiles",
    "advisor_verdicts",
    "advisor_verdict_evidence",
    "advisor_decisions",
)

VERDICT_COLUMNS = (
    "id, tenant_id, project_id, created_at, question, impact, status, confidence, "
    "intervention_level, dictamen, context_hash, pip_version, effective_config, "
    "generator_id, generator_version, output_hash"
)


def open_database(path: Path) -> sqlite3.Connection:
    connection = connect(path, busy_timeout_ms=1000)
    apply_migrations(connection)
    return connection


def table_names(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {str(row[0]) for row in rows}


def index_names(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {str(row[0]) for row in rows}


def trigger_names(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'").fetchall()
    return {str(row[0]) for row in rows}


def insert_verdict(
    connection: sqlite3.Connection,
    verdict_id: str = "verdict-1",
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    status: str = "PROPOSED",
    impact: str = "LOW",
    confidence: str = "MEDIUM",
    intervention_level: str = "OBSERVATION",
    created_at: str = NOW,
) -> None:
    connection.execute(
        f"""
        INSERT INTO advisor_verdicts ({VERDICT_COLUMNS})
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            verdict_id,
            tenant_id,
            project_id,
            created_at,
            "Should we add a cache?",
            impact,
            status,
            confidence,
            intervention_level,
            "{}",
            CONTEXT_HASH,
            1,
            "{}",
            "rule-based",
            "1",
            OUTPUT_HASH,
        ),
    )


def insert_evidence(
    connection: sqlite3.Connection,
    *,
    verdict_id: str = "verdict-1",
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    kind: str = "MEMORY",
    ref_id: str = "memory-1",
    memory_id: str | None = "memory-1",
    position: int = 0,
    stance: str = "CONTEXT",
) -> None:
    connection.execute(
        """
        INSERT INTO advisor_verdict_evidence (
            tenant_id, project_id, verdict_id, kind, ref_id, memory_id, position, stance
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (tenant_id, project_id, verdict_id, kind, ref_id, memory_id, position, stance),
    )


def insert_decision(
    connection: sqlite3.Connection,
    decision_id: str = "decision-1",
    *,
    verdict_id: str = "verdict-1",
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    decided_by: str = "local-user",
    outcome: str = "ACCEPT",
    reason: str = "accepted",
    created_at: str = NOW,
) -> None:
    connection.execute(
        """
        INSERT INTO advisor_decisions (
            id, tenant_id, project_id, verdict_id, decided_by, outcome, reason, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            decision_id,
            tenant_id,
            project_id,
            verdict_id,
            decided_by,
            outcome,
            reason,
            created_at,
        ),
    )


def dictamen(context_hash: str = CONTEXT_HASH) -> Dictamen:
    return Dictamen(
        question="Should we add a cache?",
        context_and_constraints="Memory and constraints allow a bounded cache.",
        alternatives_considered=(
            AlternativeEvaluation(
                alternative_id="a1",
                supporting_evidence_refs=("memory-1",),
                opposing_evidence_refs=(),
                score=0.8,
                risks=("stale entries",),
            ),
        ),
        evidence_and_sources=("memory-1",),
        evaluation_and_risks="a1 leads on evidence.",
        recommendation="Adopt a1.",
        confidence=Confidence.MEDIUM,
        pip_version=1,
        effective_config={"advisor_mode": "assisted_decision"},
        context_hash=context_hash,
        generator_id="rule-based",
        generator_version="1",
    )


def verdict_record(
    verdict_id: str = "verdict-1",
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    status: object = None,
    impact: Impact = Impact.LOW,
    created_at: datetime | None = None,
) -> VerdictRecord:
    embedded = dictamen()
    data: dict[str, object] = {
        "id": verdict_id,
        "tenant_id": tenant_id,
        "project_id": project_id,
        "question": "Should we add a cache?",
        "impact": impact,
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
    if status is not None:
        data["status"] = status
    if created_at is not None:
        data["created_at"] = created_at
    return VerdictRecord(**data)


def evidence_ref(
    position: int | None = None,
    *,
    kind: VerdictEvidenceKind = VerdictEvidenceKind.MEMORY,
    ref_id: str = "memory-1",
    memory_id: str | None = "memory-1",
    stance: EvidenceStance = EvidenceStance.CONTEXT,
) -> VerdictEvidenceRef:
    return VerdictEvidenceRef(
        kind=kind,
        ref_id=ref_id,
        memory_id=memory_id,
        position=position,
        stance=stance,
    )


def decision_record(
    decision_id: str = "decision-1",
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    verdict_id: str = "verdict-1",
    outcome: DecisionOutcome = DecisionOutcome.ACCEPT,
    decided_by: str = "local-user",
    reason: str = "evidence is sufficient",
    created_at: datetime | None = None,
) -> DecisionRecord:
    data: dict[str, object] = {
        "id": decision_id,
        "tenant_id": tenant_id,
        "project_id": project_id,
        "verdict_id": verdict_id,
        "decided_by": decided_by,
        "outcome": outcome,
        "reason": reason,
    }
    if created_at is not None:
        data["created_at"] = created_at
    return DecisionRecord(**data)


def utc_time(hour: int = 12) -> datetime:
    return datetime(2026, 2, 3, hour, 0, tzinfo=UTC)


def context_item(
    kind: ContextItemKind = ContextItemKind.MEMORY,
    text: str = "sqlite wal journaling",
    score: float = 1.0,
    *,
    memory_id: str | None = "memory-1",
    version_id: str | None = "version-1",
    source_ids: tuple[str, ...] = ("source-1",),
    evidence_ids: tuple[str, ...] = ("evidence-1",),
    event_id: str | None = None,
    code_symbol_id: str | None = None,
    path: str | None = None,
    freshness: FreshnessStatus | None = None,
) -> ContextItem:
    """Build one context item with explicit provenance for advisor tests."""
    return ContextItem(
        kind=kind,
        text=text,
        score=score,
        channel_scores={"lexical": score},
        provenance=Provenance(
            memory_id=memory_id,
            version_id=version_id,
            source_ids=source_ids,
            evidence_ids=evidence_ids,
            event_id=event_id,
            code_symbol_id=code_symbol_id,
            path=path,
            freshness=freshness,
        ),
    )


def cite(
    citation_id: str, kind: ContextItemKind, label: str, locator: str | None = None
) -> Citation:
    """Build one package citation."""
    return Citation(citation_id=citation_id, kind=kind, label=label, locator=locator)


def context_package(
    sections: dict[ContextItemKind, tuple[ContextItem, ...]],
    *,
    citations: tuple[Citation, ...] = (),
    truncated: bool = False,
) -> ContextPackage:
    """Build a hashed context package from explicit sections."""
    bytes_used = sum(
        len(item.text.encode("utf-8")) for items in sections.values() for item in items
    )
    budget = BudgetReport(
        budget_bytes=max(DEFAULT_CONTEXT_BUDGET_BYTES, bytes_used),
        bytes_used=bytes_used,
        token_estimate=bytes_used // 4,
        truncated=truncated,
    )
    package = ContextPackage(
        items_by_section=sections,
        citations=citations,
        budget=budget,
        pip_version=1,
    )
    return package.model_copy(update={"context_hash": compute_context_hash(package)})


def profile(
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    **overrides: object,
) -> ProjectProfile:
    """Build an assisted-mode project profile."""
    return ProjectProfile(tenant_id=tenant_id, project_id=project_id, **overrides)  # type: ignore[arg-type]


def alternative(
    alternative_id: str = "a1", title: str = "Adopt SQLite WAL journaling"
) -> Alternative:
    """Build one caller-supplied alternative."""
    return Alternative(id=alternative_id, title=title)


def request_for(
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    question: str = "Should the project adopt SQLite WAL journaling?",
    alternatives: tuple[Alternative, ...] = (),
    impact: Impact = Impact.LOW,
    context_budget_bytes: int = DEFAULT_CONTEXT_BUDGET_BYTES,
) -> AdvisorRequest:
    """Build one advisor evaluation request."""
    return AdvisorRequest(
        tenant_id=tenant_id,
        project_id=project_id,
        question=question,
        alternatives=alternatives,
        impact=impact,
        context_budget_bytes=context_budget_bytes,
    )


class ScriptedContextBuilder:
    """Fake ContextBuilder returning a prepared package and recording requests."""

    def __init__(self, package: ContextPackage | None = None) -> None:
        self._package = package if package is not None else context_package({})
        self.requests: list[ContextRequest] = []

    def build(self, request: ContextRequest) -> ContextPackage:
        self.requests.append(request)
        return self._package
