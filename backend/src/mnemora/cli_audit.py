"""`mnemora audit` subcommand parsing and rendering (P1, S2, S9, S13, S19)."""

from __future__ import annotations

import argparse
import json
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
from mnemora.process_audit.enums import (
    FindingClass,
    FindingSeverity,
    FindingStatus,
)
from mnemora.process_audit.models import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE

_EXIT_OK = 0
_EXIT_FAILURE = 1
_EXIT_CONNECTION = 2
_URL_HELP = "Mnemora backend base URL (default: MNEMORA_URL or http://127.0.0.1:8000)"
_FINDINGS_PATH = "/v1/audit/process/findings"
_PENDING_PATH = "/v1/audit/process/pending"
_STATS_PATH = "/v1/audit/process/stats"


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
    """Register the `audit` command group on the root parser."""
    audit = subparsers.add_parser(
        "audit",
        help="inspect process auditor findings, pending items and rule statistics",
        description=(
            "Inspect the process auditor ledger: findings, acknowledgment and waiver "
            "transitions, the pending register and per-rule measurement counts. "
            "The auditor only warns; it never blocks a write."
        ),
    )
    audit_subparsers = audit.add_subparsers(dest="audit_command", required=True)

    list_parser = audit_subparsers.add_parser(
        "list", help="list a project's findings with optional filters"
    )
    _add_project(list_parser)
    list_parser.add_argument(
        "--status",
        choices=[status.value for status in FindingStatus],
        default=None,
        help="filter findings by lifecycle status",
    )
    list_parser.add_argument("--rule", default=None, help="filter findings by rule id")
    list_parser.add_argument(
        "--severity",
        choices=[severity.value for severity in FindingSeverity],
        default=None,
        help="filter findings by severity",
    )
    list_parser.add_argument(
        "--finding-class",
        choices=[item.value for item in FindingClass],
        default=None,
        help="filter findings by finding class",
    )
    list_parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_PAGE_SIZE,
        help=f"page size, 1 to {MAX_PAGE_SIZE} (default: {DEFAULT_PAGE_SIZE})",
    )
    _add_json(list_parser)
    _add_url(list_parser)

    show_parser = audit_subparsers.add_parser("show", help="show one finding by id")
    show_parser.add_argument("finding_id", help="finding id")
    _add_project(show_parser)
    _add_json(show_parser)
    _add_url(show_parser)

    ack_parser = audit_subparsers.add_parser(
        "ack", help="acknowledge one finding so it stays quiet"
    )
    ack_parser.add_argument("finding_id", help="finding id")
    _add_project(ack_parser)
    ack_parser.add_argument("--reason", default="", help="optional acknowledgment reason")
    ack_parser.add_argument(
        "--actor",
        choices=["person", "orchestrator", "check"],
        default="person",
        help="actor kind recorded with the transition (default: person)",
    )
    _add_json(ack_parser)
    _add_url(ack_parser)

    waive_parser = audit_subparsers.add_parser(
        "waive", help="waive one finding as a person, with a reason"
    )
    waive_parser.add_argument("finding_id", help="finding id")
    _add_project(waive_parser)
    waive_parser.add_argument("--reason", required=True, help="waiver reason")
    _add_json(waive_parser)
    _add_url(waive_parser)

    close_parser = audit_subparsers.add_parser(
        "close", help="close one pending item citing a commit or a record"
    )
    close_parser.add_argument("pending_id", help="pending item id")
    _add_project(close_parser)
    close_parser.add_argument("--ref", required=True, help="closure reference identifier")
    _add_json(close_parser)
    _add_url(close_parser)

    pending_parser = audit_subparsers.add_parser(
        "pending", help="list pending register items due for display"
    )
    _add_project(pending_parser)
    _add_json(pending_parser)
    _add_url(pending_parser)

    stats_parser = audit_subparsers.add_parser("stats", help="show per-rule measurement counts")
    _add_project(stats_parser)
    stats_parser.add_argument("--rule", default=None, help="filter statistics by rule id")
    _add_json(stats_parser)
    _add_url(stats_parser)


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


def _finding_rows(payload: dict[str, object]) -> list[dict[str, object]]:
    items = payload.get("findings")
    if not isinstance(items, list):
        return []
    return [
        cast(dict[str, object], item)
        for item in cast(list[object], items)
        if isinstance(item, dict)
    ]


def _pending_rows(payload: dict[str, object], field: str) -> list[dict[str, object]]:
    items = payload.get(field)
    if not isinstance(items, list):
        return []
    return [
        cast(dict[str, object], item)
        for item in cast(list[object], items)
        if isinstance(item, dict)
    ]


def _render_finding_line(finding: dict[str, object]) -> str:
    return (
        f"  {_safe(finding.get('finding_id'))} "
        f"{_safe(finding.get('severity'))} {_safe(finding.get('status'))} "
        f"{_safe(finding.get('rule_id'))} at {_safe(finding.get('location'))} "
        f"(shown={_safe(finding.get('shown_count'))} "
        f"repeats={_safe(finding.get('repeat_count'))})"
    )


