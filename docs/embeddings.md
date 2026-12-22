# Mnemora — Embeddings (Phase 2)

Phase 2 implements the embedding foundation described in specs 7.6, 8, 9 and 17.2-C
(S1, S2, S5–S10). It covers embedding profiles, the exact cache, the local Granite 97M
provider, SQLite-Vector persistence, deletion, semantic search and retrieval quality
measurement. `GET /v1/memory/search` stays BM25; semantic retrieval is wired into the
HTTP Context Engine and Advisor paths described below.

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

A consent-gated Curator `delete` removes all vectors of that memory and the cache entries
reachable only from its content in the same transaction as FTS removal, the physical
purge of content/versions/sources/evidence and the `DELETED` tombstone write. Cache
entries still reachable from any other non-deleted memory version are kept. `deprecate`
and `mark_uncertain` keep vectors and cache entries; `DELETED` is terminal. Rollback or a
replayed delete leaves vectors, cache and FTS unchanged. See [`retention.md`](retention.md)
for the full retention and backup policy.

## Semantic search and diagnostics (S10)

`SemanticSearchService` in `backend/src/mnemora/retrieval/semantic.py` embeds the query
through the active profile and cached embedding service, runs exact top-k on the
`VectorStore` port with tenant/project/state filters and returns memory id, version id,
score and the profile used. Typed errors cover missing active profiles and
dimension/profile mismatch.

`GET /diagnostics` adds an `embeddings` object with: embedding tables present, profile
count, vector count, cache entries, model manifest verification (file size/sha256
without loading the model), the model directory name, the active runtime/precision
when the manifest verifies, and the application provider state (`provider_status`:
`not_loaded`, `loading`, `available`, `unavailable` or `disabled`; `provider_reason`:
`model_unavailable`, `runtime_unavailable`, `disabled`, `closed`,
`vector_store_unavailable`, a load error class or null). `loading` is readable while
the one-time model load runs and never blocks the response. It exposes no memory
content and no private filesystem path.

## HTTP semantic retrieval and ingest indexing (T3)

One embedding provider is managed at application scope: it is resolved lazily only when
a request actually runs the semantic channel (enabled by both the request and the
profile) or when an indexed ingest has a new version to index. Lexical-only or
code-only context builds, semantic-disabled advisor evaluations, profile reads and
`GET /diagnostics` never call the provider factory. The first semantic use loads the
provider once per process, reusing it for every later request, and closes it during
application shutdown (a close issued while the load is still running closes the
provider as soon as the load completes, never leaking it, and publishes
`provider_status=unavailable` with `provider_reason=closed` so state and
`get_provider()` agree). The factory runs outside the runtime state lock behind a
one-shot guard: concurrent callers wait for the same load result, any load failure
including a `BaseException` always signals completion so waiters never block forever,
and `GET /diagnostics` keeps answering immediately with `provider_status=loading`.
Each request only binds that shared provider to request-scoped `embedding_cache` and
`embedding_vectors` SQLite adapters through `CachedEmbeddingService`. The provider is
optional: without the `embeddings` extra or the pinned model files, application
startup and all HTTP routes still work.

`POST /v1/context/build` and `POST /v1/advisor/evaluate` compose the Context Engine
with the semantic channel when the request/profile enables `semantic`; lexical and
code channels are unchanged. Without a provider the same requests return HTTP 200
with `semantic` reported as `used=false`, `reason=provider_unavailable`. A provider
whose query encoding raises degrades the channel to `unavailable:<ErrorClass>` on that
build, logs one sanitized `context.channel_unavailable` warning, and never returns 500. Provider load failures and disabled/missing providers are logged once as
`embeddings.provider_unavailable` with `status` and `reason` (never per request), the
failed load is cached for the process lifetime until restart (never retried), and the
same state is visible in `GET /diagnostics` under
`embeddings.provider_status`/`provider_reason`.

If `SqliteEmbeddingVectorStore` cannot be opened for a request, the failure is
transient unless it positively identifies the SQLite-Vector extension itself as missing
or unloadable. Permanent signals are the typed `EmbeddingVectorStoreUnavailableError`,
the `sqlite_vector` package missing (`ModuleNotFoundError`), a SQLite build without
`enable_load_extension` (`AttributeError`), a load error naming the packaged extension
binary, and `sqlite3.OperationalError: no such module: vector0`; these stay latched for
the process after the first detection. Any other open failure, including `OSError` (for
example `EMFILE` or `ENOSPC`) and other `sqlite3` errors such as `disk I/O error` or
`unable to open database file`, is transient: it degrades the request paths until a
retry after a 30 s cooldown (using an injectable clock) opens the store successfully,
and recovery clears the diagnostics reason. Each transition into the degraded state
logs one sanitized `embeddings.vector_store_unavailable` warning carrying only the
error class, never once per retry. While degraded, semantic builds report `used=false` with
`reason=unavailable:EmbeddingVectorStoreUnavailableError` (distinct from
`provider_unavailable`), ingest keeps the memory durable and skips indexing, and
`GET /diagnostics` reports `embeddings.provider_reason=vector_store_unavailable` while
`provider_status` may still be `available`; `vector_extension_available` continues to
report the SQLite probe.

`POST /v1/memory/ingest` honors `MNEMORA_EMBEDDING_INDEXING_ENABLED` (default `false`):
when enabled, new memory versions are indexed through the Curator's existing
`MemoryVersionIndexer` port so semantic retrieval has vectors. In that mode the
ingest dependency resolves the provider and opens the request vector store before the
Curator's SQLite write transaction starts, so the multi-second model load never runs
inside a write transaction and does not block a concurrent writer; a failed resolution
still lets the ingest commit durably with indexing skipped and the failure observable
through the provider or vector-store diagnostics. Reads and search lookups never load
the provider, and no provider is loaded and no vectors/cache entries are written when
indexing is disabled. An embedding or vector failure never fails or loses the ingest:
the memory remains durable, the partial vector/cache work rolls back in the Curator
transaction, and one `embedding.index_failed` warning records the failure for later
re-indexing. Deletion continues to remove vectors and unshared cache entries in the
Curator transaction.

### Resource expectations

The local Granite 97M ONNX runtime is loaded once per backend process on first
semantic channel use or enabled indexed ingest, before the ingest write transaction
starts, not per request; a process that never runs those paths (or runs ingest with
indexing disabled) does not load it. The measured in-process RSS delta is about 320 MiB
(`docs/benchmarks/evaluation-phase6.md`)
and ONNX Runtime CPU encoding uses `DEFAULT_THREADS = 2` intra-op threads, encoding one
text at a time to keep vectors batch-invariant. Semantic query cost adds one cached
embedding plus an exact SQLite-Vector full scan whose measured cost grows with vector
count (10k vectors p50 25.7 ms, 500k p50 1,413.1 ms; `docs/benchmarks/vector-store-phase2.md`).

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
