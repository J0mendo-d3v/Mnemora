"""Host and Origin validation for the loopback-first HTTP API (S3, A2)."""

from __future__ import annotations

from collections.abc import Sequence
from urllib.parse import urlsplit

from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

INVALID_HOST_DETAIL = "invalid host header"
ORIGIN_NOT_ALLOWED_DETAIL = "origin not allowed"
_MUTATION_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_ALLOWED_ORIGIN_SCHEMES = frozenset({"http", "https"})


def _header_values(scope: Scope, name: bytes) -> list[str]:
    values: list[str] = []
    for raw_name, raw_value in scope.get("headers", ()):
        if raw_name.lower() == name:
            values.append(raw_value.decode("latin-1").strip())
    return values


def _normalize_allowed_host(value: str) -> str:
    host = value.strip().lower()
    if host.startswith("[") and host.endswith("]"):
        return host[1:-1]
    return host


def _parse_host_header(value: str) -> str | None:
    host = value.strip().lower()
    if not host or any(character in host for character in "@/?#"):
        return None
    if host.startswith("["):
        end = host.find("]")
        if end <= 1:
            return None
        rest = host[end + 1 :]
        if rest:
            if not rest.startswith(":"):
                return None
            port = rest[1:]
            if not port.isdigit() or not 1 <= int(port) <= 65535:
                return None
        return host[1:end]
    if host.count(":") > 1:
        return None
    if ":" in host:
        name, _, port = host.partition(":")
        if not name or not port.isdigit() or not 1 <= int(port) <= 65535:
            return None
        return name
    return host


def _origin_is_allowed(value: str, allowed_hosts: frozenset[str]) -> bool:
    origin = value.strip()
    if not origin or origin.lower() == "null" or "," in origin:
        return False
    try:
        parsed = urlsplit(origin)
    except ValueError:
        return False
    if parsed.scheme.lower() not in _ALLOWED_ORIGIN_SCHEMES:
        return False
    if not parsed.netloc or parsed.username is not None or parsed.password is not None:
        return False
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        return False
    hostname = parsed.hostname
    if hostname is None:
        return False
    try:
        port = parsed.port
    except ValueError:
        return False
    if port is not None and not 1 <= port <= 65535:
        return False
    return hostname.lower() in allowed_hosts


async def _reject(scope: Scope, receive: Receive, send: Send, status: int, detail: str) -> None:
    response = JSONResponse(status_code=status, content={"detail": detail})
    await response(scope, receive, send)


class HostOriginMiddleware:
    """Reject foreign Host headers and foreign Origin on mutating methods."""

    def __init__(self, app: ASGIApp, *, allowed_hosts: Sequence[str]) -> None:
        self.app = app
        normalized = {_normalize_allowed_host(item) for item in allowed_hosts}
        normalized.discard("")
        self.allowed_hosts = frozenset(normalized)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        host_values = _header_values(scope, b"host")
        if len(host_values) != 1:
            await _reject(scope, receive, send, 400, INVALID_HOST_DETAIL)
            return
        host = _parse_host_header(host_values[0])
        if host is None or host not in self.allowed_hosts:
            await _reject(scope, receive, send, 400, INVALID_HOST_DETAIL)
            return

        method = scope.get("method")
        if isinstance(method, str) and method.upper() in _MUTATION_METHODS:
            origin_values = _header_values(scope, b"origin")
            if origin_values and not all(
                _origin_is_allowed(origin, self.allowed_hosts) for origin in origin_values
            ):
                await _reject(scope, receive, send, 403, ORIGIN_NOT_ALLOWED_DETAIL)
                return

        await self.app(scope, receive, send)
