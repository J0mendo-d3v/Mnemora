"""Service and pure-rule tests for reuse-rule proposals and duplicate hints (S5)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mnemora.code_intel.duplicate_helpers import (
    DUPLICATE_HINT_LABEL,
    MAX_DUPLICATE_HELPERS,
    duplicate_helpers_for,
    signature_shape,
)
from mnemora.code_intel.kinds import Language, SymbolKind
from mnemora.code_intel.query_ports import QuerySymbol
from mnemora.config.tiering import Tier2AutoApplyConfig
from mnemora.curator.reuse import (
    MAX_REUSE_DOMAIN_CHARS,
    MAX_REUSE_GUIDANCE_CHARS,
    MAX_REUSE_SYMBOL_CHARS,
    ReuseAnchorFacts,
)
from mnemora.curator.service import CuratorService
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.memory.enums import IngestionChannel, MemoryKind
from mnemora.proposals.enums import ProposalOrigin, ProposalStatus, ProposalTier
from mnemora.proposals.errors import ProposalNotFoundError, ProposalValidationError
from mnemora.proposals.models import CreateOperation

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
SHA = "b" * 64
SECRET = "sk-abcdefghijklmnopqrstuvwx"


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(tmp_path / "reuse.db", busy_timeout_ms=1000)
    apply_migrations(conn)
    try:
        yield conn
    finally:
        conn.close()


class _FakeAnchorIndex:
    def __init__(self, facts: ReuseAnchorFacts) -> None:
        self.facts = facts
        self.calls: list[tuple[str, str, str, str]] = []

    def resolve(
        self,
        *,
        tenant_id: str,
        project_id: str,
        entry_path: str,
        qualified_name: str,
    ) -> ReuseAnchorFacts:
        self.calls.append((tenant_id, project_id, entry_path, qualified_name))
        return self.facts


def _curator(connection: sqlite3.Connection, *, tier2_enabled: bool = False) -> CuratorService:
    tier2 = (
        Tier2AutoApplyConfig(enabled_projects=(("default", "proj-1"),)) if tier2_enabled else None
    )
    return CuratorService(
        SqliteMemoryUnitOfWork(connection),
        tier2_config=tier2,
        clock=lambda: NOW,
    )


def _counts(connection: sqlite3.Connection) -> tuple[int, int, int, int]:
    return (
        int(connection.execute("SELECT COUNT(*) FROM memory_proposals").fetchone()[0]),
        int(connection.execute("SELECT COUNT(*) FROM memory_items").fetchone()[0]),
        int(connection.execute("SELECT COUNT(*) FROM memory_anchors").fetchone()[0]),
        int(connection.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0]),
    )


def test_create_reuse_rule_stores_pending_tier3_convention_proposal(
    connection: sqlite3.Connection,
) -> None:
    curator = _curator(connection)
    index = _FakeAnchorIndex(
        ReuseAnchorFacts(project_found=True, file_sha256=SHA, symbol_found=True)
    )

    proposal = curator.create_reuse_rule(
        tenant_id="default",
        project_id="proj-1",
        domain_label="avatars",
        entry_path="pkg/avatars.py",
        symbol="pkg.avatars.load_avatar",
        guidance="reuse this loader for user avatars",
        actor="agent-1",
        channel=IngestionChannel.AGENT_ADAPTER,
        anchor_index=index,
    )

    assert index.calls == [("default", "proj-1", "pkg/avatars.py", "pkg.avatars.load_avatar")]
    assert proposal.status is ProposalStatus.PENDING
    assert proposal.tier is ProposalTier.TIER_3
    assert proposal.origin is ProposalOrigin.AGENT
    assert proposal.summary == ("Reuse rule for avatars: pkg.avatars.load_avatar in pkg/avatars.py")
    operation = proposal.operations[0]
    assert isinstance(operation, CreateOperation)
    assert operation.kind is MemoryKind.CONVENTION
    assert operation.content == (
        "Reuse pkg.avatars.load_avatar in pkg/avatars.py for avatars: "
        "reuse this loader for user avatars"
    )
    assert operation.anchor_path == "pkg/avatars.py"
    assert operation.anchor_qualified_name == "pkg.avatars.load_avatar"
    assert operation.anchor_file_sha256 == SHA
    assert operation.artifact_ref == "pkg/avatars.py"
    assert operation.evidence_refs == ("pkg/avatars.py",)
    assert operation.evidence_type == "reuse_rule"
    assert operation.source_type == "reuse_rule"
    assert operation.actor == "agent-1"
    assert _counts(connection) == (1, 0, 0, 1)


def test_create_reuse_rule_origin_follows_channel_and_file_only_anchor(
    connection: sqlite3.Connection,
) -> None:
    curator = _curator(connection)
    index = _FakeAnchorIndex(ReuseAnchorFacts(project_found=True, file_sha256=SHA))

    proposal = curator.create_reuse_rule(
        tenant_id="default",
        project_id="proj-1",
        domain_label="avatars",
        entry_path="pkg/avatars.py",
        symbol=None,
        guidance="reuse this loader for user avatars",
        actor="reviewer",
        channel=IngestionChannel.HUMAN,
        anchor_index=index,
    )

    assert proposal.origin is ProposalOrigin.HUMAN
    assert proposal.summary == "Reuse rule for avatars: pkg/avatars.py"
    operation = proposal.operations[0]
    assert isinstance(operation, CreateOperation)
    assert operation.anchor_qualified_name == ""
    assert operation.content == (
        "Reuse pkg/avatars.py for avatars: reuse this loader for user avatars"
    )
    assert index.calls == [("default", "proj-1", "pkg/avatars.py", "")]


def test_create_reuse_rule_is_never_tier2_or_auto_applied_with_tier2_enabled(
    connection: sqlite3.Connection,
) -> None:
    curator = _curator(connection, tier2_enabled=True)
    index = _FakeAnchorIndex(
        ReuseAnchorFacts(project_found=True, file_sha256=SHA, symbol_found=True)
    )

    proposal = curator.create_reuse_rule(
        tenant_id="default",
        project_id="proj-1",
        domain_label="avatars",
        entry_path="pkg/avatars.py",
        symbol="pkg.avatars.load_avatar",
        guidance="reuse this loader for user avatars",
        actor="reviewer",
        channel=IngestionChannel.HUMAN,
        anchor_index=index,
    )

    assert proposal.tier is ProposalTier.TIER_3
    assert proposal.status is ProposalStatus.PENDING
    assert _counts(connection) == (1, 0, 0, 1)


def test_create_reuse_rule_rejects_invalid_and_secret_input_without_writes(
    connection: sqlite3.Connection,
) -> None:
    curator = _curator(connection)
    index = _FakeAnchorIndex(
        ReuseAnchorFacts(project_found=True, file_sha256=SHA, symbol_found=True)
    )
    base: dict[str, object] = {
        "tenant_id": "default",
        "project_id": "proj-1",
        "domain_label": "avatars",
        "entry_path": "pkg/avatars.py",
        "symbol": "pkg.avatars.load_avatar",
        "guidance": "reuse this loader for user avatars",
        "actor": "agent-1",
        "channel": IngestionChannel.AGENT_ADAPTER,
        "anchor_index": index,
    }
    invalid: list[dict[str, object]] = [
        {"domain_label": "   "},
        {"domain_label": "x" * (MAX_REUSE_DOMAIN_CHARS + 1)},
        {"domain_label": f"leak {SECRET}"},
        {"entry_path": "../escape.py"},
        {"entry_path": "/abs/avatars.py"},
        {"entry_path": "pkg//avatars.py"},
        {"entry_path": f"pkg/{SECRET}.py"},
        {"symbol": "x" * (MAX_REUSE_SYMBOL_CHARS + 1)},
        {"symbol": "pkg.avatars.bad\x00name"},
        {"symbol": f"pkg.avatars.{SECRET}"},
        {"guidance": "   "},
        {"guidance": "x" * (MAX_REUSE_GUIDANCE_CHARS + 1)},
        {"guidance": f"use {SECRET}"},
        {"actor": "   "},
        {"actor": f"leak {SECRET}"},
        {"tenant_id": "   "},
        {"project_id": "   "},
    ]
    for override in invalid:
        with pytest.raises(ProposalValidationError):
            curator.create_reuse_rule(**{**base, **override})  # type: ignore[arg-type]
    assert _counts(connection) == (0, 0, 0, 0)
    assert index.calls == []


def test_create_reuse_rule_rejects_unknown_project_file_or_symbol(
    connection: sqlite3.Connection,
) -> None:
    curator = _curator(connection)
    base: dict[str, object] = {
        "tenant_id": "default",
        "project_id": "proj-1",
        "domain_label": "avatars",
        "entry_path": "pkg/avatars.py",
        "symbol": "pkg.avatars.load_avatar",
        "guidance": "reuse this loader",
        "actor": "agent-1",
        "channel": IngestionChannel.AGENT_ADAPTER,
    }

    missing_project = _FakeAnchorIndex(ReuseAnchorFacts(project_found=False))
    with pytest.raises(ProposalNotFoundError, match="project not found"):
        curator.create_reuse_rule(**{**base, "anchor_index": missing_project})  # type: ignore[arg-type]

    missing_file = _FakeAnchorIndex(ReuseAnchorFacts(project_found=True, file_sha256=None))
    with pytest.raises(ProposalValidationError, match="entry file is not indexed in this project"):
        curator.create_reuse_rule(**{**base, "anchor_index": missing_file})  # type: ignore[arg-type]

    missing_symbol = _FakeAnchorIndex(
        ReuseAnchorFacts(project_found=True, file_sha256=SHA, symbol_found=False)
    )
    with pytest.raises(ProposalValidationError, match="symbol not found in the indexed entry file"):
        curator.create_reuse_rule(**{**base, "anchor_index": missing_symbol})  # type: ignore[arg-type]

    file_only = _FakeAnchorIndex(ReuseAnchorFacts(project_found=True, file_sha256=SHA))
    proposal = curator.create_reuse_rule(
        **{**base, "symbol": None, "anchor_index": file_only}  # type: ignore[arg-type]
    )
    assert proposal.tier is ProposalTier.TIER_3
    assert _counts(connection) == (1, 0, 0, 1)


def test_signature_shape_ignores_parameter_names_and_marks_defaults() -> None:
    assert signature_shape("def load_avatar(user_id: str) -> bytes") == signature_shape(
        "def load_avatar(uid: str) -> bytes"
    )
    assert signature_shape("def load_avatar(user_id: str) -> bytes") != signature_shape(
        "def load_avatar(user_id: int) -> bytes"
    )
    assert signature_shape("def load_avatar(user_id: str) -> bytes") != signature_shape(
        "def load_avatar(user_id: str, size: int) -> bytes"
    )
    assert signature_shape("def load_avatar(user_id: str = 'x') -> bytes") != signature_shape(
        "def load_avatar(user_id: str) -> bytes"
    )
    assert signature_shape("export function loadAvatar(userId: string): Avatar") == (
        signature_shape("export function loadAvatar(id: string): Avatar")
    )
    assert signature_shape("def load_avatar(user_id) -> bytes") == signature_shape(
        "def load_avatar(other) -> bytes"
    )
    assert signature_shape(None) is None
    assert signature_shape("class Loader") is None


class _FakeHelperReadPort:
    def __init__(self, candidates: Sequence[QuerySymbol]) -> None:
        self._candidates = tuple(candidates)
        self.calls: list[tuple[str, str, str, int]] = []

    def find_symbols_by_name(
        self, name: str, *, tenant_id: str, project_id: str, limit: int = 20
    ) -> tuple[QuerySymbol, ...]:
        self.calls.append((name, tenant_id, project_id, limit))
        return self._candidates


def _symbol(
    identifier: str,
    *,
    file_path: str,
    name: str = "load_avatar",
    qualified_name: str | None = None,
    kind: SymbolKind = SymbolKind.FUNCTION,
    language: Language = Language.PYTHON,
    signature: str | None = "def load_avatar(user_id: str) -> bytes",
    start_line: int = 1,
) -> QuerySymbol:
    return QuerySymbol(
        id=identifier,
        tenant_id="default",
        project_id="proj-1",
        kind=kind,
        name=name,
        qualified_name=qualified_name or f"{file_path}.{name}",
        file_path=file_path,
        language=language,
        start_line=start_line,
        start_column=1,
        end_line=start_line + 1,
        end_column=1,
        signature=signature,
        exported=True,
        parent_symbol_id=None,
    )


class _Project:
    tenant_id = "default"
    project_id = "proj-1"


def test_duplicate_helpers_are_same_name_and_shape_in_other_files_bounded_deterministic() -> None:
    target = _symbol("s0", file_path="pkg/avatars.py", qualified_name="pkg.avatars.load_avatar")
    same_file = _symbol("s1", file_path="pkg/avatars.py", qualified_name="pkg.avatars.other")
    other_kind = _symbol(
        "s2",
        file_path="pkg/z.py",
        qualified_name="pkg.z.load_avatar",
        kind=SymbolKind.CLASS,
    )
    other_shape = _symbol(
        "s3",
        file_path="pkg/z.py",
        qualified_name="pkg.z.load_avatar_int",
        signature="def load_avatar(user_id: int) -> bytes",
    )
    z = _symbol("s4", file_path="pkg/z.py", qualified_name="pkg.z.load_avatar", start_line=5)
    legacy = _symbol(
        "s5", file_path="pkg/legacy/avatars.py", qualified_name="pkg.legacy.avatars.load_avatar"
    )
    extra = _symbol("s6", file_path="pkg/a.py", qualified_name="pkg.a.load_avatar", start_line=9)
    port = _FakeHelperReadPort([same_file, other_kind, other_shape, z, legacy, extra])

    hints = duplicate_helpers_for(port, _Project(), target)  # type: ignore[arg-type]

    assert port.calls == [("load_avatar", "default", "proj-1", 50)]
    assert [
        (item.label, item.file_path, item.qualified_name, item.start_line) for item in hints
    ] == [
        (DUPLICATE_HINT_LABEL, "pkg/a.py", "pkg.a.load_avatar", 9),
        (DUPLICATE_HINT_LABEL, "pkg/legacy/avatars.py", "pkg.legacy.avatars.load_avatar", 1),
        (DUPLICATE_HINT_LABEL, "pkg/z.py", "pkg.z.load_avatar", 5),
    ][:MAX_DUPLICATE_HELPERS]
    assert all(item.name == "load_avatar" and item.label == "weak" for item in hints)


def test_duplicate_helpers_need_a_signature_and_skip_modules() -> None:
    target = _symbol("s0", file_path="pkg/avatars.py", signature=None)
    candidate = _symbol(
        "s1", file_path="pkg/legacy/avatars.py", signature="def load_avatar(user_id: str) -> bytes"
    )
    port = _FakeHelperReadPort([candidate])
    assert duplicate_helpers_for(port, _Project(), target) == ()  # type: ignore[arg-type]
    module = _symbol(
        "s2",
        file_path="pkg/avatars.py",
        name="avatars",
        qualified_name="pkg.avatars",
        kind=SymbolKind.MODULE,
        signature=None,
    )
    assert duplicate_helpers_for(port, _Project(), module) == ()  # type: ignore[arg-type]
