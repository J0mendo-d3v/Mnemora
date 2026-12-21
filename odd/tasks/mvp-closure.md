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
- [ ] T1 (S2,S4,S10) explore: requirement matrix vs spec 17.2 and the plan's fields (ID, requirement, module, state, evidence path:line, gap, corrective action, acceptance test)
- [ ] T2 (S4) decision: graphs scope (needs user confirmation after T1)
- [ ] T3 (S3) semantic channel on the HTTP Context Engine path
- [ ] T4 (S5) memory deletion / authorization / audit verification and fixes
- [ ] T5 (S9) security review (dependency audit, secrets, secure defaults)
- [ ] T6 (S6) real Pi session validation (user-run, evidence recorded)
- [ ] T7 (S7) reproduce benchmarks, record evidence
- [ ] T8 (S8) docs alignment, release notes, tag

## Log
- L1: "si vamos y concluyamos el MVP dejemoslo 100% funcional"
- L2: user agreed to start with the requirement matrix (plan step 1): "si vamos"
