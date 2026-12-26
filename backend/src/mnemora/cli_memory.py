"""`mnemora memory` and `mnemora proposals` subcommand parsing and rendering (S5)."""

from __future__ import annotations

import argparse
import json
import os
import urllib.parse
from collections.abc import Mapping
from pathlib import Path
from typing import Any, TextIO, cast
from uuid import uuid4

from mnemora.capture.redaction import redact_text
from mnemora.cli_http import (
    ApiClient,
    CliConfigError,
    CliConnectionError,
    CliHttpError,
    resolve_project,
    sanitize_terminal_stream_text,
)
from mnemora.config.tiering import MAX_VETO_WINDOW, MIN_VETO_WINDOW
from mnemora.proposals.models import MAX_APPLY_SUMMARY_CHARS, SHORT_OPERATIONS_DIGEST_CHARS

_EXIT_OK = 0
_EXIT_FAILURE = 1
_EXIT_CONNECTION = 2
_ACTOR = "mnemora-cli"
_URL_HELP = "Mnemora backend base URL (default: MNEMORA_URL or http://127.0.0.1:8000)"
_MAX_PROPOSAL_SUMMARY_CHARS = 1000
_MAX_PROPOSAL_OPERATION_CHARS = 160
_MAX_PROPOSAL_EXCERPT_CHARS = 500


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
    """Register the `memory` and `proposals` command groups on the root parser."""
    memory = subparsers.add_parser(
        "memory",
        help="inspect and decide about stored memories",
        description="Inspect, search, trace and decide about stored memories over HTTP.",
    )
    memory_sub = memory.add_subparsers(dest="memory_command")

    memory_list = memory_sub.add_parser("list", help="list memories in a project")
    _add_project(memory_list)
    memory_list.add_argument("--state", default=None, help="filter by memory state")
    memory_list.add_argument("--limit", default=None, help="maximum number of results")
    _add_json(memory_list)
    _add_url(memory_list)

    memory_show = memory_sub.add_parser("show", help="show one memory")
    memory_show.add_argument("memory_id", nargs="?")
    _add_project(memory_show)
    _add_json(memory_show)
    _add_url(memory_show)

    memory_search = memory_sub.add_parser("search", help="search memories")
    memory_search.add_argument("query", nargs="?")
    _add_project(memory_search)
    memory_search.add_argument(
        "--as-of",
        dest="as_of",
        default=None,
        help="UTC timestamp; return memories valid at that date",
    )
    memory_search.add_argument("--state", default=None, help="filter by memory state")
    _add_json(memory_search)
    _add_url(memory_search)

    memory_history = memory_sub.add_parser("history", help="show the history of a topic")
    memory_history.add_argument("topic", nargs="?")
    _add_project(memory_history)
    _add_json(memory_history)
    _add_url(memory_history)

    for action, help_text in (
        ("promote", "promote a memory to ACTIVE"),
        ("deprecate", "deprecate a memory"),
        ("mark-uncertain", "mark a memory as UNCERTAIN"),
    ):
        parser = memory_sub.add_parser(action, help=help_text)
        parser.add_argument("memory_id", nargs="?")
        _add_project(parser)
        parser.add_argument("--reason", default=None, help="audited reason for the change")
        _add_json(parser)
        _add_url(parser)

    memory_delete = memory_sub.add_parser("delete", help="delete a memory with consent")
    memory_delete.add_argument("memory_id", nargs="?")
    _add_project(memory_delete)
    memory_delete.add_argument("--reason", default=None, help="audited reason for deletion")
    memory_delete.add_argument(
        "--yes",
        action="store_true",
        help="skip the typed memory id confirmation",
    )
    _add_json(memory_delete)
    _add_url(memory_delete)

    memory_delete_origin = memory_sub.add_parser(
        "delete-origin",
        help="delete everything that came from one session with consent",
    )
    memory_delete_origin.add_argument("session_id", nargs="?")
    _add_project(memory_delete_origin)
    memory_delete_origin.add_argument(
        "--reason",
        default=None,
        help="audited reason for deleting the session origin",
    )
    memory_delete_origin.add_argument(
        "--yes",
        action="store_true",
        help="skip the typed session id confirmation",
    )
    _add_json(memory_delete_origin)
    _add_url(memory_delete_origin)

    proposals = subparsers.add_parser(
        "proposals",
        help="review and decide on memory proposals",
        description="List, inspect, decide or configure memory proposals over HTTP.",
    )
    proposals_sub = proposals.add_subparsers(dest="proposals_command")

    proposals_list = proposals_sub.add_parser(
        "list",
        help="list proposals with their evidence excerpts",
        description=(
            "List proposals, including each operation's evidence excerpt (redacted "
            "and sanitized before display)."
        ),
    )
    _add_project(proposals_list)
    proposals_list.add_argument("--status", default=None, help="filter by proposal status")
    _add_json(proposals_list)
    _add_url(proposals_list)

    proposals_show = proposals_sub.add_parser(
        "show",
        help="show one proposal with its evidence excerpts",
        description=(
            "Show one proposal, including each operation's evidence excerpt (redacted "
            "and sanitized before display)."
        ),
    )
    proposals_show.add_argument("proposal_id", nargs="?")
    _add_json(proposals_show)
    _add_url(proposals_show)

    proposals_apply = proposals_sub.add_parser(
        "apply",
        help="apply a pending proposal after showing its short digest and summary",
        description=(
            "Apply a pending proposal. The command first reads the proposal and prints "
            "its short operations digest (first 12 characters, or 'unavailable' from an "
            "older backend) and a one-line summary before sending the apply request. It "
            "sends the full digest so the backend refuses it with 409 when the proposal "
            "changed in between, and on 409 it prints the conflict and the digest that "
            "was shown and exits non-zero. With --json the decision JSON keeps its "
            "fields and adds digest and summary."
        ),
    )
    proposals_apply.add_argument("proposal_id", nargs="?")
    _add_json(proposals_apply)
    _add_url(proposals_apply)

    proposals_reject = proposals_sub.add_parser("reject", help="reject a pending proposal")
    proposals_reject.add_argument("proposal_id", nargs="?")
    proposals_reject.add_argument("--reason", default=None, help="optional rejection reason")
    _add_json(proposals_reject)
    _add_url(proposals_reject)

    proposals_reuse_rule = proposals_sub.add_parser(
        "reuse-rule",
        help="propose a reuse rule anchored to an indexed entry file or symbol",
        description=(
            "Draft a Tier 3 reuse-rule convention proposal anchored to an indexed entry "
            "file and optional symbol. The proposal is never applied by this command."
        ),
    )
    proposals_reuse_rule.add_argument(
        "entry_path",
        nargs="?",
        help="repository-relative entry file of the helper or loader",
    )
    _add_project(proposals_reuse_rule)
    proposals_reuse_rule.add_argument(
        "--domain",
        dest="domain_label",
        default=None,
        help="short domain label naming what the rule applies to",
    )
    proposals_reuse_rule.add_argument(
        "--symbol",
        default=None,
        help="optional qualified symbol name in the entry file",
    )
    proposals_reuse_rule.add_argument(
        "--guidance",
        default=None,
        help="guidance text of the reuse rule",
    )
    _add_json(proposals_reuse_rule)
    _add_url(proposals_reuse_rule)

    proposals_digest = proposals_sub.add_parser(
        "digest",
        help="show auto-applied Tier 2 proposals awaiting review",
    )
    _add_project(proposals_digest)
    proposals_digest.add_argument(
        "--limit", default=None, help="maximum number of digest entries (default: 20, max: 100)"
    )
    _add_json(proposals_digest)
    _add_url(proposals_digest)

    proposals_undo = proposals_sub.add_parser(
        "undo",
        help="undo an auto-applied Tier 2 proposal inside its veto window",
    )
    proposals_undo.add_argument("proposal_id", nargs="?")
    proposals_undo.add_argument("--reason", default=None, help="audited reason for the undo")
    proposals_undo.add_argument(
        "--yes",
        action="store_true",
        help="skip the typed proposal id confirmation",
    )
    _add_json(proposals_undo)
    _add_url(proposals_undo)

    tier2 = proposals_sub.add_parser(
        "tier2-config",
        help="show or change the project's Tier 2 auto-apply configuration",
    )
    tier2_sub = tier2.add_subparsers(dest="tier2_config_command")

    tier2_show = tier2_sub.add_parser("show", help="show the Tier 2 auto-apply configuration")
    _add_project(tier2_show)
    _add_json(tier2_show)
    _add_url(tier2_show)

    tier2_set = tier2_sub.add_parser(
        "set",
        help="enable or disable Tier 2 auto-apply with a veto window",
    )
    _add_project(tier2_set)
    switch = tier2_set.add_mutually_exclusive_group()
    switch.add_argument(
        "--enabled",
        dest="tier2_enabled",
        action="store_true",
        help="enable Tier 2 auto-apply for the project",
    )
    switch.add_argument(
        "--disabled",
        dest="tier2_disabled",
        action="store_true",
        help="disable Tier 2 auto-apply for the project",
    )
    tier2_set.add_argument(
        "--window-seconds",
        dest="window_seconds",
        default=None,
        help=(
            "veto window in seconds (60-2592000; keeps the saved window when omitted, "
            "defaulting to 86400 when no config exists)"
        ),
    )
    tier2_set.add_argument(
        "--yes",
        action="store_true",
        help="skip the typed project id confirmation",
    )
    _add_json(tier2_set)
    _add_url(tier2_set)

    reflect = subparsers.add_parser(
        "reflect",
        help="propose confidence, conflict and unused-memory reviews",
        description=(
            "Run deterministic reflection over one project. Proposals are drafted only "
            "and never applied automatically."
        ),
    )
    _add_project(reflect)
    _add_json(reflect)
    _add_url(reflect)


