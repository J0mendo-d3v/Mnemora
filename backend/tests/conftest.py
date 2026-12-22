"""Shared pytest fixtures."""

from pathlib import Path

import pytest

from mnemora.config.settings import Settings


@pytest.fixture
def tmp_settings(tmp_path: Path) -> Settings:
    """Settings pointing at a throwaway SQLite file outside the worktree."""
    return Settings(
        database_path=tmp_path / "mnemora.db",
        sqlite_busy_timeout_ms=1000,
        allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
    )
