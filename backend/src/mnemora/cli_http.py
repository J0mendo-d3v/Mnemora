"""Standard-library HTTP client and credential loading for Mnemora CLI commands."""

from __future__ import annotations

import http.client
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

DEFAULT_URL = "http://127.0.0.1:8000"
API_TOKEN_FILENAME = "api-token"
HUMAN_TOKEN_FILENAME = "human-token"
_DEFAULT_TIMEOUT_SECONDS = 10.0
_MIN_TOKEN_LENGTH = 16
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_WHITESPACE_OR_CONTROL = re.compile(r"[\s\x00-\x1f\x7f-\x9f]")
_ANSI_ESCAPE = re.compile(
    r"\x1b(?:"
    r"\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\[[0-?]*[ -/]*[@-~]"
    r"|[PX^_][^\x1b]*(?:\x1b\\)"
    r"|[ -/]*[@-~]"
    r")"
)
_TERMINAL_CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_TERMINAL_STREAM_CONTROL_CHARACTERS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


class CliConfigError(Exception):
    """Raised when CLI arguments, URL policy or credentials are invalid."""


class CliConnectionError(Exception):
    """Raised when the backend cannot be reached over HTTP."""


class CliHttpError(Exception):
    """Raised when the backend answers with an HTTP error status."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def sanitize_terminal_text(value: object) -> str:
    """Strip terminal escape sequences and neutralize remaining control characters."""
    text = "" if value is None else str(value)
    text = _ANSI_ESCAPE.sub("", text)
    return _TERMINAL_CONTROL_CHARACTERS.sub("?", text)


def sanitize_terminal_stream_text(text: str) -> str:
    """Sanitize CLI output while preserving the line breaks and tabs it emits."""
    return _TERMINAL_STREAM_CONTROL_CHARACTERS.sub("?", _ANSI_ESCAPE.sub("", text))


def _validate_token(value: str, *, env_name: str) -> str:
    if not value.strip():
        raise CliConfigError(
            f"{env_name} is set but empty; unset it to run without authentication "
            f"or provide a token of at least {_MIN_TOKEN_LENGTH} characters"
        )
    if _WHITESPACE_OR_CONTROL.search(value):
        raise CliConfigError(f"{env_name} must not contain whitespace or control characters")
    if len(value) < _MIN_TOKEN_LENGTH:
        raise CliConfigError(f"{env_name} must be at least {_MIN_TOKEN_LENGTH} characters")
    return value


def load_local_token(
    *,
    env: Mapping[str, str],
    data_dir: Path,
    env_name: str,
    filename: str,
    label: str,
) -> str | None:
    """Read a credential from the environment or `<data dir>/<filename>`."""
    raw = env.get(env_name)
    if raw is not None:
        return _validate_token(raw, env_name=env_name)
    path = data_dir / filename
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        detail = exc.strerror or "I/O error"
        raise CliConfigError(f"cannot read local {label} token file {path}: {detail}") from exc
    token = text.rstrip("\r\n")
    if not token:
        raise CliConfigError(
            f"local {label} token file {path} is empty; delete it or set {env_name}"
        )
    if _WHITESPACE_OR_CONTROL.search(token):
        raise CliConfigError(
            f"local {label} token file {path} must not contain whitespace or control characters"
        )
    if len(token) < _MIN_TOKEN_LENGTH:
        raise CliConfigError(
            f"local {label} token file {path} must be at least {_MIN_TOKEN_LENGTH} characters"
        )
    return token


def resolve_backend_url(
    raw_url: str | None,
    *,
    env: Mapping[str, str],
    api_token: str | None,
) -> str:
    """Validate the backend URL and enforce the loopback-first remote policy."""
    value = raw_url if raw_url is not None else env.get("MNEMORA_URL", DEFAULT_URL)
    text = value.strip()
    if not text or any(char.isspace() or ord(char) < 0x20 for char in text):
        raise CliConfigError("backend URL is invalid")
    try:
        parsed = urllib.parse.urlsplit(text)
        _ = parsed.port
    except ValueError as exc:
        raise CliConfigError("backend URL is invalid") from exc
    if parsed.scheme not in {"http", "https"}:
        raise CliConfigError("backend URL must use http or https")
    if parsed.username is not None or parsed.password is not None:
        raise CliConfigError("backend URL must not include credentials")
    host = (parsed.hostname or "").lower()
    if not host:
        raise CliConfigError("backend URL must include a host")
    if host not in _LOOPBACK_HOSTS:
        if env.get("MNEMORA_ALLOW_REMOTE") != "1":
            raise CliConfigError(
                "remote backend URL is refused; use a loopback URL or set MNEMORA_ALLOW_REMOTE=1"
            )
        if parsed.scheme != "https":
            raise CliConfigError("remote backend URL requires https")
        if api_token is None:
            raise CliConfigError("remote backend URL requires an API token")
    path = parsed.path.rstrip("/")
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def resolve_project(project: str | None, *, env: Mapping[str, str]) -> str:
    """Resolve `--project` from MNEMORA_PROJECT_ID without reimplementing ids."""
    value = project if project is not None else env.get("MNEMORA_PROJECT_ID")
    if value is None or not value.strip():
        raise CliConfigError(
            "--project is required when MNEMORA_PROJECT_ID is not set "
            "(this command does not derive a project id from the working directory)"
        )
    return value


def _extract_detail(raw: bytes, status: int) -> str:
    try:
        payload: object = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return f"HTTP {status}"
    if isinstance(payload, dict):
        detail = cast(dict[str, object], payload).get("detail")
        if isinstance(detail, str) and detail:
            return detail
    return f"HTTP {status}"


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """Never follow redirects; every 3xx must stay an HTTP error."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _RefuseRedirects())


