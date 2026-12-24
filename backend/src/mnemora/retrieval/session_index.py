"""Bounded session-start memory index rendering (S8).

The index lists only approved (`ACTIVE`) memories that are currently valid at
the reference time. Candidate memories are represented only by a count. Items
are ordered constraints, decisions, gotchas, then the rest; whole items are
dropped instead of cutting text when the character limit would be exceeded.
Free text is secret-redacted and flattened to one line.
"""

from __future__ import annotations

from datetime import datetime

from mnemora.memory.enums import MemoryKind, MemoryScope
from mnemora.memory.validity import as_utc
from mnemora.retrieval.models import SessionIndex, SessionIndexItem, SessionIndexSource
from mnemora.security.scanning import redact_secret_spans
from mnemora.security.secret_rules_generated import SECRET_PATTERNS

SESSION_INDEX_CHAR_LIMIT = 1500
SESSION_INDEX_FOOTER = "Detalle: mnemora_memory get <id>"
SESSION_INDEX_REDACTION_MARKER = "[REDACTED]"
SESSION_INDEX_KIND_ORDER: dict[MemoryKind, int] = {
    MemoryKind.CONSTRAINT: 0,
    MemoryKind.DECISION: 1,
    MemoryKind.GOTCHA: 2,
}


def _clean_fragment(value: str) -> str:
    redacted, _ = redact_secret_spans(value, SECRET_PATTERNS, SESSION_INDEX_REDACTION_MARKER)
    return " ".join(redacted.split())


def _render_content(content: str, valid_from: datetime | None, scope: MemoryScope) -> str:
    rendered = _clean_fragment(content)
    if valid_from is not None:
        rendered = f"{rendered} (desde {as_utc(valid_from).strftime('%Y-%m')})"
    if scope is MemoryScope.GLOBAL:
        rendered = f"[global] {rendered}"
    return rendered


def build_session_index(
    *,
    tenant_id: str,
    project_id: str,
    source: SessionIndexSource,
    char_limit: int = SESSION_INDEX_CHAR_LIMIT,
) -> SessionIndex:
    """Render the bounded session index from one storage read result."""
    label = _clean_fragment(project_id)
    header = (
        f"Mnemora · proyecto {label} · "
        f"{source.current_count} vigentes, {source.candidate_count} por revisar"
    )
    if len(header) >= char_limit:
        return SessionIndex(
            tenant_id=tenant_id,
            project_id=project_id,
            text=header[:char_limit],
            current_count=source.current_count,
            candidate_count=source.candidate_count,
            items=(),
        )

    ordered = sorted(
        source.rows,
        key=lambda row: SESSION_INDEX_KIND_ORDER.get(row.kind, 3),
    )
    footer_cost = 1 + len(SESSION_INDEX_FOOTER)
    lines = [header]
    items: list[SessionIndexItem] = []
    used = len(header)
    for position, row in enumerate(ordered, start=1):
        ref = f"{row.kind.value[0]}{position}"
        content = _render_content(row.content, row.valid_from, row.scope)
        line = f"[{ref}] {row.kind.value:<12}{content}"
        next_used = used + 1 + len(line)
        if next_used + footer_cost > char_limit:
            break
        lines.append(line)
        used = next_used
        items.append(
            SessionIndexItem(
                ref=ref,
                memory_id=row.memory_id,
                kind=row.kind,
                content=content,
                valid_from=row.valid_from,
                scope=row.scope,
            )
        )
    if items:
        lines.append(SESSION_INDEX_FOOTER)
    return SessionIndex(
        tenant_id=tenant_id,
        project_id=project_id,
        text="\n".join(lines),
        current_count=source.current_count,
        candidate_count=source.candidate_count,
        items=tuple(items),
    )


__all__ = [
    "SESSION_INDEX_CHAR_LIMIT",
    "SESSION_INDEX_FOOTER",
    "SESSION_INDEX_KIND_ORDER",
    "SESSION_INDEX_REDACTION_MARKER",
    "build_session_index",
]
