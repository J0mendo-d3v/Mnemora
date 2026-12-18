# Mnemora / Quipu

Mnemora is a local-first product for persistent memory, organized knowledge, technical
research, recoverable context and decision intelligence. Quipu is its cognitive engine:
it coordinates projects and profiles, memory, evidence retrieval, context, agents,
tools, audit and traceability.

## Repository layout

- `backend/` — Python 3.12 + FastAPI cognitive engine, SQLite infrastructure and
  contract exporter (`src/mnemora`, `tests/`).
- `apps/web/` — Next.js + React + TypeScript interface, contract types and runtime
  validators.
- `contracts/` — generated OpenAPI document (`openapi.json`) and JSON Schema artifacts
  (`schemas/`), committed as the shared machine-readable contract.
- `odd/` — ODD task specifications and logs.

## Development

Requirements: `uv` with Python 3.12, Node.js 22 and pnpm.

### Backend

```bash
cd backend
uv sync --frozen
uv run pytest
uv run ruff check
uv run ruff format --check
uv run mypy
```

Run the API locally with `uv run uvicorn mnemora.api.app:create_app --factory --reload`
(serves `GET /health`, `GET /diagnostics` and the Phase 1 memory endpoints below).

### Web

```bash
pnpm install --frozen-lockfile
pnpm dev          # or: pnpm --filter @mnemora/web dev
pnpm test
pnpm typecheck
pnpm build
```

### Memory API (Phase 1)

Phase 1 covers the memory foundation: the `memory_*` lineage schema, deterministic
normalization and exact deduplication, idempotent ingestion, FTS5 indexing, BM25
retrieval and the HTTP surface for ingest, search and lookup. `tenant_id` and
`project_id` are explicit request parameters; this phase has no authentication or
curator state-transition endpoints (the Curator service owns those writes internally).

- `POST /v1/memory/ingest` — body is an observation with full lineage context plus
  `idempotency_key`. Returns `201` with `{"memory_id", "state", "duplicate": false}`
  for a new memory, or `200` with `duplicate: true` for duplicate content or an
  idempotent replay. Invalid input and secret-looking content return `422`.
- `GET /v1/memory/search` — query parameters `q` (non-blank, at most 256
  characters), `project_id` (required), `tenant_id` (default `default`), repeated
  `states` (default `ACTIVE`), `limit` (1–50, default 20) and `offset`
  (non-negative, default 0). Results are BM25-ordered and scoped to the requested
  tenant and project; `DELETED` memories are never returned. Invalid query
  parameters return `422`.
- `GET /v1/memory/{memory_id}` — requires `tenant_id` and `project_id` query
  parameters and returns the memory with its current version content. Missing,
  `DELETED` or out-of-scope memories return `404`.

Error responses share one shape: `{"detail": "..."}`. Invalid input or search
parameters return `422`. When SQLite is locked or busy, the memory endpoints return
`503` with a `Retry-After` header so clients can retry; rejected or unavailable
requests write no rows, versions, sources, evidence, events or search-index entries.

### Embeddings (Phase 2)

Phase 2 adds the embedding foundation: deterministic profiles, an exact (hash-keyed)
embedding cache, a local Granite 97M Multilingual R2 provider on ONNX Runtime CPU, a
SQLite-Vector exact-search store over `embedding_*` tables, Curator deletion of vectors
and unshared cache entries, the retrieval quality harness and semantic search service
(domain-only in this phase; no HTTP endpoint), plus non-sensitive embedding fields in
`GET /diagnostics`. `GET /v1/memory/search` remains BM25-only. See
[`docs/embeddings.md`](docs/embeddings.md) for profiles, cache key, deletion rules and
measured baselines.

The optional `embeddings` dependency group is never part of the base install; the base
test suite passes without it, and real-model tests are marked `model` and skip when the
model or extras are absent:

```bash
cd backend
uv sync --extra embeddings
```

Model files live outside the repository at
`~/.local/share/mnemora/models/granite-embedding-97m-multilingual-r2/<revision>/` with the
revision pinned in `backend/embedding-manifest.json`; no model binaries are committed.
Fetch exactly the manifest-pinned files with size and sha256 verification:

```bash
cd backend
uv run --extra embeddings python -m mnemora.infra.embeddings.download
```

The command exits non-zero if any downloaded file fails manifest size/sha256 verification
(`--manifest` and `--model-root` override the defaults).

Run the benchmarks and real-model tests:

```bash
# Retrieval quality on the committed es / technical en / code corpus
uv run --project backend --extra embeddings python backend/benchmarks/run_quality_benchmark.py
# Runtime load/memory/latency comparison (ONNX FP32, ONNX INT8, OpenVINO INT8)
uv run --project backend --extra embeddings python backend/benchmarks/run_runtime_benchmark.py
# Vector-store scale benchmark
uv run --project backend --extra embeddings python backend/benchmarks/run_vector_scale_benchmark.py --size 10000
# Real-model tests (skipped without model files or the optional group)
cd backend && uv run --extra embeddings pytest -m model -q
```

Measured reports live in [`docs/benchmarks/embedding-phase2.md`](docs/benchmarks/embedding-phase2.md)
and [`docs/benchmarks/vector-store-phase2.md`](docs/benchmarks/vector-store-phase2.md).
`GET /diagnostics` reports embedding table presence, profile/vector/cache counts, model
manifest verification (without loading the model), the model directory name and the
active runtime/precision when configured; it exposes no memory content or private paths.

### Contracts

Regenerate the OpenAPI document, JSON Schemas (including the memory API request,
response and error contracts) and TypeScript types:

```bash
cd backend
uv run python -m mnemora.contracts.export

cd ..
pnpm contracts:generate
```

Check that committed artifacts match the backend models:

```bash
cd backend
uv run python -m mnemora.contracts.export --check

cd ..
pnpm contracts:check
```

### Checks

`make contracts`, `make backend-test`, `make web-test` and `make check` wrap the
commands above.
