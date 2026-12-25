"""HTTP-level tests for the `mnemora proposals reuse-rule` CLI command (S5)."""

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


def _run(argv: list[str], *, data_dir: Path) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(argv, stdout=out, stderr=err, stdin=io.StringIO(""), data_dir=data_dir)
    return code, out.getvalue(), err.getvalue()


def _proposal(proposal_id: str = "prop-reuse-1") -> dict[str, Any]:
    return {
        "id": proposal_id,
        "tenant_id": "default",
        "project_id": "proj-1",
        "origin": "agent",
        "status": "PENDING",
        "tier": 3,
        "summary": "Reuse rule for avatars: pkg.avatars.load_avatar in pkg/avatars.py",
        "operations": [
            {
                "op": "create",
                "kind": "convention",
                "content": (
                    "Reuse pkg.avatars.load_avatar in pkg/avatars.py for avatars: "
                    "reuse this loader for user avatars"
                ),
            }
        ],
        "base_versions": {},
        "created_at": "2026-01-01T00:00:00+00:00",
        "decided_at": None,
        "decided_by": None,
    }


def test_proposals_reuse_rule_posts_bounded_body_without_human_header(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    proposal = _proposal()
    recorder.enqueue(201, proposal)

    code, out, err = _run(
        [
            "proposals",
            "reuse-rule",
            "pkg/avatars.py",
            "--project",
            "proj-1",
            "--domain",
            "avatars",
            "--symbol",
            "pkg.avatars.load_avatar",
            "--guidance",
            "reuse this loader for user avatars",
            "--json",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert err == ""
    request = recorder.requests[0]
    assert request.method == "POST"
    assert request.path == "/v1/memory/proposals/reuse-rules"
    assert request.query == {}
    assert request.headers["authorization"] == f"Bearer {API_TOKEN}"
    assert "x-mnemora-human" not in request.headers
    assert request.json_body() == {
        "project_id": "proj-1",
        "domain_label": "avatars",
        "entry_path": "pkg/avatars.py",
        "symbol": "pkg.avatars.load_avatar",
        "guidance": "reuse this loader for user avatars",
        "actor": "mnemora-cli",
    }
    assert json.loads(out) == proposal
    assert API_TOKEN not in out + err
    assert HUMAN_TOKEN not in out + err


def test_proposals_reuse_rule_omits_symbol_and_renders_human_output(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    recorder.enqueue(201, _proposal())

    code, out, err = _run(
        [
            "proposals",
            "reuse-rule",
            "pkg/avatars.py",
            "--project",
            "proj-1",
            "--domain",
            "avatars",
            "--guidance",
            "reuse this loader for user avatars",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 0, err
    body = recorder.requests[0].json_body()
    assert "symbol" not in body
    assert "prop-reuse-1 [PENDING] agent  tier=3" in out
    assert "project: proj-1" in out
    assert "summary: Reuse rule for avatars: pkg.avatars.load_avatar in pkg/avatars.py" in out
    assert "  - create: Reuse pkg.avatars.load_avatar in pkg/avatars.py for avatars" in out


def test_proposals_reuse_rule_requires_entry_domain_and_guidance(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    cases = [
        (["--project", "proj-1", "--domain", "avatars", "--guidance", "g"], "entry path"),
        (["pkg/avatars.py", "--project", "proj-1", "--guidance", "g"], "--domain"),
        (["pkg/avatars.py", "--project", "proj-1", "--domain", "avatars"], "--guidance"),
        (["pkg/avatars.py", "--domain", "avatars", "--guidance", "g"], "--project"),
    ]
    for args, expected in cases:
        code, out, err = _run(["proposals", "reuse-rule", *args], data_dir=data_dir)
        assert code == 1, (args, out, err)
        assert expected in err, (args, err)


def test_proposals_reuse_rule_http_error_exits_1_with_detail(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    recorder.enqueue(422, {"detail": "entry file is not indexed in this project"})

    code, out, err = _run(
        [
            "proposals",
            "reuse-rule",
            "pkg/missing.py",
            "--project",
            "proj-1",
            "--domain",
            "avatars",
            "--guidance",
            "reuse this loader for user avatars",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 1
    assert out == ""
    assert "mnemora: HTTP 422: entry file is not indexed in this project" in err
    assert API_TOKEN not in out + err


def test_proposals_reuse_rule_help_documents_flags(tmp_path: Path) -> None:
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(
        ["proposals", "reuse-rule", "--help"],
        stdout=out,
        stderr=err,
        stdin=io.StringIO(""),
        data_dir=tmp_path,
    )
    assert code == 0, err.getvalue()
    text = out.getvalue()
    for expected in ("--project", "--domain", "--symbol", "--guidance", "--json", "--url"):
        assert expected in text, (expected, text)
    proposals_help = io.StringIO()
    assert (
        cli.main(
            ["proposals", "--help"],
            stdout=proposals_help,
            stderr=io.StringIO(),
            stdin=io.StringIO(""),
            data_dir=tmp_path,
        )
        == 0
    )
    assert "reuse-rule" in proposals_help.getvalue()
