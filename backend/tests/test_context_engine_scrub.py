"""Multi-line credential redaction tests for the Context Engine scrubber (S8, S11)."""

from __future__ import annotations

import random
from datetime import UTC, datetime

from context_engine_support import PROJECT, TENANT
from mnemora.code_intel.freshness import FreshnessStatus
from mnemora.code_intel.kinds import Language
from mnemora.context_engine import (
    ContextEngineService,
    ContextItemKind,
    ContextRequest,
    scrub_text,
)
from mnemora.context_engine.ports import (
    CodeSymbolCandidate,
    DecisionCandidate,
    EvidenceRecord,
    MemoryCandidate,
    MemoryProvenance,
)
from mnemora.memory.enums import Confidence, MemoryState

_FILLER = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
_MARKER = "[REDACTED]"


def _begin() -> str:
    """Return the opening private-key marker without a literal key in source."""
    return "-----BEGIN " + "PRIVATE KEY-----"


def _end() -> str:
    """Return the closing private-key marker without a literal key in source."""
    return "-----END " + "PRIVATE KEY-----"


def _body_lines(seed: int, count: int = 3, width: int = 64) -> list[str]:
    """Build deterministic base64-looking filler lines at runtime."""
    rng = random.Random(seed)
    return ["".join(rng.choice(_FILLER) for _ in range(width)) for _ in range(count)]


def _key_block(seed: int = 7, newline: str = "\n", body_count: int = 3) -> str:
    """Build one full private-key block at runtime with the requested newline."""
    lines = [_begin(), *_body_lines(seed, count=body_count), _end()]
    return newline.join(lines)


def test_private_key_block_is_redacted_as_one_whole_block() -> None:
    block = _key_block(seed=11)
    result = scrub_text(f"note before {block} note after")

    assert result.redactions == 1
    assert result.text == f"note before {_MARKER} note after"
    for line in _body_lines(seed=11):
        assert line not in result.text


def test_truncated_private_key_block_redacts_to_end_of_text() -> None:
    lines = [_begin(), *_body_lines(seed=13)]
    truncated = "\n".join(["lead in", *lines, "tail filler line"])

    result = scrub_text(truncated)

    assert result.redactions == 1
    assert result.text == f"lead in\n{_MARKER}"
    for line in _body_lines(seed=13):
        assert line not in result.text
    assert "tail filler line" not in result.text


def test_two_private_key_blocks_count_two_redactions() -> None:
    first = _key_block(seed=21, body_count=2)
    second = _key_block(seed=22, body_count=4)

    result = scrub_text(f"a {first} b {second} c")

    assert result.redactions == 2
    assert result.text == f"a {_MARKER} b {_MARKER} c"
    assert first not in result.text and second not in result.text


def test_private_key_block_with_crlf_is_redacted() -> None:
    block = _key_block(seed=31, newline="\r\n")

    result = scrub_text(f"before {block} after")

    assert result.redactions == 1
    assert result.text == f"before {_MARKER} after"
    for line in _body_lines(seed=31):
        assert line not in result.text


class _ListMemory:
    """Memory channel returning one prepared candidate."""

    def __init__(self, candidate: MemoryCandidate) -> None:
        self._candidate = candidate

    def search(self, request: ContextRequest, *, limit: int) -> tuple[MemoryCandidate, ...]:
        return (self._candidate,)


class _ListCode:
    """Code channel returning one prepared candidate."""

    def __init__(self, candidate: CodeSymbolCandidate) -> None:
        self._candidate = candidate

    def search(self, request: ContextRequest, *, limit: int) -> tuple[CodeSymbolCandidate, ...]:
        return (self._candidate,)


class _Provenance:
    """Provenance reader returning one evidence row with the given reference."""

    def __init__(self, reference: str) -> None:
        self._reference = reference

    def provenance_for(self, memory_ids, *, tenant_id: str, project_id: str):
        return {
            memory_id: MemoryProvenance(
                memory_id=memory_id,
                evidence=(
                    EvidenceRecord(
                        evidence_id="evi-1",
                        evidence_type="artifact",
                        reference=self._reference,
                    ),
                ),
            )
            for memory_id in memory_ids
        }


class _Decisions:
    """Decision reader returning one accepted verdict with the given question."""

    def __init__(self, question: str) -> None:
        self._question = question

    def list_accepted(self, **kwargs: object) -> tuple[DecisionCandidate, ...]:
        return (
            DecisionCandidate(
                verdict_id="verdict-1",
                tenant_id=TENANT,
                project_id=PROJECT,
                question=self._question,
                recommendation="recommend a1",
                created_at=datetime(2026, 2, 3, 12, 0, tzinfo=UTC),
            ),
        )


class _NoProfile:
    """Profile reader reporting no stored profile."""

    def get(self, tenant_id: str, project_id: str) -> None:
        return None


def test_service_redacts_blocks_in_memory_evidence_decision_and_code_text() -> None:
    block = _key_block(seed=41, body_count=3)
    body = _body_lines(seed=41)
    memory = MemoryCandidate(
        memory_id="mem-1",
        version_id="ver-1",
        tenant_id=TENANT,
        project_id=PROJECT,
        state=MemoryState.ACTIVE,
        confidence=Confidence.HIGH,
        text=f"deploy note {block}",
        score=1.0,
    )
    symbol = CodeSymbolCandidate(
        symbol_id="sym-1",
        tenant_id=TENANT,
        project_id=PROJECT,
        qualified_name="pkg.mod.loader",
        name="loader",
        file_path="pkg/mod.py",
        language=Language.PYTHON,
        start_line=1,
        start_column=1,
        end_line=2,
        end_column=1,
        signature=f"def loader(): {block}",
        score=1.0,
        freshness=FreshnessStatus.SYNCED,
        stale=False,
    )
    service = ContextEngineService(
        lexical=_ListMemory(memory),
        code=_ListCode(symbol),
        provenance=_Provenance(block),
        decisions=_Decisions(block),
        profile=_NoProfile(),
    )
    request = ContextRequest(
        tenant_id=TENANT,
        project_id=PROJECT,
        query="deploy note",
        channels={"lexical": True, "semantic": False, "code": True},
    )

    result = service.build_detailed(request)

    sections = result.package.items_by_section
    for kind in (
        ContextItemKind.MEMORY,
        ContextItemKind.EVIDENCE,
        ContextItemKind.CODE_SYMBOL,
        ContextItemKind.DECISION,
    ):
        items = sections[kind]
        assert items, f"missing section {kind}"
        assert all(_MARKER in item.text for item in items)
        assert all(line not in item.text for item in items for line in body)
    assert result.diagnostics.redactions == 4
    dumped = result.package.model_dump_json()
    assert all(line not in dumped for line in body)
