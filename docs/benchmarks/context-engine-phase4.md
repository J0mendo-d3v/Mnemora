# Phase 4 — Context Engine Relevance Evaluation (T4, S2, S11, D9)

Committed synthetic corpus and calibration harness for the Context Engine relevance evaluation.

## Machine facts

- CPU: Intel(R) Core(TM) i5-4200M CPU @ 2.50GHz (4 logical CPUs)
- RAM: 12445396992 bytes
- Kernel / platform: 7.3.8-300.fc45.x86_64 / Linux-7.3.8-300.fc45.x86_64-x86_64-with-glibc2.44
- Python: 3.12.16
- SQLite: 3.55.0
- Script: `backend/benchmarks/run_context_relevance_benchmark.py`
- Corpus loader: `backend/benchmarks/context_eval_corpus.py`

## Corpus

- Memories: 120 across tenants ['tenant-alfa', 'tenant-beta'] and projects ['proj-api', 'proj-core', 'proj-web'].
- Memories by state: {'ACTIVE': 72, 'CANDIDATE': 12, 'DELETED': 12, 'DEPRECATED': 12, 'UNCERTAIN': 12}.
- Memories by language: {'code': 36, 'en': 42, 'es': 42}.
- Queries: 50 ({'code': 14, 'en': 18, 'es': 18}; {'identifier': 32, 'paraphrase': 18}).
- Graded relevance judgments: 100; distractor references: 600.

`memories.json` mixes Spanish, technical English and code-topic notes. Each query scopes one tenant and project, scores only ACTIVE in-scope memories (2 = high, 1 = partial), and lists distractors from other tenants, other projects or non-ACTIVE states in `must_not_appear`. Paraphrase queries remove shared content words so the lexical channel fails while semantic retrieval can succeed; identifier queries require exact terms or identifiers so lexical retrieval succeeds while semantic retrieval can fail. Every memory carries a source kind and creation timestamp.

## Methodology

- The loader opens a migrated SQLite database, ingests every memory through the Curator (moving each to its declared state) and returns the generated memory ids mapped from corpus keys. Semantic runs also index vectors through `EmbeddingIndexService` over `CachedEmbeddingService` and the SQLite vector store.
- Every query runs through the real `ContextEngineService` composition `build_context_engine(connection, settings, embedding_provider, vector_store)` with per-scope PIP profiles for channel switches, RRF parameters and budget.
- The code-symbol channel is disabled in every configuration. Each provider run evaluates lexical-only, semantic-only and RRF fusion (k grid 10, 30, 60, 100; equal weights; then lexical x2 and semantic x2 at k=60).
- Ranked memory ids are read from the packaged memory items in score order; metrics come from `mnemora.retrieval.quality` (Recall@5, Recall@10, MRR, nDCG@10) and are averaged overall and per language group (es, en, code).
- Every configuration also checks that no ranked item is out of scope or in `must_not_appear` and sums `scope_violations_dropped`. The main tables use a 128 KiB budget so packages are not truncated; the budget table uses 4, 16 and 64 KiB.

## Results

### Deterministic fake provider

Provider profile: `provider_id=fake-hash`, `model_id=fake-hash-embedding`, `precision=fp32`, `runtime=fake-cpu`, `dimensions=384`, `model_revision=0000000000000000000000000000000000000000`.

#### Overall

| Config               | Recall@5 | Recall@10 |    MRR | nDCG@10 |
| -------------------- | -------: | --------: | -----: | ------: |
| lexical              |   0.3200 |    0.3200 | 0.6400 |  0.5288 |
| semantic             |   0.4000 |    0.8300 | 0.3370 |  0.4035 |
| rrf-k-10             |   0.5800 |    0.8900 | 0.7507 |  0.7295 |
| rrf-k-30             |   0.5800 |    0.8900 | 0.7507 |  0.7295 |
| rrf-k-60             |   0.5800 |    0.8900 | 0.7507 |  0.7295 |
| rrf-k-100            |   0.5800 |    0.8900 | 0.7507 |  0.7295 |
| rrf-k-60-lexical-x2  |   0.5800 |    0.8900 | 0.7507 |  0.7295 |
| rrf-k-60-semantic-x2 |   0.5800 |    0.8900 | 0.7507 |  0.7295 |

#### Language group: es