def _require_value(value: str | None, *, name: str) -> str:
    if value is None or not value.strip():
        raise CliConfigError(f"{name} is required")
    return value


def _require_field(payload: object, field: str, *, what: str) -> str:
    if isinstance(payload, dict):
        value = cast(dict[str, object], payload).get(field)
        if isinstance(value, str) and value:
            return value
    raise CliConfigError(f"unexpected {what} response from backend")


def _require_object(payload: object, *, what: str) -> dict[str, object]:
    if not isinstance(payload, dict):
        raise CliConfigError(f"unexpected {what} response from backend")
    return cast(dict[str, object], payload)


def _object_list(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list):
        return []
    return [cast(dict[str, object], item) for item in value if isinstance(item, dict)]


def _text(value: object) -> str:
    return "" if value is None else str(value)


def _evidence_trust_text(value: object) -> str | None:
    if not isinstance(value, list):
        return None
    items = [
        sanitize_terminal_stream_text(_text(item))
        for item in cast(list[object], value)
        if isinstance(item, str) and item
    ]
    return ", ".join(items) if items else "none"


def _proposal_operation_line(operation: dict[str, object]) -> str:
    line = f"  - {_text(operation.get('op'))}"
    content = operation.get("content")
    if isinstance(content, str) and content:
        line += f": {_clip_proposal_text(content, max_chars=_MAX_PROPOSAL_OPERATION_CHARS)}"
    reason = operation.get("reason")
    if isinstance(reason, str) and reason:
        line += f" (reason: {_clip_proposal_text(reason, max_chars=100)})"
    excerpt = operation.get("excerpt")
    if isinstance(excerpt, str) and excerpt:
        line += f" (excerpt: {_clip_proposal_text(excerpt, max_chars=_MAX_PROPOSAL_EXCERPT_CHARS)})"
    return line