def _render_findings(stdout: TextIO, payload: object) -> None:
    body = _require_object(payload, what="findings")
    findings = _finding_rows(body)
    truncated = "yes" if body.get("truncated") is True else "no"
    print(
        f"project: {_safe(body.get('project_id'))} total={_safe(body.get('total'))} "
        f"returned={len(findings)} truncated={truncated}",
        file=stdout,
    )
    if not findings:
        print("  none", file=stdout)
        return
    for finding in findings:
        print(_render_finding_line(finding), file=stdout)


def _render_finding_detail(stdout: TextIO, finding: dict[str, object]) -> None:
    print(f"finding: {_safe(finding.get('finding_id'))}", file=stdout)
    print(
        f"rule: {_safe(finding.get('rule_id'))} at {_safe(finding.get('location'))}",
        file=stdout,
    )
    print(
        f"severity: {_safe(finding.get('severity'))} "
        f"confidence: {_safe(finding.get('confidence'))} "
        f"class: {_safe(finding.get('finding_class'))}",
        file=stdout,
    )
    reverted = "yes" if finding.get("reverted") is True else "no"
    print(
        f"status: {_safe(finding.get('status'))} shown={_safe(finding.get('shown_count'))} "
        f"repeats={_safe(finding.get('repeat_count'))} reverted={reverted}",
        file=stdout,
    )
    specs = finding.get("specification_ids")
    if isinstance(specs, list):
        rendered = ", ".join(_safe(item) for item in cast(list[object], specs))
    else:
        rendered = ""
    print(f"specifications: {rendered or 'none'}", file=stdout)
    refs = finding.get("evidence_refs")
    if isinstance(refs, list):
        for ref in cast(list[object], refs):
            if isinstance(ref, dict):
                entry = cast(dict[str, object], ref)
                print(
                    f"evidence: {_safe(entry.get('kind'))}:{_safe(entry.get('ref'))}",
                    file=stdout,
                )
    print(
        f"created: {_safe(finding.get('created_at'))} "
        f"updated: {_safe(finding.get('updated_at'))} "
        f"expires: {_safe(finding.get('expires_at') or 'none')}",
        file=stdout,
    )


def _render_transition(stdout: TextIO, payload: object) -> None:
    body = _require_object(payload, what="finding transition")
    finding = body.get("finding")
    if isinstance(finding, dict):
        entry = cast(dict[str, object], finding)
        print(
            f"finding {_safe(entry.get('finding_id'))}: {_safe(entry.get('status'))}",
            file=stdout,
        )
        return
    print("finding transition recorded", file=stdout)


def _render_pending(stdout: TextIO, payload: object) -> None:
    body = _require_object(payload, what="pending items")
    print(f"project: {_safe(body.get('project_id'))}", file=stdout)
    print("due:", file=stdout)
    due = _pending_rows(body, "due")
    if not due:
        print("  none", file=stdout)
    for item in due:
        print(
            f"  {_safe(item.get('pending_id'))} [{_safe(item.get('source'))}] "
            f"{_safe(item.get('title'))} (stage={_safe(item.get('backoff_stage'))})",
            file=stdout,
        )
    print("digest:", file=stdout)
    digest = _pending_rows(body, "digest")
    if not digest:
        print("  none", file=stdout)
    for item in digest:
        print(
            f"  {_safe(item.get('pending_id'))} [{_safe(item.get('source'))}] "
            f"{_safe(item.get('title'))} (stage={_safe(item.get('backoff_stage'))})",
            file=stdout,
        )


def _render_pending_item(stdout: TextIO, payload: object) -> None:
    body = _require_object(payload, what="pending item")
    closure = body.get("closure_ref")
    if closure:
        print(
            f"pending {_safe(body.get('pending_id'))}: closed by {_safe(closure)}",
            file=stdout,
        )
        return
    print(
        f"pending {_safe(body.get('pending_id'))}: {_safe(body.get('title'))}",
        file=stdout,
    )


def _render_stats(stdout: TextIO, payload: object) -> None:
    body = _require_object(payload, what="rule statistics")
    print(f"project: {_safe(body.get('project_id'))}", file=stdout)
    rules = body.get("rules")
    if not isinstance(rules, list) or not rules:
        print("  none", file=stdout)
        return
    for row in cast(list[object], rules):
        if not isinstance(row, dict):
            continue
        stat = cast(dict[str, object], row)
        print(
            f"  {_safe(stat.get('rule_id'))}: shown={_safe(stat.get('shown'))} "
            f"acknowledged={_safe(stat.get('acknowledged'))} "
            f"waived={_safe(stat.get('waived'))} "
            f"later_disproven={_safe(stat.get('later_disproven'))}",
            file=stdout,
        )


