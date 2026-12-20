# Phase 1 — Memory Foundation (Mnemora / Quipu)
Spec source: /home/j0mendo-d3v/Descargas/Mnemora_Quipu_Especificacion_Tecnologica_y_MVP_V1.1.md (sections 6, 7, 17.2-B, 17.4 Fase 1, 18.2, 19.1, 24.5, 24.7, 26).
Branch: feat/phase-1-memory-foundation (chained on feat/phase-0-foundation). Existing hooks: migrations `0001_initial.sql` says "Phase 1 adds the `memory_*` schema"; architecture tests forbid `sqlite3`/`fastapi` imports outside `infra/sqlite` and `api`.

## Specs
- S1 (scope, 17.4): "modelo de memoria;" "fuentes y lineage;" "Ingestion Gateway;" "deduplicación determinista;" "FTS5;" "recuperación de memorias y estados."
- S2 (states, 7.2): `CANDIDATE`, `ACTIVE`, `UNCERTAIN`, `DEPRECATED`, `DELETED` ("estado terminal y no recuperable"). "La confianza (`LOW`, `MEDIUM`, `HIGH`, `VERIFIED`) y la validez temporal son dimensiones separadas del estado." Types: `PROJECT_MEMORY`, `PERSONAL_GLOBAL_KNOWLEDGE`, `USER_MEMORY`.
- S3 (authority, 7.3): "Curator es el único agente autorizado para modificar contenido y estados de memoria. Quipu Core impone técnicamente esa política." Permanent deletion requires explicit user consent.
- S4 (lineage, 7.5): tables `memory_items`, `memory_versions`, `memory_sources`, `memory_evidence`, `memory_events` (append-only). Ingestion: "Ingestion Gateway registra fuente, actor, tiempo y proyecto." "Motor determinista realiza validación, normalización, hashing y deduplicación segura." "Curator aplica la decisión al almacén de memoria y registra el evento."
- S5 (events, 24.5): "Cada registro debe identificar proyecto, sesión, harness, actor, timestamp, evento, evidencia/artifact references y nivel de confianza."
- S6 (idempotency, 24.7): "El commit deberá ser transaccional/idempotente: una reejecución no debe duplicar versiones, eventos ni memorias."
- S7 (API, 18.2): `POST /v1/memory/ingest`, `GET /v1/memory/search`, `GET /v1/memory/{memory_id}`; "Los endpoints deben validar proyecto, tenant, permiso y presupuesto."
- S8 (quality, 19.1): "migraciones desde base vacía y base previa;" "no cargar secretos en embeddings ni FTS;" tests via public interface; Phase 0 rules still apply (strict typing, structured logs, `memory_*` prefixes, `tenant_id`/`project_id` reserved).

## Design decisions (owned by the orchestrator; spec leaves them open)
- D1 IDs: uuid4 string primary keys. `tenant_id` and `project_id` NOT NULL; defaults `tenant_id='default'`; `PERSONAL_GLOBAL_KNOWLEDGE`/`USER_MEMORY` use `project_id='*'`.
- D2 Minimal lineage = the five tables in S4. Defer `memory_relations`, `memory_processing_runs`, `memory_access_log`, `memory_approvals`, `MemoryChangeIntent` queue and permanent-delete consent flow (DELETED is a state transition only; physical purge out of scope).
- D3 Dedup: exact only. `content_hash = sha256(NFKC + casefold + collapsed whitespace of content)`; unique per (tenant_id, project_id, memory_type). Duplicate ingest returns the existing memory id, adds a source/evidence row only if new, never a new version/memory.
- D4 Idempotency: ingest takes `idempotency_key`; same key replays the original result with no new rows/events.
- D5 Authority: only `curator` service owns the write repository; `ingestion` validates/normalizes/hashes then calls a Curator port. Ingest creates `CANDIDATE`; Curator operations: promote (ACTIVE), mark UNCERTAIN, deprecate, delete (terminal; removed from FTS). Illegal transitions raise a typed domain error.
- D6 FTS5: `memory_fts` over the current version content, tokenizer `unicode61 remove_diacritics 2`, synced inside the same transaction as the Curator write. Secrets-looking content is rejected at ingest (S8).
- D7 Search: BM25 ranked, filters `tenant_id`, `project_id`, `states` (default `ACTIVE`), `limit`(≤50)/`offset`; `DELETED` never returned; `GET /v1/memory/{id}` returns DELETED as 404.

## Tasks
- [x] T1 (S1,S2,S4,S8) route: gentle-ai-worker — memory domain model (`memory/`: enums, entities, errors, ports), migration `0002_memory.sql` (items, versions, sources, evidence, append-only events via triggers), SQLite repositories in `infra/sqlite`. Tests incl. migration from empty and from 0001 base. Commit: ade0a55
- [x] T2 (S3,S4,S5,S6) route: gentle-ai-worker — Ingestion Gateway + Curator service + deterministic dedup + idempotency (D3-D5). Depends T1. Commit: 6148fda
- [x] T3 (S1,S7,S8) route: gentle-ai-worker — FTS5 migration `0003`, index sync in Curator transaction, retrieval service (D6-D7). Depends T2. Commit: 585aa64
- [x] T4 (S7,S8) route: gentle-ai-worker — API endpoints, OpenAPI/JSON Schema regeneration, TS types, README/docs. Depends T3. Commit: 45a8f17

## Log
- L1: "ya instalamos gh continuemos" (follows "si hacemos push y abrir PR de la fase y seguismo fase 1")
- L2: Explorer found no concrete SQL, dedup, FTS or search contract in the spec; decisions D1-D7 above fill those gaps and can be changed on request.
- L3: Slice boundary: Phase 1 is ~7k authored lines in 4 work units (T1-T4); delivery as PR against feat/phase-0-foundation.
