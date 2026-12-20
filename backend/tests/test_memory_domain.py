"""Tests for the memory domain model (spec 7.1, 7.2, 7.5)."""

import uuid
from datetime import UTC, datetime
from enum import StrEnum

import pytest
from pydantic import BaseModel, ValidationError

from mnemora.memory.entities import (
    MemoryEvent,
    MemoryEvidence,
    MemoryItem,
    MemorySource,
    MemoryVersion,
)
from mnemora.memory.enums import Confidence, MemoryState, MemoryType
from mnemora.memory.errors import (
    DuplicateMemoryError,
    InvalidMemoryScopeError,
    InvalidMemoryTransitionError,
    MemoryConstraintError,
    MemoryDomainError,
    MemoryNotFoundError,
    MemoryValidationError,
)
from mnemora.memory.ingest import IngestResult

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def test_memory_enums_are_string_enums_with_exact_members() -> None:
    assert issubclass(MemoryType, StrEnum)
    assert issubclass(MemoryState, StrEnum)
    assert issubclass(Confidence, StrEnum)

    assert [member.value for member in MemoryType] == [
        "PROJECT_MEMORY",
        "PERSONAL_GLOBAL_KNOWLEDGE",
        "USER_MEMORY",
    ]
    assert [member.value for member in MemoryState] == [
        "CANDIDATE",
        "ACTIVE",
        "UNCERTAIN",
        "DEPRECATED",
        "DELETED",
    ]
    assert [member.value for member in Confidence] == [
        "LOW",
        "MEDIUM",
        "HIGH",
        "VERIFIED",
    ]


def test_domain_errors_are_typed_and_share_one_base() -> None:
    assert issubclass(MemoryValidationError, MemoryDomainError)
    assert issubclass(InvalidMemoryScopeError, MemoryValidationError)
    assert issubclass(MemoryNotFoundError, MemoryDomainError)
    assert issubclass(MemoryConstraintError, MemoryDomainError)
    assert issubclass(DuplicateMemoryError, MemoryConstraintError)
    assert issubclass(InvalidMemoryTransitionError, MemoryDomainError)


def _entities() -> list[BaseModel]:
    return [
        MemoryItem(
            project_id="proj-1",
            memory_type=MemoryType.PROJECT_MEMORY,
            content_hash="hash-1",
        ),
        MemoryVersion(
            memory_id="memory-1",
            version_number=1,
            content="content",
            content_hash="hash-1",
            actor="curator",
        ),
        MemorySource(
            project_id="proj-1",
            memory_id="memory-1",
            source_type="session",
            actor="developer",
        ),
        MemoryEvidence(
            project_id="proj-1",
            memory_id="memory-1",
            evidence_type="artifact",
            reference="artifact-1",
        ),
        MemoryEvent(
            project_id="proj-1",
            memory_id="memory-1",
            event_type="MEMORY_CREATED",
            actor="curator",
            confidence=Confidence.HIGH,
        ),
    ]


@pytest.mark.parametrize("entity", _entities())
def test_entities_are_frozen(entity: BaseModel) -> None:
    with pytest.raises(ValidationError):
        entity.created_at = NOW


def test_entity_defaults_follow_decision_d1_and_s2() -> None:
    item = MemoryItem(
        project_id="proj-1",
        memory_type=MemoryType.PROJECT_MEMORY,
        content_hash="hash-1",
    )

    assert uuid.UUID(item.id).version == 4
    assert item.tenant_id == "default"
    assert item.state is MemoryState.CANDIDATE
    assert item.confidence is Confidence.MEDIUM
    assert item.current_version_id is None
    assert item.created_at.tzinfo is not None


@pytest.mark.parametrize(
    "memory_type",
    [MemoryType.PERSONAL_GLOBAL_KNOWLEDGE, MemoryType.USER_MEMORY],
)
def test_global_memory_types_require_star_project(memory_type: MemoryType) -> None:
    with pytest.raises(ValidationError):
        MemoryItem(
            project_id="proj-1",
            memory_type=memory_type,
            content_hash="hash-1",
        )

    item = MemoryItem(project_id="*", memory_type=memory_type, content_hash="hash-1")
    assert item.project_id == "*"


def test_ingest_result_equality_compares_state_and_replay_flag() -> None:
    base = IngestResult(memory_id="memory-1", version_id="version-1", created=True)

    assert base == IngestResult(memory_id="memory-1", version_id="version-1", created=True)
    assert base != base.model_copy(update={"state": MemoryState.ACTIVE})
    assert base != base.model_copy(update={"replayed": True})


def test_event_defaults_keep_confidence_separate_from_state() -> None:
    event = MemoryEvent(
        project_id="proj-1",
        memory_id="memory-1",
        event_type="MEMORY_CREATED",
        actor="curator",
    )

    assert event.confidence is Confidence.MEDIUM
    assert event.evidence_refs == ()
    assert event.payload == {}
    assert uuid.UUID(event.id).version == 4
