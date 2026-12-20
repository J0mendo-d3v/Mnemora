"""Edge-case ASGI body-limit tests for the capture journal endpoint (S9; D3)."""

from __future__ import annotations

from typing import Any

from mnemora.api.body_limit import BODY_TOO_LARGE_DETAIL, BodyLimitMiddleware

LIMIT = 16


def _scope(path: str = "/limited") -> dict[str, Any]:
    return {
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "root_path": "",
        "query_string": b"",
        "headers": [],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "extensions": {},
        "state": {},
    }


async def _run_raw(
    app: Any,
    *,
    messages: list[dict[str, Any]],
    headers: list[tuple[bytes, bytes]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Drive an ASGI app with an explicit receive message sequence."""
    pending = list(messages)
    consumed: list[dict[str, Any]] = []
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        message = pending.pop(0)
        consumed.append(message)
        return message

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope = _scope()
    scope["headers"] = headers or []
    await app(scope, receive, send)
    return consumed, sent


def _status(sent: list[dict[str, Any]]) -> int:
    start = next(item for item in sent if item["type"] == "http.response.start")
    return int(start["status"])


def _body(sent: list[dict[str, Any]]) -> bytes:
    return b"".join(item.get("body", b"") for item in sent if item["type"] == "http.response.body")


async def test_body_replay_forwards_same_chunks_and_bytes_to_downstream_app() -> None:
    received_chunks: list[bytes] = []
    called = 0

    async def downstream(scope: Any, receive: Any, send: Any) -> None:
        del scope
        nonlocal called
        called += 1
        while True:
            message = await receive()
            if message["type"] != "http.request":
                break
            received_chunks.append(bytes(message.get("body", b"")))
            if not message.get("more_body", False):
                break
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/octet-stream")],
            }
        )
        await send({"type": "http.response.body", "body": b"".join(received_chunks)})

    app = BodyLimitMiddleware(downstream, limits={"/limited": LIMIT})
    chunks = [b"alpha", b"beta", b"gamma"]
    messages = [
        {"type": "http.request", "body": chunk, "more_body": index < len(chunks) - 1}
        for index, chunk in enumerate(chunks)
    ]

    consumed, sent = await _run_raw(app, messages=messages)

    assert called == 1
    assert len(consumed) == len(chunks)
    assert received_chunks == chunks
    assert _status(sent) == 200
    assert _body(sent) == b"alphabetagamma"


async def test_malformed_or_negative_content_length_falls_back_to_counting_bytes() -> None:
    calls: list[bytes] = []

    async def downstream(scope: Any, receive: Any, send: Any) -> None:
        del scope
        chunks: list[bytes] = []
        while True:
            message = await receive()
            if message["type"] != "http.request":
                break
            chunks.append(bytes(message.get("body", b"")))
            if not message.get("more_body", False):
                break
        body = b"".join(chunks)
        calls.append(body)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": body})

    app = BodyLimitMiddleware(downstream, limits={"/limited": LIMIT})
    small = b"ok"
    oversized = b"x" * (LIMIT + 1)

    for raw_length in (b"not-a-number", b"-1"):
        consumed_small, sent_small = await _run_raw(
            app,
            headers=[(b"content-length", raw_length)],
            messages=[{"type": "http.request", "body": small, "more_body": False}],
        )
        assert _status(sent_small) == 200
        assert _body(sent_small) == small
        assert consumed_small

        consumed_big, sent_big = await _run_raw(
            app,
            headers=[(b"content-length", raw_length)],
            messages=[{"type": "http.request", "body": oversized, "more_body": False}],
        )
        assert _status(sent_big) == 413
        assert _body(sent_big) == ('{"detail":"' + BODY_TOO_LARGE_DETAIL + '"}').encode("utf-8")
        assert consumed_big

    assert calls == [small, small]


async def test_disconnect_mid_body_never_invokes_downstream_app() -> None:
    invocations: list[str] = []

    async def downstream(scope: Any, receive: Any, send: Any) -> None:
        del receive, send
        invocations.append(str(scope["path"]))

    app = BodyLimitMiddleware(downstream, limits={"/limited": LIMIT})
    consumed, sent = await _run_raw(
        app,
        messages=[
            {"type": "http.request", "body": b"partial", "more_body": True},
            {"type": "http.disconnect"},
        ],
    )

    assert len(consumed) == 2
    assert invocations == []
    assert sent == []
