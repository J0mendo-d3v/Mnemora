"""Diagnostics contract for the backend process (spec 6.1, 17.2-A)."""

from pydantic import BaseModel, Field


class MigrationsDiagnostics(BaseModel):
    """Applied migration summary."""

    applied: int = Field(ge=0)
    latest_version: int | None = None
    latest_name: str | None = None


class DiagnosticsResponse(BaseModel):
    """Response contract for `GET /diagnostics`."""

    sqlite_version: str
    journal_mode: str
    foreign_keys: bool
    busy_timeout_ms: int = Field(ge=0)
    integrity_check: str
    migrations: MigrationsDiagnostics
    fts5_available: bool
    vector_extension_available: bool
    vector_version: str | None = None
