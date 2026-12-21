"""Application-scoped observation of SQLite vector-store open failures (T3).

Opening `SqliteEmbeddingVectorStore` requires the optional SQLite-Vector
extension. When it is missing or cannot be loaded (a permanent failure),
semantic retrieval and ingest indexing degrade for the process while the rest
of the HTTP API keeps working. Any other open failure is treated as transient:
it degrades until a retry after the cooldown succeeds, and recovery clears the
diagnostics reason. Each transition into the degraded state logs one sanitized
structured warning carrying only the error class, never once per retry, and
the recorded state never carries a message, path or secret.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

import structlog

from mnemora.embeddings.errors import EmbeddingVectorStoreUnavailableError

VECTOR_STORE_UNAVAILABLE_EVENT = "embeddings.vector_store_unavailable"
VECTOR_STORE_UNAVAILABLE_REASON = "vector_store_unavailable"
VECTOR_STORE_UNAVAILABLE_CHANNEL_REASON = (
    f"unavailable:{EmbeddingVectorStoreUnavailableError.__name__}"
)
DEFAULT_RETRY_COOLDOWN_SECONDS = 30.0

logger = structlog.get_logger("mnemora.infra.embeddings.vector_store")


def _is_sqlite_error(exc: BaseException) -> bool:
    """Detect a sqlite3 error without importing sqlite3 outside the SQLite adapter."""
    return any(
        base.__module__ in ("sqlite3", "_sqlite3") and base.__name__ == "Error"
        for base in type(exc).__mro__
    )


def _is_permanent_failure(exc: BaseException) -> bool:
    """Return True when the SQLite-Vector extension itself is unavailable."""
    if isinstance(exc, EmbeddingVectorStoreUnavailableError):
        return True
    if isinstance(exc, (OSError, ImportError)):
        return True
    if _is_sqlite_error(exc):
        message = str(exc).lower()
        return "locked" not in message and "busy" not in message
    return False


class VectorStoreAvailability:
    """Tracks vector-store open failures for one application process.

    Permanent failures (missing or unloadable SQLite-Vector extension) stay
    latched. Transient failures may be retried once the injectable clock passes
    the cooldown, and a successful open clears the degraded state.
    """

    def __init__(
        self,
        clock: Callable[[], float] | None = None,
        *,
        cooldown_seconds: float = DEFAULT_RETRY_COOLDOWN_SECONDS,
    ) -> None:
        self._clock = clock or time.monotonic
        self._cooldown_seconds = cooldown_seconds
        self._lock = threading.Lock()
        self._failed = False
        self._permanent = False
        self._next_retry_at = 0.0

    def record_failure(self, exc: Exception) -> None:
        """Record a degraded open failure, logging once per degraded transition."""
        permanent = _is_permanent_failure(exc)
        next_retry_at = self._clock() + self._cooldown_seconds
        with self._lock:
            should_log = not self._failed
            self._failed = True
            self._permanent = self._permanent or permanent
            self._next_retry_at = next_retry_at
        if not should_log:
            return
        try:
            logger.warning(
                VECTOR_STORE_UNAVAILABLE_EVENT,
                error_class=type(exc).__name__,
            )
        except Exception:
            return

    def record_success(self) -> None:
        """Clear the degraded state after the vector store opens successfully."""
        with self._lock:
            self._failed = False
            self._permanent = False
            self._next_retry_at = 0.0

    def available(self) -> bool:
        """Return False while the vector store is degraded for diagnostics."""
        with self._lock:
            return not self._failed

    def should_attempt(self) -> bool:
        """Return True when opening the vector store can be attempted now."""
        with self._lock:
            if not self._failed:
                return True
            if self._permanent:
                return False
            return self._clock() >= self._next_retry_at


__all__ = [
    "DEFAULT_RETRY_COOLDOWN_SECONDS",
    "VECTOR_STORE_UNAVAILABLE_CHANNEL_REASON",
    "VECTOR_STORE_UNAVAILABLE_EVENT",
    "VECTOR_STORE_UNAVAILABLE_REASON",
    "VectorStoreAvailability",
]
