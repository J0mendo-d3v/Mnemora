# MVP closure (Mnemora-Quipu)
Close the current MVP to verifiable 100% of the specified scope, following the user's plan. No new features outside the spec.
Branch: feat/mvp-closure (from main 191dc17). Plan: /home/j0mendo-d3v/Descargas/plan_cierre_mvp_mnemora_quipu.md. Spec: /home/j0mendo-d3v/Descargas/Mnemora_Quipu_Especificacion_Tecnologica_y_MVP_V1.1.md (MVP scope is its section 17.2, out of scope 17.3).

## Specs
- S1: "si vamos y concluyamos el MVP dejemoslo 100% funcional"
- S2 (plan, criterio rector): "No basta con que existan módulos, clases, endpoints o pruebas unitarias. Debe demostrarse que los componentes funcionan conjuntamente y cumplen sus responsabilidades en condiciones reales de operación." and "No se declarará una función terminada únicamente porque exista código."
- S3 (plan, 3.2): "una solicitud real al Context Engine utiliza recuperación semántica cuando está habilitada y configurada. Si el proveedor no está disponible, el sistema responde de acuerdo con el comportamiento de contingencia definido y registra el estado de forma observable." (confirmed gap: backend/src/mnemora/api/dependencies.py:271-273)
- S4 (plan, 3.3): each graph required by the MVP has a functional implementation, persistence, operations and tests; an empty package does not count. (knowledge_graph/ and doc_graph/ are one-line __init__.py; spec 17.2 lists only the Code Graph (D) as a graph in the MVP: scope decision needed and must be written down.)
- S5 (plan, 3.4): "las eliminaciones requieren el consentimiento establecido, la auditoría conserva evidencia suficiente y la documentación describe con precisión qué datos se eliminan y cuáles permanecen sujetos a retención." (spec lines 294, 337, 966, 971)
- S6 (plan, 3.5): a real Pi session completes the specified flows; simulated and real results are recorded separately.
- S7 (plan, 3.6): results distinguish local runs, CI, historical results and reproduced benchmarks; nothing is declared verified without being executed.
- S8 (plan, 3.7/3.8): docs match the code; a stable identifiable version (tag, release notes, evidence) exists; migrations verified from a clean install; secure default service configuration.
- S9 (plan, section 4 criteria): no known critical vulnerability without resolution or formal acceptance (needs an explicit security review activity, missing from the plan's section 3).
- S10 (plan, principios): Gentle Shell keeps execution authority; Curator is the only memory writer; Quipu Core enforces governance; one initial database; do not duplicate capabilities; evidence before claims; controlled scope.

## Tasks
- [x] T1 (S2,S4,S10) requirement matrix: docs/mvp-closure-matrix.md (51 rows)
- [x] T2 (S4) decision (user): Knowledge/Document Graph out of the MVP, documented; remove or label the empty packages in T8
- [x] T3 (S3) semantic channel on the HTTP Context Engine path
- [x] T4a (S5,S10; R-B8,R-B7,R-B6) DONE: migration 0012_memory_reappearance, MemoryWriteCapability, maintenance routes promote/mark-uncertain/deprecate with audit; native review approved (review-381e056bc4a1d5fd); follow-up fixes committed (blank reason, scoped FK check); fix reappearance after DELETED (new memory, new lineage), add a technical authorizer so only the Curator path can write memory plus a negative test; expose controlled maintenance operations through the API
- [x] T4b (S5; R-X3,R-X4) consent/approval record for destructive operations, audited delete, physical purge of content, versions, sources, evidence, embeddings, FTS and cache; retention and backup policy documented; migration 0012; Risk item 1 (irreversible data): native review required
- [x] T5 (S9) security review (dependency audit, secrets, secure defaults) DONE: docs/security-review.md; Python 63 locked pins and JS 333 deps audited (0 vulnerabilities), tracked-file secrets scan clean (synthetic fixtures only); fixed DB/WAL/SHM owner-only permissions (0600, data dir 0700), refused non-loopback bind without token in mnemora.serve, added 1 MiB mutation body limit (256 KiB capture kept); addressed T4b T5 advisories (consent gate test rewritten, orphan test asserts PK identity + version 13, 0013 CHECK requires approval for delete idempotency rows, approver-actor/single-token model documented)
- [ ] T6 (S6) real Pi session validation (user-run, evidence recorded)
- [ ] T7 (S7) re-run benchmarks, evaluation, real-model tests (-m model), e2e suites and migration suites on the release candidate; record environment, commands and results (decision: re-run, do not accept historical reports)
- [ ] T8 (S8) docs alignment, release notes, tag

## Resume here (state at 2026-12-21 end of day)
- Branch feat/mvp-closure; T1, T2, T3, T4a done and committed. Next: T4b (consent record for destructive ops, DELETE route, physical purge of content/versions/sources/evidence/embeddings/FTS/cache, retention and backup policy docs, migration 0013, Risk item 1, native review required). Then T5 security review, T7 re-run benchmarks/evaluation/e2e/model tests, T8 docs/release notes/tag. T6 (real Pi session) is user-run: `uv tool install ...`, `mnemora setup pi`, open Pi, follow docs/pi-adapter.md manual checklist; record result separately from simulated tests.
- Deferred to T4b: maintenance routes are not retry-safe (R4-maintenance-retry-409: a lost 200 followed by a retry returns 409); design idempotency keys for maintenance and delete routes together, like ingest replay.
- Open advisory (review-406b81b60321ec00, R3-fk-diff-rowid-identity): the migration runner's new-violation diff compares rowids, so a PRE-EXISTING orphan inside a rebuilt table (memory_items or its children) could look new if the rebuild renumbers rowids; strictly more lenient than the old global abort and untested for rebuilt tables. Revisit when migration 0013 (T4b) touches the same tables: compare by (table, parent, fk index) or by primary key instead of rowid, and add a test with a pre-existing orphan inside a rebuilt table.
- T4b native review (risk item 1, reviewed as two slices because the whole candidate exceeded the native context budget): slice 1 migration review-5789c7f5c44484b0 approved, slice 2 purge/consent review-cb3a2fbd448458db approved. Slice 3 (API, contracts, docs, API tests) is not natively reviewed; it is covered by the API tests and verified by the full backend suite. Open advisories for T5: R3-001 the DB schema does not enforce that a 'delete' idempotency row has an approval (app-enforced only); R1-001 delete audit records the approver as actor, with no separate executor identity (single-token auth today); R3-compat-test-weak test_delete_actor_only_compat_path_is_rejected only proves a TypeError; R3-002 orphan test asserts rowid inequality.
- Open advisories from reviews (non-blocking): ingest resolves the provider before the Curator transaction even for idempotent replays when indexing is enabled (documented tradeoff); `engines.node` range parsing in tools/install.sh; test skipped as root in test_cli.
- Lessons: pytest addopts already has -q (do not add another); review base refs must be full SHAs; native correction budget counts test lines; contracts regenerate with `make contracts`.

## Decisions
- D1 (user, 2026-12-21): Knowledge Graph and Document Graph are out of the MVP (spec 17.2-D lists only the Code Graph; 10.3 defers document extractors). Documented, not built.
- D2 (user): deletion is logical DELETED plus physical purge with consent and audit; fix the reappearance bug (spec 7.6).
- D3 (user): benchmarks and evaluation are re-run on the final candidate; the 2026-12-18/20 reports stay as historical.
- D4: work order T3, T4a, T4b, T5, T7, T8; T6 (real Pi session) is run by the user in parallel and recorded separately from simulated results.

## Log
- L1: "si vamos y concluyamos el MVP dejemoslo 100% funcional"
- L2: user agreed to start with the requirement matrix (plan step 1): "si vamos"
- L3: user decisions: graphs "Fuera del MVP, documentado"; deletion "Lógica + purga física con consentimiento"; evidence "Reejecutar en la versión final".
- L4: T5 security review completed 2026-12-22 (docs/security-review.md). Audits: Python locked export (63 pins) no known vulnerabilities; pnpm audit 333 deps 0 vulnerabilities; secrets scan only synthetic test fixtures. Fixed: DB/-wal/-shm 0600 and new data dir 0700; mnemora.serve refuses non-loopback bind without MNEMORA_API_TOKEN before binding/DB; mutation body limits 1 MiB default (capture 256 KiB); migration 0013 branch-only CHECK requires approval_id for delete idempotency rows (old branch dev DBs with previous 0013 checksum must be recreated). Advisories closed: R3-001, R1-001 (documented), R3-compat-test-weak, R3-002. Verification: `cd backend && uv run pytest` 1334 passed/10 skipped; ruff check, ruff format --check, mypy clean; touched docs pass prettier (workspace `pnpm format:check` still reports pre-existing untouched docs/embeddings.md drift); no JS touched.
