"""HTTP-level tests for the `mnemora proposals` CLI commands (T12, S5)."""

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


def _streams() -> tuple[io.StringIO, io.StringIO]:
    return io.StringIO(), io.StringIO()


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
    default_response: tuple[int, Any] = (200, {})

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
            status, payload = (
                recorder.responses.popleft() if recorder.responses else recorder.default_response
            )
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            with contextlib.suppress(OSError):
                self.wfile.write(raw)

        do_GET = _handle
        do_POST = _handle

        def log_message(self, format: str, *args: object) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = int(server.server_address[1])
    try:
        yield recorder, f"http://127.0.0.1:{port}"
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
    out, err = _streams()
    code = cli.main(
        argv,
        stdout=out,
        stderr=err,
        stdin=io.StringIO(""),
        data_dir=data_dir,
    )
    return code, out.getvalue(), err.getvalue()


def _assert_no_secrets(text: str) -> None:
    assert API_TOKEN not in text
    assert HUMAN_TOKEN not in text


def _proposal(proposal_id: str = "prop-1") -> dict[str, Any]:
    return {
        "id": proposal_id,
        "tenant_id": "default",
        "project_id": "proj-1",
        "origin": "agent",
        "status": "PENDING",
        "summary": "review memory changes",
        "operations": [{"op": "create", "content": "Deploy uses WAL mode"}],
        "base_versions": {},
        "created_at": "2026-01-01T00:00:00+00:00",
        "decided_at": None,
        "decided_by": None,
    }


