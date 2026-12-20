"""Exact cache key tests for the D4/S7 hash contract."""

from __future__ import annotations

import hashlib
import subprocess
import sys

from mnemora.embeddings.cache_key import embedding_cache_key
from mnemora.embeddings.profile import EMBEDDING_DIMENSIONS, EmbeddingProfile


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


def _expected_key(text: str, profile: EmbeddingProfile) -> str:
    fields = (
        text,
        profile.model_id,
        profile.model_revision,
        profile.tokenizer_revision,
        profile.runtime,
        profile.precision,
        str(profile.dimensions),
        profile.normalization,
        profile.preprocessing_version,
        profile.task_type,
    )
    digest = hashlib.sha256()
    for field in fields:
        payload = field.encode("utf-8")
        digest.update(len(payload).to_bytes(8, "big"))
        digest.update(payload)
    return digest.hexdigest()


def test_cache_key_matches_sha256_over_length_prefixed_utf8_fields_in_s7_order() -> None:
    profile = make_profile()
    text = "Deploy uses WAL mode"

    assert embedding_cache_key(text, profile) == _expected_key(text, profile)
    assert embedding_cache_key("  " + text + "  ", profile) == embedding_cache_key(text, profile)
    assert embedding_cache_key("cafe\u0301", profile) == embedding_cache_key("caf\u00e9", profile)


def test_cache_key_is_stable_across_processes_and_call_order() -> None:
    profile = make_profile()
    revision = "a" * 40
    tokenizer_revision = "b" * 40
    first = embedding_cache_key("alpha", profile)
    embedding_cache_key("beta", profile)
    second = embedding_cache_key("alpha", profile)
    assert first == second

    script = (
        "from mnemora.embeddings.profile import EmbeddingProfile;"
        "from mnemora.embeddings.cache_key import embedding_cache_key;"
        "p = EmbeddingProfile("
        "provider_id='test-provider', model_id='test-model',"
        f"model_revision='{revision}', tokenizer_revision='{tokenizer_revision}',"
        "runtime='test-runtime', precision='fp32', dimensions=384,"
        "normalization='l2', task_type='semantic_search',"
        "preprocessing_version='nfkc-l2-v1', chunking_version='fixed-512-tokens-v1');"
        "print(embedding_cache_key('alpha', p))"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], check=True, capture_output=True, text=True
    )
    assert result.stdout.strip() == first


def test_cache_key_changes_for_every_profile_field_and_text() -> None:
    profile = make_profile()
    baseline = embedding_cache_key("same text", profile)

    assert embedding_cache_key("other text", profile) != baseline
    assert embedding_cache_key("same texT", profile) != baseline

    mutations = {
        "model_id": "other-model",
        "model_revision": "c" * 40,
        "tokenizer_revision": "d" * 40,
        "runtime": "other-runtime",
        "precision": "int8",
        "dimensions": 768,
        "normalization": "none",
        "preprocessing_version": "nfkc-l2-v2",
        "task_type": "retrieval",
    }
    keys = {baseline}
    for field, value in mutations.items():
        keys.add(embedding_cache_key("same text", make_profile(**{field: value})))
    assert len(keys) == len(mutations) + 1


def test_cache_key_uses_exact_hash_not_semantic_similarity() -> None:
    profile = make_profile()
    assert embedding_cache_key("Deploy uses WAL mode", profile) != embedding_cache_key(
        "Deploy uses WAL modes", profile
    )
    assert embedding_cache_key("Deploy uses WAL mode", profile) != embedding_cache_key(
        "deploy uses wal mode", profile
    )
    assert embedding_cache_key("", profile) != embedding_cache_key("x", profile)
    assert embedding_cache_key("", profile) == embedding_cache_key("   ", profile)
