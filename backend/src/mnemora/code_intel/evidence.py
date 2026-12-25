"""Portable bounded evidence tokens for handing a code location to a child agent (S6).

A token carries the project id, a repository-relative path, the line range and the
file SHA-256 recorded in the index, plus a version tag and an integrity checksum
over those fields. It never carries file contents. A parent agent hands the token
to a child agent, and the child revalidates it through the read-only validation
endpoint before reading the location. Validation is deterministic and rejects a
malformed token, a token of another project, a path outside the authorized root,
a stale hash (reporting the current hash) or a line range outside the current file.
Nothing is written and no repository code is executed.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
from dataclasses import dataclass

from mnemora.code_intel.discovery import ReadPathRejected, SkipReason, resolve_source_path
from mnemora.code_intel.filesystem import RepositoryFileSystem
from mnemora.code_intel.ids import length_prefixed_sha256
from mnemora.code_intel.index_ports import read_source_chunks
from mnemora.code_intel.paths import validate_relative_path
from mnemora.code_intel.registration import RegisteredProject

EVIDENCE_TOKEN_VERSION = "mnev1"
EVIDENCE_TOKEN_CHECKSUM_CHARS = 16
MAX_EVIDENCE_TOKEN_CHARS = 8192

EVIDENCE_MALFORMED = "malformed"
EVIDENCE_STALE_HASH = "stale_hash"
EVIDENCE_PATH_OUTSIDE_ROOT = "path_outside_root"
EVIDENCE_UNKNOWN_PROJECT = "unknown_project"
EVIDENCE_RANGE_OUT_OF_BOUNDS = "range_out_of_bounds"

_TOKEN_FIELDS = frozenset({"project_id", "path", "start_line", "end_line", "sha256"})
_BASE64URL_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_CHECKSUM_PATTERN = re.compile(rf"^[0-9a-f]{{{EVIDENCE_TOKEN_CHECKSUM_CHARS}}}$")
_STALE_READ_REASONS = frozenset({SkipReason.VANISHED, SkipReason.UNREADABLE})


@dataclass(frozen=True, slots=True)
class EvidenceToken:
    """The decoded fields of one evidence token (never file contents)."""

    project_id: str
    path: str
    start_line: int
    end_line: int
    sha256: str


@dataclass(frozen=True, slots=True)
class EvidenceValidationResult:
    """Result of validating one token against a registered project's current files."""

    valid: bool
    reason: str | None
    project_id: str | None
    path: str | None
    start_line: int | None
    end_line: int | None
    current_sha256: str | None


def _checksum(project_id: str, path: str, start_line: int, end_line: int, sha256: str) -> str:
    return length_prefixed_sha256(
        (
            EVIDENCE_TOKEN_VERSION,
            project_id,
            path,
            str(start_line),
            str(end_line),
            sha256,
        )
    )[:EVIDENCE_TOKEN_CHECKSUM_CHARS]


