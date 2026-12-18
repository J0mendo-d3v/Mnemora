"""Validation for repository-relative POSIX paths used by the code intelligence domain."""

from pathlib import PurePosixPath


def validate_relative_path(value: str) -> str:
    """Return `value` when it is a clean repository-relative POSIX path.

    The path must be non-empty, relative, use `/` separators only and contain no
    empty, `.` or `..` segments. It is the canonical form stored in `code_files`.
    """
    if not isinstance(value, str) or value == "":
        raise ValueError("relative path must be a non-empty string")
    if "\\" in value or "\x00" in value:
        raise ValueError(f"relative path must be POSIX and contain no NUL bytes: {value!r}")
    if value.startswith("/") or value.endswith("/"):
        raise ValueError(f"relative path must be relative and have no trailing slash: {value!r}")
    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"relative path contains an invalid segment: {value!r}")
    if PurePosixPath(value).is_absolute():
        raise ValueError(f"relative path must not be absolute: {value!r}")
    return value
