"""`mnemora code` subcommand parsing and rendering (S5)."""

from __future__ import annotations

import argparse
import json
import urllib.parse
from collections.abc import Mapping
from pathlib import Path
from typing import Any, TextIO, cast

from mnemora.cli_http import (
    ApiClient,
    CliConfigError,
    CliConnectionError,
    CliHttpError,
    resolve_project,
    sanitize_terminal_text,
)

_EXIT_OK = 0
_EXIT_FAILURE = 1
_EXIT_CONNECTION = 2
_URL_HELP = "Mnemora backend base URL (default: MNEMORA_URL or http://127.0.0.1:8000)"


def _add_url(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--url", default=argparse.SUPPRESS, help=_URL_HELP)


def _add_json(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="print the backend JSON response")


def _add_project(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--project",
        default=None,
        help="project id (default: MNEMORA_PROJECT_ID; required when unset)",
    )


def add_subcommands(subparsers: Any) -> None:
    """Register the `code` command group on the root parser."""
    code = subparsers.add_parser(
        "code",
        help="register a code project and manage its index",
        description="Register an authorized project root and run index, sync or status over HTTP.",
    )
    code_sub = code.add_subparsers(dest="code_command")

    register = code_sub.add_parser("register", help="register or update a project root")
    register.add_argument("root", nargs="?", help="absolute path of the project root to authorize")
    _add_project(register)
    register.add_argument(
        "--language",
        dest="languages",
        action="append",
        default=None,
        help=(
            "language to index (repeatable: python, typescript, tsx, javascript, jsx; "
            "default: all discovered)"
        ),
    )
    register.add_argument(
        "--extra-ignore",
        dest="extra_ignores",
        action="append",
        default=None,
        help="extra discovery ignore pattern (repeatable)",
    )
    _add_json(register)
    _add_url(register)

    for action, help_text in (
        ("index", "rebuild the registered project index"),
        ("sync", "incrementally sync the registered project index"),
    ):
        parser = code_sub.add_parser(action, help=help_text)
        _add_project(parser)
        _add_json(parser)
        _add_url(parser)

    status = code_sub.add_parser("status", help="show index freshness and the last run")
    _add_project(status)
    _add_json(status)
    _add_url(status)


def _require_value(value: str | None, *, name: str) -> str:
    if value is None or not value.strip():
        raise CliConfigError(f"{name} is required")
    return value


def _require_object(payload: object, *, what: str) -> dict[str, object]:
    if not isinstance(payload, dict):
        raise CliConfigError(f"unexpected {what} response from backend")
    return cast(dict[str, object], payload)


def _safe(value: object) -> str:
    return sanitize_terminal_text(value)


def _sanitize_json_value(value: object) -> object:
    if isinstance(value, str):
        return sanitize_terminal_text(value)
    if isinstance(value, list):
        return [_sanitize_json_value(item) for item in cast(list[object], value)]
    if isinstance(value, dict):
        return {
            sanitize_terminal_text(key): _sanitize_json_value(item)
            for key, item in cast(dict[object, object], value).items()
        }
    return value


def _emit_json(stdout: TextIO, payload: object) -> None:
    print(
        json.dumps(_sanitize_json_value(payload), ensure_ascii=False, sort_keys=True),
        file=stdout,
    )


def _client(args: argparse.Namespace, *, env: Mapping[str, str], data_dir: Path) -> ApiClient:
    raw_url = getattr(args, "url", None)
    return ApiClient(
        url=cast(str | None, raw_url),
        env=env,
        data_dir=data_dir,
    )


def _code_path(project: str, suffix: str = "") -> str:
    quoted = urllib.parse.quote(project, safe="")
    return f"/v1/projects/{quoted}/code{suffix}"


def _labels(value: object) -> str:
    if not isinstance(value, list):
        return "none"
    labels = [_safe(item) for item in cast(list[object], value)]
    return ", ".join(labels) if labels else "none"


def _freshness_line(freshness: object) -> str:
    data = cast(dict[str, object], freshness) if isinstance(freshness, dict) else {}
    status = _safe(data.get("status")) or "unknown"
    current = "current" if data.get("is_current") is True else "not current"
    return f"{status} ({current})"


def _object_field(payload: dict[str, object], field: str) -> dict[str, object]:
    value = payload.get(field)
    if isinstance(value, dict):
        return cast(dict[str, object], value)
    return {}


def _render_registration(stdout: TextIO, payload: object) -> None:
    project = _require_object(payload, what="project registration")
    print(
        f"registered {_safe(project.get('project_id'))}: {_safe(project.get('canonical_root'))}",
        file=stdout,
    )
    print(f"languages: {_labels(project.get('languages'))}", file=stdout)
    print(f"extra ignores: {_labels(project.get('extra_ignores'))}", file=stdout)
    print(f"freshness: {_freshness_line(project.get('freshness'))}", file=stdout)


def _render_run(stdout: TextIO, payload: object) -> None:
    run = _require_object(payload, what="code run")
    print(
        f"run {_safe(run.get('run_id'))}: {_safe(run.get('kind'))} {_safe(run.get('status'))}",
        file=stdout,
    )
    counts = _object_field(run, "counts")
    print(
        f"files: discovered={_safe(counts.get('discovered'))} "
        f"created={_safe(counts.get('created'))} "
        f"modified={_safe(counts.get('modified'))} "
        f"deleted={_safe(counts.get('deleted'))} "
        f"unchanged={_safe(counts.get('unchanged'))} "
        f"moved={_safe(counts.get('moved'))} "
        f"skipped={_safe(counts.get('skipped'))} "
        f"errors={_safe(counts.get('errors'))}",
        file=stdout,
    )
    print(
        f"graph: symbols={_safe(counts.get('symbols'))} "
        f"edges={_safe(counts.get('edges'))} "
        f"unresolved={_safe(counts.get('unresolved'))}",
        file=stdout,
    )
    print(f"freshness: {_freshness_line(run.get('freshness'))}", file=stdout)
    error_summary = run.get("error_summary")
    if isinstance(error_summary, str) and error_summary:
        print(f"error summary: {_safe(error_summary)}", file=stdout)


def _render_status(stdout: TextIO, payload: object) -> None:
    status = _require_object(payload, what="code status")
    print(
        f"{_safe(status.get('project_id'))}: {_safe(status.get('canonical_root'))}",
        file=stdout,
    )
    print(f"languages: {_labels(status.get('languages'))}", file=stdout)
    print(f"extra ignores: {_labels(status.get('extra_ignores'))}", file=stdout)
    freshness = _object_field(status, "freshness")
    print(f"freshness: {_freshness_line(freshness)}", file=stdout)
    print(
        f"files: created={_safe(freshness.get('created'))} "
        f"modified={_safe(freshness.get('modified'))} "
        f"deleted={_safe(freshness.get('deleted'))} "
        f"unchanged={_safe(freshness.get('unchanged'))} "
        f"skipped={_safe(freshness.get('skipped'))} "
        f"parse_errors={_safe(freshness.get('parse_errors'))}",
        file=stdout,
    )
    reasons = freshness.get("reasons")
    if isinstance(reasons, list) and reasons:
        print(f"reasons: {_labels(reasons)}", file=stdout)
    last_run_value = status.get("last_run")
    if isinstance(last_run_value, dict):
        last_run = cast(dict[str, object], last_run_value)
        print(
            f"last run: {_safe(last_run.get('run_id'))} "
            f"({_safe(last_run.get('kind'))}) {_safe(last_run.get('status'))}",
            file=stdout,
        )
    else:
        print("last run: none", file=stdout)


def _code_register(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    root = _require_value(cast(str | None, args.root), name="root")
    project = resolve_project(cast(str | None, args.project), env=env)
    body: dict[str, object] = {"root": root}
    languages = cast(list[str] | None, args.languages)
    if languages is not None:
        body["languages"] = list(languages)
    extra_ignores = cast(list[str] | None, args.extra_ignores)
    if extra_ignores is not None:
        body["extra_ignores"] = list(extra_ignores)
    payload = _client(args, env=env, data_dir=data_dir).request(
        "PUT", _code_path(project), body=body
    )
    if bool(args.json):
        _emit_json(stdout, payload)
    else:
        _render_registration(stdout, payload)
    return _EXIT_OK


def _code_run(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    project = resolve_project(cast(str | None, args.project), env=env)
    action = str(args.code_command)
    payload = _client(args, env=env, data_dir=data_dir).request(
        "POST", _code_path(project, f"/{action}")
    )
    if bool(args.json):
        _emit_json(stdout, payload)
    else:
        _render_run(stdout, payload)
    return _EXIT_OK


def _code_status(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    project = resolve_project(cast(str | None, args.project), env=env)
    payload = _client(args, env=env, data_dir=data_dir).request(
        "GET", _code_path(project, "/status")
    )
    if bool(args.json):
        _emit_json(stdout, payload)
    else:
        _render_status(stdout, payload)
    return _EXIT_OK


def run_command(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    stderr: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    """Dispatch one code command and map failures to exit codes."""
    try:
        subcommand = getattr(args, "code_command", None)
        if subcommand is None:
            raise CliConfigError("code requires a subcommand")
        if subcommand == "register":
            return _code_register(args, stdout=stdout, env=env, data_dir=data_dir)
        if subcommand in {"index", "sync"}:
            return _code_run(args, stdout=stdout, env=env, data_dir=data_dir)
        if subcommand == "status":
            return _code_status(args, stdout=stdout, env=env, data_dir=data_dir)
        raise CliConfigError(f"unsupported code command: {subcommand}")
    except CliConfigError as exc:
        print(f"mnemora: {sanitize_terminal_text(exc)}", file=stderr)
        return _EXIT_FAILURE
    except CliHttpError as exc:
        print(
            f"mnemora: HTTP {exc.status}: {sanitize_terminal_text(exc.detail)}",
            file=stderr,
        )
        return _EXIT_FAILURE
    except CliConnectionError as exc:
        print(f"mnemora: {sanitize_terminal_text(exc)}", file=stderr)
        return _EXIT_CONNECTION


__all__ = ["add_subcommands", "run_command"]
