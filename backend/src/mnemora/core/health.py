"""Health status contract and evaluation for the backend process."""

import time
from typing import Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """Response contract for `GET /health`."""

    status: Literal["ok"] = "ok"
    version: str
    uptime_seconds: float = Field(ge=0.0)


def build_health_response(
    *, version: str, started_at: float, now: float | None = None
) -> HealthResponse:
    """Assemble a health payload from the monotonic process start time."""
    current = time.monotonic() if now is None else now
    return HealthResponse(version=version, uptime_seconds=max(0.0, current - started_at))
