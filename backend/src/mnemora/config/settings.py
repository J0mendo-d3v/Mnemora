"""Process settings loaded from the environment."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

from mnemora import __version__

_DEFAULT_DATABASE_PATH = Path.home() / ".local" / "share" / "mnemora" / "mnemora.db"


class Settings(BaseSettings):
    """Backend runtime configuration, overridable with `MNEMORA_*` variables."""

    model_config = SettingsConfigDict(env_prefix="MNEMORA_", extra="ignore")

    app_name: str = "mnemora"
    version: str = __version__
    environment: str = "local"
    log_level: str = "INFO"
    database_path: Path = _DEFAULT_DATABASE_PATH
    sqlite_busy_timeout_ms: int = 5000
    embedding_indexing_enabled: bool = False


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached process settings."""
    return Settings()
