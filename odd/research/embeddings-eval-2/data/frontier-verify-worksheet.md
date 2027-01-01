
== es-p01 [falta] w-114
Q: por qué la búsqueda se queda vacía si la frase trae una palabra que no aparece en ninguna nota
Why FTS5 naturally returns empty on an absent topic
CONTENIDO: The conjunction query requires every token to appear in a memory, so an unrelated question with foreign vocabulary matches nothing. That lexical gate is not shared by dense retrieval, which always produces a nearest neighbour.

== es-p03 [falta] w-001
Q: valor que tiene ahora el tiempo de espera de bloqueo de SQLite
Por qué la búsqueda devuelve SQLITE_BUSY si hay otra escritura abierta
CONTENIDO: El adaptador SQLite abre la base en modo WAL y fija busy_timeout a 1000 ms. Si una escritura mantiene el lock más que el timeout, la búsqueda por texto falla con SQLITE_BUSY. Decisión: un solo proceso dueño de la base y transacciones cortas; nunca subir el timeout para tapar el error.

== es-p03 [falta] w-003
Q: valor que tiene ahora el tiempo de espera de bloqueo de SQLite
How the adapter avoids concurrent write contention
CONTENIDO: SQLite WAL keeps readers from blocking writers, but two writers still serialize. The adapter keeps busy_timeout at 1000 ms and expects a single owning process; transacciones cortas keep the lock window under the timeout. An earlier experiment with a 5 s timeout was reverted.

== es-p04 [falta] w-008
Q: una carpeta de trabajo cuyo nombre incluye una clave: qué hace Mnemora con ella
Test with a fake key inside the folder path is refused
CONTENIDO: internal/app/t5_d13_test.go builds a path containing a fake credential at run time; save refuses it with invalid_input on path, and the error carries secret_markers but never the value. T16 and T67 were corrected to say refuse, not mask.

== es-p04 [falta] d-d35
Q: una carpeta de trabajo cuyo nombre incluye una clave: qué hace Mnemora con ella
Decisión D-E3-11 registrada en odd/tasks/e3-authority.md: Una ruta con un secreto se rechaza con `invalid_input` sobre `path` y nunca se guarda tapada (D13 de E1), porque la ruta es identidad.
CONTENIDO: Una ruta con un secreto se rechaza con `invalid_input` sobre `path` y nunca se guarda tapada (D13 de E1), porque la ruta es identidad. El usuario eligió esta opción el 2026-12-30. Las filas T16 y T67 de `docs/especificacion-nucleo.md` y cualquier texto de §7 y §8 que diga «marcar» para una ruta se corrigen en un escritor de solo documentación cuando quede un hueco (máximo dos escritores, D-E3-10); después T16 y T67 quedan cubiertas por `internal/app/t5_d13_test.go`.

== es-p04 [falta] d-s-124
Q: una carpeta de trabajo cuyo nombre incluye una clave: qué hace Mnemora con ella
Fila de la tabla de 8. Identidad de proyecto (C8) en docs/especificacion-nucleo.md: Ruta con secreto *(propuesta)*
CONTENIDO: Ruta con secreto *(propuesta)* — La ruta identifica la ubicación, así que nunca se guarda ni se compara enmascarada: si el filtro de secretos encuentra un secreto en la ruta resuelta, en el common dir de Git, en el remoto normalizado o en la ruta del worktree, `save` con esa ruta, `status` con ella y `confirm_project_link` la rechazan con `invalid_input` en `path` y los marcadores en `secret_markers` de los datos, nunca el valor, y no escriben nada. Enmascararla mezclaría proyectos distintos bajo la misma ruta marcada. (sección «8. Identidad de proyecto (C8)» de docs/especificacion-nucleo.md)

== es-p04 [falta] d-t16
Q: una carpeta de trabajo cuyo nombre incluye una clave: qué hace Mnemora con ella
Regla de prueba T16 de la especificación: Secreto en ruta de proyecto
CONTENIDO: La prueba T16 (C7) cubre: Secreto en ruta de proyecto Su resultado observable es: `save` con esa ruta, `status` con ella y `confirm_project_link` se rechazan con `invalid_input` en `path` y los marcadores en `secret_markers` de los datos, nunca el valor; nada escrito

== es-p05 [sobra] w-014; falta: d-d18
Q: por qué buscar sin tildes encuentra igualmente las notas escritas con tilde
   (id NO EXISTE)

== es-p06 [falta] w-153
Q: qué queda registrado después de un borrado definitivo y qué desaparece para siempre
What deletion_marks never stores
CONTENIDO: deletion_marks stores ids, dates, memory_type, scope, project ids, actor ids, last_status, provenance_level, authority, version_count, replaced and replacing ids, deleted_at and an optional reason. It never stores content, retrieval_cue, evidence text, entity names, topic_key or fingerprints.

