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
