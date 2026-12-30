# E1 Guardar y trazar — tareas

Feature: entrega E1 «Guardar y trazar» de la etapa 1 (núcleo de Mnemora). Branch: `feat/core-save-and-trace`.
Authority: `docs/especificacion-nucleo.md`, then `docs/descripcion.md`. Test-first applies to every task below (documentation is the only change of this task, so it does not).

## Specs

### S1. Capas y puertos (§1, C1)

> *(propuesta)* Arquitectura hexagonal, monolítica modular.
>
> | Capa | Responsabilidad | Dependencias |
> |---|---|---|
> | Dominio | Entidades, estados, transiciones, autoridad, evidencia, reglas de duplicado y borrado | Ninguna tecnología: sin SQLite, sin red, sin framework |
> | Casos de uso | Operaciones de §15, transacciones, idempotencia, curación mecánica, resolución de proyecto | Dominio y puertos |
> | Puertos | Contratos de persistencia y servicios | Sin adaptadores |
> | Adaptador SQLite | `MemoryStore` y `TextIndex`; dueño único del archivo; transacciones | SQLite |
>
> | Puerto | Qué entrega | Adaptador de la etapa 1 *(propuesta)* |
> |---|---|---|
> | `MemoryStore` | Persistencia transaccional de todas las entidades | SQLite |
> | `TextIndex` | Índice FTS5 reconstruible | SQLite FTS5 |
> | `Clock` | Fecha y hora UTC | Reloj del sistema |
> | `IdGenerator` | Identificadores UUIDv7 | Generador local |
> | `SecretDetector` | Clases de secretos detectadas | Detector por patrones |
> | `RepositoryInspector` | Commit, cambios sin confirmar, huella de archivo y common dir de Git | Git local |
> | `TrustedClientPort` | Confirmaciones y captura de evidencia del usuario | Canal local reservado (§16) |

Tests: T27b, T84c (T3 fills `SecretDetector`, T4 fills `RepositoryInspector` and `TrustedClientPort`).

### S2. Identificadores y campos comunes (§2, C2)

> *(propuesta)* Todos los identificadores son UUIDv7 generados por Mnemora, ordenables por tiempo y únicos sin coordinación: proyectos, memorias, versiones, evidencias, entidades, alias, relaciones, casos, confirmaciones, marcas de borrado y estados de código.
>
> | Campo común | Tipo | Regla |
> |---|---|---|
> | `id` | TEXT | UUIDv7; nunca lo aporta un cliente |
> | `version` | INTEGER | Versión del registro; 1 al crear; sube en cada modificación de un registro mutable; las filas inmutables quedan en 1 |
> | `actor_kind` | TEXT | Quién actúa: `person`, `agent` o `mnemora`. No dice qué usuario ni qué agente |
> | `person_id` | TEXT | Usuario que actúa, cuando existe; obligatorio cuando `actor_kind='person'` y en toda confirmación |
> | `agent_id` | TEXT | Agente que actúa cuando `actor_kind='agent'`, informado por el cliente; no es prueba de identidad |
> | `device_id` | TEXT | Dispositivo que originó el registro; obligatorio en toda confirmación |
> | `created_at` | TEXT | Fecha UTC en ISO-8601, tomada de `Clock` |
>
> *(propuesta)* No hay cola de sincronización en esta etapa. `actor_kind`, `person_id`, `agent_id`, `device_id` y `version` se registran desde ahora para no reescribir el historial cuando exista sincronización.

Tests: T01, T83.

### S3. Modelo de datos: esquema y versión (§3, C3)

> *(propuesta)* Tablas lógicas en SQLite; fechas ISO-8601 UTC en TEXT; booleanos en INTEGER. Los campos comunes de §2 no se repiten.
>
> | `metadata` | `key` PK, `value` | `schema_version` es obligatorio. Al abrir, si `schema_version` es mayor que la soportada se rechaza con `schema_too_new` sin escribir. Si es menor, la migración ocupa una transacción. |

Tests: T46.

### S4. Modelo de datos: tablas que usa E1 (§3, C3)

