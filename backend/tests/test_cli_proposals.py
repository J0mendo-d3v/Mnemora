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
from mnemora.proposals.models import MAX_APPLY_SUMMARY_CHARS, SHORT_OPERATIONS_DIGEST_CHARS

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
        do_PUT = _handle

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


def _run(argv: list[str], *, data_dir: Path, stdin_text: str = "") -> tuple[int, str, str]:
    out, err = _streams()
    code = cli.main(
        argv,
        stdout=out,
        stderr=err,
        stdin=io.StringIO(stdin_text),
        data_dir=data_dir,
    )
    return code, out.getvalue(), err.getvalue()


class _RecordingStdout(io.StringIO):
    """Capture writes together with the number of requests already sent."""

    def __init__(self, recorder: Recorder) -> None:
        super().__init__()
        self._recorder = recorder
        self.writes: list[tuple[int, str]] = []

    def write(self, text: str) -> int:
        self.writes.append((len(self._recorder.requests), text))
        return super().write(text)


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
        "tier": 3,
        "summary": "review memory changes",
        "operations": [{"op": "create", "content": "Deploy uses WAL mode"}],
        "operations_digest": "a" * 64,
        "base_versions": {},
        "created_at": "2026-01-01T00:00:00+00:00",
        "decided_at": None,
        "decided_by": None,
    }


