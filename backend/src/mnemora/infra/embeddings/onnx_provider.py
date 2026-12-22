"""ONNX Runtime CPU embedding provider selected by the T1 benchmark (D1, S4).

`onnxruntime` and `tokenizers` are imported lazily so the base install works
without the optional `embeddings` dependency group.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from mnemora.embeddings.errors import (
    EmbeddingModelUnavailableError,
    EmbeddingProfileMismatchError,
    EmbeddingRuntimeUnavailableError,
)
from mnemora.embeddings.manifest import (
    DEFAULT_MANIFEST_PATH,
    DEFAULT_MODEL_ROOT,
    EmbeddingManifest,
    ManifestRuntime,
    load_manifest,
    manifest_model_dir,
    manifest_runtime,
    verify_files,
)
from mnemora.embeddings.normalization import normalize_text
from mnemora.embeddings.ports import EmbeddingHealth
from mnemora.embeddings.profile import EmbeddingProfile
from mnemora.embeddings.vectors import EmbeddingVector

DEFAULT_THREADS = 2
DEFAULT_MAX_SEQUENCE_LENGTH = 512
PROVIDER_ID = "onnxruntime"
RUNTIME_NAME = "onnxruntime-cpu"
TASK_TYPE = "semantic_search"
RUNTIME_PREFERENCE = ("onnx_int8", "onnx_fp32")
_SHARED_ROLES = frozenset({"model-config", "tokenizer", "tokenizer-config"})


@dataclass(frozen=True, slots=True)
class SelectedOnnxRuntime:
    """The verified ONNX runtime entry and its model file on disk."""

    runtime: ManifestRuntime
    model_path: Path


def select_onnx_runtime(
    manifest: EmbeddingManifest,
    model_dir: Path,
    *,
    preference: Sequence[str] = RUNTIME_PREFERENCE,
) -> SelectedOnnxRuntime:
    """Pick the preferred verified ONNX runtime, falling back from INT8 to FP32."""
    issues: list[str] = []
    for runtime_id in preference:
        runtime = manifest_runtime(manifest, runtime_id)
        if runtime is None:
            issues.append(f"{runtime_id}: runtime missing from manifest")
            continue
        files = tuple(
            entry
            for entry in manifest.files
            if entry.role in _SHARED_ROLES or entry.path == runtime.model_file
        )
        if not any(entry.path == runtime.model_file for entry in files):
            issues.append(f"{runtime_id}: {runtime.model_file} missing from manifest files")
            continue
        problems = verify_files(files, model_dir)
        if problems:
            issues.extend(f"{runtime_id}: {problem}" for problem in problems)
            continue
        return SelectedOnnxRuntime(runtime=runtime, model_path=model_dir / runtime.model_file)
    raise EmbeddingModelUnavailableError(
        f"no usable ONNX embedding runtime in {model_dir}: " + "; ".join(issues)
    )


def build_onnx_profile(
    manifest: EmbeddingManifest, runtime: ManifestRuntime, *, max_sequence_length: int
) -> EmbeddingProfile:
    """Build the profile recorded in vectors and the cache key (S4, S7)."""
    return EmbeddingProfile(
        provider_id=PROVIDER_ID,
        model_id=manifest.model_id,
        model_revision=manifest.revision,
        tokenizer_revision=manifest.revision,
        runtime=RUNTIME_NAME,
        precision=runtime.precision,
        dimensions=manifest.dimensions,
        normalization=manifest.normalization,
        task_type=TASK_TYPE,
        preprocessing_version=manifest.preprocessing_version,
        chunking_version=f"fixed-{max_sequence_length}-tokens-v1",
    )


class OnnxEmbeddingProvider:
    """Granite 97M embedding provider on ONNX Runtime CPU (INT8 default, FP32 fallback)."""

    def __init__(
        self,
        *,
        manifest_path: Path = DEFAULT_MANIFEST_PATH,
        model_root: Path = DEFAULT_MODEL_ROOT,
        threads: int = DEFAULT_THREADS,
        max_sequence_length: int = DEFAULT_MAX_SEQUENCE_LENGTH,
    ) -> None:
        if threads < 1:
            raise ValueError(f"threads must be positive, got {threads}")
        if max_sequence_length < 1:
            raise ValueError(f"max_sequence_length must be positive, got {max_sequence_length}")
        manifest = load_manifest(manifest_path)
        model_dir = manifest_model_dir(manifest, model_root)
        if not model_dir.is_dir():
            raise EmbeddingModelUnavailableError(
                f"embedding model directory not found: {model_dir} "
                "(download it with the selective manifest download)"
            )
        selected = select_onnx_runtime(manifest, model_dir)
        self._profile = build_onnx_profile(
            manifest, selected.runtime, max_sequence_length=max_sequence_length
        )
        self._max_sequence_length = max_sequence_length
        ort, tokenizer_class = self._import_runtime()
        config = json.loads((model_dir / "config.json").read_text(encoding="utf-8"))
        self._pad_token_id = int(config["pad_token_id"])
        self._tokenizer: Any = tokenizer_class.from_file(
            str(model_dir / "tokenizer.json")
        ).compile()
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.log_severity_level = 3
        self._session: Any = ort.InferenceSession(
            str(selected.model_path), sess_options=options, providers=["CPUExecutionProvider"]
        )

    @staticmethod
    def _import_runtime() -> tuple[Any, Any]:
        try:
            import onnxruntime as ort
            from tokenizers import Tokenizer
        except ImportError as exc:
            raise EmbeddingRuntimeUnavailableError(
                "embedding runtime packages are not installed; install the optional group "
                "with `uv sync --extra embeddings`"
            ) from exc
        return ort, Tokenizer

    def get_profile(self) -> EmbeddingProfile:
        return self._profile

    def close(self) -> None:
        """Release the ONNX session and tokenizer references at shutdown."""
        self._session = None
        self._tokenizer = None

    def health_check(self) -> EmbeddingHealth:
        return EmbeddingHealth(
            healthy=True,
            provider_id=self._profile.provider_id,
            model_id=self._profile.model_id,
            model_revision=self._profile.model_revision,
            runtime=self._profile.runtime,
            precision=self._profile.precision,
            dimensions=self._profile.dimensions,
        )

    def embed_documents(
        self, items: Sequence[str], profile: EmbeddingProfile
    ) -> list[EmbeddingVector]:
        self._require_profile(profile)
        return self._encode(items)

    def embed_query(self, query: str, profile: EmbeddingProfile) -> EmbeddingVector:
        self._require_profile(profile)
        return self._encode([query])[0]

    def _require_profile(self, profile: EmbeddingProfile) -> None:
        if (
            profile.profile_id != self._profile.profile_id
            or profile.dimensions != self._profile.dimensions
        ):
            raise EmbeddingProfileMismatchError(
                f"provider profile {self._profile.profile_id} is incompatible with "
                f"requested profile {profile.profile_id}"
            )

    def _encode(self, texts: Sequence[str]) -> list[EmbeddingVector]:
        if not texts:
            return []
        # Encode one text at a time: the quantized ONNX model's output depends on
        # the batch's padding width, so batching would make vectors depend on
        # batch composition instead of only on the text and profile.
        return [self._encode_one(text) for text in texts]

    def _encode_one(self, text: str) -> EmbeddingVector:
        sequence = list(self._tokenizer.encode(normalize_text(text)).ids)[
            : self._max_sequence_length
        ]
        width = max(len(sequence), 1)
        input_ids = np.full((1, width), self._pad_token_id, dtype=np.int64)
        attention_mask = np.zeros((1, width), dtype=np.int64)
        if sequence:
            input_ids[0, : len(sequence)] = sequence
            attention_mask[0, : len(sequence)] = 1
        hidden = self._session.run(
            None, {"input_ids": input_ids, "attention_mask": attention_mask}
        )[0]
        pooled = np.asarray(hidden[0, 0, :], dtype=np.float32)
        norm = float(np.linalg.norm(pooled))
        vector = (pooled / max(norm, 1e-12)).astype(np.float32)
        return EmbeddingVector(
            profile_id=self._profile.profile_id,
            values=tuple(float(value) for value in vector),
            dimensions=self._profile.dimensions,
        )