> | `projects` | `id` y campos comunes | `id` lo genera Mnemora. El nombre de la carpeta no es identidad. *(propuesta)* El proyecto no guarda ruta ni remoto: sus ubicaciones viven en `project_locations` (decisión D9). |
> | `project_locations` | `project_id`, `kind` (`git`\|`path`), `path` (absoluta; en Git, la raíz del worktree principal cuando se conoce), `git_common_dir` opcional (solo Git), `remote_hint` opcional (normalizado) | *(propuesta)* Un proyecto tiene una o más ubicaciones. Las ubicaciones solo se añaden, nunca se reescriben ni se eliminan. `path` es único entre las ubicaciones sin Git; `git_common_dir` puede tener varias filas solo dentro del mismo proyecto y la más reciente es la que se compara. `remote_hint` es solo indicio y nunca contiene credenciales. |
>
> | `memories` | `project_id` opcional, `origin_project_id` opcional, `scope`, `scope_component` opcional (espejo derivado de la versión vigente), `worktree_path` opcional, `memory_type`, `status`, `current_version`, `topic_key` opcional (espejo derivado de la versión vigente), `authority`, `decision_confirmation`, `proposal_state`, `proposal_for_memory_id` opcional, `proposal_for_version` opcional, `valid_from`, `valid_until` opcional, `updated_at` | `scope` en {`project`,`global`}. Si `scope='project'`, `project_id` es obligatorio; si es `global`, es nulo. `access_policy` no se almacena en esta etapa: se deriva de `scope` (§15). `origin_project_id` guarda el proyecto de origen tras aprobar `global_scope`; es procedencia y no se muestra a otros proyectos. `topic_key` (autoritativo en `memory_versions`, espejo en `memories`) es opcional: etiqueta estable que dice que varias memorias tratan el mismo tema, normalizada (minúsculas, sin acentos, guiones y barra como separador, por ejemplo `base-de-datos/motor`); identifica un tema, no una memoria, así que no es única; su ausencia no hace preliminar la memoria. No se guarda en `deletion_marks` porque puede describir el contenido borrado. `scope_component` también vive en la versión; el espejo en `memories` no es autoritativo. `authority` se calcula (§5), no se acepta como entrada. `decision_confirmation` en {`not_applicable`,`pending`,`confirmed`,`declined`}; vale `not_applicable` si `memory_type` no es `decision`. `proposal_state` en {`none`,`pending_approval`,`approved`,`rejected`}; con un valor distinto de `none`, `proposal_for_memory_id` y `proposal_for_version` son obligatorios y apuntan a la memoria reemplazada y a su versión (§5, §12). |
>
> | `memory_versions` | `memory_id`, `version_number`, `content`, `source`, `memory_type`, `scope_component` opcional, `topic_key` opcional, `provenance_level`, `epistemic_status` opcional, `retrieval_cue` opcional, `relevance` opcional, `confidence` opcional, `valid_from`, `valid_until` opcional, `dirty` opcional | Inmutable: solo se inserta y aprobar nunca reescribe una versión. `version_number` consecutivo desde 1. `content` no vacío. `provenance_level` es el nivel de origen de la versión y no cambia nunca; una confirmación del usuario sobre esa versión exacta no lo reescribe. |
>
> | `evidence` | `memory_id`, `added_at_version`, `kind`, `origin`, `command`, `exit_code`, `commit`, `captured_at`, `file_path`, `fingerprint`, `excerpt`, `url`, `source_name` opcional, `source_version` opcional, `retrieved_at` opcional, opcionales según `kind` | `kind` en {`command_result`,`file_excerpt`,`url`,`report`,`uncaptured_command`}. En `url`: `source_name` (biblioteca), `source_version` y `retrieved_at` opcionales; el extracto breve pasa el filtro de secretos y nunca se copia la documentación completa. `origin` en {`trusted_client`,`agent`}; lo asigna el núcleo, nunca el cliente (§6). Añadir o cambiar evidencia no cambia `provenance_level` ni sube `authority`, y reevalúa `verified_fact` (§6). |
>
> | `entities` | `project_id` opcional, `name`, `normalized_name`, `kind`, `scope` | Único por (`project_id`,`scope`,`kind`,`normalized_name`); en una entidad global `project_id` es nulo. |
>
> | `entity_aliases` | `entity_id`, `alias`, `normalized_alias`, `status` | `status` en {`confirmed`,`candidate`}. Un alias dudoso queda `candidate` y no fusiona entidades. **Diferido hasta que existan las relaciones:** los alias `candidate`; el modelo los admite después sin cambio incompatible. |
>
> | `memory_entities` | `memory_id`, `entity_id`, `version_added` | Vínculo de una memoria con sus entidades; se conserva por versión. |
>
> | `pending_cases` | `kind`, `cause_code`, `project_id`, `memory_id` opcional, `second_memory_id` opcional, `reason` opcional, `proposed_change` opcional, `proposed_fields` opcional, `missing_fields` opcional, `proposed_for_memory_id` opcional, `proposed_for_version` opcional, `status`, `resolution` opcional, `resolution_reason` opcional, `resolved_by_actor_kind` opcional, `resolved_by_person_id` opcional, `resolved_by_agent_id` opcional, `resolved_by_device_id` opcional, `resolved_at` opcional | `kind` en {`approval`,`contradiction`,`mechanical`,`succession`}. `cause_code` en {`duplicate`,`broken_reference`,`entity_missing`,`incomplete_memory`} para mecánicos; {`unconfirmed_decision`,`confirmed_decision_change`,`global_scope`,`voluntary_proposal`} para `approval`; `deletion_succession` para `succession`; `contradiction` para `contradiction`. `status` en {`open`,`closed`}. `resolution` en {`cause_gone`,`memory_deleted`} para mecánicos; {`approved`,`rejected`,`memory_deleted`} para `approval` y `succession`; {`dissolved`,`replaced`,`corrected`,`memory_deleted`} para `contradiction`. Como máximo un caso abierto por (`kind`,`cause_code`,`memory_id`) y, en `contradiction`, uno por par sin orden (`memory_id`,`second_memory_id`). Un caso `approval` abierto por causa `unconfirmed_decision`, `confirmed_decision_change`, `global_scope` o `voluntary_proposal` impide crear otro de la misma causa sobre la misma memoria mientras siga abierto (§5, §15). En `contradiction`, `memory_id` y `second_memory_id` son obligatorios y distintas; `reason` es el motivo declarado por el cliente. `proposed_change` y `reason` pasan por el filtro de secretos. `missing_fields` lista los campos esperados ausentes en `incomplete_memory`. Cerrar un caso exige `resolution_reason` y registra `resolved_by_*` y `resolved_at`, salvo el cierre por borrado (`memory_deleted`), que conserva solo ids, fechas, `kind`, `cause_code` y actor (§14). Los casos de una memoria borrada no se eliminan: quedan cerrados con `resolution='memory_deleted'` y conservan solo ids, `kind`, `cause_code`, fechas y actor (§14). |
>
> | `user_confirmations` | `memory_id` opcional, `memory_version` obligatoria si se refiere a una memoria, `case_id` opcional, `project_id` opcional, `location_id` opcional, `action`, `person_id`, `device_id`, `captured_at` | Inmutable. Solo la escribe `TrustedClientPort` (§16). La confirmación se aplica a esa versión exacta. `action` en {`approve_decision`,`approve_memory`,`approve_change`,`confirm_global`,`confirm_project_link`,`delete`,`resolve`}; no se admite `select` porque una elección ajena no confirma (§16). *(propuesta)* En `confirm_project_link`, `project_id` y `location_id` son obligatorios y dicen qué proyecto y qué ubicación se confirmaron. |
>
> | `idempotency_keys` | Clave de idempotencia en escrituras (§15) | `key` única. Guarda `operation`, huella de la petición y resultado, todo bajo el filtro de secretos. La huella se calcula sobre el contenido ya filtrado, nunca sobre el valor de un secreto. Una escritura rechazada (`secret_rejected`, `invalid_input`, `forbidden`, `version_conflict`) no guarda clave: el reintento se evalúa de nuevo. Mismo clave y misma huella devuelve el resultado original; distinta huella devuelve `idempotency_conflict`. En `delete` no se guarda huella: la misma clave devuelve el resultado almacenado sin comparar huellas. |

