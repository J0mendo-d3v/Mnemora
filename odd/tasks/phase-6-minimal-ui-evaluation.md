# Phase 6 — Minimal UI and Integral Evaluation (Mnemora / Quipu)
Spec source: /home/j0mendo-d3v/Descargas/Mnemora_Quipu_Especificacion_Tecnologica_y_MVP_V1.1.md (17.2 H, 17.3, 17.4 Fase 6).
Branch: feat/phase-6-minimal-ui-evaluation (chained on feat/phase-5-gentle-shell-adapter; PRs #1-#6 open and stacked). Current state: backend has memory ingest/search/get, code index/queries/explore, advisor, capture, context, profile, /health, /diagnostics, /ready; web app is a placeholder page ("Pendiente de conexión con el backend"); contracts generated from OpenAPI into apps/web/src/contracts.

## Specs
- S1 (17.4 Fase 6): "dashboard de estado;" "búsquedas;" "inspección de memorias e índice;" "evaluación de calidad, tiempo, consumo y fallos."
- S2 (17.2 H): "health y estado del sistema;" "lista de proyectos;" "estadísticas de memorias;" "estado de indexación;" "búsqueda y exploración básica." "La visualización 3D con Three.js no es requisito del primer MVP."
- S3 (17.3 out of MVP): "UI 3D avanzada;" "editor de código propio;" "multi-tenant SaaS activo;" "agentes autónomos con autoridad sobre repositorios;" "Redis;" "microservicios."

## Design decisions (owned by the orchestrator; the spec leaves them open)
- D1 Read-only console API in the backend under `/v1/console/*` (same auth and tenant dependencies; no writes): `overview` (version, health, readiness, diagnostics summary, memory counts by state and type, capture session count, pending Advisor verdict count, last evaluation report summary if present), `projects` (known project ids from memory, code and capture with counts), `projects/{id}/index` (code index state: files, symbols, edges, last indexed time, freshness), `memories` (paginated read-only list filtered by state/type/project, bounded page size) and `evaluation/latest`. Existing search/get/explore endpoints are reused for search and inspection; nothing new is added when an endpoint already covers the need.
- D2 Web (Next.js, server-side proxy): pages render on the server and call the backend with `MNEMORA_URL` and `MNEMORA_API_TOKEN` read only on the server; the token never reaches the browser bundle or any response. Read-only UI: dashboard, projects list and detail (index state), memory list/search/inspect, code explore. NO mutating actions: Advisor decisions stay human-only in the Pi command (Phase 5 D5). UI language Spanish, accessible semantics, no 3D, no new heavy dependencies.
- D3 Evaluation harness `mnemora.evaluation`: CLI `python -m mnemora.evaluation run` producing a deterministic-schema JSON plus a Markdown report in docs/benchmarks. Quality: retrieval Recall@k/MRR for memory and code over the existing eval corpora and the context engine's relevance metrics. Time: p50/p95/max latency of ingest, memory search, context build, code explore, capture ingest on a seeded temp database. Consumption: peak RSS, database size, embedding model resident memory (stdlib only: resource, /proc). Failures: fault-injection scenarios (embedding provider unavailable, database busy, oversized input, malformed input) counting graceful degradations versus crashes. The harness never touches the user's real database or network, and refuses to run external models.
- D4 Thresholds: no invented SLOs. The report records measured values on the target machine (i5-4200M, 12 GiB) and compares them with the previously documented benchmarks; regressions beyond a stated tolerance fail the CLI exit code only with `--check`.
- D5 Out of scope: auth for multi-tenant, write UI, 3D, MCP, deployment, Pi session testing.

## Tasks
- [ ] T1 (S1,S2,D1) route: gentle-ai-worker — backend console API, schemas, contracts regeneration, docs, tests.
- [ ] T2 (S1,D3,D4) route: gentle-ai-worker — evaluation harness, CLI, report and benchmark doc, tests. Disjoint from T1.
- [ ] T3 (S1,S2,D2) route: gentle-ai-worker — web UI over generated contracts (server proxy, pages, tests, docs). Depends T1.
- [ ] T4 (S1,S3) route: gentle-ai-worker — end-to-end test (real backend + web server render), CI wiring, docs, final report. Depends T1-T3.

## Log
- L1: "empieza" (after Phase 5 closed, proposal to start Phase 6)
- L2: The spec lists Phase 6 in four bullets and the minimal UI in five; the API surface, UI technology wiring and evaluation metrics are decisions D1-D4 and can be changed on request.
