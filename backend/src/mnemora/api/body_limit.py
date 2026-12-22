"""Pure ASGI request body size limits for configured routes (S9; D3)."""

from __future__ import annotations

from collections.abc import Mapping

from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

BODY_TOO_LARGE_DETAIL = "request body too large"
DEFAULT_MUTATION_BODY_LIMIT = 1024 * 1024
_MUTATION_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _declared_content_length(scope: Scope) -> int | None:
    for name, value in scope.get("headers", ()):
        if name.lower() != b"content-length":
            continue
        try:
            declared = int(value)
        except (TypeError, ValueError):
            return None
        if declared < 0:
            return None
        return declared
    return None


def _replay_receive(chunks: list[bytes]) -> Receive:
    index = 0
    finished = False

    async def receive() -> Message:
        nonlocal index, finished
        if index < len(chunks):
            chunk = chunks[index]
            index += 1
            return {
                "type": "http.request",
                "body": chunk,
                "more_body": index < len(chunks),
            }
        if not finished:
            finished = True
            return {"type": "http.request", "body": b"", "more_body": False}
        return {"type": "http.disconnect"}

    return receive


async def _reject_too_large(scope: Scope, receive: Receive, send: Send) -> None:
    response = JSONResponse(status_code=413, content={"detail": BODY_TOO_LARGE_DETAIL})
    await response(scope, receive, send)


class BodyLimitMiddleware:
    """Enforce mutation body limits before routing or authentication."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        limits: Mapping[str, int] | None = None,
        default_limit: int | None = DEFAULT_MUTATION_BODY_LIMIT,
    ) -> None:
        self.app = app
        self.limits: dict[str, int] = {} if limits is None else dict(limits)
        self.default_limit = default_limit

    def _limit_for(self, scope: Scope) -> int | None:
        if scope.get("type") != "http" or scope.get("method") not in _MUTATION_METHODS:
            return None
        path = scope.get("path")
        if not isinstance(path, str):
            return None
        return self.limits.get(path, self.default_limit)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        limit = self._limit_for(scope)
        if limit is None:
            await self.app(scope, receive, send)
            return
        declared = _declared_content_length(scope)
        if declared is not None and declared > limit:
            await _reject_too_large(scope, receive, send)
            return
        chunks: list[bytes] = []
        total = 0
        while True:
            message = await receive()
            message_type = message.get("type")
            if message_type == "http.disconnect":
                return
            if message_type != "http.request":
                continue
            chunk = bytes(message.get("body", b""))
            total += len(chunk)
            if total > limit:
                await _reject_too_large(scope, receive, send)
                return
            chunks.append(chunk)
            if not message.get("more_body", False):
                break
        await self.app(scope, _replay_receive(chunks), send)
