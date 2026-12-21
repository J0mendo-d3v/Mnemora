"""Application-scoped lazy lifecycle for the optional embedding provider (T3, S3)."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import structlog

from mnemora.embeddings.errors import (
    EmbeddingModelUnavailableError,
    EmbeddingRuntimeUnavailableError,
)
from mnemora.embeddings.ports import EmbeddingProvider
from mnemora.infra.embeddings.onnx_provider import DEFAULT_THREADS, OnnxEmbeddingProvider

ProviderStatus = Literal["not_loaded", "available", "unavailable", "disabled"]
ProviderFactory = Callable[[], EmbeddingProvider | None]
PROVIDER_UNAVAILABLE_EVENT = "embeddings.provider_unavailable"
PROVIDER_CLOSE_FAILED_EVENT = "embeddings.provider_close_failed"

logger = structlog.get_logger("mnemora.infra.embeddings.runtime")


@dataclass(frozen=True, slots=True)
class EmbeddingProviderState:
    """Current provider lifecycle state exposed through `/diagnostics`."""

    status: ProviderStatus
    reason: str | None = None


def default_embedding_provider_factory() -> EmbeddingProvider:
    """Build the pinned local ONNX provider selected by the embeddings benchmark."""
    return OnnxEmbeddingProvider(threads=DEFAULT_THREADS)


def _load_failure_reason(exc: Exception) -> str:
    if isinstance(exc, EmbeddingModelUnavailableError):
        return "model_unavailable"
    if isinstance(exc, EmbeddingRuntimeUnavailableError):
        return "runtime_unavailable"
    return type(exc).__name__


class EmbeddingProviderRuntime:
    """Loads one embedding provider lazily, once and thread-safely.

    The provider is optional: a factory may return None (disabled) or raise
    because the pinned model files or the optional runtime packages are
    missing. Both cases are cached with a sanitized reason, logged once, and
    never retried or propagated per request.
    """

    def __init__(self, *, factory: ProviderFactory | None = None) -> None:
        self._factory = factory or default_embedding_provider_factory
        self._lock = threading.Lock()
        self._provider: EmbeddingProvider | None = None
        self._state = EmbeddingProviderState(status="not_loaded")
        self._attempted = False
        self._closed = False

    def get_provider(self) -> EmbeddingProvider | None:
        """Return the shared provider, attempting the one lazy load if needed."""
        with self._lock:
            if not self._attempted:
                self._attempted = True
                self._load_locked()
            return self._provider

    def state(self) -> EmbeddingProviderState:
        """Return the current state without triggering a provider load."""
        with self._lock:
            return self._state

    def close(self) -> None:
        """Release the loaded provider once during application shutdown."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            provider = self._provider
            self._provider = None
        if provider is None:
            return
        close = getattr(provider, "close", None)
        if not callable(close):
            return
        try:
            close()
        except Exception as exc:
            try:
                logger.warning(
                    PROVIDER_CLOSE_FAILED_EVENT,
                    error_class=type(exc).__name__,
                )
            except Exception:
                return

    def _load_locked(self) -> None:
        try:
            provider = self._factory()
        except Exception as exc:
            reason = _load_failure_reason(exc)
            self._state = EmbeddingProviderState(status="unavailable", reason=reason)
            self._log_unavailable(
                status="unavailable",
                reason=reason,
                error_class=type(exc).__name__,
            )
            return
        if provider is None:
            self._state = EmbeddingProviderState(status="disabled", reason="disabled")
            self._log_unavailable(status="disabled", reason="disabled", error_class=None)
            return
        self._provider = provider
        self._state = EmbeddingProviderState(status="available")

    @staticmethod
    def _log_unavailable(*, status: str, reason: str, error_class: str | None) -> None:
        try:
            logger.warning(
                PROVIDER_UNAVAILABLE_EVENT,
                status=status,
                reason=reason,
                error_class=error_class,
            )
        except Exception:
            return


__all__ = [
    "PROVIDER_CLOSE_FAILED_EVENT",
    "PROVIDER_UNAVAILABLE_EVENT",
    "EmbeddingProviderRuntime",
    "EmbeddingProviderState",
    "ProviderFactory",
    "ProviderStatus",
    "default_embedding_provider_factory",
]