def _parse_window_seconds(raw: str | None) -> int | None:
    if raw is None:
        return None
    try:
        value = int(str(raw).strip())
    except ValueError as exc:
        raise CliConfigError("--window-seconds must be an integer") from exc
    minimum = int(MIN_VETO_WINDOW.total_seconds())
    maximum = int(MAX_VETO_WINDOW.total_seconds())
    if value < minimum or value > maximum:
        raise CliConfigError(f"--window-seconds must be between {minimum} and {maximum}")
    return value


def _tier2_config_window(payload: object) -> int:
    config = _require_object(payload, what="tier 2 config")
    raw = config.get("veto_window_seconds")
    minimum = int(MIN_VETO_WINDOW.total_seconds())
    maximum = int(MAX_VETO_WINDOW.total_seconds())
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < minimum or raw > maximum:
        raise CliConfigError("unexpected tier 2 config response from backend")
    return raw


def _clip_proposal_text(value: object, *, max_chars: int) -> str:
    text = redact_text(_text(value)).text.replace("\r\n", "\n")
    sanitized = sanitize_terminal_stream_text(text)
    collapsed = " ".join(sanitized.split())
    if len(collapsed) <= max_chars:
        return collapsed
    if max_chars <= 1:
        return collapsed[: max(0, max_chars)]
    return f"{collapsed[: max_chars - 1]}…"


def _emit_json(stdout: TextIO, payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True), file=stdout)


def _client(args: argparse.Namespace, *, env: Mapping[str, str], data_dir: Path) -> ApiClient:
    raw_url = getattr(args, "url", None)
    return ApiClient(
        url=cast(str | None, raw_url),
        env=env,
        data_dir=data_dir,
    )


def _render_memory_rows(stdout: TextIO, results: list[dict[str, object]]) -> None:
    if not results:
        print("no memories found", file=stdout)
        return
    for item in results:
        memory_id = _text(item.get("id", item.get("memory_id")))
        state = _text(item.get("state"))
        memory_type = _text(item.get("type", item.get("memory_type")))
        summary = _text(item.get("summary", item.get("content")))
        print(f"{memory_id}  {state}  {memory_type}  {summary}", file=stdout)


def _render_memory(stdout: TextIO, payload: object) -> None:
    item = _require_object(payload, what="memory")
    print(
        f"{_text(item.get('memory_id'))} [{_text(item.get('state'))}] "
        f"{_text(item.get('memory_type'))}",
        file=stdout,
    )
    print(f"project: {_text(item.get('project_id'))}", file=stdout)
    print(f"confidence: {_text(item.get('confidence'))}", file=stdout)
    print(
        f"version: {_text(item.get('version_number'))} ({_text(item.get('version_id'))})",
        file=stdout,
    )
    print(_text(item.get("content")), file=stdout)


def _render_history(stdout: TextIO, payload: object) -> None:
    entries = _object_list(_require_object(payload, what="history").get("entries"))
    if not entries:
        print("no history found", file=stdout)
        return
    for entry in entries:
        period = f"{_text(entry.get('valid_from')) or 'start'} -> "
        period += _text(entry.get("valid_to")) or "current"
        line = (
            f"{_text(entry.get('memory_id'))}  {_text(entry.get('kind'))}  "
            f"{_text(entry.get('state'))}  {period}  {_text(entry.get('content'))}"
        )
        superseded_by = entry.get("superseded_by")
        if isinstance(superseded_by, str) and superseded_by:
            line += f"  superseded_by={superseded_by}"
        print(line, file=stdout)


