"""Fault-injection classification tests for the evaluation harness."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from pydantic import ValidationError

from mnemora.code_intel.query_ports import CodeQueryValidationError
from mnemora.embeddings.errors import EmbeddingProviderUnavailableError
from mnemora.evaluation.failures import (
    _classify_gateway_exception,
    classify_exception,
    run_failure_scenarios,
    summarize_failures,
)
from mnemora.evaluation.isolation import FixedClock
from mnemora.ingestion.observation import Observation
from mnemora.memory.errors import MemoryStorageUnavailableError, MemoryValidationError


def test_exception_classification_categories() -> None:
    assert classify_exception(MemoryValidationError("x")) == "rejected_cleanly"
    assert classify_exception(CodeQueryValidationError("x")) == "rejected_cleanly"
    assert classify_exception(MemoryStorageUnavailableError("x")) == "degraded_gracefully"
    assert classify_exception(EmbeddingProviderUnavailableError("x")) == "degraded_gracefully"
    assert classify_exception(RuntimeError("boom")) == "crashed"
    assert classify_exception(sqlite3.OperationalError("database is locked")) == "crashed"


def test_gateway_storage_classification_handles_raw_busy_only_in_scenario() -> None:
    assert (
        _classify_gateway_exception(sqlite3.OperationalError("database is locked"))
        == "degraded_gracefully"
    )
    assert (
        _classify_gateway_exception(sqlite3.OperationalError("database is busy"))
        == "degraded_gracefully"
    )
    assert _classify_gateway_exception(MemoryStorageUnavailableError("x")) == (
        "degraded_gracefully"
    )
    assert _classify_gateway_exception(sqlite3.OperationalError("no such table")) == "crashed"


def test_observation_validation_error_is_rejected_cleanly() -> None:
    with pytest.raises(ValidationError) as exc_info:
        Observation(
            tenant_id="eval-fail",
            project_id="proj-fail",
            memory_type="project_memory",
            content="",
            actor="evaluation",
            session_id="evaluation",
            harness="evaluation",
            timestamp=FixedClock().now(),
            event_type="observation",
            artifact_ref="evidence:invalid",
            idempotency_key="invalid-observation",
        )
    assert classify_exception(exc_info.value) == "rejected_cleanly"


def test_failure_scenarios_cover_categories_without_crashes(tmp_path: Path) -> None:
    results = run_failure_scenarios(tmp_path / "failures", clock=FixedClock())
    by_name = {item["name"]: item for item in results}
    assert {
        "embedding_provider_unavailable",
        "database_busy_locked",
        "oversized_input",
        "malformed_input",
        "missing_code_project",
    } <= set(by_name)
    assert by_name["embedding_provider_unavailable"]["classification"] == "degraded_gracefully"
    assert by_name["database_busy_locked"]["classification"] == "degraded_gracefully"
    assert by_name["oversized_input"]["classification"] == "rejected_cleanly"
    assert by_name["malformed_input"]["classification"] == "rejected_cleanly"
    assert by_name["missing_code_project"]["classification"] == "rejected_cleanly"
    assert by_name["missing_code_project"]["observed"] == "project_not_found"

    summary = summarize_failures(results)
    assert summary["total"] == len(results)
    assert summary["crashed"] == 0
    assert summary["degraded_gracefully"] + summary["rejected_cleanly"] == len(results)
