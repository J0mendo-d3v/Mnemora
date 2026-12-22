"""Tests for the bind-first `mnemora.serve` entrypoint (S12)."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from mnemora.serve import EXIT_PORT_IN_USE, is_loopback_bind_host

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _serve_env(database_path: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["MNEMORA_DATABASE_PATH"] = str(database_path)
    for name in (
        "MNEMORA_API_TOKEN",
        "MNEMORA_IDLE_SHUTDOWN_SECONDS",
        "MNEMORA_TENANT_ID",
    ):
        env.pop(name, None)
    return env


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as candidate:
        candidate.bind(("127.0.0.1", 0))
        return int(candidate.getsockname()[1])


def test_serve_exits_with_distinct_code_when_port_is_busy_without_touching_db(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "never-created.db"
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = int(listener.getsockname()[1])
    try:
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "mnemora.serve",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=BACKEND_ROOT,
            env=_serve_env(database_path),
            capture_output=True,
            text=True,
            timeout=20,
        )
    finally:
        listener.close()

    assert completed.returncode == EXIT_PORT_IN_USE
    stderr_lines = [line for line in completed.stderr.splitlines() if line.strip()]
    assert len(stderr_lines) == 1
    assert "in use" in stderr_lines[0].lower()
    assert not database_path.exists()
    assert "database.migrated" not in completed.stdout


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("127.0.0.1", True),
        ("127.0.0.2", True),
        ("::1", True),
        ("localhost", True),
        ("0.0.0.0", False),
        ("::", False),
        ("192.168.1.10", False),
        ("example.com", False),
        ("", False),
    ],
)
def test_loopback_bind_host_classification(host: str, expected: bool) -> None:
    assert is_loopback_bind_host(host) is expected


def test_serve_refuses_non_loopback_bind_without_token_before_touching_db(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "refused.db"
    port = _free_port()
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "mnemora.serve",
            "--host",
            "0.0.0.0",
            "--port",
            str(port),
        ],
        cwd=BACKEND_ROOT,
        env=_serve_env(database_path),
        capture_output=True,
        text=True,
        timeout=20,
    )

    assert completed.returncode == 1
    stderr_lines = [line for line in completed.stderr.splitlines() if line.strip()]
    assert len(stderr_lines) == 1
    assert "non-loopback" in stderr_lines[0]
    assert "MNEMORA_API_TOKEN" in stderr_lines[0]
    assert not database_path.exists()
    assert "database.migrated" not in completed.stdout


def test_serve_normal_start_serves_health(tmp_path: Path) -> None:
    database_path = tmp_path / "serve.db"
    port = _free_port()
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "mnemora.serve",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=BACKEND_ROOT,
        env=_serve_env(database_path),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        response: httpx.Response | None = None
        deadline = time.monotonic() + 15.0
        with httpx.Client(timeout=0.5) as client:
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    stdout, stderr = process.communicate()
                    pytest.fail(
                        f"serve exited early with {process.returncode}: {stdout!r} {stderr!r}"
                    )
                try:
                    response = client.get(f"http://127.0.0.1:{port}/health")
                except httpx.HTTPError:
                    pass
                else:
                    if response.status_code == 200:
                        break
                time.sleep(0.05)
        assert response is not None
        assert response.status_code == 200
        assert response.json()["status"] == "ok"
        assert database_path.exists()
    finally:
        process.terminate()
        try:
            process.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5.0)


def test_serve_starts_non_loopback_bind_with_token(tmp_path: Path) -> None:
    database_path = tmp_path / "serve-token.db"
    port = _free_port()
    env = _serve_env(database_path)
    env["MNEMORA_API_TOKEN"] = "fixture-token-123456"
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "mnemora.serve",
            "--host",
            "0.0.0.0",
            "--port",
            str(port),
        ],
        cwd=BACKEND_ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        response: httpx.Response | None = None
        deadline = time.monotonic() + 15.0
        with httpx.Client(timeout=0.5) as client:
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    stdout, stderr = process.communicate()
                    pytest.fail(
                        f"serve exited early with {process.returncode}: {stdout!r} {stderr!r}"
                    )
                try:
                    response = client.get(f"http://127.0.0.1:{port}/health")
                except httpx.HTTPError:
                    pass
                else:
                    if response.status_code == 200:
                        break
                time.sleep(0.05)
        assert response is not None
        assert response.status_code == 200
        assert response.json()["status"] == "ok"
        assert database_path.exists()
    finally:
        process.terminate()
        try:
            process.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5.0)


def test_serve_exits_with_invalid_configuration_before_touching_db(tmp_path: Path) -> None:
    database_path = tmp_path / "invalid-config.db"
    port = _free_port()
    env = _serve_env(database_path)
    env["MNEMORA_API_TOKEN"] = ""
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "mnemora.serve",
            "--host",
            "0.0.0.0",
            "--port",
            str(port),
        ],
        cwd=BACKEND_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )

    assert completed.returncode == 1
    assert "invalid configuration" in completed.stderr
    assert "MNEMORA_API_TOKEN" in completed.stderr
    assert not database_path.exists()
    assert "database.migrated" not in completed.stdout
