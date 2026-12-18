"""Domain tests for embedding profiles, vectors, normalization and errors (S5, S6, D3)."""

from __future__ import annotations

import math
import struct
import subprocess
import sys

import pytest

from mnemora.embeddings.errors import (
    EmbeddingDimensionError,
    EmbeddingProfileMismatchError,
    EmbeddingValidationError,
)
from mnemora.embeddings.normalization import normalize_text
from mnemora.embeddings.profile import EMBEDDING_DIMENSIONS, EmbeddingProfile
from mnemora.embeddings.vectors import EmbeddingVector


def make_profile(**overrides: object) -> EmbeddingProfile:
    fields: dict[str, object] = {
        "provider_id": "test-provider",
        "model_id": "test-model",
        "model_revision": "a" * 40,
        "tokenizer_revision": "b" * 40,
        "runtime": "test-runtime",
        "precision": "fp32",
        "dimensions": EMBEDDING_DIMENSIONS,
        "normalization": "l2",
        "task_type": "semantic_search",
        "preprocessing_version": "nfkc-l2-v1",
        "chunking_version": "fixed-512-tokens-v1",
    }
    fields.update(overrides)
    return EmbeddingProfile(**fields)  # type: ignore[arg-type]


def make_vector(profile: EmbeddingProfile, values: list[float] | None = None) -> EmbeddingVector:
    raw = values if values is not None else [1.0 / math.sqrt(384)] * 384
    return EmbeddingVector(profile_id=profile.profile_id, values=tuple(raw))


def test_profile_id_is_deterministic_and_sensitive_to_every_field() -> None:
    profile = make_profile()
    profile_id = profile.profile_id

    assert len(profile_id) == 64
    assert all(c in "0123456789abcdef" for c in profile_id)
    assert make_profile().profile_id == profile_id

    mutations = {
        "provider_id": "other-provider",
        "model_id": "other-model",
        "model_revision": "c" * 40,
        "tokenizer_revision": "d" * 40,
        "runtime": "other-runtime",
        "precision": "int8",
        "dimensions": 768,
        "normalization": "none",
        "task_type": "retrieval",
        "preprocessing_version": "nfkc-l2-v2",
        "chunking_version": "fixed-256-tokens-v1",
    }
    ids = {profile_id}
    for field, value in mutations.items():
        ids.add(make_profile(**{field: value}).profile_id)
    assert len(ids) == len(mutations) + 1


def test_profile_id_is_stable_across_processes() -> None:
    profile = make_profile()
    revision = "a" * 40
    tokenizer_revision = "b" * 40
    script = (
        "from mnemora.embeddings.profile import EmbeddingProfile;"
        "p = EmbeddingProfile("
        "provider_id='test-provider', model_id='test-model',"
        f"model_revision='{revision}', tokenizer_revision='{tokenizer_revision}',"
        "runtime='test-runtime', precision='fp32', dimensions=384,"
        "normalization='l2', task_type='semantic_search',"
        "preprocessing_version='nfkc-l2-v1', chunking_version='fixed-512-tokens-v1');"
        "print(p.profile_id)"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], check=True, capture_output=True, text=True
    )
    assert result.stdout.strip() == profile.profile_id


def test_profile_rejects_empty_fields_and_non_positive_dimensions() -> None:
    with pytest.raises(EmbeddingValidationError):
        make_profile(model_id="")
    with pytest.raises(EmbeddingDimensionError):
        make_profile(dimensions=0)
    with pytest.raises(EmbeddingDimensionError):
        make_profile(dimensions=-384)


def test_normalize_text_applies_nfkc_and_strips_without_prefixes() -> None:
    assert normalize_text("  cafe\u0301  ") == "caf\u00e9"
    assert normalize_text("  \ufb01n  ") == "fin"
    assert normalize_text("query text") == "query text"
    assert normalize_text("  \n\t mixed  whitespace \t") == "mixed  whitespace"
    assert normalize_text("  query text  ") == normalize_text("query text")
    assert normalize_text(normalize_text("  cafe\u0301 ")) == normalize_text("  cafe\u0301 ")


def test_vector_validates_dimensions_and_round_trips_float32_little_endian() -> None:
    profile = make_profile()
    values = [float(i + 1) / 1000.0 for i in range(384)]
    vector = make_vector(profile, values)

    assert vector.dimensions == 384
    assert len(vector.values) == 384

    payload = vector.to_bytes()
    assert len(payload) == 384 * 4
    assert payload[:4] == struct.pack("<f", values[0])

    round_tripped = EmbeddingVector.from_bytes(
        profile_id=profile.profile_id, payload=payload, dimensions=384
    )
    assert round_tripped == vector

    with pytest.raises(EmbeddingDimensionError):
        make_vector(profile, [1.0] * 383)
    with pytest.raises(EmbeddingDimensionError):
        make_vector(profile, [1.0] * 385)
    with pytest.raises(EmbeddingDimensionError):
        EmbeddingVector(profile_id=profile.profile_id, values=tuple([1.0] * 384), dimensions=768)
    with pytest.raises(EmbeddingDimensionError):
        EmbeddingVector.from_bytes(
            profile_id=profile.profile_id, payload=b"\x00" * 12, dimensions=384
        )
    with pytest.raises(EmbeddingValidationError):
        make_vector(profile, [math.nan] * 384)


def test_vector_rejects_mixing_incompatible_profiles_with_typed_error() -> None:
    profile = make_profile()
    other = make_profile(model_revision="e" * 40)
    vector = make_vector(profile)

    vector.ensure_compatible(profile)

    with pytest.raises(EmbeddingProfileMismatchError):
        vector.ensure_compatible(other)

    mixed_dimensions = make_profile(dimensions=768)
    with pytest.raises(EmbeddingProfileMismatchError):
        vector.ensure_compatible(mixed_dimensions)
