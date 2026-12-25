"""Weak duplicate-helper hints for code impact and the code guide (S5).

A duplicate-helper hint answers one bounded question about an indexed
callable: is there another indexed callable with the same name and the same
signature shape in a different file? It is advisory (`weak`), read-only over
the symbols the index already stores and never participates in ranking,
traversal or freshness. `signature_shape` is a deterministic normalization: it
ignores parameter names and whitespace while keeping arity, parameter types,
spread/optional/default markers and the return annotation.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from mnemora.code_intel.kinds import SymbolKind

if TYPE_CHECKING:
    from mnemora.code_intel.query_ports import CodeQueryReadPort, QuerySymbol
    from mnemora.code_intel.registration import RegisteredProject

DUPLICATE_HINT_LABEL = "weak"
MAX_DUPLICATE_HELPERS = 3
_DUPLICATE_CANDIDATE_LIMIT = 50
_CALLABLE_KINDS = frozenset({SymbolKind.FUNCTION, SymbolKind.METHOD})
_NON_CALLABLE_PREFIXES = (
    "class ",
    "interface ",
    "enum ",
    "type ",
    "namespace ",
    "import ",
)
_NAME_TOKEN = re.compile(r"[A-Za-z_$][\w$]*$")
_OPERATOR_PREFIXES = ("=", "public ", "private ", "protected ", "static ", "async ", "export ")


@dataclass(frozen=True, slots=True)
class DuplicateHelper:
    """One indexed helper in another file sharing name and signature shape."""

    label: str
    name: str
    qualified_name: str
    file_path: str
    start_line: int
    end_line: int


def _matching_index(text: str, start: int, open_char: str, close_char: str) -> int | None:
    depth = 0
    for index in range(start, len(text)):
        char = text[index]
        if char == open_char:
            depth += 1
        elif char == close_char:
            depth -= 1
            if depth == 0:
                return index
    return None


def _split_top_level(text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for char in text:
        if char in "([{<":
            depth += 1
        elif char in ")]}>" and depth > 0:
            depth -= 1
        if char == "," and depth == 0:
            parts.append("".join(current))
            current = []
            continue
        current.append(char)
    if "".join(current).strip():
        parts.append("".join(current))
    return [part.strip() for part in parts if part.strip()]


def _parameter_shape(parameter: str) -> str:
    cleaned = parameter.strip()
    spread = ""
    while cleaned.startswith("*"):
        spread += "*"
        cleaned = cleaned[1:].strip()
    if cleaned.startswith("..."):
        spread += "..."
        cleaned = cleaned[3:].strip()
    optional = ""
    if ":" in cleaned:
        name_part, _, rest = cleaned.partition(":")
        if name_part.strip().endswith("?"):
            optional = "?"
        annotation_part = rest
    else:
        annotation_part = ""
    default = "=?"
    depth = 0
    cut = len(annotation_part)
    for index, char in enumerate(annotation_part):
        if char in "([{<":
            depth += 1
        elif char in ")]}>" and depth > 0:
            depth -= 1
        elif char == "=" and depth == 0:
            cut = index
            break
    if cut < len(annotation_part):
        annotation = annotation_part[:cut]
    else:
        annotation = annotation_part
        default = ""
    if "?" in annotation and not optional:
        optional = "?"
        annotation = annotation.replace("?", "")
    annotation = " ".join(annotation.split()) or "_"
    return f"{spread}{optional}{annotation}{default}"


def _return_shape(tail: str) -> str:
    cleaned = tail.strip()
    if cleaned.startswith("->"):
        return_text = cleaned[2:]
    elif cleaned.startswith(":"):
        return_text = cleaned[1:]
    else:
        return ""
    for stop in ("=>", "{"):
        if stop in return_text:
            return_text = return_text.split(stop, 1)[0]
    return_text = return_text.strip().rstrip(";").strip()
    return " ".join(return_text.split())


def signature_shape(signature: str | None) -> str | None:
    """Return the deterministic shape of one callable signature, or None."""
    if signature is None:
        return None
    text = " ".join(signature.split())
    if not text:
        return None
    open_index = text.find("(")
    if open_index <= 0:
        return None
    close_index = _matching_index(text, open_index, "(", ")")
    if close_index is None:
        return None
    prefix = text[:open_index].strip()
    if prefix.lower().startswith(_NON_CALLABLE_PREFIXES):
        return None
    if not (_NAME_TOKEN.search(prefix) or prefix.endswith((")", "]"))):
        return None
    if prefix.startswith(("def ", "async def ")):
        name = prefix.split()[-1]
        if not _NAME_TOKEN.match(name):
            return None
    elif not prefix.startswith(_OPERATOR_PREFIXES) and not _NAME_TOKEN.match(prefix):
        # TypeScript methods and arrow properties end with the callable name.
        last = prefix.split()[-1]
        if not _NAME_TOKEN.match(last):
            return None
    parameters = _split_top_level(text[open_index + 1 : close_index])
    params_shape = ",".join(_parameter_shape(item) for item in parameters)
    return_text = _return_shape(text[close_index + 1 :])
    return f"({params_shape})->{return_text}"


def duplicate_helpers_for(
    read_port: CodeQueryReadPort,
    project: RegisteredProject,
    symbol: QuerySymbol,
) -> tuple[DuplicateHelper, ...]:
    """Return bounded same-name same-shape helpers in other indexed files."""
    if symbol.kind not in _CALLABLE_KINDS:
        return ()
    shape = signature_shape(symbol.signature)
    if shape is None:
        return ()
    candidates: Sequence[QuerySymbol] = read_port.find_symbols_by_name(
        symbol.name,
        tenant_id=project.tenant_id,
        project_id=project.project_id,
        limit=_DUPLICATE_CANDIDATE_LIMIT,
    )
    matches: list[DuplicateHelper] = []
    seen: set[tuple[str, int, str]] = set()
    for candidate in candidates:
        if candidate.id == symbol.id:
            continue
        if candidate.file_path == symbol.file_path:
            continue
        if candidate.kind is not symbol.kind or candidate.language is not symbol.language:
            continue
        if signature_shape(candidate.signature) != shape:
            continue
        key = (candidate.file_path, candidate.start_line, candidate.qualified_name)
        if key in seen:
            continue
        seen.add(key)
        matches.append(
            DuplicateHelper(
                label=DUPLICATE_HINT_LABEL,
                name=candidate.name,
                qualified_name=candidate.qualified_name,
                file_path=candidate.file_path,
                start_line=candidate.start_line,
                end_line=candidate.end_line,
            )
        )
    ordered = sorted(
        matches,
        key=lambda item: (
            item.file_path,
            item.start_line,
            item.end_line,
            item.qualified_name,
            item.name,
        ),
    )
    return tuple(ordered[:MAX_DUPLICATE_HELPERS])


__all__ = [
    "DUPLICATE_HINT_LABEL",
    "MAX_DUPLICATE_HELPERS",
    "DuplicateHelper",
    "duplicate_helpers_for",
    "signature_shape",
]