== es-p06 [falta] w-152
Q: qué queda registrado después de un borrado definitivo y qué desaparece para siempre
Qué hace DeleteMemory en una sola transacción
CONTENIDO: DeleteMemory elimina la memoria, sus versiones, evidencias, relaciones, estado de código, confirmaciones que la referencian, filas del índice de texto, claves de idempotencia de otras operaciones que la referencian, propuestas y cambios propuestos; cierra todos sus casos con memory_deleted y escribe deletion_marks.

== es-p07 [falta] w-139
Q: quién calcula el nivel de confianza de una nota y si un asistente puede declarárselo solo
Qué hace EffectiveAuthority en el dominio
CONTENIDO: EffectiveAuthority calcula la autoridad de una versión a partir de provenance_level, si es una decisión confirmada y el ámbito; nunca lee un campo authority de la entrada. Se prueba en version_test.go con un agente que intenta declarar autoridad alta.

== es-p07 [falta] w-027
Q: quién calcula el nivel de confianza de una nota y si un asistente puede declarárselo solo
Rejected proposal to pass authority as a save field
CONTENIDO: A draft allowed callers to send authority on save. It was rejected: authority is derived in internal/domain from provenance and confirmation, and passing it is invalid_input. Tests cover that an agent claiming high authority still gets the computed value.

== es-p08 [falta] d-t19
Q: una nota que dice ser un hecho comprobado pero no trae prueba: qué se guarda realmente
Regla de prueba T19 de la especificación: `verified_fact` sin ninguna evidencia
CONTENIDO: La prueba T19 (§9.2 (confirmada), C6) cubre: `verified_fact` sin ninguna evidencia Su resultado observable es: Guardada `inference`; respuesta con `epistemic_status_lowered`

== es-p08 [falta] d-c-lowerepistemicstatus
Q: una nota que dice ser un hecho comprobado pero no trae prueba: qué se guarda realmente
Go doc comment of func LowerEpistemicStatus in internal/domain/epistemic.go: LowerEpistemicStatus applies §6: verified_fact needs verifiable evidence for that exact version.
CONTENIDO: LowerEpistemicStatus applies §6: verified_fact needs verifiable evidence for that exact version. Without it, the stored status is lowered to observation when some evidence exists and to inference when none does, and the second result declares the lowering. Any other requested status is returned as-is. Defined in internal/domain/epistemic.go as func LowerEpistemicStatus.

== es-p08 [falta] d-f-276
Q: una nota que dice ser un hecho comprobado pero no trae prueba: qué se guarda realmente
Prueba Go TestT5SaveVerifiedFactIsLoweredInE1 en internal/app/t5_save_test.go: is stored as inference and the answer declares the lowering.
CONTENIDO: La prueba TestT5SaveVerifiedFactIsLoweredInE1 vive en internal/app/t5_save_test.go. is stored as inference and the answer declares the lowering.

== es-p11 [sobra] w-117; falta: w-116
Q: cómo se combinan dos listas ordenadas de resultados sin usar sus puntuaciones
   (id NO EXISTE)

== es-p12 [sobra] d-c-kind; falta: d-s-121
Q: reconocer un directorio que se movió de sitio dentro del mismo proyecto
   (id NO EXISTE)

== es-p12 [sobra] d-t27b
Q: reconocer un directorio que se movió de sitio dentro del mismo proyecto
Regla de prueba T27b de la especificación: Proyecto movido
CONTENIDO: La prueba T27b (C8) cubre: Proyecto movido Su resultado observable es: Tras confirmar el usuario, la ruta nueva resuelve al mismo `project_id` y la ruta antigua también

== es-p13 [falta] d-d11
Q: qué se hace con el valor que va después de la palabra token cuando no está claro si es secreto
Decision D11 recorded in odd/tasks/core-save-and-trace.md: Hide on doubt (user decision 2026-12-29): after a credential label with an assignment the value is hidden whole unless it is in a short closed list…
CONTENIDO: Hide on doubt (user decision 2026-12-29): after a credential label with an assignment the value is hidden whole unless it is in a short closed list of innocent shapes; an innocent word may be hidden and the rest of the memory is kept. The certainty heuristics that decided whether a value looks like a secret are removed.

== es-p14 [falta] d-d12
Q: al corregir una nota, qué pasa con las entidades que tenía en la versión anterior
Decision D12 recorded in odd/tasks/core-save-and-trace.md: The entities of a memory are the complete set of EACH version: `memory_entities` is `memory_id`, `version_number`, `entity_id`.
CONTENIDO: The entities of a memory are the complete set of EACH version: `memory_entities` is `memory_id`, `version_number`, `entity_id`. Inserting a new version inserts its whole entity set, linking only the entities that stay; the earlier versions keep their own sets untouched. `EntityRepository.LinkEntity` and `EntitiesOfVersion` take the version number, and `EvaluateCompleteness` sees the version's complete set.

