
== es-p05 [sobra] w-014
Q: por qué buscar sin tildes encuentra igualmente las notas escritas con tilde
Cómo se tratan guiones y barras en la búsqueda de texto
CONTENIDO: unicode61 separa por guiones, barras y guiones bajos: 'topic-key' y 'topic_key' producen los tokens 'topic' y 'key'. Los tokens se citan siempre para que la sintaxis de FTS no se rompa.

== es-p05 [falta] d-d18
Q: por qué buscar sin tildes encuentra igualmente las notas escritas con tilde
Decisión D-E2-5 registrada en odd/tasks/e2-find.md: El tokenizador se decide por pruebas (T41, T42): `unicode61` con `remove_diacritics 2` como base; la separación de identificadores se evalúa y se…
CONTENIDO: El tokenizador se decide por pruebas (T41, T42): `unicode61` con `remove_diacritics 2` como base; la separación de identificadores se evalúa y se registra el resultado aquí.

== es-p11 [sobra] w-117
Q: cómo se combinan dos listas ordenadas de resultados sin usar sus puntuaciones
La fusión RRF con la línea base de conjunción no ayudaba a las paráfrasis
CONTENIDO: En la ronda 1 la línea base FTS5 devolvía cero filas en paráfrasis, así que RRF con ella solo dejaba pasar el ranking del modelo. Con una línea base OR justa la fusión sí puede aportar coincidencias léxicas en identificadores.

== es-p11 [falta] w-116
Q: cómo se combinan dos listas ordenadas de resultados sin usar sus puntuaciones
Alternativa descartada: fusionar por puntuación normalizada
CONTENIDO: Se propuso normalizar los cosenos y combinar puntuaciones con bm25 en una media ponderada. Se descartó porque bm25 no tiene rango acotado ni comparable entre consultas; la fusión por rango recíproco solo usa posiciones.

== es-p12 [sobra] d-c-kind
Q: reconocer un directorio que se movió de sitio dentro del mismo proyecto
Go doc comment of func Kind in internal/app/project.go: Kind reports how the folder is identified: by its Git common directory when it belongs to a repository, by its absolute path otherwise (§8).
CONTENIDO: Kind reports how the folder is identified: by its Git common directory when it belongs to a repository, by its absolute path otherwise (§8). Defined in internal/app/project.go as func Kind.

== es-p12 [falta] d-s-121
Q: reconocer un directorio que se movió de sitio dentro del mismo proyecto
Fila de la tabla de 8. Identidad de proyecto (C8) en docs/especificacion-nucleo.md: Proyecto movido
CONTENIDO: Proyecto movido — Tras confirmación del usuario se añade una ubicación al mismo proyecto; la carpeta antigua sigue resolviendo a él (sección «8. Identidad de proyecto (C8)» de docs/especificacion-nucleo.md)

== es-p12 [falta] d-t27b
Q: reconocer un directorio que se movió de sitio dentro del mismo proyecto
Regla de prueba T27b de la especificación: Proyecto movido
CONTENIDO: La prueba T27b (C8) cubre: Proyecto movido Su resultado observable es: Tras confirmar el usuario, la ruta nueva resuelve al mismo `project_id` y la ruta antigua también

== en-p08 [sobra] w-052
Q: what makes a memory preliminary and which fields are expected
Allowed values of confidence and what happens when it is missing
CONTENIDO: confidence is low, medium or high; any other value is invalid_input on confidence. It is not an expected field of save: if absent the memory is not preliminary. missing_fields and empty_fields list what was expected and left out.

== en-p08 [falta] w-141
Q: what makes a memory preliminary and which fields are expected
Qué devuelve EvaluateCompleteness y qué campos espera
CONTENIDO: EvaluateCompleteness devuelve missing_fields y empty_fields sobre los campos esperados memory_type, retrieval_cue, epistemic_status y relevance, usando el conjunto completo de entidades de la versión. confidence no es campo esperado.

== en-p08 [falta] d-c-evaluatecompleteness
Q: what makes a memory preliminary and which fields are expected
Go doc comment of func EvaluateCompleteness in internal/domain/completeness.go: EvaluateCompleteness checks one version against the expected fields of §15: memory_type, retrieval_cue, epistemic_status and relevance.
CONTENIDO: EvaluateCompleteness checks one version against the expected fields of §15: memory_type, retrieval_cue, epistemic_status and relevance. Confidence is not expected. Entities and evidence may be empty; they are reported, not required. Whitespace-only values count as absent. Defined in internal/domain/completeness.go as func EvaluateCompleteness.

