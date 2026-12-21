"""Infrastructure adapters for the embeddings context (ONNX Runtime CPU)."""

from mnemora.infra.embeddings.onnx_provider import (
    DEFAULT_MAX_SEQUENCE_LENGTH,
    DEFAULT_THREADS,
    OnnxEmbeddingProvider,
    SelectedOnnxRuntime,
    build_onnx_profile,
    select_onnx_runtime,
)
from mnemora.infra.embeddings.runtime import (
    EmbeddingProviderRuntime,
    EmbeddingProviderState,
    default_embedding_provider_factory,
)

__all__ = [
    "DEFAULT_MAX_SEQUENCE_LENGTH",
    "DEFAULT_THREADS",
    "EmbeddingProviderRuntime",
    "EmbeddingProviderState",
    "OnnxEmbeddingProvider",
    "SelectedOnnxRuntime",
    "build_onnx_profile",
    "default_embedding_provider_factory",
    "select_onnx_runtime",
]