Tests: T01, T52b, T66, T103.

### S5. Inmutabilidad y versiones (§3, C3)

> **Inmutabilidad y versiones.** Toda versión es inmutable y ninguna operación de proceso elimina una memoria: ni la curación, ni el vencimiento, ni el reemplazo, ni el duplicado, ni la marca de preliminar, ni el rechazo de una propuesta. Solo `delete`, autorizado por el usuario, borra datos de una memoria y deja su registro permanente (§14). `update` inserta una versión nueva y avanza `current_version` cuando cambia un campo versionado: `content`, `retrieval_cue`, `relevance`, `memory_type`, `source`, `epistemic_status`, `provenance_level`, `valid_from`, `valid_until`, `topic_key` o `scope_component`. Todo campo versionado conserva su valor anterior en la versión inmutable y se ve en `history`. No crean versión añadir o corregir evidencia, entidades o relaciones: se escriben en sus tablas con `added_at_version` o `version_added` igual a la versión vigente, sin cambiar `current_version` ni la confirmación de esa versión (§5, §6).

Tests: T04, T47, T13.

### S6. Estados `preliminary` y `active` (§4, C4)

> | `status` | Significado |
> |---|---|
> | `preliminary` | Guardada con algún campo esperado ausente; se entrega etiquetada |
> | `active` | Completa y vigente |
>
> | Desde | Hasta | Quién (`actor_kind`) | Condición |
> |---|---|---|---|
> | (nueva) | `preliminary` | `mnemora` | `save` con algún campo esperado ausente (§15) |
> | (nueva) | `active` | `mnemora` | `save` completa |
> | `preliminary` | `active` | `person` o `agent` | `update` completa los campos faltantes; si es una decisión, abre su caso de confirmación y queda etiquetada `no confirmada` (§5) |

