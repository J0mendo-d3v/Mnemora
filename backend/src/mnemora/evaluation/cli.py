"""Command-line entry point for the Mnemora integral evaluation harness."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from mnemora.evaluation.harness import run_evaluation
from mnemora.evaluation.isolation import ensure_no_external_models, resolve_output_dir
from mnemora.evaluation.report import (
    baseline_document,
    compare_to_baseline,
    load_baseline_document,
    render_baseline_json,
)

REPO_ROOT = Path(__file__).resolve().parents[4]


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
    run.add_argument("--check", action="store_true", help="fail on baseline regressions")
    run.add_argument("--quick", action="store_true", help="use a small latency sample count")
    run.add_argument(
        "--update-baseline",
        action="store_true",
        help="write docs/benchmarks/evaluation-baseline.json from this run",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return the process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command != "run":
        parser.error(f"unsupported command: {args.command}")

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
    if args.update_baseline:
        baseline_path.parent.mkdir(parents=True, exist_ok=True)
        baseline_path.write_text(render_baseline_json(baseline_document(report)), encoding="utf-8")
    if args.check:
        baseline = load_baseline_document(baseline_path)
        if baseline is None:
            print(
                f"evaluation baseline missing or invalid: {baseline_path.name}",
                file=sys.stderr,
            )
            return 1
        regressions = compare_to_baseline(report["summary"], baseline)
        if regressions:
            for regression in regressions:
                print(f"regression: {regression}", file=sys.stderr)
            return 1

    print(json.dumps(report["summary"], indent=2, sort_keys=True))
    return 0


__all__ = ["REPO_ROOT", "build_parser", "main"]
