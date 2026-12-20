# Phase 6 — Minimal UI and Integral Evaluation Report

Phase 6 delivers the minimal read-only web console, the read-only console API
projection, the isolated integral evaluation harness, the real end-to-end
console test, CI wiring and this report (S1, S2, S3; D1-D5).

## Deliverables against the spec

| Spec | Requirement                                                        | Delivered                                                                                                                                               | Evidence                                                                                         |
| ---- | ------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| S1   | "dashboard de estado;"                                             | Server-rendered dashboard with health, readiness, diagnostics summary, memory counts, capture sessions, pending verdicts and latest evaluation summary. | `apps/web/src/app/page.tsx`, `docs/web-console.md`, `docs/console.md`, `test/e2e/console.e2e.ts` |
| S1   | "búsquedas;"                                                       | Memory text search over the existing `/v1/memory/search` endpoint with project requirement, filters and server-side type filtering note.                | `apps/web/src/app/memories/page.tsx`, `apps/web/test/e2e/console.e2e.ts`                         |
| S1   | "inspección de memorias e índice;"                                 | Memory list/detail inspection and code index state per project (files, symbols, edges, languages, freshness).                                           | `apps/web/src/app/memories/`, `apps/web/src/app/projects/`, `apps/web/test/e2e/console.e2e.ts`   |
| S1   | "evaluación de calidad, tiempo, consumo y fallos."                 | `mnemora.evaluation` CLI with isolated workspace, JSON report, Markdown companion, baseline check and console `evaluation/latest` projection.           | `backend/src/mnemora/evaluation/`, `docs/evaluation.md`, `docs/benchmarks/evaluation-phase6.md`  |
| S2   | "health y estado del sistema;"                                     | Pure health summary, database/migration readiness and safe diagnostics summary in overview and dashboard.                                               | `/v1/console/overview`, `apps/web/src/app/page.tsx`                                              |
| S2   | "lista de proyectos;"                                              | Paginated known projects union of memory, code and capture with counters.                                                                               | `/v1/console/projects`, `apps/web/src/app/projects/page.tsx`                                     |
| S2   | "estadísticas de memorias;"                                        | Tenant-scoped memory counts by state and type with zero-filled keys.                                                                                    | `/v1/console/overview`, dashboard count tables                                                   |
| S2   | "estado de indexación;"                                            | Registered flag, file/symbol/edge counts, languages, last indexed time and bounded freshness.                                                           | `/v1/console/projects/{id}/index`, `apps/web/src/app/projects/[id]/page.tsx`                     |
| S2   | "búsqueda y exploración básica."                                   | Read-only code explore form over the existing explore endpoint and bounded memory search/inspection.                                                    | `apps/web/src/app/code/page.tsx`, `apps/web/src/app/memories/`                                   |
| S3   | "La visualización 3D con Three.js no es requisito del primer MVP." | No 3D view is implemented or required; the console is plain server-rendered HTML/CSS.                                                                   | `apps/web/src/app/`                                                                              |
| S3   | Out of MVP items                                                   | No advanced 3D UI, own code editor, active multi-tenant SaaS, autonomous agents with repository authority, Redis or microservices.                      | This report, limits below                                                                        |

The real e2e test in `apps/web/test/e2e/console.e2e.ts` spawns the real FastAPI
backend on a free loopback port with a temporary SQLite database and runtime-built
token/tenant, waits for `/ready`, seeds memories, a registered and indexed
temporary code project, an Advisor verdict and capture events through public
endpoints, generates one evaluation report with the CLI, renders the real server
components against the backend, asserts real content, no token in rendered HTML,
only the documented read-only explore POST as a non-GET request, degraded
rendering when the backend is stopped and recovery on the same database after
restart. When `backend/.venv/bin/python` (or the `MNEMORA_BACKEND_PYTHON`
override) is missing or not executable, the suite prints one explicit message
naming the path and how to create it (`cd backend && uv sync --frozen`) and skips
locally; when `MNEMORA_E2E_REQUIRE_BACKEND` is `1`/`true` (case-insensitive) or
`CI` is truthy (defined, non-empty and not `0`/`false`, case-insensitive) it
fails with a clear error instead of passing without running any test. It is
excluded from the default `pnpm test`.

## How to run

### Backend

```bash
cd backend
uv sync --frozen
uv run uvicorn mnemora.api.app:create_app --factory --host 127.0.0.1 --port 8000
```

