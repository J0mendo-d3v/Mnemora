# Phase 2 — Embedding Foundation: T1 Runtime Benchmark

Date: 2026-12-18 (branch `feat/phase-2-embedding-foundation`)

Scope covered by this report: **S1** (Granite 97M benchmark on target hardware, ONNX vs
OpenVINO INT8, retrieval quality evidence), **S3** (selective model download and measured
installed size), **S4** (model version, exact revision, tokenizer, runtime, precision and
configuration recorded), **S10** (384 dimensions, L2 normalization, Recall@K/MRR/nDCG@10 on
Spanish, technical English and code). Cache/SQLite-Vector/scale/delete work belongs to T2–T4.

## Machine and environment

| Item                                  | Value                                                                     |
| ------------------------------------- | ------------------------------------------------------------------------- |
| CPU                                   | Intel Core i5-4200M (Haswell, family 6 model 60), 2 cores / 4 threads     |
| SIMD                                  | AVX2 + FMA; no AVX-512, no VNNI                                           |
| RAM                                   | ~11.6 GiB total                                                           |
| GPU/NPU                               | none usable (CPU-only benchmark)                                          |
| OS / kernel                           | Linux 7.3.8-300.fc45.x86_64                                               |
| Python                                | 3.12.16 (uv 0.14.0)                                                       |
| Threads used in all benchmark configs | 2 (`intra_op=2` for ONNX Runtime, `INFERENCE_NUM_THREADS=2` for OpenVINO) |

## Model selection, download and manifest

- Repo: `ibm-granite/granite-embedding-97m-multilingual-r2`
- Pinned commit revision: `d0638e6c9b1f30388df3fd3187951b547c422883`
- License: Apache 2.0
- Dimensions: 384; max context 32,768 tokens (benchmark long text capped at 512 tokens)
- Pooling: CLS token (`last_hidden_state[:, 0, :]`); output L2-normalized
- Tokenizer: `tokenizer.json` from the repo, loaded with `tokenizers` 1.0.0 (`Tokenizer.compile()` API)
- Download method: `huggingface_hub.snapshot_download(..., revision=<sha>, allow_patterns=[...])`
  into `~/.local/share/mnemora/models/granite-embedding-97m-multilingual-r2/<revision>/`
- Committed metadata: `backend/embedding-manifest.json` (files, sizes, sha256, runtime
  versions, precision, preprocessing notes); small stdlib verifier at
  `backend/src/mnemora/embeddings/manifest.py`.

### Selectively downloaded files

14 files, **612,090,414 bytes total (583.7 MiB; 584 MiB on disk)**:

| File                                                                                                                                                                         |       Bytes | Role                    |
| ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------: | ----------------------- |
| `onnx/model.onnx`                                                                                                                                                            | 390,004,608 | ONNX FP32               |
| `onnx/model_quint8_avx2.onnx`                                                                                                                                                |  98,247,878 | ONNX INT8 (quint8 AVX2) |
| `openvino/openvino_model_qint8_quantized.bin`                                                                                                                                |  97,950,112 | OpenVINO INT8 weights   |
| `openvino/openvino_model_qint8_quantized.xml`                                                                                                                                |     537,315 | OpenVINO INT8 graph     |
| `tokenizer.json`                                                                                                                                                             |  25,301,672 | tokenizer               |
| `README.md`, `LICENSE`                                                                                                                                                       |      32,877 | model card, license     |
| `config.json`, `tokenizer_config.json`, `special_tokens_map.json`, `modules.json`, `1_Pooling/config.json`, `sentence_bert_config.json`, `config_sentence_transformers.json` |      15,916 | config/metadata         |

The full repo is **1,197,208,703 bytes (1,141.7 MiB)**, so the selective download avoids
558 MiB (48.9%) by excluding `model.safetensors` (195 MB), the FP32 OpenVINO pair (390 MB),
`model.sig` and `.gitattributes`. Exact sha256 values and sizes of all 14 files are pinned
in `backend/embedding-manifest.json`.

