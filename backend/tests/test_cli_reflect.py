"""HTTP-level tests for the `mnemora reflect` CLI command (T16, S10)."""

from __future__ import annotations

import contextlib
import http.server
import io
import json
import threading
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from mnemora import cli

API_TOKEN = "fixture-api-token-1234"
HUMAN_TOKEN = "fixture-human-token-1234"
ENV_KEYS = (
    "MNEMORA_URL",
    "MNEMORA_API_TOKEN",
    "MNEMORA_HUMAN_TOKEN",
    "MNEMORA_PROJECT_ID",
    "MNEMORA_ALLOW_REMOTE",
    "MNEMORA_DATABASE_PATH",
)


@dataclass
class RecordedRequest:
    method: str
    path: str
    query: dict[str, list[str]]
    headers: dict[str, str]
    body: bytes

    def json_body(self) -> Any:
        return json.loads(self.body.decode("utf-8"))


@dataclass
class Recorder:
    requests: list[RecordedRequest] = field(default_factory=list)
    responses: deque[tuple[int, Any]] = field(default_factory=deque)

    def enqueue(self, status: int, payload: Any) -> None:
        self.responses.append((status, payload))


@contextlib.contextmanager
def _recording_server() -> Iterator[tuple[Recorder, str]]:
    recorder = Recorder()

    class Handler(http.server.BaseHTTPRequestHandler):
        def _handle(self) -> None:
            length = int(self.headers.get("Content-Length", "0") or "0")
            body = self.rfile.read(length) if length else b""
            split = urlsplit(self.path)
            recorder.requests.append(
                RecordedRequest(
                    method=self.command,
                    path=split.path,
                    query=parse_qs(split.query, keep_blank_values=True),
                    headers={key.lower(): value for key, value in self.headers.items()},
                    body=body,
                )
            )
            status, payload = recorder.responses.popleft()
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            with contextlib.suppress(OSError):
                self.wfile.write(raw)

        do_POST = _handle

        def log_message(self, format: str, *args: object) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield recorder, f"http://127.0.0.1:{int(server.server_address[1])}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def server() -> Iterator[tuple[Recorder, str]]:
    with _recording_server() as context:
        yield context


def _write_token(data_dir: Path, filename: str, token: str) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / filename).write_text(token + "\n", encoding="utf-8")


def _run(argv: list[str], *, data_dir: Path) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(
        argv,
        stdout=out,
        stderr=err,
        stdin=io.StringIO(""),
        data_dir=data_dir,
    )
    return code, out.getvalue(), err.getvalue()


def _response() -> dict[str, Any]:
    return {
        "tenant_id": "default",
        "project_id": "proj-1",
        "proposals": [
            {
                "id": "prop-reflect",
                "tenant_id": "default",
                "project_id": "proj-1",
                "origin": "reflect",
                "status": "PENDING",
                "tier": 3,
                "summary": "Raise confidence for memory mem-1",
                "operations": [
                    {
                        "op": "reinforce",
                        "memory_id": "mem-1",
                        "version_id": "ver-1",
                        "reason": "two useful outcomes",
                        "confidence": "HIGH",
                    }
                ],
                "base_versions": {"mem-1": "ver-1"},
                "created_at": "2026-01-01T00:00:00+00:00",
                "decided_at": None,
                "decided_by": None,
            }
        ],
    }


def test_reflect_posts_project_scope_without_human_header(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    recorder.enqueue(200, _response())

    code, out, err = _run(
        ["reflect", "--project", "proj-1", "--json", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert err == ""
    request = recorder.requests[0]
    assert request.method == "POST"
    assert request.path == "/v1/memory/proposals/reflect"
    assert request.headers["authorization"] == f"Bearer {API_TOKEN}"
    assert "x-mnemora-human" not in request.headers
    assert request.json_body() == {"project_id": "proj-1"}
    assert json.loads(out) == _response()


def test_reflect_renders_proposals_and_maps_http_errors(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    recorder.enqueue(200, _response())
    recorder.enqueue(422, {"detail": "project_id is required"})

    code, out, err = _run(
        ["reflect", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )
    assert code == 0, err
    assert err == ""
    assert "prop-reflect  PENDING  reflect" in out
    assert "tier=3" in out
    assert "Raise confidence for memory mem-1" in out

    failed, failed_out, failed_err = _run(
        ["reflect", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )
    assert failed == 1
    assert failed_out == ""
    assert "HTTP 422" in failed_err


def test_reflect_requires_project_and_is_in_help(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    code, _out, err = _run(["reflect"], data_dir=data_dir)
    assert code == 1
    assert "--project" in err

    out, help_err = io.StringIO(), io.StringIO()
    help_code = cli.main(["reflect", "--help"], stdout=out, stderr=help_err, data_dir=data_dir)
    assert help_code == 0
    assert "proposal" in out.getvalue().lower()
    assert "never applied automatically" in out.getvalue()