def _render_maintenance(stdout: TextIO, payload: object) -> None:
    item = _require_object(payload, what="memory")
    print(f"{_text(item.get('memory_id'))}: {_text(item.get('state'))}", file=stdout)


def _render_delete(stdout: TextIO, payload: object) -> None:
    item = _require_object(payload, what="delete")
    print(
        f"deleted {_text(item.get('memory_id'))}: {_text(item.get('state'))} "
        f"(approval {_text(item.get('approval_id'))})",
        file=stdout,
    )


def _render_origin_delete(stdout: TextIO, payload: object) -> None:
    item = _require_object(payload, what="origin delete")
    deleted = (
        [
            str(entry)
            for entry in cast(list[object], item.get("deleted_memory_ids"))
            if isinstance(entry, str)
        ]
        if isinstance(item.get("deleted_memory_ids"), list)
        else []
    )
    kept = (
        [
            str(entry)
            for entry in cast(list[object], item.get("kept_memory_ids"))
            if isinstance(entry, str)
        ]
        if isinstance(item.get("kept_memory_ids"), list)
        else []
    )
    print(
        f"deleted origin {_text(item.get('session_id'))}: {len(deleted)} deleted, {len(kept)} kept",
        file=stdout,
    )
    print(f"deleted memories: {', '.join(deleted) or 'none'}", file=stdout)
    print(f"kept memories: {', '.join(kept) or 'none'}", file=stdout)
    print(
        f"removed evidence={_text(item.get('removed_evidence'))} "
        f"sources={_text(item.get('removed_sources'))} "
        f"proposals={_text(item.get('updated_proposals'))} "
        f"verdicts={_text(item.get('updated_verdicts'))} "
        f"verdict_evidence={_text(item.get('removed_verdict_evidence'))} "
        f"supersede_rows={_text(item.get('removed_supersede_rows'))}",
        file=stdout,
    )
    print(f"audit: {_text(item.get('audit_event_id'))}", file=stdout)


def _render_proposal_list(stdout: TextIO, payload: object) -> None:
    proposals = _object_list(_require_object(payload, what="proposals").get("proposals"))
    if not proposals:
        print("no proposals found", file=stdout)
        return
    for proposal in proposals:
        summary = _clip_proposal_text(
            proposal.get("summary"), max_chars=_MAX_PROPOSAL_SUMMARY_CHARS
        )
        print(
            f"{_text(proposal.get('id'))}  {_text(proposal.get('status'))}  "
            f"{_text(proposal.get('origin'))}  {summary}  "
            f"tier={_text(proposal.get('tier'))}",
            file=stdout,
        )
        trust = _evidence_trust_text(proposal.get("evidence_trust"))
        if trust is not None:
            print(f"  evidence_trust: {trust}", file=stdout)
        for operation in _object_list(proposal.get("operations")):
            excerpt = operation.get("excerpt")
            if isinstance(excerpt, str) and excerpt:
                print(
                    f"  {_text(operation.get('op'))} excerpt: "
                    f"{_clip_proposal_text(excerpt, max_chars=_MAX_PROPOSAL_EXCERPT_CHARS)}",
                    file=stdout,
                )


def _render_proposal(stdout: TextIO, payload: object) -> None:
    proposal = _require_object(payload, what="proposal")
    print(
        f"{_text(proposal.get('id'))} [{_text(proposal.get('status'))}] "
        f"{_text(proposal.get('origin'))}  tier={_text(proposal.get('tier'))}",
        file=stdout,
    )
    print(f"project: {_text(proposal.get('project_id'))}", file=stdout)
    summary = _clip_proposal_text(proposal.get("summary"), max_chars=_MAX_PROPOSAL_SUMMARY_CHARS)
    print(f"summary: {summary}", file=stdout)
    trust = _evidence_trust_text(proposal.get("evidence_trust"))
    if trust is not None:
        print(f"evidence_trust: {trust}", file=stdout)
    print("operations:", file=stdout)
    for operation in _object_list(proposal.get("operations")):
        print(_proposal_operation_line(operation), file=stdout)


def _render_tier2_digest(stdout: TextIO, payload: object) -> None:
    digest = _require_object(payload, what="digest")
    entries = _object_list(digest.get("entries"))
    if not entries:
        print("no auto-applied proposals found", file=stdout)
        return
    for entry in entries:
        summary = _clip_proposal_text(entry.get("summary"), max_chars=_MAX_PROPOSAL_SUMMARY_CHARS)
        trust = _evidence_trust_text(entry.get("evidence_trust")) or "none"
        undo = "true" if entry.get("undo_available") is True else "false"
        print(
            f"{_text(entry.get('proposal_id'))}  tier=2  trust: {trust}  "
            f"undo_available={undo}  {summary}",
            file=stdout,
        )
        print(
            f"  applied: {sanitize_terminal_stream_text(_text(entry.get('applied_at')))}  "
            f"window_end: {sanitize_terminal_stream_text(_text(entry.get('window_end')))}",
            file=stdout,
        )
        for operation in _object_list(entry.get("operations")):
            print(_proposal_operation_line(operation), file=stdout)


