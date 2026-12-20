"""Minimal Project Intelligence Profile (PIP) contract.

Spec 14 defines per-project profiles as the authoritative configuration layer below
mandatory security/privacy rules. Only the fields the first MVP needs to identify a
profile are modelled here; the remaining sections arrive with their consumers.
"""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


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
