"""Shared length-prefixed UTF-8 hashing for profile ids and cache keys (D4)."""

import hashlib
from collections.abc import Sequence


def length_prefixed_sha256(fields: Sequence[str]) -> str:
    """Return the sha256 hex digest over length-prefixed UTF-8 fields.

    Each field is encoded as UTF-8 and prefixed with its 8-byte big-endian byte
    length, so no concatenation of two different field tuples is ambiguous.
    """
    digest = hashlib.sha256()
    for field in fields:
        payload = field.encode("utf-8")
        digest.update(len(payload).to_bytes(8, "big"))
        digest.update(payload)
    return digest.hexdigest()
