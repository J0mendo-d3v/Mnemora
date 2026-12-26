"""HTTP-level tests for the `mnemora audit` CLI command group (P1)."""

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


def _finding(**overrides: object) -> dict[str, Any]:
    base: dict[str, Any] = {
        "finding_id": "pf-1",
        "project_id": "proj-1",
        "rule_id": "coverage.missing_status",
        "location": "odd/tasks/process-auditor.md",
        "stable_key": "coverage.missing_status#odd/tasks/process-auditor.md",
        "severity": "major",
        "confidence": "high",
        "finding_class": "coverage",
        "specification_ids": ["S3"],
        "evidence_refs": [{"kind": "task", "ref": "odd/tasks/process-auditor.md"}],
        "status": "open",
        "shown_count": 1,
        "repeat_count": 0,
        "reverted": False,
        "last_shown_at": "2026-02-03T12:00:00+00:00",
        "created_at": "2026-02-03T11:00:00+00:00",
        "updated_at": "2026-02-03T12:00:00+00:00",
        "expires_at": None,
    }
    base.update(overrides)
    return base


def _pending(**overrides: object) -> dict[str, Any]:
    base: dict[str, Any] = {
        "pending_id": "pp-1",
        "project_id": "proj-1",
        "key": "pending-key-1",
        "title": "Apply migration 0026",
        "source": "unapplied_migration",
        "opened_at": "2026-02-03T11:00:00+00:00",
        "last_shown_at": None,
        "backoff_stage": 0,
        "closed_at": None,
        "closure_ref": None,
        "waived_by": None,
        "waiver_reason": None,
    }
    base.update(overrides)
    return base


