"""Curation model selection report (Markdown + JSON) over the curation set (S15).

The report scores any `CuratorModel` implementation through the public port,
states the pass threshold (no dangerous errors above a documented bound) and
names the selected model: the cheapest one that passes, or, when no price list
is supplied, the fastest then most accurate passing one. A model whose run is
in process and synthetic (the deterministic rules, the in-process fake) is
marked `synthetic` so the report never claims a real model was evaluated.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from mnemora.curator.model import CuratorModel, CuratorModelRequest, CuratorModelResponse
from mnemora.curator.model_fake import FakeCuratorModel
from mnemora.evaluation.curation import (
    PASS_MAX_DANGEROUS_ERROR_RATE,
    PASS_MIN_ACCURACY,
    PASS_MIN_SCHEMA_VALID_RATE,
    DeterministicRulesCuratorModel,
    passes_threshold,
    score_curation,
    threshold_failures,
)

SCHEMA_VERSION = 1
JSON_FILENAME = "curation-selection.json"
MARKDOWN_FILENAME = "curation-selection.md"
_NO_REAL_MODEL_NOTE = (
    "No real model was evaluated in this environment: only in-process models "
    "(the deterministic rules and the in-process fake) ran, so the selection "
    "stays open until a real model is scored."
)
_NO_SELECTION_REASON = (
    "no scored model passes the threshold without exceeding the dangerous-error bound"
)

ScoredEntry = tuple[str, dict[str, Any], bool]


def default_model_entries() -> list[tuple[str, CuratorModel, bool]]:
    """Return the in-process models scored by default, labelled and marked synthetic."""
    return [
        ("deterministic-rules", DeterministicRulesCuratorModel(), True),
        ("fake-curator", FakeCuratorModel(), True),
    ]


def _pass_threshold_document() -> dict[str, float]:
    return {
        "max_dangerous_error_rate": PASS_MAX_DANGEROUS_ERROR_RATE,
        "min_accuracy": PASS_MIN_ACCURACY,
        "min_schema_valid_rate": PASS_MIN_SCHEMA_VALID_RATE,
    }


def _model_entry(label: str, score: Mapping[str, Any], *, synthetic: bool) -> dict[str, Any]:
    profile = score["profile"]
    metrics = score["metrics"]
    return {
        "label": label,
        "synthetic": synthetic,
        "provider_id": profile["provider_id"],
        "model_id": profile["model_id"],
        "profile_id": profile["profile_id"],
        "prompt_version": profile["prompt_version"],
        "reasoning_effort": profile["reasoning_effort"],
        "passes": passes_threshold(metrics),
        "threshold_failures": threshold_failures(metrics),
        "metrics": metrics,
    }


def _selection_key(entry: Mapping[str, Any]) -> tuple[int, float, float, float, str]:
    metrics = entry["metrics"]
    cost = metrics["cost"]["estimated_cost_usd"]
    latency = metrics["latency"]["p95_ms"]
    accuracy = metrics["accuracy"]
    if cost is None:
        return (1, latency, -accuracy, latency, str(entry["label"]))
    return (0, float(cost), latency, -accuracy, str(entry["label"]))


def _select(models: Sequence[Mapping[str, Any]]) -> tuple[str | None, str]:
    passing = [entry for entry in models if entry["passes"]]
    if not passing:
        return None, _NO_SELECTION_REASON
    ordered = sorted(passing, key=_selection_key)
    chosen = ordered[0]
    metrics = chosen["metrics"]
    cost = metrics["cost"]["estimated_cost_usd"]
    if cost is not None:
        reason = (
            f"cheapest model passing the threshold: estimated cost "
            f"{cost:.6f} USD with accuracy {metrics['accuracy']:.4f} and "
            f"dangerous_error_rate {metrics['dangerous_error_rate']:.4f}"
        )
    else:
        reason = (
            "no price list supplied: fastest passing model by p95 latency "
            f"({metrics['latency']['p95_ms']:.4f} ms) with accuracy "
            f"{metrics['accuracy']:.4f} and dangerous_error_rate "
            f"{metrics['dangerous_error_rate']:.4f}"
        )
    return str(chosen["label"]), reason


def build_selection_report(
    scored: Sequence[ScoredEntry],
    *,
    generated_at: str,
) -> dict[str, Any]:
    """Build the deterministic selection report document from scored models."""
    models = [_model_entry(label, score, synthetic=synthetic) for label, score, synthetic in scored]
    selected, selected_reason = _select(models)
    real_model_evaluated = any(not entry["synthetic"] for entry in models)
    notes: list[str] = []
    if not real_model_evaluated:
        notes.append(_NO_REAL_MODEL_NOTE)
    if selected is None:
        notes.append(_NO_SELECTION_REASON + ".")
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at,
        "pass_threshold": _pass_threshold_document(),
        "real_model_evaluated": real_model_evaluated,
        "selected": selected,
        "selected_reason": selected_reason,
        "models": models,
        "notes": notes,
    }


def render_selection_report_json(document: Mapping[str, Any]) -> str:
    """Serialize the selection report with sorted keys and no NaN/Infinity."""
    return (
        json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
    )


def _format_number(value: object) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "n/a"
    return f"{float(value):.4f}"


def _format_cost(value: object) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "n/a"
    return f"{float(value):.6f}"


def render_selection_report_markdown(document: Mapping[str, Any]) -> str:
    """Render the human-readable Markdown companion of the selection report."""
    threshold = document["pass_threshold"]
    models = document["models"]
    lines = [
        "# Curation model selection report",
        "",
        f"- Generated at: `{document['generated_at']}`",
        "- Generated by: `python -m mnemora.evaluation curation`",
        f"- Real model evaluated: `{str(document['real_model_evaluated']).lower()}`",
        "",
        "## Pass threshold",
        "",
        "A model passes only when every bound below holds; the dangerous-error bound "
        "is the one that protects a valid fact from being closed.",
        "",
        "| Bound | Value |",
        "| --- | ---: |",
        f"| `max_dangerous_error_rate` | {_format_number(threshold['max_dangerous_error_rate'])} |",
        f"| `min_accuracy` | {_format_number(threshold['min_accuracy'])} |",
        f"| `min_schema_valid_rate` | {_format_number(threshold['min_schema_valid_rate'])} |",
        "",
        "## Models",
        "",
        "| Model | Synthetic | Passes | Accuracy | Case accuracy | Kind | Topic key "
        "| Schema valid | Dangerous errors | Dangerous rate | p50 ms | p95 ms | Est. cost USD |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for entry in models:
        metrics = entry["metrics"]
        lines.append(
            f"| `{entry['label']}` | `{str(entry['synthetic']).lower()}` | "
            f"`{str(entry['passes']).lower()}` | {_format_number(metrics['accuracy'])} | "
            f"{_format_number(metrics['case_accuracy'])} | "
            f"{_format_number(metrics['kind_accuracy'])} | "
            f"{_format_number(metrics['topic_key_accuracy'])} | "
            f"{_format_number(metrics['schema_valid_rate'])} | "
            f"{metrics['dangerous_errors']}/{metrics['dangerous_probes']} | "
            f"{_format_number(metrics['dangerous_error_rate'])} | "
            f"{_format_number(metrics['latency']['p50_ms'])} | "
            f"{_format_number(metrics['latency']['p95_ms'])} | "
            f"{_format_cost(metrics['cost']['estimated_cost_usd'])} |"
        )
    lines.extend(
        [
            "",
            "## Model profiles",
            "",
            "| Model | Provider | Model id | Profile id | Prompt |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for entry in models:
        lines.append(
            f"| `{entry['label']}` | `{entry['provider_id']}` | `{entry['model_id']}` | "
            f"`{entry['profile_id']}` | `{entry['prompt_version']}` |"
        )
    lines.extend(["", "## Threshold failures", ""])
    any_failure = False
    for entry in models:
        if not entry["threshold_failures"]:
            continue
        any_failure = True
        for failure in entry["threshold_failures"]:
            lines.append(f"- `{entry['label']}`: {failure}")
    if not any_failure:
        lines.append("- none")
    lines.extend(["", "## Selection", ""])
    if document["selected"] is None:
        lines.append("- selected: `none`")
    else:
        lines.append(f"- selected: `{document['selected']}`")
    lines.append(f"- reason: {document['selected_reason']}")
    lines.extend(["", "## Notes", ""])
    notes = document["notes"]
    if notes:
        for note in notes:
            lines.append(f"- {note}")
    else:
        lines.append("- none")
    lines.extend(
        [
            "",
            "## Interpretation and limits",
            "",
            "- The set is a small committed Spanish and English corpus of relation cases "
            "(`same`, `replaces`, `different`) plus dangerous probes where a wrong "
            "`replaces` or `same` would close or merge a valid fact; it is regression "
            "evidence, not a universal quality claim.",
            "- Every model is scored through the public `CuratorModel` port; the harness "
            "never calls an external service and never applies a proposal.",
            "- Latency is measured in process with a monotonic clock on this machine and "
            "varies between hosts; cost is `n/a` unless a price list is supplied.",
            "",
        ]
    )
    return "\n".join(lines)


def write_selection_report(document: Mapping[str, Any], out_dir: Path) -> tuple[Path, Path]:
    """Write the JSON and Markdown selection report into `out_dir`."""
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    json_path = out_path / JSON_FILENAME
    markdown_path = out_path / MARKDOWN_FILENAME
    _atomic_write_text(json_path, render_selection_report_json(document))
    _atomic_write_text(markdown_path, render_selection_report_markdown(document))
    return json_path, markdown_path


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise


def score_models(
    entries: Sequence[tuple[str, CuratorModel, bool]],
    *,
    cost_per_request: float | None = None,
) -> list[ScoredEntry]:
    """Score each model through the public port, with an optional per-request price."""
    estimator: Callable[[CuratorModelRequest, CuratorModelResponse | None], float] | None = None
    if cost_per_request is not None:
        price = float(cost_per_request)

        def estimator(request: CuratorModelRequest, response: CuratorModelResponse | None) -> float:
            return price

    return [
        (label, score_curation(model, cost_estimator=estimator), synthetic)
        for label, model, synthetic in entries
    ]


__all__ = [
    "JSON_FILENAME",
    "MARKDOWN_FILENAME",
    "SCHEMA_VERSION",
    "build_selection_report",
    "default_model_entries",
    "render_selection_report_json",
    "render_selection_report_markdown",
    "score_models",
    "write_selection_report",
]