== en-p10 [sobra] w-022
Q: stitching a new copy of a repository to the existing workspace only after a human agrees
Matching a moved directory to its earlier project
CONTENIDO: A directory moved on disk is detected because its git common dir still points at the same place. Mnemora matches the location by ProjectLocationByCommonDir and keeps the memories of the project, even though the path changed.

== en-p10 [sobra] w-024
Q: stitching a new copy of a repository to the existing workspace only after a human agrees
Why projects no longer stores path or git_common_dir columns
CONTENIDO: After D9 a project is keyed by id only; each folder lives in project_locations with kind path or git. RelinkProject was dropped because adding a location replaces relinking.

== en-p10 [falta] w-204
Q: stitching a new copy of a repository to the existing workspace only after a human agrees
Un clon con el mismo remoto no se vincula hasta que alguien confirma
CONTENIDO: status con path devuelve possible_match con el candidato y el match_token. Hasta la confirmación por TrustedClientPort, las memorias del proyecto candidato no se mezclan con el clon nuevo.

== en-p10 [falta] d-t26
Q: stitching a new copy of a repository to the existing workspace only after a human agrees
Regla de prueba T26 de la especificación: Ruta de un clon de un proyecto conocido
CONTENIDO: La prueba T26 (C8) cubre: Ruta de un clon de un proyecto conocido Su resultado observable es: `status` devuelve `possible_match`; no se une sin confirmar; confirmar como agente da `forbidden`; al confirmar el usuario se AÑADE una ubicación al mismo `project_id` y la carpeta original sigue resolviendo a él

== en-p10 [falta] d-s-119
Q: stitching a new copy of a repository to the existing workspace only after a human agrees
Fila de la tabla de 8. Identidad de proyecto (C8) en docs/especificacion-nucleo.md: Clon
CONTENIDO: Clon — Un clon se ofrece como posible coincidencia; el usuario confirma y nunca se une automáticamente (sección «8. Identidad de proyecto (C8)» de docs/especificacion-nucleo.md)

== en-p14 [sobra] w-066
Q: what happens to the database file when the process dies mid-write
Why every write runs inside one transaction
CONTENIDO: Each write operation occupies one atomic transaction: all rows or none. A rejected write leaves the store unchanged, which tests assert by reading back the memory count and version after invalid_input, version_conflict or secret_rejected.

== en-p14 [falta] d-f-130
Q: what happens to the database file when the process dies mid-write
Prueba Go TestDurabilityAfterAbruptProcessKill en internal/adapter/sqlite/schema_test.go: acknowledged present, and no partial transaction.
CONTENIDO: La prueba TestDurabilityAfterAbruptProcessKill vive en internal/adapter/sqlite/schema_test.go. acknowledged present, and no partial transaction.

== en-p16 [sobra] w-090
Q: a deletion closes every open case of the memory keeping only minimal facts
Diferencia entre caso de criterio y caso mecánico
CONTENIDO: Los casos de criterio (contradiction, approval, succession) nunca se cierran solos salvo dos excepciones registradas; los mecánicos (duplicate, broken_reference, entity_missing, incomplete_memory) se cierran solos con resolution cause_gone y actor_kind mnemora.

== en-p16 [falta] w-152
Q: a deletion closes every open case of the memory keeping only minimal facts
Qué hace DeleteMemory en una sola transacción
CONTENIDO: DeleteMemory elimina la memoria, sus versiones, evidencias, relaciones, estado de código, confirmaciones que la referencian, filas del índice de texto, claves de idempotencia de otras operaciones que la referencian, propuestas y cambios propuestos; cierra todos sus casos con memory_deleted y escribe deletion_marks.

== en-p16 [falta] d-t146b
Q: a deletion closes every open case of the memory keeping only minimal facts
Regla de prueba T146b de la especificación: Cierre de un caso por borrado de la memoria
CONTENIDO: La prueba T146b (C13) cubre: Cierre de un caso por borrado de la memoria Su resultado observable es: El caso se cierra con `memory_deleted` y queda registro

