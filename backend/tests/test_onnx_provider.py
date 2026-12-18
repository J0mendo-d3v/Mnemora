"""ONNX Runtime provider startup, manifest verification and runtime selection (S4, D1)."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from mnemora.embeddings.errors import EmbeddingModelUnavailableError
from mnemora.embeddings.manifest import (
    DEFAULT_MANIFEST_PATH,
    load_manifest,
    manifest_model_dir,
    manifest_runtime,
)
from mnemora.infra.embeddings.onnx_provider import (
    OnnxEmbeddingProvider,
    build_onnx_profile,
    select_onnx_runtime,
)

REVISION = "a" * 40
MODEL_ID = "tiny-model"

TREE_FILES: dict[str, tuple[str, str]] = {
    "config.json": ("model-config", '{"pad_token_id": 0}'),
    "tokenizer.json": ("tokenizer", "{}"),
    "tokenizer_config.json": ("tokenizer-config", "{}"),
    "onnx/model.onnx": ("onnx-fp32", "fp32-weights"),
    "onnx/model_quint8_avx2.onnx": ("onnx-int8", "int8-weights"),
}


def _write_model_tree(tmp_path: Path) -> tuple[Path, Path, Path]:
    model_root = tmp_path / "models"
    model_dir = model_root / MODEL_ID / REVISION
    entries = []
    for relative, (role, content) in TREE_FILES.items():
        path = model_dir / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        payload = content.encode("utf-8")
        entries.append(
            {
                "path": relative,
                "size_bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "role": role,
                "runtimes": [],
            }
        )
    manifest = {
        "schema_version": 1,
        "model": {
            "id": MODEL_ID,
            "repo_id": "example/tiny-model",
            "revision": REVISION,
            "dimensions": 384,
            "normalization": "l2",
            "preprocessing_version": "test-nfkc-l2-v1",
        },
        "installed_size_bytes": sum(int(entry["size_bytes"]) for entry in entries),
        "files": entries,
        "runtimes": {
            "onnx_fp32": {
                "engine": "onnxruntime",
                "version": "1.32.0",
                "model_file": "onnx/model.onnx",
                "precision": "fp32",
            },
            "onnx_int8": {
                "engine": "onnxruntime",
                "version": "1.32.0",
                "model_file": "onnx/model_quint8_avx2.onnx",
                "precision": "int8-dynamic-quint8-avx2",
            },
        },
    }
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return manifest_path, model_root, model_dir


def test_manifest_loader_exposes_runtime_and_preprocessing_metadata() -> None:
    manifest = load_manifest(DEFAULT_MANIFEST_PATH)

    assert manifest.preprocessing_version == "granite-r2-nfkc-cls-l2-v1"
    assert manifest.normalization == "l2"
    int8 = manifest_runtime(manifest, "onnx_int8")
    fp32 = manifest_runtime(manifest, "onnx_fp32")
    assert int8 is not None
    assert int8.engine == "onnxruntime"
    assert int8.model_file == "onnx/model_quint8_avx2.onnx"
    assert int8.precision == "int8-dynamic-quint8-avx2"
    assert fp32 is not None
    assert fp32.model_file == "onnx/model.onnx"
    assert fp32.precision == "fp32"
    assert manifest_runtime(manifest, "missing_runtime") is None


def test_build_onnx_profile_records_manifest_model_revision_runtime_and_preprocessing() -> None:
    manifest = load_manifest(DEFAULT_MANIFEST_PATH)
    int8 = manifest_runtime(manifest, "onnx_int8")
    assert int8 is not None

    profile = build_onnx_profile(manifest, int8, max_sequence_length=512)

    assert profile.provider_id == "onnxruntime"
    assert profile.model_id == "granite-embedding-97m-multilingual-r2"
    assert profile.model_revision == manifest.revision
    assert profile.tokenizer_revision == manifest.revision
    assert profile.runtime == "onnxruntime-cpu"
    assert profile.precision == "int8-dynamic-quint8-avx2"
    assert profile.dimensions == 384
    assert profile.normalization == "l2"
    assert profile.task_type == "semantic_search"
    assert profile.preprocessing_version == "granite-r2-nfkc-cls-l2-v1"
    assert profile.chunking_version == "fixed-512-tokens-v1"


def test_select_onnx_runtime_prefers_verified_int8(tmp_path: Path) -> None:
    manifest_path, model_root, _ = _write_model_tree(tmp_path)
    manifest = load_manifest(manifest_path)

    selected = select_onnx_runtime(manifest, manifest_model_dir(manifest, model_root))

    assert selected.runtime.runtime_id == "onnx_int8"
    assert selected.runtime.precision == "int8-dynamic-quint8-avx2"
    assert selected.model_path.name == "model_quint8_avx2.onnx"


def test_select_onnx_runtime_falls_back_to_fp32_when_int8_missing_or_damaged(
    tmp_path: Path,
) -> None:
    manifest_path, _model_root, model_dir = _write_model_tree(tmp_path)
    manifest = load_manifest(manifest_path)
    (model_dir / "onnx/model_quint8_avx2.onnx").unlink()

    missing_fallback = select_onnx_runtime(manifest, model_dir)
    assert missing_fallback.runtime.runtime_id == "onnx_fp32"
    assert missing_fallback.runtime.precision == "fp32"
    assert missing_fallback.model_path.name == "model.onnx"

    (model_dir / "onnx/model_quint8_avx2.onnx").write_text("tampered", encoding="utf-8")
    damaged_fallback = select_onnx_runtime(manifest, model_dir)
    assert damaged_fallback.runtime.runtime_id == "onnx_fp32"


def test_select_onnx_runtime_raises_typed_error_when_nothing_verifies(tmp_path: Path) -> None:
    manifest_path, _model_root, model_dir = _write_model_tree(tmp_path)
    manifest = load_manifest(manifest_path)
    (model_dir / "onnx/model.onnx").write_text("tampered", encoding="utf-8")
    (model_dir / "onnx/model_quint8_avx2.onnx").write_text("tampered", encoding="utf-8")

    with pytest.raises(EmbeddingModelUnavailableError, match="sha256"):
        select_onnx_runtime(manifest, model_dir)


def test_provider_raises_typed_error_when_model_directory_missing(tmp_path: Path) -> None:
    manifest_path, model_root, _ = _write_model_tree(tmp_path)

    with pytest.raises(EmbeddingModelUnavailableError, match="not found"):
        OnnxEmbeddingProvider(manifest_path=manifest_path, model_root=model_root / "absent")


def test_provider_raises_typed_error_when_manifest_files_do_not_verify(tmp_path: Path) -> None:
    manifest_path, model_root, model_dir = _write_model_tree(tmp_path)
    (model_dir / "config.json").write_text("tampered", encoding="utf-8")

    with pytest.raises(EmbeddingModelUnavailableError, match=r"config\.json"):
        OnnxEmbeddingProvider(manifest_path=manifest_path, model_root=model_root)


def test_provider_module_import_is_lazy_for_ml_runtime_packages() -> None:
    script = (
        "import sys;"
        "import mnemora.infra.embeddings.onnx_provider;"
        "assert 'onnxruntime' not in sys.modules;"
        "assert 'tokenizers' not in sys.modules;"
        "print('lazy-ok')"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], check=True, capture_output=True, text=True
    )
    assert result.stdout.strip() == "lazy-ok"


def test_provider_rejects_invalid_threads_and_max_length(tmp_path: Path) -> None:
    manifest_path, model_root, _ = _write_model_tree(tmp_path)

    with pytest.raises(ValueError, match="threads"):
        OnnxEmbeddingProvider(manifest_path=manifest_path, model_root=model_root, threads=0)
    with pytest.raises(ValueError, match="max_sequence_length"):
        OnnxEmbeddingProvider(
            manifest_path=manifest_path, model_root=model_root, max_sequence_length=0
        )