Optional Python packages installed for the benchmark (`uv add --optional embeddings`,
`uv sync --extra embeddings`): `onnxruntime` 1.32.0 (72.2 MiB), `openvino` 2026.5.1
(180.3 MiB), `tokenizers` 1.0.0 (5.1 MiB), `huggingface-hub` 2.8.0 (3.2 MiB); `numpy`
2.5.5 (50.3 MiB) was already a base dependency. OpenVINO accounts for 180 MiB of optional
install size.

## Preprocessing and query/document prefixes (D3)

- Normalization: UNICODE NFKC + trimmed whitespace; no other rewriting.
- **No query prefix and no document prefix are required.** The model card usage encodes raw
  queries and passages directly, and the repo's `config_sentence_transformers.json` has
  `"prompts": {"query": "", "document": ""}`. Both query and document use the same
  encoding path.
- Pooling: CLS token; output L2-normalized (`float32`), so cosine similarity equals dot
  product.
- Profile preprocessing version recorded in the manifest: `granite-r2-nfkc-cls-l2-v1`.

## Runtime performance (measured)

Commands (run from the repository root):

```bash
uv sync --project backend --extra embeddings
uv run --project backend --extra embeddings python backend/benchmarks/run_runtime_benchmark.py
```

Method: each runtime runs in a fresh subprocess (isolating peak RSS); 2 threads; 2 warmup
calls before latency loops; 30 samples for short texts (median 12 tokens) and 12 samples
for 512-token texts; batch throughput uses batch 16 short texts (10 iterations) and batch
8 × 512-token texts (2 iterations); latency is end-to-end tokenize + infer + CLS pool +
L2 normalize. Peak RSS is `ru_maxrss` of the child process (includes Python/tokenizer
baseline ~314 MiB before runtime load).

| Runtime                                              | Model load s ↓ | Peak RSS MiB ↓ | Short p50 ms ↓ | Short p95 ms ↓ | 512-tok p50 ms ↓ | 512-tok p95 ms ↓ | Short batch texts/s ↑ | 512-tok batch texts/s ↑ |
| ---------------------------------------------------- | -------------: | -------------: | -------------: | -------------: | ---------------: | ---------------: | --------------------: | ----------------------: |
| ONNX FP32 (`onnx/model.onnx`)                        |          0.807 |          946.0 |          12.58 |          14.84 |           382.55 |           402.27 |                127.06 |                    2.27 |
| ONNX INT8 (`onnx/model_quint8_avx2.onnx`)            |      **0.303** |      **640.1** |       **9.85** |      **12.01** |           400.59 |           410.19 |                121.31 |                **2.35** |
| OpenVINO INT8 (`openvino_model_qint8_quantized.xml`) |          0.594 |          837.4 |          14.24 |          17.37 |           412.17 |           431.86 |                 96.35 |                    2.33 |

Tokenizer load time was ~1.19 s in each child. All three configs returned exactly **384
dimensions** with max L2-norm error ≤ `1.2e-07`.

## Retrieval quality (synthetic D8 corpus)

Command:

```bash
uv run --project backend --extra embeddings python backend/benchmarks/run_quality_benchmark.py
```

Corpus: 60 synthetic documents (20 Spanish, 20 technical English, 20 code snippets) and 42
judged queries (14 each for `es`, `en`, `code`, graded relevance labels 1/2), committed
under `backend/benchmarks/data/`. Rankings are cosine similarity over L2-normalized
vectors; Recall@5/@10 and nDCG@10 use the graded relevance labels.

| Runtime       | Recall@5 | Recall@10 |    MRR | nDCG@10 | Δ nDCG@10 vs FP32 |
| ------------- | -------: | --------: | -----: | ------: | ----------------: |
| ONNX FP32     |   0.9524 |    0.9762 | 1.0000 |  0.9797 |                 — |
| ONNX INT8     |   0.9524 |    0.9762 | 1.0000 |  0.9788 |           -0.0009 |
| OpenVINO INT8 |   0.9524 |    0.9762 | 1.0000 |  0.9797 |            0.0000 |