def _encode_payload(payload: dict[str, object]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def encode_evidence_token(
    *,
    project_id: str,
    path: str,
    start_line: int,
    end_line: int,
    sha256: str,
) -> str:
    """Encode the bounded token for one indexed location; never includes contents."""
    if not project_id:
        raise ValueError("project_id must be non-empty")
    validate_relative_path(path)
    if start_line < 1 or end_line < start_line:
        raise ValueError("line range must be positive and ordered")
    if not _SHA256_PATTERN.match(sha256):
        raise ValueError("sha256 must be 64 lowercase hex characters")
    payload = _encode_payload(
        {
            "project_id": project_id,
            "path": path,
            "start_line": start_line,
            "end_line": end_line,
            "sha256": sha256,
        }
    )
    encoded = base64.urlsafe_b64encode(payload).rstrip(b"=").decode("ascii")
    checksum = _checksum(project_id, path, start_line, end_line, sha256)
    token = f"{EVIDENCE_TOKEN_VERSION}.{encoded}.{checksum}"
    if len(token) > MAX_EVIDENCE_TOKEN_CHARS:
        raise ValueError("evidence token exceeds the maximum size")
    return token


def _decode_payload(encoded: str) -> dict[str, object] | None:
    if not encoded or not _BASE64URL_PATTERN.match(encoded) or len(encoded) % 4 == 1:
        return None
    try:
        raw = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
    except (binascii.Error, ValueError):
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    try:
        parsed = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(parsed, dict) or set(parsed) != _TOKEN_FIELDS:
        return None
    try:
        reencoded = _encode_payload(parsed)
    except (UnicodeEncodeError, ValueError, RecursionError, TypeError):
        return None
    if reencoded != raw:
        return None
    return parsed


def parse_evidence_token(token: str) -> EvidenceToken | None:
    """Parse a token; return None for any malformed, tampered or oversize input.

    The size cap is checked before any decode or parse, so decode and JSON work
    stay bounded; every payload the decoder or the field checks cannot read
    safely (invalid UTF-8, an unpaired surrogate escape, an integer over the
    interpreter's digit limit, nesting over its recursion budget) returns None
    instead of raising.
    """
    if not isinstance(token, str) or not token or len(token) > MAX_EVIDENCE_TOKEN_CHARS:
        return None
    parts = token.split(".")
    if len(parts) != 3:
        return None
    version, encoded, checksum = parts
    if version != EVIDENCE_TOKEN_VERSION:
        return None
    if not _CHECKSUM_PATTERN.match(checksum):
        return None
    parsed = _decode_payload(encoded)
    if parsed is None:
        return None
    project_id = parsed["project_id"]
    path = parsed["path"]
    start_line = parsed["start_line"]
    end_line = parsed["end_line"]
    sha256 = parsed["sha256"]
    if not isinstance(project_id, str) or not project_id:
        return None
    if not isinstance(path, str) or not path:
        return None
    if isinstance(start_line, bool) or not isinstance(start_line, int):
        return None
    if isinstance(end_line, bool) or not isinstance(end_line, int):
        return None
    if not isinstance(sha256, str) or not _SHA256_PATTERN.match(sha256):
        return None
    expected = _checksum(project_id, path, start_line, end_line, sha256)
    if not hmac.compare_digest(checksum, expected):
        return None
    return EvidenceToken(
        project_id=project_id,
        path=path,
        start_line=start_line,
        end_line=end_line,
        sha256=sha256,
    )


def _reject(reason: str, *, current_sha256: str | None = None) -> EvidenceValidationResult:
    return EvidenceValidationResult(
        valid=False,
        reason=reason,
        project_id=None,
        path=None,
        start_line=None,
        end_line=None,
        current_sha256=current_sha256,
    )


class EvidenceTokenService:
    """Read-only revalidation of an evidence token against the current files."""

    def __init__(self, *, file_system: RepositoryFileSystem) -> None:
        self._file_system = file_system

    def validate(self, project: RegisteredProject, token: str) -> EvidenceValidationResult:
        """Validate one token; a stale or malformed token is never accepted."""
        parsed = parse_evidence_token(token)
        if parsed is None:
            return _reject(EVIDENCE_MALFORMED)
        if parsed.project_id != project.project_id:
            return _reject(EVIDENCE_UNKNOWN_PROJECT)
        try:
            validate_relative_path(parsed.path)
            resolved = resolve_source_path(project, parsed.path, self._file_system)
        except ReadPathRejected as exc:
            if exc.reason in _STALE_READ_REASONS:
                return _reject(EVIDENCE_STALE_HASH)
            return _reject(EVIDENCE_PATH_OUTSIDE_ROOT)
        except ValueError:
            return _reject(EVIDENCE_PATH_OUTSIDE_ROOT)
        current_sha, line_count = self._current_state(project, parsed.path, resolved)
        if current_sha is None:
            return _reject(EVIDENCE_STALE_HASH)
        if not hmac.compare_digest(current_sha, parsed.sha256):
            return _reject(EVIDENCE_STALE_HASH, current_sha256=current_sha)
        if (
            parsed.start_line < 1
            or parsed.end_line < parsed.start_line
            or parsed.end_line > line_count
        ):
            return _reject(EVIDENCE_RANGE_OUT_OF_BOUNDS)
        return EvidenceValidationResult(
            valid=True,
            reason=None,
            project_id=parsed.project_id,
            path=parsed.path,
            start_line=parsed.start_line,
            end_line=parsed.end_line,
            current_sha256=current_sha,
        )

    def _current_state(
        self, project: RegisteredProject, relative_path: str, resolved: str
    ) -> tuple[str | None, int]:
        """Stream the file once for its SHA-256 and line count (never retained)."""
        digest = hashlib.sha256()
        newlines = 0
        size = 0
        last_byte = b""
        try:
            for chunk in read_source_chunks(
                self._file_system, project.canonical_root, relative_path, resolved
            ):
                if not chunk:
                    continue
                digest.update(chunk)
                newlines += chunk.count(b"\n")
                size += len(chunk)
                last_byte = chunk[-1:]
        except OSError:
            return None, 0
        if size == 0:
            return digest.hexdigest(), 0
        # A trailing newline terminates the last line; it starts no new one.
        line_count = newlines if last_byte == b"\n" else newlines + 1
        return digest.hexdigest(), line_count


__all__ = [
    "EVIDENCE_MALFORMED",
    "EVIDENCE_PATH_OUTSIDE_ROOT",
    "EVIDENCE_RANGE_OUT_OF_BOUNDS",
    "EVIDENCE_STALE_HASH",
    "EVIDENCE_TOKEN_CHECKSUM_CHARS",
    "EVIDENCE_TOKEN_VERSION",
    "EVIDENCE_UNKNOWN_PROJECT",
    "MAX_EVIDENCE_TOKEN_CHARS",
    "EvidenceToken",
    "EvidenceTokenService",
    "EvidenceValidationResult",
    "encode_evidence_token",
    "parse_evidence_token",
]