== es-p15 [falta] d-c-neutralize
Q: cómo evitar que el texto de una nota ejecute comandos raros al mostrarse en pantalla
Go doc comment of func Neutralize in internal/adapter/terminal/terminal.go: Neutralize returns text that is safe to display as data: no control character of the stored text can reach the terminal raw, so a stored memory…
CONTENIDO: Neutralize returns text that is safe to display as data: no control character of the stored text can reach the terminal raw, so a stored memory cannot move the cursor, clear the screen, set the title, reorder what is shown or write extra prompt lines. Every unsafe unit becomes a visible escape, and a backslash of the input is escaped so a literal text that looks like an escape representation is distinguishable from a neutralised character (§16): - A backslash is shown as \\, so the literal text `\x1b` renders as `\\x1b` while a stored ESC renders as `\x1b`. - An invalid UTF-8 byte is shown as `\xNN` with two lowercase hex digits. - The common line and tab cont

== es-p15 [falta] d-t81
Q: cómo evitar que el texto de una nota ejecute comandos raros al mostrarse en pantalla
Regla de prueba T81 de la especificación: Caso pendiente cuyo contenido propuesto incluye caracteres de control y secuencias de escape de terminal
CONTENIDO: La prueba T81 (C16) cubre: Caso pendiente cuyo contenido propuesto incluye caracteres de control y secuencias de escape de terminal Su resultado observable es: El comando los neutraliza antes de mostrar; no se ejecuta ninguna secuencia; muestra propuesta, actual, procedencia y evidencia

== es-p17 [falta] w-135
Q: cuándo dos notas distintas cuentan como la misma nota repetida
Qué hace ExactDuplicate en el adaptador SQLite
CONTENIDO: ExactDuplicate busca una fila de memories unida a memory_versions cuyo normalized_content coincide, con mismo memory_type, scope y scope_component, vigente en el instante pedido, no reemplazada ni propuesta pendiente o rechazada, y excluye el propio memory_id si se pasa ExcludeMemoryID.

== es-p17 [falta] d-c-exactduplicate
Q: cuándo dos notas distintas cuentan como la misma nota repetida
Go doc comment of func ExactDuplicate in internal/adapter/sqlite/search.go: ExactDuplicate implements the exact-duplicate lookup of §11 (S1).
CONTENIDO: ExactDuplicate implements the exact-duplicate lookup of §11 (S1). The comparison is over the normalised content of the current version, and the row must be valid at the query instant: not superseded, not expired, not a pending or rejected proposal. A project lookup sees the memories of the same project and the global ones; a global lookup sees the global ones only. A query with ExcludeMemoryID keeps that memory out of the answer, so an update never matches its own still-current version. It never reads, let alone returns, a memory of another project. Defined in internal/adapter/sqlite/search.go as func ExactDuplicate.

== es-p17 [falta] d-c-duplicatequery
Q: cuándo dos notas distintas cuentan como la misma nota repetida
Go doc comment of type DuplicateQuery in internal/port/ports.go: DuplicateQuery is the exact-duplicate lookup of §11: the same normalised content, memory_type, scope and scope_component, only within the same…
CONTENIDO: DuplicateQuery is the exact-duplicate lookup of §11: the same normalised content, memory_type, scope and scope_component, only within the same project or between global memories both, and only among memories valid at At. ProjectID is required for a project-scoped lookup and empty for a global one. Content is the already secret-filtered content; the store normalises it. ExcludeMemoryID, when set, keeps that memory out of the answer: an update asks for duplicates of its own new version and the memory being updated keeps its current version valid until the write lands, so it must never match itself. Defined in internal/port/ports.go as type DuplicateQuery.

== es-p17 [falta] d-s-128
Q: cuándo dos notas distintas cuentan como la misma nota repetida
Fila de la tabla de 11. Duplicados y candidatos (C11) en docs/especificacion-nucleo.md: Duplicado exacto
CONTENIDO: Duplicado exacto — Mismo contenido normalizado, mismo `memory_type`, mismo `scope` y mismo `scope_component`; solo dentro del mismo proyecto o entre memorias globales ambas; solo contra memorias vigentes en el instante actual (no reemplazadas ni vencidas) (sección «11. Duplicados y candidatos (C11)» de docs/especificacion-nucleo.md)

== es-p18 [falta] d-t40
Q: el usuario borra la nota que había sustituido a otra: qué pasa con la sustituida
Regla de prueba T40 de la especificación: Borrar la memoria que reemplazaba a otra
CONTENIDO: La prueba T40 (C14) cubre: Borrar la memoria que reemplazaba a otra Su resultado observable es: La anterior sigue `superseded`; caso `succession` abierto sin contenido de la borrada

== es-p18 [falta] d-t98
Q: el usuario borra la nota que había sustituido a otra: qué pasa con la sustituida
Regla de prueba T98 de la especificación: Borrado de una memoria que había reemplazado a otra
CONTENIDO: La prueba T98 (C14) cubre: Borrado de una memoria que había reemplazado a otra Su resultado observable es: Antes de eliminar la relación se lee `supersedes`; el registro guarda `replaced_memory_ids`/`replacing_memory_ids`; la anterior sigue `superseded`; caso `succession` abierto sin contenido

