"""Committed embedding manifest loader and selective-download verifier."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_MANIFEST_PATH = Path(__file__).resolve().parents[3] / "embedding-manifest.json"
DEFAULT_MODEL_ROOT = Path.home() / ".local" / "share" / "mnemora" / "models"
_SHA256_LENGTH = 64


@dataclass(frozen=True, slots=True)
class ManifestFile:
    path: str
    size_bytes: int
    sha256: str
    role: str = ""
    runtimes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class EmbeddingManifest:
    model_id: str
    repo_id: str
    revision: str
    dimensions: int
    files: tuple[ManifestFile, ...]
    installed_size_bytes: int


def _require_field(mapping: dict[str, Any], key: str, kind: type[Any], context: str) -> Any:
    value = mapping.get(key)
    if not isinstance(value, kind) or isinstance(value, bool):
        raise ValueError(f"{context}.{key} must be {kind.__name__}")
    return value


def _require_str(mapping: dict[str, Any], key: str, context: str) -> str:
    value = _require_field(mapping, key, str, context)
    if not value:
        raise ValueError(f"{context}.{key} must not be empty")
    return str(value)


def _require_int(mapping: dict[str, Any], key: str, context: str) -> int:
    value = _require_field(mapping, key, int, context)
    if value < 0:
        raise ValueError(f"{context}.{key} must be non-negative")
    return int(value)


def _parse_file(raw: object, index: int) -> ManifestFile:
    if not isinstance(raw, dict):
        raise ValueError(f"files[{index}] must be an object")
    context = f"files[{index}]"
    path = _require_str(raw, "path", context)
    relative = Path(path)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"{context}.path must stay inside the model directory")
    sha256 = _require_str(raw, "sha256", context)
    if len(sha256) != _SHA256_LENGTH or any(c not in "0123456789abcdef" for c in sha256):
        raise ValueError(f"{context}.sha256 must be 64 lowercase hex characters")
    role_raw = raw.get("role", "")
    if not isinstance(role_raw, str):
        raise ValueError(f"{context}.role must be str")
    runtimes_raw = raw.get("runtimes", [])
    if not isinstance(runtimes_raw, list) or any(not isinstance(r, str) for r in runtimes_raw):
        raise ValueError(f"{context}.runtimes must be a list of strings")
    return ManifestFile(
        path=path,
        size_bytes=_require_int(raw, "size_bytes", context),
        sha256=sha256,
        role=role_raw,
        runtimes=tuple(runtimes_raw),
    )


def load_manifest(path: Path = DEFAULT_MANIFEST_PATH) -> EmbeddingManifest:
    """Load and structurally validate the committed embedding manifest."""
    raw: Any = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("manifest must be a JSON object")
    model_raw = raw.get("model")
    if not isinstance(model_raw, dict):
        raise ValueError("manifest.model must be an object")
    files_raw = raw.get("files")
    if not isinstance(files_raw, list) or not files_raw:
        raise ValueError("manifest.files must be a non-empty list")
    revision = _require_str(model_raw, "revision", "model")
    if len(revision) != 40 or any(c not in "0123456789abcdef" for c in revision):
        raise ValueError("model.revision must be a 40-character commit sha")
    return EmbeddingManifest(
        model_id=_require_str(model_raw, "id", "model"),
        repo_id=_require_str(model_raw, "repo_id", "model"),
        revision=revision,
        dimensions=_require_int(model_raw, "dimensions", "model"),
        files=tuple(_parse_file(item, i) for i, item in enumerate(files_raw)),
        installed_size_bytes=_require_int(raw, "installed_size_bytes", "manifest"),
    )


def manifest_model_dir(manifest: EmbeddingManifest, root: Path = DEFAULT_MODEL_ROOT) -> Path:
    """Return the pinned local model directory ``<root>/<model>/<revision>``."""
    return root / manifest.model_id / manifest.revision


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_manifest_files(manifest: EmbeddingManifest, directory: Path) -> tuple[str, ...]:
    """Check every manifested file exists with the pinned size and sha256."""
    issues: list[str] = []
    for expected in manifest.files:
        path = directory / expected.path
        if not path.is_file():
            issues.append(f"{expected.path}: missing")
            continue
        size = path.stat().st_size
        if size != expected.size_bytes:
            issues.append(
                f"{expected.path}: size mismatch (expected {expected.size_bytes}, got {size})"
            )
        digest = _sha256(path)
        if digest != expected.sha256:
            issues.append(
                f"{expected.path}: sha256 mismatch (expected {expected.sha256}, got {digest})"
            )
    return tuple(issues)
