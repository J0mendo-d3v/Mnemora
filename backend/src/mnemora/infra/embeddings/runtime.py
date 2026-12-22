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

ProviderStatus = Literal["not_loaded", "loading", "available", "unavailable", "disabled"]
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


def _load_failure_reason(exc: BaseException) -> str:
    if isinstance(exc, EmbeddingModelUnavailableError):
        return "model_unavailable"
    if isinstance(exc, EmbeddingRuntimeUnavailableError):
        return "runtime_unavailable"
    return type(exc).__name__


class EmbeddingProviderRuntime:
    """Loads one embedding provider lazily, once and thread-safely.

    The provider is optional: a factory may return None (disabled) or raise
    because the pinned model files or the optional runtime packages are
    missing. Both cases are cached for the process lifetime with a sanitized
    reason, logged once, and never retried or propagated per request.

    The factory runs outside the state lock behind a one-shot guard so the
    multi-second ONNX load never blocks `state()`: while it runs, `state()`
    reads `loading`, and concurrent `get_provider()` callers wait for the same
    load result with exactly one factory call.
    """

    def __init__(self, *, factory: ProviderFactory | None = None) -> None:
        self._factory = factory or default_embedding_provider_factory
        self._lock = threading.Lock()
        self._provider: EmbeddingProvider | None = None
        self._state = EmbeddingProviderState(status="not_loaded")
        self._attempted = False
        self._closed = False
        self._load_done = threading.Event()

    def get_provider(self) -> EmbeddingProvider | None:
        """Return the shared provider, attempting the one lazy load if needed."""
        with self._lock:
            if not self._attempted:
                self._attempted = True
                self._load_done = threading.Event()
                self._state = EmbeddingProviderState(status="loading")
                loader = True
            else:
                loader = False
            done = self._load_done
        if not loader:
            done.wait()
            with self._lock:
                return self._provider
        self._load(done)
        with self._lock:
            return self._provider

    def state(self) -> EmbeddingProviderState:
        """Return the current state without blocking on a provider load."""
        with self._lock:
            return self._state

    def close(self) -> None:
        """Release the loaded provider once, or after an in-flight load finishes.

        Calling `close()` while the factory is still running does not block:
        the in-flight loader closes the provider it built instead of storing
        it, so the provider is never leaked and `close()` stays idempotent.
        Closing after a load publishes `unavailable` with reason `closed` so
        `state()` and `get_provider()` agree.
        """
        with self._lock:
            if self._closed:
                return
            self._closed = True
            provider = self._provider
            self._provider = None
            if self._state.status in ("available", "loading"):
                self._state = EmbeddingProviderState(status="unavailable", reason="closed")
        self._close_provider(provider)

    def _load(self, done: threading.Event) -> None:
        provider: EmbeddingProvider | None = None
        failure: BaseException | None = None
        try:
            try:
                provider = self._factory()
            except BaseException as exc:
                failure = exc
            stale_provider = self._publish_result(provider, failure)
            if failure is not None:
                self._log_unavailable(
                    status="unavailable",
                    reason=_load_failure_reason(failure),
                    error_class=type(failure).__name__,
                )
            elif provider is None:
                self._log_unavailable(status="disabled", reason="disabled", error_class=None)
            if stale_provider is not None:
                self._close_provider(stale_provider)
        finally:
            done.set()
        if failure is not None and not isinstance(failure, Exception):
            raise failure

    def _publish_result(
        self,
        provider: EmbeddingProvider | None,
        failure: BaseException | None,
    ) -> EmbeddingProvider | None:
        stale_provider: EmbeddingProvider | None = None
        with self._lock:
            if failure is not None:
                self._state = EmbeddingProviderState(
                    status="unavailable", reason=_load_failure_reason(failure)
                )
            elif provider is None:
                self._state = EmbeddingProviderState(status="disabled", reason="disabled")
            elif self._closed:
                self._state = EmbeddingProviderState(status="unavailable", reason="closed")
                stale_provider = provider
            else:
                self._provider = provider
                self._state = EmbeddingProviderState(status="available")
        return stale_provider

    def _close_provider(self, provider: EmbeddingProvider | None) -> None:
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