== en-p16 [falta] d-f-049
Q: a deletion closes every open case of the memory keeping only minimal facts
Prueba Go TestCaseClosedByDeletionKeepsOnlyEssentialData en internal/adapter/sqlite/cases_test.go: TestCaseClosedByDeletionKeepsOnlyEssentialData
CONTENIDO: La prueba TestCaseClosedByDeletionKeepsOnlyEssentialData vive en internal/adapter/sqlite/cases_test.go. Comprueba el comportamiento nombrado por la prueba.

== id-13 [sobra] w-085
Q: project location by common dir
Cómo saber si una carpeta es un worktree o un clon distinto
CONTENIDO: CommonDir apunta al directorio común de Git; dos carpetas con el mismo CommonDir son el mismo repositorio (worktrees o carpeta movida). Un clon nuevo tiene otro CommonDir y se empareja por remote_hint como possible_match.

== id-13 [falta] d-f-111
Q: project location by common dir
Prueba Go TestProjectLocationByCommonDirMostRecent en internal/adapter/sqlite/projects_test.go: directory, with a deterministic tie-break on insertion order.
CONTENIDO: La prueba TestProjectLocationByCommonDirMostRecent vive en internal/adapter/sqlite/projects_test.go. directory, with a deterministic tie-break on insertion order.

== id-15 [sobra] w-155
Q: resolve pending case
Qué devuelve pending y qué campos lleva cada caso
CONTENIDO: pending lista los casos abiertos con case_id, kind, cause_code, memory_id, second_memory_id, reason, proposed_fields, missing_fields, proposed_for_memory_id, proposed_for_version, la propuesta y la fecha. Acepta project_id y kind opcionales.

== id-15 [falta] d-s-146
Q: resolve pending case
Fila de la tabla de 15. Contrato de operaciones (C15) en docs/especificacion-nucleo.md: `resolve`
CONTENIDO: `resolve` — `person` (también `succession`); `agent` solo `contradiction` entre memorias no confirmadas — `case_id`*, `resolution`*, `resolution_reason`*, `idempotency_key`*; `expected_version`* si es `approval`; `resolution` en {`approved`,`rejected`,`dissolved`,`replaced`,`corrected`} — Caso cerrado con `resolution_reason`, quién lo resolvió y fecha; cambios aplicados. En `succession`, `approved` restaura la anterior con versión nueva desde ahora; `rejected` la deja `superseded` — `invalid_input`, `version_conflict`, `not_found`, `forbidden`, `idempotency_conflict` (sección «15. Contrato de operaciones (C15)» de docs/especificacion-nucleo.md)

== mix-02 [sobra] d-c-textquery
Q: cuando buildFTSExpression recibe una consulta con comillas qué genera exactamente
Go doc comment of type TextQuery in internal/port/ports.go: TextQuery is a full-text lookup over the already secret-filtered text of every memory version (§12).
CONTENIDO: TextQuery is a full-text lookup over the already secret-filtered text of every memory version (§12). Text is the raw user query; the store turns it into a safe full-text expression. ScopeFilter defaults to both when empty; StatusFilter is applied when non-empty; TopicKey is optional and normalised by the store; At is the instant validity is computed at; Limit zero means no limit and a negative limit is invalid input. IncludeProposals admits the proposals with pending_approval or rejected state that a search excludes by default. Defined in internal/port/ports.go as type TextQuery.

== mix-02 [falta] w-017
Q: cuando buildFTSExpression recibe una consulta con comillas qué genera exactamente
What happens when a query contains quotes or FTS operators
CONTENIDO: A raw query with quotes, asterisks or NEAR never reaches the MATCH expression: every token is wrapped in double quotes, so FTS5 treats the whole input as plain tokens. A query with no tokens returns an empty result.

== mix-03 [sobra] w-136
Q: por qué ExactDuplicate excluye el propio memory_id al actualizar
ExactDuplicate did not validate MemoryType before E2T3
CONTENIDO: Finding (a) of the E2T1 review: ExactDuplicate did not validate MemoryType, so an unknown type could be queried. Folded into E2T3 with a validation returning invalid_input on memory_type.

