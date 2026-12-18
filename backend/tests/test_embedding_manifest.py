"""Manifest loader/verifier tests for the pinned embedding model (no network)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from mnemora.embeddings.manifest import (
    DEFAULT_MANIFEST_PATH,
    EmbeddingManifest,
    ManifestFile,
    load_manifest,
    manifest_model_dir,
    verify_manifest_files,
)


def test_committed_manifest_pins_model_revision_and_files() -> None:
    manifest = load_manifest(DEFAULT_MANIFEST_PATH)

    assert manifest.repo_id == "ibm-granite/granite-embedding-97m-multilingual-r2"
    assert len(manifest.revision) == 40
    assert all(c in "0123456789abcdef" for c in manifest.revision)
    assert manifest.dimensions == 384
    assert manifest.files
    assert manifest.installed_size_bytes == sum(f.size_bytes for f in manifest.files)
    paths = {f.path for f in manifest.files}
    assert {"config.json", "tokenizer.json", "onnx/model.onnx"} <= paths
    assert all(len(f.sha256) == 64 for f in manifest.files)


def test_verify_manifest_files_accepts_matching_tree_and_reports_damage(tmp_path: Path) -> None:
    payload = b"weights"
    manifest = EmbeddingManifest(
        model_id="tiny-model",
        repo_id="example/tiny-model",
        revision="a" * 40,
        dimensions=384,
        installed_size_bytes=len(payload),
        files=(
            ManifestFile(
                path="weights.bin",
                size_bytes=len(payload),
                sha256=hashlib.sha256(payload).hexdigest(),
                role="test",
            ),
        ),
    )
    directory = tmp_path / ("a" * 40)
    directory.mkdir()
    (directory / "weights.bin").write_bytes(payload)

    assert verify_manifest_files(manifest, directory) == ()

    (directory / "weights.bin").write_bytes(b"tampered")
    issues = verify_manifest_files(manifest, directory)
    assert len(issues) == 2
    assert any("size" in issue for issue in issues)
    assert any("sha256" in issue for issue in issues)

    (directory / "weights.bin").unlink()
    missing = verify_manifest_files(manifest, directory)
    assert len(missing) == 1
    assert "missing" in missing[0]


def test_manifest_model_dir_uses_model_and_revision(tmp_path: Path) -> None:
    manifest = EmbeddingManifest(
        model_id="granite-embedding-97m-multilingual-r2",
        repo_id="ibm-granite/granite-embedding-97m-multilingual-r2",
        revision="b" * 40,
        dimensions=384,
        installed_size_bytes=0,
        files=(),
    )

    assert manifest_model_dir(manifest, root=tmp_path) == (
        tmp_path / "granite-embedding-97m-multilingual-r2" / ("b" * 40)
    )


def test_manifest_loader_rejects_invalid_shape(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps({"model": {}, "files": []}), encoding="utf-8")

    with pytest.raises(ValueError):
        load_manifest(path)


@pytest.mark.model
def test_downloaded_model_matches_manifest_when_present() -> None:
    manifest = load_manifest(DEFAULT_MANIFEST_PATH)
    directory = manifest_model_dir(manifest)
    if not directory.is_dir():
        pytest.skip("embedding model not downloaded on this machine")

    assert verify_manifest_files(manifest, directory) == ()
