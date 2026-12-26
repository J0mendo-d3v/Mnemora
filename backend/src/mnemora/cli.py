"""Mnemora command-line interface: serve, setup, doctor and the HTTP command groups (S15)."""

from __future__ import annotations

import argparse
import contextlib
import errno
import http.client
import io
import json
import os
import secrets
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TextIO, cast

import mnemora
from mnemora import cli_audit, cli_code, cli_memory, cli_spend
from mnemora.cli_http import sanitize_terminal_stream_text
from mnemora.config.settings import API_TOKEN_FILENAME, HUMAN_TOKEN_FILENAME

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
DEFAULT_PI_SOURCE = "git:github.com/J0mendo-d3v/Mnemora"
_PI_EXECUTABLE = "pi"
_HEALTH_TIMEOUT_SECONDS = 1.5
_EXIT_OK = 0
_EXIT_FAILURE = 1
_EXIT_USAGE = 2

ServeEntry = Callable[[Sequence[str] | None], int]
Which = Callable[[str], str | None]
RunCommand = Callable[[Sequence[str]], int]
ProbePort = Callable[[str, int], tuple[str, str]]


class PiSettingsError(Exception):
    """Raised when the Pi settings file cannot be read or parsed."""


class _SanitizingWriter(io.TextIOBase):
    """Strip terminal escape sequences from CLI output without touching line breaks."""

    def __init__(self, stream: TextIO) -> None:
        self._stream = stream

    def writable(self) -> bool:
        return True

    def write(self, text: str) -> int:
        self._stream.write(sanitize_terminal_stream_text(text))
        return len(text)

    def flush(self) -> None:
        self._stream.flush()


def default_settings_path() -> Path:
    """Return `~/.pi/agent/settings.json`, honoring HOME via expanduser."""
    return Path(os.path.expanduser("~/.pi/agent/settings.json"))


def default_data_dir() -> Path:
    """Return `~/.local/share/mnemora`, honoring HOME via expanduser."""
    return Path(os.path.expanduser("~/.local/share/mnemora"))


def _installed_version() -> str:
    return mnemora.__version__