def _render_tier2_config(stdout: TextIO, payload: object) -> None:
    config = _require_object(payload, what="tier 2 config")
    state = "enabled" if config.get("enabled") is True else "disabled"
    print(f"tier 2 auto-apply: {state}", file=stdout)
    project = _clip_proposal_text(config.get("project_id"), max_chars=_MAX_PROPOSAL_OPERATION_CHARS)
    print(f"project: {project}", file=stdout)
    print(
        f"veto window: {_text(config.get('veto_window_seconds'))} seconds",
        file=stdout,
    )
    updated_at = _text(config.get("updated_at"))
    print(
        f"updated at: {sanitize_terminal_stream_text(updated_at) if updated_at else 'never'}",
        file=stdout,
    )
    updated_by_raw = config.get("updated_by")
    updated_by = (
        _clip_proposal_text(updated_by_raw, max_chars=_MAX_PROPOSAL_OPERATION_CHARS)
        if isinstance(updated_by_raw, str) and updated_by_raw
        else "never"
    )
    print(f"updated by: {updated_by}", file=stdout)


def _render_decision(stdout: TextIO, payload: object) -> None:
    decision = _require_object(payload, what="proposal decision")
    proposal = _require_object(decision.get("proposal"), what="proposal decision")
    print(
        f"{_text(proposal.get('id'))}: {_text(proposal.get('status'))}",
        file=stdout,
    )
    changed = decision.get("changed_memory_ids")
    if isinstance(changed, list) and changed:
        print(f"changed memories: {', '.join(str(item) for item in changed)}", file=stdout)
    stale = decision.get("stale_memory_id")
    if isinstance(stale, str) and stale:
        print(f"stale memory: {stale}", file=stdout)


