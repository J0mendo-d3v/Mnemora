"""Tests for Reciprocal Rank Fusion over channel rankings (S2; D3)."""

from __future__ import annotations

import pytest

from mnemora.context_engine import ChannelWeights, ContextValidationError, RrfParams
from mnemora.context_engine.rrf import FusedEntry, reciprocal_rank_fusion


def test_two_channels_produce_hand_computed_scores() -> None:
    fused = reciprocal_rank_fusion(
        {"lexical": ["a", "b"], "semantic": ["b", "c"]},
        RrfParams(k=60),
    )

    assert [entry.item_key for entry in fused] == ["b", "a", "c"]
    best = fused[0]
    assert best.channel_ranks == {"lexical": 2, "semantic": 1}
    assert best.channel_scores == pytest.approx({"lexical": 1.0 / 62, "semantic": 1.0 / 61})
    assert best.fused_score == pytest.approx(1.0 / 62 + 1.0 / 61)
    assert fused[1].fused_score == pytest.approx(1.0 / 61)
    assert fused[2].fused_score == pytest.approx(1.0 / 62)


def test_tie_breaks_by_channel_count_then_item_key() -> None:
    fused = reciprocal_rank_fusion(
        {"lexical": ["b", "a"], "semantic": ["a", "b"]},
        RrfParams(k=10),
    )

    assert [entry.item_key for entry in fused] == ["a", "b"]
    assert fused[0].fused_score == pytest.approx(fused[1].fused_score)

    equal_score = reciprocal_rank_fusion(
        {"lexical": ["solo"], "semantic": ["pair"], "code": ["pair"]},
        RrfParams(k=10, weights=ChannelWeights(lexical=2.0, semantic=1.0, code=1.0)),
    )
    assert [entry.item_key for entry in equal_score] == ["pair", "solo"]
    assert equal_score[0].fused_score == pytest.approx(equal_score[1].fused_score)
    assert len(equal_score[0].channel_ranks) == 2
    assert len(equal_score[1].channel_ranks) == 1
    assert isinstance(equal_score[0], FusedEntry)


def test_missing_channel_contributes_zero() -> None:
    fused = reciprocal_rank_fusion(
        {"lexical": ["only-lexical"], "semantic": [], "code": ["only-code"]},
        RrfParams(k=60),
    )

    by_key = {entry.item_key: entry for entry in fused}
    assert by_key["only-lexical"].channel_ranks == {"lexical": 1}
    assert by_key["only-lexical"].channel_scores == pytest.approx({"lexical": 1.0 / 61})
    assert by_key["only-code"].channel_ranks == {"code": 1}
    assert by_key["only-lexical"].fused_score == pytest.approx(1.0 / 61)
    assert reciprocal_rank_fusion({}, RrfParams()) == []


def test_unknown_channel_defaults_to_unit_weight() -> None:
    fused = reciprocal_rank_fusion({"graph": ["g1"]}, RrfParams(k=60))

    assert fused[0].fused_score == pytest.approx(1.0 / 61)


def test_weights_scale_channel_contributions() -> None:
    params = RrfParams(k=60, weights=ChannelWeights(lexical=2.0, semantic=0.5, code=1.0))
    fused = reciprocal_rank_fusion({"lexical": ["a"], "semantic": ["a"]}, params)

    assert fused[0].channel_scores == pytest.approx({"lexical": 2.0 / 61, "semantic": 0.5 / 61})
    assert fused[0].fused_score == pytest.approx(2.5 / 61)


@pytest.mark.parametrize("k", [1, 10, 60, 100])
def test_k_variants_change_the_score(k: int) -> None:
    fused = reciprocal_rank_fusion({"lexical": ["a", "b"]}, RrfParams(k=k))

    assert fused[0].fused_score == pytest.approx(1.0 / (k + 1))
    assert fused[1].fused_score == pytest.approx(1.0 / (k + 2))


def test_duplicate_keys_inside_one_channel_keep_the_best_rank() -> None:
    fused = reciprocal_rank_fusion({"lexical": ["a", "dup", "dup"]}, RrfParams(k=60))

    by_key = {entry.item_key: entry for entry in fused}
    assert len(fused) == 2
    assert by_key["dup"].channel_ranks == {"lexical": 2}
    assert by_key["dup"].fused_score == pytest.approx(1.0 / 62)


def test_candidate_limit_truncates_each_channel_before_fusion() -> None:
    params = RrfParams(k=60, candidate_limit=2)
    fused = reciprocal_rank_fusion(
        {"lexical": ["a", "b", "c"], "semantic": ["c", "a"]},
        params,
    )

    by_key = {entry.item_key: entry for entry in fused}
    assert "c" not in by_key or by_key["c"].channel_ranks.get("lexical") is None
    assert by_key["c"].channel_ranks == {"semantic": 1}
    assert by_key["a"].channel_ranks == {"lexical": 1, "semantic": 2}
    assert set(by_key) == {"a", "b", "c"}


def test_result_is_stable_under_input_channel_order() -> None:
    first = reciprocal_rank_fusion(
        {"lexical": ["a", "b"], "semantic": ["b"], "code": ["b", "a"]},
        RrfParams(k=20),
    )
    second = reciprocal_rank_fusion(
        {"code": ["b", "a"], "semantic": ["b"], "lexical": ["a", "b"]},
        RrfParams(k=20),
    )

    assert first == second
    assert [(e.item_key, e.fused_score, sorted(e.channel_ranks)) for e in first] == [
        (e.item_key, e.fused_score, sorted(e.channel_ranks)) for e in second
    ]
    for entry in first:
        assert list(entry.channel_ranks) == sorted(entry.channel_ranks)
        assert list(entry.channel_scores) == sorted(entry.channel_scores)


def test_validation_rejects_bad_params() -> None:
    bad_k = RrfParams.model_construct(k=0, weights=ChannelWeights(), candidate_limit=50)
    with pytest.raises(ContextValidationError, match="k"):
        reciprocal_rank_fusion({"lexical": ["a"]}, bad_k)

    zero_weight = RrfParams(k=60, weights=ChannelWeights.model_construct(lexical=0.0))
    with pytest.raises(ContextValidationError, match="lexical"):
        reciprocal_rank_fusion({"lexical": ["a"]}, zero_weight)

    negative_weight = RrfParams(k=60, weights=ChannelWeights.model_construct(semantic=-1.0))
    with pytest.raises(ContextValidationError, match="semantic"):
        reciprocal_rank_fusion({"semantic": ["a"]}, negative_weight)
