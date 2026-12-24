"""Deterministic report schema, baseline comparison and Markdown rendering."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
QUALITY_TOLERANCE = 0.02
LATENCY_FACTOR = 3.0
LATENCY_MIN_DELTA_MS = 5.0
SUMMARY_SECTIONS = ("quality", "time", "consumption", "failures")
MACHINE_KEYS = ("cpu", "mem", "python")
QUALITY_KEYS = (
    "memory_recall_at_5",
    "memory_recall_at_10",
    "memory_mrr",
    "code_recall_at_5",
    "code_recall_at_10",
    "code_mrr",
    "context_recall_at_5",
    "context_recall_at_10",
    "context_mrr",
    "context_ndcg_at_10",
)
TIME_OPERATIONS = (
    "memory_ingest",
    "memory_search",
    "context_build",
    "code_explore",
    "capture_ingest",
)
TIME_STAT_KEYS = ("p50_ms", "p95_ms", "max_ms")
FAILURE_KEYS = ("total", "degraded_gracefully", "rejected_cleanly", "crashed")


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


def baseline_document(report: Mapping[str, Any], *, quick: bool | None = None) -> dict[str, Any]:
    """Return the committed baseline projection of one report."""
    if quick is None:
        details = report.get("details")
        quick = bool(details.get("quick", False)) if isinstance(details, Mapping) else False
    return {
        "schema_version": report["schema_version"],
        "generated_at": report["generated_at"],
        "embedding_mode": report["embedding_mode"],
        "quick": bool(quick),
        "summary": report["summary"],
    }


def render_baseline_json(document: Mapping[str, Any]) -> str:
    """Serialize a baseline document deterministically."""
    return (
        json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
    )


def _reject_json_constant(value: str) -> Any:
    raise ValueError(f"invalid JSON constant: {value}")


def _validate_summary_numbers(summary: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    quality = summary.get("quality")
    if not isinstance(quality, Mapping):
        errors.append("summary.quality: missing or invalid")
    else:
        for key in QUALITY_KEYS:
            if key not in quality:
                errors.append(f"summary.quality.{key}: missing")
            elif _number(quality[key]) is None:
                errors.append(f"summary.quality.{key}: must be numeric")
    time_section = summary.get("time")
    if not isinstance(time_section, Mapping):
        errors.append("summary.time: missing or invalid")
    else:
        for operation in TIME_OPERATIONS:
            stats = time_section.get(operation)
            if not isinstance(stats, Mapping):
                errors.append(f"summary.time.{operation}: missing or invalid")
                continue
            for stat in TIME_STAT_KEYS:
                if stat not in stats:
                    errors.append(f"summary.time.{operation}.{stat}: missing")
                elif _number(stats[stat]) is None:
                    errors.append(f"summary.time.{operation}.{stat}: must be numeric")
    failures = summary.get("failures")
    if not isinstance(failures, Mapping):
        errors.append("summary.failures: missing or invalid")
    else:
        for key in FAILURE_KEYS:
            if key not in failures:
                errors.append(f"summary.failures.{key}: missing")
            elif _number(failures[key]) is None:
                errors.append(f"summary.failures.{key}: must be numeric")
    if not isinstance(summary.get("consumption"), Mapping):
        errors.append("summary.consumption: missing or invalid")
    return errors


def validate_baseline_document(raw: object) -> list[str]:
    """Return validation errors for a schema-v1 baseline document."""
    if not isinstance(raw, Mapping):
        return ["baseline: must be a JSON object"]
    errors: list[str] = []
    schema_version = raw.get("schema_version")
    if isinstance(schema_version, bool) or schema_version != SCHEMA_VERSION:
        errors.append(f"schema_version: must be {SCHEMA_VERSION}")
    generated_at = raw.get("generated_at")
    if not isinstance(generated_at, str) or not generated_at:
        errors.append("generated_at: must be a non-empty string")
    embedding_mode = raw.get("embedding_mode")
    if not isinstance(embedding_mode, str) or not embedding_mode:
        errors.append("embedding_mode: must be a non-empty string")
    if not isinstance(raw.get("quick"), bool):
        errors.append("quick: must be a boolean")
    summary = raw.get("summary")
    if not isinstance(summary, Mapping):
        errors.append("summary: missing or invalid")
    else:
        errors.extend(_validate_summary_numbers(summary))
    return errors


def read_baseline_document(path: Path) -> tuple[dict[str, Any] | None, list[str]]:
    """Load and validate a baseline document, returning errors when invalid."""
    try:
        raw: Any = json.loads(
            path.read_text(encoding="utf-8"), parse_constant=_reject_json_constant
        )
    except OSError:
        return None, ["baseline: cannot read file"]
    except ValueError:
        return None, ["baseline: invalid JSON"]
    errors = validate_baseline_document(raw)
    if errors:
        return None, errors
    if not isinstance(raw, dict):
        return None, ["baseline: must be a JSON object"]
    return {str(key): value for key, value in raw.items()}, []


def load_baseline_document(path: Path) -> dict[str, Any] | None:
    """Load a schema-v1 baseline document, returning None when missing or invalid."""
    document, _ = read_baseline_document(path)
    return document


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def baseline_mode_mismatch_errors(
    *, embedding_mode: str, quick: bool, baseline: Mapping[str, Any]
) -> list[str]:
    """Return messages when current run mode differs from the baseline mode."""
    errors: list[str] = []
    base_mode = baseline.get("embedding_mode")
    if base_mode != embedding_mode:
        errors.append(
            f"baseline mode mismatch: embedding_mode={embedding_mode} baseline={base_mode}"
        )
    base_quick = baseline.get("quick")
    if base_quick is not quick:
        errors.append(f"baseline mode mismatch: quick={quick} baseline={base_quick}")
    return errors


def compare_to_baseline(
    current_summary: Mapping[str, Any],
    baseline: Mapping[str, Any],
    *,
    embedding_mode: str | None = None,
    quick: bool | None = None,
) -> list[str]:
    """Return human-readable regressions against the committed baseline rules."""
    regressions: list[str] = []
    baseline_summary = baseline.get("summary")
    if not isinstance(baseline_summary, Mapping):
        return ["baseline.summary: missing or invalid"]
    baseline_errors = _validate_summary_numbers(baseline_summary)
    if baseline_errors:
        return [f"baseline.{error}" for error in baseline_errors]
    if embedding_mode is not None:
        base_mode = baseline.get("embedding_mode")
        if base_mode != embedding_mode:
            regressions.append(
                f"baseline mode mismatch: embedding_mode={embedding_mode} baseline={base_mode}"
            )
    if quick is not None:
        base_quick = baseline.get("quick")
        if base_quick is not quick:
            regressions.append(f"baseline mode mismatch: quick={quick} baseline={base_quick}")

    baseline_quality = baseline_summary["quality"]
    current_quality = current_summary.get("quality")
    if not isinstance(baseline_quality, Mapping) or not isinstance(current_quality, Mapping):
        regressions.append("quality: missing or invalid")
    else:
        for key in sorted(baseline_quality):
            base_value = _number(baseline_quality[key])
            if base_value is None:
                regressions.append(f"quality.{key}: invalid baseline value")
                continue
            current_value = _number(current_quality.get(key))
            if current_value is None:
                regressions.append(f"quality.{key}: missing current value")
            elif current_value < base_value - QUALITY_TOLERANCE:
                regressions.append(
                    f"quality.{key} regressed: {current_value:.4f} < "
                    f"{base_value:.4f} - {QUALITY_TOLERANCE:.2f}"
                )

    baseline_time = baseline_summary["time"]
    current_time = current_summary.get("time")
    if not isinstance(baseline_time, Mapping) or not isinstance(current_time, Mapping):
        regressions.append("time: missing or invalid")
    else:
        for operation in sorted(baseline_time):
            base_stats = baseline_time[operation]
            if not isinstance(base_stats, Mapping):
                regressions.append(f"time.{operation}: invalid baseline value")
                continue
            base_p95 = _number(base_stats.get("p95_ms"))
            if base_p95 is None:
                regressions.append(f"time.{operation}.p95_ms: invalid baseline value")
                continue
            current_stats = current_time.get(operation)
            if not isinstance(current_stats, Mapping):
                regressions.append(f"time.{operation}: missing current value")
                continue
            current_p95 = _number(current_stats.get("p95_ms"))
            limit = max(
                base_p95 * LATENCY_FACTOR,
                base_p95 + LATENCY_MIN_DELTA_MS,
            )
            if current_p95 is None:
                regressions.append(f"time.{operation}.p95_ms: missing current value")
            elif current_p95 > limit:
                regressions.append(
                    f"time.{operation}.p95_ms regressed: {current_p95:.4f} > "
                    f"{limit:.4f} (max({base_p95:.4f} x {LATENCY_FACTOR:.1f}, "
                    f"{base_p95:.4f} + {LATENCY_MIN_DELTA_MS:.1f} ms))"
                )

    failures = current_summary.get("failures")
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


def _render_lifecycle(details: Mapping[str, Any]) -> list[str]:
    lifecycle = details.get("memory_lifecycle")
    if not isinstance(lifecycle, Mapping):
        return []
    baseline = lifecycle.get("defaults_baseline")
    if not isinstance(baseline, Mapping):
        return []
    lines = [
        "## Memory lifecycle defaults baseline",
        "",
        "| Setting | Configured | Measured |",
        "| --- | ---: | --- |",
    ]
    for name in sorted(baseline):
        entry = baseline[name]
        if not isinstance(entry, Mapping):
            continue
        measured = entry.get("measured")
        if isinstance(measured, Mapping):
            rendered = ", ".join(f"{key}={value}" for key, value in sorted(measured.items()))
        else:
            rendered = str(measured)
        lines.append(f"| `{name}` | {_format_number(entry.get('configured'))} | {rendered} |")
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
        lines.extend(_render_lifecycle(details))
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
            "tolerance, latency p95 regressions beyond max(3x baseline, baseline + 5 ms), "
            "or any crash; mode mismatches fail before comparing.",
            "",
        ]
    )
    return "\n".join(lines)
