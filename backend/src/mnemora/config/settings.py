"""Process settings loaded from the environment."""

import re
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Self

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from mnemora import __version__
from mnemora.config.curator_model import CuratorModelSettings

_DEFAULT_DATABASE_PATH = Path.home() / ".local" / "share" / "mnemora" / "mnemora.db"
API_TOKEN_FILENAME = "api-token"
HUMAN_TOKEN_FILENAME = "human-token"
CURATOR_MODEL_CONSENT_FILENAME = "curator-model-consent.json"
DEFAULT_ALLOWED_HOSTS = ("127.0.0.1", "localhost", "[::1]")
DEFAULT_CODE_MAX_FILES_PER_PROJECT = 100000
DEFAULT_CODE_MAX_WALK_ENTRIES = 500000
_MIN_API_TOKEN_LENGTH = 16
_BLANK_API_TOKEN_MESSAGE = (
    "MNEMORA_API_TOKEN is set but empty; unset it to run without authentication "
    "or provide a token of at least 16 characters"
)
_TOKEN_WHITESPACE_MESSAGE = "MNEMORA_API_TOKEN must not contain whitespace or control characters"
_WHITESPACE_OR_CONTROL_CHARACTERS = re.compile(r"[\s\x00-\x1f\x7f-\x9f]")


def _validate_token_value(value: object, *, env_name: str) -> object:
    if value is None:
        return None
    if isinstance(value, str):
        if not value.strip():
            if env_name == "MNEMORA_API_TOKEN":
                raise ValueError(_BLANK_API_TOKEN_MESSAGE)
            raise ValueError(
                f"{env_name} is set but empty; unset it to run without authentication "
                f"or provide a token of at least {_MIN_API_TOKEN_LENGTH} characters"
            )
        if _WHITESPACE_OR_CONTROL_CHARACTERS.search(value):
            if env_name == "MNEMORA_API_TOKEN":
                raise ValueError(_TOKEN_WHITESPACE_MESSAGE)
            raise ValueError(f"{env_name} must not contain whitespace or control characters")
        if len(value) < _MIN_API_TOKEN_LENGTH:
            raise ValueError(f"{env_name} must be at least {_MIN_API_TOKEN_LENGTH} characters")
    return value


def _read_local_token(path: Path, *, env_name: str) -> str | None:
    label = "API" if env_name == "MNEMORA_API_TOKEN" else "human"
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        detail = exc.strerror or str(exc)
        raise ValueError(f"cannot read local {label} token file {path}: {detail}") from exc
    token = raw.rstrip("\r\n")
    if not token:
        raise ValueError(f"local {label} token file {path} is empty; delete it or set {env_name}")
    if _WHITESPACE_OR_CONTROL_CHARACTERS.search(token):
        raise ValueError(
            f"local {label} token file {path} must not contain whitespace or control characters"
        )
    if len(token) < _MIN_API_TOKEN_LENGTH:
        raise ValueError(
            f"local {label} token file {path} must be at least {_MIN_API_TOKEN_LENGTH} characters"
        )
    return token


