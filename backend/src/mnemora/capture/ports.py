"""Ports for the capture journal context (D3, D4)."""

from __future__ import annotations

from contextlib import AbstractContextManager
from typing import Protocol

from mnemora.capture.models import (
    AppendBatchResult,
    CaptureBatch,
    CaptureEventRecord,
    CaptureSessionState,
    CaptureSnapshot,
    CaptureWatermark,
)

MAX_SESSION_LIST_LIMIT = 100
MAX_SESSION_LIST_OFFSET = 10_000


class CaptureEventRepository(Protocol):
    """Persistence port for capture events, sessions and watermarks."""

    def append_batch(self, batch: CaptureBatch) -> AppendBatchResult: ...

    def list_events(
        self, *, tenant_id: str, project_id: str, session_id: str
    ) -> tuple[CaptureEventRecord, ...]: ...

    def list_watermarks(
        self, *, tenant_id: str, project_id: str, session_id: str
    ) -> tuple[CaptureWatermark, ...]: ...

    def get_session(
        self, *, tenant_id: str, project_id: str, session_id: str
    ) -> CaptureSessionState | None: ...

    def list_sessions(
        self, *, tenant_id: str, project_id: str, limit: int, offset: int
    ) -> tuple[CaptureSessionState, ...]: ...


class CaptureSnapshotReader(Protocol):
    """Read-only snapshot port; never writes advisor, memory or code tables."""

    def snapshot(
        self, *, tenant_id: str, project_id: str, session_id: str
    ) -> CaptureSnapshot | None: ...

    def count_pending_verdicts(self, *, tenant_id: str, project_id: str) -> int: ...


class CaptureRepositories(Protocol):
    """Repositories bound to one capture unit-of-work scope."""

    @property
    def events(self) -> CaptureEventRepository: ...

    @property
    def snapshots(self) -> CaptureSnapshotReader: ...


class CaptureUnitOfWork(Protocol):
    """Opens read and write scopes and binds capture repositories."""

    def read(self) -> AbstractContextManager[CaptureRepositories]: ...

    def transaction(self) -> AbstractContextManager[CaptureRepositories]: ...
