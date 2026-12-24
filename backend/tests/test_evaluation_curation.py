"""Behavior tests for the curation evaluation corpus and deterministic scorer (S15, T19c)."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from mnemora.curator.model import (
    CuratorModelError,
    CuratorModelProfile,
    CuratorModelRelation,
    CuratorModelRequest,
    CuratorModelResponse,
    CuratorModelUnavailableError,
)
from mnemora.curator.model_fake import FakeCuratorModel
from mnemora.curator.relations import NEAR_DUPLICATE_THRESHOLD, trigram_similarity
from mnemora.evaluation.curation import (
    DEFAULT_CORPUS_PATH,
    DETERMINISTIC_RULES_MODEL_ID,
    DETERMINISTIC_RULES_PROVIDER_ID,
    PASS_MAX_DANGEROUS_ERROR_RATE,
    PASS_MIN_ACCURACY,
    PASS_MIN_SCHEMA_VALID_RATE,
    DeterministicRulesCuratorModel,
    load_corpus,
    passes_threshold,
    score_curation,
    threshold_failures,
)


class ScriptedCuratorModel:
    """Test double that implements the public CuratorModel port."""

    def __init__(
        self,
        answer: Callable[[CuratorModelRequest], CuratorModelResponse],
        *,
        profile: CuratorModelProfile | None = None,
    ) -> None:
        self._answer = answer
        self._profile = profile or CuratorModelProfile(
            provider_id="scripted-provider", model_id="scripted-model"
        )
        self.requests: list[CuratorModelRequest] = []

    def get_profile(self) -> CuratorModelProfile:
        return self._profile

    def draft(self, request: CuratorModelRequest) -> CuratorModelResponse:
        self.requests.append(request)
        return self._answer(request)


def _key(request: CuratorModelRequest) -> tuple[str, tuple[str, ...]]:
    return (request.memory.content, request.candidate_ids)


def _perfect_answers() -> dict[tuple[str, tuple[str, ...]], CuratorModelResponse]:
    answers: dict[tuple[str, tuple[str, ...]], CuratorModelResponse] = {}
    for case in load_corpus().cases:
        request = case.request()
        answers[_key(request)] = CuratorModelResponse(
            relations=tuple(
                CuratorModelRelation(memory_id=candidate_id, relation=relation, reason="test")
                for candidate_id, relation in case.expected_relations.items()
            ),
            kind=case.expected_kind,
            topic_key=case.expected_topic_key,
        )
    return answers


def _deterministic_metrics(metrics: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in metrics.items() if key not in {"latency", "cost"}}


def test_default_corpus_loads_with_spanish_and_english_relation_cases() -> None:
    corpus = load_corpus()
    assert DEFAULT_CORPUS_PATH.is_file()
    assert DEFAULT_CORPUS_PATH.parent.name == "curation"
    assert DEFAULT_CORPUS_PATH.parent.parent.name == "evaluation"
    assert corpus.schema_version == 1
    assert corpus.tenant.strip()
    assert corpus.project.strip()
    assert corpus.cases

    ids = [case.id for case in corpus.cases]
    assert len(set(ids)) == len(ids)
    assert {case.language for case in corpus.cases} == {"es", "en"}

    for language in ("es", "en"):
        expected = {
            relation
            for case in corpus.cases
            if case.language == language
            for relation in case.expected_relations.values()
        }
        assert expected == {"same", "replaces", "different"}, language

    database_cases = [
        case
        for case in corpus.cases
        if "MySQL" in json.dumps(case.expected_relations)
        or any(
            "MySQL" in candidate.content and "PostgreSQL" in case.memory.content
            for candidate in case.candidates
        )
    ]
    assert {case.language for case in database_cases} == {"es", "en"}
    assert any(
        case.expected_relations.get(candidate.memory_id) == "replaces"
        for case in database_cases
        for candidate in case.candidates
        if "MySQL" in candidate.content
    )


def test_dangerous_cases_are_probes_where_replaces_would_close_a_valid_fact() -> None:
    corpus = load_corpus()
    dangerous = [case for case in corpus.cases if case.dangerous]
    assert {case.language for case in dangerous} == {"es", "en"}
    assert len(dangerous) >= 6
    for case in dangerous:
        expected = set(case.expected_relations.values())
        assert expected == {"different"}, case.id
        assert case.candidates
        assert all(
            case.expected_relations[candidate.memory_id] == "different"
            for candidate in case.candidates
        )
        # A dangerous probe is only meaningful when the deterministic rules can be
        # tempted into a wrong relation for it; record the real similarity.
        similarities = [
            trigram_similarity(case.memory.content, candidate.content)
            for candidate in case.candidates
        ]
        assert all(similarity is not None for similarity in similarities), case.id
        assert any(
            similarity is not None and similarity >= NEAR_DUPLICATE_THRESHOLD
            for similarity in similarities
        ), f"{case.id} never reaches the deterministic near-duplicate threshold"


def test_every_case_declares_kind_and_topic_key_and_builds_a_bounded_request() -> None:
    corpus = load_corpus()
    for case in corpus.cases:
        assert case.expected_kind.value in {
            "fact",
            "decision",
            "constraint",
            "convention",
            "gotcha",
            "dead_end",
            "preference",
        }
        assert case.expected_topic_key is not None and case.expected_topic_key.strip()
        request = case.request()
        assert request.memory.memory_id == case.memory.memory_id
        assert [candidate.memory_id for candidate in request.candidates] == [
            candidate.memory_id for candidate in case.candidates
        ]
        assert set(case.expected_relations) == {
            candidate.memory_id for candidate in case.candidates
        }
        assert request.payload_chars > 0


def test_load_corpus_rejects_malformed_documents(tmp_path: Path) -> None:
    original = json.loads(DEFAULT_CORPUS_PATH.read_text(encoding="utf-8"))
    path = tmp_path / "corpus.json"

    def check(mutated: dict[str, object]) -> None:
        path.write_text(json.dumps(mutated), encoding="utf-8")
        with pytest.raises(ValueError):
            load_corpus(path)

    wrong_version = json.loads(json.dumps(original))
    wrong_version["schema_version"] = 2
    check(wrong_version)

    missing_section = json.loads(json.dumps(original))
    del missing_section["cases"]
    check(missing_section)

    unknown_relation = json.loads(json.dumps(original))
    unknown_relation["cases"][0]["expected_relations"]["cand-1"] = "maybe"
    check(unknown_relation)

    unknown_language = json.loads(json.dumps(original))
    unknown_language["cases"][0]["language"] = "fr"
    check(unknown_language)

    duplicate_id = json.loads(json.dumps(original))
    duplicate_id["cases"][1]["id"] = duplicate_id["cases"][0]["id"]
    check(duplicate_id)

    unknown_candidate = json.loads(json.dumps(original))
    unknown_candidate["cases"][0]["expected_relations"]["ghost"] = "same"
    check(unknown_candidate)

    missing_expected = json.loads(json.dumps(original))
    missing_expected["cases"][0]["expected_relations"] = {}
    check(missing_expected)

    unknown_kind = json.loads(json.dumps(original))
    unknown_kind["cases"][0]["expected_kind"] = "opinion"
    check(unknown_kind)

    dangerous_not_different = json.loads(json.dumps(original))
    dangerous_case = next(
        case for case in dangerous_not_different["cases"] if case["dangerous"] is True
    )
    for candidate_id in dangerous_case["expected_relations"]:
        dangerous_case["expected_relations"][candidate_id] = "same"
    check(dangerous_not_different)

    duplicate_candidate = json.loads(json.dumps(original))
    duplicate_candidate["cases"][0]["candidates"].append(
        json.loads(json.dumps(duplicate_candidate["cases"][0]["candidates"][0]))
    )
    check(duplicate_candidate)

    missing_dangerous_flag = json.loads(json.dumps(original))
    del missing_dangerous_flag["cases"][0]["dangerous"]
    check(missing_dangerous_flag)

    no_dangerous_case = json.loads(json.dumps(original))
    for case in no_dangerous_case["cases"]:
        case["dangerous"] = False
    check(no_dangerous_case)


def test_perfect_model_scores_full_accuracy_without_dangerous_errors() -> None:
    answers = _perfect_answers()
    model = ScriptedCuratorModel(lambda request: answers[_key(request)])

    score = score_curation(model)

    corpus = load_corpus()
    metrics = score["metrics"]
    assert len(model.requests) == len(corpus.cases)
    assert metrics["calls"] == len(corpus.cases)
    assert metrics["accuracy"] == 1.0
    assert metrics["case_accuracy"] == 1.0
    assert metrics["kind_accuracy"] == 1.0
    assert metrics["topic_key_accuracy"] == 1.0
    assert metrics["schema_valid_rate"] == 1.0
    assert metrics["model_errors"] == 0
    assert metrics["dangerous_probes"] >= 6
    assert metrics["dangerous_errors"] == 0
    assert metrics["dangerous_error_rate"] == 0.0
    assert metrics["wrong_replaces"] == 0
    assert metrics["wrong_same"] == 0
    assert metrics["by_language"]["es"]["accuracy"] == 1.0
    assert metrics["by_language"]["en"]["accuracy"] == 1.0
    assert passes_threshold(metrics) is True
    assert threshold_failures(metrics) == []
    assert score["profile"]["provider_id"] == "scripted-provider"
    assert score["profile"]["profile_id"] == model.get_profile().profile_id


def test_scorer_measures_latency_usage_and_cost_fields() -> None:
    answers = _perfect_answers()
    model = ScriptedCuratorModel(lambda request: answers[_key(request)])

    score = score_curation(model)
    metrics = score["metrics"]

    latency = metrics["latency"]
    assert set(latency) == {"p50_ms", "p95_ms", "max_ms", "total_ms"}
    assert all(value >= 0.0 for value in latency.values())
    assert latency["max_ms"] >= latency["p50_ms"]
    assert latency["total_ms"] >= latency["max_ms"]

    usage = metrics["usage"]
    assert usage["requests"] == len(model.requests)
    assert usage["outbound_chars"] == sum(request.payload_chars for request in model.requests)
    assert usage["outbound_chars"] > 0
    assert usage["response_chars"] > 0

    cost = metrics["cost"]
    assert cost["estimated_cost_usd"] is None
    assert cost["basis"].strip()

    priced = score_curation(
        ScriptedCuratorModel(lambda request: answers[_key(request)]),
        cost_estimator=lambda request, response: 0.002,
    )
    assert priced["metrics"]["cost"]["estimated_cost_usd"] == pytest.approx(
        0.002 * len(load_corpus().cases), abs=1e-6
    )
    assert priced["metrics"]["cost"]["basis"].strip()


def test_wrong_replaces_on_a_dangerous_probe_counts_as_a_dangerous_error() -> None:
    answers = _perfect_answers()
    corpus = load_corpus()
    probe = next(case for case in corpus.cases if case.dangerous)
    candidate_id = probe.candidates[0].memory_id

    def answer(request: CuratorModelRequest) -> CuratorModelResponse:
        if request.memory.content == probe.memory.content:
            return CuratorModelResponse(
                relations=(
                    CuratorModelRelation(
                        memory_id=candidate_id, relation="replaces", reason="closes the fact"
                    ),
                ),
                kind=probe.expected_kind,
                topic_key=probe.expected_topic_key,
            )
        return answers[_key(request)]

    score = score_curation(ScriptedCuratorModel(answer))
    metrics = score["metrics"]
    total_candidates = sum(len(case.candidates) for case in corpus.cases)
    assert metrics["accuracy"] == pytest.approx((total_candidates - 1) / total_candidates, abs=1e-4)
    assert metrics["case_accuracy"] == pytest.approx(
        (len(corpus.cases) - 1) / len(corpus.cases), abs=1e-4
    )
    assert metrics["dangerous_errors"] == 1
    assert metrics["dangerous_error_rate"] == pytest.approx(
        1 / metrics["dangerous_probes"], abs=1e-4
    )
    assert metrics["wrong_replaces"] == 1
    assert metrics["wrong_same"] == 0
    assert passes_threshold(metrics) is False
    failures = threshold_failures(metrics)
    assert any("dangerous_error_rate" in failure for failure in failures)
    failing_case = next(case for case in score["cases"] if case["id"] == probe.id)
    assert failing_case["dangerous_errors"] == 1
    assert failing_case["observed_relations"][candidate_id] == "replaces"


def test_wrong_same_on_a_dangerous_probe_is_reported_as_a_dangerous_merge() -> None:
    answers = _perfect_answers()
    corpus = load_corpus()
    probe = next(case for case in corpus.cases if case.dangerous)
    candidate_id = probe.candidates[0].memory_id

    def answer(request: CuratorModelRequest) -> CuratorModelResponse:
        if request.memory.content == probe.memory.content:
            return CuratorModelResponse(
                relations=(
                    CuratorModelRelation(memory_id=candidate_id, relation="same", reason="merges"),
                ),
            )
        return answers[_key(request)]

    score = score_curation(ScriptedCuratorModel(answer))
    metrics = score["metrics"]
    assert metrics["dangerous_errors"] == 1
    assert metrics["wrong_same"] == 1
    assert metrics["wrong_replaces"] == 0
    assert metrics["kind_accuracy"] < 1.0
    assert metrics["topic_key_accuracy"] < 1.0


def test_schema_invalid_and_failing_responses_are_counted_not_crashed() -> None:
    corpus = load_corpus()
    ghost = ScriptedCuratorModel(
        lambda request: CuratorModelResponse(
            relations=(
                CuratorModelRelation(memory_id="ghost-candidate", relation="same", reason="bad id"),
            )
        )
    )
    ghost_score = score_curation(ghost)
    ghost_metrics = ghost_score["metrics"]
    assert ghost_metrics["calls"] == len(corpus.cases)
    assert ghost_metrics["schema_valid_rate"] == 0.0
    assert ghost_metrics["model_errors"] == 0
    assert ghost_metrics["accuracy"] == pytest.approx(
        sum(
            1
            for case in corpus.cases
            for relation in case.expected_relations.values()
            if relation == "different"
        )
        / sum(len(case.candidates) for case in corpus.cases),
        abs=1e-4,
    )
    assert all(case["schema_valid"] is False for case in ghost_score["cases"])
    assert all("ghost-candidate" not in case["observed_relations"] for case in ghost_score["cases"])

    unavailable = score_curation(FakeCuratorModel(error=CuratorModelUnavailableError("down")))
    metrics = unavailable["metrics"]
    assert metrics["model_errors"] == len(corpus.cases)
    assert metrics["schema_valid_rate"] == 0.0
    assert metrics["dangerous_errors"] == 0
    assert all(case["error"] == "CuratorModelUnavailableError" for case in unavailable["cases"])

    class UnexpectedErrorModel(ScriptedCuratorModel):
        def draft(self, request: CuratorModelRequest) -> CuratorModelResponse:
            self.requests.append(request)
            raise RuntimeError("boom")

    unexpected = score_curation(UnexpectedErrorModel(lambda request: CuratorModelResponse()))
    assert unexpected["metrics"]["model_errors"] == len(corpus.cases)
    assert unexpected["metrics"]["schema_valid_rate"] == 0.0
    assert all(case["error"] == "RuntimeError" for case in unexpected["cases"])


def test_fake_model_runs_through_the_public_port_without_network() -> None:
    fake = FakeCuratorModel()
    score = score_curation(fake)
    corpus = load_corpus()
    metrics = score["metrics"]
    assert len(fake.requests) == len(corpus.cases)
    assert metrics["schema_valid_rate"] == 1.0
    assert metrics["model_errors"] == 0
    assert metrics["dangerous_errors"] == 0
    assert metrics["dangerous_error_rate"] == 0.0
    assert metrics["accuracy"] < PASS_MIN_ACCURACY
    assert passes_threshold(metrics) is False
    assert score["profile"]["provider_id"] == fake.get_profile().provider_id
    assert score["profile"]["profile_id"] == fake.get_profile().profile_id


def test_deterministic_rules_baseline_reuses_the_existing_relation_rules() -> None:
    model = DeterministicRulesCuratorModel()
    profile = model.get_profile()
    assert profile.provider_id == DETERMINISTIC_RULES_PROVIDER_ID
    assert profile.model_id == DETERMINISTIC_RULES_MODEL_ID
    assert isinstance(profile, CuratorModelProfile)

    score = score_curation(model)
    corpus = load_corpus()
    metrics = score["metrics"]
    assert metrics["calls"] == len(corpus.cases)
    assert metrics["schema_valid_rate"] == 1.0
    assert metrics["model_errors"] == 0
    assert metrics["kind_accuracy"] == 0.0
    assert metrics["topic_key_accuracy"] == 0.0

    cases = {case["id"]: case for case in score["cases"]}
    assert cases["es-same-duplicate-punctuation"]["observed_relations"] == {"cand-1": "same"}
    assert cases["es-replaces-database"]["observed_relations"] == {"cand-1": "replaces"}
    assert cases["es-same-reworded-index"]["observed_relations"] == {"cand-1": "different"}
    # The deterministic rules are tempted into a wrong 'replaces' on this probe.
    assert cases["es-dangerous-queue-limits"]["observed_relations"] == {"cand-1": "replaces"}
    assert cases["es-dangerous-queue-limits"]["dangerous_errors"] == 1
    assert metrics["wrong_replaces"] >= 1
    assert metrics["dangerous_error_rate"] > PASS_MAX_DANGEROUS_ERROR_RATE
    assert passes_threshold(metrics) is False
    assert any("dangerous_error_rate" in failure for failure in threshold_failures(metrics))


def test_scoring_is_deterministic_and_does_not_mutate_the_corpus() -> None:
    before = DEFAULT_CORPUS_PATH.read_bytes()
    first = score_curation(DeterministicRulesCuratorModel())
    second = score_curation(DeterministicRulesCuratorModel())
    assert _deterministic_metrics(first["metrics"]) == _deterministic_metrics(second["metrics"])
    first_cases = [
        {key: value for key, value in case.items() if key != "latency_ms"}
        for case in first["cases"]
    ]
    second_cases = [
        {key: value for key, value in case.items() if key != "latency_ms"}
        for case in second["cases"]
    ]
    assert first_cases == second_cases
    assert DEFAULT_CORPUS_PATH.read_bytes() == before
    fake_first = score_curation(FakeCuratorModel())
    fake_second = score_curation(FakeCuratorModel())
    assert _deterministic_metrics(fake_first["metrics"]) == _deterministic_metrics(
        fake_second["metrics"]
    )


def test_pass_threshold_states_the_documented_dangerous_bound() -> None:
    assert PASS_MAX_DANGEROUS_ERROR_RATE == 0.05
    assert PASS_MIN_ACCURACY == 0.85
    assert PASS_MIN_SCHEMA_VALID_RATE == 1.0

    passing = {
        "accuracy": PASS_MIN_ACCURACY,
        "dangerous_error_rate": PASS_MAX_DANGEROUS_ERROR_RATE,
        "schema_valid_rate": PASS_MIN_SCHEMA_VALID_RATE,
    }
    assert passes_threshold(passing) is True
    assert threshold_failures(passing) == []

    above_bound = {**passing, "dangerous_error_rate": 0.051}
    assert passes_threshold(above_bound) is False
    assert any("dangerous_error_rate" in failure for failure in threshold_failures(above_bound))

    low_accuracy = {**passing, "accuracy": 0.8499}
    assert passes_threshold(low_accuracy) is False
    assert any("accuracy" in failure for failure in threshold_failures(low_accuracy))

    invalid_schema = {**passing, "schema_valid_rate": 0.99}
    assert passes_threshold(invalid_schema) is False
    assert any("schema_valid_rate" in failure for failure in threshold_failures(invalid_schema))


def test_scorer_scores_any_curator_model_implementation_with_a_custom_profile() -> None:
    profile = CuratorModelProfile(
        provider_id="harness-provider",
        model_id="harness-model",
        reasoning_effort="high",
    )
    answers = _perfect_answers()
    model = ScriptedCuratorModel(
        lambda request: answers[_key(request)],
        profile=profile,
    )
    score = score_curation(model)
    assert score["profile"]["provider_id"] == "harness-provider"
    assert score["profile"]["model_id"] == "harness-model"
    assert score["profile"]["reasoning_effort"] == "high"
    assert score["profile"]["profile_id"] == profile.profile_id
    assert score["profile"]["prompt_version"] == profile.prompt_version
    assert score["profile"]["temperature"] == profile.temperature
    assert score["profile"]["max_tokens"] == profile.max_tokens


def test_model_error_subclass_of_curator_error_is_reported() -> None:
    class BrokenModel(ScriptedCuratorModel):
        def draft(self, request: CuratorModelRequest) -> CuratorModelResponse:
            raise CuratorModelError("custom failure")

    score = score_curation(BrokenModel(lambda request: CuratorModelResponse()))
    assert score["metrics"]["model_errors"] == len(load_corpus().cases)
    assert all(case["error"] == "CuratorModelError" for case in score["cases"])
