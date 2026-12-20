# Phase 2 — Embedding Foundation (Mnemora / Quipu)
Spec source: /home/j0mendo-d3v/Descargas/Mnemora_Quipu_Especificacion_Tecnologica_y_MVP_V1.1.md (sections 7.6, 8, 9, 17.2-C, 17.4 Fase 2, 19.1, 19.2, 19.5, ADR-007..010).
Branch: feat/phase-2-embedding-foundation (chained on feat/phase-1-memory-foundation, PR #2 open). Machine: Intel i5-4200M (Haswell, AVX2, no AVX512/VNNI), 2 cores / 4 threads, ~11.6 GiB RAM, no usable GPU/NPU. Granite model is not on disk and no ML runtime is installed.

## Specs
- S1 (scope, 17.4): "benchmark Granite 97M en hardware objetivo;" "ONNX vs OpenVINO INT8;" "integración SQLite-Vector;" "caché exacta;" "pruebas de calidad de retrieval;" "persistencia vectorial y eliminación."
- S2 (17.2-C): "Granite 97M Multilingual R2; proveedor Python local; runtime ONNX u OpenVINO seleccionado mediante benchmark; vectores de 384 dimensiones; caché exacta por hash/perfil; SQLite-Vector; índice vectorial inicial con búsqueda exacta; pruebas de almacenamiento, recuperación, update y delete."
- S3 (model, 8.1): `ibm-granite/granite-embedding-97m-multilingual-r2`, Apache 2.0, 384 dimensions. "No se descargará el repositorio completo." "El tamaño final instalado debe medirse con una descarga selectiva y quedar registrado en el manifiesto de dependencias."
- S4 (runtime, 8.2): "La selección de runtime deberá registrar versión del modelo, revisión exacta, tokenizer, runtime, precisión y configuración." "no exigir GPU".
- S5 (port, 8.3): `EmbeddingProvider` with `embed_documents(items, profile)`, `embed_query(query, profile)`, `get_profile()`, `health_check()`.
- S6 (profiles, 8.4): "No mezclar vectores de modelos, dimensiones o configuraciones incompatibles. Un cambio de modelo abre una nueva generación/perfil y requiere re-embedding controlado."
- S7 (cache, 8.5): key = `hash(texto_normalizado + modelo + revision + tokenizer + runtime/profile + dimensions + normalization + preprocessing_version + task_type)`. "No utilizar similitud semántica como clave de caché." "Se debe poder eliminar o reconstruir el índice vectorial sin perder la posibilidad de reutilizar un embedding válido."
- S8 (SQLite-Vector, 9): "SQLite-Vector será el adaptador vectorial de V1"; depend on a `VectorStore` interface; first version exact search; "FTS5 y búsqueda vectorial convivirán en la misma base SQLite"; no HNSW/DiskANN assumed; quantization only after measuring.
- S9 (deletion, 7.6): "Una solicitud de eliminación deberá considerar contenido, versiones, embeddings, FTS, grafos, cachés, contextos derivados y copias de seguridad según la política de retención." DELETED is terminal.
- S10 (quality, 19.2): exactly 384 dims; same hash/profile returns the same vector; any change in content/model/config invalidates the cache; "OpenVINO INT8 se compara con ONNX y baseline FP32"; "se mide Recall@K, MRR y nDCG@10 en consultas en español, inglés técnico y código"; load/search/update/delete correct; "benchmark con 10k, 100k y, si es viable, 500k vectores"; 19.1 "medir consumo de RAM/CPU y latencia"; 19.5 "No fijar objetivos absolutos de latencia sin máquina y corpus representativos. El primer benchmark establecerá baseline."

## Design decisions (owned by the orchestrator; spec leaves them open)
- D1 Runtime: ONNX Runtime CPU is the default and the portable baseline; OpenVINO is only adopted if the measured benchmark on this machine shows a clear gain at acceptable quality (this CPU has no VNNI, so a gain is not assumed). ML packages go in an optional dependency group (`embeddings`), never in the base install; the test suite must pass without them.
- D2 Model files live outside the repo (default `~/.local/share/mnemora/models/<model>/<revision>/`), selective download only (tokenizer, config, the chosen ONNX and/or OpenVINO INT8 files), exact revision pinned in a committed manifest `backend/embedding-manifest.json` with file sizes and sha256. No model binaries are committed.
- D3 Preprocessing: unicode NFKC + trimmed text as the normalized input, L2-normalized output vectors, query/document prefixes only if the model card requires them (the writer reads the card and records it in the profile as `preprocessing_version`).
- D4 Cache key: sha256 over length-prefixed UTF-8 fields in the exact order of S7. Cache lives in `embedding_cache` independent of the vector table (S7). Stored as float32 little-endian BLOB.
- D5 Tables (prefix `embedding_*`): `embedding_profiles`, `embedding_cache`, `embedding_vectors` (one vector per memory version and profile; tenant_id/project_id reserved). Float32 exact search through SQLite-Vector (`full_scan`); the VectorStore port hides function names.
- D6 Deletion: Curator `delete` removes the vectors of that memory and the cache entries only reachable from its content, in the same transaction as the FTS removal.
- D7 Tests never need network or the real model: a deterministic fake provider backs unit/integration tests; real-model tests are marked `model` and skip when the model is not on disk. Quality and scale benchmarks are scripts under `backend/benchmarks/` writing reports to `docs/benchmarks/`.
- D8 Quality corpus: a synthetic, committed bilingual (es / technical en / code snippets) set of documents and judged queries. Report Recall@K, MRR and nDCG@10 per runtime; the T1 baseline sets tolerance, with a working rule of at most 0.02 absolute nDCG@10 loss for INT8 versus FP32 unless T1 evidence argues otherwise.
- D9 Scale benchmark: vector store at 10k and 100k (500k if time and RAM allow, reported either way) using the real 384-dim shape; RAM, latency and DB size recorded.

## Tasks
- [x] T1 (S1,S3,S4,S10) route: gentle-ai-worker — benchmark spike: optional `embeddings` dependency group, selective model download with manifest, bench scripts (ONNX FP32, ONNX INT8 if available, OpenVINO INT8) measuring load time, RAM, per-text latency and batch throughput on this machine, quality metrics on the D8 corpus; report in `docs/benchmarks/embedding-phase2.md` with the runtime decision. Commit: 03e968d. Result: ONNX Runtime CPU, INT8 (model_quint8_avx2) default, FP32 fallback; OpenVINO rejected (no gain on Haswell).
- [x] T2 (S5,S6,S7,S2) route: gentle-ai-worker — `embeddings/` domain: profile model, `EmbeddingProvider` port, normalization, exact cache key and `embedding_cache` + `embedding_profiles` (migration 0006), deterministic fake provider, provider for the runtime T1 selected. Depends T1. Commit: e51fd33
- [x] T3 (S8,S2,S9) route: gentle-ai-worker — `VectorStore` port and SQLite-Vector adapter, `embedding_vectors` (migration 0007), store/update/delete/exact top-k, Curator deletion integration (D6), reopen/backup checks, 10k/100k scale benchmark. Depends T2. Commits: e212d87 (T3a), ab3943c (T3b)
- [x] T4 (S10,S1) route: gentle-ai-worker — retrieval quality harness (Recall@K, MRR, nDCG@10 on es/en/code), semantic search service over the VectorStore, diagnostics fields for embeddings, docs and contracts. Depends T3. Commit: 0198fa1

## Log
- L1: "seguimos por la fae 2" (Phase 2 — Embedding Foundation)
- L2: Explorer found no numeric thresholds in the spec (19.5); D1-D9 above fill the gaps and can be changed on request.
