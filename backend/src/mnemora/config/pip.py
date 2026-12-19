"""Minimal Project Intelligence Profile (PIP) contract.

Spec 14 defines per-project profiles as the authoritative configuration layer below
mandatory security/privacy rules. Phase 4 extends the profile with the advisor
boundaries, context budgets, RRF parameters and channel switches (D1, D3, D6, D7).
"""

from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from mnemora.context_engine import (
    DEFAULT_CONTEXT_BUDGET_BYTES,
    HARD_MAX_CONTEXT_BUDGET_BYTES,
    MIN_CONTEXT_BUDGET_BYTES,
    ChannelSelection,
    RrfParams,
)
from mnemora.memory.enums import MemoryState


class AdvisorMode(StrEnum):
    """Advisor authority modes (spec 3.4)."""

    ASSISTED = "assisted_decision"
    AUTONOMOUS = "autonomous_decision"


class ProjectProfile(BaseModel):
    """Minimal per-project profile; `tenant_id` and `project_id` are reserved keys."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    profile_version: int = Field(default=1, ge=1)
    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    advisor_mode: AdvisorMode = AdvisorMode.ASSISTED
    external_models_allowed: bool = False
    context_budget_bytes: int = DEFAULT_CONTEXT_BUDGET_BYTES
    rrf: RrfParams = Field(default_factory=RrfParams)
    channels: ChannelSelection = Field(default_factory=ChannelSelection)
    default_state_filter: MemoryState = MemoryState.ACTIVE

    @model_validator(mode="after")
    def _validate_phase_four(self) -> Self:
        if self.advisor_mode is AdvisorMode.AUTONOMOUS:
            raise ValueError("autonomous_decision is not available in this phase")
        if self.external_models_allowed:
            raise ValueError("external_models_allowed must be False in this phase")
        if (
            self.context_budget_bytes < MIN_CONTEXT_BUDGET_BYTES
            or self.context_budget_bytes > HARD_MAX_CONTEXT_BUDGET_BYTES
        ):
            raise ValueError(
                f"context_budget_bytes must be between {MIN_CONTEXT_BUDGET_BYTES} and "
                f"{HARD_MAX_CONTEXT_BUDGET_BYTES}"
            )
        if self.default_state_filter in (MemoryState.DEPRECATED, MemoryState.DELETED):
            raise ValueError("default_state_filter cannot be DEPRECATED or DELETED")
        return self