def test_proposals_list_filters_project_and_status_without_human_header(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    response = {"proposals": [_proposal()]}
    recorder.enqueue(200, response)

    code, out, err = _run(
        [
            "proposals",
            "list",
            "--project",
            "proj-1",
            "--status",
            "PENDING",
            "--json",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert err == ""
    request = recorder.requests[0]
    assert request.method == "GET"
    assert request.path == "/v1/memory/proposals"
    assert request.query == {"project_id": ["proj-1"], "status": ["PENDING"]}
    assert request.headers["authorization"] == f"Bearer {API_TOKEN}"
    assert "x-mnemora-human" not in request.headers
    assert json.loads(out) == response
    _assert_no_secrets(out + err)


def test_proposals_show_requests_one_proposal_without_human_header(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    proposal = _proposal()
    recorder.enqueue(200, proposal)

    code, out, err = _run(
        ["proposals", "show", "prop-1", "--json", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    request = recorder.requests[0]
    assert request.method == "GET"
    assert request.path == "/v1/memory/proposals/prop-1"
    assert request.query == {}
    assert request.headers["authorization"] == f"Bearer {API_TOKEN}"
    assert "x-mnemora-human" not in request.headers
    assert json.loads(out) == proposal
    _assert_no_secrets(out + err)


def test_proposals_apply_fetches_project_then_sends_human_decision(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    proposal = _proposal()
    decision = {
        "proposal": {**proposal, "status": "APPLIED"},
        "changed_memory_ids": ["mem-1"],
        "stale_memory_id": None,
    }
    recorder.enqueue(200, proposal)
    recorder.enqueue(200, decision)

    code, out, err = _run(
        ["proposals", "apply", "prop-1", "--json", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert len(recorder.requests) == 2
    fetch_request, apply_request = recorder.requests
    assert fetch_request.method == "GET"
    assert fetch_request.path == "/v1/memory/proposals/prop-1"
    assert "x-mnemora-human" not in fetch_request.headers
    assert apply_request.method == "POST"
    assert apply_request.path == "/v1/memory/proposals/prop-1/apply"
    assert apply_request.query == {"project_id": ["proj-1"]}
    assert apply_request.headers["authorization"] == f"Bearer {API_TOKEN}"
    assert apply_request.headers["x-mnemora-human"] == HUMAN_TOKEN
    body = apply_request.json_body()
    assert body["actor"]
    assert body["idempotency_key"]
    assert json.loads(out) == decision
    _assert_no_secrets(out + err)


def test_proposals_reject_fetches_project_then_sends_optional_reason(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    proposal = _proposal()
    decision = {
        "proposal": {**proposal, "status": "REJECTED"},
        "changed_memory_ids": [],
        "stale_memory_id": None,
    }
    recorder.enqueue(200, proposal)
    recorder.enqueue(200, decision)

    code, out, err = _run(
        [
            "proposals",
            "reject",
            "prop-1",
            "--reason",
            "not enough evidence",
            "--json",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 0, err
    reject_request = recorder.requests[1]
    assert reject_request.method == "POST"
    assert reject_request.path == "/v1/memory/proposals/prop-1/reject"
    assert reject_request.query == {"project_id": ["proj-1"]}
    assert reject_request.headers["x-mnemora-human"] == HUMAN_TOKEN
    body = reject_request.json_body()
    assert body["reason"] == "not enough evidence"
    assert body["actor"]
    assert body["idempotency_key"]
    assert json.loads(out) == decision
    _assert_no_secrets(out + err)


def test_proposals_reject_without_reason_omits_reason_field(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    proposal = _proposal()
    decision = {
        "proposal": {**proposal, "status": "REJECTED"},
        "changed_memory_ids": [],
        "stale_memory_id": None,
    }
    recorder.enqueue(200, proposal)
    recorder.enqueue(200, decision)

    code, _out, err = _run(
        ["proposals", "reject", "prop-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    body = recorder.requests[1].json_body()
    assert "reason" not in body
    assert recorder.requests[1].headers["x-mnemora-human"] == HUMAN_TOKEN


@pytest.mark.parametrize(
    ("status", "detail"),
    [
        (403, "human action requires the human credential"),
        (404, "proposal not found"),
        (409, "proposal is stale: memory mem-1 changed"),
        (422, "body.actor: String should have at least 1 character"),
    ],
)
def test_proposals_apply_http_errors_exit_1_with_detail_without_secrets(
    server: tuple[Recorder, str],
    tmp_path: Path,
    status: int,
    detail: str,
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    recorder.enqueue(200, _proposal())
    recorder.enqueue(status, {"detail": detail})

    code, out, err = _run(
        ["proposals", "apply", "prop-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 1
    assert out == ""
    assert detail in err
    _assert_no_secrets(out + err)


def test_proposals_apply_fetch_error_shows_detail_and_exits_1(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    recorder.enqueue(404, {"detail": "proposal not found"})

    code, out, err = _run(
        ["proposals", "apply", "missing", "--url", url],
        data_dir=data_dir,
    )

    assert code == 1
    assert out == ""
    assert "proposal not found" in err
    assert len(recorder.requests) == 1


def test_proposals_connection_failure_exits_2_with_doctor_hint(tmp_path: Path) -> None:
    from test_cli_memory import _free_port

    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)

    code, out, err = _run(
        ["proposals", "list", "--project", "proj-1", "--url", f"http://127.0.0.1:{_free_port()}"],
        data_dir=data_dir,
    )

    assert code == 2
    assert out == ""
    assert "mnemora doctor" in err
    _assert_no_secrets(out + err)


def test_proposals_show_renders_sanitized_evidence_excerpts(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    proposal = _proposal()
    proposal["operations"] = [
        {
            "op": "create",
            "content": "fact from evidence",
            "excerpt": (
                "quote win\r\nline safe\rEVIL \x1b[31mred\x1b[0m sk-abcdefghijklmnopqrstuvwx"
            ),
        },
        {"op": "reinforce", "excerpt": None},
    ]
    recorder.enqueue(200, proposal)

    code, out, err = _run(
        ["proposals", "show", "prop-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert err == ""
    assert "prop-1 [PENDING] agent" in out
    assert "excerpt: quote win line safe?EVIL red [REDACTED]" in out
    assert "\r" not in out
    assert "\x1b" not in out
    assert "sk-abcdefghijklmnopqrstuvwx" not in out
    _assert_no_secrets(out + err)


def test_proposals_show_redacts_fake_pem_and_clips_long_excerpts(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    proposal = _proposal()
    proposal["operations"] = [
        {
            "op": "create",
            "content": "fact from evidence",
            "excerpt": (
                "-----BEGIN PRIVATE KEY-----\nMIIBfake\n-----END PRIVATE KEY-----" + "L" * 600
            ),
        }
    ]
    recorder.enqueue(200, proposal)

    code, out, err = _run(
        ["proposals", "show", "prop-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert err == ""
    assert "[REDACTED]" in out
    assert "MIIBfake" not in out
    assert "-----BEGIN" not in out
    assert "…" in out
    _assert_no_secrets(out + err)


def test_proposals_list_renders_sanitized_evidence_excerpts(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    proposal = _proposal("prop-2")
    proposal["operations"] = [
        {
            "op": "create",
            "content": "fact from evidence",
            "excerpt": "list quote\r\nnext line\rEVIL sk-abcdefghijklmnopqrstuvwx",
        }
    ]
    recorder.enqueue(200, {"proposals": [proposal]})

    code, out, err = _run(
        ["proposals", "list", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert err == ""
    assert "prop-2  PENDING  agent  review memory changes" in out
    assert "excerpt: list quote next line?EVIL [REDACTED]" in out
    assert "\r" not in out
    assert "sk-abcdefghijklmnopqrstuvwx" not in out
    _assert_no_secrets(out + err)
