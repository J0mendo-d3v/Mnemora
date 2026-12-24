"""HTTP-level tests for the `mnemora memory` CLI commands (T12, S5)."""

from __future__ import annotations

import contextlib
import http.server
import io
import json
import socket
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
OTHER_TOKEN = "fixture-other-token-1234"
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
            if status in {301, 302, 303, 307, 308}:
                self.send_header("Location", str(payload))
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            with contextlib.suppress(OSError):
                self.wfile.write(raw)

        do_GET = _handle
        do_POST = _handle
        do_DELETE = _handle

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


def _run(
    argv: list[str],
    *,
    data_dir: Path,
    stdin_text: str = "",
) -> tuple[int, str, str]:
    out, err = _streams()
    code = cli.main(
        argv,
        stdout=out,
        stderr=err,
        stdin=io.StringIO(stdin_text),
        data_dir=data_dir,
    )
    return code, out.getvalue(), err.getvalue()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _assert_no_secrets(text: str) -> None:
    assert API_TOKEN not in text
    assert HUMAN_TOKEN not in text


def test_memory_list_uses_read_only_list_endpoint_and_no_human_header(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    recorder.enqueue(
        200,
        {
            "limit": 5,
            "offset": 0,
            "results": [
                {
                    "id": "mem-1",
                    "type": "PROJECT_MEMORY",
                    "state": "ACTIVE",
                    "summary": "Deploy uses WAL mode",
                    "confidence": "HIGH",
                    "created_at": "2026-01-01T00:00:00+00:00",
                    "updated_at": "2026-01-02T00:00:00+00:00",
                    "project_id": "proj-1",
                }
            ],
        },
    )

    code, out, err = _run(
        [
            "memory",
            "list",
            "--project",
            "proj-1",
            "--state",
            "ACTIVE",
            "--limit",
            "5",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert err == ""
    assert len(recorder.requests) == 1
    request = recorder.requests[0]
    assert request.method == "GET"
    assert request.path == "/v1/console/memories"
    assert request.query == {
        "project_id": ["proj-1"],
        "state": ["ACTIVE"],
        "limit": ["5"],
    }
    assert request.headers["authorization"] == f"Bearer {API_TOKEN}"
    assert "x-mnemora-human" not in request.headers
    assert "mem-1" in out
    assert "ACTIVE" in out
    assert "Deploy uses WAL mode" in out
    _assert_no_secrets(out + err)


def test_memory_show_requests_detail_and_emits_json(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    detail = {
        "memory_id": "mem-1",
        "tenant_id": "default",
        "project_id": "proj-1",
        "memory_type": "PROJECT_MEMORY",
        "state": "ACTIVE",
        "confidence": "HIGH",
        "content": "Deploy uses WAL mode",
        "version_id": "ver-1",
        "version_number": 1,
    }
    recorder.enqueue(200, detail)

    code, out, err = _run(
        ["memory", "show", "mem-1", "--project", "proj-1", "--json", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert err == ""
    request = recorder.requests[0]
    assert request.method == "GET"
    assert request.path == "/v1/memory/mem-1"
    assert request.query == {"project_id": ["proj-1"]}
    assert "x-mnemora-human" not in request.headers
    assert json.loads(out) == detail
    _assert_no_secrets(out + err)


def test_memory_search_passes_query_as_of_and_state(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    response = {
        "results": [
            {
                "memory_id": "mem-1",
                "tenant_id": "default",
                "project_id": "proj-1",
                "memory_type": "PROJECT_MEMORY",
                "state": "ACTIVE",
                "confidence": "HIGH",
                "content": "Deploy uses WAL mode",
                "score": 1.5,
                "scope": "project",
            }
        ]
    }
    recorder.enqueue(200, response)

    code, out, err = _run(
        [
            "memory",
            "search",
            "WAL mode",
            "--project",
            "proj-1",
            "--as-of",
            "2026-02-01T00:00:00Z",
            "--state",
            "ACTIVE",
            "--json",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 0, err
    request = recorder.requests[0]
    assert request.method == "GET"
    assert request.path == "/v1/memory/search"
    assert request.query == {
        "project_id": ["proj-1"],
        "q": ["WAL mode"],
        "as_of": ["2026-02-01T00:00:00Z"],
        "states": ["ACTIVE"],
    }
    assert "x-mnemora-human" not in request.headers
    assert json.loads(out) == response


def test_memory_history_queries_topic(server: tuple[Recorder, str], tmp_path: Path) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    response = {
        "entries": [
            {
                "memory_id": "mem-1",
                "tenant_id": "default",
                "project_id": "proj-1",
                "kind": "decision",
                "topic_key": "database",
                "state": "ACTIVE",
                "content": "PostgreSQL",
                "valid_from": "2026-01-01T00:00:00+00:00",
                "valid_to": None,
                "superseded_by": None,
                "applies_to": None,
                "suggested_kind": None,
            }
        ]
    }
    recorder.enqueue(200, response)

    code, out, err = _run(
        [
            "memory",
            "history",
            "database",
            "--project",
            "proj-1",
            "--json",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 0, err
    request = recorder.requests[0]
    assert request.method == "GET"
    assert request.path == "/v1/memory/history"
    assert request.query == {"project_id": ["proj-1"], "topic_key": ["database"]}
    assert "x-mnemora-human" not in request.headers
    assert json.loads(out) == response


@pytest.mark.parametrize("action", ["promote", "deprecate", "mark-uncertain"])
def test_memory_maintenance_sends_human_header_and_audited_body(
    server: tuple[Recorder, str], tmp_path: Path, action: str
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    response = {
        "memory_id": "mem-1",
        "tenant_id": "default",
        "project_id": "proj-1",
        "state": "ACTIVE",
    }
    recorder.enqueue(200, response)

    code, out, err = _run(
        [
            "memory",
            action,
            "mem-1",
            "--project",
            "proj-1",
            "--reason",
            "reviewed by person",
            "--json",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 0, err
    request = recorder.requests[0]
    assert request.method == "POST"
    assert request.path == f"/v1/memory/mem-1/{action}"
    assert request.query == {"project_id": ["proj-1"]}
    assert request.headers["authorization"] == f"Bearer {API_TOKEN}"
    assert request.headers["x-mnemora-human"] == HUMAN_TOKEN
    body = request.json_body()
    assert body["actor"]
    assert body["reason"] == "reviewed by person"
    assert body["idempotency_key"]
    assert json.loads(out) == response
    _assert_no_secrets(out + err)


def test_memory_delete_cancels_when_confirmation_does_not_match(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)

    code, out, err = _run(
        [
            "memory",
            "delete",
            "mem-1",
            "--project",
            "proj-1",
            "--reason",
            "cleanup",
            "--url",
            url,
        ],
        data_dir=data_dir,
        stdin_text="wrong-id\n",
    )

    assert code == 1
    assert out == ""
    assert "mem-1" in err
    assert recorder.requests == []
    _assert_no_secrets(out + err)


def test_memory_delete_typed_confirmation_runs_approval_then_delete(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    approval = {
        "approval_id": "approval-1",
        "audit_event_id": "audit-1",
        "memory_id": "mem-1",
        "tenant_id": "default",
        "project_id": "proj-1",
        "operation": "DELETE",
        "actor": "cli",
        "reason": "cleanup",
        "approved_at": "2026-01-03T00:00:00+00:00",
    }
    deleted = {
        "memory_id": "mem-1",
        "tenant_id": "default",
        "project_id": "proj-1",
        "state": "DELETED",
        "approval_id": "approval-1",
    }
    recorder.enqueue(201, approval)
    recorder.enqueue(200, deleted)

    code, out, err = _run(
        [
            "memory",
            "delete",
            "mem-1",
            "--project",
            "proj-1",
            "--reason",
            "cleanup",
            "--json",
            "--url",
            url,
        ],
        data_dir=data_dir,
        stdin_text="mem-1\n",
    )

    assert code == 0, err
    assert len(recorder.requests) == 2
    approval_request, delete_request = recorder.requests
    assert approval_request.method == "POST"
    assert approval_request.path == "/v1/memory/mem-1/approvals"
    assert approval_request.query == {"project_id": ["proj-1"]}
    assert approval_request.headers["x-mnemora-human"] == HUMAN_TOKEN
    approval_body = approval_request.json_body()
    assert approval_body["actor"]
    assert approval_body["reason"] == "cleanup"
    assert delete_request.method == "DELETE"
    assert delete_request.path == "/v1/memory/mem-1"
    assert delete_request.query == {"project_id": ["proj-1"]}
    assert delete_request.headers["x-mnemora-human"] == HUMAN_TOKEN
    delete_body = delete_request.json_body()
    assert delete_body["approval_id"] == "approval-1"
    assert delete_body["idempotency_key"]
    assert json.loads(out) == deleted
    _assert_no_secrets(out + err)


def test_memory_delete_yes_skips_confirmation_and_performs_both_requests(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    recorder.enqueue(201, {"approval_id": "approval-1"})
    recorder.enqueue(
        200,
        {
            "memory_id": "mem-1",
            "tenant_id": "default",
            "project_id": "proj-1",
            "state": "DELETED",
            "approval_id": "approval-1",
        },
    )

    code, out, err = _run(
        [
            "memory",
            "delete",
            "mem-1",
            "--project",
            "proj-1",
            "--reason",
            "cleanup",
            "--yes",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert [request.method for request in recorder.requests] == ["POST", "DELETE"]
    assert "mem-1" in out
    assert "DELETED" in out
    _assert_no_secrets(out + err)


@pytest.mark.parametrize(
    ("status", "detail"),
    [
        (403, "human action requires the human credential"),
        (404, "memory not found"),
        (409, "proposal is stale"),
        (422, "query.limit: Input should be less than or equal to 50"),
    ],
)
def test_memory_http_errors_exit_1_with_server_detail_without_secrets(
    server: tuple[Recorder, str],
    tmp_path: Path,
    status: int,
    detail: str,
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    recorder.enqueue(status, {"detail": detail})

    code, out, err = _run(
        ["memory", "list", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 1
    assert out == ""
    assert detail in err
    _assert_no_secrets(out + err)


def test_memory_connection_failure_exits_2_with_doctor_hint(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    port = _free_port()

    code, out, err = _run(
        [
            "memory",
            "list",
            "--project",
            "proj-1",
            "--url",
            f"http://127.0.0.1:{port}",
        ],
        data_dir=data_dir,
    )

    assert code == 2
    assert out == ""
    assert "mnemora doctor" in err
    assert "cannot reach" in err
    _assert_no_secrets(out + err)


def test_memory_project_falls_back_to_env_and_requires_option_when_unset(
    server: tuple[Recorder, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    recorder.default_response = (200, {"limit": 20, "offset": 0, "results": []})

    missing_code, missing_out, missing_err = _run(
        ["memory", "list", "--url", url],
        data_dir=data_dir,
    )

    assert missing_code == 1
    assert missing_out == ""
    assert "--project" in missing_err
    assert recorder.requests == []

    monkeypatch.setenv("MNEMORA_PROJECT_ID", "env-proj")
    monkeypatch.setenv("MNEMORA_URL", url)
    code, _out, err = _run(["memory", "list"], data_dir=data_dir)

    assert code == 0, err
    assert recorder.requests[0].query == {"project_id": ["env-proj"]}


def test_memory_rejects_remote_url_without_remote_permission(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)

    code, out, err = _run(
        ["memory", "list", "--project", "proj-1", "--url", "https://example.com"],
        data_dir=data_dir,
    )

    assert code == 1
    assert out == ""
    assert "remote" in err.lower()
    _assert_no_secrets(out + err)


def test_memory_credentials_from_env_override_files_without_printing(
    server: tuple[Recorder, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    monkeypatch.setenv("MNEMORA_API_TOKEN", OTHER_TOKEN)
    monkeypatch.setenv("MNEMORA_HUMAN_TOKEN", OTHER_TOKEN)
    recorder.enqueue(
        200,
        {
            "memory_id": "mem-1",
            "tenant_id": "default",
            "project_id": "proj-1",
            "state": "ACTIVE",
        },
    )

    code, out, err = _run(
        [
            "memory",
            "promote",
            "mem-1",
            "--project",
            "proj-1",
            "--reason",
            "reviewed",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 0, err
    request = recorder.requests[0]
    assert request.headers["authorization"] == f"Bearer {OTHER_TOKEN}"
    assert request.headers["x-mnemora-human"] == OTHER_TOKEN
    assert OTHER_TOKEN not in out + err
    assert API_TOKEN not in out + err
    assert HUMAN_TOKEN not in out + err


def test_memory_redirect_is_refused_without_forwarding_credentials(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    with _recording_server() as (target, target_url):
        data_dir = tmp_path / "data"
        _write_token(data_dir, "api-token", API_TOKEN)
        _write_token(data_dir, "human-token", HUMAN_TOKEN)
        recorder.enqueue(302, f"{target_url}/v1/memory/mem-1/promote?project_id=proj-1")
        code, out, err = _run(
            ["memory", "promote", "mem-1", "--project", "proj-1", "--reason", "r", "--url", url],
            data_dir=data_dir,
        )
    assert (code, out) == (1, "")
    assert "HTTP 302: backend answered with a redirect; refusing to follow it" in err
    assert len(recorder.requests) == 1
    assert recorder.requests[0].headers["authorization"] == f"Bearer {API_TOKEN}"
    assert recorder.requests[0].headers["x-mnemora-human"] == HUMAN_TOKEN
    assert target.requests == []
    _assert_no_secrets(out + err)


def test_memory_client_ignores_environment_proxy(
    server: tuple[Recorder, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder, url = server
    with _recording_server() as (proxy, proxy_url):
        proxy.default_response = (502, {"detail": "proxy must not be used"})
        monkeypatch.setenv("HTTP_PROXY", proxy_url)
        monkeypatch.setenv("http_proxy", proxy_url)
        monkeypatch.delenv("NO_PROXY", raising=False)
        monkeypatch.delenv("no_proxy", raising=False)
        recorder.default_response = (200, {"limit": 20, "offset": 0, "results": []})
        data_dir = tmp_path / "data"
        _write_token(data_dir, "api-token", API_TOKEN)
        code, out, err = _run(
            ["memory", "list", "--project", "proj-1", "--url", url], data_dir=data_dir
        )
    assert code == 0, err
    assert (out, err) == ("no memories found\n", "")
    assert len(recorder.requests) == 1
    assert recorder.requests[0].headers["authorization"] == f"Bearer {API_TOKEN}"
    assert proxy.requests == []


def test_url_option_works_before_and_after_subcommand(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    base = ["--project", "proj-1"]
    for argv in (
        ["--url", url, "memory", "list", *base],
        ["memory", "list", *base, "--url", url],
        ["--url", url, "proposals", "list", *base],
        ["proposals", "list", *base, "--url", url],
    ):
        code, _out, err = _run(argv, data_dir=data_dir)
        assert code == 0, err
    assert len(recorder.requests) == 4


def _origin_delete_response() -> dict[str, Any]:
    return {
        "session_id": "session-1",
        "tenant_id": "default",
        "project_id": "proj-1",
        "deleted_memory_ids": ["mem-1"],
        "kept_memory_ids": ["mem-2"],
        "removed_evidence": 2,
        "removed_sources": 2,
        "updated_proposals": 1,
        "updated_verdicts": 1,
        "removed_verdict_evidence": 1,
        "removed_supersede_rows": 1,
        "audit_event_id": "audit-1",
    }


def test_memory_delete_origin_cancels_when_confirmation_does_not_match(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)

    code, out, err = _run(
        [
            "memory",
            "delete-origin",
            "session-1",
            "--project",
            "proj-1",
            "--reason",
            "cleanup",
            "--url",
            url,
        ],
        data_dir=data_dir,
        stdin_text="wrong-session\n",
    )

    assert code == 1
    assert out == ""
    assert "session-1" in err
    assert recorder.requests == []
    _assert_no_secrets(out + err)


def test_memory_delete_origin_typed_confirmation_sends_human_delete(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    response = _origin_delete_response()
    recorder.enqueue(200, response)

    code, out, err = _run(
        [
            "memory",
            "delete-origin",
            "session-1",
            "--project",
            "proj-1",
            "--reason",
            "cleanup",
            "--url",
            url,
        ],
        data_dir=data_dir,
        stdin_text="session-1\n",
    )

    assert code == 0, err
    assert "session-1" in err
    assert len(recorder.requests) == 1
    request = recorder.requests[0]
    assert request.method == "DELETE"
    assert request.path == "/v1/memory/origin/session-1"
    assert request.query == {"project_id": ["proj-1"]}
    assert request.headers["authorization"] == f"Bearer {API_TOKEN}"
    assert request.headers["x-mnemora-human"] == HUMAN_TOKEN
    body = request.json_body()
    assert body["actor"]
    assert body["reason"] == "cleanup"
    assert body["idempotency_key"]
    assert "deleted origin session-1: 1 deleted, 1 kept" in out
    assert "mem-1" in out
    assert "mem-2" in out
    assert "audit-1" in out
    _assert_no_secrets(out + err)


def test_memory_delete_origin_without_human_credential_omits_header(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    response = _origin_delete_response()
    recorder.enqueue(200, response)

    code, out, err = _run(
        [
            "memory",
            "delete-origin",
            "session-1",
            "--project",
            "proj-1",
            "--reason",
            "cleanup",
            "--url",
            url,
        ],
        data_dir=data_dir,
        stdin_text="session-1\n",
    )

    assert code == 0, err
    assert len(recorder.requests) == 1
    request = recorder.requests[0]
    assert request.method == "DELETE"
    assert request.path == "/v1/memory/origin/session-1"
    assert request.headers["authorization"] == f"Bearer {API_TOKEN}"
    assert "x-mnemora-human" not in request.headers
    _assert_no_secrets(out + err)


def test_memory_delete_origin_yes_skips_confirmation_and_emits_json(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    response = _origin_delete_response()
    recorder.enqueue(200, response)

    code, out, err = _run(
        [
            "memory",
            "delete-origin",
            "session-1",
            "--project",
            "proj-1",
            "--reason",
            "cleanup",
            "--yes",
            "--json",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert err == ""
    assert [request.method for request in recorder.requests] == ["DELETE"]
    assert recorder.requests[0].headers["x-mnemora-human"] == HUMAN_TOKEN
    assert json.loads(out) == response
    _assert_no_secrets(out + err)


def test_memory_delete_origin_help_documents_confirmation(tmp_path: Path) -> None:
    out, err = _streams()
    code = cli.main(
        ["memory", "delete-origin", "--help"],
        stdout=out,
        stderr=err,
        stdin=io.StringIO(""),
        data_dir=tmp_path,
    )
    assert code == 0, err.getvalue()
    text = out.getvalue()
    for item in ("session id", "--reason", "--yes"):
        assert item in text, (item, text)


def test_memory_delete_origin_requires_session_and_reason(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)

    missing_reason_code, missing_reason_out, missing_reason_err = _run(
        ["memory", "delete-origin", "session-1", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )
    assert missing_reason_code == 1
    assert missing_reason_out == ""
    assert "--reason" in missing_reason_err

    missing_session_code, missing_session_out, missing_session_err = _run(
        ["memory", "delete-origin", "--project", "proj-1", "--reason", "cleanup", "--url", url],
        data_dir=data_dir,
    )
    assert missing_session_code == 1
    assert missing_session_out == ""
    assert "session" in missing_session_err
    assert recorder.requests == []
    _assert_no_secrets(
        missing_reason_out + missing_reason_err + missing_session_out + missing_session_err
    )
