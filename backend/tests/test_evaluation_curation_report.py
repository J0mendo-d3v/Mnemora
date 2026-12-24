"""Behavior tests for the curation model selection report and its CLI (S15, T19c)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from mnemora.curator.model import (
    CuratorModelProfile,
    CuratorModelRelation,
    CuratorModelRequest,
    CuratorModelResponse,
)
from mnemora.curator.model_fake import FakeCuratorModel
from mnemora.evaluation import cli
from mnemora.evaluation.curation import (
    PASS_MAX_DANGEROUS_ERROR_RATE,
    PASS_MIN_ACCURACY,
    DeterministicRulesCuratorModel,
    load_corpus,
    score_curation,
)
from mnemora.evaluation.curation_report import (
    build_selection_report,
    default_model_entries,
    render_selection_report_json,
    render_selection_report_markdown,
    write_selection_report,
)


class _PerfectModel:
    """A minimal CuratorModel that answers every corpus case correctly."""

    def __init__(self, profile: CuratorModelProfile) -> None:
        self._profile = profile
        self._answers = {
            (
                case.memory.content,
                tuple(candidate.memory_id for candidate in case.candidates),
            ): CuratorModelResponse(
                relations=tuple(
                    CuratorModelRelation(memory_id=candidate_id, relation=relation, reason="ok")
                    for candidate_id, relation in case.expected_relations.items()
                ),
                kind=case.expected_kind,
                topic_key=case.expected_topic_key,
            )
            for case in load_corpus().cases
        }

    def get_profile(self) -> CuratorModelProfile:
        return self._profile

    def draft(self, request: CuratorModelRequest) -> CuratorModelResponse:
        return self._answers[(request.memory.content, request.candidate_ids)]


def _entries() -> list[tuple[str, Any, bool]]:
    return [
        ("deterministic-rules", DeterministicRulesCuratorModel(), True),
        ("fake-curator", FakeCuratorModel(), True),
    ]


def _scored(label: str, model: Any, *, synthetic: bool) -> tuple[str, dict[str, Any], bool]:
    return (label, score_curation(model), synthetic)


def test_default_entries_cover_the_deterministic_rules_and_the_fake() -> None:
    entries = default_model_entries()
    labels = [label for label, _model, _synthetic in entries]
    assert labels == ["deterministic-rules", "fake-curator"]
    assert all(synthetic for _label, _model, synthetic in entries)


def test_report_records_each_model_and_marks_synthetic_runs() -> None:
    entries = _entries()
    scored = [_scored(label, model, synthetic=synthetic) for label, model, synthetic in entries]
    document = build_selection_report(
        scored,
        generated_at="2026-02-03T12:00:00+00:00",
    )
    assert document["schema_version"] == 1
    assert document["generated_at"] == "2026-02-03T12:00:00+00:00"
    assert document["pass_threshold"] == {
        "max_dangerous_error_rate": PASS_MAX_DANGEROUS_ERROR_RATE,
        "min_accuracy": PASS_MIN_ACCURACY,
        "min_schema_valid_rate": 1.0,
    }
    models = {entry["label"]: entry for entry in document["models"]}
    assert set(models) == {"deterministic-rules", "fake-curator"}
    assert models["deterministic-rules"]["synthetic"] is True
    assert models["deterministic-rules"]["passes"] is False
    assert models["deterministic-rules"]["threshold_failures"]
    assert models["deterministic-rules"]["metrics"]["dangerous_error_rate"] > 0
    assert models["fake-curator"]["synthetic"] is True
    assert models["fake-curator"]["passes"] is False
    assert models["fake-curator"]["metrics"]["schema_valid_rate"] == 1.0
    assert document["real_model_evaluated"] is False
    assert document["selected"] is None
    assert document["selected_reason"].strip()
    assert any("no real model" in note.lower() for note in document["notes"])


def test_report_selects_the_cheapest_passing_model_when_cost_is_known() -> None:
    cheap_profile = CuratorModelProfile(provider_id="remote", model_id="cheap-model")
    pricey_profile = CuratorModelProfile(provider_id="remote", model_id="pricey-model")
    cheap = score_curation(
        _PerfectModel(cheap_profile), cost_estimator=lambda request, response: 0.001
    )
    pricey = score_curation(
        _PerfectModel(pricey_profile), cost_estimator=lambda request, response: 0.01
    )
    document = build_selection_report(
        [
            ("pricey", pricey, False),
            ("cheap", cheap, False),
            ("rules", score_curation(DeterministicRulesCuratorModel()), True),
        ],
        generated_at="2026-02-03T12:00:00+00:00",
    )
    assert document["selected"] == "cheap"
    assert document["real_model_evaluated"] is True
    models = {entry["label"]: entry for entry in document["models"]}
    assert models["cheap"]["passes"] is True
    assert models["pricey"]["passes"] is True
    assert models["rules"]["passes"] is False
    assert not any("no real model" in note.lower() for note in document["notes"])


def test_report_selects_by_latency_then_accuracy_when_cost_is_unknown() -> None:
    low = score_curation(_PerfectModel(CuratorModelProfile(provider_id="p", model_id="low")))
    high = score_curation(_PerfectModel(CuratorModelProfile(provider_id="p", model_id="high")))
    low["metrics"]["latency"] = {"p50_ms": 1.0, "p95_ms": 2.0, "max_ms": 3.0, "total_ms": 4.0}
    high["metrics"]["latency"] = {"p50_ms": 2.0, "p95_ms": 5.0, "max_ms": 6.0, "total_ms": 7.0}
    document = build_selection_report(
        [("slow", high, False), ("fast", low, False)],
        generated_at="2026-02-03T12:00:00+00:00",
    )
    assert document["selected"] == "fast"
    assert [entry["label"] for entry in document["models"]] == ["slow", "fast"]


def test_report_json_is_deterministic_and_markdown_states_the_threshold() -> None:
    scored = [_scored(label, model, synthetic=synthetic) for label, model, synthetic in _entries()]
    document = build_selection_report(scored, generated_at="2026-02-03T12:00:00+00:00")
    first = render_selection_report_json(document)
    second = render_selection_report_json(document)
    assert first == second
    payload = json.loads(first)
    assert payload["schema_version"] == 1
    assert "NaN" not in first
    assert str(Path.home()) not in first

    markdown = render_selection_report_markdown(document)
    assert "# Curation model selection report" in markdown
    assert "## Pass threshold" in markdown
    assert f"`max_dangerous_error_rate` | {PASS_MAX_DANGEROUS_ERROR_RATE:.4f}" in markdown
    assert f"`min_accuracy` | {PASS_MIN_ACCURACY:.4f}" in markdown
    assert "`min_schema_valid_rate` | 1.0000" in markdown
    assert "## Models" in markdown
    assert "`deterministic-rules`" in markdown
    assert "`fake-curator`" in markdown
    assert "## Selection" in markdown
    assert "No real model was evaluated in this environment" in markdown
    assert "## Notes" in markdown


def test_write_selection_report_writes_json_and_markdown(tmp_path: Path) -> None:
    scored = [_scored(label, model, synthetic=synthetic) for label, model, synthetic in _entries()]
    document = build_selection_report(scored, generated_at="2026-02-03T12:00:00+00:00")
    json_path, markdown_path = write_selection_report(document, tmp_path)
    assert json_path.name == "curation-selection.json"
    assert markdown_path.name == "curation-selection.md"
    assert json_path.parent == tmp_path
    assert json.loads(json_path.read_text(encoding="utf-8"))["models"]
    assert "# Curation model selection report" in markdown_path.read_text(encoding="utf-8")


def test_cli_curation_writes_the_baseline_report_without_network(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MNEMORA_CURATOR_MODEL_ENDPOINT", raising=False)
    monkeypatch.delenv("MNEMORA_CURATOR_MODEL", raising=False)
    out_dir = tmp_path / "curation-out"
    assert cli.main(["curation", "--out", str(out_dir)]) == 0
    captured = capsys.readouterr()
    assert captured.out.strip()
    json_path = out_dir / "curation-selection.json"
    markdown_path = out_dir / "curation-selection.md"
    assert json_path.is_file()
    assert markdown_path.is_file()
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    labels = [entry["label"] for entry in payload["models"]]
    assert labels == ["deterministic-rules", "fake-curator"]
    assert payload["real_model_evaluated"] is False
    assert payload["selected"] is None
    assert payload["pass_threshold"]["max_dangerous_error_rate"] == PASS_MAX_DANGEROUS_ERROR_RATE
    assert "No real model was evaluated in this environment" in markdown_path.read_text(
        encoding="utf-8"
    )
    assert str(Path.home()) not in json_path.read_text(encoding="utf-8")


def test_cli_curation_refuses_http_transport_without_configuration(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MNEMORA_CURATOR_MODEL_ENDPOINT", raising=False)
    monkeypatch.delenv("MNEMORA_CURATOR_MODEL", raising=False)
    out_dir = tmp_path / "curation-http"
    assert cli.main(["curation", "--out", str(out_dir), "--model", "http"]) == 2
    err = capsys.readouterr().err
    assert "curator model" in err
    assert not (out_dir / "curation-selection.json").exists()


def test_cli_curation_refuses_http_transport_without_confirmation(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "MNEMORA_CURATOR_MODEL_ENDPOINT", "http://127.0.0.1:11434/v1/chat/completions"
    )
    monkeypatch.setenv("MNEMORA_CURATOR_MODEL", "local-cpu-model")
    monkeypatch.setenv("MNEMORA_CURATOR_MODEL_CONSENT_FILE", str(tmp_path / "consent.json"))
    out_dir = tmp_path / "curation-http"
    assert cli.main(["curation", "--out", str(out_dir), "--model", "http"]) == 2
    err = capsys.readouterr().err
    assert "confirmation" in err
    assert "http://127.0.0.1:11434/v1/chat/completions" in err
    assert "local-cpu-model" in err
    assert not (out_dir / "curation-selection.json").exists()


def test_cli_curation_scores_a_supplied_local_profile_through_the_http_transport(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mnemora.config.curator_model import CuratorModelSettings
    from mnemora.curator.model import CuratorModelMemory, CuratorModelRequest
    from mnemora.curator.model_consent import CuratorModelConsentStore

    endpoint = "http://127.0.0.1:11434/v1/chat/completions"
    model_id = "local-cpu-model"
    consent_path = tmp_path / "consent.json"
    consent = CuratorModelConsentStore(consent_path)
    consent.confirm(provider=endpoint, model=model_id)
    monkeypatch.setenv("MNEMORA_CURATOR_MODEL_ENDPOINT", endpoint)
    monkeypatch.setenv("MNEMORA_CURATOR_MODEL", model_id)
    monkeypatch.setenv("MNEMORA_CURATOR_MODEL_CONSENT_FILE", str(consent_path))
    monkeypatch.setenv("MNEMORA_DATABASE_PATH", str(tmp_path / "mnemora.db"))

    requests: list[CuratorModelRequest] = []

    class FakeHttpClient:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        def __enter__(self) -> FakeHttpClient:
            return self

        def __exit__(self, *_exc: object) -> None:
            return None

        def post(self, url: str, **kwargs: object) -> Any:
            import httpx

            body = kwargs["json"]
            payload = json.loads(body["messages"][1]["content"])  # type: ignore[index]
            request = CuratorModelRequest(
                memory=CuratorModelMemory.model_validate(payload["memory"]),
                candidates=tuple(
                    CuratorModelMemory.model_validate(candidate)
                    for candidate in payload["candidates"]
                ),
                excerpts=tuple(payload["excerpts"]),
            )
            requests.append(request)
            case = next(
                case
                for case in load_corpus().cases
                if case.memory.content == request.memory.content
            )
            content = json.dumps(
                {
                    "relations": [
                        {"memory_id": cid, "relation": relation, "reason": "ok"}
                        for cid, relation in case.expected_relations.items()
                    ],
                    "kind": case.expected_kind.value,
                    "topic_key": case.expected_topic_key,
                }
            )
            return httpx.Response(
                200,
                json={"choices": [{"message": {"role": "assistant", "content": content}}]},
            )

    monkeypatch.setattr(
        "mnemora.curator.model_http.httpx.Client",
        lambda *args, **kwargs: FakeHttpClient(*args, **kwargs),
    )

    out_dir = tmp_path / "curation-http"
    assert (
        cli.main(
            [
                "curation",
                "--out",
                str(out_dir),
                "--model",
                "http",
                "--cost-per-request",
                "0.0005",
            ]
        )
        == 0
    )
    payload = json.loads((out_dir / "curation-selection.json").read_text(encoding="utf-8"))
    assert len(requests) == len(load_corpus().cases)
    assert [entry["label"] for entry in payload["models"]] == ["http-transport"]
    entry = payload["models"][0]
    assert entry["synthetic"] is False
    assert entry["provider_id"] == endpoint
    assert entry["model_id"] == model_id
    assert entry["passes"] is True
    assert entry["metrics"]["accuracy"] == 1.0
    assert entry["metrics"]["cost"]["estimated_cost_usd"] == pytest.approx(
        0.0005 * len(load_corpus().cases), abs=1e-6
    )
    assert payload["selected"] == "http-transport"
    assert payload["real_model_evaluated"] is True
    assert "No real model was evaluated in this environment." not in (
        out_dir / "curation-selection.md"
    ).read_text(encoding="utf-8")
    assert CuratorModelSettings(endpoint=endpoint, model=model_id).configured is True


def test_cli_curation_model_flag_selects_a_subset(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out_dir = tmp_path / "curation-rules-only"
    assert cli.main(["curation", "--out", str(out_dir), "--model", "rules"]) == 0
    payload = json.loads((out_dir / "curation-selection.json").read_text(encoding="utf-8"))
    assert [entry["label"] for entry in payload["models"]] == ["deterministic-rules"]
    assert payload["real_model_evaluated"] is False


def test_curation_subcommand_help_describes_the_threshold_and_models() -> None:
    parser = cli.build_parser()
    text = parser.format_help()
    assert "curation" in text
    curation_parser = next(
        action for action in parser._actions if getattr(action, "choices", None)
    ).choices["curation"]
    help_text = curation_parser.format_help()
    assert "--model" in help_text
    assert "rules" in help_text
    assert "fake" in help_text
    assert "http" in help_text
    assert "--out" in help_text


def test_existing_run_subcommand_help_and_usage_stay_intact() -> None:
    parser = cli.build_parser()
    text = parser.format_help()
    assert "run" in text
    assert "curation" in text
    run_parser = next(
        action for action in parser._actions if getattr(action, "choices", None)
    ).choices["run"]
    run_help = run_parser.format_help()
    assert "--out" in run_help
    assert "--check" in run_help
    assert "--update-baseline" in run_help
    assert "--quick" in run_help
    assert "--force-baseline" in run_help
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["run", "--check", "--update-baseline"])
    assert exc_info.value.code == 2


def test_cli_curation_default_out_dir_is_under_the_evaluation_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("MNEMORA_EVALUATION_DIR", raising=False)
    monkeypatch.setenv("MNEMORA_DATABASE_PATH", str(tmp_path / "mnemora.db"))
    assert cli.main(["curation", "--model", "rules"]) == 0
    capsys.readouterr()
    assert (tmp_path / "evaluation" / "curation" / "curation-selection.json").is_file()
    assert (tmp_path / "evaluation" / "curation" / "curation-selection.md").is_file()
