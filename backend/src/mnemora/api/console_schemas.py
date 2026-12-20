"""Pydantic response contracts for the read-only console API (Phase 6, D1)."""

from __future__ import annotations

import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from mnemora.code_intel.freshness import FreshnessStatus
from mnemora.code_intel.kinds import Language
from mnemora.console.evaluation import (
    MAX_EVALUATION_GENERATED_AT_CHARS,
    MAX_EVALUATION_SUMMARY_BYTES,
)
from mnemora.console.limits import (
    MAX_CONSOLE_FRESHNESS_REASON_CHARS,
    MAX_CONSOLE_FRESHNESS_REASONS,
    MAX_CONSOLE_ID_CHARS,
    MAX_CONSOLE_LANGUAGES,
    MAX_CONSOLE_LIST_OFFSET,
    MAX_CONSOLE_MEMORIES_LIMIT,
    MAX_CONSOLE_PROJECT_ID_CHARS,
    MAX_CONSOLE_PROJECTS_LIMIT,
    MAX_CONSOLE_SUMMARY_CHARS,
    MAX_CONSOLE_TIMESTAMP_CHARS,
)
from mnemora.memory.enums import Confidence, MemoryState, MemoryType

NonNegativeInt = Annotated[int, Field(ge=0)]
ProjectIdText = Annotated[str, Field(min_length=1, max_length=MAX_CONSOLE_PROJECT_ID_CHARS)]
ReasonText = Annotated[str, Field(min_length=1, max_length=MAX_CONSOLE_FRESHNESS_REASON_CHARS)]


class ConsoleModel(BaseModel):
    """Base response model allowing validation from domain dataclasses."""

    model_config = ConfigDict(from_attributes=True)


class ConsoleHealthModel(ConsoleModel):
    """Process liveness summary."""

    status: Literal["ok"] = "ok"
    uptime_seconds: float = Field(ge=0.0)


class ConsoleReadinessModel(ConsoleModel):
    """Database and migration readiness summary without internal details."""

    status: Literal["ready", "not_ready"]
    reason: Literal["database", "migrations"] | None = None
    migrations: NonNegativeInt | None = None


class ConsoleDiagnosticsModel(ConsoleModel):
    """Cheap database and migration summary; heavy probes stay on `/diagnostics`."""

    database: Literal["reachable"]
    migrations_applied: NonNegativeInt


class ConsoleEvaluationResponse(ConsoleModel):
    """Bounded projection of the latest integral evaluation report."""

    schema_version: int = Field(ge=1, le=1)
    generated_at: str = Field(min_length=1, max_length=MAX_EVALUATION_GENERATED_AT_CHARS)
    summary: dict[str, Any]

    @field_validator("summary")
    @classmethod
    def _bound_summary(cls, value: dict[str, Any]) -> dict[str, Any]:
        try:
            encoded = json.dumps(
                value,
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            ).encode("utf-8")
        except (TypeError, ValueError, RecursionError) as exc:
            raise ValueError("summary is not serializable") from exc
        if len(encoded) > MAX_EVALUATION_SUMMARY_BYTES:
            raise ValueError("summary exceeds the evaluation summary size limit")
        return value


class ConsoleOverviewResponse(ConsoleModel):
    """Response contract for `GET /v1/console/overview`."""

    version: str = Field(min_length=1, max_length=128)
    health: ConsoleHealthModel
    readiness: ConsoleReadinessModel
    diagnostics: ConsoleDiagnosticsModel | None = None
    memory_counts_by_state: dict[MemoryState, NonNegativeInt]
    memory_counts_by_type: dict[MemoryType, NonNegativeInt]
    memory_total: NonNegativeInt
    capture_session_count: NonNegativeInt
    pending_verdict_count: NonNegativeInt
    last_evaluation: ConsoleEvaluationResponse | None = None


class ConsoleProjectSummary(ConsoleModel):
    """One known project id with per-project counters."""

    project_id: ProjectIdText
    memories: NonNegativeInt
    code_files: NonNegativeInt
    code_symbols: NonNegativeInt
    capture_sessions: NonNegativeInt
    pending_verdicts: NonNegativeInt


class ConsoleProjectListResponse(ConsoleModel):
    """Response contract for `GET /v1/console/projects`."""

    limit: int = Field(ge=1, le=MAX_CONSOLE_PROJECTS_LIMIT)
    offset: int = Field(ge=0, le=MAX_CONSOLE_LIST_OFFSET)
    results: list[ConsoleProjectSummary] = Field(max_length=MAX_CONSOLE_PROJECTS_LIMIT)


class ConsoleLanguageFilesModel(ConsoleModel):
    """Indexed file count for one supported language."""

    language: Language
    files: NonNegativeInt


class ConsoleFreshnessModel(ConsoleModel):
    """Bounded freshness status computed by the existing freshness service."""

    status: FreshnessStatus
    is_current: bool
    created: NonNegativeInt
    modified: NonNegativeInt
    deleted: NonNegativeInt
    unchanged: NonNegativeInt
    skipped: NonNegativeInt
    parse_errors: NonNegativeInt
    reasons: list[ReasonText] = Field(max_length=MAX_CONSOLE_FRESHNESS_REASONS)


class ConsoleProjectIndexResponse(ConsoleModel):
    """Response contract for `GET /v1/console/projects/{project_id}/index`."""

    project_id: ProjectIdText
    registered: bool
    files: NonNegativeInt
    symbols: NonNegativeInt
    edges: NonNegativeInt
    languages: list[ConsoleLanguageFilesModel] = Field(max_length=MAX_CONSOLE_LANGUAGES)
    last_indexed_at: str | None = Field(default=None, max_length=MAX_CONSOLE_TIMESTAMP_CHARS)
    freshness: ConsoleFreshnessModel | None = None


class ConsoleMemorySummary(ConsoleModel):
    """Bounded memory list row that never carries full content bodies."""

    id: str = Field(min_length=1, max_length=MAX_CONSOLE_ID_CHARS)
    type: MemoryType
    state: MemoryState
    summary: str = Field(max_length=MAX_CONSOLE_SUMMARY_CHARS)
    confidence: Confidence
    created_at: str = Field(min_length=1, max_length=MAX_CONSOLE_TIMESTAMP_CHARS)
    updated_at: str = Field(min_length=1, max_length=MAX_CONSOLE_TIMESTAMP_CHARS)
    project_id: ProjectIdText


class ConsoleMemoryListResponse(ConsoleModel):
    """Response contract for `GET /v1/console/memories`."""

    limit: int = Field(ge=1, le=MAX_CONSOLE_MEMORIES_LIMIT)
    offset: int = Field(ge=0, le=MAX_CONSOLE_LIST_OFFSET)
    results: list[ConsoleMemorySummary] = Field(max_length=MAX_CONSOLE_MEMORIES_LIMIT)