def test_audit_list_calls_findings_route_with_filters_and_renders(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    recorder.enqueue(
        200,
        {
            "project_id": "proj-1",
            "findings": [_finding()],
            "total": 1,
            "truncated": False,
        },
    )

    code, out, err = _run(
        [
            "audit",
            "list",
            "--project",
            "proj-1",
            "--status",
            "open",
            "--rule",
            "coverage.missing_status",
            "--severity",
            "major",
            "--limit",
            "10",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert err == ""
    request = recorder.requests[0]
    assert request.method == "GET"
    assert request.path == "/v1/audit/process/findings"
    assert request.query["project_id"] == ["proj-1"]
    assert request.query["status"] == ["open"]
    assert request.query["rule_id"] == ["coverage.missing_status"]
    assert request.query["severity"] == ["major"]
    assert request.query["limit"] == ["10"]
    assert request.headers["authorization"] == f"Bearer {API_TOKEN}"
    assert "pf-1" in out
    assert "coverage.missing_status" in out
    assert "major" in out
    assert "open" in out
    _assert_no_secrets(out + err)


def test_audit_list_json_emits_response_and_empty_list(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    payload = {"project_id": "proj-1", "findings": [], "total": 0, "truncated": False}
    recorder.enqueue(200, payload)

    code, out, err = _run(
        ["audit", "list", "--project", "proj-1", "--json", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert json.loads(out) == payload
    _assert_no_secrets(out + err)


def test_audit_show_prints_finding_detail_or_reports_not_found(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    recorder.enqueue(
        200,
        {
            "project_id": "proj-1",
            "findings": [_finding()],
            "total": 1,
            "truncated": False,
        },
    )

    code, out, err = _run(
        ["audit", "show", "pf-1", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    request = recorder.requests[0]
    assert request.path == "/v1/audit/process/findings"
    assert request.query["finding_id"] == ["pf-1"]
    assert "pf-1" in out
    assert "stray evidence" not in out
    assert "odd/tasks/process-auditor.md" in out
    assert "S3" in out

    recorder.enqueue(
        200,
        {"project_id": "proj-1", "findings": [], "total": 0, "truncated": False},
    )
    missing_code, missing_out, missing_err = _run(
        ["audit", "show", "pf-missing", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )
    assert missing_code == 1
    assert missing_out == ""
    assert "finding not found" in missing_err


def test_audit_ack_posts_transition_with_human_credential(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    recorder.enqueue(
        200,
        {
            "finding": _finding(status="acknowledged"),
            "event": {
                "finding_id": "pf-1",
                "from_status": "open",
                "to_status": "acknowledged",
                "actor_kind": "person",
                "reason": "acknowledged in review",
                "evidence_ref": None,
                "created_at": "2026-02-03T12:00:00+00:00",
            },
        },
    )

    code, out, err = _run(
        [
            "audit",
            "ack",
            "pf-1",
            "--project",
            "proj-1",
            "--reason",
            "acknowledged in review",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 0, err
    request = recorder.requests[0]
    assert request.method == "POST"
    assert request.path == "/v1/audit/process/findings/pf-1/transition"
    body = request.json_body()
    assert body["project_id"] == "proj-1"
    assert body["status"] == "acknowledged"
    assert body["actor_kind"] == "person"
    assert body["reason"] == "acknowledged in review"
    assert request.headers["x-mnemora-human"] == HUMAN_TOKEN
    assert "acknowledged" in out
    _assert_no_secrets(out + err)


def test_audit_waive_requires_reason_and_sends_person_waiver(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "human-token", HUMAN_TOKEN)

    code, out, err = _run(
        ["audit", "waive", "pf-1", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )
    assert code != 0
    assert recorder.requests == []
    assert "--reason" in err

    recorder.enqueue(
        200,
        {
            "finding": _finding(status="waived"),
            "event": {
                "finding_id": "pf-1",
                "from_status": "open",
                "to_status": "waived",
                "actor_kind": "person",
                "reason": "accepted risk",
                "evidence_ref": None,
                "created_at": "2026-02-03T12:00:00+00:00",
            },
        },
    )
    code, out, err = _run(
        [
            "audit",
            "waive",
            "pf-1",
            "--project",
            "proj-1",
            "--reason",
            "accepted risk",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )
    assert code == 0, err
    request = recorder.requests[0]
    assert request.path == "/v1/audit/process/findings/pf-1/transition"
    body = request.json_body()
    assert body["status"] == "waived"
    assert body["actor_kind"] == "person"
    assert body["reason"] == "accepted risk"
    assert request.headers["x-mnemora-human"] == HUMAN_TOKEN
    _assert_no_secrets(out + err)

    recorder.enqueue(409, {"detail": "protected finding class"})
    denied_code, denied_out, denied_err = _run(
        [
            "audit",
            "waive",
            "pf-1",
            "--project",
            "proj-1",
            "--reason",
            "accepted risk",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )
    assert denied_code == 1
    assert denied_out == ""
    assert "HTTP 409" in denied_err
    assert "protected finding class" in denied_err


def test_audit_close_posts_pending_closure(server: tuple[Recorder, str], tmp_path: Path) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    recorder.enqueue(
        200,
        _pending(closed_at="2026-02-03T13:00:00+00:00", closure_ref="commit:abc123"),
    )

    code, out, err = _run(
        [
            "audit",
            "close",
            "pp-1",
            "--project",
            "proj-1",
            "--ref",
            "commit:abc123",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 0, err
    request = recorder.requests[0]
    assert request.method == "POST"
    assert request.path == "/v1/audit/process/pending/pp-1/close"
    assert request.json_body() == {
        "project_id": "proj-1",
        "closure_ref": "commit:abc123",
    }
    assert "commit:abc123" in out
    _assert_no_secrets(out + err)


def test_audit_pending_lists_due_and_digest(server: tuple[Recorder, str], tmp_path: Path) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    recorder.enqueue(
        200,
        {
            "project_id": "proj-1",
            "due": [_pending()],
            "digest": [_pending(pending_id="pp-2", key="pending-key-2", title="Old item")],
            "truncated": False,
        },
    )

    code, out, err = _run(
        ["audit", "pending", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    request = recorder.requests[0]
    assert request.method == "GET"
    assert request.path == "/v1/audit/process/pending"
    assert request.query["project_id"] == ["proj-1"]
    assert "due:" in out
    assert "digest:" in out
    assert "pp-1" in out
    assert "pp-2" in out
    _assert_no_secrets(out + err)


def test_audit_stats_calls_stats_route_with_rule_filter(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    recorder.enqueue(
        200,
        {
            "project_id": "proj-1",
            "rules": [
                {
                    "rule_id": "coverage.missing_status",
                    "shown": 4,
                    "acknowledged": 1,
                    "waived": 1,
                    "later_disproven": 1,
                }
            ],
        },
    )

    code, out, err = _run(
        [
            "audit",
            "stats",
            "--project",
            "proj-1",
            "--rule",
            "coverage.missing_status",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 0, err
    request = recorder.requests[0]
    assert request.method == "GET"
    assert request.path == "/v1/audit/process/stats"
    assert request.query["project_id"] == ["proj-1"]
    assert request.query["rule_id"] == ["coverage.missing_status"]
    assert "coverage.missing_status" in out
    assert "shown=4" in out
    assert "acknowledged=1" in out
    assert "waived=1" in out
    assert "later_disproven=1" in out
    _assert_no_secrets(out + err)


def test_audit_requires_project_and_maps_connection_failure(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    code, out, err = _run(["audit", "list", "--url", url], data_dir=data_dir)
    assert code == 1
    assert out == ""
    assert "--project is required" in err
    assert recorder.requests == []

    code, out, err = _run(
        ["audit", "list", "--project", "proj-1", "--url", "http://127.0.0.1:1"],
        data_dir=data_dir,
    )
    assert code == 2
    assert out == ""
    assert "cannot reach Mnemora backend" in err
