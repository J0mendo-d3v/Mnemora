"""Reciprocal Rank Fusion over per-channel rankings (S2; D3).

Channels are named strings; the configured `ChannelWeights` fields are honored
by name and any other channel uses `DEFAULT_RRF_WEIGHT`. Ranks are 1-based and
bounded by `RrfParams.candidate_limit` per channel; a channel where an item is
absent contributes nothing, and a repeated item inside one channel keeps only
its best (lowest) rank. Ordering is deterministic: fused score descending, then
the number of channels ranking the item descending, then item key ascending.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from mnemora.context_engine.errors import ContextValidationError
from mnemora.context_engine.models import DEFAULT_RRF_WEIGHT, ChannelWeights, RrfParams


@dataclass(frozen=True)
class FusedEntry:
    """One fused candidate with its ranks and scores per contributing channel."""

    item_key: str
    fused_score: float
    channel_ranks: dict[str, int]
    channel_scores: dict[str, float]


def _channel_weight(weights: ChannelWeights, channel: str) -> float:
    configured = weights.model_dump().get(channel, DEFAULT_RRF_WEIGHT)
    return float(configured)


def _validate_params(params: RrfParams) -> None:
    if params.k < 1:
        raise ContextValidationError(f"RrfParams.k must be at least 1, got {params.k}")
    for channel, weight in params.weights.model_dump().items():
        if not math.isfinite(weight) or weight <= 0:
            raise ContextValidationError(
                f"RrfParams weight for channel {channel!r} must be greater than 0, got {weight}"
            )


def _channel_best_ranks(ranking: Sequence[str], candidate_limit: int) -> dict[str, int]:
    ranks: dict[str, int] = {}
    for position, item_key in enumerate(ranking[:candidate_limit], start=1):
        ranks.setdefault(item_key, position)
    return ranks


def reciprocal_rank_fusion(
    channel_rankings: Mapping[str, Sequence[str]],
    params: RrfParams,
) -> list[FusedEntry]:
    """Fuse channel rankings into one deterministically ordered candidate list."""
    _validate_params(params)
    ranks_by_item: dict[str, dict[str, int]] = {}
    for channel in sorted(channel_rankings):
        ranks = _channel_best_ranks(channel_rankings[channel], params.candidate_limit)
        for item_key, rank in ranks.items():
            ranks_by_item.setdefault(item_key, {})[channel] = rank

    entries: list[FusedEntry] = []
    for item_key, item_ranks in ranks_by_item.items():
        ordered_ranks = {channel: item_ranks[channel] for channel in sorted(item_ranks)}
        scores = {
            channel: _channel_weight(params.weights, channel) / (params.k + rank)
            for channel, rank in ordered_ranks.items()
        }
        entries.append(
            FusedEntry(
                item_key=item_key,
                fused_score=sum(scores.values()),
                channel_ranks=ordered_ranks,
                channel_scores=scores,
            )
        )
    entries.sort(key=lambda entry: (-entry.fused_score, -len(entry.channel_ranks), entry.item_key))
    return entries


__all__ = ["FusedEntry", "reciprocal_rank_fusion"]
