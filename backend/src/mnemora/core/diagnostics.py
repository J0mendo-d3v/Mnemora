"""Diagnostics contract for the backend process (spec 6.1, 17.2-A)."""

from typing import Literal

from pydantic import BaseModel, Field

EmbeddingProviderStatus = Literal["not_loaded", "loading", "available", "unavailable", "disabled"]


class MigrationsDiagnostics(BaseModel):
    """Applied migration summary."""

    applied: int = Field(ge=0)
    latest_version: int | None = None
    latest_name: str | None = None


class EmbeddingDiagnostics(BaseModel):
    """Non-sensitive embedding index, cache and model manifest status."""

    tables_present: bool
    profile_count: int = Field(ge=0)
    vector_count: int = Field(ge=0)
    cache_entries: int = Field(ge=0)
    manifest_verified: bool
    model_directory: str | None = None
    active_runtime: str | None = None
    active_precision: str | None = None
    provider_status: EmbeddingProviderStatus = "not_loaded"
    provider_reason: str | None = None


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
    embeddings: EmbeddingDiagnostics