`GET /health`, `GET /ready` and `GET /diagnostics` stay open; `/v1/*` requires
`Authorization: Bearer <token>` when `MNEMORA_API_TOKEN` is configured and uses
the server-authoritative tenant (`MNEMORA_TENANT_ID`).

### Web console

```bash
pnpm install --frozen-lockfile
MNEMORA_URL=http://127.0.0.1:8000 MNEMORA_API_TOKEN=<runtime-token> pnpm --filter @mnemora/web dev
```

Pages are documented in [`web-console.md`](web-console.md) and the read-only
console API in [`console.md`](console.md). Run the unit suite with
`pnpm --filter @mnemora/web test`, the real e2e suite with
`pnpm --filter @mnemora/web test:e2e` (or `make web-e2e`), and the whole workspace
checks with `pnpm lint`, `pnpm typecheck`, `pnpm test`, `pnpm format:check`. Set
`MNEMORA_BACKEND_PYTHON` to test against an executable Python interpreter outside
`backend/.venv`; a missing or non-executable interpreter skips locally unless
`MNEMORA_E2E_REQUIRE_BACKEND=1` or a truthy `CI` is set, which makes the suite
fail instead of skipping.

### Evaluation

Run from `backend/` with the backend virtual environment:

```bash
timeout 900 .venv/bin/python -m mnemora.evaluation run --quick --out /tmp/mnemora-evaluation
timeout 900 .venv/bin/python -m mnemora.evaluation run --out docs/benchmarks --update-baseline
timeout 900 .venv/bin/python -m mnemora.evaluation run --check
```

`make evaluation` wraps the full run to `/tmp/mnemora-evaluation`. The harness
never opens the user's database or network and refuses external-model settings;
details are in [`evaluation.md`](evaluation.md).

### CI

`.github/workflows/ci.yml` adds a `web-console-e2e` job that needs `backend` and
uses the same Python/Node setup as the adapter e2e job. Both e2e jobs set
`MNEMORA_E2E_REQUIRE_BACKEND=1` on their test step so a missing backend virtual
environment fails the job instead of skipping every test silently. The backend
job also runs
`uv run python -m mnemora.evaluation run --quick --out $RUNNER_TEMP/eval` only as
a CLI smoke check; evaluation is not a CI gate because timings and RSS are
hardware-dependent and `--check` is deliberately not run in CI.

## Measured numbers

Quoted exactly from [`benchmarks/evaluation-phase6.md`](benchmarks/evaluation-phase6.md):

- Generated at: `2026-12-20T04:12:30.190033+00:00`
- Embedding mode: `local_onnx`
- Machine: `cpu` `Intel(R) Core(TM) i5-4200M CPU @ 2.50GHz`, `mem`
  `12445396992` (12 GiB), `python` `3.12.16`

Quality:

| Metric                 |  Value |
| ---------------------- | -----: |
| `code_mrr`             | 1.0000 |
| `code_recall_at_10`    | 1.0000 |
| `code_recall_at_5`     | 1.0000 |
| `context_mrr`          | 0.9467 |
| `context_ndcg_at_10`   | 0.8987 |
| `context_recall_at_10` | 0.9700 |
| `context_recall_at_5`  | 0.8500 |
| `memory_mrr`           | 1.0000 |
| `memory_recall_at_10`  | 0.9821 |
| `memory_recall_at_5`   | 0.9643 |

Latency:

| Operation        |  p50 ms |  p95 ms |  max ms |
| ---------------- | ------: | ------: | ------: |
| `capture_ingest` |  0.3531 |  0.5046 |  0.6419 |
| `code_explore`   |  9.7259 | 16.1691 | 17.1491 |
| `context_build`  |  3.9294 |  4.2795 |  4.3157 |
| `memory_ingest`  | 10.8050 | 11.9824 | 16.3154 |
| `memory_search`  |  0.4050 |  0.4454 |  0.5903 |

Consumption:

- `database_mb`: 0.7070
- `embedding_model_rss_delta_mb`: 320.1992
- `peak_rss_mb`: 451.2109
- `vm_hwm_mb`: 451.2109

Failures:

- total=5, degraded_gracefully=2, rejected_cleanly=3, crashed=0

| Scenario                         | Classification        | Observed                        |
| -------------------------------- | --------------------- | ------------------------------- |
| `embedding_provider_unavailable` | `degraded_gracefully` | `semantic_degraded`             |
| `database_busy_locked`           | `degraded_gracefully` | `MemoryStorageUnavailableError` |
| `oversized_input`                | `rejected_cleanly`    | `CodeQueryValidationError`      |
| `malformed_input`                | `rejected_cleanly`    | `MemoryValidationError`         |
| `missing_code_project`           | `rejected_cleanly`    | `project_not_found`             |