Tests: T12, T13, T66.

### S7. `authority` se calcula y nunca se acepta como entrada (§5, C5)

> *(propuesta)* `authority` se calcula en el dominio para la versión vigente a partir del nivel efectivo de esa versión y de las confirmaciones del usuario sobre esa versión exacta. Nunca se acepta como entrada: si un cliente envía `authority`, la operación falla con `invalid_input`.
>
> **Decisión confirmada** *(inmutabilidad)*: aprobar nunca reescribe una versión. La versión conserva su nivel de origen para siempre; una confirmación del usuario sobre esa versión exacta hace que las operaciones devuelvan el nivel efectivo `provenance_level='selected'` y `authority='user_confirmed'`. `history` muestra el nivel de origen y la confirmación. Aprobar un cambio o un reemplazo inserta una versión nueva con nivel de origen `selected` y su confirmación; nunca modifica una anterior.
>
> | Condición sobre la versión vigente | `authority` |
> |---|---|
> | Confirmación del usuario sobre esa versión exacta (nivel efectivo `selected`), o nivel de origen `selected` | `user_confirmed` |
> | Nivel de origen `cited` sin confirmación sobre esa versión | `user_cited` |
> | Nivel de origen `declared` sin confirmación sobre esa versión | `agent_declared` |

Tests: T01, T09.

### S8. Filtro de secretos (§7, C7)

> *(propuesta)*
>
> - Se ejecuta antes de cualquier escritura sobre todo campo de texto libre: `content`, `retrieval_cue`, `relevance`, `source`, extracto y comando de evidencia, nombres y alias de entidades, `scope_component`, `topic_key`, `proposed_change`, resultado guardado de idempotencia, registros, índice de texto y los nombres o rutas de proyecto que aparezcan en registros.
> - Un secreto detectado se sustituye por una marca tipada `[secret:<kind>]`; los tipos iniciales son `api_key`, `token`, `private_key`, `password` y `connection_string`.
> - La respuesta informa `{field, kind}` y nunca el valor; los registros tampoco guardan el valor.
>
> - **Decisión confirmada.** Se reemplaza el secreto detectado y se conserva el resto. La memoria se rechaza con `secret_rejected` solo si tras filtrar no queda nada útil.

Tests: T14, T15, T16, T17, T67.

### S9. Identidad de proyecto (§8, C8)

> *(propuesta)* Regla adoptada en este borrador; cubre la antigua pregunta sobre carpetas sin Git, movimientos y clones.
>
> | Regla | Comportamiento |
> |---|---|
> | Identificador | Lo genera Mnemora siempre; nunca la ruta ni el nombre de carpeta |
> | Ubicaciones *(propuesta)* | Un proyecto tiene una o más ubicaciones en `project_locations`. La primera vez que se usa una carpeta se crea el proyecto y su primera ubicación; confirmar un clon o una carpeta movida AÑADE una ubicación al mismo proyecto. Las ubicaciones solo se añaden: la antigua y la nueva resuelven al mismo `project_id` |
> | Repositorio Git | Se vincula por su common dir de Git; los worktrees comparten `project_id` y cada memoria registra el worktree de origen |
> | Remoto | El remoto normalizado es solo indicio |
> | Clon | Un clon se ofrece como posible coincidencia; el usuario confirma y nunca se une automáticamente |
> | Carpeta sin Git | Se registra por ruta absoluta |
> | Proyecto movido | Tras confirmación del usuario se añade una ubicación al mismo proyecto; la carpeta antigua sigue resolviendo a él |
> | Remoto cambiado *(propuesta)* | Si el remoto normalizado actual de una ubicación conocida difiere del guardado, no se resuelve en silencio: otra cosa puede ocupar la carpeta ahora y `status` devuelve `possible_match`. Si el usuario lo confirma, se añade una fila de ubicación con el remoto nuevo. La fila más reciente de un common dir es la que se compara. Límite honesto: si no hay remoto en ninguno de los dos lados, no hay nada que comparar |
> | Resolución | `status` con `path` devuelve `linked`, `new` o `possible_match` con candidato y `match_token`; `confirm_project_link` exige `actor_kind='person'` y deja su fila en `user_confirmations` con `project_id` y `location_id` |

Tests: T24, T25, T26, T27, T27b, T84c.

### S10. Tiempo por omisión (§10, C10)