== es-p22 [falta] d-t32
Q: cuándo una memoria deja de usarse porque se pasó su fecha límite
Regla de prueba T32 de la especificación: Memoria con `valid_until` pasado, sin ejecutar curación
CONTENIDO: La prueba T32 (C10, C12) cubre: Memoria con `valid_until` pasado, sin ejecutar curación Su resultado observable es: Excluida de `search` por defecto con vigencia calculada en la consulta

== es-p22 [falta] d-c-iscurrentat
Q: cuándo una memoria deja de usarse porque se pasó su fecha límite
Go doc comment of func IsCurrentAt in internal/domain/version.go: IsCurrentAt reports whether the validity interval contains at: valid_from less than or equal to at and valid_until nil or greater than at (§10).
CONTENIDO: IsCurrentAt reports whether the validity interval contains at: valid_from less than or equal to at and valid_until nil or greater than at (§10). Defined in internal/domain/version.go as func IsCurrentAt.

== es-p25 [falta] d-t02
Q: se cortó la conexión después de guardar y el cliente lo reintenta: pasa dos veces la nota
Regla de prueba T02 de la especificación: Reintento de `save` con la misma `idempotency_key`
CONTENIDO: La prueba T02 (C15) cubre: Reintento de `save` con la misma `idempotency_key` Su resultado observable es: Mismo resultado, una sola memoria

== es-p25 [falta] d-f-266
Q: se cortó la conexión después de guardar y el cliente lo reintenta: pasa dos veces la nota
Prueba Go TestT5SaveIdempotency en internal/app/t5_save_test.go: request with the same key without writing (S11, S12).
CONTENIDO: La prueba TestT5SaveIdempotency vive en internal/app/t5_save_test.go. request with the same key without writing (S11, S12).

== en-p01 [falta] w-130
Q: what the search sends to the full-text engine so user input cannot inject syntax
Cómo funciona buildFTSExpression dentro de internal/adapter/sqlite/search.go
CONTENIDO: buildFTSExpression tokeniza la consulta con ftsTokens, que acepta letras, dígitos, guion bajo y marcas combinantes, y devuelve los tokens entrecomillados separados por espacios. Si no hay tokens devuelve cadena vacía y searchText responde lista vacía.

== en-p01 [falta] d-c-searchtext
Q: what the search sends to the full-text engine so user input cannot inject syntax
Go doc comment of func SearchText in internal/adapter/sqlite/search.go: SearchText runs the full-text search of §12 with the filters applied before ordering.
CONTENIDO: SearchText runs the full-text search of §12 with the filters applied before ordering. The query is turned into a safe full-text expression, so a raw query holding quotes or FTS syntax never breaks the statement. Defined in internal/adapter/sqlite/search.go as func SearchText.

== en-p01 [falta] d-c-textquery
Q: what the search sends to the full-text engine so user input cannot inject syntax
Go doc comment of type TextQuery in internal/port/ports.go: TextQuery is a full-text lookup over the already secret-filtered text of every memory version (§12).
CONTENIDO: TextQuery is a full-text lookup over the already secret-filtered text of every memory version (§12). Text is the raw user query; the store turns it into a safe full-text expression. ScopeFilter defaults to both when empty; StatusFilter is applied when non-empty; TopicKey is optional and normalised by the store; At is the instant validity is computed at; Limit zero means no limit and a negative limit is invalid input. IncludeProposals admits the proposals with pending_approval or rejected state that a search excludes by default. Defined in internal/port/ports.go as type TextQuery.

== en-p03 [falta] d-d13
Q: a repository folder whose path embeds a credential is refused instead of masked
Decision D13 recorded in odd/tasks/core-save-and-trace.md: A path is identity, so it is never stored or compared masked.
CONTENIDO: A path is identity, so it is never stored or compared masked. If the filter finds a secret in the resolved path, the Git common directory, the normalised remote hint or the worktree path, `save` with that path, `status` with it and `confirm_project_link` refuse with `invalid_input` on `path` and the markers in `secret_markers` of the data, never the value; nothing is written. Masking a path would resolve two unrelated folders with different secrets to the same project.

== en-p03 [falta] w-009
Q: a repository folder whose path embeds a credential is refused instead of masked
Cómo comprobar a mano que una ruta con secreto se rechaza
CONTENIDO: Pasa una ruta con un valor que parezca credencial a save o status: la respuesta debe traer invalid_input sobre path, secret_markers con la clase detectada y ningún texto con el valor. La base queda sin filas nuevas.

