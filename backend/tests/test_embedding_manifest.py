"""Manifest loader/verifier tests for the pinned embedding model (no network)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

import mnemora.embeddings.manifest as manifest_module
from mnemora.embeddings.manifest import (
    DEFAULT_MANIFEST_PATH,
    EmbeddingManifest,
    ManifestFile,
    load_manifest,
    manifest_model_dir,
    resolve_manifest_path,
    verify_manifest_files,
)


def test_resolve_manifest_path_prefers_packaged_copy_in_installed_layout(
    tmp_path: Path,
) -> None:
    module_file = tmp_path / "site-packages" / "mnemora" / "embeddings" / "manifest.py"
    module_file.parent.mkdir(parents=True)
    packaged = tmp_path / "site-packages" / "mnemora" / "embedding-manifest.json"
    packaged.write_text("{}", encoding="utf-8")
    repo_copy = tmp_path / "embedding-manifest.json"
    repo_copy.write_text("{}", encoding="utf-8")

    assert resolve_manifest_path(module_file) == packaged


def test_resolve_manifest_path_falls_back_to_repo_copy_in_checkout_layout(
    tmp_path: Path,
) -> None:
    module_file = tmp_path / "backend" / "src" / "mnemora" / "embeddings" / "manifest.py"
    module_file.parent.mkdir(parents=True)
    repo_copy = tmp_path / "backend" / "embedding-manifest.json"
    repo_copy.write_text("{}", encoding="utf-8")

    assert resolve_manifest_path(module_file) == repo_copy


def test_default_manifest_path_resolves_committed_repo_manifest() -> None:
    expected = Path(__file__).resolve().parents[1] / "embedding-manifest.json"

    assert expected == DEFAULT_MANIFEST_PATH
    assert load_manifest(DEFAULT_MANIFEST_PATH).model_id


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


def _tiny_manifest(payload: bytes) -> EmbeddingManifest:
    return EmbeddingManifest(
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


def test_verify_manifest_files_cached_skips_rehash_until_fingerprint_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = b"weights-v1"
    manifest = _tiny_manifest(payload)
    directory = tmp_path / ("a" * 40)
    directory.mkdir()
    weights = directory / "weights.bin"
    weights.write_bytes(payload)
    original = manifest_module._sha256
    calls = 0

    def counting(path: Path) -> str:
        nonlocal calls
        calls += 1
        return original(path)

    monkeypatch.setattr(manifest_module, "_sha256", counting)

    assert manifest_module.verify_manifest_files_cached(manifest, directory) == ()
    assert calls == 1
    assert manifest_module.verify_manifest_files_cached(manifest, directory) == ()
    assert calls == 1

    tampered = b"tampered-1"
    assert len(tampered) == len(payload)
    weights.write_bytes(tampered)
    stat_result = weights.stat()
    os.utime(weights, ns=(stat_result.st_atime_ns, stat_result.st_mtime_ns + 1_000_000_000))

    issues = manifest_module.verify_manifest_files_cached(manifest, directory)
    assert calls == 2
    assert len(issues) == 1
    assert "sha256 mismatch" in issues[0]


def test_verify_manifest_files_cached_reports_truncation_without_hashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = b"weights"
    manifest = _tiny_manifest(payload)
    directory = tmp_path / ("a" * 40)
    directory.mkdir()
    (directory / "weights.bin").write_bytes(payload[:4])
    calls = 0

    def fail_if_hashed(path: Path) -> str:
        nonlocal calls
        calls += 1
        raise AssertionError(f"must not hash truncated file: {path}")

    monkeypatch.setattr(manifest_module, "_sha256", fail_if_hashed)

    issues = manifest_module.verify_manifest_files_cached(manifest, directory)
    assert calls == 0
    assert issues == ("weights.bin: size mismatch (expected 7, got 4)",)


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