Per-language breakdown:

| Runtime       | Lang           |              Recall@5 |             Recall@10 |             MRR |                  nDCG@10 |
| ------------- | -------------- | --------------------: | --------------------: | --------------: | -----------------------: |
| ONNX FP32     | es / en / code | 0.9643 / 0.8929 / 1.0 | 0.9643 / 0.9643 / 1.0 | 1.0 / 1.0 / 1.0 | 0.9793 / 0.9689 / 0.9909 |
| ONNX INT8     | es / en / code | 0.9643 / 0.8929 / 1.0 |    1.0 / 0.9286 / 1.0 | 1.0 / 1.0 / 1.0 | 0.9797 / 0.9672 / 0.9895 |
| OpenVINO INT8 | es / en / code | 0.9643 / 0.8929 / 1.0 | 0.9643 / 0.9643 / 1.0 | 1.0 / 1.0 / 1.0 | 0.9793 / 0.9689 / 0.9909 |

D8 working tolerance is at most 0.02 absolute nDCG@10 loss for INT8 versus FP32; ONNX INT8
is within tolerance (-0.0009) and OpenVINO has no measurable loss.

### Cross-runtime vector agreement

Cosine agreement over the same 102 texts (60 documents + 42 queries), plus mean overlap
of each query's top-10 document set:

| Pair                      | Mean cosine | Min cosine | p05 cosine | Top-10 overlap |
| ------------------------- | ----------: | ---------: | ---------: | -------------: |
| ONNX FP32 ↔ ONNX INT8     |     0.95860 |    0.93110 |    0.93930 |         0.8000 |
| ONNX FP32 ↔ OpenVINO INT8 |     0.99985 |    0.99972 |    0.99980 |         0.9905 |
| ONNX INT8 ↔ OpenVINO INT8 |     0.95875 |    0.93160 |    0.93910 |         0.8024 |

OpenVINO's INT8 model stays very close to the FP32 reference vectors; the ONNX
`quint8_avx2` model differs more in raw vector space (mean cosine 0.959) while keeping
retrieval metrics within 0.001 nDCG.

## Batch invariance of ONNX vectors (T2 determinism debt)

Measured on 20 mixed-length short texts (2 to ~30 tokens), comparing each text alone
against the same text inside one 20-item batch, both model files on this machine:

| Model file                           | Max cosine distance | Mean cosine distance | Identical float32 bytes |
| ------------------------------------ | ------------------: | -------------------: | ----------------------- |
| `onnx/model_quint8_avx2.onnx` (INT8) |           3.280e-02 |            2.189e-02 | no                      |
| `onnx/model.onnx` (FP32)             |           1.788e-07 |           -2.384e-08 | yes                     |

The INT8 quantized model's padded batched output depends on the longest text in the
batch (3.3e-2 cosine distance, far above the 1e-5 invariant threshold). FP32 stays
within float32 noise (1.8e-7, below 1e-5).

`OnnxEmbeddingProvider.embed_documents` therefore now encodes one text at a time, so
vectors depend only on the text and profile. Throughput measured over the same 20
texts with 5 passes after warmup (threads=2):

| Model file | Batched texts/s | Per-text texts/s | Wall-time ratio (per-text / batched) |
| ---------- | --------------: | ---------------: | -----------------------------------: |
| INT8       |            68.9 |            100.5 |                                0.69x |
| FP32       |            68.8 |             72.6 |                                0.95x |

Mixed-length batches pay padding cost up to the longest sequence, so per-text encoding
is not slower here; equal-length batches would lose the vectorised batch gain. The
`model`-marked test `test_real_provider_embed_documents_is_batch_invariant` asserts
identical bytes for single vs batched vs query calls.

## Recommendation (D1)

**Use ONNX Runtime CPU as the default runtime engine; do not adopt OpenVINO as the default.**

