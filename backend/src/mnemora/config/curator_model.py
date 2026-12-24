"""Environment configuration for the optional curator model transport (S15).

The curator model is off unless both an endpoint and a model are configured.
Endpoint, model name and API key come from environment settings; the key is
never stored in the repository, the memory database or logs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlparse

from mnemora.curator.model import (
    DEFAULT_CURATOR_MODEL_MAX_TOKENS,
    MAX_CURATOR_MODEL_TOKENS,
    CuratorModel,
    CuratorModelConsent,
)
from mnemora.serve import is_loopback_bind_host

DEFAULT_CURATOR_MODEL_TIMEOUT_SECONDS = 30.0
MAX_CURATOR_MODEL_TIMEOUT_SECONDS = 300.0


def validate_curator_endpoint(value: str) -> str:
    """Validate the endpoint URL, requiring HTTPS for every non-loopback host (S15)."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("curator model endpoint must be a non-empty http(s) URL")
    endpoint = value.strip()
    parsed = urlparse(endpoint)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("curator model endpoint must be an http(s) URL")
    host = (parsed.hostname or "").strip()
    if parsed.scheme == "http" and not is_loopback_bind_host(host):
        raise ValueError("curator model endpoint must use https unless the host is loopback")
    return endpoint


def _validated_endpoint(value: str | None) -> str | None:
    if value is None:
        return None
    return validate_curator_endpoint(value)


@dataclass(frozen=True)
class CuratorModelSettings:
    """Resolved transport configuration; `endpoint` and `model` are set together."""

    endpoint: str | None = None
    model: str | None = None
    api_key: str | None = field(default=None, repr=False)
    timeout_seconds: float = DEFAULT_CURATOR_MODEL_TIMEOUT_SECONDS
    max_tokens: int = DEFAULT_CURATOR_MODEL_MAX_TOKENS

    def __post_init__(self) -> None:
        endpoint = _validated_endpoint(self.endpoint)
        model = self.model.strip() if isinstance(self.model, str) else self.model
        if model == "":
            model = None
        if (endpoint is None) != (model is None):
            raise ValueError(
                "curator model requires both endpoint and model, or neither to stay off"
            )
        if self.api_key is not None:
            if not isinstance(self.api_key, str) or not self.api_key.strip():
                raise ValueError("curator model api key must be a non-empty string when present")
            object.__setattr__(self, "api_key", self.api_key.strip())
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, (int, float))
            or not 0 < float(self.timeout_seconds) <= MAX_CURATOR_MODEL_TIMEOUT_SECONDS
        ):
            raise ValueError(
                "curator model timeout_seconds must be greater than 0 and at most "
                f"{MAX_CURATOR_MODEL_TIMEOUT_SECONDS}"
            )
        if (
            isinstance(self.max_tokens, bool)
            or not isinstance(self.max_tokens, int)
            or not 1 <= self.max_tokens <= MAX_CURATOR_MODEL_TOKENS
        ):
            raise ValueError(
                f"curator model max_tokens must be between 1 and {MAX_CURATOR_MODEL_TOKENS}"
            )
        object.__setattr__(self, "endpoint", endpoint)
        object.__setattr__(self, "model", model)

    @property
    def configured(self) -> bool:
        """Return True only when an endpoint and a model are both configured."""
        return self.endpoint is not None and self.model is not None


def build_curator_model(
    settings: CuratorModelSettings, *, consent: CuratorModelConsent
) -> CuratorModel | None:
    """Return the HTTP transport when configured with consent, otherwise None (model off)."""
    if not settings.configured:
        return None
    from mnemora.curator.model_http import OpenAiCompatibleCuratorModel

    assert settings.endpoint is not None and settings.model is not None
    return OpenAiCompatibleCuratorModel(
        endpoint=settings.endpoint,
        model_id=settings.model,
        api_key=settings.api_key,
        timeout_seconds=settings.timeout_seconds,
        max_tokens=settings.max_tokens,
        consent=consent,
    )


__all__ = [
    "DEFAULT_CURATOR_MODEL_MAX_TOKENS",
    "DEFAULT_CURATOR_MODEL_TIMEOUT_SECONDS",
    "MAX_CURATOR_MODEL_TIMEOUT_SECONDS",
    "CuratorModelSettings",
    "build_curator_model",
    "validate_curator_endpoint",
]
