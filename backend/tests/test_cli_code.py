"""HTTP-level tests for the `mnemora code` CLI commands (T12, S5)."""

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
    out, err = _streams()
    code = cli.main(
        argv,
        stdout=out,
        stderr=err,
        stdin=io.StringIO(""),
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


def _freshness(
    *,
    status: str = "SYNCED",
    is_current: bool = True,
    created: int = 0,
    modified: int = 0,
    deleted: int = 0,
    unchanged: int = 2,
    skipped: int = 0,
    parse_errors: int = 0,
    reasons: list[str] | None = None,
    sample_paths: list[str] | None = None,
    last_run: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "status": status,
        "is_current": is_current,
        "created": created,
        "modified": modified,
        "deleted": deleted,
        "unchanged": unchanged,
        "skipped": skipped,
        "parse_errors": parse_errors,
        "sample_paths": sample_paths or [],
        "reasons": reasons or [],
        "last_run": last_run,
        "cached": False,
        "age_ms": 0,
    }


def _counts(
    *,
    discovered: int = 2,
    created: int = 2,
    modified: int = 0,
    unchanged: int = 0,
    deleted: int = 0,
    moved: int = 0,
    skipped: int = 0,
    errors: int = 0,
    symbols: int = 5,
    edges: int = 3,
    unresolved: int = 1,
) -> dict[str, int]:
    return {
        "discovered": discovered,
        "created": created,
        "modified": modified,
        "unchanged": unchanged,
        "deleted": deleted,
        "moved": moved,
        "skipped": skipped,
        "errors": errors,
        "symbols": symbols,
        "edges": edges,
        "unresolved": unresolved,
        "duplicates_dropped": 0,
        "unsupported_constructs": 0,
    }


def _registration(
    *,
    canonical_root: str = "/tmp/work/demo",
    languages: list[str] | None = None,
    extra_ignores: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "tenant_id": "default",
        "project_id": "proj-1",
        "canonical_root": canonical_root,
        "languages": ["python", "typescript"] if languages is None else languages,
        "extra_ignores": ["generated/**"] if extra_ignores is None else extra_ignores,
        "freshness": _freshness(),
    }


def _run_result(
    *,
    run_id: str = "run-1",
    kind: str = "index",
    status: str = "SUCCEEDED",
    counts: dict[str, int] | None = None,
    error_summary: str | None = None,
    freshness: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "tenant_id": "default",
        "project_id": "proj-1",
        "kind": kind,
        "status": status,
        "started_at": "2026-01-01T00:00:00+00:00",
        "finished_at": "2026-01-01T00:00:00.100000+00:00",
        "duration_ms": 100,
        "counts": _counts() if counts is None else counts,
        "error_summary": error_summary,
        "error_files": [],
        "skipped": [],
        "freshness": _freshness() if freshness is None else freshness,
    }


def _status(
    *,
    freshness: dict[str, Any] | None = None,
    last_run: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "tenant_id": "default",
        "project_id": "proj-1",
        "canonical_root": "/tmp/work/demo",
        "languages": ["python"],
        "extra_ignores": [],
        "freshness": _freshness() if freshness is None else freshness,
        "last_run": last_run,
    }


def test_code_register_sends_root_languages_and_ignores_without_human_header(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    recorder.enqueue(200, _registration())

    code, out, err = _run(
        [
            "code",
            "register",
            "/srv/demo",
            "--project",
            "proj-1",
            "--language",
            "python",
            "--language",
            "typescript",
            "--extra-ignore",
            "generated/**",
            "--url",
            url,
        ],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert err == ""
    assert len(recorder.requests) == 1
    request = recorder.requests[0]
    assert request.method == "PUT"
    assert request.path == "/v1/projects/proj-1/code"
    assert request.query == {}
    assert request.headers["authorization"] == f"Bearer {API_TOKEN}"
    assert "x-mnemora-human" not in request.headers
    assert request.json_body() == {
        "root": "/srv/demo",
        "languages": ["python", "typescript"],
        "extra_ignores": ["generated/**"],
    }
    assert out == (
        "registered proj-1: /tmp/work/demo\n"
        "languages: python, typescript\n"
        "extra ignores: generated/**\n"
        "freshness: SYNCED (current)\n"
    )
    _assert_no_secrets(out + err)


def test_code_register_minimal_omits_optional_fields_and_renders_empty_lists(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    recorder.enqueue(
        200,
        _registration(languages=[], extra_ignores=[], canonical_root="/srv/empty"),
    )

    code, out, err = _run(
        ["code", "register", "/srv/empty", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert recorder.requests[0].json_body() == {"root": "/srv/empty"}
    assert out == (
        "registered proj-1: /srv/empty\n"
        "languages: none\n"
        "extra ignores: none\n"
        "freshness: SYNCED (current)\n"
    )
    assert err == ""


def test_code_register_quotes_project_id_in_path(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    recorder.enqueue(200, _registration())

    code, _out, err = _run(
        ["code", "register", "/srv/demo", "--project", "team/proj 1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert recorder.requests[0].path == "/v1/projects/team%2Fproj%201/code"


def test_code_index_posts_without_body_and_renders_exact_run_summary(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    recorder.enqueue(200, _run_result())

    code, out, err = _run(
        ["code", "index", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert err == ""
    request = recorder.requests[0]
    assert request.method == "POST"
    assert request.path == "/v1/projects/proj-1/code/index"
    assert request.query == {}
    assert request.headers["authorization"] == f"Bearer {API_TOKEN}"
    assert "x-mnemora-human" not in request.headers
    assert request.body == b""
    assert out == (
        "run run-1: index SUCCEEDED\n"
        "files: discovered=2 created=2 modified=0 deleted=0 unchanged=0 moved=0 "
        "skipped=0 errors=0\n"
        "graph: symbols=5 edges=3 unresolved=1\n"
        "freshness: SYNCED (current)\n"
    )
    _assert_no_secrets(out + err)


def test_code_sync_posts_without_body_and_renders_exact_run_summary(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    counts = _counts(
        discovered=2,
        created=0,
        modified=1,
        unchanged=1,
        symbols=6,
        edges=3,
        unresolved=1,
    )
    recorder.enqueue(200, _run_result(run_id="run-2", kind="sync", counts=counts))

    code, out, err = _run(
        ["code", "sync", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    request = recorder.requests[0]
    assert request.method == "POST"
    assert request.path == "/v1/projects/proj-1/code/sync"
    assert request.body == b""
    assert "x-mnemora-human" not in request.headers
    assert out == (
        "run run-2: sync SUCCEEDED\n"
        "files: discovered=2 created=0 modified=1 deleted=0 unchanged=1 moved=0 "
        "skipped=0 errors=0\n"
        "graph: symbols=6 edges=3 unresolved=1\n"
        "freshness: SYNCED (current)\n"
    )
    assert err == ""


def test_code_run_renders_error_summary_when_present(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    recorder.enqueue(
        200,
        _run_result(
            status="PARTIAL",
            error_summary="2 files had parse errors",
            freshness=_freshness(status="DEGRADED", is_current=False, parse_errors=2),
        ),
    )

    code, out, err = _run(
        ["code", "index", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert out == (
        "run run-1: index PARTIAL\n"
        "files: discovered=2 created=2 modified=0 deleted=0 unchanged=0 moved=0 "
        "skipped=0 errors=0\n"
        "graph: symbols=5 edges=3 unresolved=1\n"
        "freshness: DEGRADED (not current)\n"
        "error summary: 2 files had parse errors\n"
    )
    assert err == ""


def test_code_status_gets_status_and_renders_freshness_and_last_run(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    last_run = {
        "run_id": "run-1",
        "kind": "index",
        "status": "SUCCEEDED",
        "started_at": "2026-01-01T00:00:00+00:00",
        "finished_at": "2026-01-01T00:00:00.100000+00:00",
        "duration_ms": 100,
        "error_summary": None,
        "counts": _counts(),
    }
    freshness = _freshness(
        status="PENDING",
        is_current=False,
        modified=1,
        last_run=last_run,
    )
    recorder.enqueue(200, _status(freshness=freshness, last_run=last_run))

    code, out, err = _run(
        ["code", "status", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    request = recorder.requests[0]
    assert request.method == "GET"
    assert request.path == "/v1/projects/proj-1/code/status"
    assert request.query == {}
    assert request.headers["authorization"] == f"Bearer {API_TOKEN}"
    assert "x-mnemora-human" not in request.headers
    assert out == (
        "proj-1: /tmp/work/demo\n"
        "languages: python\n"
        "extra ignores: none\n"
        "freshness: PENDING (not current)\n"
        "files: created=0 modified=1 deleted=0 unchanged=2 skipped=0 parse_errors=0\n"
        "last run: run-1 (index) SUCCEEDED\n"
    )
    assert err == ""


def test_code_status_renders_no_last_run_and_freshness_reasons(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    freshness = _freshness(
        status="DEGRADED",
        is_current=False,
        reasons=["walk_limit_exceeded", "parse_error"],
    )
    recorder.enqueue(200, _status(freshness=freshness, last_run=None))

    code, out, err = _run(
        ["code", "status", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert out == (
        "proj-1: /tmp/work/demo\n"
        "languages: python\n"
        "extra ignores: none\n"
        "freshness: DEGRADED (not current)\n"
        "files: created=0 modified=0 deleted=0 unchanged=2 skipped=0 parse_errors=0\n"
        "reasons: walk_limit_exceeded, parse_error\n"
        "last run: none\n"
    )
    assert err == ""


def test_code_json_output_matches_backend_response(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    response = _status()
    recorder.enqueue(200, response)

    code, out, err = _run(
        ["code", "status", "--project", "proj-1", "--json", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert json.loads(out) == response
    assert err == ""


def test_code_human_output_strips_terminal_escape_sequences(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    recorder.enqueue(
        200,
        _registration(
            canonical_root="/tmp/\x1b]0;owned\x07work\x1b[31m/demo\x1b[0m",
            languages=["py\x1b[2Jthon"],
            extra_ignores=["gen\x1b[1merated/**"],
        ),
    )

    code, out, err = _run(
        ["code", "register", "/srv/demo", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert err == ""
    assert "\x1b" not in out
    assert "\x07" not in out
    assert out == (
        "registered proj-1: /tmp/work/demo\n"
        "languages: python\n"
        "extra ignores: generated/**\n"
        "freshness: SYNCED (current)\n"
    )


def test_code_json_output_strips_terminal_escape_sequences(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    recorder.enqueue(
        200,
        _registration(canonical_root="/tmp/\x1b[31mwork\x1b[0m/demo"),
    )

    code, out, err = _run(
        ["code", "register", "/srv/demo", "--project", "proj-1", "--json", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert "\x1b" not in out
    assert json.loads(out)["canonical_root"] == "/tmp/work/demo"


def test_code_http_error_detail_is_sanitized_and_exits_1_without_secrets(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    _write_token(data_dir, "human-token", HUMAN_TOKEN)
    recorder.enqueue(422, {"detail": "\x1b[31mroot not allowed\x1b[0m\nline two"})

    code, out, err = _run(
        ["code", "register", "/etc", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 1
    assert out == ""
    assert "\x1b" not in err
    assert err == "mnemora: HTTP 422: root not allowed?line two\n"
    assert len(recorder.requests) == 1
    _assert_no_secrets(out + err)


@pytest.mark.parametrize(
    ("status", "detail"),
    [
        (401, "authentication required"),
        (403, "tenant not allowed"),
        (404, "project not found"),
        (409, "code index run already active for project 'proj-1': run-9"),
        (422, "project root not allowed: system directory"),
        (503, "memory storage is busy; retry later"),
    ],
)
def test_code_http_errors_exit_1_with_detail_and_leave_server_unchanged(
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
        ["code", "sync", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 1
    assert out == ""
    assert err == f"mnemora: HTTP {status}: {detail}\n"
    assert len(recorder.requests) == 1
    assert recorder.requests[0].method == "POST"
    _assert_no_secrets(out + err)


def test_code_register_missing_root_exits_1_without_network(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)

    code, out, err = _run(
        ["code", "register", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 1
    assert out == ""
    assert err == "mnemora: root is required\n"
    assert recorder.requests == []
    _assert_no_secrets(out + err)


def test_code_missing_project_exits_1_without_network(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)

    code, out, err = _run(["code", "status", "--url", url], data_dir=data_dir)

    assert code == 1
    assert out == ""
    assert err == (
        "mnemora: --project is required when MNEMORA_PROJECT_ID is not set "
        "(this command does not derive a project id from the working directory)\n"
    )
    assert recorder.requests == []


def test_code_project_falls_back_to_env_and_url_falls_back_to_env(
    server: tuple[Recorder, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    recorder.enqueue(200, _status())

    monkeypatch.setenv("MNEMORA_PROJECT_ID", "env-proj")
    monkeypatch.setenv("MNEMORA_URL", url)
    code, _out, err = _run(["code", "status"], data_dir=data_dir)

    assert code == 0, err
    assert recorder.requests[0].path == "/v1/projects/env-proj/code/status"


def test_url_option_works_before_and_after_code_subcommand(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    base = ["--project", "proj-1"]
    for argv in (
        ["--url", url, "code", "status", *base],
        ["code", "status", *base, "--url", url],
    ):
        code, _out, err = _run(argv, data_dir=data_dir)
        assert code == 0, err
    assert len(recorder.requests) == 2


def test_code_connection_failure_exits_2_with_doctor_hint(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
    port = _free_port()
    url = f"http://127.0.0.1:{port}"

    code, out, err = _run(
        ["code", "status", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 2
    assert out == ""
    assert err == (
        f"mnemora: cannot reach Mnemora backend at {url}: connection refused. "
        "Run `mnemora doctor` to check the backend and installation.\n"
    )
    _assert_no_secrets(out + err)


def test_code_rejects_remote_url_without_remote_permission(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)

    code, out, err = _run(
        ["code", "status", "--project", "proj-1", "--url", "https://example.com"],
        data_dir=data_dir,
    )

    assert code == 1
    assert out == ""
    assert err == (
        "mnemora: remote backend URL is refused; use a loopback URL or set MNEMORA_ALLOW_REMOTE=1\n"
    )
    _assert_no_secrets(out + err)


def test_code_redirect_is_refused_without_forwarding_credentials(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    with _recording_server() as (target, target_url):
        data_dir = tmp_path / "data"
        _write_token(data_dir, "api-token", API_TOKEN)
        _write_token(data_dir, "human-token", HUMAN_TOKEN)
        recorder.enqueue(302, f"{target_url}/v1/projects/proj-1/code/sync")
        code, out, err = _run(
            ["code", "sync", "--project", "proj-1", "--url", url],
            data_dir=data_dir,
        )
    assert (code, out) == (1, "")
    assert err == "mnemora: HTTP 302: backend answered with a redirect; refusing to follow it\n"
    assert len(recorder.requests) == 1
    assert recorder.requests[0].headers["authorization"] == f"Bearer {API_TOKEN}"
    assert target.requests == []
    _assert_no_secrets(out + err)


def test_code_client_ignores_environment_proxy(
    server: tuple[Recorder, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder, url = server
    with _recording_server() as (proxy, proxy_url):
        proxy.default_response = (502, {"detail": "proxy must not be used"})
        monkeypatch.setenv("HTTP_PROXY", proxy_url)
        monkeypatch.setenv("http_proxy", proxy_url)
        monkeypatch.delenv("NO_PROXY", raising=False)
        monkeypatch.delenv("no_proxy", raising=False)
        recorder.enqueue(200, _status())
        data_dir = tmp_path / "data"
        _write_token(data_dir, "api-token", API_TOKEN)
        code, out, err = _run(
            ["code", "status", "--project", "proj-1", "--url", url],
            data_dir=data_dir,
        )
    assert code == 0, err
    assert err == ""
    assert out.startswith("proj-1: /tmp/work/demo\n")
    assert len(recorder.requests) == 1
    assert proxy.requests == []


def test_code_help_lists_subcommands() -> None:
    out, err = _streams()

    code = cli.main(["code", "--help"], stdout=out, stderr=err)

    text = out.getvalue()
    assert code == 0
    assert err.getvalue() == ""
    for subcommand in ("register", "index", "sync", "status"):
        assert subcommand in text


def test_memory_output_from_server_strips_terminal_escape_sequences(
    server: tuple[Recorder, str], tmp_path: Path
) -> None:
    recorder, url = server
    data_dir = tmp_path / "data"
    _write_token(data_dir, "api-token", API_TOKEN)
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
                    "summary": "\x1b[31mDeploy\x1b[0m uses WAL",
                    "confidence": "HIGH",
                    "created_at": "2026-01-01T00:00:00+00:00",
                    "updated_at": "2026-01-02T00:00:00+00:00",
                    "project_id": "proj-1",
                }
            ],
        },
    )

    code, out, err = _run(
        ["memory", "list", "--project", "proj-1", "--url", url],
        data_dir=data_dir,
    )

    assert code == 0, err
    assert err == ""
    assert "\x1b" not in out
    assert out == "mem-1  ACTIVE  PROJECT_MEMORY  Deploy uses WAL\n"
