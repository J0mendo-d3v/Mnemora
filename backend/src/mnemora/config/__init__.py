"""Configuration: process settings and the Project Intelligence Profile contract."""

from mnemora.config.pip import AdvisorMode, ProjectProfile
from mnemora.config.settings import Settings, get_settings
from mnemora.config.tiering import (
    DEFAULT_TIER2_DIGEST_LIMIT,
    MAX_TIER2_DIGEST_LIMIT,
    TIER2_DIGEST_RECENT_PAST,
    Tier2AutoApplyConfig,
    Tier2ProjectConfig,
)

__all__ = [
    "DEFAULT_TIER2_DIGEST_LIMIT",
    "MAX_TIER2_DIGEST_LIMIT",
    "TIER2_DIGEST_RECENT_PAST",
    "AdvisorMode",
    "ProjectProfile",
    "Settings",
    "Tier2AutoApplyConfig",
    "Tier2ProjectConfig",
    "get_settings",
]