def _load_pi_settings(path: Path) -> Mapping[str, object] | None:
    """Read Pi settings, returning None when absent and raising on bad input."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        detail = exc.strerror or "I/O error"
        raise PiSettingsError(f"cannot read Pi settings file {path}: {detail}") from exc
    try:
        raw: object = json.loads(text)
    except ValueError as exc:
        raise PiSettingsError(f"Pi settings file {path} is not valid JSON") from exc
    if not isinstance(raw, dict):
        raise PiSettingsError(f"Pi settings file {path} must contain a JSON object")
    return cast(Mapping[str, object], raw)


def _matching_package_source(entry: object) -> str | None:
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict):
        source = cast(dict[str, object], entry).get("source")
        if isinstance(source, str):
            return source
    return None


def _canonical_local_path(value: str) -> str | None:
    raw = value.strip()
    if not raw or raw.startswith("git:") or "://" in raw or raw.startswith("git@"):
        return None
    normalized = raw.replace("\\", "/").rstrip("/")
    first = normalized.split("/", 1)[0]
    is_path_prefix = normalized.startswith(("/", "./", "../", "~")) or first in {".", ".."}
    if not (is_path_prefix or "." not in first):
        return None
    return str(Path(raw).expanduser().resolve()).replace("\\", "/")


def _normalize_source(value: str) -> str:
    local = _canonical_local_path(value)
    if local is not None:
        return local
    ref = value.strip().replace("\\", "/")
    if ref.startswith("git:"):
        ref = ref[len("git:") :]
    lowered = ref.lower()
    for prefix in ("https://", "ssh://git@"):
        if lowered.startswith(prefix):
            ref = ref[len(prefix) :]
            break
    else:
        if ref.startswith("git@"):
            host, sep, path = ref[len("git@") :].partition(":")
            ref = f"{host}/{path}" if sep else host
    ref = ref.rstrip("/")
    if ref.lower().endswith(".git"):
        ref = ref[: -len(".git")]
    return ref.rstrip("/").lower()


def _matches_registration(entry: str, source: str) -> bool:
    return _normalize_source(entry) == _normalize_source(source)


def _is_local_checkout(entry: str) -> bool:
    local = _canonical_local_path(entry)
    if local is None:
        return False
    return local.rstrip("/").lower().endswith("integrations/pi-adapter")


def _registration_state(settings: Mapping[str, object] | None, source: str) -> str:
    """Return 'registered', 'local-checkout' or 'none' for the requested source."""
    if settings is None:
        return "none"
    packages = settings.get("packages")
    if not isinstance(packages, list):
        return "none"
    candidates: list[str] = []
    for entry in cast(list[object], packages):
        candidate = _matching_package_source(entry)
        if candidate is not None:
            candidates.append(candidate)
    if any(_matches_registration(candidate, source) for candidate in candidates):
        return "registered"
    if _matches_registration(DEFAULT_PI_SOURCE, source) and any(
        _is_local_checkout(candidate) for candidate in candidates
    ):
        return "local-checkout"
    return "none"


def _is_adapter_registered(settings: Mapping[str, object] | None, source: str) -> bool:
    return _registration_state(settings, source) != "none"


def _run_subprocess(argv: Sequence[str]) -> int:
    completed = subprocess.run(list(argv), check=False, shell=False)
    return int(completed.returncode)


def _ensure_local_token(data_dir: Path, filename: str) -> Path:
    """Create an owner-only local token once when none exists."""
    token_path = data_dir / filename
    if token_path.exists():
        return token_path
    if not data_dir.exists():
        data_dir.mkdir(parents=True, mode=0o700)
        os.chmod(data_dir, 0o700)
    token = secrets.token_urlsafe(32)
    try:
        fd = os.open(token_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return token_path
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        os.fchmod(handle.fileno(), 0o600)
        handle.write(token + "\n")
    return token_path


def _ensure_local_api_token(data_dir: Path) -> Path:
    """Create an owner-only local API token once when none exists."""
    return _ensure_local_token(data_dir, API_TOKEN_FILENAME)


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_mnemora_health_body(body: bytes) -> bool:
    try:
        decoded: object = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return False
    if not isinstance(decoded, dict):
        return False
    payload = cast(dict[str, object], decoded)
    return (
        payload.get("status") == "ok"
        and isinstance(payload.get("version"), str)
        and _is_number(payload.get("uptime_seconds"))
    )


def probe_health_port(
    host: str, port: int, *, timeout: float = _HEALTH_TIMEOUT_SECONDS
) -> tuple[str, str]:
    """Classify a loopback port as free, serving Mnemora /health, or other."""
    connection = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        connection.request("GET", "/health")
        response = connection.getresponse()
        status = response.status
        body = response.read(65536)
    except ConnectionRefusedError:
        return "free", f"{host}:{port} is free"
    except TimeoutError:
        return "other", f"timed out probing {host}:{port}/health"
    except http.client.HTTPException as exc:
        return "other", f"invalid HTTP response from {host}:{port}/health: {type(exc).__name__}"
    except OSError as exc:
        if exc.errno == errno.ECONNREFUSED:
            return "free", f"{host}:{port} is free"
        detail = exc.strerror or str(exc)
        return "other", f"cannot probe {host}:{port}/health: {detail}"
    finally:
        connection.close()
    if status == 200 and _is_mnemora_health_body(body):
        return "mnemora", f"{host}:{port} is serving Mnemora /health"
    return "other", f"{host}:{port} is in use by a service that is not Mnemora /health"


def _check_data_dir(path: Path) -> tuple[bool, str]:
    if path.exists():
        if not path.is_dir():
            return False, f"{path} exists but is not a directory"
        if not os.access(path, os.W_OK | os.X_OK):
            return False, f"{path} is not writable"
        return True, f"{path} is writable"
    ancestor = path.parent
    while not ancestor.exists() and ancestor != ancestor.parent:
        ancestor = ancestor.parent
    if not ancestor.is_dir():
        return False, f"cannot create {path}: {ancestor} is not a directory"
    if not os.access(ancestor, os.W_OK | os.X_OK):
        return False, f"cannot create {path}: {ancestor} is not writable"
    return True, f"{path} is creatable"


def _report(stdout: TextIO, label: str, detail: str, *, ok: bool) -> None:
    marker = "OK  " if ok else "FAIL"
    print(f"{marker} {label}: {detail}", file=stdout)


def build_parser() -> argparse.ArgumentParser:
    """Build the `mnemora` argument parser."""
    parser = argparse.ArgumentParser(
        prog="mnemora",
        description="Mnemora command-line interface.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"mnemora {mnemora.__version__}",
        help="print the installed Mnemora version and exit",
    )
    parser.add_argument(
        "--url",
        default=None,
        help="Mnemora backend base URL (default: MNEMORA_URL or http://127.0.0.1:8000)",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("version", help="print the installed Mnemora version")

    serve = subparsers.add_parser("serve", help="run the Mnemora backend")
    serve.add_argument("--host", default=DEFAULT_HOST, help="bind host (default: 127.0.0.1)")
    serve.add_argument("--port", type=int, default=DEFAULT_PORT, help="bind port (default: 8000)")

    setup = subparsers.add_parser("setup", help="configure integrations")
    setup_subparsers = setup.add_subparsers(dest="setup_target", required=True)
    setup_pi = setup_subparsers.add_parser("pi", help="register the Mnemora Pi adapter")
    setup_pi.add_argument(
        "--source",
        default=DEFAULT_PI_SOURCE,
        help=f"Pi package source (default: {DEFAULT_PI_SOURCE})",
    )
    setup_pi.add_argument(
        "--dry-run",
        action="store_true",
        help="print the pi install command without running it",
    )

    subparsers.add_parser("doctor", help="run read-only installation checks")
    cli_memory.add_subcommands(subparsers)
    cli_code.add_subcommands(subparsers)
    cli_spend.add_subcommands(subparsers)
    cli_audit.add_subcommands(subparsers)
    return parser


def _cmd_version(stdout: TextIO) -> int:
    print(f"mnemora {_installed_version()}", file=stdout)
    return _EXIT_OK


def _cmd_serve(args: argparse.Namespace, *, serve_entry: ServeEntry) -> int:
    return serve_entry(["--host", str(args.host), "--port", str(args.port)])


def _cmd_setup_pi(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    stderr: TextIO,
    which: Which,
    run_command: RunCommand,
    settings_path: Path,
    data_dir: Path,
) -> int:
    source = str(args.source)
    if bool(args.dry_run):
        print(shlex.join([_PI_EXECUTABLE, "install", source]), file=stdout)
        return _EXIT_OK

    for env_name, filename, label in (
        ("MNEMORA_API_TOKEN", API_TOKEN_FILENAME, "API"),
        ("MNEMORA_HUMAN_TOKEN", HUMAN_TOKEN_FILENAME, "human"),
    ):
        if os.environ.get(env_name) is not None:
            continue
        try:
            _ensure_local_token(data_dir, filename)
        except OSError as exc:
            detail = exc.strerror or str(exc)
            print(
                f"mnemora setup pi: cannot create local {label} token in {data_dir}: {detail}",
                file=stderr,
            )
            return _EXIT_FAILURE

    try:
        settings = _load_pi_settings(settings_path)
    except PiSettingsError as exc:
        print(f"mnemora setup pi: {exc}", file=stderr)
        return _EXIT_FAILURE
    state = _registration_state(settings, source)
    if state != "none":
        if state == "local-checkout":
            print(
                "already registered: local checkout integrations/pi-adapter is registered",
                file=stdout,
            )
        else:
            print("already registered", file=stdout)
        return _EXIT_OK

    if which(_PI_EXECUTABLE) is None:
        print(
            "mnemora setup pi: pi executable not found on PATH; install Pi and ensure "
            "`pi` is on PATH, then re-run `mnemora setup pi`",
            file=stderr,
        )
        return _EXIT_FAILURE

    return run_command([_PI_EXECUTABLE, "install", source])


def _cmd_doctor(
    *,
    stdout: TextIO,
    which: Which,
    probe_port: ProbePort,
    settings_path: Path,
    data_dir: Path,
) -> int:
    print(f"mnemora {_installed_version()}", file=stdout)
    failures = 0

    pi_path = which(_PI_EXECUTABLE)
    if pi_path is not None:
        _report(stdout, "pi", f"found at {pi_path}", ok=True)
    else:
        failures += 1
        _report(
            stdout,
            "pi",
            "not found on PATH (install Pi, then run: mnemora setup pi)",
            ok=False,
        )

    try:
        settings = _load_pi_settings(settings_path)
    except PiSettingsError as exc:
        failures += 1
        _report(stdout, "pi-registration", str(exc), ok=False)
    else:
        if settings is None:
            failures += 1
            _report(
                stdout,
                "pi-registration",
                f"not registered ({settings_path} not found; run: mnemora setup pi)",
                ok=False,
            )
        elif _is_adapter_registered(settings, DEFAULT_PI_SOURCE):
            _report(stdout, "pi-registration", f"registered in {settings_path}", ok=True)
        else:
            failures += 1
            _report(
                stdout,
                "pi-registration",
                f"not registered in {settings_path} (run: mnemora setup pi)",
                ok=False,
            )

    status, detail = probe_port(DEFAULT_HOST, DEFAULT_PORT)
    if status in {"free", "mnemora"}:
        _report(stdout, "port", detail, ok=True)
    else:
        failures += 1
        _report(stdout, "port", detail, ok=False)

    data_ok, data_detail = _check_data_dir(data_dir)
    if data_ok:
        _report(stdout, "data-dir", data_detail, ok=True)
    else:
        failures += 1
        _report(stdout, "data-dir", data_detail, ok=False)

    return _EXIT_FAILURE if failures else _EXIT_OK


def main(
    argv: Sequence[str] | None = None,
    *,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    stdin: TextIO | None = None,
    serve_entry: ServeEntry | None = None,
    which: Which | None = None,
    run_command: RunCommand | None = None,
    probe_port: ProbePort | None = None,
    settings_path: Path | None = None,
    data_dir: Path | None = None,
) -> int:
    """Run the CLI and return the process exit code."""
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr
    inp = sys.stdin if stdin is None else stdin
    parser = build_parser()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            args = parser.parse_args(argv)
    except SystemExit as exc:
        if isinstance(exc.code, int):
            return exc.code
        return _EXIT_FAILURE if exc.code else _EXIT_OK

    if (
        args.command not in {"memory", "proposals", "reflect", "code", "spend", "audit"}
        and args.url is not None
    ):
        print(
            "mnemora: --url is only supported by the memory, proposals, reflect, code, spend "
            "and audit commands",
            file=err,
        )
        return _EXIT_USAGE
    if args.command in {"memory", "proposals", "reflect"}:
        resolved_data = default_data_dir() if data_dir is None else data_dir
        return cli_memory.run_command(
            args,
            stdout=cast(TextIO, _SanitizingWriter(out)),
            stderr=cast(TextIO, _SanitizingWriter(err)),
            stdin=inp,
            data_dir=resolved_data,
        )
    if args.command == "code":
        resolved_data = default_data_dir() if data_dir is None else data_dir
        return cli_code.run_command(
            args,
            stdout=cast(TextIO, _SanitizingWriter(out)),
            stderr=cast(TextIO, _SanitizingWriter(err)),
            env=os.environ,
            data_dir=resolved_data,
        )
    if args.command == "spend":
        resolved_data = default_data_dir() if data_dir is None else data_dir
        return cli_spend.run_command(
            args,
            stdout=cast(TextIO, _SanitizingWriter(out)),
            stderr=cast(TextIO, _SanitizingWriter(err)),
            env=os.environ,
            data_dir=resolved_data,
        )
    if args.command == "audit":
        resolved_data = default_data_dir() if data_dir is None else data_dir
        return cli_audit.run_command(
            args,
            stdout=cast(TextIO, _SanitizingWriter(out)),
            stderr=cast(TextIO, _SanitizingWriter(err)),
            env=os.environ,
            data_dir=resolved_data,
        )
    if args.command == "version":
        return _cmd_version(out)
    if args.command == "serve":
        if serve_entry is None:
            from mnemora.serve import main as serve_main

            serve_entry = serve_main
        return _cmd_serve(args, serve_entry=serve_entry)
    if args.command == "setup":
        if which is None:
            which = shutil.which
        if run_command is None:
            run_command = _run_subprocess
        resolved_settings = default_settings_path() if settings_path is None else settings_path
        resolved_data = default_data_dir() if data_dir is None else data_dir
        return _cmd_setup_pi(
            args,
            stdout=out,
            stderr=err,
            which=which,
            run_command=run_command,
            settings_path=resolved_settings,
            data_dir=resolved_data,
        )
    if args.command == "doctor":
        if which is None:
            which = shutil.which
        if probe_port is None:
            probe_port = probe_health_port
        resolved_settings = default_settings_path() if settings_path is None else settings_path
        resolved_data = default_data_dir() if data_dir is None else data_dir
        return _cmd_doctor(
            stdout=out,
            which=which,
            probe_port=probe_port,
            settings_path=resolved_settings,
            data_dir=resolved_data,
        )

    print(f"mnemora: unsupported command: {args.command}", file=err)
    return _EXIT_USAGE


if __name__ == "__main__":
    raise SystemExit(main())
