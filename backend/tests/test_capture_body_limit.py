"""ASGI body-limit tests for the capture journal endpoint (S9; D3)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from capture_api_support import auth_value, event_payload, events_body
from mnemora.api import create_app
from mnemora.capture import MAX_BATCH_BYTES
from mnemora.config.settings import Settings


async def _run_asgi(
    app: Any,
    *,
    headers: list[tuple[bytes, bytes]],
    chunks: list[bytes],
    path: str = "/v1/capture/events",
) -> tuple[int, dict[str, Any], int]:
    """Drive the ASGI app with one chunk per receive call and count consumed bytes."""
    messages: list[dict[str, Any]] = []
    consumed = 0
    index = 0

    async def receive() -> dict[str, Any]:
        nonlocal index, consumed
        if index >= len(chunks):
            return {"type": "http.request", "body": b"", "more_body": False}
        chunk = chunks[index]
        index += 1
        consumed += len(chunk)
        return {"type": "http.request", "body": chunk, "more_body": index < len(chunks)}

    async def send(message: dict[str, Any]) -> None:
        messages.append(message)

    scope: dict[str, Any] = {
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "root_path": "",
        "query_string": b"",
        "headers": [(b"host", b"127.0.0.1"), *headers],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "extensions": {},
        "state": {},
    }
    await app(scope, receive, send)
    status = next(item["status"] for item in messages if item["type"] == "http.response.start")
    body = b"".join(
        item.get("body", b"") for item in messages if item["type"] == "http.response.body"
    )
    return status, json.loads(body), consumed


def test_content_length_over_limit_returns_413_without_running_handler(
    tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_batch(*args: object, **kwargs: object) -> object:
        del args, kwargs
        raise AssertionError("capture handler was invoked")

    monkeypatch.setattr("mnemora.api.routers.capture._batch_from_request", fail_batch)
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.post(
            "/v1/capture/events",
            content=b"x" * (MAX_BATCH_BYTES + 1),
            headers={"Content-Type": "application/json"},
        )

    assert response.status_code == 413, response.text
    assert response.json() == {"detail": "request body too large"}


async def test_content_length_over_limit_is_rejected_before_reading_body(
    tmp_path: Any,
) -> None:
    settings = Settings(database_path=tmp_path / "early.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    status, body, consumed = await _run_asgi(
        app,
        headers=[
            (b"content-type", b"application/json"),
            (b"content-length", str(MAX_BATCH_BYTES + 1).encode("ascii")),
        ],
        chunks=[b"x" * 1024],
    )

    assert status == 413, body
    assert body == {"detail": "request body too large"}
    assert consumed == 0


async def test_chunked_body_over_limit_is_aborted_with_bounded_consumption(
    tmp_path: Any,
) -> None:
    settings = Settings(
        database_path=tmp_path / "chunked.db",
        sqlite_busy_timeout_ms=1000,
        api_token=auth_value(),
    )
    app = create_app(settings)
    chunk = b"a" * (1024 * 1024)
    status, body, consumed = await _run_asgi(
        app,
        headers=[(b"content-type", b"application/json")],
        chunks=[chunk, chunk, chunk],
    )

    assert status == 413, body
    assert body == {"detail": "request body too large"}
    assert consumed <= MAX_BATCH_BYTES + len(chunk)


def test_unauthenticated_oversized_body_returns_413_instead_of_401(tmp_path: Any) -> None:
    settings = Settings(
        database_path=tmp_path / "auth-limit.db",
        sqlite_busy_timeout_ms=1000,
        api_token=auth_value(),
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        oversized = client.post(
            "/v1/capture/events",
            content=b"x" * (MAX_BATCH_BYTES + 1),
            headers={"Content-Type": "application/json"},
        )
        small = client.post(
            "/v1/capture/events",
            json=events_body(event_payload(seq=0)),
        )

    assert oversized.status_code == 413, oversized.text
    assert oversized.json() == {"detail": "request body too large"}
    assert small.status_code == 401, small.text
    assert small.json() == {"detail": "authentication required"}


async def test_absent_or_lying_content_length_still_rejects_oversized_body(
    tmp_path: Any,
) -> None:
    settings = Settings(database_path=tmp_path / "lying.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    chunk = b"b" * (MAX_BATCH_BYTES + 1)
    absent_status, absent_body, absent_consumed = await _run_asgi(
        app,
        headers=[(b"content-type", b"application/json")],
        chunks=[chunk],
    )
    lying_status, lying_body, lying_consumed = await _run_asgi(
        app,
        headers=[
            (b"content-type", b"application/json"),
            (b"content-length", b"8"),
        ],
        chunks=[chunk],
    )

    assert absent_status == 413, absent_body
    assert absent_body == {"detail": "request body too large"}
    assert absent_consumed <= MAX_BATCH_BYTES + len(chunk)
    assert lying_status == 413, lying_body
    assert lying_body == {"detail": "request body too large"}
    assert lying_consumed <= MAX_BATCH_BYTES + len(chunk)


def test_exactly_at_limit_body_is_accepted_and_invalid_json_is_422(tmp_path: Any) -> None:
    settings = Settings(database_path=tmp_path / "limit.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    valid = json.dumps(events_body(event_payload(seq=0))).encode("utf-8")
    at_limit = valid + b" " * (MAX_BATCH_BYTES - len(valid))
    invalid_at_limit = b"{" + b" " * (MAX_BATCH_BYTES - 1)
    assert len(at_limit) == MAX_BATCH_BYTES
    assert len(invalid_at_limit) == MAX_BATCH_BYTES

    with TestClient(app, base_url="http://127.0.0.1") as client:
        accepted = client.post(
            "/v1/capture/events",
            content=at_limit,
            headers={"Content-Type": "application/json"},
        )
        invalid = client.post(
            "/v1/capture/events",
            content=invalid_at_limit,
            headers={"Content-Type": "application/json"},
        )

    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["accepted"] == 1
    assert invalid.status_code == 422, invalid.text


def test_other_routes_are_not_subject_to_capture_body_limit(tmp_path: Any) -> None:
    settings = Settings(database_path=tmp_path / "other.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    oversized = b"x" * (MAX_BATCH_BYTES + 1)

    with TestClient(app, base_url="http://127.0.0.1") as client:
        memory = client.post(
            "/v1/memory/ingest",
            content=oversized,
            headers={"Content-Type": "application/json"},
        )
        unknown = client.post(
            "/v1/capture/unknown",
            content=oversized,
            headers={"Content-Type": "application/json"},
        )

    assert memory.status_code != 413, memory.text
    assert memory.json()["detail"] != "request body too large"
    assert unknown.status_code == 404, unknown.text


async def test_middleware_limits_are_configured_per_route() -> None:
    from mnemora.api.body_limit import BodyLimitMiddleware

    called: list[str] = []

    async def echo(scope: Any, receive: Any, send: Any) -> None:
        del receive
        called.append(str(scope["path"]))
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": b"{}"})

    app = BodyLimitMiddleware(echo, limits={"/limited": 16})
    oversized = b"x" * 32
    limited_status, limited_body, _ = await _run_asgi(
        app,
        path="/limited",
        headers=[(b"content-length", b"32")],
        chunks=[oversized],
    )
    other_status, _, _ = await _run_asgi(
        app,
        path="/other",
        headers=[(b"content-length", b"32")],
        chunks=[oversized],
    )

    assert limited_status == 413, limited_body
    assert limited_body == {"detail": "request body too large"}
    assert other_status == 200
    assert called == ["/other"]
