"""Process settings loaded from the environment."""

from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from mnemora import __version__

_DEFAULT_DATABASE_PATH = Path.home() / ".local" / "share" / "mnemora" / "mnemora.db"
DEFAULT_CODE_MAX_FILES_PER_PROJECT = 100000
DEFAULT_CODE_MAX_WALK_ENTRIES = 500000


class Settings(BaseSettings):
    """Backend runtime configuration, overridable with `MNEMORA_*` variables."""

    model_config = SettingsConfigDict(env_prefix="MNEMORA_", extra="ignore")

    app_name: str = "mnemora"
    version: str = __version__
    environment: str = "local"
    log_level: str = "INFO"
    tenant_id: str = Field(default="default", min_length=1)
    api_token: str | None = None
    database_path: Path = _DEFAULT_DATABASE_PATH
    sqlite_busy_timeout_ms: int = 5000
    embedding_indexing_enabled: bool = False
    code_allowed_roots: Annotated[list[Path], NoDecode] = Field(default_factory=list)
    code_max_files_per_project: int = Field(default=DEFAULT_CODE_MAX_FILES_PER_PROJECT, ge=1)
    code_max_walk_entries: int = Field(default=DEFAULT_CODE_MAX_WALK_ENTRIES, ge=1)
    code_freshness_cache_ms: int = Field(default=0, ge=0)

    @field_validator("api_token", mode="before")
    @classmethod
    def _normalize_api_token(cls, value: object) -> object:
        """Treat an empty token environment value as unset."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("code_allowed_roots", mode="before")
    @classmethod
    def _parse_code_allowed_roots(cls, value: object) -> object:
        """Parse colon-separated environment roots into a list of paths."""
        if value is None:
            return []
        if isinstance(value, str):
            return [Path(part.strip()) for part in value.split(":") if part.strip()]
        if isinstance(value, Sequence):
            return [Path(str(item)) for item in value]
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached process settings."""
    return Settings()