== en-p03 [falta] d-d35
Q: a repository folder whose path embeds a credential is refused instead of masked
Decisión D-E3-11 registrada en odd/tasks/e3-authority.md: Una ruta con un secreto se rechaza con `invalid_input` sobre `path` y nunca se guarda tapada (D13 de E1), porque la ruta es identidad.
CONTENIDO: Una ruta con un secreto se rechaza con `invalid_input` sobre `path` y nunca se guarda tapada (D13 de E1), porque la ruta es identidad. El usuario eligió esta opción el 2026-12-30. Las filas T16 y T67 de `docs/especificacion-nucleo.md` y cualquier texto de §7 y §8 que diga «marcar» para una ruta se corrigen en un escritor de solo documentación cuando quede un hueco (máximo dos escritores, D-E3-10); después T16 y T67 quedan cubiertas por `internal/app/t5_d13_test.go`.

== en-p04 [falta] d-d18
Q: the tokenizer setting that lets queries ignore written accents
Decisión D-E2-5 registrada en odd/tasks/e2-find.md: El tokenizador se decide por pruebas (T41, T42): `unicode61` con `remove_diacritics 2` como base; la separación de identificadores se evalúa y se…
CONTENIDO: El tokenizador se decide por pruebas (T41, T42): `unicode61` con `remove_diacritics 2` como base; la separación de identificadores se evalúa y se registra el resultado aquí.

== en-p08 [sobra] w-052; falta: w-141
Q: what makes a memory preliminary and which fields are expected
   (id NO EXISTE)

== en-p08 [sobra] d-c-evaluatecompleteness
Q: what makes a memory preliminary and which fields are expected
Go doc comment of func EvaluateCompleteness in internal/domain/completeness.go: EvaluateCompleteness checks one version against the expected fields of §15: memory_type, retrieval_cue, epistemic_status and relevance.
CONTENIDO: EvaluateCompleteness checks one version against the expected fields of §15: memory_type, retrieval_cue, epistemic_status and relevance. Confidence is not expected. Entities and evidence may be empty; they are reported, not required. Whitespace-only values count as absent. Defined in internal/domain/completeness.go as func EvaluateCompleteness.

== en-p09 [falta] w-116
Q: adding two rankings by their positions instead of blending their scores
Alternativa descartada: fusionar por puntuación normalizada
CONTENIDO: Se propuso normalizar los cosenos y combinar puntuaciones con bm25 en una media ponderada. Se descartó porque bm25 no tiene rango acotado ni comparable entre consultas; la fusión por rango recíproco solo usa posiciones.

== en-p10 [sobra] w-022
Q: stitching a new copy of a repository to the existing workspace only after a human agrees
Matching a moved directory to its earlier project
CONTENIDO: A directory moved on disk is detected because its git common dir still points at the same place. Mnemora matches the location by ProjectLocationByCommonDir and keeps the memories of the project, even though the path changed.

== en-p10 [sobra] w-024; falta: w-204
Q: stitching a new copy of a repository to the existing workspace only after a human agrees
   (id NO EXISTE)

== en-p10 [sobra] d-t26
Q: stitching a new copy of a repository to the existing workspace only after a human agrees
Regla de prueba T26 de la especificación: Ruta de un clon de un proyecto conocido
CONTENIDO: La prueba T26 (C8) cubre: Ruta de un clon de un proyecto conocido Su resultado observable es: `status` devuelve `possible_match`; no se une sin confirmar; confirmar como agente da `forbidden`; al confirmar el usuario se AÑADE una ubicación al mismo `project_id` y la carpeta original sigue resolviendo a él

== en-p10 [sobra] d-s-119
Q: stitching a new copy of a repository to the existing workspace only after a human agrees
Fila de la tabla de 8. Identidad de proyecto (C8) en docs/especificacion-nucleo.md: Clon
CONTENIDO: Clon — Un clon se ofrece como posible coincidencia; el usuario confirma y nunca se une automáticamente (sección «8. Identidad de proyecto (C8)» de docs/especificacion-nucleo.md)

== en-p13 [falta] w-202
Q: why the core returns codes and clients phrase the human messages
Los textos de error no se guardan en el núcleo
CONTENIDO: El núcleo devuelve códigos estables y datos; el comando de terminal y los demás clientes aportan las frases en español o inglés. Así una prueba del núcleo no depende del idioma de la interfaz.

== en-p14 [sobra] w-066; falta: d-f-130
Q: what happens to the database file when the process dies mid-write
   (id NO EXISTE)

== en-p15 [falta] w-160
Q: a project search with an empty project identifier must match nothing rather than everything
Una búsqueda de proyecto con ProjectID vacío devolvía memorias de otros proyectos
CONTENIDO: Causa: la rama ScopeFilterProject de searchText no ligaba m.project_id, así que scope='project' sin filtro de proyecto devolvía todas las filas de proyecto. Corregido en 8351c02; con ProjectID vacío devuelve cero filas.

== en-p15 [falta] d-d22
Q: a project search with an empty project identifier must match nothing rather than everything
Decisión D-E2-9 registrada en odd/tasks/e2-find.md: Corrección de la revisión (commit 8351c02): la rama `ScopeFilterProject` de `searchText` liga `m.project_id` además de `m.scope='project'`; con…
CONTENIDO: Corrección de la revisión (commit 8351c02): la rama `ScopeFilterProject` de `searchText` liga `m.project_id` además de `m.scope='project'`; con `ProjectID` vacío una búsqueda de proyecto devuelve cero filas, no todas (igual que la rama `both`).

