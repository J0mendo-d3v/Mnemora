"""Pydantic response contract for the first-turn signal route (W6, S7)."""

from __future__ import annotations

from pydantic import BaseModel, Field


class FirstTurnSignalResponse(BaseModel):
    """Counts only: pending proposals and approved memories with changed anchors."""

    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    pending_proposals: int = Field(ge=0)
    changed_anchored_memories: int = Field(ge=0)
