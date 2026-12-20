# Phase 0 — Repository and contracts (Mnemora / Quipu)
Spec source: /home/j0mendo-d3v/Descargas/Mnemora_Quipu_Especificacion_Tecnologica_y_MVP_V1.1.md (sections 4, 5, 6, 17.2-A, 17.4 Fase 0, 18).
Branch: feat/phase-0-foundation. Spike result: SQLite-Vector 1.2.0 (pip `sqliteai-vector`, module `sqlite_vector`, binary `binaries/vector.so`) + FTS5 PASS on Python 3.12 / SQLite 3.55.

## Specs
- S1: "crear estructura del monorepo;"
- S2: "definir OpenAPI y JSON Schema;"
- S3: "configurar Python, TypeScript, linting, tests y CI;"
- S4: "definir SQLite migrations y repositorios;"
- S5: "crear `/health` y diagnostics."
- S6: "backend Python + FastAPI;" "SQLite con migraciones;" "módulos y contratos tipados;" "health/diagnostics;" "logs estructurados;" "configuración PIP mínima."
- S7: SQLite base (spec 6.1): "`PRAGMA foreign_keys=ON`;" "WAL para concurrencia lectura/escritura;" "`busy_timeout` configurado y probado;" "migraciones numeradas y verificables;" "`integrity_check` en diagnóstico;"
- S8: "evitar lógica de negocio dentro de endpoints." / "validación de entrada con Pydantic;" / TypeScript "`strict: true`;"
- S9: Python pinned to 3.12 (uv), dependencies locked (`uv.lock`); table prefixes per context (`memory_*`, `kg_*`, `code_*`, `doc_*`, `embedding_*`, `audit_*`); reserve `tenant_id` and `project_id`.

## Tasks
- [x] T1 (S1,S3,S5,S6,S8,S9) route: gentle-ai-worker — backend scaffold: `backend/` uv project, hexagonal package layout `src/mnemora/{core,memory,ingestion,embeddings,retrieval,...}`, deps, ruff+mypy(strict)+pytest config, structured logging (structlog), FastAPI app factory, `/health`. Commit: 5390736
- [x] T2 (S3,S8) route: gentle-ai-worker — TS workspace: root pnpm workspace, `apps/web` minimal Next.js+React TS (strict), eslint flat config, prettier, tsconfig fixes. Commit: 47ea575
- [x] T3 (S4,S7,S9) route: gentle-ai-worker — SQLite infra: connection factory (pragmas), numbered migrations runner (+ checksum verification), repository base, initial migration (schema_migrations, audit/memory placeholders only as needed), `/diagnostics` with integrity_check. Depends on T1. Commit: 7f517c3
- [x] T4 (S2,S3) route: gentle-ai-worker — OpenAPI export + JSON Schema from Pydantic models, TS types generation hook, GitHub Actions CI (python + ts). Depends on T1,T2,T3. Commit: 96ccfd3

## Log
- L1: "mejor haslo tu, y vamos por el spike de SQLite-Vector y FTS5 en este equipo y si pasa vamos por la fase 0"
- L2: Spike executed in /tmp (removed): PASS — extension loads, FTS5 ok, 384-dim COSINE full_scan matches numpy top-5, update/delete ok.
- L3: Slice boundary: 5 commits, ~3k authored lines (generated contracts/lockfiles inflate); delivery shape (single PR vs chained) left to the user.
