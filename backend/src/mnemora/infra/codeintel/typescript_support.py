"""Shared helpers for the TypeScript/JavaScript code-intelligence adapters (D1, D9)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import PurePosixPath

# Resolution order for extensionless TypeScript/JavaScript relative specifiers (D9).
SOURCE_EXTENSIONS: tuple[str, ...] = (
    ".ts",
    ".tsx",
    ".mts",
    ".cts",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
)

# TypeScript ESM-style specifiers point at the emitted JavaScript extension.
EMITTED_TO_SOURCE_EXTENSION: dict[str, str] = {
    ".js": ".ts",
    ".jsx": ".tsx",
    ".mjs": ".mts",
    ".cjs": ".cts",
}

ImportBinding = tuple[str, str, str]  # (imported_name, local_name, binding_kind)


def module_qualified_name(relative_path: str) -> str:
    """Return the README module qualified name: path without its extension."""
    return PurePosixPath(relative_path).with_suffix("").as_posix()


def module_name(relative_path: str) -> str:
    """Return the module symbol name derived from the file stem."""
    return PurePosixPath(relative_path).stem


def encode_bindings(bindings: Sequence[ImportBinding]) -> str:
    """Encode import bindings into a deterministic compact JSON string for `extra`."""
    payload = [[imported, local, kind] for imported, local, kind in bindings]
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


def decode_bindings(raw: str) -> tuple[ImportBinding, ...]:
    """Decode bindings written by `encode_bindings`; malformed input yields an empty tuple."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return ()
    if not isinstance(data, list):
        return ()
    result: list[ImportBinding] = []
    for item in data:
        if (
            isinstance(item, list)
            and len(item) == 3
            and all(isinstance(part, str) and part for part in item)
        ):
            result.append((item[0], item[1], item[2]))
    return tuple(result)