def _client(args: argparse.Namespace, *, env: Mapping[str, str], data_dir: Path) -> ApiClient:
    return ApiClient(url=cast(str | None, getattr(args, "url", None)), env=env, data_dir=data_dir)


def _emit(args: argparse.Namespace, stdout: TextIO, payload: object, render: Any) -> None:
    if bool(getattr(args, "json", False)):
        _emit_json(stdout, payload)
    else:
        render(stdout, payload)


def _audit_list(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    project = resolve_project(cast(str | None, args.project), env=env)
    limit = cast(int, args.limit)
    if limit < 1 or limit > MAX_PAGE_SIZE:
        raise CliConfigError(f"--limit must be between 1 and {MAX_PAGE_SIZE}")
    payload = _client(args, env=env, data_dir=data_dir).request(
        "GET",
        _FINDINGS_PATH,
        query={
            "project_id": project,
            "status": cast(str | None, args.status),
            "rule_id": cast(str | None, args.rule),
            "severity": cast(str | None, args.severity),
            "finding_class": cast(str | None, args.finding_class),
            "limit": str(limit),
        },
    )
    _emit(args, stdout, payload, _render_findings)
    return _EXIT_OK


def _audit_show(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    stderr: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    project = resolve_project(cast(str | None, args.project), env=env)
    finding_id = cast(str, args.finding_id)
    payload = _client(args, env=env, data_dir=data_dir).request(
        "GET",
        _FINDINGS_PATH,
        query={"project_id": project, "finding_id": finding_id},
    )
    body = _require_object(payload, what="findings")
    findings = _finding_rows(body)
    if not findings:
        print("mnemora: finding not found", file=stderr)
        return _EXIT_FAILURE
    if bool(getattr(args, "json", False)):
        _emit_json(stdout, findings[0])
    else:
        _render_finding_detail(stdout, findings[0])
    return _EXIT_OK


def _audit_ack(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    project = resolve_project(cast(str | None, args.project), env=env)
    payload = _client(args, env=env, data_dir=data_dir).request(
        "POST",
        f"{_FINDINGS_PATH}/{cast(str, args.finding_id)}/transition",
        body={
            "project_id": project,
            "status": FindingStatus.ACKNOWLEDGED.value,
            "actor_kind": cast(str, args.actor),
            "reason": cast(str, args.reason),
        },
        human=True,
    )
    _emit(args, stdout, payload, _render_transition)
    return _EXIT_OK


def _audit_waive(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    project = resolve_project(cast(str | None, args.project), env=env)
    payload = _client(args, env=env, data_dir=data_dir).request(
        "POST",
        f"{_FINDINGS_PATH}/{cast(str, args.finding_id)}/transition",
        body={
            "project_id": project,
            "status": FindingStatus.WAIVED.value,
            "actor_kind": "person",
            "reason": cast(str, args.reason),
        },
        human=True,
    )
    _emit(args, stdout, payload, _render_transition)
    return _EXIT_OK


def _audit_close(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    project = resolve_project(cast(str | None, args.project), env=env)
    payload = _client(args, env=env, data_dir=data_dir).request(
        "POST",
        f"{_PENDING_PATH}/{cast(str, args.pending_id)}/close",
        body={"project_id": project, "closure_ref": cast(str, args.ref)},
    )
    _emit(args, stdout, payload, _render_pending_item)
    return _EXIT_OK


def _audit_pending(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    project = resolve_project(cast(str | None, args.project), env=env)
    payload = _client(args, env=env, data_dir=data_dir).request(
        "GET",
        _PENDING_PATH,
        query={"project_id": project},
    )
    _emit(args, stdout, payload, _render_pending)
    return _EXIT_OK


def _audit_stats(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    project = resolve_project(cast(str | None, args.project), env=env)
    payload = _client(args, env=env, data_dir=data_dir).request(
        "GET",
        _STATS_PATH,
        query={"project_id": project, "rule_id": cast(str | None, args.rule)},
    )
    _emit(args, stdout, payload, _render_stats)
    return _EXIT_OK


def run_command(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    stderr: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    """Dispatch one audit command and map failures to exit codes."""
    try:
        command = cast(str, args.audit_command)
        if command == "list":
            return _audit_list(args, stdout=stdout, env=env, data_dir=data_dir)
        if command == "show":
            return _audit_show(args, stdout=stdout, stderr=stderr, env=env, data_dir=data_dir)
        if command == "ack":
            return _audit_ack(args, stdout=stdout, env=env, data_dir=data_dir)
        if command == "waive":
            return _audit_waive(args, stdout=stdout, env=env, data_dir=data_dir)
        if command == "close":
            return _audit_close(args, stdout=stdout, env=env, data_dir=data_dir)
        if command == "pending":
            return _audit_pending(args, stdout=stdout, env=env, data_dir=data_dir)
        if command == "stats":
            return _audit_stats(args, stdout=stdout, env=env, data_dir=data_dir)
        raise CliConfigError(f"unsupported audit command: {command}")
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
