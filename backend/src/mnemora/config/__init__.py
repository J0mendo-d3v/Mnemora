"""Configuration: process settings and the Project Intelligence Profile contract."""

from mnemora.config.curator_model import (
    DEFAULT_CURATOR_MODEL_TIMEOUT_SECONDS,
    CuratorModelSettings,
    build_curator_model,
)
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
    "DEFAULT_CURATOR_MODEL_TIMEOUT_SECONDS",
    "DEFAULT_TIER2_DIGEST_LIMIT",
    "MAX_TIER2_DIGEST_LIMIT",
    "TIER2_DIGEST_RECENT_PAST",
    "AdvisorMode",
    "CuratorModelSettings",
    "ProjectProfile",
    "Settings",
    "Tier2AutoApplyConfig",
    "Tier2ProjectConfig",
    "build_curator_model",
    "get_settings",
]
