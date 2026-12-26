"""Behavior tests for the code golden-query benchmark and ablation (S7)."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from mnemora.evaluation import cli
from mnemora.evaluation.code_golden import (
    BASELINE_VARIANT,
    GOLDEN_ROOT,
    HIT_KS,
    RECALL_KS,
    SURFACES,
    UNITS,
    GoldenSetError,
    load_golden_set,
    score_ranking,
)
from mnemora.evaluation.code_golden_report import (
    JSON_FILENAME,
    MARKDOWN_FILENAME,
    build_code_golden_report,
    render_code_golden_json,
    render_code_golden_markdown,
    write_code_golden_report,
)

METRIC_KEYS = tuple([f"recall@{k}" for k in RECALL_KS] + [f"hit@{k}" for k in HIT_KS])

# Measured on the committed golden set with the shipped `full` ranking.
BASELINE_METRICS: dict[str, dict[str, dict[str, float]]] = {
    "search": {
        "symbols": {
            "recall@1": 0.8056,
            "recall@3": 0.9583,
            "recall@5": 1.0,
            "hit@1": 0.9167,
            "hit@3": 1.0,
        },
        "files": {
            "recall@1": 0.9375,
            "recall@3": 1.0,
            "recall@5": 1.0,
            "hit@1": 1.0,
            "hit@3": 1.0,
        },
    },
    "explore": {
        "symbols": {
            "recall@1": 0.8056,
            "recall@3": 0.9583,
            "recall@5": 1.0,
            "hit@1": 0.9167,
            "hit@3": 1.0,
        },
        "files": {
            "recall@1": 0.9375,
            "recall@3": 1.0,
            "recall@5": 1.0,
            "hit@1": 1.0,
            "hit@3": 1.0,
        },
    },
    "guide": {
        "symbols": {
            "recall@1": 0.8056,
            "recall@3": 0.9583,
            "recall@5": 0.9583,
            "hit@1": 0.9167,
            "hit@3": 1.0,
        },
        "files": {
            "recall@1": 0.9375,
            "recall@3": 1.0,
            "recall@5": 1.0,
            "hit@1": 1.0,
            "hit@3": 1.0,
        },
    },
}
# Per-variant deltas against the `full` baseline: only the non-zero entries.
EXPECTED_DELTAS: dict[str, dict[str, dict[str, dict[str, float]]]] = {
    "full": {},
    "without_cochange": {},
    "without_verified_tests": {},
    "name_order_only": {
        "search": {
            "symbols": {
                "recall@1": -0.1042,
                "recall@3": -0.0208,
                "hit@1": -0.125,
            },
            "files": {"recall@1": -0.0417, "hit@1": -0.0417},
        },
        "explore": {
            "symbols": {
                "recall@1": -0.0209,
                "recall@3": -0.0208,
                "hit@1": -0.0417,
            },
            "files": {"recall@1": -0.0417, "hit@1": -0.0417},
        },
        "guide": {
            "symbols": {
                "recall@1": -0.1042,
                "recall@3": -0.0208,
                "recall@5": -0.0208,
                "hit@1": -0.125,
            },
            "files": {"recall@1": -0.0417, "hit@1": -0.0417},
        },
    },
    "tight_budget": {
        "guide": {
            "symbols": {"recall@3": -0.0486, "recall@5": -0.0486},
            "files": {"recall@3": -0.0417, "recall@5": -0.0417},
        }
    },
}
EXPECTED_CHANGED_QUERIES: dict[str, list[str]] = {
    "full": [],
    "without_cochange": [],
    "without_verified_tests": [],
    "name_order_only": [
        "order-module",
        "customer-model",
        "spend-reporter-camel",
        "spend-reporter-backticked",
    ],
    "tight_budget": ["place-order-flow", "render-invoice"],
}


def _copy_golden_root(tmp_path: Path) -> Path:
    target = tmp_path / "code_golden"
    shutil.copytree(GOLDEN_ROOT, target)
    return target


def _rewrite_json(path: Path, mutate: Any) -> None:
    document = json.loads(path.read_text(encoding="utf-8"))
    mutate(document)
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")


@pytest.fixture(scope="module")
def scored() -> dict[str, Any]:
    """Score the committed golden set once for the metric and ablation tests."""
    from mnemora.evaluation.code_golden import evaluate_code_golden

    return evaluate_code_golden()


# --- loader and manifest verification -------------------------------------------------


def test_loader_reads_the_committed_golden_set_and_verifies_the_manifest() -> None:
    golden = load_golden_set()
    manifest_bytes = (GOLDEN_ROOT / "manifest.json").read_bytes()
    assert golden.manifest_sha256 == hashlib.sha256(manifest_bytes).hexdigest()
    assert len(golden.queries) == 24
    assert len(golden.files) == 15
    declared = {path for path, _sha in golden.files}
    assert "app/models.py" in declared
    assert "src/billing.ts" in declared
    assert "src/spend.ts" in declared
    assert "tests/test_orders.py" in declared
    for query in golden.queries:
        assert query.id
        assert query.query
        assert query.expected_symbols
        for expected_file in query.expected_files:
            assert expected_file in declared


def test_loader_rejects_a_tampered_fixture_file(tmp_path: Path) -> None:
    root = _copy_golden_root(tmp_path)
    target = root / "fixture" / "app" / "orders.py"
    target.write_text(target.read_text(encoding="utf-8") + "# tampered\n", encoding="utf-8")
    with pytest.raises(GoldenSetError) as excinfo:
        load_golden_set(root)
    assert "fixture file sha256 mismatch: app/orders.py" in str(excinfo.value)


def test_loader_rejects_a_missing_fixture_file(tmp_path: Path) -> None:
    root = _copy_golden_root(tmp_path)
    (root / "fixture" / "src" / "reports.ts").unlink()
    with pytest.raises(GoldenSetError) as excinfo:
        load_golden_set(root)
    assert "fixture file missing: src/reports.ts" in str(excinfo.value)


def test_loader_rejects_an_unlisted_fixture_file(tmp_path: Path) -> None:
    root = _copy_golden_root(tmp_path)
    (root / "fixture" / "app" / "extra.py").write_text("VALUE = 1\n", encoding="utf-8")
    with pytest.raises(GoldenSetError) as excinfo:
        load_golden_set(root)
    assert "fixture file not listed in manifest: app/extra.py" in str(excinfo.value)


def test_loader_rejects_a_symlink_inside_the_fixture(tmp_path: Path) -> None:
    root = _copy_golden_root(tmp_path)
    outside = tmp_path / "outside.py"
    outside.write_text("VALUE = 1\n", encoding="utf-8")
    (root / "fixture" / "app" / "link.py").symlink_to(outside)
    with pytest.raises(GoldenSetError) as excinfo:
        load_golden_set(root)
    assert "fixture file must not be a symlink: app/link.py" in str(excinfo.value)


def test_loader_rejects_a_manifest_path_that_leaves_the_fixture(tmp_path: Path) -> None:
    root = _copy_golden_root(tmp_path)

    def mutate(document: dict[str, Any]) -> None:
        document["files"][0]["path"] = "../outside.py"

    _rewrite_json(root / "manifest.json", mutate)
    with pytest.raises(GoldenSetError) as excinfo:
        load_golden_set(root)
    assert "manifest.files[0].path" in str(excinfo.value)


def test_loader_rejects_a_query_referencing_an_unknown_fixture_file(tmp_path: Path) -> None:
    root = _copy_golden_root(tmp_path)

    def mutate(document: dict[str, Any]) -> None:
        document["queries"][0]["expected_files"] = ["app/ghost.py"]

    _rewrite_json(root / "queries.json", mutate)
    with pytest.raises(GoldenSetError) as excinfo:
        load_golden_set(root)
    assert "queries[0].expected_files" in str(excinfo.value)
    assert "app/ghost.py" in str(excinfo.value)


def test_loader_rejects_duplicate_query_ids(tmp_path: Path) -> None:
    root = _copy_golden_root(tmp_path)

    def mutate(document: dict[str, Any]) -> None:
        document["queries"][1]["id"] = document["queries"][0]["id"]

    _rewrite_json(root / "queries.json", mutate)
    with pytest.raises(GoldenSetError) as excinfo:
        load_golden_set(root)
    assert "duplicate query id" in str(excinfo.value)


# --- scorer ---------------------------------------------------------------------------


def test_score_ranking_measures_recall_and_hit_at_one_and_three() -> None:
    golden = load_golden_set()
    query = next(item for item in golden.queries if item.id == "place-order-flow")
    metrics = score_ranking(
        (
            "app.orders.place_order",
            "app.orders.OrderService.place_order",
            "tests.test_orders.test_place_order_builds_a_user",
        ),
        ("app/orders.py", "tests/test_orders.py"),
        query,
    )
    assert metrics["symbols"] == {
        "recall@1": 0.3333,
        "recall@3": 1.0,
        "recall@5": 1.0,
        "hit@1": 1.0,
        "hit@3": 1.0,
    }
    assert metrics["files"] == {
        "recall@1": 0.5,
        "recall@3": 1.0,
        "recall@5": 1.0,
        "hit@1": 1.0,
        "hit@3": 1.0,
    }


def test_score_ranking_counts_a_miss_and_deduplicates_repeated_entries() -> None:
    golden = load_golden_set()
    query = next(item for item in golden.queries if item.id == "place-order-flow")
    metrics = score_ranking(
        ("app.main.main", "app.main.main", "app.models.User"),
        ("app/main.py", "app/main.py"),
        query,
    )
    assert metrics["symbols"] == {
        "recall@1": 0.0,
        "recall@3": 0.0,
        "recall@5": 0.0,
        "hit@1": 0.0,
        "hit@3": 0.0,
    }
    assert metrics["files"] == {
        "recall@1": 0.0,
        "recall@3": 0.0,
        "recall@5": 0.0,
        "hit@1": 0.0,
        "hit@3": 0.0,
    }


# --- measured baseline and ablation ---------------------------------------------------


def test_baseline_metrics_match_the_measured_fixture_numbers(scored: dict[str, Any]) -> None:
    baseline = next(entry for entry in scored["variants"] if entry["label"] == BASELINE_VARIANT)
    assert scored["baseline"]["variant"] == BASELINE_VARIANT
    assert scored["baseline"]["metrics"] == BASELINE_METRICS
    assert baseline["metrics"] == BASELINE_METRICS
    assert baseline["deltas"] == _zero_deltas()
    assert baseline["changed_queries"] == []
    assert [entry["label"] for entry in scored["variants"]] == [
        "full",
        "without_cochange",
        "without_verified_tests",
        "name_order_only",
        "tight_budget",
    ]


def test_ablation_deltas_are_exact_per_variant(scored: dict[str, Any]) -> None:
    variants = {entry["label"]: entry for entry in scored["variants"]}
    assert set(variants) == set(EXPECTED_DELTAS)
    for label, expected in EXPECTED_DELTAS.items():
        deltas = variants[label]["deltas"]
        for surface in SURFACES:
            for unit in UNITS:
                for key in METRIC_KEYS:
                    value = deltas[surface][unit][key]
                    wanted = expected.get(surface, {}).get(unit, {}).get(key, 0.0)
                    assert value == wanted, f"{label}.{surface}.{unit}.{key}"
        assert variants[label]["changed_queries"] == EXPECTED_CHANGED_QUERIES[label]


def test_each_query_reports_its_baseline_rankings_and_changed_surfaces(
    scored: dict[str, Any],
) -> None:
    queries = {entry["id"]: entry for entry in scored["queries"]}
    assert len(queries) == 24
    place_order = queries["place-order-flow"]
    assert place_order["query"] == "place order"
    assert place_order["baseline"]["guide"]["ranked_symbols"] == [
        "app.orders.place_order",
        "app.orders.OrderService.place_order",
        "tests.test_orders.test_place_order_builds_a_user",
    ]
    assert place_order["baseline"]["search"]["ranked_symbols"] == [
        "app.orders.place_order",
        "app.orders.OrderService.place_order",
        "tests.test_orders.test_place_order_builds_a_user",
    ]
    assert place_order["variants"]["full"]["changed_surfaces"] == []
    assert place_order["variants"]["without_cochange"]["changed_surfaces"] == []
    assert place_order["variants"]["name_order_only"]["changed_surfaces"] == []
    assert queries["order-module"]["variants"]["name_order_only"]["changed_surfaces"] == [
        "search",
        "explore",
        "guide",
    ]
    assert queries["order-module"]["variants"]["without_cochange"]["changed_surfaces"] == []


def test_symbol_named_golden_queries_anchor_first_in_explore(scored: dict[str, Any]) -> None:
    queries = {entry["id"]: entry for entry in scored["queries"]}
    expected = {
        "spend-reporter-backticked": "src/spend.SpendReporter",
        "order-service-place-dotted": "app.orders.OrderService.place_order",
        "build-user-snake": "app.models.build_user",
        "run-billing-qualified": "src/index.runBilling",
    }
    for query_id, qualified_name in expected.items():
        ranked = queries[query_id]["baseline"]["explore"]["ranked_symbols"]
        assert ranked[0] == qualified_name, query_id
        assert queries[query_id]["baseline"]["explore"]["metrics"]["symbols"]["recall@1"] == 1.0


def test_report_document_is_deterministic_and_keeps_the_timestamp_out_of_compared_fields(
    scored: dict[str, Any],
) -> None:
    first = build_code_golden_report(scored, generated_at="2026-02-03T12:00:00+00:00")
    second = build_code_golden_report(scored, generated_at="2026-02-04T09:30:00+00:00")
    assert first["generated_at"] != second["generated_at"]
    for key in ("baseline", "variants", "queries", "golden_set", "scoring"):
        assert json.dumps(first[key], sort_keys=True) == json.dumps(second[key], sort_keys=True)
    compared = json.dumps(
        {key: first[key] for key in ("baseline", "variants", "queries")},
        sort_keys=True,
    )
    assert "2026-02-03" not in compared
    assert "generated_at" not in compared
    assert first["schema_version"] == 1
    assert first["command"] == "python -m mnemora.evaluation code-golden"
    assert first["golden_set"]["queries"] == 24
    assert first["golden_set"]["fixture_files"] == 15
    assert first["golden_set"]["manifest_verified"] is True
    assert first["scoring"]["recall_ks"] == list(RECALL_KS)
    assert first["scoring"]["hit_ks"] == list(HIT_KS)
    assert first["scoring"]["surfaces"] == list(SURFACES)
    assert first["scoring"]["units"] == list(UNITS)


def test_report_json_and_markdown_carry_the_baseline_and_the_ablations(
    scored: dict[str, Any],
) -> None:
    document = build_code_golden_report(scored, generated_at="2026-02-03T12:00:00+00:00")
    rendered = render_code_golden_json(document)
    assert rendered.endswith("\n")
    assert "NaN" not in rendered
    assert str(Path.home()) not in rendered
    payload = json.loads(rendered)
    assert payload["schema_version"] == 1
    assert payload["baseline"]["metrics"] == BASELINE_METRICS

    markdown = render_code_golden_markdown(document)
    assert "# Code golden-query evaluation report" in markdown
    assert "## Baseline metrics" in markdown
    assert "## Ablation variants" in markdown
    assert "| `guide` | `symbols` | 0.8056 | 0.9583 | 0.9583 | 0.9167 | 1.0000 |" in markdown
    for label in EXPECTED_DELTAS:
        assert f"`{label}`" in markdown
    assert "place-order-flow" in markdown
    assert "manifest_verified" in markdown or "Manifest verified" in markdown


def test_write_code_golden_report_writes_json_and_markdown(tmp_path: Path) -> None:
    scored = {
        "golden_set": {
            "queries": 1,
            "fixture_files": 1,
            "manifest_verified": True,
            "manifest_sha256": "0" * 64,
            "fixture": "fixture",
            "manifest": "manifest.json",
            "queries_file": "queries.json",
        },
        "scoring": {
            "top_k": 5,
            "recall_ks": list(RECALL_KS),
            "hit_ks": list(HIT_KS),
            "units": list(UNITS),
            "surfaces": list(SURFACES),
            "guide_max_bytes": 1200,
            "tight_guide_max_bytes": 600,
            "round_digits": 4,
        },
        "baseline": {"variant": BASELINE_VARIANT, "metrics": BASELINE_METRICS},
        "variants": [
            {
                "label": "full",
                "description": "shipped ranking",
                "parameters": {
                    "cochange": True,
                    "verified_tests": True,
                    "name_order": False,
                    "guide_max_bytes": 1200,
                },
                "metrics": BASELINE_METRICS,
                "deltas": _zero_deltas(),
                "changed_queries": [],
            }
        ],
        "queries": [
            {
                "id": "place-order-flow",
                "query": "place order",
                "expected_files": ["app/orders.py"],
                "expected_symbols": ["app.orders.place_order"],
                "baseline": {
                    "search": {
                        "ranked_symbols": ["app.orders.place_order"],
                        "ranked_files": ["app/orders.py"],
                        "metrics": BASELINE_METRICS["search"],
                    },
                    "explore": {
                        "ranked_symbols": ["app.orders.place_order"],
                        "ranked_files": ["app/orders.py"],
                        "metrics": BASELINE_METRICS["explore"],
                    },
                    "guide": {
                        "ranked_symbols": ["app.orders.place_order"],
                        "ranked_files": ["app/orders.py"],
                        "metrics": BASELINE_METRICS["guide"],
                    },
                },
                "variants": {"full": {"changed_surfaces": []}},
            }
        ],
        "notes": ["note"],
    }
    document = build_code_golden_report(scored, generated_at="2026-02-03T12:00:00+00:00")
    json_path, markdown_path = write_code_golden_report(document, tmp_path)
    assert json_path.name == JSON_FILENAME
    assert markdown_path.name == MARKDOWN_FILENAME
    assert json_path.parent == tmp_path
    assert json.loads(json_path.read_text(encoding="utf-8"))["schema_version"] == 1
    assert "# Code golden-query evaluation report" in markdown_path.read_text(encoding="utf-8")


def _zero_deltas() -> dict[str, dict[str, dict[str, float]]]:
    return {
        surface: {unit: {key: 0.0 for key in METRIC_KEYS} for unit in UNITS} for surface in SURFACES
    }


# --- CLI ------------------------------------------------------------------------------


def test_cli_code_golden_writes_the_report_and_prints_a_summary(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out_dir = tmp_path / "code-golden-out"
    assert cli.main(["code-golden", "--out", str(out_dir)]) == 0
    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    assert summary["baseline"]["variant"] == BASELINE_VARIANT
    assert summary["baseline"]["metrics"] == BASELINE_METRICS
    assert summary["golden_set"]["queries"] == 24
    assert summary["golden_set"]["manifest_verified"] is True
    assert [entry["label"] for entry in summary["variants"]] == [
        "full",
        "without_cochange",
        "without_verified_tests",
        "name_order_only",
        "tight_budget",
    ]
    json_path = out_dir / JSON_FILENAME
    markdown_path = out_dir / MARKDOWN_FILENAME
    assert summary["json"] == str(json_path)
    assert summary["markdown"] == str(markdown_path)
    assert json_path.is_file()
    assert markdown_path.is_file()
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["baseline"]["metrics"] == BASELINE_METRICS
    assert len(payload["queries"]) == 24
    assert str(Path.home()) not in json_path.read_text(encoding="utf-8")


def test_cli_code_golden_fails_with_exit_1_when_the_golden_set_is_invalid(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*_args: Any, **_kwargs: Any) -> Any:
        raise GoldenSetError("fixture file sha256 mismatch: app/orders.py")

    monkeypatch.setattr(cli, "evaluate_code_golden", fail)
    out_dir = tmp_path / "code-golden-bad"
    assert cli.main(["code-golden", "--out", str(out_dir)]) == 1
    err = capsys.readouterr().err
    assert "fixture file sha256 mismatch: app/orders.py" in err
    assert not (out_dir / JSON_FILENAME).exists()


def test_existing_subcommands_still_parse_with_the_code_golden_subcommand_added() -> None:
    parser = cli.build_parser()
    assert parser.parse_args(["run", "--check"]).command == "run"
    curation = parser.parse_args(["curation", "--out", "somewhere"])
    assert curation.command == "curation"
    assert curation.model is None
    golden = parser.parse_args(["code-golden", "--out", "somewhere"])
    assert golden.command == "code-golden"
    assert str(golden.out) == "somewhere"
    with pytest.raises(SystemExit):
        cli.main(["run", "--force-baseline"])
    with pytest.raises(SystemExit):
        parser.parse_args(["run", "--check", "--update-baseline"])


def test_spend_reporter_multi_word_and_case_variant_queries_pin_top_rank(
    scored: dict[str, Any],
) -> None:
    queries = {entry["id"]: entry for entry in scored["queries"]}
    pinned = {
        "spend-reporter-words": ("spend reporter", "src/spend.SpendReporter"),
        "spend-reporter-snake": ("spend_reporter", "src/spend.SpendReporter"),
        "spend-reporter-camel": ("spendReporter", "src/spend.SpendReporter"),
        "record-spend-words": ("record spend", "src/spend.recordSpend"),
        "record-spend-snake": ("record_spend", "src/spend.recordSpend"),
    }
    for query_id, (text, expected_symbol) in pinned.items():
        entry = queries[query_id]
        assert entry["query"] == text
        assert entry["expected_symbols"] == [expected_symbol]
        for surface in SURFACES:
            baseline = entry["baseline"][surface]
            assert baseline["ranked_symbols"][0] == expected_symbol, (query_id, surface)
            assert baseline["metrics"]["symbols"]["recall@1"] == 1.0
            assert baseline["metrics"]["symbols"]["recall@5"] == 1.0


def test_existing_queries_keep_legacy_recall_gates(scored: dict[str, Any]) -> None:
    new_ids = {
        "spend-reporter-words",
        "spend-reporter-snake",
        "spend-reporter-camel",
        "record-spend-words",
        "record-spend-snake",
        "spend-reporter-backticked",
        "order-service-place-dotted",
        "build-user-snake",
        "run-billing-qualified",
    }
    existing = [entry for entry in scored["queries"] if entry["id"] not in new_ids]
    assert len(existing) == 15
    legacy_recall1 = {"search": 0.6889, "explore": 0.6889, "guide": 0.6889}
    legacy_recall5 = {"search": 0.9333, "explore": 0.9333, "guide": 0.9}
    for surface in ("search", "explore", "guide"):
        symbols = [entry["baseline"][surface]["metrics"]["symbols"] for entry in existing]
        files = [entry["baseline"][surface]["metrics"]["files"] for entry in existing]
        assert (
            round(sum(item["recall@1"] for item in symbols) / len(symbols), 4)
            >= legacy_recall1[surface]
        )
        assert (
            round(sum(item["recall@5"] for item in symbols) / len(symbols), 4)
            >= legacy_recall5[surface]
        )
        assert all(item["recall@5"] == 1.0 for item in files)
    for surface in ("search", "explore"):
        for entry in existing:
            assert entry["baseline"][surface]["metrics"]["symbols"]["recall@5"] == 1.0, (
                entry["id"],
                surface,
            )


def test_relation_golden_queries_pin_callers_and_callees(scored: dict[str, Any]) -> None:
    relations = scored["relations"]
    assert {item["relation"] for item in relations} == {"callers", "callees"}
    assert all(item["passed"] is True for item in relations), relations
    by_id = {item["id"]: item for item in relations}
    assert (
        "app.invoices.InvoiceService.issue" in by_id["callers-render-invoice"]["expected_symbols"]
    )
    assert "app.orders.place_order" in by_id["callees-main"]["expected_symbols"]
    assert by_id["callers-spend-report"]["expected_symbols"] == ["src/spend.recordSpend"]
    assert by_id["callers-spend-report"]["observed_symbols"] == ["src/spend.recordSpend"]
    assert by_id["callees-record-spend"]["expected_symbols"] == ["src/spend.SpendReporter.report"]
    assert by_id["callees-record-spend"]["observed_symbols"] == ["src/spend.SpendReporter.report"]


def test_report_carries_relation_golden_queries(scored: dict[str, Any]) -> None:
    document = build_code_golden_report(scored, generated_at="2026-02-03T12:00:00+00:00")
    assert document["relations"] == scored["relations"]
    markdown = render_code_golden_markdown(document)
    assert "Relation golden queries" in markdown
    assert "callers-render-invoice" in markdown