== en-p16 [sobra] w-090; falta: w-152
Q: a deletion closes every open case of the memory keeping only minimal facts
   (id NO EXISTE)

== en-p16 [sobra] d-t146b
Q: a deletion closes every open case of the memory keeping only minimal facts
Regla de prueba T146b de la especificación: Cierre de un caso por borrado de la memoria
CONTENIDO: La prueba T146b (C13) cubre: Cierre de un caso por borrado de la memoria Su resultado observable es: El caso se cierra con `memory_deleted` y queda registro

== en-p16 [sobra] d-f-049
Q: a deletion closes every open case of the memory keeping only minimal facts
Prueba Go TestCaseClosedByDeletionKeepsOnlyEssentialData en internal/adapter/sqlite/cases_test.go: TestCaseClosedByDeletionKeepsOnlyEssentialData
CONTENIDO: La prueba TestCaseClosedByDeletionKeepsOnlyEssentialData vive en internal/adapter/sqlite/cases_test.go. Comprueba el comportamiento nombrado por la prueba.

== en-p20 [falta] w-111
Q: why a dense retriever cannot simply return nothing when the topic is absent
No single cosine cut-off separates unanswered queries in round 1
CONTENIDO: Every round-1 model scored some no-answer query above its lowest answered top score: potion 0.389, blink 0.293, qwen3 0.363. So a plain similarity threshold cannot decide that nothing is relevant; the decision has to come from ranking and fusion.

== en-p20 [falta] w-112
Q: why a dense retriever cannot simply return nothing when the topic is absent
Alternativa descartada: cortar resultados con coseno mayor que 0.35
CONTENIDO: Se propuso devolver vacío cuando el mejor coseno fuera menor que 0.35. Se rechazó tras la ronda 1: hay consultas respondidas con coseno 0.207 y consultas sin respuesta con 0.389 en el mismo modelo, así que el umbral no separa.

== id-01 [falta] d-c-exactduplicate
Q: ExactDuplicate
Go doc comment of func ExactDuplicate in internal/adapter/sqlite/search.go: ExactDuplicate implements the exact-duplicate lookup of §11 (S1).
CONTENIDO: ExactDuplicate implements the exact-duplicate lookup of §11 (S1). The comparison is over the normalised content of the current version, and the row must be valid at the query instant: not superseded, not expired, not a pending or rejected proposal. A project lookup sees the memories of the same project and the global ones; a global lookup sees the global ones only. A query with ExcludeMemoryID keeps that memory out of the answer, so an update never matches its own still-current version. It never reads, let alone returns, a memory of another project. Defined in internal/adapter/sqlite/search.go as func ExactDuplicate.

== id-03 [sobra] w-128
Q: SaveMemory
Cómo guardar una memoria desde un agente y ver el resultado
CONTENIDO: Llama a save con actor_kind agent, content, scope project, project_id, source e idempotency_key. La respuesta trae memory_id y version; después get con ese memory_id muestra la memoria completa con su evidencia y sus casos abiertos.

== id-04 [falta] d-c-normalizetopickey
Q: NormalizeTopicKey
Go doc comment of func NormalizeTopicKey in internal/domain/normalization.go: NormalizeTopicKey is the topic_key normalisation of §11.1: lowercase, no accents, and hyphen and slash act as separators.
CONTENIDO: NormalizeTopicKey is the topic_key normalisation of §11.1: lowercase, no accents, and hyphen and slash act as separators. A run of whitespace becomes one hyphen, a run that carries a slash becomes one slash, and separators at the ends are dropped, so "Base de Datos / Motor" and "base-de-datos/motor" normalise to the same key (T118). Defined in internal/domain/normalization.go as func NormalizeTopicKey.

== id-07 [falta] d-c-evaluatecompleteness
Q: EvaluateCompleteness
Go doc comment of func EvaluateCompleteness in internal/domain/completeness.go: EvaluateCompleteness checks one version against the expected fields of §15: memory_type, retrieval_cue, epistemic_status and relevance.
CONTENIDO: EvaluateCompleteness checks one version against the expected fields of §15: memory_type, retrieval_cue, epistemic_status and relevance. Confidence is not expected. Entities and evidence may be empty; they are reported, not required. Whitespace-only values count as absent. Defined in internal/domain/completeness.go as func EvaluateCompleteness.

== id-09 [falta] d-s-037
Q: schema_too_new
Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `metadata`
CONTENIDO: `metadata` — `key` PK, `value` — `schema_version` es obligatorio. Al abrir, si `schema_version` es mayor que la soportada se rechaza con `schema_too_new` sin escribir. Si es menor, la migración ocupa una transacción. (sección «3. Modelo de datos (C3)» de docs/especificacion-nucleo.md)

