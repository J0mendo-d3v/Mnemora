"""Manifest-driven selective embedding model download with sha256 verification (D2, S3)."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from mnemora.embeddings.manifest import (
    DEFAULT_MANIFEST_PATH,
    DEFAULT_MODEL_ROOT,
    EmbeddingManifest,
    load_manifest,
    manifest_model_dir,
    verify_manifest_files,
)

SnapshotDownload = Callable[..., object]


def _default_snapshot_download(
    *,
    repo_id: str,
    revision: str,
    local_dir: str,
    allow_patterns: list[str],
) -> object:
    try:
        from huggingface_hub import snapshot_download
    except ImportError as exc:
        raise RuntimeError(
            "huggingface_hub is not installed; install the optional embeddings group "
            "with `uv sync --extra embeddings`"
        ) from exc
    return snapshot_download(
        repo_id=repo_id,
        revision=revision,
        local_dir=local_dir,
        allow_patterns=allow_patterns,
    )


def manifest_allow_patterns(manifest: EmbeddingManifest) -> list[str]:
    """Return exactly the manifest-pinned relative file paths to download."""
    return [entry.path for entry in manifest.files]


def fetch_manifest_files(
    manifest: EmbeddingManifest,
    model_root: Path = DEFAULT_MODEL_ROOT,
    *,
    snapshot_download: SnapshotDownload | None = None,
) -> tuple[Path, tuple[str, ...]]:
    """Download the manifest files at the pinned revision and verify size/sha256."""
    downloader = snapshot_download or _default_snapshot_download
    target = manifest_model_dir(manifest, model_root)
    target.mkdir(parents=True, exist_ok=True)
    downloader(
        repo_id=manifest.repo_id,
        revision=manifest.revision,
        local_dir=str(target),
        allow_patterns=manifest_allow_patterns(manifest),
    )
    return target, verify_manifest_files(manifest, target)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST_PATH,
        help="committed embedding manifest path",
    )
    parser.add_argument(
        "--model-root",
        type=Path,
        default=DEFAULT_MODEL_ROOT,
        help="root directory for pinned model files",
    )
    args = parser.parse_args(argv)
    manifest = load_manifest(args.manifest)
    try:
        target, issues = fetch_manifest_files(manifest, args.model_root)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if issues:
        print("Model verification failed:", file=sys.stderr)
        for issue in issues:
            print(f"  - {issue}", file=sys.stderr)
        return 1
    print(f"Downloaded and verified {len(manifest.files)} files in {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