### Honest weak spots

- Context relevance is the weakest quality area: `context_recall_at_5` is
  0.8500, `context_ndcg_at_10` is 0.8987 and `context_mrr` is 0.9467, below the
  perfect memory/code MRR values.
- Memory retrieval is strong but not perfect: `memory_recall_at_5` is 0.9643 and
  `memory_recall_at_10` is 0.9821.
- Latencies are single-host warm-up measurements on the 2013-era i5-4200M with
  the local ONNX model loaded; `code_explore` p95 is 16.1691 ms and
  `memory_ingest` p95 is 11.9824 ms, while the remaining operations are
  sub-millisecond to a few milliseconds. They vary with CPU load, disk and model
  availability and are not SLOs.
- Consumption is dominated by the local ONNX embedding model:
  `embedding_model_rss_delta_mb` is 320.1992 and `peak_rss_mb` is 451.2109,
  while `database_mb` is only 0.7070. A run without the pinned model files
  continues with `lexical_only` and lower retrieval quality, so numbers are only
  comparable within the same embedding mode.
- Failure injection covers five scenarios (embedding provider unavailable,
  database busy/locked, oversized input, malformed input and missing code
  project); all degrade or reject cleanly with `crashed=0`, but that is not proof
  against other failure modes.
- Quality corpora are small synthetic regression fixtures, not universal
  retrieval quality claims. `--check` only compares against the committed
  baseline for the same mode with fixed tolerance.

## Security model summary

- **Console API:** `/v1/console/*` is GET-only, uses the same bearer token and
  server-authoritative tenant as `/v1`, opens `PRAGMA query_only = ON` SQLite
  connections, bounds list/page/summary sizes, and returns `{"detail": "..."}`
  errors. The latest evaluation loader confines reads to the configured
  directory without following symlinks, caps files at 256 KiB and summaries at
  64 KiB, and returns `404` without leaking paths or content for invalid reports.
- **Web console:** `MNEMORA_URL`, `MNEMORA_API_TOKEN` and `MNEMORA_ALLOW_REMOTE`
  are read only on the server in `src/server/backend.ts`; the token appears only
  in the `Authorization: Bearer` header, never in URLs, logs, error text, client
  bundles or rendered HTML. Loopback is allowed over `http:`/`https:`, remote
  hosts require `MNEMORA_ALLOW_REMOTE=1`, HTTPS and a token. Every response is
  validated with Zod; failures render only a typed reason kind. Rendering is
  read-only: only GET requests plus the documented read-only code explore POST,
  no server actions, no `dangerouslySetInnerHTML`, no write UI.
- **Evaluation harness:** each run uses its own `mkdtemp` workspace and SQLite
  database with a fixed clock, never opens the user's database or network, and
  refuses any enabled `MNEMORA_*` external-model setting before writing output.
  Reports exclude absolute home paths and secrets.
- **E2E evidence:** the console e2e test builds the token and tenant at runtime,
  binds the backend to loopback, asserts the token appears in no rendered HTML
  and URL, and records requests to prove the only non-GET request is the
  documented explore `POST`.

## Limits and next steps

Not done in Phase 6:

- **Pi real-session manual checks pending from Phase 5.** The manual real-session
  checklist in [`pi-adapter.md`](pi-adapter.md) remains pending; the adapter e2e
  runs against the real local backend with simulated Pi events.
- **Core authentication.** Only the shared configured bearer token plus the
  server-authoritative tenant exist; there is no multi-user Core identity,
  per-user login, tenant provisioning or fine-grained authorization.
- **3D visualization.** No Three.js or advanced 3D UI is implemented; it is not
  an MVP requirement. There is no own code editor, no autonomous agent with
  repository authority, no Redis and no microservices.
- **Write UI.** Advisor decisions remain human-only in the Pi `/mnemora:decide`
  command; the web console exposes no mutation actions.
- **Deployment and SLOs.** No production deployment, no CD pipeline and no
  invented SLO thresholds; CI only smoke-runs the evaluation CLI without
  `--check`.

Next steps: complete the manual Pi real-session verification, design Core
authentication and multi-tenant authority, and only then consider additional UI
surfaces or optional 3D exploration.