class ApiClient:
    """Small stdlib HTTP client for the Mnemora memory and proposal endpoints."""

    def __init__(
        self,
        *,
        url: str | None,
        env: Mapping[str, str],
        data_dir: Path,
    ) -> None:
        self._env = env
        self._data_dir = data_dir
        self._secrets: list[str] = []
        self._api_token = load_local_token(
            env=env,
            data_dir=data_dir,
            env_name="MNEMORA_API_TOKEN",
            filename=API_TOKEN_FILENAME,
            label="API",
        )
        if self._api_token is not None:
            self._secrets.append(self._api_token)
        self._human_token: str | None = None
        self._human_loaded = False
        self._base_url = resolve_backend_url(url, env=env, api_token=self._api_token)

    def _redact(self, text: str) -> str:
        redacted = text
        for secret in self._secrets:
            redacted = redacted.replace(secret, "[redacted]")
        return redacted

    def _load_human_token(self) -> str | None:
        if not self._human_loaded:
            token = load_local_token(
                env=self._env,
                data_dir=self._data_dir,
                env_name="MNEMORA_HUMAN_TOKEN",
                filename=HUMAN_TOKEN_FILENAME,
                label="human",
            )
            if token is not None:
                self._secrets.append(token)
            self._human_token = token
            self._human_loaded = True
        return self._human_token

    def request(
        self,
        method: str,
        path: str,
        *,
        query: Mapping[str, str | None] | None = None,
        body: Mapping[str, object] | None = None,
        human: bool = False,
    ) -> Any:
        headers = {"Accept": "application/json"}
        if self._api_token is not None:
            headers["Authorization"] = f"Bearer {self._api_token}"
        if human:
            human_token = self._load_human_token()
            if human_token is not None:
                headers["X-Mnemora-Human"] = human_token
        data: bytes | None = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            headers["Content-Type"] = "application/json"
        url = f"{self._base_url}{path}"
        if query:
            pairs = [(key, value) for key, value in query.items() if value is not None]
            if pairs:
                url = f"{url}?{urllib.parse.urlencode(pairs)}"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with _OPENER.open(request, timeout=_DEFAULT_TIMEOUT_SECONDS) as response:
                raw = response.read()
                status = int(response.status)
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            if 300 <= exc.code < 400:
                detail = "backend answered with a redirect; refusing to follow it"
            else:
                detail = self._redact(_extract_detail(raw, exc.code))
            raise CliHttpError(int(exc.code), detail) from exc
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
            reason = self._describe_connection_error(exc)
            raise CliConnectionError(
                f"cannot reach Mnemora backend at {self._base_url}: {reason}. "
                "Run `mnemora doctor` to check the backend and installation."
            ) from exc
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise CliHttpError(status, "invalid JSON response from backend") from exc

    @staticmethod
    def _describe_connection_error(exc: BaseException) -> str:
        if isinstance(exc, urllib.error.URLError):
            reason = exc.reason
            if isinstance(reason, ConnectionRefusedError):
                return "connection refused"
            if isinstance(reason, (TimeoutError, socket.timeout)):
                return "timed out"
            if isinstance(reason, OSError):
                return reason.strerror or str(reason)
            return str(reason)
        if isinstance(exc, (TimeoutError, socket.timeout)):
            return "timed out"
        if isinstance(exc, OSError):
            return exc.strerror or str(exc)
        return type(exc).__name__


__all__ = [
    "DEFAULT_URL",
    "ApiClient",
    "CliConfigError",
    "CliConnectionError",
    "CliHttpError",
    "load_local_token",
    "resolve_backend_url",
    "resolve_project",
    "sanitize_terminal_stream_text",
    "sanitize_terminal_text",
]
