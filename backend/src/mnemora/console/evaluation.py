"""Safe read-only loader for the latest integral evaluation report summary."""

from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path

EVALUATION_SCHEMA_VERSION = 1
MAX_EVALUATION_REPORT_BYTES = 256 * 1024
MAX_EVALUATION_SUMMARY_BYTES = 64 * 1024
MAX_EVALUATION_GENERATED_AT_CHARS = 128
MAX_EVALUATION_JSON_DEPTH = 32


@dataclass(frozen=True, slots=True)
class EvaluationReportSummary:
    """Bounded report projection exposed by the console API."""

    schema_version: int
    generated_at: str
    summary: dict[str, object]


def _reject_json_constant(value: str) -> object:
    raise ValueError(f"unsupported JSON constant: {value}")


def _report_entries(directory_fd: int) -> list[tuple[int, str, int]]:
    entries: list[tuple[int, str, int]] = []
    for name in os.listdir(directory_fd):
        if len(name) > 255 or not name.startswith("evaluation-") or not name.endswith(".json"):
            continue
        try:
            info = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        entries.append((info.st_mtime_ns, name, info.st_size))
    return entries


def _read_regular_file(directory_fd: int, name: str) -> bytes | None:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(name, flags, dir_fd=directory_fd)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None
        if info.st_size < 0 or info.st_size > MAX_EVALUATION_REPORT_BYTES:
            return None
        chunks: list[bytes] = []
        remaining = MAX_EVALUATION_REPORT_BYTES + 1
        while remaining > 0:
            chunk = os.read(fd, min(remaining, 8192))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
    except OSError:
        return None
    finally:
        os.close(fd)
    data = b"".join(chunks)
    if len(data) > MAX_EVALUATION_REPORT_BYTES:
        return None
    return data


def _within_json_depth(value: object, max_depth: int) -> bool:
    stack: list[tuple[object, int]] = [(value, 0)]
    while stack:
        current, depth = stack.pop()
        if depth > max_depth:
            return False
        if isinstance(current, dict):
            stack.extend((item, depth + 1) for item in current.values())
        elif isinstance(current, list):
            stack.extend((item, depth + 1) for item in current)
    return True


def _parse_report(data: bytes) -> EvaluationReportSummary | None:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    try:
        payload = json.loads(text, parse_constant=_reject_json_constant)
    except (ValueError, TypeError, RecursionError):
        return None
    if not _within_json_depth(payload, MAX_EVALUATION_JSON_DEPTH):
        return None
    if not isinstance(payload, dict):
        return None
    raw_version = payload.get("schema_version")
    if isinstance(raw_version, bool) or not isinstance(raw_version, int):
        return None
    if raw_version != EVALUATION_SCHEMA_VERSION:
        return None
    generated_at = payload.get("generated_at")
    if (
        not isinstance(generated_at, str)
        or not generated_at
        or len(generated_at) > MAX_EVALUATION_GENERATED_AT_CHARS
    ):
        return None
    raw_summary = payload.get("summary")
    if not isinstance(raw_summary, dict):
        return None
    try:
        encoded_summary = json.dumps(
            raw_summary,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        return None
    if len(encoded_summary) > MAX_EVALUATION_SUMMARY_BYTES:
        return None
    summary: dict[str, object] = {}
    for key, value in raw_summary.items():
        summary[str(key)] = value
    return EvaluationReportSummary(
        schema_version=raw_version,
        generated_at=generated_at,
        summary=summary,
    )


def load_latest_evaluation_report(evaluation_dir: Path) -> EvaluationReportSummary | None:
    """Return the newest regular report summary inside `evaluation_dir`, or None.

    The directory and candidate files are opened without following symlinks,
    reads are bounded to 256 KiB, and invalid or oversized reports are treated
    as unavailable so no internals leak through the API.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_DIRECTORY", 0)
    try:
        directory_fd = os.open(evaluation_dir, flags)
    except OSError:
        return None
    try:
        entries = _report_entries(directory_fd)
        if not entries:
            return None
        entries.sort(key=lambda item: (item[0], item[1]), reverse=True)
        _, name, size = entries[0]
        if size < 0 or size > MAX_EVALUATION_REPORT_BYTES:
            return None
        data = _read_regular_file(directory_fd, name)
        if data is None:
            return None
        return _parse_report(data)
    finally:
        os.close(directory_fd)
