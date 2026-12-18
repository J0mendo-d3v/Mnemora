"""Exact embedding cache key over normalized text and profile fields (S7, D4)."""

from mnemora.embeddings.hashing import length_prefixed_sha256
from mnemora.embeddings.normalization import normalize_text
from mnemora.embeddings.profile import EmbeddingProfile


def embedding_cache_key(text: str, profile: EmbeddingProfile) -> str:
    """Return the exact S7 cache key, never a semantic-similarity lookup.

    Fields follow the S7 order: normalized text, model, model revision,
    tokenizer revision, runtime, precision, dimensions, normalization,
    preprocessing version and task type. Any change in text or profile
    configuration produces a different key.
    """
    return length_prefixed_sha256(
        (
            normalize_text(text),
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
    )