def _memory_list(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    project = resolve_project(cast(str | None, args.project), env=env)
    query = {
        "project_id": project,
        "state": cast(str | None, args.state),
        "limit": cast(str | None, args.limit),
    }
    payload = _client(args, env=env, data_dir=data_dir).request(
        "GET", "/v1/console/memories", query=query
    )
    if bool(args.json):
        _emit_json(stdout, payload)
    else:
        _render_memory_rows(
            stdout, _object_list(_require_object(payload, what="memory list").get("results"))
        )
    return _EXIT_OK


def _memory_show(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    memory_id = _require_value(cast(str | None, args.memory_id), name="memory id")
    project = resolve_project(cast(str | None, args.project), env=env)
    quoted = urllib.parse.quote(memory_id, safe="")
    payload = _client(args, env=env, data_dir=data_dir).request(
        "GET", f"/v1/memory/{quoted}", query={"project_id": project}
    )
    if bool(args.json):
        _emit_json(stdout, payload)
    else:
        _render_memory(stdout, payload)
    return _EXIT_OK


def _memory_search(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    query_text = _require_value(cast(str | None, args.query), name="search query")
    project = resolve_project(cast(str | None, args.project), env=env)
    query = {
        "project_id": project,
        "q": query_text,
        "as_of": cast(str | None, args.as_of),
        "states": cast(str | None, args.state),
    }
    payload = _client(args, env=env, data_dir=data_dir).request(
        "GET", "/v1/memory/search", query=query
    )
    if bool(args.json):
        _emit_json(stdout, payload)
    else:
        _render_memory_rows(
            stdout, _object_list(_require_object(payload, what="search").get("results"))
        )
    return _EXIT_OK


def _memory_history(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    topic = _require_value(cast(str | None, args.topic), name="topic")
    project = resolve_project(cast(str | None, args.project), env=env)
    payload = _client(args, env=env, data_dir=data_dir).request(
        "GET",
        "/v1/memory/history",
        query={"project_id": project, "topic_key": topic},
    )
    if bool(args.json):
        _emit_json(stdout, payload)
    else:
        _render_history(stdout, payload)
    return _EXIT_OK


def _memory_maintenance(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    memory_id = _require_value(cast(str | None, args.memory_id), name="memory id")
    project = resolve_project(cast(str | None, args.project), env=env)
    reason = _require_value(cast(str | None, args.reason), name="--reason")
    action = str(args.memory_command)
    quoted = urllib.parse.quote(memory_id, safe="")
    payload = _client(args, env=env, data_dir=data_dir).request(
        "POST",
        f"/v1/memory/{quoted}/{action}",
        query={"project_id": project},
        body={
            "actor": _ACTOR,
            "reason": reason,
            "idempotency_key": str(uuid4()),
        },
        human=True,
    )
    if bool(args.json):
        _emit_json(stdout, payload)
    else:
        _render_maintenance(stdout, payload)
    return _EXIT_OK


def _memory_delete(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    stderr: TextIO,
    stdin: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    memory_id = _require_value(cast(str | None, args.memory_id), name="memory id")
    project = resolve_project(cast(str | None, args.project), env=env)
    reason = _require_value(cast(str | None, args.reason), name="--reason")
    if not bool(args.yes):
        stderr.write(f"Type the memory id to confirm deletion ({memory_id}): ")
        stderr.flush()
        answer = stdin.readline()
        if answer.strip() != memory_id:
            print(
                "mnemora: deletion cancelled: confirmation did not match memory id",
                file=stderr,
            )
            return _EXIT_FAILURE
    client = _client(args, env=env, data_dir=data_dir)
    quoted = urllib.parse.quote(memory_id, safe="")
    approval = client.request(
        "POST",
        f"/v1/memory/{quoted}/approvals",
        query={"project_id": project},
        body={"actor": _ACTOR, "reason": reason},
        human=True,
    )
    approval_id = _require_field(approval, "approval_id", what="approval")
    payload = client.request(
        "DELETE",
        f"/v1/memory/{quoted}",
        query={"project_id": project},
        body={"approval_id": approval_id, "idempotency_key": str(uuid4())},
        human=True,
    )
    if bool(args.json):
        _emit_json(stdout, payload)
    else:
        _render_delete(stdout, payload)
    return _EXIT_OK


def _memory_delete_origin(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    stderr: TextIO,
    stdin: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    session_id = _require_value(cast(str | None, args.session_id), name="session id")
    project = resolve_project(cast(str | None, args.project), env=env)
    reason = _require_value(cast(str | None, args.reason), name="--reason")
    if not bool(args.yes):
        stderr.write(f"Type the session id to confirm deletion ({session_id}): ")
        stderr.flush()
        answer = stdin.readline()
        if answer.strip() != session_id:
            print(
                "mnemora: deletion cancelled: confirmation did not match session id",
                file=stderr,
            )
            return _EXIT_FAILURE
    client = _client(args, env=env, data_dir=data_dir)
    quoted = urllib.parse.quote(session_id, safe="")
    payload = client.request(
        "DELETE",
        f"/v1/memory/origin/{quoted}",
        query={"project_id": project},
        body={"actor": _ACTOR, "reason": reason, "idempotency_key": str(uuid4())},
        human=True,
    )
    if bool(args.json):
        _emit_json(stdout, payload)
    else:
        _render_origin_delete(stdout, payload)
    return _EXIT_OK


def _reflect(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    project = resolve_project(cast(str | None, args.project), env=env)
    payload = _client(args, env=env, data_dir=data_dir).request(
        "POST",
        "/v1/memory/proposals/reflect",
        body={"project_id": project},
    )
    if bool(args.json):
        _emit_json(stdout, payload)
    else:
        _render_proposal_list(stdout, payload)
    return _EXIT_OK


def _proposals_list(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    project = resolve_project(cast(str | None, args.project), env=env)
    query = {
        "project_id": project,
        "status": cast(str | None, args.status),
    }
    payload = _client(args, env=env, data_dir=data_dir).request(
        "GET", "/v1/memory/proposals", query=query
    )
    if bool(args.json):
        _emit_json(stdout, payload)
    else:
        _render_proposal_list(stdout, payload)
    return _EXIT_OK


def _proposals_reuse_rule(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    entry_path = _require_value(cast(str | None, args.entry_path), name="entry path")
    project = resolve_project(cast(str | None, args.project), env=env)
    domain = _require_value(cast(str | None, args.domain_label), name="--domain")
    guidance = _require_value(cast(str | None, args.guidance), name="--guidance")
    body: dict[str, object] = {
        "project_id": project,
        "domain_label": domain,
        "entry_path": entry_path,
        "guidance": guidance,
        "actor": _ACTOR,
    }
    symbol = cast(str | None, args.symbol)
    if symbol is not None and symbol.strip():
        body["symbol"] = symbol
    payload = _client(args, env=env, data_dir=data_dir).request(
        "POST",
        "/v1/memory/proposals/reuse-rules",
        body=body,
    )
    if bool(args.json):
        _emit_json(stdout, payload)
    else:
        _render_proposal(stdout, payload)
    return _EXIT_OK


def _proposals_show(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    proposal_id = _require_value(cast(str | None, args.proposal_id), name="proposal id")
    quoted = urllib.parse.quote(proposal_id, safe="")
    payload = _client(args, env=env, data_dir=data_dir).request(
        "GET", f"/v1/memory/proposals/{quoted}"
    )
    if bool(args.json):
        _emit_json(stdout, payload)
    else:
        _render_proposal(stdout, payload)
    return _EXIT_OK


def _proposals_digest(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    project = resolve_project(cast(str | None, args.project), env=env)
    query = {
        "project_id": project,
        "limit": cast(str | None, args.limit),
    }
    payload = _client(args, env=env, data_dir=data_dir).request(
        "GET", "/v1/memory/proposals/digest", query=query
    )
    if bool(args.json):
        _emit_json(stdout, payload)
    else:
        _render_tier2_digest(stdout, payload)
    return _EXIT_OK


def _proposals_undo(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    stderr: TextIO,
    stdin: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    proposal_id = _require_value(cast(str | None, args.proposal_id), name="proposal id")
    reason = _require_value(cast(str | None, args.reason), name="--reason")
    if not bool(args.yes):
        stderr.write(f"Type the proposal id to confirm undo ({proposal_id}): ")
        stderr.flush()
        answer = stdin.readline()
        if answer.strip() != proposal_id:
            print(
                "mnemora: undo cancelled: confirmation did not match proposal id",
                file=stderr,
            )
            return _EXIT_FAILURE
    client = _client(args, env=env, data_dir=data_dir)
    quoted = urllib.parse.quote(proposal_id, safe="")
    proposal = client.request("GET", f"/v1/memory/proposals/{quoted}")
    project = _require_field(proposal, "project_id", what="proposal")
    payload = client.request(
        "POST",
        f"/v1/memory/proposals/{quoted}/undo",
        query={"project_id": project},
        body={
            "actor": _ACTOR,
            "reason": reason,
            "idempotency_key": str(uuid4()),
        },
        human=True,
    )
    if bool(args.json):
        _emit_json(stdout, payload)
    else:
        _render_decision(stdout, payload)
    return _EXIT_OK


def _tier2_config_show(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    project = resolve_project(cast(str | None, args.project), env=env)
    payload = _client(args, env=env, data_dir=data_dir).request(
        "GET",
        "/v1/memory/proposals/config",
        query={"project_id": project},
    )
    if bool(args.json):
        _emit_json(stdout, payload)
    else:
        _render_tier2_config(stdout, payload)
    return _EXIT_OK


def _tier2_config_set(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    stderr: TextIO,
    stdin: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    project = resolve_project(cast(str | None, args.project), env=env)
    enabled_flag = bool(getattr(args, "tier2_enabled", False))
    disabled_flag = bool(getattr(args, "tier2_disabled", False))
    if not enabled_flag and not disabled_flag:
        raise CliConfigError("--enabled or --disabled is required")
    if enabled_flag and disabled_flag:
        raise CliConfigError("--enabled and --disabled are mutually exclusive")
    enabled = enabled_flag
    window_override = _parse_window_seconds(cast(str | None, args.window_seconds))
    client = _client(args, env=env, data_dir=data_dir)
    window_seconds = window_override
    if window_seconds is None:
        current = client.request(
            "GET",
            "/v1/memory/proposals/config",
            query={"project_id": project},
        )
        window_seconds = _tier2_config_window(current)
    if not bool(args.yes):
        action = "Enable" if enabled else "Disable"
        stderr.write(
            f"{action} Tier 2 auto-apply for project {project} "
            f"(veto window {window_seconds}s).\n"
            f"Type the project id to confirm ({project}): "
        )
        stderr.flush()
        answer = stdin.readline()
        if answer.strip() != project:
            print(
                "mnemora: tier2-config cancelled: confirmation did not match project id",
                file=stderr,
            )
            return _EXIT_FAILURE
    payload = client.request(
        "PUT",
        "/v1/memory/proposals/config",
        query={"project_id": project},
        body={
            "enabled": enabled,
            "veto_window_seconds": window_seconds,
            "actor": _ACTOR,
        },
        human=True,
    )
    if bool(args.json):
        _emit_json(stdout, payload)
    else:
        _render_tier2_config(stdout, payload)
    return _EXIT_OK


def _proposals_decision(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    env: Mapping[str, str],
    data_dir: Path,
) -> int:
    proposal_id = _require_value(cast(str | None, args.proposal_id), name="proposal id")
    client = _client(args, env=env, data_dir=data_dir)
    quoted = urllib.parse.quote(proposal_id, safe="")
    proposal = client.request("GET", f"/v1/memory/proposals/{quoted}")
    project = _require_field(proposal, "project_id", what="proposal")
    action = str(args.proposals_command)
    body: dict[str, object] = {
        "actor": _ACTOR,
        "idempotency_key": str(uuid4()),
    }
    digest: str | None = None
    apply_fields: dict[str, str] | None = None
    if action == "apply":
        digest = _digest_from_proposal(proposal)
        if digest is not None:
            body["operations_digest"] = digest
        apply_fields = _apply_display_fields(proposal)
        if not bool(args.json):
            _render_apply_summary(stdout, apply_fields)
            stdout.flush()
    if action == "reject" and args.reason is not None:
        body["reason"] = cast(str, args.reason)
    try:
        payload = client.request(
            "POST",
            f"/v1/memory/proposals/{quoted}/{action}",
            query={"project_id": project},
            body=body,
            human=True,
        )
    except CliHttpError as exc:
        if action == "apply" and exc.status == 409:
            shown = apply_fields["digest"] if apply_fields is not None else "unavailable"
            raise CliHttpError(exc.status, f"{exc.detail} (digest shown: {shown})") from exc
        raise
    if bool(args.json):
        if apply_fields is not None:
            decision = _require_object(payload, what="proposal decision")
            payload = {**decision, **apply_fields}
        _emit_json(stdout, payload)
    else:
        _render_decision(stdout, payload)
    return _EXIT_OK


def _digest_from_proposal(proposal: object) -> str | None:
    """Read the digest the backend computes over the proposal operations (S6)."""
    if isinstance(proposal, dict):
        value = cast(dict[str, object], proposal).get("operations_digest")
        if isinstance(value, str) and value:
            return value
    return None


def _apply_display_fields(proposal: object) -> dict[str, str]:
    """Return the short digest and one-line summary shown before approval (S6, S8)."""
    item = _require_object(proposal, what="proposal")
    digest = _digest_from_proposal(item)
    short = digest[:SHORT_OPERATIONS_DIGEST_CHARS] if digest is not None else "unavailable"
    operations = _object_list(item.get("operations"))
    count = len(operations)
    noun = "operation" if count == 1 else "operations"
    names = ", ".join(_text(entry.get("op")) for entry in operations) or "none"
    summary = _clip_proposal_text(item.get("summary"), max_chars=MAX_APPLY_SUMMARY_CHARS)
    return {"digest": short, "summary": f"{count} {noun}: {names} · {summary}"}


def _render_apply_summary(stdout: TextIO, fields: Mapping[str, str]) -> None:
    """Show what is about to be applied: the short digest and a one-line summary."""
    print(f"digest: {fields['digest']}", file=stdout)
    print(fields["summary"], file=stdout)


def run_command(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    stderr: TextIO,
    stdin: TextIO,
    data_dir: Path,
) -> int:
    """Dispatch one memory or proposals command and map failures to exit codes."""
    env = os.environ
    try:
        if args.command == "memory":
            subcommand = getattr(args, "memory_command", None)
            if subcommand is None:
                raise CliConfigError("memory requires a subcommand")
            if subcommand == "list":
                return _memory_list(args, stdout=stdout, env=env, data_dir=data_dir)
            if subcommand == "show":
                return _memory_show(args, stdout=stdout, env=env, data_dir=data_dir)
            if subcommand == "search":
                return _memory_search(args, stdout=stdout, env=env, data_dir=data_dir)
            if subcommand == "history":
                return _memory_history(args, stdout=stdout, env=env, data_dir=data_dir)
            if subcommand == "delete":
                return _memory_delete(
                    args,
                    stdout=stdout,
                    stderr=stderr,
                    stdin=stdin,
                    env=env,
                    data_dir=data_dir,
                )
            if subcommand == "delete-origin":
                return _memory_delete_origin(
                    args,
                    stdout=stdout,
                    stderr=stderr,
                    stdin=stdin,
                    env=env,
                    data_dir=data_dir,
                )
            return _memory_maintenance(args, stdout=stdout, env=env, data_dir=data_dir)
        if args.command == "reflect":
            return _reflect(args, stdout=stdout, env=env, data_dir=data_dir)
        if args.command == "proposals":
            subcommand = getattr(args, "proposals_command", None)
            if subcommand is None:
                raise CliConfigError("proposals requires a subcommand")
            if subcommand == "list":
                return _proposals_list(args, stdout=stdout, env=env, data_dir=data_dir)
            if subcommand == "reuse-rule":
                return _proposals_reuse_rule(args, stdout=stdout, env=env, data_dir=data_dir)
            if subcommand == "show":
                return _proposals_show(args, stdout=stdout, env=env, data_dir=data_dir)
            if subcommand == "digest":
                return _proposals_digest(args, stdout=stdout, env=env, data_dir=data_dir)
            if subcommand == "undo":
                return _proposals_undo(
                    args,
                    stdout=stdout,
                    stderr=stderr,
                    stdin=stdin,
                    env=env,
                    data_dir=data_dir,
                )
            if subcommand == "tier2-config":
                tier2_command = getattr(args, "tier2_config_command", None)
                if tier2_command is None:
                    raise CliConfigError("tier2-config requires a subcommand")
                if tier2_command == "show":
                    return _tier2_config_show(args, stdout=stdout, env=env, data_dir=data_dir)
                if tier2_command == "set":
                    return _tier2_config_set(
                        args,
                        stdout=stdout,
                        stderr=stderr,
                        stdin=stdin,
                        env=env,
                        data_dir=data_dir,
                    )
                raise CliConfigError(f"unsupported tier2-config command: {tier2_command}")
            return _proposals_decision(args, stdout=stdout, env=env, data_dir=data_dir)
        raise CliConfigError(f"unsupported command: {args.command}")
    except CliConfigError as exc:
        print(f"mnemora: {exc}", file=stderr)
        return _EXIT_FAILURE
    except CliHttpError as exc:
        print(f"mnemora: HTTP {exc.status}: {exc.detail}", file=stderr)
        return _EXIT_FAILURE
    except CliConnectionError as exc:
        print(f"mnemora: {exc}", file=stderr)
        return _EXIT_CONNECTION


__all__ = ["add_subcommands", "run_command"]