== mix-03 [falta] d-c-duplicatequery
Q: por qué ExactDuplicate excluye el propio memory_id al actualizar
Go doc comment of type DuplicateQuery in internal/port/ports.go: DuplicateQuery is the exact-duplicate lookup of §11: the same normalised content, memory_type, scope and scope_component, only within the same…
CONTENIDO: DuplicateQuery is the exact-duplicate lookup of §11: the same normalised content, memory_type, scope and scope_component, only within the same project or between global memories both, and only among memories valid at At. ProjectID is required for a project-scoped lookup and empty for a global one. Content is the already secret-filtered content; the store normalises it. ExcludeMemoryID, when set, keeps that memory out of the answer: an update asks for duplicates of its own new version and the memory being updated keeps its current version valid until the write lands, so it m

== mix-03 [falta] w-161
Q: por qué ExactDuplicate excluye el propio memory_id al actualizar
update could report a memory as a duplicate of itself
CONTENIDO: R3-update-self-duplicate: ExactDuplicate was called without excluding the memory being updated, so a second version with the same content matched its own current version. Fixed in a088359 by passing ExcludeMemoryID.

== mix-06 [sobra] w-009
Q: cómo se responde a confirm_project_link si la ruta lleva un secreto
Cómo comprobar a mano que una ruta con secreto se rechaza
CONTENIDO: Pasa una ruta con un valor que parezca credencial a save o status: la respuesta debe traer invalid_input sobre path, secret_markers con la clase detectada y ningún texto con el valor. La base queda sin filas nuevas.

== mix-06 [falta] d-d13
Q: cómo se responde a confirm_project_link si la ruta lleva un secreto
Decision D13 recorded in odd/tasks/core-save-and-trace.md: A path is identity, so it is never stored or compared masked.
CONTENIDO: A path is identity, so it is never stored or compared masked. If the filter finds a secret in the resolved path, the Git common directory, the normalised remote hint or the worktree path, `save` with that path, `status` with it and `confirm_project_link` refuse with `invalid_input` on `path` and the markers in `secret_markers` of the data, never the value; nothing is written. Masking a path would resolve two unrelated folders with different secrets to the same project.

== mix-10 [sobra] d-s-049
Q: por qué topic_key no se guarda en deletion_marks
Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `deletion_marks`
CONTENIDO: `deletion_marks` — `memory_id`, `memory_type`, `scope`, `project_id`, `origin_project_id`, `created_at`, `created_by_actor_kind`, `created_by_person_id`, `created_by_agent_id`, `created_by_device_id`, `last_status`, `provenance_level`, `authority`, `version_count`, `valid_from`, `valid_until`, `replaced_memory_ids`, `replacing_memory_ids`, `deleted_at`, `deleted_by_person_id`, `deleted_by_device_id`, `reason` opcional — **Registro permanente de borrado.** Sin contenido, pista de recuperación, texto de evidencia, nombres de entidades ni huellas: el borrado definitivo debe hacerlos irrecuperables (§14). El `reason` opcional pasa el filtro de secretos y no debe repetir el contenido. Una s

== mix-10 [falta] w-058
Q: por qué topic_key no se guarda en deletion_marks
Qué guarda el registro de borrado y qué no guarda nunca
CONTENIDO: deletion_marks conserva memory_id, tipo, ámbito, proyecto, fechas, autoridad, versión y motivo opcional. Nunca guarda contenido, retrieval_cue, evidencia, entidades, topic_key ni huellas: el borrado definitivo debe hacerlos irrecuperables.

== mix-14 [sobra] w-116
Q: qué constante usa rrf_k en la fusión por rango recíproco
Alternativa descartada: fusionar por puntuación normalizada
CONTENIDO: Se propuso normalizar los cosenos y combinar puntuaciones con bm25 en una media ponderada. Se descartó porque bm25 no tiene rango acotado ni comparable entre consultas; la fusión por rango recíproco solo usa posiciones.

== mix-14 [sobra] w-117
Q: qué constante usa rrf_k en la fusión por rango recíproco
La fusión RRF con la línea base de conjunción no ayudaba a las paráfrasis
CONTENIDO: En la ronda 1 la línea base FTS5 devolvía cero filas en paráfrasis, así que RRF con ella solo dejaba pasar el ranking del modelo. Con una línea base OR justa la fusión sí puede aportar coincidencias léxicas en identificadores.