def test_proposals_apply_shows_short_digest_and_one_line_summary_and_sends_the_digest(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    digest = "a" * 64
    proposal = _proposal()
    proposal["operations_digest"] = digest
    decision = {
        "proposal": {**proposal, "status": "APPLIED"},
        "changed_memory_ids": ["mem-1"],
        "stale_memory_id": None,
    }
    recorder.enqueue(200, proposal)
    recorder.enqueue(200, decision)

    code, out, err = _run(
        ["proposals", "apply", "prop-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert err == ""
    assert "digest: aaaaaaaaaaaa" in out
    assert "1 operation: create · review memory changes" in out
    body = recorder.requests[1].json_body()
    assert body["operations_digest"] == digest
    _assert_no_secrets(out + err)


def test_proposals_apply_prints_digest_and_summary_before_sending_the_apply(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    digest = "e" * 64
    proposal = _proposal()
    proposal["operations_digest"] = digest
    decision = {
        "proposal": {**proposal, "status": "APPLIED"},
        "changed_memory_ids": ["mem-1"],
        "stale_memory_id": None,
    }
    recorder.enqueue(200, proposal)
    recorder.enqueue(200, decision)
    out = _RecordingStdout(recorder)
    err = io.StringIO()

    code = cli.main(
        ["proposals", "apply", "prop-1", "--url", url],
        stdout=out,
        stderr=err,
        stdin=io.StringIO(""),
        data_dir=data_dir,
    )

    assert code == 0, err.getvalue()
    shown_writes = [
        count
        for count, text in out.writes
        if text.strip() and ("digest:" in text or "1 operation:" in text)
    ]
    assert shown_writes == [1, 1]
    assert len(recorder.requests) == 2
    assert recorder.requests[1].method == "POST"
    _assert_no_secrets(out.getvalue() + err.getvalue())


def test_proposals_apply_one_line_summary_lists_every_operation_name(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    proposal = _proposal()
    proposal["operations"] = [
        {"op": "supersede", "content": "use postgresql", "reason": "migration"},
        {"op": "create", "content": "never use mongodb"},
        {"op": "promote", "memory_id": "mem-9", "version_id": "v1", "reason": "ok"},
    ]
    proposal["operations_digest"] = "c" * 64
    recorder.enqueue(200, proposal)
    recorder.enqueue(
        200,
        {
            "proposal": {**proposal, "status": "APPLIED"},
            "changed_memory_ids": ["mem-9"],
            "stale_memory_id": None,
        },
    )

    code, out, err = _run(
        ["proposals", "apply", "prop-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert "digest: cccccccccccc" in out
    assert "3 operations: supersede, create, promote · review memory changes" in out
    assert out.count("review memory changes") == 1
    _assert_no_secrets(out + err)


def test_proposals_apply_digest_conflict_exits_1_with_detail(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    proposal = _proposal()
    proposal["operations_digest"] = "b" * 64
    recorder.enqueue(200, proposal)
    recorder.enqueue(409, {"detail": "proposal changed since the digest was shown"})

    code, out, err = _run(
        ["proposals", "apply", "prop-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 1
    assert "digest: bbbbbbbbbbbb" in out
    assert "1 operation: create · review memory changes" in out
    assert "proposal changed since the digest was shown" in err
    assert "bbbbbbbbbbbb" in err
    assert [request.method for request in recorder.requests] == ["GET", "POST"]
    _assert_no_secrets(out + err)


def test_proposals_apply_json_conflict_reports_the_shown_digest(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    proposal = _proposal()
    proposal["operations_digest"] = "f" * 64
    recorder.enqueue(200, proposal)
    recorder.enqueue(409, {"detail": "proposal changed since the digest was shown"})

    code, out, err = _run(
        ["proposals", "apply", "prop-1", "--json", "--url", url],
        data_dir=data_dir,
    )

    assert code == 1
    assert out == ""
    assert "proposal changed since the digest was shown" in err
    assert "ffffffffffff" in err
    assert [request.method for request in recorder.requests] == ["GET", "POST"]
    _assert_no_secrets(out + err)


def test_proposals_apply_output_stays_within_the_declared_budget(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    """S8: the digest line and the one-line summary stay within the declared budget."""
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    proposal = _proposal()
    proposal["operations_digest"] = "d" * 64
    proposal["summary"] = "S" * 4000
    recorder.enqueue(200, proposal)
    recorder.enqueue(
        200,
        {
            "proposal": {**proposal, "status": "APPLIED"},
            "changed_memory_ids": [],
            "stale_memory_id": None,
        },
    )

    code, out, err = _run(
        ["proposals", "apply", "prop-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    lines = out.splitlines()
    digest_line = next(line for line in lines if line.startswith("digest: "))
    assert digest_line == f"digest: {'d' * SHORT_OPERATIONS_DIGEST_CHARS}"
    assert len(digest_line) <= len("digest: ") + SHORT_OPERATIONS_DIGEST_CHARS
    summary_line = next(line for line in lines if line.startswith("1 operation: "))
    prefix = "1 operation: create · "
    assert summary_line.startswith(prefix)
    assert len(summary_line) - len(prefix) <= MAX_APPLY_SUMMARY_CHARS
    assert len(lines) == 3
    _assert_no_secrets(out + err)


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
    assert body["operations_digest"] == "a" * 64
    assert json.loads(out) == {
        **decision,
        "digest": "aaaaaaaaaaaa",
        "summary": "1 operation: create · review memory changes",
    }
    _assert_no_secrets(out + err)


def test_proposals_apply_without_digest_prints_unavailable_and_omits_the_field(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    proposal = _proposal()
    proposal.pop("operations_digest")
    decision = {
        "proposal": {**proposal, "status": "APPLIED"},
        "changed_memory_ids": ["mem-1"],
        "stale_memory_id": None,
    }
    recorder.enqueue(200, proposal)
    recorder.enqueue(200, decision)

    code, out, err = _run(
        ["proposals", "apply", "prop-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert err == ""
    assert "digest: unavailable" in out
    assert "1 operation: create · review memory changes" in out
    assert "operations_digest" not in recorder.requests[1].json_body()
    _assert_no_secrets(out + err)


def test_proposals_apply_json_without_digest_reports_unavailable(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    proposal = _proposal()
    proposal.pop("operations_digest")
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
    assert json.loads(out) == {
        **decision,
        "digest": "unavailable",
        "summary": "1 operation: create · review memory changes",
    }
    assert "operations_digest" not in recorder.requests[1].json_body()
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
    assert "digest: aaaaaaaaaaaa" in out
    assert "1 operation: create · review memory changes" in out
    assert detail in err
    if status == 409:
        assert "aaaaaaaaaaaa" in err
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


def _digest_response() -> dict[str, Any]:
    return {
        "tenant_id": "default",
        "project_id": "proj-1",
        "generated_at": "2026-01-02T00:00:00+00:00",
        "limit": 20,
        "entries": [
            {
                "proposal_id": "prop-auto",
                "summary": "reinforce cache fact",
                "operations": [
                    {
                        "op": "reinforce",
                        "memory_id": "mem-1",
                        "version_id": "v1",
                        "reason": "more evidence",
                        "excerpt": "supporting quote",
                    }
                ],
                "evidence_trust": ["USER", "AGENT"],
                "applied_at": "2026-01-01T00:00:00+00:00",
                "window_end": "2026-01-02T00:00:00+00:00",
                "undo_available": True,
            }
        ],
    }


def _tier2_config_response(
    *, enabled: bool = False, veto_window_seconds: int = 86400
) -> dict[str, Any]:
    return {
        "tenant_id": "default",
        "project_id": "proj-1",
        "enabled": enabled,
        "veto_window_seconds": veto_window_seconds,
        "updated_at": "2026-01-01T00:00:00+00:00" if enabled else None,
        "updated_by": "mnemora-cli" if enabled else None,
    }


def test_proposals_digest_queries_project_and_limit_without_human_header(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    recorder.enqueue(200, _digest_response())

    code, out, err = _run(
        [
            "proposals",
            "digest",
            "--project",
            "proj-1",
            "--limit",
            "5",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert err == ""
    request = recorder.requests[0]
    assert request.method == "GET"
    assert request.path == "/v1/memory/proposals/digest"
    assert request.query == {"project_id": ["proj-1"], "limit": ["5"]}
    assert request.headers["authorization"] == f"Bearer {API_TOKEN}"
    assert "x-mnemora-human" not in request.headers
    assert "prop-auto" in out
    assert "tier=2" in out
    assert "trust: USER, AGENT" in out
    assert "undo_available=true" in out
    assert "excerpt: supporting quote" in out
    _assert_no_secrets(out + err)


def test_proposals_digest_json_output_and_empty_digest(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    digest = _digest_response()
    recorder.enqueue(200, digest)

    code, out, err = _run(
        [
            "proposals",
            "digest",
            "--project",
            "proj-1",
            "--json",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )
    assert code == 0, err
    assert json.loads(out) == digest
    assert "limit" not in recorder.requests[0].query

    recorder.enqueue(200, {**digest, "entries": []})
    code, out, err = _run(
        ["proposals", "digest", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )
    assert code == 0, err
    assert "no auto-applied proposals found" in out


def test_proposals_digest_sanitizes_summary_operations_and_trust(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    digest = _digest_response()
    digest["entries"][0]["summary"] = (
        "digest win\r\nline safe\rEVIL \x1b[31mred\x1b[0m sk-abcdefghijklmnopqrstuvwx"
    )
    digest["entries"][0]["operations"] = [
        {
            "op": "reinforce",
            "excerpt": "quote\r\nnext\rEVIL \x1b[31mred\x1b[0m sk-abcdefghijklmnopqrstuvwx",
        }
    ]
    recorder.enqueue(200, digest)

    code, out, err = _run(
        ["proposals", "digest", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert err == ""
    assert "digest win line safe?EVIL red [REDACTED]" in out
    assert "excerpt: quote next?EVIL red [REDACTED]" in out
    assert "\r" not in out
    assert "\x1b" not in out
    assert "sk-abcdefghijklmnopqrstuvwx" not in out
    _assert_no_secrets(out + err)


def test_proposals_digest_http_error_exits_1_with_detail(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    recorder.enqueue(422, {"detail": "limit must be between 1 and 100"})

    code, out, err = _run(
        ["proposals", "digest", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 1
    assert out == ""
    assert "limit must be between 1 and 100" in err
    _assert_no_secrets(out + err)


def test_proposals_undo_cancels_when_confirmation_does_not_match(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)

    code, out, err = _run(
        [
            "proposals",
            "undo",
            "prop-1",
            "--reason",
            "restore previous",
            "--url",
            url,
        ],
        data_dir=data_dir,
        stdin_text="wrong\n",
    )

    assert code == 1
    assert out == ""
    assert "proposal id" in err
    assert recorder.requests == []
    _assert_no_secrets(out + err)


def test_proposals_undo_requires_proposal_id_and_reason(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)

    code, out, err = _run(
        ["proposals", "undo", "prop-1", "--url", url],
        data_dir=data_dir,
    )
    assert code == 1
    assert out == ""
    assert "--reason" in err

    code, out, err = _run(
        ["proposals", "undo", "--reason", "restore", "--url", url],
        data_dir=data_dir,
    )
    assert code == 1
    assert out == ""
    assert "proposal id" in err
    assert recorder.requests == []


def test_proposals_undo_typed_confirmation_fetches_project_and_sends_human_undo(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    proposal = _proposal()
    decision = {
        "proposal": {**proposal, "status": "REVERTED"},
        "changed_memory_ids": ["mem-1"],
        "stale_memory_id": None,
    }
    recorder.enqueue(200, proposal)
    recorder.enqueue(200, decision)

    code, out, err = _run(
        [
            "proposals",
            "undo",
            "prop-1",
            "--reason",
            "restore previous",
            "--url",
            url,
        ],
        data_dir=data_dir,
        stdin_text="prop-1\n",
    )

    assert code == 0, err
    assert "prop-1" in err
    assert len(recorder.requests) == 2
    fetch_request, undo_request = recorder.requests
    assert fetch_request.method == "GET"
    assert fetch_request.path == "/v1/memory/proposals/prop-1"
    assert "x-mnemora-human" not in fetch_request.headers
    assert undo_request.method == "POST"
    assert undo_request.path == "/v1/memory/proposals/prop-1/undo"
    assert undo_request.query == {"project_id": ["proj-1"]}
    assert undo_request.headers["authorization"] == f"Bearer {API_TOKEN}"
    assert undo_request.headers["x-mnemora-human"] == HUMAN_TOKEN
    body = undo_request.json_body()
    assert body["actor"]
    assert body["reason"] == "restore previous"
    assert body["idempotency_key"]
    assert "prop-1: REVERTED" in out
    _assert_no_secrets(out + err)


def test_proposals_undo_yes_skips_confirmation_and_emits_json(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    proposal = _proposal()
    decision = {
        "proposal": {**proposal, "status": "REVERTED"},
        "changed_memory_ids": ["mem-1"],
        "stale_memory_id": None,
    }
    recorder.enqueue(200, proposal)
    recorder.enqueue(200, decision)

    code, out, err = _run(
        [
            "proposals",
            "undo",
            "prop-1",
            "--reason",
            "restore previous",
            "--yes",
            "--json",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert err == ""
    assert json.loads(out) == decision
    assert recorder.requests[1].headers["x-mnemora-human"] == HUMAN_TOKEN
    _assert_no_secrets(out + err)


def test_proposals_undo_without_human_credential_omits_header(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    proposal = _proposal()
    decision = {
        "proposal": {**proposal, "status": "REVERTED"},
        "changed_memory_ids": [],
        "stale_memory_id": None,
    }
    recorder.enqueue(200, proposal)
    recorder.enqueue(200, decision)

    code, _out, err = _run(
        [
            "proposals",
            "undo",
            "prop-1",
            "--reason",
            "restore previous",
            "--yes",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 0, err
    undo_request = recorder.requests[1]
    assert "x-mnemora-human" not in undo_request.headers


def test_proposals_undo_http_error_exits_1_with_detail(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    recorder.enqueue(200, _proposal())
    recorder.enqueue(409, {"detail": "veto window has expired"})

    code, out, err = _run(
        [
            "proposals",
            "undo",
            "prop-1",
            "--reason",
            "restore previous",
            "--yes",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 1
    assert out == ""
    assert "veto window has expired" in err
    _assert_no_secrets(out + err)


def test_proposals_tier2_config_show_requests_config_without_human_header(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    config = _tier2_config_response(enabled=True, veto_window_seconds=3600)
    recorder.enqueue(200, config)

    code, out, err = _run(
        [
            "proposals",
            "tier2-config",
            "show",
            "--project",
            "proj-1",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert err == ""
    request = recorder.requests[0]
    assert request.method == "GET"
    assert request.path == "/v1/memory/proposals/config"
    assert request.query == {"project_id": ["proj-1"]}
    assert request.headers["authorization"] == f"Bearer {API_TOKEN}"
    assert "x-mnemora-human" not in request.headers
    assert "tier 2 auto-apply: enabled" in out
    assert "veto window: 3600 seconds" in out
    assert "updated by: mnemora-cli" in out
    _assert_no_secrets(out + err)

    recorder.enqueue(200, config)
    code, out, err = _run(
        [
            "proposals",
            "tier2-config",
            "show",
            "--project",
            "proj-1",
            "--json",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )
    assert code == 0, err
    assert json.loads(out) == config


def test_proposals_tier2_config_set_cancels_when_confirmation_does_not_match(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)

    code, out, err = _run(
        [
            "proposals",
            "tier2-config",
            "set",
            "--project",
            "proj-1",
            "--enabled",
            "--window-seconds",
            "3600",
            "--url",
            url,
        ],
        data_dir=data_dir,
        stdin_text="wrong-project\n",
    )

    assert code == 1
    assert out == ""
    assert "project id" in err
    assert recorder.requests == []
    _assert_no_secrets(out + err)


def test_proposals_tier2_config_set_confirmation_sends_human_put(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    config = _tier2_config_response(enabled=False, veto_window_seconds=120)
    recorder.enqueue(200, config)

    code, out, err = _run(
        [
            "proposals",
            "tier2-config",
            "set",
            "--project",
            "proj-1",
            "--disabled",
            "--window-seconds",
            "120",
            "--url",
            url,
        ],
        data_dir=data_dir,
        stdin_text="proj-1\n",
    )

    assert code == 0, err
    assert "proj-1" in err
    assert len(recorder.requests) == 1
    request = recorder.requests[0]
    assert request.method == "PUT"
    assert request.path == "/v1/memory/proposals/config"
    assert request.query == {"project_id": ["proj-1"]}
    assert request.headers["authorization"] == f"Bearer {API_TOKEN}"
    assert request.headers["x-mnemora-human"] == HUMAN_TOKEN
    body = request.json_body()
    assert body == {
        "enabled": False,
        "veto_window_seconds": 120,
        "actor": "mnemora-cli",
    }
    assert "tier 2 auto-apply: disabled" in out
    assert "veto window: 120 seconds" in out
    _assert_no_secrets(out + err)


def test_proposals_tier2_config_set_yes_uses_default_window_when_no_config_and_json(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    default_config = _tier2_config_response(enabled=False, veto_window_seconds=86400)
    saved_config = _tier2_config_response(enabled=True, veto_window_seconds=86400)
    recorder.enqueue(200, default_config)
    recorder.enqueue(200, saved_config)

    code, out, err = _run(
        [
            "proposals",
            "tier2-config",
            "set",
            "--project",
            "proj-1",
            "--enabled",
            "--yes",
            "--json",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert err == ""
    assert len(recorder.requests) == 2
    get_request, put_request = recorder.requests
    assert get_request.method == "GET"
    assert get_request.path == "/v1/memory/proposals/config"
    assert get_request.query == {"project_id": ["proj-1"]}
    assert "x-mnemora-human" not in get_request.headers
    assert put_request.method == "PUT"
    assert put_request.json_body() == {
        "enabled": True,
        "veto_window_seconds": 86400,
        "actor": "mnemora-cli",
    }
    assert json.loads(out) == saved_config
    _assert_no_secrets(out + err)


@pytest.mark.parametrize(("flag", "enabled"), [("--enabled", True), ("--disabled", False)])
def test_proposals_tier2_config_set_preserves_saved_window_when_omitted(
    server: tuple[Recorder, str], tmp_path: Path, flag: str, enabled: bool
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    saved_config = _tier2_config_response(enabled=True, veto_window_seconds=3600)
    updated_config = _tier2_config_response(enabled=enabled, veto_window_seconds=3600)
    recorder.enqueue(200, saved_config)
    recorder.enqueue(200, updated_config)

    code, out, err = _run(
        [
            "proposals",
            "tier2-config",
            "set",
            "--project",
            "proj-1",
            flag,
            "--url",
            url,
        ],
        data_dir=data_dir,
        stdin_text="proj-1\n",
    )

    assert code == 0, err
    assert "veto window 3600s" in err
    assert len(recorder.requests) == 2
    get_request, put_request = recorder.requests
    assert get_request.method == "GET"
    assert get_request.path == "/v1/memory/proposals/config"
    assert get_request.query == {"project_id": ["proj-1"]}
    assert "x-mnemora-human" not in get_request.headers
    assert put_request.method == "PUT"
    assert put_request.path == "/v1/memory/proposals/config"
    assert put_request.query == {"project_id": ["proj-1"]}
    assert put_request.headers["x-mnemora-human"] == HUMAN_TOKEN
    assert put_request.json_body() == {
        "enabled": enabled,
        "veto_window_seconds": 3600,
        "actor": "mnemora-cli",
    }
    assert "tier 2 auto-apply:" in out
    assert "veto window: 3600 seconds" in out
    _assert_no_secrets(out + err)


def test_proposals_tier2_config_set_cancel_after_reading_saved_window_makes_no_put(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    saved_config = _tier2_config_response(enabled=True, veto_window_seconds=3600)
    recorder.enqueue(200, saved_config)

    code, out, err = _run(
        [
            "proposals",
            "tier2-config",
            "set",
            "--project",
            "proj-1",
            "--disabled",
            "--url",
            url,
        ],
        data_dir=data_dir,
        stdin_text="wrong-project\n",
    )

    assert code == 1
    assert out == ""
    assert "veto window 3600s" in err
    assert "cancelled" in err
    assert [request.method for request in recorder.requests] == ["GET"]
    _assert_no_secrets(out + err)


def test_proposals_tier2_config_set_refuses_to_mutate_when_config_get_fails(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    recorder.enqueue(500, {"detail": "config unavailable"})

    code, out, err = _run(
        [
            "proposals",
            "tier2-config",
            "set",
            "--project",
            "proj-1",
            "--enabled",
            "--yes",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 1
    assert out == ""
    assert "config unavailable" in err
    assert [request.method for request in recorder.requests] == ["GET"]
    _assert_no_secrets(out + err)


def test_proposals_tier2_config_set_without_human_credential_omits_header(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    recorder.enqueue(200, _tier2_config_response(enabled=True, veto_window_seconds=60))

    code, _out, err = _run(
        [
            "proposals",
            "tier2-config",
            "set",
            "--project",
            "proj-1",
            "--enabled",
            "--window-seconds",
            "60",
            "--yes",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 0, err
    request = recorder.requests[0]
    assert "x-mnemora-human" not in request.headers


def test_proposals_tier2_config_set_validates_flags_and_window(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)

    cases = [
        (
            [
                "proposals",
                "tier2-config",
                "set",
                "--project",
                "proj-1",
                "--url",
                url,
            ],
            "--enabled",
        ),
        (
            [
                "proposals",
                "tier2-config",
                "set",
                "--project",
                "proj-1",
                "--enabled",
                "--window-seconds",
                "abc",
                "--url",
                url,
            ],
            "--window-seconds",
        ),
        (
            [
                "proposals",
                "tier2-config",
                "set",
                "--project",
                "proj-1",
                "--enabled",
                "--window-seconds",
                "59",
                "--url",
                url,
            ],
            "between 60 and 2592000",
        ),
        (
            [
                "proposals",
                "tier2-config",
                "set",
                "--project",
                "proj-1",
                "--enabled",
                "--window-seconds",
                "2592001",
                "--url",
                url,
            ],
            "between 60 and 2592000",
        ),
    ]
    for argv, expected in cases:
        code, out, err = _run(argv, data_dir=data_dir)
        assert code == 1, argv
        assert out == ""
        assert expected in err
    assert recorder.requests == []
    _assert_no_secrets(err)


def test_proposals_tier2_config_set_rejects_unknown_reason_option(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    argv = ["proposals", "tier2-config", "set", "--project", "proj-1", "--enabled", "--yes"]
    argv += ["--reason", "turn on", "--url", url]

    code, out, err = _run(argv, data_dir=data_dir)

    assert code == 2
    assert out == ""
    assert "--reason" in err
    assert recorder.requests == []
    _assert_no_secrets(out + err)


def test_proposals_list_and_show_render_tier_statuses_and_evidence_trust(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    auto = _proposal("prop-auto")
    auto.update(
        {
            "status": "AUTO_APPLIED",
            "tier": 2,
            "evidence_trust": ["AGENT", "USER"],
        }
    )
    vetoed = _proposal("prop-veto")
    vetoed.update(
        {
            "status": "VETOED",
            "tier": 3,
            "summary": "veto " + "\x1b" + "[31m" + "red" + "\x1b" + "[0m",
        }
    )
    recorder.enqueue(200, {"proposals": [auto, vetoed]})

    code, out, err = _run(
        ["proposals", "list", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert err == ""
    assert "prop-auto  AUTO_APPLIED  agent  review memory changes  tier=2" in out
    assert "evidence_trust: AGENT, USER" in out
    assert "prop-veto  VETOED  agent  veto red  tier=3" in out
    assert "\x1b" not in out

    reverted = _proposal("prop-reverted")
    reverted.update(
        {
            "status": "REVERTED",
            "tier": 2,
            "evidence_trust": ["USER"],
        }
    )
    recorder.enqueue(200, reverted)
    code, out, err = _run(
        ["proposals", "show", "prop-reverted", "--url", url],
        data_dir=data_dir,
    )
    assert code == 0, err
    assert "prop-reverted [REVERTED] agent  tier=2" in out
    assert "evidence_trust: USER" in out
    _assert_no_secrets(out + err)


def test_proposals_help_lists_digest_undo_and_tier2_config(
    tmp_path: Path,
) -> None:
    for argv, expected in (
        (["proposals", "--help"], ("digest", "undo", "tier2-config")),
        (
            ["proposals", "tier2-config", "set", "--help"],
            ("--enabled", "--disabled", "--window-seconds", "--yes"),
        ),
        (["proposals", "undo", "--help"], ("--reason", "--yes")),
        (["proposals", "digest", "--help"], ("--limit", "--json", "--project")),
    ):
        out, err = _streams()
        code = cli.main(argv, stdout=out, stderr=err, stdin=io.StringIO(""), data_dir=tmp_path)
        assert code == 0, err.getvalue()
        text = out.getvalue()
        for item in expected:
            assert item in text, (argv, item, text)


def test_proposals_review_help_documents_evidence_excerpts(
    tmp_path: Path,
) -> None:
    for argv in (["proposals", "list", "--help"], ["proposals", "show", "--help"]):
        out, err = _streams()
        code = cli.main(argv, stdout=out, stderr=err, stdin=io.StringIO(""), data_dir=tmp_path)
        assert code == 0, err.getvalue()
        text = out.getvalue()
        assert "excerpt" in text.lower(), (argv, text)
