"""Shared Python path and call helpers for the code-intel adapters (D9)."""

from pathlib import PurePosixPath

from mnemora.code_intel.paths import validate_relative_path

DYNAMIC_SIMPLE_CALLS: frozenset[str] = frozenset(
    {"getattr", "setattr", "delattr", "__import__", "eval", "exec"}
)


def _cropped_parts(relative_path: str) -> tuple[str, ...]:
    validated = validate_relative_path(relative_path)
    parts = tuple(validated.split("/"))
    if len(parts) > 1 and parts[0] == "src":
        return parts[1:]
    return parts


def module_qualified_name(relative_path: str) -> str:
    """Return the Python dotted module path for a repository-relative file (README)."""
    parts = _cropped_parts(relative_path)
    file_name = parts[-1]
    stem = PurePosixPath(file_name).stem
    directories = parts[:-1]
    module_parts = directories if stem == "__init__" else (*directories, stem)
    if not module_parts:
        original_parts = validate_relative_path(relative_path).split("/")
        module_parts = (original_parts[0],) if len(original_parts) > 1 else (stem,)
    return ".".join(module_parts)


def module_package_parts(relative_path: str) -> tuple[str, ...]:
    """Return the dotted package components that contain a Python module."""
    return _cropped_parts(relative_path)[:-1]
