# Mnemora — Embeddings (Phase 2)

Phase 2 implements the embedding foundation described in specs 7.6, 8, 9 and 17.2-C
(S1, S2, S5–S10). It covers embedding profiles, the exact cache, the local Granite 97M
provider, SQLite-Vector persistence, deletion, semantic search and retrieval quality
measurement. No HTTP semantic search endpoint is exposed in this phase; `GET
/v1/memory/search` stays BM25.

## Profiles (S4, S5, S6)

An `EmbeddingProfile` pins model, revision, tokenizer, runtime, precision, dimensions,
normalization, task type, preprocessing and chunking versions. Its deterministic
`profile_id` hashes every field that can change embedding output, and incompatible
profiles are rejected instead of mixed:

- Provider/model: `ibm-granite/granite-embedding-97m-multilingual-r2`, pinned revision
  `d0638e6c9b1f30388df3fd3187951b547c422883` in `backend/embedding-manifest.json`.
- Runtime selected by the T1 benchmark: ONNX Runtime CPU (`onnxruntime-cpu`), default
  precision `int8-dynamic-quint8-avx2`, FP32 (`fp32`) fallback when the INT8 file is
  absent. OpenVINO was measured but not adopted.
- Vectors: exactly 384 dimensions, CLS pooling, L2-normalized, stored as float32
  little-endian.
- Preprocessing: UNICODE NFKC + trimmed text, no query or document prefix
  (`granite-r2-nfkc-cls-l2-v1`), fixed-512-tokens-v1 chunking, `semantic_search` task.

Changing model, revision, runtime, precision or preprocessing opens a different profile
and requires a controlled re-embedding; vectors of different profiles are never compared
or returned together.

## Exact cache key (S7, D4)

`embedding_cache_key` is a sha256 over length-prefixed UTF-8 fields in the spec order:
normalized text, model id, model revision, tokenizer revision, runtime, precision,
dimensions, normalization, preprocessing version and task type. It is an exact hash key,
never a semantic-similarity lookup. Vectors are stored as float32 little-endian BLOBs in
`embedding_cache`, independent of `embedding_vectors`, so the vector table/index can be
dropped and rebuilt without losing valid cached embeddings. The same normalized text and
profile returns the same bytes and the same query/document cache key; changing content or
any profile field misses the cache.

## Persistence and deletion (S8, S9, D5, D6)

`embedding_vectors` stores one vector per memory version and profile, keyed by
`(memory_version_id, profile_id)`, and search only considers each memory's current
version with tenant/project/state filters. `VectorStore` is the port; the SQLite adapter
uses SQLite-Vector `vector_full_scan` with `distance=COSINE` for exact top-k alongside
FTS5 in the same database.

Curator `delete` removes all vectors of that memory and the cache entries reachable only
from its content in the same transaction as FTS removal and the `DELETED` state write.
Cache entries still reachable from any other non-deleted memory version are kept.
`deprecate` and `mark_uncertain` keep vectors and cache entries; `DELETED` is terminal.
Rollback or a replayed delete leaves vectors, cache and FTS unchanged.

## Semantic search and diagnostics (S10)

`SemanticSearchService` in `backend/src/mnemora/retrieval/semantic.py` embeds the query
through the active profile and cached embedding service, runs exact top-k on the
`VectorStore` port with tenant/project/state filters and returns memory id, version id,
score and the profile used. Typed errors cover missing active profiles and
dimension/profile mismatch.

`GET /diagnostics` adds an `embeddings` object with: embedding tables present, profile
count, vector count, cache entries, model manifest verification (file size/sha256
without loading the model), the model directory name, and the active runtime/precision
when the manifest verifies. It exposes no memory content and no private filesystem path.

## Retrieval quality and measured baselines

Pure metrics live in `backend/src/mnemora/retrieval/quality.py` (Recall@K, MRR, nDCG@10
with graded relevance gain `2^grade - 1`); the benchmark script imports the same
implementation. The committed synthetic corpus in `backend/benchmarks/data/` has 60
documents and 42 judged queries across Spanish, technical English and code.

T1 measured baselines (batch-of-32 encoding, `docs/benchmarks/embedding-phase2.md`):

| Runtime       | Recall@5 | Recall@10 |    MRR | nDCG@10 |
| ------------- | -------: | --------: | -----: | ------: |
| ONNX FP32     |   0.9524 |    0.9762 | 1.0000 |  0.9797 |
| ONNX INT8     |   0.9524 |    0.9762 | 1.0000 |  0.9788 |
| OpenVINO INT8 |   0.9524 |    0.9762 | 1.0000 |  0.9797 |

T4 end-to-end pipeline baseline with the batch-invariant ONNX INT8 provider
(`SemanticSearchService` over `EmbeddingIndexService` + SQLite-Vector,
`docs/benchmarks/embedding-phase2.md`): overall Recall@5 0.9524, Recall@10 0.9881, MRR
1.0000, nDCG@10 0.9800; per language nDCG@10 es 0.9821 / en 0.9670 / code 0.9909.
Per-language Recall@5/@10 differs from the T1 batch baseline by up to 0.036 because T2
made encoding batch-invariant (one text at a time); overall metrics and per-language
nDCG@10/MRR stay within 0.02 of both T1 runtimes.

Vector-store scale baseline (`docs/benchmarks/vector-store-phase2.md`, fake profile,
exact top-10): 10k vectors p50 25.7 ms / 27.0 MiB DB, 100k p50 281.2 ms / 269.3 MiB,
500k p50 1,413.1 ms / 1,348.7 MiB, peak RSS 2.25 GiB at 500k.

Commands to reproduce and the manifest-driven selective download are documented in the
repository [README](../README.md#embeddings-phase-2).
