"""HTTP-level tests for the `mnemora spend` CLI command (W1, S2, S11)."""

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


def _summary(**overrides: object) -> dict[str, Any]:
    base: dict[str, Any] = {
        "project_id": "proj-1",
        "since": "2026-02-01T00:00:00+00:00",
        "until": "2026-02-08T00:00:00+00:00",
        "registry_version": 1,
        "estimated_only": True,
        "estimate": {
            "label": "estimate",
            "method": "characters_divided_by_ratio",
            "chars_per_token": 4,
        },
        "totals": {
            "entries": 3,
            "estimated_tokens": 160,
            "actual_tokens": 0,
            "used_entries": 0,
        },
        "by_source": {
            "injection": {"estimated_tokens": 100, "actual_tokens": 0},
            "tool_result": {"estimated_tokens": 60, "actual_tokens": 0},
        },
        "by_day": {
            "2026-02-02": {"estimated_tokens": 100, "actual_tokens": 0},
            "2026-02-03": {"estimated_tokens": 60, "actual_tokens": 0},
        },
        "by_reason_code": {
            "session_start_index": {"estimated_tokens": 100, "actual_tokens": 0},
            "tool_search": {"estimated_tokens": 60, "actual_tokens": 0},
        },
        "days_total": 2,
        "days_truncated": False,
        "refusals": {
            "count": 1,
            "by_code": {"unknown_reason_code": 1},
            "codes_total": 1,
            "truncated": False,
        },
    }
    base.update(overrides)
    return base


def test_spend_summary_calls_summary_route_with_project_and_days(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    recorder.enqueue(200, _summary())

    code, out, err = _run(
        ["spend", "--project", "proj-1", "--days", "3", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert err == ""
    assert len(recorder.requests) == 1
    request = recorder.requests[0]
    assert request.method == "GET"
    assert request.path == "/v1/spend/summary"
    assert request.query["project_id"] == ["proj-1"]
    assert "since" in request.query and "until" in request.query
    assert request.headers["authorization"] == f"Bearer {API_TOKEN}"
    assert "x-mnemora-human" not in request.headers
    assert out == (
        "project: proj-1 (last 3 days)\n"
        "window: 2026-02-01T00:00:00+00:00 .. 2026-02-08T00:00:00+00:00\n"
        "totals: entries=3 estimated_tokens=160 actual_tokens=0 "
        "(estimate; chars_per_token=4)\n"
        "estimated only: yes\n"
        "by source:\n"
        "  injection: estimated_tokens=100 actual_tokens=0\n"
        "  tool_result: estimated_tokens=60 actual_tokens=0\n"
        "by day:\n"
        "  2026-02-02: estimated_tokens=100 actual_tokens=0\n"
        "  2026-02-03: estimated_tokens=60 actual_tokens=0\n"
        "by reason code:\n"
        "  session_start_index: estimated_tokens=100 actual_tokens=0\n"
        "  tool_search: estimated_tokens=60 actual_tokens=0\n"
        "refusals: count=1\n"
        "  unknown_reason_code: 1\n"
    )
    _assert_no_secrets(out + err)


def test_spend_defaults_to_seven_days_and_env_project(
    server: tuple[Recorder, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    monkeypatch.setenv("MNEMORA_PROJECT_ID", "proj-env")
    recorder.enqueue(200, _summary(project_id="proj-env"))

    code, out, err = _run(["spend", "--url", url], data_dir=data_dir)

    assert code == 0, err
    request = recorder.requests[0]
    assert request.query["project_id"] == ["proj-env"]
    assert "last 7 days" in out
    _assert_no_secrets(out + err)


def test_spend_json_emits_sanitized_backend_payload(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    payload = _summary(project_id="proj-1")
    recorder.enqueue(200, payload)

    code, out, err = _run(
        ["spend", "--project", "proj-1", "--json", "--url", url], data_dir=data_dir
    )

    assert code == 0, err
    assert json.loads(out) == payload
    _assert_no_secrets(out + err)


def test_spend_requires_project_and_valid_days(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"

    missing_code, missing_out, missing_err = _run(["spend", "--url", url], data_dir=data_dir)
    assert missing_code == 1
    assert missing_out == ""
    assert "--project" in missing_err

    bad_days_code, bad_days_out, bad_days_err = _run(
        ["spend", "--project", "proj-1", "--days", "0", "--url", url], data_dir=data_dir
    )
    assert bad_days_code == 1
    assert bad_days_out == ""
    assert "--days" in bad_days_err

    too_many_code, too_many_out, too_many_err = _run(
        ["spend", "--project", "proj-1", "--days", "8", "--url", url], data_dir=data_dir
    )
    assert too_many_code == 1
    assert too_many_out == ""
    assert "--days" in too_many_err
    assert recorder.requests == []


def test_spend_http_error_exits_1_without_secrets(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    recorder.enqueue(422, {"detail": "summary window must be at most 7 days"})

    code, out, err = _run(["spend", "--project", "proj-1", "--url", url], data_dir=data_dir)

    assert code == 1
    assert out == ""
    assert "HTTP 422: summary window must be at most 7 days" in err
    _assert_no_secrets(out + err)


def test_spend_connection_failure_exits_2(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    code, out, err = _run(
        ["spend", "--project", "proj-1", "--url", "http://127.0.0.1:9"],
        data_dir=data_dir,
    )
    assert code == 2
    assert out == ""
    assert "mnemora doctor" in err


def test_spend_help_documents_days_and_project(tmp_path: Path) -> None:
    out, err = _streams()
    code = cli.main(["spend", "--help"], stdout=out, stderr=err, data_dir=tmp_path)
    assert code == 0, err.getvalue()
    text = out.getvalue()
    assert "--project" in text
    assert "--days" in text
    assert "--json" in text
