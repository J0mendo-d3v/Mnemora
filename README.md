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
(serves `GET /health` and `GET /diagnostics`).

### Web

```bash
pnpm install --frozen-lockfile
pnpm dev          # or: pnpm --filter @mnemora/web dev
pnpm test
pnpm typecheck
pnpm build
```

### Contracts

Regenerate the OpenAPI document, JSON Schemas and TypeScript types:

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