> *(propuesta)*
>
> - Tiempo de validez: `valid_from` y `valid_until`. Tiempo de registro: `created_at` y las versiones.
> - Si `valid_from` falta, se usa `created_at`.

Tests: T103.

### S11. Reglas comunes de operación (§15, C15)

> *(propuesta)* Reglas comunes:
>
> - Toda operación recibe `actor_kind`, `person_id` cuando corresponda, `agent_id` cuando `actor_kind='agent'` y `device_id`.
> - Las escrituras exigen `idempotency_key`: reintentar con la misma clave devuelve el resultado original sin duplicar; con distinto contenido devuelve `idempotency_conflict`.
> - `update`, `supersede`, `resolve` de aprobación y `delete` exigen `expected_version`; si no coincide, devuelven `version_conflict` y no escriben.
> - Errores tipados con códigos estables: `invalid_input`, `secret_rejected`, `version_conflict`, `not_found`, `forbidden`, `idempotency_conflict`, `schema_too_new`, `proposal_exists`.
> - Cada escritura ocupa una transacción atómica: o se aplica todo o nada.
> - En esta etapa `access_policy` no se almacena: se deriva de `scope` (`project` o `global`). *(propuesta)* Los permisos por cliente llegan con la identificación de clientes (Pendientes de resolver con pruebas).
> - Una escritura rechazada (`secret_rejected`, `invalid_input`, `forbidden`, `version_conflict`) no guarda clave de idempotencia; el reintento se evalúa de nuevo.
> - Los textos de interfaz están separados del núcleo: el núcleo devuelve códigos estables y datos, no frases; el comando de terminal y los demás clientes aportan los textos en español o en inglés. Los errores se identifican por su código.
> - Toda escritura cuyo resultado el cliente no recibió se repite con la MISMA `idempotency_key`; el núcleo nunca necesita un resultado «incierto».
> - Campos esperados en `save`: `memory_type`, `retrieval_cue`, `epistemic_status` y `relevance`. `confidence` no es campo esperado: si falta, la memoria no es preliminar. `entities` y `evidence` vacíos se permiten y se informan. Se rechaza solo si falta `content`, `scope` o `source` (`invalid_input`). `provenance_level` por omisión es `declared`.
> - La respuesta de `save` y `update` informa `missing_fields` y `empty_fields`.
> - `save` y `update` reciben `provenance_level='selected'` solo por la vía de confirmación propia de Mnemora (`TrustedClientPort`); por la vía de un agente o de un cliente que no confirma, `selected` no se acepta como entrada. Una elección capturada de la pregunta de otra herramienta entra como `cited` con su prueba.

Tests: T01, T02, T03, T04, T09, T11, T99.

### S12. Operaciones `status`, `save`, `get`, `history`, `update` (§15, C15)

> | Operación | Quién (`actor_kind`) | Entradas (obligatorias con *) | Resultado | Errores |
> |---|---|---|---|---|
> | `status` | Todos; confirmar vínculo y `cleanup` solo `person` | `path`, `confirm_project_link`, `curate`, `cleanup` opcionales; `idempotency_key`* si confirma o limpia | Versión de interfaz, versión de esquema, capacidades; con `path`: `project_id` y estado `linked`/`new`/`possible_match` con candidato y `match_token`; con `curate`: casos y señales; con `cleanup`: resultado de la limpieza física | `invalid_input`, `not_found`, `forbidden`, `idempotency_conflict` |
> | `save` | `person`, `agent` | `content`*, `scope`*, `source`*, `idempotency_key`*; `project_id`* si `scope='project'`; `memory_type`, `retrieval_cue`, `epistemic_status`, `provenance_level`, `entities`, `evidence`, `relevance`, `confidence`, `valid_from`, `valid_until`, `relationships` (incluye `contradicts` con su motivo), `code_state`, `scope_component`, `topic_key` opcionales | `memory_id`, `version`, `status`, `provenance_level`, `authority`, `decision_confirmation`, `epistemic_status`, `epistemic_status_lowered`, `duplicate_of`, `candidates`, `topic_matches`, `pending_case_id`, `missing_fields`, `empty_fields`, `secret_markers` (campo y tipo) | `invalid_input`, `secret_rejected`, `forbidden`, `not_found`, `idempotency_conflict` |
> | `get` | Todos | `memory_id`*; `include_deleted` opcional | Memoria completa con evidencia, resultado de estado de código, relaciones, contradicciones abiertas, casos abiertos, `decision_confirmation`, etiqueta `no confirmada` si es `pending` o `declined`, `pending_proposal` y, en una propuesta, `proposal_state`, `proposal_for_memory_id` y `proposal_for_version`. Si la memoria fue borrada: sin `include_deleted` devuelve `not_found`; con `include_deleted: true` devuelve el registro de borrado de §14 | `invalid_input`, `not_found` |
> | `history` | Todos | `memory_id`* | Versiones (número, fecha, `actor_kind`, `person_id`, `agent_id`, `device_id`, `provenance_level`, campos cambiados) y casos de la memoria, con sus cierres y quién los resolvió; si la memoria fue borrada, el registro de borrado | `invalid_input`, `not_found` |
> | `update` | `person`, `agent` | `memory_id`*, `expected_version`*, `idempotency_key`*; campos a corregir (incluido `topic_key`) | `memory_id`, versión nueva o `unchanged_version` si solo cambia evidencia, `provenance_level`, `authority`, `decision_confirmation`, campos cambiados, `status`, `epistemic_status_lowered`, `pending_case_id`, `missing_fields`, `secret_markers`; si cambia `topic_key`, `topic_matches` (§11.1) | `invalid_input`, `version_conflict`, `not_found`, `forbidden`, `secret_rejected`, `idempotency_conflict`, `proposal_exists` |

