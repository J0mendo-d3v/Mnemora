# MVP hardening, phase 1: stop losing and exposing data
Fix the phase-1 findings of the deep review (`odd/revision-profunda-2026-12-22.md`, section 9, phase 1).
Branch: fix/mvp-hardening-phase1 (from feat/mvp-closure).

## Specs
- S1 (C1): "Guardar `observation.content.strip()` y usar la versión normalizada solo para `content_hash`." Acceptance: "una prueba de ida y vuelta con código, rutas, saltos de línea y Unicode devuelve el mismo texto." Decide whether "MAX" and "max" stay duplicates; for code, a case-sensitive hash is recommended. Existing memories cannot be restored: document them as "texto normalizado, original no disponible".
- S2 (A9): "Dos ingestas con la misma clave y contenido distinto: la segunda devuelve `200, duplicate: true` y su contenido no se guarda." Fix: "comparar el hash de la petición y responder `409` si difiere." (maintenance routes already return 409).
- S3 (A2): "Validar `Host` contra loopback, rechazar `Origin` ajenos en mutaciones y generar un token local por defecto en `mnemora setup`, con permisos `0600`." Evidence: with `Host: evil.example:8000` the API answered 200 listing memories and reading code (`api/app.py:105`). Test client host "testserver" must be configurable, not hardcoded.
- S4 (A3): "`next dev -H 127.0.0.1` y `next start -H 127.0.0.1`, y exigir autenticación propia si se expone." (`apps/web/package.json:7-9`; `security-review.md` F4 claims loopback by default and must be made true or corrected).
- S5 (A11): "verificar la forma de `/health` antes de enviar credenciales" (`integrations/pi-adapter/src/autostart.ts:119`): a foreign service on port 8000 answering 200 to everything must never receive the token or session events. `mnemora doctor` already checks identity.
- S6 (A4): "Un catálogo único de reglas, generado para Python y TypeScript"; apply "antes y después de NFKC, y a todos los campos de texto libre" (`actor`, `session_id`, `harness`, `idempotency_key`, maintenance `reason`); entropy detection only as a warning. Must reject: `DB_PASSWORD=`, `AWS_SECRET_ACCESS_KEY=`, `{"password": "..."}`, `postgres://user:pass@host`, `github_pat_`, `glpat-`, `AIza`, `token=`, `contraseña:`, wide Unicode AWS keys.
- S7 (A6): "derivar el identificador de la raíz de Git más un hash del remoto o de la ruta, guardar un nombre legible aparte y ofrecer una migración explícita." Evidence: `/home/u/clienteA/backend` and `/home/u/clienteB/backend` both give `backend`; `/home/u/日本` and `/home/u/中文` both give `project` (`integrations/pi-adapter/src/config.ts:63`).

## Tasks
- [x] T1 (S1, S2) backend ingestion content preservation + idempotency conflict; Risk: item 1 and 3; route: gentle-ai-worker; wave 1; commit 619f7f2 (full backend suite 1342 passed; MAX/max stay duplicates by decision; independent verify pending)
- [x] T2 (S3, S4) Host/Origin validation, local token, web on loopback; Risk: item 2; route: gentle-ai-worker; wave 1; commit 18f007b (backend 1361 passed); T2b follow-up commit 4ebc69b (adapter and web read <data dir>/api-token; adapter 299, web 70 passed)
- [x] T3 (S5) adapter verifies backend identity before sending credentials; Risk: item 2; route: gentle-ai-worker; wave 1; commit b9fa711 (adapter 284/284; follow-up: docs/pi-adapter.md must mention health identity check; client preflights /health per request, check cost)
- [x] T4 (S6) single secret catalog for Python and TypeScript; Risk: item 2; route: gentle-ai-worker; wave 2; commit 8beb089 (backend 1399 passed, adapter 312 passed; generator --check wired into make check and CI)
- [x] T5 (S7) stable project id in the adapter with explicit migration; Risk: item 3; route: gentle-ai-worker; wave 2; commit 04a9fbd (adapter 293/293; opt-in MNEMORA_PROJECT_ID_ALIASES; follow-up: docs/pi-adapter.md; existing memories under old basename ids are not rewritten)

## Log
- L1 (user, original request): "/home/j0mendo-d3v/Descargas/Mnemora-revision-profunda.md analicemos este documento"
- L2 (user, decisions): scope = "Fase 1 completa (recomendado)"; branch = "Nueva rama desde feat/mvp-closure (recomendado)".
- L3 (orchestrator): Engram migration is blocked until C1 (content corruption) and C3 (no approval path) are fixed.
- L4 (user decision): "aceptamos T4". The secret catalog (T4) is accepted without a further native review. Its two native review lineages escalated (partial redaction and NFKC mismatch, then a quadratic regex introduced by the correction); both defects were fixed afterwards and verified by tests and by the independent verifier (S6 pass). T2 (Host/Origin) was not natively reviewed; the independent verifier passed S3.
