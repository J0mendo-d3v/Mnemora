"""`mnemora spend` subcommand parsing and rendering (W1, S2, S11, S13)."""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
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
from mnemora.spend.models import DEFAULT_SUMMARY_DAYS, MAX_SUMMARY_DAYS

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
    """Register the `spend` command on the root parser."""
    spend = subparsers.add_parser(
        "spend",
        help="show estimated and real token spending for a project",
        description=(
            "Show a bounded spending summary by source, day and reason code. "
            "Token figures are estimates from characters until the harness reports real usage."
        ),
    )
    _add_project(spend)
    spend.add_argument(
        "--days",
        type=int,
        default=DEFAULT_SUMMARY_DAYS,
        help=f"window in days, 1 to {MAX_SUMMARY_DAYS} (default: {DEFAULT_SUMMARY_DAYS})",
    )
    _add_json(spend)
    _add_url(spend)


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


def _object_field(payload: dict[str, object], field: str) -> dict[str, object]:
    value = payload.get(field)
    if isinstance(value, dict):
        return cast(dict[str, object], value)
    return {}


def _aggregate_rows(value: object) -> dict[str, dict[str, object]]:
    """Normalize a summary aggregate map or list into key -> row mappings."""
    rows: dict[str, dict[str, object]] = {}
    if isinstance(value, dict):
        for key, item in cast(dict[object, object], value).items():
            if isinstance(item, dict):
                rows[str(key)] = cast(dict[str, object], item)
    elif isinstance(value, list):
        for item in cast(list[object], value):
            if isinstance(item, dict):
                row = cast(dict[str, object], item)
                key = row.get("source", row.get("day", row.get("reason_code")))
                if key is not None:
                    rows[str(key)] = row
    return rows


def _aggregate_lines(title: str, value: object) -> list[str]:
    lines: list[str] = []
    entries = _aggregate_rows(value)
    lines.append(f"{title}:")
    if not entries:
        lines.append("  none")
        return lines
    for key in sorted(entries):
        data = entries[key]
        lines.append(
            f"  {_safe(key)}: estimated_tokens={_safe(data.get('estimated_tokens'))} "
            f"actual_tokens={_safe(data.get('actual_tokens'))}"
        )
    return lines


def _render_summary(stdout: TextIO, payload: object, *, days: int) -> None:
    summary = _require_object(payload, what="spend summary")
    estimate = _object_field(summary, "estimate")
    totals = _object_field(summary, "totals")
    print(
        f"project: {_safe(summary.get('project_id'))} (last {days} days)",
        file=stdout,
    )
    print(
        f"window: {_safe(summary.get('since'))} .. {_safe(summary.get('until'))}",
        file=stdout,
    )
    print(
        f"totals: entries={_safe(totals.get('entries'))} "
        f"estimated_tokens={_safe(totals.get('estimated_tokens'))} "
        f"actual_tokens={_safe(totals.get('actual_tokens'))} "
        f"({_safe(estimate.get('label'))}; "
        f"chars_per_token={_safe(estimate.get('chars_per_token'))})",
        file=stdout,
    )
    estimated_only = "yes" if summary.get("estimated_only") is True else "no"
    print(f"estimated only: {estimated_only}", file=stdout)
    for line in _aggregate_lines("by source", summary.get("by_source")):
        print(line, file=stdout)
    for line in _aggregate_lines("by day", summary.get("by_day")):
        print(line, file=stdout)
    for line in _aggregate_lines("by reason code", summary.get("by_reason_code")):
        print(line, file=stdout)
    refusals = _object_field(summary, "refusals")
    print(f"refusals: count={_safe(refusals.get('count'))}", file=stdout)
    by_code = _object_field(refusals, "by_code")
    for code in sorted(str(item) for item in by_code):
        print(f"  {_safe(code)}: {_safe(by_code[code])}", file=stdout)


def _parse_days(raw: object) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise CliConfigError("--days must be an integer")
    if raw < 1 or raw > MAX_SUMMARY_DAYS:
        raise CliConfigError(f"--days must be between 1 and {MAX_SUMMARY_DAYS}")
    return raw


def _spend_summary(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    project = resolve_project(cast(str | None, args.project), env=env)
    days = _parse_days(getattr(args, "days", DEFAULT_SUMMARY_DAYS))
    raw_url = getattr(args, "url", None)
    until = datetime.now(UTC).replace(microsecond=0)
    since = until - timedelta(days=days)
    payload = ApiClient(
        url=cast(str | None, raw_url),
        env=env,
        data_dir=data_dir,
    ).request(
        "GET",
        "/v1/spend/summary",
        query={
            "project_id": project,
            "since": since.isoformat(),
            "until": until.isoformat(),
        },
    )
    if bool(getattr(args, "json", False)):
        _emit_json(stdout, payload)
    else:
        _render_summary(stdout, payload, days=days)
    return _EXIT_OK


def run_command(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    stderr: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    """Dispatch one spend command and map failures to exit codes."""
    try:
        return _spend_summary(args, stdout=stdout, env=env, data_dir=data_dir)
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