Evidence for rejecting OpenVINO INT8 as default on this machine (Haswell, AVX2, no VNNI):
no clear gain was measured. It was slower than ONNX FP32 and ONNX INT8 on short queries
(p50 14.24 ms vs 12.58 ms FP32 / 9.85 ms INT8), slower on 512-token latency (p50 412.17 ms
vs 382.55 ms FP32 / 400.59 ms INT8), slower on short-batch throughput (96.35 vs 127.06
FP32 / 121.31 INT8 texts/s), and uses 837.4 MiB peak RSS versus 640.1 MiB for ONNX INT8,
while adding 180 MiB of optional installed packages. Its only measured small wins are
faster load than ONNX FP32 (0.594 s vs 0.807 s) and near-FP32 vector fidelity, neither of
which offsets the latency/throughput/memory costs.

**Recommended default profile within ONNX Runtime CPU: ONNX INT8
(`onnx/model_quint8_avx2.onnx`), with ONNX FP32 (`onnx/model.onnx`) retained as the
portable quality baseline and fallback.** ONNX INT8 versus FP32 on this machine: peak RSS
640.1 vs 946.0 MiB (-32%), model load 0.303 vs 0.807 s (-62%), short-text p50 9.85 vs
12.58 ms (-22%), short batch 121.3 vs 127.1 texts/s (-4.5%), 512-token p50 400.6 vs
382.5 ms (+4.7%), 512-token batch 2.35 vs 2.27 texts/s (+3.5%), and nDCG@10 0.9788 vs
0.9797 (-0.0009, well inside the 0.02 tolerance with identical Recall@5/@10 and MRR). If
T2/subsequent work needs maximum x86 portability without AVX2 or the slightly faster
512-token encoding path, ONNX FP32 is the documented baseline fallback; both files are in
the manifest and verified on disk.

## Verification and scope notes

- `cd backend && uv run ruff format --check . && uv run ruff check . && uv run mypy src && uv run pytest`
  is green without the optional `embeddings` group; new tests use stdlib only and the
  real-model manifest check is marked `model` and skips when the model is absent.
- No model binaries are committed; `.gitignore` covers ONNX/safetensors artifacts and
  benchmark caches.
- This task covers S1, S3, S4 and the S10 benchmark/dimension/normalization/quality
  portion only; SQLite-Vector, cache key, scale benchmark and deletion remain in T2–T4.

## T4 end-to-end semantic search pipeline baseline (batch-invariant provider)

Date: 2026-12-18 (T4, same branch). Command:

```bash
cd backend && .venv/bin/pytest -m model tests/test_semantic_search_pipeline.py -q
```

The T4 pipeline indexes the committed D8 corpus through `EmbeddingIndexService` +
`SqliteEmbeddingVectorStore` with the real ONNX INT8 provider
(`int8-dynamic-quint8-avx2`), runs all 42 judged queries through `SemanticSearchService`,
and scores the ranked memory versions with the shared metrics in
`mnemora.retrieval.quality`. All 60 indexed vectors are 384 dimensions.

| Scope   | Recall@5 | Recall@10 |    MRR | nDCG@10 |
| ------- | -------: | --------: | -----: | ------: |
| Overall |   0.9524 |    0.9881 | 1.0000 |  0.9800 |
| es      |   1.0000 |    1.0000 | 1.0000 |  0.9821 |
| en      |   0.8571 |    0.9643 | 1.0000 |  0.9670 |
| code    |   1.0000 |    1.0000 | 1.0000 |  0.9909 |

The T1 table above was measured with batch-of-32 encoding. T2 changed
`OnnxEmbeddingProvider` to encode one text at a time because the quantized model's
output depends on batch padding width (see "Batch invariance of ONNX vectors" above).
With the batch-invariant provider, overall Recall@5/@10, MRR, nDCG@10 and all
per-language nDCG@10/MRR remain within 0.02 absolute of both T1 FP32 and INT8 numbers;
per-language Recall@5/@10 shifts by up to 0.036 (for example es Recall@5 1.0000 vs
0.9643 and en Recall@5 0.8571 vs 0.8929), which is the measured batch-composition
effect rather than an int8 quality regression. The T4 model test pins the measured
batch-invariant baseline within 0.02 absolute.