== id-09 [falta] d-t46
Q: schema_too_new
Regla de prueba T46 de la especificación: Base con `schema_version` mayor que la soportada
CONTENIDO: La prueba T46 (C3) cubre: Base con `schema_version` mayor que la soportada Su resultado observable es: Error `schema_too_new`; archivo sin cambios

== id-10 [falta] d-s-128
Q: exact duplicate
Fila de la tabla de 11. Duplicados y candidatos (C11) en docs/especificacion-nucleo.md: Duplicado exacto
CONTENIDO: Duplicado exacto — Mismo contenido normalizado, mismo `memory_type`, mismo `scope` y mismo `scope_component`; solo dentro del mismo proyecto o entre memorias globales ambas; solo contra memorias vigentes en el instante actual (no reemplazadas ni vencidas) (sección «11. Duplicados y candidatos (C11)» de docs/especificacion-nucleo.md)

== id-12 [falta] d-c-normalizecontent
Q: normalize content
Go doc comment of func NormalizeContent in internal/domain/normalization.go: NormalizeContent is the content normalisation of §11: trim the ends, join repeated whitespace, lowercase and Unicode NFC.
CONTENIDO: NormalizeContent is the content normalisation of §11: trim the ends, join repeated whitespace, lowercase and Unicode NFC. Accents are kept, so "sesión" and "sesion" remain different contents while the composed and decomposed forms of "sesión" are the same content. Defined in internal/domain/normalization.go as func NormalizeContent.

== id-13 [sobra] w-085; falta: d-f-111
Q: project location by common dir
   (id NO EXISTE)

== id-15 [sobra] w-155; falta: d-s-146
Q: resolve pending case
   (id NO EXISTE)

== id-17 [falta] d-c-authority-143
Q: the function that decides the authority of a version from provenance and confirmation
Go doc comment of func Authority in internal/domain/version.go: Authority derives authority from the version's origin level and the confirmation of the user on this exact version.
CONTENIDO: Authority derives authority from the version's origin level and the confirmation of the user on this exact version. Defined in internal/domain/version.go as func Authority.

== id-20 [falta] d-c-open
Q: the check that refuses to open a database written by a newer schema version
Go doc comment of func Open in internal/adapter/sqlite/store.go: Open opens or initialises the database at path.
CONTENIDO: Open opens or initialises the database at path. It creates the file with mode 0600 only when it does not exist and refuses a missing parent directory instead of creating it. An existing file is probed read-only before the write pool opens: a file that is not a Mnemora database, a corrupt one or one with a newer schema_version is refused without writing to it. A file with no content (empty, or a valid SQLite database with an empty sqlite_schema and application_id 0) is an interrupted creation, and Open completes it. Defined in internal/adapter/sqlite/store.go as func Open.

== id-23 [falta] d-c-evaluatecompleteness
Q: the check that lists which expected fields a memory still lacks
Go doc comment of func EvaluateCompleteness in internal/domain/completeness.go: EvaluateCompleteness checks one version against the expected fields of §15: memory_type, retrieval_cue, epistemic_status and relevance.
CONTENIDO: EvaluateCompleteness checks one version against the expected fields of §15: memory_type, retrieval_cue, epistemic_status and relevance. Confidence is not expected. Entities and evidence may be empty; they are reported, not required. Whitespace-only values count as absent. Defined in internal/domain/completeness.go as func EvaluateCompleteness.

== mix-01 [falta] d-t69
Q: si delete devuelve physical_cleanup incomplete qué hay que hacer después
Regla de prueba T69 de la especificación: Limpieza física no completable en el primer intento
CONTENIDO: La prueba T69 (C14) cubre: Limpieza física no completable en el primer intento Su resultado observable es: `delete` devuelve `physical_cleanup='incomplete'`, datos lógicos eliminados; `status` con `cleanup: true` la completa

== mix-02 [sobra] d-c-textquery; falta: w-017
Q: cuando buildFTSExpression recibe una consulta con comillas qué genera exactamente
   (id NO EXISTE)

== mix-03 [sobra] w-136; falta: d-c-duplicatequery
Q: por qué ExactDuplicate excluye el propio memory_id al actualizar
   (id NO EXISTE)

== mix-03 [sobra] w-161
Q: por qué ExactDuplicate excluye el propio memory_id al actualizar
update could report a memory as a duplicate of itself
CONTENIDO: R3-update-self-duplicate: ExactDuplicate was called without excluding the memory being updated, so a second version with the same content matched its own current version. Fixed in a088359 by passing ExcludeMemoryID.

== mix-06 [sobra] w-009; falta: d-d13
Q: cómo se responde a confirm_project_link si la ruta lleva un secreto
   (id NO EXISTE)