In E1 `status` answers only the versions and capabilities plus `path` and `confirm_project_link`; `curate`, `cleanup` and the search/relation parts of `get`/`history` are out of E1 (see Open for the parent).

Tests: T01, T02, T03, T04, T12, T13, T26, T27, T27b, T47, T66, T83, T99, T103.

### S13. Alcance de E1 y regla de protección del plan de entregas (Plan de entregas)

> *(propuesta)* La etapa 1 se entrega en cortes pequeños, cada uno usable y probado antes del siguiente. Cada prueba está en el corte más temprano en que existen todas las operaciones, estados y reglas que usa; si mezcla dos cortes, se parte en dos filas con sufijo. La regla que protege un dato rige desde el corte en que el dato aparece: hasta E3 un agente no puede crear nada confirmado ni global, y hasta E5 no existe `delete`. La búsqueda filtra por vigencia actual desde E2; `supersede` y `as_of` llegan en E4. Si una dependencia real exige mover algo de corte, se mueve y se dice por qué.
>
> | Corte | Qué puede comprobar el usuario al final | Secciones | Pruebas |
> |---|---|---|---|
> | E1 Guardar y trazar | Guardas memorias con procedencia y las ves en su historial | §1–§4, §7–§10, §15 (`status`, `save`, `get`, `history`, `update`) | T01, T02, T03, T04, T09, T11, T12, T13, T14, T15, T16, T17, T24, T25, T26, T27, T27b, T46, T47, T52b, T66, T67, T83, T84c, T99, T103 |

Tests: all E1 ids; the protection rule itself is asserted by T07 and T10 in E3.

### S14. Límites de autoridad de un agente en E1 (§5, C5)

> - Un agente no puede llevar una memoria a `global` por `save` ni por `update`: propone; la memoria permanece en su proyecto con un caso `approval`.
> - Un agente no puede enviar `provenance_level` `selected` ni `cited`, ni en `save` ni en `update`: recibe `forbidden`. Un agente solo crea versiones `declared`.
>
> | Crear memoria global | Permitido | Prohibido: propone con caso `approval`; queda en su proyecto | — |

Tests: none in E1; the protection rule applies from E1 (S13) and its conformance tests T07 and T10 arrive in E3.

## Tasks

| id | Task | Specs | Tests | Route | Status | Commit |
|---|---|---|---|---|---|---|
| T1 | Module scaffold and domain rules: `go.mod` (module `github.com/J0mendo-d3v/Mnemora`, `go 1.27.5`, the installed toolchain), package layout, pure domain types, states, typed errors with stable codes, authority and completeness rules, ports | S1, S2, S3, S5, S6, S7, S11, S13, S14 | T09, T11 | gentle-ai-worker | [x] | 156de72 |
| T2 | SQLite adapter: schema of the tables E1 needs, transactions, WAL, schema version and refusal of a newer one, immutability of versions enforced by the database | S3, S4, S5, S11 | T46 | gentle-ai-worker | [x] | 38050c7 |
| T3 | Secret filter: detector by patterns for the five kinds, typed marker, every free-text field, nothing useful left | S1, S8, S11 | T14, T15, T16, T17, T67 | gentle-ai-worker | [x] | e20552e, c018472, 56348c4, aa658f3 |
| T4 | Project identity: Git common directory, worktrees, folder without Git, same folder name, clone as possible match, moved project, confirmation reserved to the person; `status` | S1, S4, S9, S12 | T24, T25, T26, T27, T27b, T84c | gentle-ai-worker | [x] | 852864c |
| T5 | `save`, `get`, `history`: idempotency, preliminary, empty fields, entities, actors, rejected writes | S2, S4, S5, S6, S7, S8, S10, S11, S12, S13, S14 | T01, T02, T03, T12, T52b, T66, T83, T99, T103 | gentle-ai-worker | [x] | 5018874, beda39d |
| T6 | `update`: expected version, new immutable version, completing a preliminary memory | S4, S5, S6, S7, S11, S12 | T04, T13, T47 | gentle-ai-worker | [x] | 5018874 |

