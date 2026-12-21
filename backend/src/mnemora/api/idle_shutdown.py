"""Opt-in idle shutdown for the FastAPI process (S12)."""

from __future__ import annotations

import asyncio
import os
import signal
import time
from collections.abc import Callable

import structlog
from starlette.types import ASGIApp, Receive, Scope, Send

logger = structlog.get_logger("mnemora.api.idle_shutdown")

MAX_IDLE_CHECK_INTERVAL_SECONDS = 10.0
MIN_IDLE_CHECK_INTERVAL_SECONDS = 0.05


def default_idle_shutdown() -> None:
    """Request graceful process shutdown so uvicorn drains and exits."""
    os.kill(os.getpid(), signal.SIGTERM)


def idle_check_interval(timeout_seconds: float) -> float:
    """Return the polling interval for an idle timeout in seconds."""
    return max(
        MIN_IDLE_CHECK_INTERVAL_SECONDS,
        min(MAX_IDLE_CHECK_INTERVAL_SECONDS, timeout_seconds / 4.0),
    )


class IdleTracker:
    """Monotonic timestamp of the most recent HTTP request."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.last_request_at = clock()

    def touch(self) -> None:
        """Record request activity."""
        self.last_request_at = self.clock()


class IdleActivityMiddleware:
    """Record every HTTP request so idle shutdown can measure inactivity."""

    def __init__(self, app: ASGIApp, *, tracker: IdleTracker) -> None:
        self.app = app
        self.tracker = tracker

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") == "http":
            self.tracker.touch()
        await self.app(scope, receive, send)


async def monitor_idle(
    tracker: IdleTracker,
    *,
    timeout_seconds: int,
    shutdown: Callable[[], None],
) -> None:
    """Poll until the process has been idle for the timeout, then shut down once."""
    interval = idle_check_interval(timeout_seconds)
    while True:
        await asyncio.sleep(interval)
        idle_seconds = tracker.clock() - tracker.last_request_at
        if idle_seconds >= timeout_seconds:
            logger.info("idle_shutdown.triggered", timeout_seconds=timeout_seconds)
            shutdown()
            return