== mix-07 [falta] d-d10
Q: dónde vive secretdetect y por qué no se llama secrets
Decision D10 recorded in odd/tasks/core-save-and-trace.md: The secret detector lives in `internal/adapter/secretdetect` (package `secretdetect`), not in a directory named `secrets`, because the harness guard…
CONTENIDO: The secret detector lives in `internal/adapter/secretdetect` (package `secretdetect`), not in a directory named `secrets`, because the harness guard protects paths named `secrets` as likely private material and the detector is ordinary source code; the port contract, the package role and the specification quotes do not change.

== mix-08 [falta] d-d17
Q: qué hace include_proposals cuando todavía no existe ninguna propuesta
Decisión D-E2-4 registrada en odd/tasks/e2-find.md: `include_proposals` se acepta en E2 (T74) aunque no existan propuestas; por ahora no cambia el resultado y se comprueba que no rompe nada.
CONTENIDO: `include_proposals` se acepta en E2 (T74) aunque no existan propuestas; por ahora no cambia el resultado y se comprueba que no rompe nada.

== mix-10 [sobra] d-s-049; falta: w-058
Q: por qué topic_key no se guarda en deletion_marks
   (id NO EXISTE)

== mix-12 [falta] w-043
Q: qué borra DeleteMemory de idempotency_keys y qué conserva
Clave de idempotencia en delete y qué guarda
CONTENIDO: delete conserva solo la clave de su propia operación con el resultado mínimo (conteos y estado), para que el reintento sea idempotente; no guarda contenido, ni huella de la petición, ni pistas sobre la memoria borrada.

== mix-12 [falta] d-t82
Q: qué borra DeleteMemory de idempotency_keys y qué conserva
Regla de prueba T82 de la especificación: Usuario borra una memoria referenciada por filas de `idempotency_keys` de otras operaciones
CONTENIDO: La prueba T82 (C3, C14) cubre: Usuario borra una memoria referenciada por filas de `idempotency_keys` de otras operaciones Su resultado observable es: Se eliminan esas filas; solo queda la clave de la propia operación `delete`; otras claves no referidas permanecen

== mix-14 [sobra] w-116
Q: qué constante usa rrf_k en la fusión por rango recíproco
Alternativa descartada: fusionar por puntuación normalizada
CONTENIDO: Se propuso normalizar los cosenos y combinar puntuaciones con bm25 en una media ponderada. Se descartó porque bm25 no tiene rango acotado ni comparable entre consultas; la fusión por rango recíproco solo usa posiciones.

== mix-14 [sobra] w-117
Q: qué constante usa rrf_k en la fusión por rango recíproco
La fusión RRF con la línea base de conjunción no ayudaba a las paráfrasis
CONTENIDO: En la ronda 1 la línea base FTS5 devolvía cero filas en paráfrasis, así que RRF con ella solo dejaba pasar el ranking del modelo. Con una línea base OR justa la fusión sí puede aportar coincidencias léxicas en identificadores.

== mix-15 [falta] d-s-146
Q: qué valores acepta resolve en resolution y quién puede usarlo
Fila de la tabla de 15. Contrato de operaciones (C15) en docs/especificacion-nucleo.md: `resolve`
CONTENIDO: `resolve` — `person` (también `succession`); `agent` solo `contradiction` entre memorias no confirmadas — `case_id`*, `resolution`*, `resolution_reason`*, `idempotency_key`*; `expected_version`* si es `approval`; `resolution` en {`approved`,`rejected`,`dissolved`,`replaced`,`corrected`} — Caso cerrado con `resolution_reason`, quién lo resolvió y fecha; cambios aplicados. En `succession`, `approved` restaura la anterior con versión nueva desde ahora; `rejected` la deja `superseded` — `invalid_input`, `version_conflict`, `not_found`, `forbidden`, `idempotency_conflict` (sección «15. Contrato de operaciones (C15)» de docs/especificacion-nucleo.md)

== mix-15 [falta] d-s-104
Q: qué valores acepta resolve en resolution y quién puede usarlo
Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Resolver caso `approval` o `succession`
CONTENIDO: Resolver caso `approval` o `succession` — Permitido — Prohibido (`forbidden`) — — (sección «5. Autoridad y propuestas (C5)» de docs/especificacion-nucleo.md)

== mix-15 [falta] d-s-097
Q: qué valores acepta resolve en resolution y quién puede usarlo
Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Resolver caso `contradiction` entre memorias no confirmadas
CONTENIDO: Resolver caso `contradiction` entre memorias no confirmadas — Permitido — Permitido, con motivo y registro de quién lo hizo — — (sección «5. Autoridad y propuestas (C5)» de docs/especificacion-nucleo.md)

== mix-15 [falta] d-s-098
Q: qué valores acepta resolve en resolution y quién puede usarlo
Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Resolver caso `contradiction` en el que participa una decisión confirmada
CONTENIDO: Resolver caso `contradiction` en el que participa una decisión confirmada — Permitido — Prohibido (`forbidden`) — — (sección «5. Autoridad y propuestas (C5)» de docs/especificacion-nucleo.md)