Dependencies: T1 first. T2, T3 and T4 after T1. T5 after T2, T3 and T4. T6 after T5.

## Decisions

- Go for the core, including storage, retrieval and the terminal command. TypeScript is only the plugin or extension that integrates with Gentle-Shell and with other harnesses that admit one; the remaining harnesses talk to Mnemora over MCP.
- Code, identifiers, comments and commit messages in English. Project documents (`docs/`, `odd/`) in Spanish.
- Packages: `internal/domain` (imports no technology), `internal/app` (use cases), `internal/port`, `internal/adapter/sqlite`, `internal/adapter/git`, `internal/adapter/secretdetect`. `cmd/mnemora` only when the terminal command arrives in E3.
- Standard library first. The only runtime dependency foreseen is a SQLite driver in pure Go with FTS5, without cgo, chosen and pinned in T2 after checking its licence and that FTS5 and the needed pragmas work.
- Git is called through `os/exec` with argument lists, never through a shell.
- Standard `testing` package. Tests go through the use cases, with real SQLite in `t.TempDir()` and real Git repositories created by the test; the clock and the id generator are injected.
- `gofmt`, `go vet` and `go test ./...` must pass.
- Secrets used in tests are obviously fake and built at run time, so no scanner flags the repository.
- Nothing is written outside the paths given by the caller.
- D1. Inputs of later slices are never silently ignored: E1 rejects them with `invalid_input` naming the field and saying it is not available yet. This covers non-empty `relationships`, non-empty `evidence`, `code_state`, `topic_key`, and `scope='global'` for every actor. Empty or absent is fine.
- D2. Outputs of later slices (`candidates`, `topic_matches`, contradictions, cases, code state) are absent from E1 results, not returned empty: an empty list would claim that a search was made. `status` lists the capabilities that exist.
- D3. `epistemic_status='verified_fact'` cannot be proved in E1, so by the specification it is stored as `inference` and reported in `epistemic_status_lowered`.
- D4. `provenance_level` `selected` or `cited` is refused in E1 with `forbidden` for every caller; everything is `declared`.
- D5. A memory of type `decision` is stored with `decision_confirmation='pending'` and no case; E3 must open the cases of the ones already stored.
- D6. Unit tests in T2, T3 and T4 prove the adapter; T5 and T6 must cover the same specification tests again through the use cases.
- D7. A `save` that names an entity which already exists in the same uniqueness key reuses it; T52b refers to creating the same entity twice in the store, not to a second memory about the same entity, which must work. `EntityRepository.InsertEntity` fails with `invalid_input` on a duplicate key and `FindEntity` returns the existing one.
- D8. The trusted client is an entry point of the core, not a port the core calls. `internal/app` will offer two entry points built over the same use cases: one for agents, whose actor kind is always `agent` whatever the caller says, and one for the trusted client, the only one that can act as `person`. The actor kind is never accepted as data from an agent. `internal/port` declares no `TrustedClientPort`; T4 and T5 implement the entry points.
- `confidence` is one of `low`, `medium` or `high`; any other value is `invalid_input` on `confidence`. The list was restored in `docs/especificacion-nucleo.md` §15 (expected-fields bullet).
- `valid_until`, when present, must be strictly after `valid_from`; equal or earlier is `invalid_input` on `valid_until`.
- D9. A project has one or more locations in `project_locations` (`project_id`, `kind`, `path`, optional `git_common_dir`, optional normalised `remote_hint`, common fields); locations are only added, never rewritten or removed. `projects` keeps id and common fields only (no `path`, `git_common_dir`, `remote_hint` or `relinked_from`). First use of a folder creates the project and its first location; confirming a clone or a moved folder adds a location to the same project through the trusted entry point, with its `user_confirmations` row gaining `project_id` and `location_id`, and both locations resolve to the project. `path` is unique among locations without Git; a common directory may have several rows only within the same project and the most recent row is the one compared. A known location whose current remote hint differs from the stored one is not resolved silently: `status` returns `possible_match`, and on confirmation a new location row records the new remote. When neither side has a remote there is nothing to compare (honest limit). Ports: `InsertProject` with its first location, `AddProjectLocation`, `ProjectByID`, `ProjectLocationByCommonDir`, `ProjectLocationByPath`, `ProjectLocations`, `ProjectLocationsByRemoteHint`; `RelinkProject` is dropped. `RepositoryInspector` keeps `CommonDir`, `WorktreeRoot`, `MainWorktreeRoot` and `RemoteHint` (normalised, empty when none, never carrying remote credentials); `HeadCommit`, `UncommittedChanges` and `FileFingerprint` are removed and belong to E6.
- D10. The secret detector lives in `internal/adapter/secretdetect` (package `secretdetect`), not in a directory named `secrets`, because the harness guard protects paths named `secrets` as likely private material and the detector is ordinary source code; the port contract, the package role and the specification quotes do not change.
- D11. Hide on doubt (user decision 2026-12-29): after a credential label with an assignment the value is hidden whole unless it is in a short closed list of innocent shapes; an innocent word may be hidden and the rest of the memory is kept. The certainty heuristics that decided whether a value looks like a secret are removed.
- D12. The entities of a memory are the complete set of EACH version: `memory_entities` is `memory_id`, `version_number`, `entity_id`. Inserting a new version inserts its whole entity set, linking only the entities that stay; the earlier versions keep their own sets untouched. `EntityRepository.LinkEntity` and `EntitiesOfVersion` take the version number, and `EvaluateCompleteness` sees the version's complete set.
- D13. A path is identity, so it is never stored or compared masked. If the filter finds a secret in the resolved path, the Git common directory, the normalised remote hint or the worktree path, `save` with that path, `status` with it and `confirm_project_link` refuse with `invalid_input` on `path` and the markers in `secret_markers` of the data, never the value; nothing is written. Masking a path would resolve two unrelated folders with different secrets to the same project.
- Dependency `golang.org/x/text` pinned at v0.45.0 (module `go.mod` + `go.sum`), used only for `unicode/norm` NFC in entity name normalisation; BSD-3-Clause licence, pure Go, and added to the domain import allow list.

