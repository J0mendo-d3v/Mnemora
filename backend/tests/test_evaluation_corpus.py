"""Structure and self-consistency tests for the memory lifecycle evaluation corpus (S13)."""

from __future__ import annotations

import json
from datetime import UTC
from pathlib import Path

import pytest

from mnemora.code_intel.paths import validate_relative_path
from mnemora.curator.relations import NEAR_DUPLICATE_THRESHOLD, trigram_similarity
from mnemora.evaluation.memory_lifecycle import DEFAULT_CORPUS_PATH, load_corpus


def test_default_corpus_loads_and_is_committed_inside_evaluation_directory() -> None:
    corpus = load_corpus()
    assert DEFAULT_CORPUS_PATH.is_file()
    assert DEFAULT_CORPUS_PATH.parent.name == "memory_lifecycle"
    assert DEFAULT_CORPUS_PATH.parent.parent.name == "evaluation"
    assert corpus.schema_version == 1
    assert corpus.reference_now.tzinfo is not None
    assert corpus.reference_now.utcoffset() == UTC.utcoffset(None)


def test_replaced_fact_cases_have_unique_identities_and_ordered_versions() -> None:
    corpus = load_corpus()
    assert len(corpus.replaced_facts) >= 3
    case_ids = [case.id for case in corpus.replaced_facts]
    assert len(set(case_ids)) == len(case_ids)
    for case in corpus.replaced_facts:
        assert len(case.versions) >= 2
        labels = [version.label for version in case.versions]
        assert len(set(labels)) == len(labels)
        starts = [version.valid_from for version in case.versions]
        assert starts == sorted(starts)
        assert len(set(starts)) == len(starts)
        assert all(version.valid_from < corpus.reference_now for version in case.versions)
        assert case.versions[-1].valid_from < corpus.reference_now
        assert case.query.strip()


def test_as_of_questions_cover_before_during_and_after_changes() -> None:
    corpus = load_corpus()
    cases = {case.id: case for case in corpus.replaced_facts}
    assert corpus.as_of_questions
    question_ids = [question.id for question in corpus.as_of_questions]
    assert len(set(question_ids)) == len(question_ids)
    covered_scenarios = {question.scenario for question in corpus.as_of_questions}
    assert covered_scenarios == set(cases)
    positions: set[str] = set()
    for question in corpus.as_of_questions:
        case = cases[question.scenario]
        labels = [version.label for version in case.versions]
        assert question.expected in labels
        expected_version = next(v for v in case.versions if v.label == question.expected)
        assert expected_version.valid_from <= question.as_of
        if question.as_of < case.versions[1].valid_from:
            positions.add("before")
        elif question.expected == labels[-1] and question.as_of > case.versions[-1].valid_from:
            positions.add("after")
        else:
            positions.add("during")
    assert {"before", "during", "after"} <= positions
    rolled_back = [
        case
        for case in corpus.replaced_facts
        if case.versions[0].content == case.versions[-1].content
    ]
    assert rolled_back, "the corpus must include a fact that returns to an earlier value"


def test_conflict_pairs_record_detection_expectations_and_calibration_gaps() -> None:
    corpus = load_corpus()
    assert len(corpus.conflicts) >= 10
    pair_ids = [pair.id for pair in corpus.conflicts]
    assert len(set(pair_ids)) == len(pair_ids)
    labels = {pair.label for pair in corpus.conflicts}
    assert labels == {"related", "unrelated"}
    related = [pair for pair in corpus.conflicts if pair.label == "related"]
    unrelated = [pair for pair in corpus.conflicts if pair.label == "unrelated"]
    assert len(related) >= 5 and len(unrelated) >= 5
    for pair in corpus.conflicts:
        similarity = trigram_similarity(pair.first, pair.second)
        expected_detection = similarity is not None and similarity >= NEAR_DUPLICATE_THRESHOLD
        assert pair.expected_detection is expected_detection
        assert pair.reference_similarity == pytest.approx(
            round(similarity or 0.0, 4) if similarity is not None else 0.0, abs=1e-4
        )
        gap = (pair.label == "related" and not expected_detection) or (
            pair.label == "unrelated" and expected_detection
        )
        assert pair.calibration_gap is gap
        if gap:
            assert pair.calibration_note, f"{pair.id} documents its calibration gap"
        if pair.expected_detection and pair.label == "related":
            assert pair.expected_suggestion in {"same", "replaces"}


def test_anchor_corpus_files_are_relative_and_have_memories() -> None:
    corpus = load_corpus()
    assert corpus.anchors.files
    paths = [item.path for item in corpus.anchors.files]
    assert len(set(paths)) == len(paths)
    for item in corpus.anchors.files:
        assert validate_relative_path(item.path) == item.path
        assert item.source.strip()
        assert item.memories
        assert len(set(item.memories)) == len(item.memories)
        assert all(text.strip() for text in item.memories)


def test_session_index_corpus_exceeds_the_default_character_limit() -> None:
    corpus = load_corpus()
    index = corpus.session_index
    active = [item for item in index.memories if item.active]
    candidates = [item for item in index.memories if not item.active]
    assert len(active) >= 4
    assert len(candidates) == 1
    assert sum(len(item.content) for item in active) > 1500
    assert {item.kind for item in active} >= {"constraint", "decision", "gotcha", "fact"}
    labels = {item.label for item in index.memories}
    assert index.sessions
    for session in index.sessions:
        assert session.id.strip()
        assert session.compactions >= 0
        assert session.lookups
        assert set(session.lookups) <= labels
    assert any(session.compactions > 0 for session in index.sessions)


def test_feedback_corpus_labels_every_memory_and_includes_decay_ages() -> None:
    corpus = load_corpus()
    feedback = corpus.feedback
    labels = {item.label for item in feedback.memories}
    assert feedback.constraint_label in labels
    constraint = next(item for item in feedback.memories if item.label == feedback.constraint_label)
    assert constraint.kind == "constraint"
    assert set(feedback.expected_preferred) == labels
    assert sum(feedback.expected_preferred.values()) >= 1
    assert not feedback.expected_preferred[feedback.constraint_label]
    for signal in feedback.signals:
        assert signal.label in labels
        assert signal.outcome in {"useful", "dead_end", "corrected"}
        assert signal.channel in {"human", "agent"}
        assert signal.sessions >= 1
    assert 0 in feedback.decay_ages_days
    assert 30 in feedback.decay_ages_days
    assert feedback.query.strip()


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
    del missing_section["anchors"]
    check(missing_section)

    single_version = json.loads(json.dumps(original))
    single_version["replaced_facts"][0]["versions"] = single_version["replaced_facts"][0][
        "versions"
    ][:1]
    check(single_version)

    bad_label = json.loads(json.dumps(original))
    bad_label["conflicts"][0]["label"] = "maybe"
    check(bad_label)
