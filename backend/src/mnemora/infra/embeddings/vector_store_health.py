"""Application-scoped observation of SQLite vector-store open failures (T3).

Opening `SqliteEmbeddingVectorStore` requires the optional SQLite-Vector
extension. When it is missing (or the store cannot be opened for any other
reason), semantic retrieval and ingest indexing degrade while the rest of the
HTTP API keeps working. The first failure of the process is logged once as a
sanitized structured warning carrying only the error class, and the degraded
state is readable so `GET /diagnostics` can report a distinct reason.
"""

from __future__ import annotations

import threading

import structlog

from mnemora.embeddings.errors import EmbeddingVectorStoreUnavailableError

VECTOR_STORE_UNAVAILABLE_EVENT = "embeddings.vector_store_unavailable"
VECTOR_STORE_UNAVAILABLE_REASON = "vector_store_unavailable"
VECTOR_STORE_UNAVAILABLE_CHANNEL_REASON = (
    f"unavailable:{EmbeddingVectorStoreUnavailableError.__name__}"
)

logger = structlog.get_logger("mnemora.infra.embeddings.vector_store")


class VectorStoreAvailability:
    """Tracks vector-store open failures for one application process.

    The first recorded failure logs a single structured warning; later
    failures only keep the degraded state so per-request paths never spam the
    log. The recorded state never carries a message, path or secret.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failed = False
        self._logged = False

    def record_failure(self, exc: Exception) -> None:
        """Record a degraded open failure, logging the first one with its class."""
        with self._lock:
            self._failed = True
            should_log = not self._logged
            self._logged = True
        if not should_log:
            return
        try:
            logger.warning(
                VECTOR_STORE_UNAVAILABLE_EVENT,
                error_class=type(exc).__name__,
            )
        except Exception:
            return

    def available(self) -> bool:
        """Return False once any vector-store open failed in this process."""
        with self._lock:
            return not self._failed


__all__ = [
    "VECTOR_STORE_UNAVAILABLE_CHANNEL_REASON",
    "VECTOR_STORE_UNAVAILABLE_EVENT",
    "VECTOR_STORE_UNAVAILABLE_REASON",
    "VectorStoreAvailability",
]
