"""Deterministic symbol ids per D4 (sha256 over length-prefixed UTF-8 fields)."""

import hashlib
from collections.abc import Sequence

from mnemora.code_intel.kinds import SymbolKind
from mnemora.code_intel.paths import validate_relative_path


def length_prefixed_sha256(fields: Sequence[str]) -> str:
    """Return the sha256 hex digest over length-prefixed UTF-8 fields.

    Each field is encoded as UTF-8 and prefixed with its 8-byte big-endian byte
    length, so no concatenation of two different field tuples is ambiguous. This
    mirrors `mnemora.embeddings.hashing` without importing across contexts.
    """
    digest = hashlib.sha256()
    for field in fields:
        payload = field.encode("utf-8")
        digest.update(len(payload).to_bytes(8, "big"))
        digest.update(payload)
    return digest.hexdigest()


def symbol_id(
    tenant_id: str,
    project_id: str,
    relative_path: str,
    symbol_kind: SymbolKind,
    qualified_name: str,
) -> str:
    """Return the S8/D4 symbol id for the given identity fields.

    A file move changes `relative_path`, so the moved file gets new symbol ids
    (delete + add per D4).
    """
    if not tenant_id:
        raise ValueError("tenant_id must be non-empty")
    if not project_id:
        raise ValueError("project_id must be non-empty")
    if not qualified_name:
        raise ValueError("qualified_name must be non-empty")
    return length_prefixed_sha256(
        (
            tenant_id,
            project_id,
            validate_relative_path(relative_path),
            symbol_kind.value,
            qualified_name,
        )
    )