## Log

- **L1 (2026-12-28) — aprobación de la especificación.** Pregunta: «¿Apruebas la especificación del núcleo?» Respuesta: «Aprobar y empezar la primera entrega (recomendado)». Pregunta: «¿Guardo los documentos en un commit?» Respuesta: «Sí, en una rama nueva (recomendado)». La especificación de la etapa 1 queda aprobada y esta entrega es el corte E1 «Guardar y trazar» en la rama `feat/core-save-and-trace`.
- **L2 (2026-12-28) — decisión tecnológica, literal del usuario:** «ya entonces hagamos esto en go, dejemos a un lado, langraph. Typescript es para el Plugins o extencion para la integracion con gentle-shell, este tipo de integracion se hace en los harneses que se puedan, y los que no se comunicaran por MCP».
- **L3 (2026-12-28) — decisiones del padre sobre los puntos abiertos de E1:** se registran D1–D6 en `## Decisions` (entradas futuras rechazadas con `invalid_input`, salidas futuras ausentes, `verified_fact` rebajado en E1, `selected`/`cited` rechazados, decisión `pending` sin caso hasta E3, y pruebas de adaptador y de casos de uso).
- **L4 (2026-12-28) — decisión D9 del padre sobre identidad de proyecto:** un proyecto pasa a tener una o más ubicaciones en `project_locations`; `projects` queda con id y campos comunes; confirmar un clon o una carpeta movida añade ubicación y ambas resuelven al mismo proyecto; un remoto cambiado no resuelve en silencio; los puertos de proyecto, confirmación e inspección de repositorio se ajustan a ello.
- **L5 (2026-12-29) — decisión D11 sobre el filtro de secretos:** Pregunta: «Cuando no esté claro si algo es un secreto, ¿qué debe hacer Mnemora?» Respuesta: «Ocultar ante la duda (recomendado)» — «Tras «password», «token» y similares oculta casi todo; a veces tapará una palabra inocente.»
- **L6 (2026-12-29) — decisiones del usuario sobre el filtro y la revisión:** el filtro se cierra tras un último arreglo pequeño sin otra revisión completa; la revisión independiente queda solo para las partes delicadas (base de datos, autoridad, borrado, secretos). Se registran además D12 (las entidades son el conjunto completo de cada versión) y D13 (una ruta con secreto se rechaza, nunca se enmascara).
- **L7 (2026-12-29) — cierre de E1:** `go vet ./...` y `go test ./...` pasan en la copia limpia (cabeza aa658f3). T3, T5 y T6 quedan marcadas terminadas en la tabla con sus commits; E1 «Guardar y trazar» está cerrada. Siguiente entrega: E2.