class Settings(BaseSettings):
    """Backend runtime configuration, overridable with `MNEMORA_*` variables."""

    model_config = SettingsConfigDict(env_prefix="MNEMORA_", extra="ignore")

    app_name: str = "mnemora"
    version: str = __version__
    environment: str = "local"
    log_level: str = "INFO"
    tenant_id: str = Field(default="default", min_length=1)
    api_token: str | None = None
    human_token: str | None = None
    allowed_hosts: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: list(DEFAULT_ALLOWED_HOSTS)
    )
    database_path: Path = _DEFAULT_DATABASE_PATH
    evaluation_dir: Path | None = None
    sqlite_busy_timeout_ms: int = 5000
    embedding_indexing_enabled: bool = False
    session_index: bool = False
    curator_model_endpoint: str | None = None
    curator_model: str | None = None
    curator_model_api_key: str | None = Field(default=None, repr=False)
    curator_model_consent_file: Path | None = None
    curator_model_timeout_seconds: float = 30.0
    curator_model_max_tokens: int = 512
    code_allowed_roots: Annotated[list[Path], NoDecode] = Field(default_factory=list)
    code_max_files_per_project: int = Field(default=DEFAULT_CODE_MAX_FILES_PER_PROJECT, ge=1)
    code_max_walk_entries: int = Field(default=DEFAULT_CODE_MAX_WALK_ENTRIES, ge=1)
    code_freshness_cache_ms: int = Field(default=0, ge=0)
    idle_shutdown_seconds: int = Field(default=0, ge=0)

    @property
    def resolved_evaluation_dir(self) -> Path:
        """Return the configured evaluation directory or `<data dir>/evaluation`."""
        if self.evaluation_dir is not None:
            return self.evaluation_dir
        return self.database_path.parent / "evaluation"

    @property
    def api_token_file(self) -> Path:
        """Return the local API token path in the database data directory."""
        return self.database_path.parent / API_TOKEN_FILENAME

    @property
    def human_token_file(self) -> Path:
        """Return the local human credential path in the database data directory."""
        return self.database_path.parent / HUMAN_TOKEN_FILENAME

    @property
    def resolved_curator_model_consent_file(self) -> Path:
        """Return the curator model confirmation path outside the memory database."""
        if self.curator_model_consent_file is not None:
            return self.curator_model_consent_file
        return self.database_path.parent / CURATOR_MODEL_CONSENT_FILENAME

    @property
    def curator_model_settings(self) -> CuratorModelSettings:
        """Resolve the optional curator model transport configuration (S15)."""
        return CuratorModelSettings(
            endpoint=self.curator_model_endpoint,
            model=self.curator_model,
            api_key=self.curator_model_api_key,
            timeout_seconds=self.curator_model_timeout_seconds,
            max_tokens=self.curator_model_max_tokens,
        )

    @field_validator("api_token", mode="before")
    @classmethod
    def _validate_api_token(cls, value: object) -> object:
        """Reject blank, whitespace/control-bearing or short tokens."""
        return _validate_token_value(value, env_name="MNEMORA_API_TOKEN")

    @field_validator("human_token", mode="before")
    @classmethod
    def _validate_human_token(cls, value: object) -> object:
        """Reject blank, whitespace/control-bearing or short human tokens."""
        return _validate_token_value(value, env_name="MNEMORA_HUMAN_TOKEN")

    @field_validator("allowed_hosts", mode="before")
    @classmethod
    def _parse_allowed_hosts(cls, value: object) -> object:
        """Parse comma/whitespace-separated hosts, falling back to loopback names."""
        if value is None:
            return list(DEFAULT_ALLOWED_HOSTS)
        if isinstance(value, str):
            entries = [part for part in re.split(r"[,\s]+", value.strip()) if part]
            return entries or list(DEFAULT_ALLOWED_HOSTS)
        if isinstance(value, Sequence):
            entries = [str(item).strip() for item in value if str(item).strip()]
            return entries or list(DEFAULT_ALLOWED_HOSTS)
        return value

    @model_validator(mode="after")
    def _load_local_tokens(self) -> Self:
        """Load local token files when no token is configured in the environment."""
        if self.api_token is None:
            self.api_token = _read_local_token(self.api_token_file, env_name="MNEMORA_API_TOKEN")
        if self.human_token is None:
            self.human_token = _read_local_token(
                self.human_token_file, env_name="MNEMORA_HUMAN_TOKEN"
            )
        return self

    @field_validator("idle_shutdown_seconds", mode="before")
    @classmethod
    def _parse_idle_shutdown_seconds(cls, value: object) -> object:
        """Treat unset, empty or blank timeouts as disabled."""
        if value is None:
            return 0
        if isinstance(value, str) and not value.strip():
            return 0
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
