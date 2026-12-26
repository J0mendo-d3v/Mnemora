"""Command-line entry point for the Mnemora integral evaluation harness."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

from mnemora.curator.model import CuratorModel
from mnemora.curator.model_fake import FakeCuratorModel
from mnemora.evaluation.code_golden import GoldenSetError, evaluate_code_golden
from mnemora.evaluation.code_golden_report import (
    build_code_golden_report,
    write_code_golden_report,
)
from mnemora.evaluation.curation import DeterministicRulesCuratorModel
from mnemora.evaluation.curation_report import (
    ScoredEntry,
    build_selection_report,
    score_models,
    write_selection_report,
)
from mnemora.evaluation.harness import run_evaluation
from mnemora.evaluation.isolation import ensure_no_external_models, resolve_output_dir
from mnemora.evaluation.report import (
    baseline_document,
    baseline_mode_mismatch_errors,
    compare_to_baseline,
    read_baseline_document,
    render_baseline_json,
)

REPO_ROOT = Path(__file__).resolve().parents[4]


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


def _existing_baseline_mode(path: Path) -> tuple[bool, str | None]:
    if not path.exists():
        return False, None
    try:
        raw: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False, None
    if not isinstance(raw, Mapping):
        return False, None
    mode = raw.get("embedding_mode")
    if not isinstance(mode, str) or not mode:
        return False, None
    return True, mode


def build_parser() -> argparse.ArgumentParser:
    """Build the `python -m mnemora.evaluation` argument parser."""
    parser = argparse.ArgumentParser(
        prog="python -m mnemora.evaluation",
        description=(
            "Isolated integral evaluation for Mnemora (quality, latency, consumption, failures)."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    run = subparsers.add_parser("run", help="run the evaluation harness")
    run.add_argument("--out", type=Path, default=None, help="output directory for the report")
    comparison = run.add_mutually_exclusive_group()
    comparison.add_argument("--check", action="store_true", help="fail on baseline regressions")
    comparison.add_argument(
        "--update-baseline",
        action="store_true",
        help="write docs/benchmarks/evaluation-baseline.json from this run",
    )
    run.add_argument("--quick", action="store_true", help="use a small latency sample count")
    run.add_argument(
        "--force-baseline",
        action="store_true",
        help="allow --update-baseline when the embedding mode differs from the baseline",
    )
    curation = subparsers.add_parser(
        "curation",
        help=(
            "score curator models over the committed curation set and write the "
            "selection report (Markdown + JSON); no network call"
        ),
    )
    curation.add_argument(
        "--out",
        type=Path,
        default=None,
        help="output directory for the selection report (default <data dir>/evaluation/curation)",
    )
    curation.add_argument(
        "--model",
        action="append",
        choices=("rules", "fake", "http"),
        default=None,
        help=(
            "model to score (repeatable): rules is the deterministic-rules baseline, "
            "fake is the in-process fake, http is the OpenAI-compatible transport "
            "configured by MNEMORA_CURATOR_MODEL_ENDPOINT and MNEMORA_CURATOR_MODEL "
            "after its one-time confirmation; default rules and fake"
        ),
    )
    curation.add_argument(
        "--cost-per-request",
        type=float,
        default=None,
        help="optional estimated price in USD per request, used for the cost field",
    )
    code_golden = subparsers.add_parser(
        "code-golden",
        help=(
            "score the committed code golden set for code search, explore and the compact "
            "guide, plus counterfactual ranking ablations (Markdown + JSON); no network call"
        ),
    )
    code_golden.add_argument(
        "--out",
        type=Path,
        default=None,
        help="output directory for the golden-query report (default <data dir>/evaluation)",
    )
    return parser


def _http_curation_model() -> CuratorModel:
    """Build the configured HTTP transport, or raise ValueError with the reason."""
    from mnemora.config.curator_model import build_curator_model
    from mnemora.config.settings import Settings
    from mnemora.curator.model_consent import CuratorModelConsentStore

    settings = Settings()
    resolved = settings.curator_model_settings
    if not resolved.configured:
        raise ValueError(
            "curator model is off: set MNEMORA_CURATOR_MODEL_ENDPOINT and "
            "MNEMORA_CURATOR_MODEL to score the HTTP transport"
        )
    consent = CuratorModelConsentStore(settings.resolved_curator_model_consent_file)
    assert resolved.endpoint is not None and resolved.model is not None
    if not consent.is_confirmed(provider=resolved.endpoint, model=resolved.model):
        raise ValueError(
            "curator model requires explicit one-time confirmation before first use: "
            f"confirm provider {resolved.endpoint!r} with model {resolved.model!r} "
            f"in {consent.path}"
        )
    model = build_curator_model(resolved, consent=consent)
    assert model is not None
    return model


def _run_curation(args: argparse.Namespace) -> int:
    selected = list(args.model) if args.model else ["rules", "fake"]
    entries: list[tuple[str, CuratorModel, bool]] = []
    for name in selected:
        if name == "rules":
            entries.append(("deterministic-rules", DeterministicRulesCuratorModel(), True))
        elif name == "fake":
            entries.append(("fake-curator", FakeCuratorModel(), True))
        elif name == "http":
            try:
                model = _http_curation_model()
            except ValueError as exc:
                print(str(exc), file=sys.stderr)
                return 2
            entries.append(("http-transport", model, False))
    if args.cost_per_request is not None and args.cost_per_request < 0:
        print("--cost-per-request must not be negative", file=sys.stderr)
        return 2
    scored: list[ScoredEntry] = score_models(
        entries,
        cost_per_request=args.cost_per_request,
    )
    document = build_selection_report(scored, generated_at=datetime.now(UTC).isoformat())
    out_dir = resolve_output_dir(None) / "curation" if args.out is None else Path(args.out)
    json_path, markdown_path = write_selection_report(document, out_dir)
    print(
        json.dumps(
            {
                "selected": document["selected"],
                "real_model_evaluated": document["real_model_evaluated"],
                "models": [
                    {
                        "label": entry["label"],
                        "passes": entry["passes"],
                        "accuracy": entry["metrics"]["accuracy"],
                        "dangerous_error_rate": entry["metrics"]["dangerous_error_rate"],
                    }
                    for entry in document["models"]
                ],
                "json": str(json_path),
                "markdown": str(markdown_path),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _run_code_golden(args: argparse.Namespace) -> int:
    try:
        scored = evaluate_code_golden()
    except GoldenSetError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    document = build_code_golden_report(scored, generated_at=datetime.now(UTC).isoformat())
    out_dir = resolve_output_dir(None) if args.out is None else Path(args.out)
    json_path, markdown_path = write_code_golden_report(document, out_dir)
    print(
        json.dumps(
            {
                "baseline": document["baseline"],
                "golden_set": document["golden_set"],
                "variants": [
                    {
                        "label": variant["label"],
                        "changed_queries": variant["changed_queries"],
                        "deltas": variant["deltas"],
                    }
                    for variant in document["variants"]
                ],
                "relations": document["relations"],
                "json": str(json_path),
                "markdown": str(markdown_path),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return the process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "curation":
        return _run_curation(args)
    if args.command == "code-golden":
        return _run_code_golden(args)
    if args.command != "run":
        parser.error(f"unsupported command: {args.command}")
    if args.force_baseline and not args.update_baseline:
        parser.error("--force-baseline requires --update-baseline")

    try:
        ensure_no_external_models()
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    out_dir = resolve_output_dir(args.out)
    baseline_path = Path(REPO_ROOT) / "docs" / "benchmarks" / "evaluation-baseline.json"
    try:
        result = run_evaluation(
            quick=bool(args.quick),
            out_dir=out_dir,
            repo_root=Path(REPO_ROOT),
        )
    except Exception as exc:
        print(f"evaluation failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    report = result.report
    quick = bool(args.quick)
    embedding_mode = str(report.get("embedding_mode", ""))
    summary = report.get("summary", {})
    failures = summary.get("failures", {}) if isinstance(summary, Mapping) else {}
    crashes = failures.get("crashed") if isinstance(failures, Mapping) else None
    if args.update_baseline:
        if quick:
            print(
                "refusing to update baseline: --quick runs cannot update the baseline",
                file=sys.stderr,
            )
            return 2
        if crashes != 0:
            print(
                f"refusing to update baseline: failures.crashed is {crashes}",
                file=sys.stderr,
            )
            return 2
        has_mode, existing_mode = _existing_baseline_mode(baseline_path)
        if baseline_path.exists() and not has_mode and not args.force_baseline:
            print(
                f"refusing to update baseline: existing baseline is invalid: {baseline_path.name}",
                file=sys.stderr,
            )
            return 1
        if has_mode and existing_mode != embedding_mode and not args.force_baseline:
            print(
                f"baseline mode mismatch: embedding_mode={embedding_mode} baseline={existing_mode}",
                file=sys.stderr,
            )
            return 2
        try:
            _atomic_write_text(
                baseline_path,
                render_baseline_json(baseline_document(report, quick=quick)),
            )
        except OSError as exc:
            print(f"failed to update baseline: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
    elif args.check:
        if not baseline_path.exists():
            print(f"evaluation baseline missing: {baseline_path.name}", file=sys.stderr)
            return 1
        baseline, errors = read_baseline_document(baseline_path)
        if baseline is None:
            detail = "; ".join(errors) if errors else "invalid document"
            print(
                f"evaluation baseline invalid: {baseline_path.name}: {detail}",
                file=sys.stderr,
            )
            return 1
        mismatches = baseline_mode_mismatch_errors(
            embedding_mode=embedding_mode, quick=quick, baseline=baseline
        )
        if mismatches:
            for mismatch in mismatches:
                print(mismatch, file=sys.stderr)
            return 1
        regressions = compare_to_baseline(report["summary"], baseline)
        if regressions:
            for regression in regressions:
                print(f"regression: {regression}", file=sys.stderr)
            return 1

    print(json.dumps(report["summary"], indent=2, sort_keys=True))
    return 0


__all__ = ["REPO_ROOT", "build_parser", "main"]
