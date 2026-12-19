"""Validation for repository-relative POSIX paths used by the code intelligence domain."""

from pathlib import PurePosixPath


def validate_relative_path(value: str) -> str:
    """Return `value` when it is a clean repository-relative POSIX path.

    Backslash is a legal POSIX filename character, so it is accepted as part of
    a segment. The path must be non-empty, relative, contain no NUL bytes and have
    no empty, `.` or `..` segments. It is the canonical form stored in `code_files`.
    """
    if not isinstance(value, str) or value == "":
        raise ValueError("relative path must be a non-empty string")
    if "\x00" in value:
        raise ValueError(f"relative path must not contain NUL bytes: {value!r}")
    if value.startswith("/") or value.endswith("/"):
        raise ValueError(f"relative path must be relative and have no trailing slash: {value!r}")
    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"relative path contains an invalid segment: {value!r}")
    if PurePosixPath(value).is_absolute():
        raise ValueError(f"relative path must not be absolute: {value!r}")
    return value
