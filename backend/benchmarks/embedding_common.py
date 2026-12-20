"""Shared tokenizer, runtime adapters and corpus loading for embedding benchmarks."""

from __future__ import annotations

import importlib.metadata
import json
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from mnemora.embeddings.manifest import (
    DEFAULT_MANIFEST_PATH,
    EmbeddingManifest,
    load_manifest,
    manifest_model_dir,
)

BENCHMARKS_DIR = Path(__file__).resolve().parent
DATA_DIR = BENCHMARKS_DIR / "data"
DEFAULT_THREADS = 2
DEFAULT_MAX_LENGTH = 512
RUNTIME_ORDER = ("onnx_fp32", "onnx_int8", "openvino_int8")

RUNTIME_SPECS: dict[str, dict[str, str]] = {
    "onnx_fp32": {
        "engine": "onnxruntime",
        "package": "onnxruntime",
        "model_file": "onnx/model.onnx",
        "precision": "fp32",
    },
    "onnx_int8": {
        "engine": "onnxruntime",
        "package": "onnxruntime",
        "model_file": "onnx/model_quint8_avx2.onnx",
        "precision": "int8-quint8-avx2",
    },
    "openvino_int8": {
        "engine": "openvino",
        "package": "openvino",
        "model_file": "openvino/openvino_model_qint8_quantized.xml",
        "precision": "int8-quantized",
    },
}


class RuntimeAdapter(Protocol):
    name: str

    def encode_ids(self, input_ids: np.ndarray, attention_mask: np.ndarray) -> np.ndarray: ...


def normalize_text(text: str) -> str:
    """D3 preprocessing: UNICODE NFKC and trimmed input (no prefixes required)."""
    return unicodedata.normalize("NFKC", text).strip()


@dataclass
class TextTokenizer:
    compiled: Any
    pad_token_id: int

    def encode_batch(
        self, texts: Sequence[str], max_length: int = DEFAULT_MAX_LENGTH
    ) -> tuple[np.ndarray, np.ndarray, list[int]]:
        encoded = [self.compiled.encode(normalize_text(text)) for text in texts]
        sequences = [list(item.ids)[:max_length] for item in encoded]
        lengths = [len(item) for item in sequences]
        width = max(max(lengths, default=0), 1)
        input_ids = np.full((len(sequences), width), self.pad_token_id, dtype=np.int64)
        attention_mask = np.zeros((len(sequences), width), dtype=np.int64)
        for row, seq in enumerate(sequences):
            input_ids[row, : len(seq)] = seq
            attention_mask[row, : len(seq)] = 1
        return input_ids, attention_mask, lengths


def load_tokenizer(model_dir: Path) -> TextTokenizer:
    from tokenizers import Tokenizer

    config = json.loads((model_dir / "config.json").read_text(encoding="utf-8"))
    compiled = Tokenizer.from_file(str(model_dir / "tokenizer.json")).compile()
    return TextTokenizer(compiled=compiled, pad_token_id=int(config["pad_token_id"]))


def l2_normalize(vectors: np.ndarray) -> np.ndarray:
    array = np.asarray(vectors, dtype=np.float32)
    norms = np.linalg.norm(array, axis=1, keepdims=True)
    return (array / np.maximum(norms, 1e-12)).astype(np.float32)


class OnnxRuntimeAdapter:
    def __init__(self, name: str, model_path: Path, threads: int) -> None:
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.log_severity_level = 3
        self.name = name
        self._session = ort.InferenceSession(
            str(model_path), sess_options=options, providers=["CPUExecutionProvider"]
        )

    def encode_ids(self, input_ids: np.ndarray, attention_mask: np.ndarray) -> np.ndarray:
        hidden = self._session.run(
            None, {"input_ids": input_ids, "attention_mask": attention_mask}
        )[0]
        return l2_normalize(hidden[:, 0, :])


class OpenVinoRuntimeAdapter:
    def __init__(self, name: str, model_path: Path, threads: int) -> None:
        import openvino as ov

        core = ov.Core()
        model = core.read_model(str(model_path))
        self.name = name
        self._compiled = core.compile_model(model, "CPU", {"INFERENCE_NUM_THREADS": str(threads)})
        self._output = self._compiled.output(0)

    def encode_ids(self, input_ids: np.ndarray, attention_mask: np.ndarray) -> np.ndarray:
        result = self._compiled({"input_ids": input_ids, "attention_mask": attention_mask})
        hidden = np.asarray(result[self._output])
        return l2_normalize(hidden[:, 0, :])


def create_runtime(runtime_name: str, model_dir: Path, threads: int) -> RuntimeAdapter:
    spec = RUNTIME_SPECS[runtime_name]
    model_path = model_dir / spec["model_file"]
    if spec["engine"] == "onnxruntime":
        return OnnxRuntimeAdapter(runtime_name, model_path, threads)
    if spec["engine"] == "openvino":
        return OpenVinoRuntimeAdapter(runtime_name, model_path, threads)
    raise ValueError(f"unsupported runtime: {runtime_name}")


class EmbeddingPipeline:
    def __init__(self, tokenizer: TextTokenizer, runtime: RuntimeAdapter) -> None:
        self.tokenizer = tokenizer
        self.runtime = runtime

    def encode(
        self, texts: Sequence[str], max_length: int = DEFAULT_MAX_LENGTH
    ) -> tuple[np.ndarray, list[int]]:
        input_ids, attention_mask, lengths = self.tokenizer.encode_batch(texts, max_length)
        return self.runtime.encode_ids(input_ids, attention_mask), lengths


def runtime_info(runtime_name: str, threads: int) -> dict[str, Any]:
    spec = RUNTIME_SPECS[runtime_name]
    return {
        "runtime": runtime_name,
        "engine": spec["engine"],
        "engine_version": importlib.metadata.version(spec["package"]),
        "model_file": spec["model_file"],
        "precision": spec["precision"],
        "threads": threads,
    }


def default_model_dir() -> tuple[EmbeddingManifest, Path]:
    manifest = load_manifest(DEFAULT_MANIFEST_PATH)
    return manifest, manifest_model_dir(manifest)


def load_json_records(pattern: str, data_dir: Path = DATA_DIR) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for path in sorted(data_dir.glob(pattern)):
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(loaded, list):
            raise ValueError(f"{path} must contain a JSON list")
        records.extend(loaded)
    return records


def load_corpus(data_dir: Path = DATA_DIR) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    return load_json_records("documents_*.json", data_dir), load_json_records(
        "queries_*.json", data_dir
    )