| Config               | Recall@5 | Recall@10 |    MRR | nDCG@10 |
| -------------------- | -------: | --------: | -----: | ------: |
| lexical              |   0.2500 |    0.2500 | 0.5000 |  0.4131 |
| semantic             |   0.3889 |    0.7778 | 0.2938 |  0.3725 |
| rrf-k-10             |   0.5556 |    0.8333 | 0.6201 |  0.6434 |
| rrf-k-30             |   0.5556 |    0.8333 | 0.6201 |  0.6434 |
| rrf-k-60             |   0.5556 |    0.8333 | 0.6201 |  0.6434 |
| rrf-k-100            |   0.5556 |    0.8333 | 0.6201 |  0.6434 |
| rrf-k-60-lexical-x2  |   0.5556 |    0.8333 | 0.6201 |  0.6434 |
| rrf-k-60-semantic-x2 |   0.5556 |    0.8333 | 0.6201 |  0.6434 |

#### Language group: en

| Config               | Recall@5 | Recall@10 |    MRR | nDCG@10 |
| -------------------- | -------: | --------: | -----: | ------: |
| lexical              |   0.2500 |    0.2500 | 0.5000 |  0.4131 |
| semantic             |   0.5000 |    0.9167 | 0.3550 |  0.4375 |
| rrf-k-10             |   0.6111 |    0.9167 | 0.6873 |  0.6778 |
| rrf-k-30             |   0.6111 |    0.9167 | 0.6873 |  0.6778 |
| rrf-k-60             |   0.6111 |    0.9167 | 0.6873 |  0.6778 |
| rrf-k-100            |   0.6111 |    0.9167 | 0.6873 |  0.6778 |
| rrf-k-60-lexical-x2  |   0.6111 |    0.9167 | 0.6873 |  0.6778 |
| rrf-k-60-semantic-x2 |   0.6111 |    0.9167 | 0.6873 |  0.6778 |

#### Language group: code

| Config               | Recall@5 | Recall@10 |    MRR | nDCG@10 |
| -------------------- | -------: | --------: | -----: | ------: |
| lexical              |   0.5000 |    0.5000 | 1.0000 |  0.8262 |
| semantic             |   0.2857 |    0.7857 | 0.3693 |  0.3995 |
| rrf-k-10             |   0.5714 |    0.9286 | 1.0000 |  0.9067 |
| rrf-k-30             |   0.5714 |    0.9286 | 1.0000 |  0.9067 |
| rrf-k-60             |   0.5714 |    0.9286 | 1.0000 |  0.9067 |
| rrf-k-100            |   0.5714 |    0.9286 | 1.0000 |  0.9067 |
| rrf-k-60-lexical-x2  |   0.5714 |    0.9286 | 1.0000 |  0.9067 |
| rrf-k-60-semantic-x2 |   0.5714 |    0.9286 | 1.0000 |  0.9067 |

#### Budget recall

| Config | Recall@5 | Recall@10 |    MRR | nDCG@10 |
| ------ | -------: | --------: | -----: | ------: |
| 4 KiB  |   0.5000 |    0.5000 | 0.7167 |  0.6181 |
| 16 KiB |   0.5800 |    0.8900 | 0.7507 |  0.7295 |
| 64 KiB |   0.5800 |    0.8900 | 0.7507 |  0.7295 |

Permission leaks across all queries and configurations: 0 (out-of-scope items ranked or `must_not_appear` hits). `scope_violations_dropped` total: 0.

### Real ONNX INT8 provider

Provider profile: `provider_id=onnxruntime`, `model_id=granite-embedding-97m-multilingual-r2`, `precision=int8-dynamic-quint8-avx2`, `runtime=onnxruntime-cpu`, `dimensions=384`, `model_revision=d0638e6c9b1f30388df3fd3187951b547c422883`.

#### Overall

| Config               | Recall@5 | Recall@10 |    MRR | nDCG@10 |
| -------------------- | -------: | --------: | -----: | ------: |
| lexical              |   0.3200 |    0.3200 | 0.6400 |  0.5288 |
| semantic             |   0.8500 |    0.9700 | 0.9467 |  0.8946 |
| rrf-k-10             |   0.8500 |    0.9700 | 0.9467 |  0.8987 |
| rrf-k-30             |   0.8500 |    0.9700 | 0.9467 |  0.8987 |
| rrf-k-60             |   0.8500 |    0.9700 | 0.9467 |  0.8987 |
| rrf-k-100            |   0.8500 |    0.9700 | 0.9467 |  0.8987 |
| rrf-k-60-lexical-x2  |   0.8500 |    0.9700 | 0.9467 |  0.8987 |
| rrf-k-60-semantic-x2 |   0.8500 |    0.9700 | 0.9467 |  0.8987 |

