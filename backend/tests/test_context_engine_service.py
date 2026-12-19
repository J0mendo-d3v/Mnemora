"""Service wiring, profile resolution and redaction pattern tests (S2, S5; D3)."""

from __future__ import annotations

from context_engine_support import (
    PROJECT,
    TENANT,
    add_memory,
    open_database,
    settings_for,
)
from mnemora.config.pip import ProjectProfile
from mnemora.context_engine import (
    BLOCK_SECRET_PATTERNS,
    SECRET_PATTERNS,
    SINGLE_LINE_SECRET_PATTERNS,
    ChannelSelection,
    ContextRequest,
    scrub_text,
)
from mnemora.infra.sqlite.advisor_profiles import SqliteAdvisorProfileRepository
from mnemora.infra.sqlite.context_channels import build_context_engine
from mnemora.ingestion.sanitization import _SECRET_PATTERNS


def test_redaction_patterns_mirror_the_ingestion_sanitizer() -> None:
    ingestion = list(_SECRET_PATTERNS)
    assert ingestion[0].pattern.startswith("-----BEGIN ")
    assert [pattern.pattern for pattern in SINGLE_LINE_SECRET_PATTERNS] == [
        pattern.pattern for pattern in ingestion[1:]
    ]
    assert BLOCK_SECRET_PATTERNS
    assert any("PRIVATE KEY" in pattern.pattern for pattern in BLOCK_SECRET_PATTERNS)
    assert list(SECRET_PATTERNS) == [*BLOCK_SECRET_PATTERNS, *SINGLE_LINE_SECRET_PATTERNS]
    clean = scrub_text("plain wal mode note")
    assert clean.redactions == 0
    assert clean.text == "plain wal mode note"
    dirty = scrub_text("value " + "AKIA" + "ABCDEFGHIJKLMNOP" + " end")
    assert dirty.redactions == 1
    assert dirty.text == "value [REDACTED] end"


def test_profile_defaults_and_stored_budget_and_pip_version(tmp_path) -> None:
    path = tmp_path / "profile.db"
    connection = open_database(path)
    try:
        add_memory(connection, "wal mode keeps writes durable")
        service = build_context_engine(connection, settings_for(path))
        request = ContextRequest(
            tenant_id=TENANT, project_id=PROJECT, query="wal mode", budget_bytes=4096
        )

        default_package = service.build(request)

        assert default_package.budget.budget_bytes == 4096
        assert default_package.pip_version == 1
        assert default_package.algorithm_version == "context-engine-v2"

        profiles = SqliteAdvisorProfileRepository(connection)
        stored = profiles.upsert(
            ProjectProfile(
                tenant_id=TENANT,
                project_id=PROJECT,
                context_budget_bytes=2048,
            )
        )
        bumped = profiles.upsert(stored)
        assert bumped.profile_version == 2

        capped = service.build(
            ContextRequest(
                tenant_id=TENANT, project_id=PROJECT, query="wal mode", budget_bytes=8192
            )
        )

        assert capped.pip_version == 2
        assert capped.budget.budget_bytes == 2048
        assert capped.budget.bytes_used <= 2048
    finally:
        connection.close()


def test_disabled_channels_report_request_or_profile_reason(tmp_path) -> None:
    path = tmp_path / "disabled.db"
    connection = open_database(path)
    try:
        service = build_context_engine(connection, settings_for(path))
        request_off = ContextRequest(
            tenant_id=TENANT,
            project_id=PROJECT,
            query="wal mode",
            channels=ChannelSelection(lexical=False, semantic=False, code=False),
        )

        off_result = service.build_detailed(request_off)

        retrieval = {
            entry.channel: entry
            for entry in off_result.diagnostics.channels
            if entry.channel in ("lexical", "semantic", "code")
        }
        assert [retrieval[name].reason for name in ("lexical", "semantic", "code")] == [
            "disabled_by_request",
            "disabled_by_request",
            "disabled_by_request",
        ]
        assert all(entry.used is False for entry in off_result.diagnostics.channels[:3])

        SqliteAdvisorProfileRepository(connection).upsert(
            ProjectProfile(
                tenant_id=TENANT,
                project_id=PROJECT,
                channels=ChannelSelection(lexical=False, semantic=False, code=False),
            )
        )
        request_on = ContextRequest(
            tenant_id=TENANT,
            project_id=PROJECT,
            query="wal mode",
            channels=ChannelSelection(lexical=True, semantic=True, code=True),
        )

        on_result = service.build_detailed(request_on)

        assert [entry.reason for entry in on_result.diagnostics.channels[:3]] == [
            "disabled_by_profile",
            "disabled_by_profile",
            "disabled_by_profile",
        ]
    finally:
        connection.close()
