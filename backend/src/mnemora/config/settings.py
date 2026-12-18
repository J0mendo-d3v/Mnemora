"""Process settings loaded from the environment."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

from mnemora import __version__


class Settings(BaseSettings):
    """Backend runtime configuration, overridable with `MNEMORA_*` variables."""

    model_config = SettingsConfigDict(env_prefix="MNEMORA_", extra="ignore")

    app_name: str = "mnemora"
    version: str = __version__
    environment: str = "local"
    log_level: str = "INFO"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached process settings."""
    return Settings()