#### Language group: es

| Config               | Recall@5 | Recall@10 |    MRR | nDCG@10 |
| -------------------- | -------: | --------: | -----: | ------: |
| lexical              |   0.2500 |    0.2500 | 0.5000 |  0.4131 |
| semantic             |   0.8611 |    1.0000 | 0.8935 |  0.8818 |
| rrf-k-10             |   0.8611 |    1.0000 | 0.8935 |  0.8931 |
| rrf-k-30             |   0.8611 |    1.0000 | 0.8935 |  0.8931 |
| rrf-k-60             |   0.8611 |    1.0000 | 0.8935 |  0.8931 |
| rrf-k-100            |   0.8611 |    1.0000 | 0.8935 |  0.8931 |
| rrf-k-60-lexical-x2  |   0.8611 |    1.0000 | 0.8935 |  0.8931 |
| rrf-k-60-semantic-x2 |   0.8611 |    1.0000 | 0.8935 |  0.8931 |

#### Language group: en

| Config               | Recall@5 | Recall@10 |    MRR | nDCG@10 |
| -------------------- | -------: | --------: | -----: | ------: |
| lexical              |   0.2500 |    0.2500 | 0.5000 |  0.4131 |
| semantic             |   0.8333 |    0.9444 | 0.9583 |  0.8645 |
| rrf-k-10             |   0.8333 |    0.9444 | 0.9583 |  0.8645 |
| rrf-k-30             |   0.8333 |    0.9444 | 0.9583 |  0.8645 |
| rrf-k-60             |   0.8333 |    0.9444 | 0.9583 |  0.8645 |
| rrf-k-100            |   0.8333 |    0.9444 | 0.9583 |  0.8645 |
| rrf-k-60-lexical-x2  |   0.8333 |    0.9444 | 0.9583 |  0.8645 |
| rrf-k-60-semantic-x2 |   0.8333 |    0.9444 | 0.9583 |  0.8645 |

#### Language group: code

| Config               | Recall@5 | Recall@10 |    MRR | nDCG@10 |
| -------------------- | -------: | --------: | -----: | ------: |
| lexical              |   0.5000 |    0.5000 | 1.0000 |  0.8262 |
| semantic             |   0.8571 |    0.9643 | 1.0000 |  0.9498 |
| rrf-k-10             |   0.8571 |    0.9643 | 1.0000 |  0.9498 |
| rrf-k-30             |   0.8571 |    0.9643 | 1.0000 |  0.9498 |
| rrf-k-60             |   0.8571 |    0.9643 | 1.0000 |  0.9498 |
| rrf-k-100            |   0.8571 |    0.9643 | 1.0000 |  0.9498 |
| rrf-k-60-lexical-x2  |   0.8571 |    0.9643 | 1.0000 |  0.9498 |
| rrf-k-60-semantic-x2 |   0.8571 |    0.9643 | 1.0000 |  0.9498 |

#### Budget recall

| Config | Recall@5 | Recall@10 |    MRR | nDCG@10 |
| ------ | -------: | --------: | -----: | ------: |
| 4 KiB  |   0.7800 |    0.7800 | 0.9417 |  0.8438 |
| 16 KiB |   0.8500 |    0.9700 | 0.9467 |  0.8987 |
| 64 KiB |   0.8500 |    0.9700 | 0.9467 |  0.8987 |

Permission leaks across all queries and configurations: 0 (out-of-scope items ranked or `must_not_appear` hits). `scope_violations_dropped` total: 0.

## Calibration decision (D9)

Primary evidence from the real ONNX INT8 provider.

- Best single channel: `semantic` with nDCG@10 0.8946.
- Default RRF (channels lexical+semantic, code excluded; k=60; equal weights): nDCG@10 0.8987.
- Best measured RRF configuration: `rrf-k-60` with nDCG@10 0.8987.
- Acceptance rule D9 (RRF nDCG@10 within 0.02 of the best single channel or better): default RRF meets the rule.
- Recommended channel set: lexical + semantic (code channel excluded).
- Recommended RRF parameters: k=60, weights lexical=1.0, semantic=1.0 (code=1.0).

The calibrated defaults (k=60, equal weights, lexical+semantic channels with the code channel excluded) are the best or tied-best RRF configuration and satisfy D9, so no production default change is required.
