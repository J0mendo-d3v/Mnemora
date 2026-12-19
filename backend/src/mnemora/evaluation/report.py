"""Deterministic report schema, baseline comparison and Markdown rendering."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
QUALITY_TOLERANCE = 0.02
LATENCY_FACTOR = 3.0
SUMMARY_SECTIONS = ("quality", "time", "consumption", "failures")
MACHINE_KEYS = ("cpu", "mem", "python")


def build_report(
    *,
    generated_at: str,
    machine: Mapping[str, Any],
    embedding_mode: str,
    summary: Mapping[str, Any],
    details: Mapping[str, Any],
) -> dict[str, Any]:
    """Build the schema-v1 evaluation report with deterministic top-level keys."""
    machine_payload = {key: machine.get(key, 0 if key == "mem" else "") for key in MACHINE_KEYS}
    summary_payload = {section: dict(summary.get(section, {})) for section in SUMMARY_SECTIONS}
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at,
        "machine": machine_payload,
        "embedding_mode": embedding_mode,
        "summary": summary_payload,
        "details": dict(details),
    }


def render_report_json(report: Mapping[str, Any]) -> str:
    """Serialize a report with sorted keys and no NaN/Infinity constants."""
    return json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"


def baseline_document(report: Mapping[str, Any]) -> dict[str, Any]:
    """Return the committed baseline projection of one report."""
    return {
        "schema_version": report["schema_version"],
        "generated_at": report["generated_at"],
        "embedding_mode": report["embedding_mode"],
        "summary": report["summary"],
    }


def render_baseline_json(document: Mapping[str, Any]) -> str:
    """Serialize a baseline document deterministically."""
    return (
        json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
    )


def load_baseline_document(path: Path) -> dict[str, Any] | None:
    """Load a schema-v1 baseline document, returning None when missing or invalid."""
    try:
        raw: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    if raw.get("schema_version") != SCHEMA_VERSION or not isinstance(raw.get("summary"), dict):
        return None
    return {str(key): value for key, value in raw.items()}


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def compare_to_baseline(
    current_summary: Mapping[str, Any], baseline: Mapping[str, Any]
) -> list[str]:
    """Return human-readable regressions against the committed baseline rules."""
    regressions: list[str] = []
    baseline_summary = baseline.get("summary")
    if not isinstance(baseline_summary, Mapping):
        return ["baseline.summary: missing or invalid"]

    baseline_quality = baseline_summary.get("quality", {})
    current_quality = current_summary.get("quality", {})
    if isinstance(baseline_quality, Mapping) and isinstance(current_quality, Mapping):
        for key in sorted(baseline_quality):
            base_value = _number(baseline_quality[key])
            if base_value is None:
                continue
            current_value = _number(current_quality.get(key))
            if current_value is None:
                regressions.append(f"quality.{key}: missing current value")
            elif current_value < base_value - QUALITY_TOLERANCE:
                regressions.append(
                    f"quality.{key} regressed: {current_value:.4f} < "
                    f"{base_value:.4f} - {QUALITY_TOLERANCE:.2f}"
                )

    baseline_time = baseline_summary.get("time", {})
    current_time = current_summary.get("time", {})
    if isinstance(baseline_time, Mapping) and isinstance(current_time, Mapping):
        for operation in sorted(baseline_time):
            base_stats = baseline_time[operation]
            current_stats = current_time.get(operation)
            if not isinstance(base_stats, Mapping) or not isinstance(current_stats, Mapping):
                continue
            base_p95 = _number(base_stats.get("p95_ms"))
            current_p95 = _number(current_stats.get("p95_ms"))
            if base_p95 is None:
                continue
            limit = base_p95 * LATENCY_FACTOR
            if current_p95 is None:
                regressions.append(f"time.{operation}.p95_ms: missing current value")
            elif current_p95 > limit:
                regressions.append(
                    f"time.{operation}.p95_ms regressed: {current_p95:.4f} > "
                    f"{base_p95:.4f} x {LATENCY_FACTOR:.1f}"
                )

    failures = current_summary.get("failures", {})
    crashes = _number(failures.get("crashed")) if isinstance(failures, Mapping) else None
    if crashes is None or crashes != 0.0:
        regressions.append(f"failures.crashed: {crashes if crashes is not None else 'missing'}")
    return regressions


def _format_number(value: object) -> str:
    number = _number(value)
    if number is None:
        return str(value)
    return f"{number:.4f}"


def _render_quality(summary: Mapping[str, Any]) -> list[str]:
    quality = summary.get("quality", {})
    if not isinstance(quality, Mapping):
        return []
    lines = ["## Quality", "", "| Metric | Value |", "| --- | ---: |"]
    for key in sorted(quality):
        lines.append(f"| `{key}` | {_format_number(quality[key])} |")
    lines.append("")
    return lines


def _render_time(summary: Mapping[str, Any]) -> list[str]:
    time_payload = summary.get("time", {})
    if not isinstance(time_payload, Mapping):
        return []
    lines = [
        "## Latency",
        "",
        "| Operation | p50 ms | p95 ms | max ms |",
        "| --- | ---: | ---: | ---: |",
    ]
    for operation in sorted(time_payload):
        stats = time_payload[operation]
        if not isinstance(stats, Mapping):
            continue
        lines.append(
            f"| `{operation}` | {_format_number(stats.get('p50_ms'))} | "
            f"{_format_number(stats.get('p95_ms'))} | {_format_number(stats.get('max_ms'))} |"
        )
    lines.append("")
    return lines


def _render_consumption(summary: Mapping[str, Any]) -> list[str]:
    consumption = summary.get("consumption", {})
    if not isinstance(consumption, Mapping):
        return []
    lines = ["## Consumption", ""]
    for key in sorted(consumption):
        value = consumption[key]
        rendered = "skipped" if value is None else _format_number(value)
        lines.append(f"- `{key}`: {rendered}")
    lines.append("")
    return lines


def _render_failures(summary: Mapping[str, Any], details: Mapping[str, Any]) -> list[str]:
    failures = summary.get("failures", {})
    lines = ["## Failures", ""]
    if isinstance(failures, Mapping):
        lines.append(
            f"- total={failures.get('total', 0)}, "
            f"degraded_gracefully={failures.get('degraded_gracefully', 0)}, "
            f"rejected_cleanly={failures.get('rejected_cleanly', 0)}, "
            f"crashed={failures.get('crashed', 0)}"
        )
        lines.append("")
    failure_details = details.get("failures", {})
    scenarios: Sequence[Any] = ()
    if isinstance(failure_details, Mapping):
        raw_scenarios = failure_details.get("scenarios", ())
        if isinstance(raw_scenarios, Sequence) and not isinstance(raw_scenarios, (str, bytes)):
            scenarios = raw_scenarios
    if scenarios:
        lines.extend(
            [
                "| Scenario | Classification | Observed |",
                "| --- | --- | --- |",
            ]
        )
        for item in scenarios:
            if not isinstance(item, Mapping):
                continue
            lines.append(
                f"| `{item.get('name')}` | `{item.get('classification')}` | "
                f"`{item.get('observed')}` |"
            )
        lines.append("")
    return lines


def render_markdown(report: Mapping[str, Any]) -> str:
    """Render the human-readable Markdown companion of one evaluation report."""
    machine = report.get("machine", {})
    summary = report.get("summary", {})
    details = report.get("details", {})
    lines = [
        "# Phase 6 — Integral Evaluation (S1, D3, D4)",
        "",
        f"- Generated at: `{report.get('generated_at', '')}`",
        f"- Embedding mode: `{report.get('embedding_mode', '')}`",
        "- Generated by: `python -m mnemora.evaluation run`",
        "",
        "## Machine",
        "",
    ]
    if isinstance(machine, Mapping):
        for key in MACHINE_KEYS:
            lines.append(f"- `{key}`: {machine.get(key)}")
    lines.append("")
    if isinstance(summary, Mapping):
        lines.extend(_render_quality(summary))
        lines.extend(_render_time(summary))
        lines.extend(_render_consumption(summary))
    if isinstance(details, Mapping):
        lines.extend(_render_failures(summary if isinstance(summary, Mapping) else {}, details))
    lines.extend(
        [
            "## Interpretation and limits",
            "",
            "- Quality covers the committed D8 memory and code retrieval corpora and the "
            "Phase 4 context relevance corpus; no corpus data is tuned by the harness.",
            "- Latencies are monotonic-clock measurements on this machine after warm-up; "
            "they are evidence, not invented SLO targets, and vary between hosts.",
            "- When the local ONNX embedding model is absent the harness uses the lexical "
            "retrieval path only and records `lexical_only` instead of failing.",
            "- The harness uses its own temporary database and injected clock; it never "
            "opens the user's database and refuses external-model settings.",
            "- `--check` fails only on baseline quality regressions beyond the fixed "
            "tolerance, latency p95 regressions beyond the fixed factor, or any crash.",
            "",
        ]
    )
    return "\n".join(lines)
