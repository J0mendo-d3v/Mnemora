# Especificación del núcleo de Mnemora (etapa 1)

Especificación aprobada del núcleo: etapa 1 del orden de construcción. Define capas, datos, reglas y operaciones para que el núcleo sea usable y comprobable con sus casos de uso en Go, sin MCP, `context`, adaptador, embeddings, grafos, evaluación, grafo de código, importación ni nube.

**Convención de marcas.** *(propuesta)* es diseño que se aprobó junto con esta especificación (el usuario la aprobó el 2026-12-28) como el diseño a construir; puede ajustarse si las pruebas muestran que no funciona, avisando al usuario. **Decisión confirmada** es una decisión tomada en `docs/descripcion.md` o confirmada por el usuario para esta especificación, de cumplimiento obligatorio. Lo no marcado son reglas derivadas de una decisión confirmada.

**Relación con la descripción.** `docs/descripcion.md` es la autoridad. Este documento desarrolla la etapa 1, no la modifica, y cuando hay diferencia manda la descripción.

**Excepción de prueba primero.** Al redactar esta especificación solo se escribe documentación: no hay código ni prueba ejecutable. No aplica la política de prueba primero; la verificación es la comprobación de estructura, nombres y cobertura descrita en la entrega. La política de prueba primero aplica al construir el núcleo a partir de esta especificación.


## Glosario

| Término | Qué es en este documento | Nombre en código |
|---|---|---|
| Usuario | La persona que decide, confirma y autoriza borrados | `person` |
| Agente | El asistente de IA con el que el usuario ya trabaja, sus subagentes u otro asistente conectado a Mnemora. No forma parte de Mnemora ni se construye en este proyecto | `agent` |
| Mnemora | El sistema que guarda, aplica las reglas y señala casos pendientes, sin IA generativa propia | `mnemora` |
| Cliente | Quien usa la interfaz de Mnemora: un agente, el adaptador o el comando de terminal | — |
| Cliente de confianza | Cliente que puede capturar las confirmaciones del usuario en el cauce propio de Mnemora y la evidencia del harness; también puede traer el mensaje o la elección original como prueba para `cited`. Solo él escribe en `user_confirmations` (§16) | — |
| Harness | El entorno donde trabaja el agente y del que proceden los eventos que el adaptador captura (etapa 2); en la etapa 1 no existe | — |
| Memoria | Cada unidad de información que Mnemora guarda, con historial y procedencia | — |
| Caso pendiente | Aviso abierto que espera al usuario o a un agente autorizado; hay casos de criterio y mecánicos (§5, §13) | `pending_cases` |
| Decisión confirmada | Memoria de tipo `decision` confirmada solo por la respuesta del usuario en la confirmación propia de Mnemora: en la etapa 1 el comando de terminal y en la etapa 2 su diálogo (§5, §16). Una elección hecha en la pregunta de otra herramienta no confirma | `decision_confirmation='confirmed'` |

Un agente curador es un cliente externo con LLM propio, no forma parte del núcleo de Mnemora y entra en la versión 1 como etapa 4, después del adaptador (orden: 1 núcleo, 2 extensión de Gentle-Shell (adaptador), 3 MCP, 4 curador, 5 embeddings y evaluación, 6 grafo de código). Guarda, completa, relaciona y enriquece por sí mismo, y solo propone reemplazos; puede consultar Context7 para documentación de bibliotecas. Nada de la etapa 1 lo implementa ni depende de él; en la etapa 1 ningún agente real se conecta y las pruebas simulan sus acciones.

## Alcance de la etapa 1

| Dentro del núcleo | Fuera (etapas posteriores) |
|---|---|
| Memorias, versiones e historial | MCP y la operación `context` |
| Procedencia y autoridad | Adaptador de harness y cola durable |
| Pista de recuperación y búsqueda por texto | Embeddings y recuperación híbrida |
| Estado del código a nivel de archivo | Recorrido de relaciones y grafos |
| Filtro de secretos | Evaluación, autoprueba y registro de entregas |
| Curación mecánica y casos pendientes | Grafo de código |
| Memorias preliminares y límites de autoridad | Importación de Engram y nube |
| Borrado definitivo con eliminación física | Memoria de trabajo (la gestiona el harness) |
| Comando de terminal (casos pendientes, vínculos y borrado desde E5; comando completo con salida JSON en E7) | — |

El núcleo debe funcionar y probarse solo con sus casos de uso en Go y el adaptador SQLite.

## 1. Capas y puertos (C1)

*(propuesta)* Arquitectura hexagonal, monolítica modular.

| Capa | Responsabilidad | Dependencias |
|---|---|---|
| Dominio | Entidades, estados, transiciones, autoridad, evidencia, reglas de duplicado y borrado | Ninguna tecnología: sin SQLite, sin red, sin framework |
| Casos de uso | Operaciones de §15, transacciones, idempotencia, curación mecánica, resolución de proyecto | Dominio y puertos |
| Puertos | Contratos de persistencia y servicios | Sin adaptadores |
| Adaptador SQLite | `MemoryStore` y `TextIndex`; dueño único del archivo; transacciones | SQLite |

| Puerto | Qué entrega | Adaptador de la etapa 1 *(propuesta)* |
|---|---|---|
| `MemoryStore` | Persistencia transaccional de todas las entidades | SQLite |
| `TextIndex` | Índice FTS5 reconstruible | SQLite FTS5 |
| `Clock` | Fecha y hora UTC | Reloj del sistema |
| `IdGenerator` | Identificadores UUIDv7 | Generador local |
| `SecretDetector` | Clases de secretos detectadas | Detector por patrones |
| `RepositoryInspector` | Commit, cambios sin confirmar, huella de archivo y common dir de Git | Git local |
| `TrustedClientPort` | Confirmaciones y captura de evidencia del usuario | Canal local reservado (§16) |

## 2. Identidad y campos comunes (C2)

*(propuesta)* Todos los identificadores son UUIDv7 generados por Mnemora, ordenables por tiempo y únicos sin coordinación: proyectos, memorias, versiones, evidencias, entidades, alias, relaciones, casos, confirmaciones, marcas de borrado y estados de código.

| Campo común | Tipo | Regla |
|---|---|---|
| `id` | TEXT | UUIDv7; nunca lo aporta un cliente |
| `version` | INTEGER | Versión del registro; 1 al crear; sube en cada modificación de un registro mutable; las filas inmutables quedan en 1 |
| `actor_kind` | TEXT | Quién actúa: `person`, `agent` o `mnemora`. No dice qué usuario ni qué agente |
| `person_id` | TEXT | Usuario que actúa, cuando existe; obligatorio cuando `actor_kind='person'` y en toda confirmación |
| `agent_id` | TEXT | Agente que actúa cuando `actor_kind='agent'`, informado por el cliente; no es prueba de identidad |
| `device_id` | TEXT | Dispositivo que originó el registro; obligatorio en toda confirmación |
| `created_at` | TEXT | Fecha UTC en ISO-8601, tomada de `Clock` |

*(propuesta)* No hay cola de sincronización en esta etapa. `actor_kind`, `person_id`, `agent_id`, `device_id` y `version` se registran desde ahora para no reescribir el historial cuando exista sincronización.

## 3. Modelo de datos (C3)

*(propuesta)* Tablas lógicas en SQLite; fechas ISO-8601 UTC en TEXT; booleanos en INTEGER. Los campos comunes de §2 no se repiten.

| Entidad | Campos propios | Invariantes |
|---|---|---|
| `metadata` | `key` PK, `value` | `schema_version` es obligatorio. Al abrir, si `schema_version` es mayor que la soportada se rechaza con `schema_too_new` sin escribir. Si es menor, la migración ocupa una transacción. La versión de esquema de la etapa 1 es la 5. La 4 añadió el registro de borrado inmutable, permitió borrar una memoria aunque un caso o una propuesta la cite, y solo dentro de la ventana de borrado autorizada se elimina el texto de casos cerrados; la 5 añade la tabla `code_state_files`, la columna `commit` en `memory_versions` (el indicador de cambios sin confirmar ya existe como `dirty`) y cambia los índices únicos de casos abiertos para que el caso mecánico `duplicate` sea uno por par sin orden (`memory_id`, `second_memory_id`), como `contradiction`, con `second_memory_id` obligatorio en ese par; al migrar se reconstruye el índice de texto. |
| `projects` | `id` y campos comunes | `id` lo genera Mnemora. El nombre de la carpeta no es identidad. *(propuesta)* El proyecto no guarda ruta ni remoto: sus ubicaciones viven en `project_locations` (decisión D9). |
| `project_locations` | `project_id`, `kind` (`git`\|`path`), `path` (absoluta; en Git, la raíz del worktree principal cuando se conoce), `git_common_dir` opcional (solo Git), `remote_hint` opcional (normalizado) | *(propuesta)* Un proyecto tiene una o más ubicaciones. Las ubicaciones solo se añaden, nunca se reescriben ni se eliminan. `path` es único entre las ubicaciones sin Git; `git_common_dir` puede tener varias filas solo dentro del mismo proyecto y la más reciente es la que se compara. `remote_hint` es solo indicio y nunca contiene credenciales. |
| `memories` | `project_id` opcional, `origin_project_id` opcional, `scope`, `scope_component` opcional (espejo derivado de la versión vigente), `worktree_path` opcional, `memory_type`, `status`, `current_version`, `topic_key` opcional (espejo derivado de la versión vigente), `authority`, `decision_confirmation`, `proposal_state`, `proposal_for_memory_id` opcional, `proposal_for_version` opcional, `valid_from`, `valid_until` opcional, `updated_at` | `scope` en {`project`,`global`}. Si `scope='project'`, `project_id` es obligatorio; si es `global`, es nulo. `access_policy` no se almacena en esta etapa: se deriva de `scope` (§15). `origin_project_id` guarda el proyecto de origen tras aprobar `global_scope`; es procedencia y no se muestra a otros proyectos. `topic_key` (autoritativo en `memory_versions`, espejo en `memories`) es opcional: etiqueta estable que dice que varias memorias tratan el mismo tema, normalizada (minúsculas, sin acentos, guiones y barra como separador, por ejemplo `base-de-datos/motor`); identifica un tema, no una memoria, así que no es única; su ausencia no hace preliminar la memoria. No se guarda en `deletion_marks` porque puede describir el contenido borrado. `scope_component` también vive en la versión; el espejo en `memories` no es autoritativo. `authority` se calcula (§5), no se acepta como entrada. `decision_confirmation` en {`not_applicable`,`pending`,`confirmed`,`declined`}; vale `not_applicable` si `memory_type` no es `decision`. `proposal_state` en {`none`,`pending_approval`,`approved`,`rejected`}; las candidatas con un valor distinto de `none` existen solo para contenido nuevo, y entonces `proposal_for_memory_id` y `proposal_for_version` son obligatorios y apuntan a la memoria reemplazada y a su versión; una memoria existente usada como `replacement_id` nunca lleva `proposal_state` distinto de `none` (§5, §12). |
| `memory_versions` | `memory_id`, `version_number`, `content`, `source`, `memory_type`, `scope_component` opcional, `topic_key` opcional, `provenance_level`, `epistemic_status` opcional, `retrieval_cue` opcional, `relevance` opcional, `confidence` opcional, `valid_from`, `valid_until` opcional, `dirty` opcional, `commit` opcional | Inmutable: solo se inserta y aprobar nunca reescribe una versión. `version_number` consecutivo desde 1. `content` no vacío. `provenance_level` es el nivel de origen de la versión y no cambia nunca; una confirmación del usuario sobre esa versión exacta no lo reescribe. `commit` y `dirty` son informativos del estado del código al crear la versión (§9). |
| `evidence` | `memory_id`, `added_at_version`, `kind`, `origin`, `command`, `exit_code`, `commit`, `captured_at`, `file_path`, `fingerprint`, `excerpt`, `url`, `source_name` opcional, `source_version` opcional, `retrieved_at` opcional, opcionales según `kind` | `kind` en {`command_result`,`file_excerpt`,`url`,`report`,`uncaptured_command`}. En `url`: `source_name` (biblioteca), `source_version` y `retrieved_at` opcionales; el extracto breve pasa el filtro de secretos y nunca se copia la documentación completa. `origin` en {`trusted_client`,`agent`}; lo asigna el núcleo, nunca el cliente (§6). Añadir o cambiar evidencia no cambia `provenance_level` ni sube `authority`, y reevalúa `verified_fact` (§6). |
| `entities` | `project_id` opcional, `name`, `normalized_name`, `kind`, `scope` | Único por (`project_id`,`scope`,`kind`,`normalized_name`); en una entidad global `project_id` es nulo. |
| `entity_aliases` | `entity_id`, `alias`, `normalized_alias`, `status` | `status` en {`confirmed`,`candidate`}. Un alias dudoso queda `candidate` y no fusiona entidades. **Diferido hasta que existan las relaciones:** los alias `candidate`; el modelo los admite después sin cambio incompatible. |
| `memory_entities` | `memory_id`, `version_number`, `entity_id` | *(propuesta)* Vínculo de una memoria con las entidades de una versión concreta. `version_number` nombra la versión y el conjunto de filas de una versión es su conjunto completo de entidades: al crear una versión se insertan todas sus entidades y las versiones anteriores conservan las suyas. |
| `relations` | `relation_type`, `from_memory_id`, `to_memory_id`, `reason` opcional | `relation_type` en {`supersedes`,`relates_to`,`contradicts`}. `supersedes` va de la memoria nueva a la reemplazada y solo lo crea `supersede`; su restricción de ámbito (mismo proyecto o ambas globales) se comprueba al crear la relación; si una memoria pasa después a global, la relación antigua queda como historial y no se muestra a otros proyectos. `contradicts` exige `reason` no vacío, es simétrica y puede unir una memoria de proyecto con una global, o dos del mismo proyecto, o dos globales; su caso pertenece al proyecto de la memoria de proyecto cuando una es global y otra de proyecto. Cualquier relación con una memoria de otro proyecto devuelve `not_found`, sin revelar que existe. No puede repetirse para el mismo par sin orden mientras haya un caso `contradiction` abierto. `from_memory_id` distinto de `to_memory_id`. El `valid_from` de una memoria que reemplaza a otra no cambia (`invalid_input`, §4). Una memoria reemplazada tiene como máximo un `supersedes` vigente. |
| `pending_cases` | `kind`, `cause_code`, `project_id`, `memory_id` opcional, `second_memory_id` opcional, `reason` opcional, `proposed_change` opcional, `proposed_fields` opcional, `missing_fields` opcional, `proposed_for_memory_id` opcional, `proposed_for_version` opcional, `status`, `resolution` opcional, `resolution_reason` opcional, `resolved_by_actor_kind` opcional, `resolved_by_person_id` opcional, `resolved_by_agent_id` opcional, `resolved_by_device_id` opcional, `resolved_at` opcional | `kind` en {`approval`,`contradiction`,`mechanical`,`succession`}. `cause_code` en {`duplicate`,`broken_reference`,`entity_missing`,`incomplete_memory`} para mecánicos; {`unconfirmed_decision`,`confirmed_decision_change`,`global_scope`,`voluntary_proposal`} para `approval`; `deletion_succession` para `succession`; `contradiction` para `contradiction`. `status` en {`open`,`closed`}. `resolution` en {`cause_gone`,`memory_deleted`} para mecánicos; {`approved`,`rejected`,`memory_deleted`} para `approval` y `succession`; {`dissolved`,`replaced`,`corrected`,`memory_deleted`} para `contradiction`. Como máximo un caso abierto por (`kind`,`cause_code`,`memory_id`) y, en `contradiction` y en el caso mecánico `duplicate`, uno por par sin orden (`memory_id`,`second_memory_id`). Un caso `approval` abierto por causa `unconfirmed_decision`, `confirmed_decision_change`, `global_scope` o `voluntary_proposal` impide crear otro de la misma causa sobre la misma memoria mientras siga abierto (§5, §15). En `contradiction` y en `duplicate`, `memory_id` y `second_memory_id` son obligatorios y distintas; `reason` es el motivo declarado por el cliente. `proposed_change` y `reason` pasan por el filtro de secretos. `missing_fields` lista los campos esperados ausentes en `incomplete_memory`. Cerrar un caso exige `resolution_reason` y registra `resolved_by_*` y `resolved_at`, salvo el cierre por borrado (`memory_deleted`), que conserva solo ids, fechas, `kind`, `cause_code` y actor (§14). Los casos de una memoria borrada no se eliminan: los que estaban abiertos quedan cerrados con `resolution='memory_deleted'` y conservan solo ids, `kind`, `cause_code`, fechas y actor; los que ya estaban cerrados antes conservan su `resolution`, fecha y quién los resolvió, y solo pierden su texto (§14). |
| `user_confirmations` | `memory_id` opcional, `memory_version` obligatoria si se refiere a una memoria, `case_id` opcional, `project_id` opcional, `location_id` opcional, `action`, `person_id`, `device_id`, `captured_at` | Inmutable. Solo la escribe `TrustedClientPort` (§16). La confirmación se aplica a esa versión exacta. `action` en {`approve_decision`,`approve_memory`,`approve_change`,`confirm_global`,`confirm_project_link`,`delete`,`resolve`}; no se admite `select` porque una elección ajena no confirma (§16). *(propuesta)* En `confirm_project_link`, `project_id` y `location_id` son obligatorios y dicen qué proyecto y qué ubicación se confirmaron. |
| `deletion_marks` | `memory_id`, `memory_type`, `scope`, `project_id`, `origin_project_id`, `created_at`, `created_by_actor_kind`, `created_by_person_id`, `created_by_agent_id`, `created_by_device_id`, `last_status`, `provenance_level`, `authority`, `version_count`, `valid_from`, `valid_until`, `replaced_memory_ids`, `replacing_memory_ids`, `deleted_at`, `deleted_by_person_id`, `deleted_by_device_id`, `reason_code` | **Registro permanente de borrado, inmutable.** Sin contenido, pista de recuperación, texto de evidencia, nombres de entidades, `topic_key` ni huellas: el borrado definitivo debe hacerlos irrecuperables (§14). `reason_code` es una lista fija (`incorrect`, `sensitive_data`, `no_longer_useful`, `duplicate`, `other`), nunca texto libre. Una sola marca por memoria. Impide reutilizar el identificador. Ninguna operación de esta etapa la elimina. |

Tablas auxiliares *(propuesta)*:

| Tabla | Para qué | Invariante |
|---|---|---|
| `idempotency_keys` | Clave de idempotencia en escrituras (§15) | `key` única. Guarda `operation`, huella de la petición y resultado, todo bajo el filtro de secretos. Al borrar una memoria, las claves de operaciones que la referencian se conservan reducidas a `key` y `operation`, sin resultado ni huella (§14). La huella se calcula sobre el contenido ya filtrado, nunca sobre el valor de un secreto. Una escritura rechazada (`secret_rejected`, `invalid_input`, `forbidden`, `version_conflict`) no guarda clave: el reintento se evalúa de nuevo. Mismo clave y misma huella devuelve el resultado original; distinta huella devuelve `idempotency_conflict`. En `delete` no se guarda huella: la misma clave devuelve el resultado almacenado sin comparar huellas. |
| `code_state_files` | Estado del código por archivo (§9) | Una fila por archivo relevante de la versión: `memory_version_id`, `file_path`, `fingerprint`. `file_path` es relativo al `worktree_path` de la memoria y pasa el filtro de secretos (§9). El commit y el indicador de cambios sin confirmar se guardan en la versión y son informativos. Al borrar una memoria se eliminan sus filas (§14). |
| `text_index` (FTS5) | Búsqueda por texto (§12) | Derivada y reconstruible; nunca es la fuente de verdad. |

**Inmutabilidad y versiones.** Toda versión es inmutable y ninguna operación de proceso elimina una memoria: ni la curación, ni el vencimiento, ni el reemplazo, ni el duplicado, ni la marca de preliminar, ni el rechazo de una propuesta. Solo `delete`, autorizado por el usuario, borra datos de una memoria y deja su registro permanente (§14). `update` inserta una versión nueva y avanza `current_version` cuando cambia un campo versionado: `content`, `retrieval_cue`, `relevance`, `memory_type`, `source`, `epistemic_status`, `provenance_level`, `valid_from`, `valid_until`, `topic_key` o `scope_component`. Todo campo versionado conserva su valor anterior en la versión inmutable y se ve en `history`. No crean versión añadir o corregir evidencia, entidades o relaciones: se escriben en sus tablas con `added_at_version` o `version_added` igual a la versión vigente, sin cambiar `current_version` ni la confirmación de esa versión (§5, §6).

**Trazabilidad de campos mutables de `memories`** *(propuesta)*:

| Campo | Dónde vive el cambio | Cómo se traza |
|---|---|---|
| `topic_key` | `memory_versions` (espejo en `memories`) | Versión nueva y `history`; conserva la clave anterior |
| `scope_component` | `memory_versions` (espejo en `memories`) | Versión nueva y `history`; conserva el componente anterior |
| `memory_type` | `memory_versions` | Versión nueva y `history` |
| `scope` | `memories` | Caso `approval` (`global_scope`) y confirmación en `user_confirmations` (`confirm_global`); no cambia sin aprobación |
| `proposal_state` | `memories` | Caso `approval` abierto, cerrado con `approved`/`rejected`, o `cause_gone` al absorber al aprobar; solo para candidatas de contenido nuevo; `history` lo muestra |
| `decision_confirmation` | `memories` | Caso `approval` (`unconfirmed_decision`), confirmación en `user_confirmations` y resolución del caso |
| `status` | `memories` | Versión nueva al completar (preliminary→active), relación `supersedes` con `valid_until` (superseded) y tiempo (expired); casos y `history` |
| `valid_until` | `memories` y `memory_versions` | El cierre por reemplazo vive en `memories` y se ve en `get` y en la relación `supersedes`; `history` muestra el `valid_until` original de cada versión inmutable; la anulación restaura el original de la versión (§10, §14) |
| `authority` | Derivado | Se calcula de la versión y sus confirmaciones (§5); no se almacena como entrada |

Ningún cambio de estos campos queda sin rastro: si no cambia la versión, lo registra un caso, una confirmación o una relación.

## 4. Tres ejes separados (C4)

Nunca se mezclan: `status` dice el ciclo de vida, `epistemic_status` cuánto respalda la evidencia al contenido y `provenance_level` cómo llegó la afirmación del usuario. `provenance_level` es de cada versión (§3).

| `status` | Significado |
|---|---|
| `preliminary` | Guardada con algún campo esperado ausente; se entrega etiquetada |
| `active` | Completa y vigente |
| `superseded` | Reemplazada por otra memoria; solo sale si el usuario aprueba un caso `succession` o si se anula el reemplazo programado antes de su inicio (§4, §14). No es editable: `update` devuelve `version_conflict`, también en la ventana programada |
| `expired` | Reflejo de `valid_until` en el pasado |

*(propuesta)* La vigencia se calcula en cada consulta con `valid_until`; el `status='expired'` almacenado es solo un reflejo y ninguna consulta depende de que la curación haya corrido (§10). Una memoria borrada no tiene estado: solo queda una marca de borrado sin contenido (§14).

*(propuesta)* Una candidata de reemplazo de contenido nuevo tiene su `status` calculado como cualquier memoria (por ejemplo `preliminary` o `active`), pero no es vigente mientras su `proposal_state` sea `pending_approval` o `rejected`; pasa a ser vigente cuando `proposal_state='approved'` y la memoria reemplazada pasa a `superseded`. Una memoria existente usada como `replacement_id` no es candidata y conserva su `status` y su `proposal_state`.

Una memoria `superseded` no es editable: `update` devuelve `version_conflict`, también durante la ventana programada de un reemplazo con inicio futuro. El `valid_from` de una memoria que reemplaza a otra no puede cambiar: `update` devuelve `invalid_input`. Una candidata de contenido nuevo no es editable mientras su `proposal_state` sea `pending_approval`: `update` devuelve `version_conflict`, así que lo que el usuario aprueba es lo que vio.

| `epistemic_status` | Significado |
|---|---|
| `verified_fact` | Hecho verificado con evidencia comprobable para esa versión (§6) |
| `observation` | Observación |
| `inference` | Inferencia |
| `hypothesis` | Hipótesis |
| `recommendation` | Recomendación |

| `provenance_level` (origen) | Término en `descripcion.md` | Significado | Quién puede originarlo |
|---|---|---|---|
| `selected` | *elegida* | El usuario confirmó expresamente en la confirmación propia de Mnemora (comando de terminal en la etapa 1 o diálogo en la etapa 2) | Usuario mediante cliente de confianza, por la vía de confirmación de Mnemora. Una elección en la pregunta de otra herramienta nunca produce `selected` |
| `cited` | *citada* | Existe el mensaje original del usuario, que un agente interpretó, o su elección en la pregunta de otra herramienta | Usuario mediante cliente de confianza, que aporta el mensaje o la elección original como prueba |
| `declared` | *declarada* | Solo lo afirma el agente o el cliente | Agente, o cliente de confianza sin cita |

*(propuesta)* El nivel de origen de una versión es inmutable (§3, §5). Cuando el usuario confirma esa versión exacta, las operaciones devuelven el **nivel efectivo** `selected` y `authority` `user_confirmed`; `history` muestra el nivel de origen y la confirmación. En la etapa 1 una confirmación nunca se retira: solo desaparece con la memoria cuando se borra; una versión nueva empieza con su propio nivel de origen.

*(propuesta)* Tipo conceptual (`memory_type`): `episodic`, `semantic`, `procedural`, `decision`, `state`. La memoria de trabajo queda fuera de la etapa 1.

*(propuesta)* Transiciones de `status`:

| Desde | Hasta | Quién (`actor_kind`) | Condición |
|---|---|---|---|
| (nueva) | `preliminary` | `mnemora` | `save` con algún campo esperado ausente (§15) |
| (nueva) | `active` | `mnemora` | `save` completa |
| `preliminary` | `active` | `person` o `agent` | `update` completa los campos faltantes; si es una decisión, abre su caso de confirmación y queda etiquetada `no confirmada` (§5) |
| `active`, `preliminary` | `superseded` | `person`; `agent` sobre memoria no confirmada; `agent` sobre decisión confirmada solo propone (caso `approval`) | `supersede` con una memoria nueva o una `replacement_id` existente del mismo proyecto o ambas globales; fija `valid_until` (§10) |
| `active`, `preliminary` | `expired` | `mnemora` | Reflejo de `valid_until` anterior al instante actual; no cambia la vigencia |
| `expired` | `active` | `mnemora` | Reflejo de `valid_until` corregido a futuro |
| `superseded` | `active` | `person` | Salida de `superseded`: `resolve` con `approved` de un caso `succession` inserta una versión nueva válida desde ahora; confirmada por esa respuesta si es decisión; o la anulación del reemplazo programado al borrar antes de su inicio restaura la vigencia original (§5, §14) |
| `superseded` | — | nadie | Sin `succession` aprobada ni anulación del reemplazo programado no hay salida |
| cualquier estado | (borrada) | `person` | `delete`; no es una transición de `status` (§14) |

## 5. Autoridad y propuestas (C5)

*(propuesta)* `authority` se calcula en el dominio para la versión vigente a partir del nivel efectivo de esa versión y de las confirmaciones del usuario sobre esa versión exacta. Nunca se acepta como entrada: si un cliente envía `authority`, la operación falla con `invalid_input`.

**Decisión confirmada** *(inmutabilidad)*: aprobar nunca reescribe una versión. La versión conserva su nivel de origen para siempre; una confirmación del usuario sobre esa versión exacta hace que las operaciones devuelvan el nivel efectivo `provenance_level='selected'` y `authority='user_confirmed'`. `history` muestra el nivel de origen y la confirmación. Aprobar un cambio o un reemplazo inserta una versión nueva con nivel de origen `selected` y su confirmación; nunca modifica una anterior.

| Condición sobre la versión vigente | `authority` |
|---|---|
| Confirmación del usuario sobre esa versión exacta (nivel efectivo `selected`), o nivel de origen `selected` | `user_confirmed` |
| Nivel de origen `cited` sin confirmación sobre esa versión | `user_cited` |
| Nivel de origen `declared` sin confirmación sobre esa versión | `agent_declared` |

**Decisión confirmada** *(descripción 9.1 y decisión confirmada para este borrador)*: una memoria es una decisión confirmada solo cuando es de tipo `decision` y el usuario respondió en la confirmación propia de Mnemora (el comando de terminal en la etapa 1; su diálogo en la etapa 2). Una elección hecha en la pregunta de otra herramienta se guarda como `cited`, nunca como `selected`, y abre el caso de confirmación como cualquier decisión no confirmada. Para `cited`, el cliente de confianza puede aportar el mensaje original o la elección como prueba. Lo que solo se cita o se declara permanece sin confirmar hasta que el usuario lo apruebe.

*(propuesta)* Toda memoria de tipo `decision` completa que no sea confirmada al guardarse o al pasar a ese tipo nace con `decision_confirmation='pending'` y abre un caso `approval` (`cause_code='unconfirmed_decision'`) sobre esa versión exacta. Una decisión en `preliminary` no puede confirmarse hasta estar completa: al completarse con `update` pasa a `active`, abre su caso de confirmación y queda etiquetada `no confirmada`; si la completa el usuario por `TrustedClientPort`, su confirmación acompaña a la versión nueva (§4). El usuario lo ve en `pending` y en el comando de terminal (§16), que muestra el contenido propuesto. Al aprobarlo por la vía propia de Mnemora, esa versión queda confirmada; las operaciones devuelven el nivel efectivo `selected` y su nivel de origen no cambia; `decision_confirmation='confirmed'`. Al rechazarlo, la memoria sigue sin confirmar, con `decision_confirmation='declined'`, etiquetada `no confirmada` en `search`, `get` y `pending`, con `authority` según su `provenance_level`, y no se vuelve a preguntar por esa versión. Una versión nueva vuelve a abrir caso si no está confirmada. Solo el usuario confirma; un agente no puede.

*(propuesta)* Reglas que impiden heredar autoridad:

- Una confirmación vale solo para la versión confirmada. Si la versión cambia, la nueva no hereda la confirmación.
- Si un agente cambia el contenido o el significado de una memoria `cited` o `selected` que no es una decisión confirmada, la versión nueva nace con `provenance_level='declared'`; nunca hereda `cited` ni `selected`. Excepción: si el único cambio de un agente es `topic_key` o `scope_component` en una memoria que no es una decisión confirmada, con `provenance_level` `cited` o `selected`, no cambia el significado y la versión nueva conserva ese nivel de procedencia (no se convierte en `declared`); `authority` se recalcula con ese nivel.
- Un cambio hecho por el usuario a través de `TrustedClientPort` incluye su confirmación expresa de la versión nueva: la versión nueva queda confirmada con `provenance_level='selected'` y su confirmación se registra para esa versión. Esa vía es la única que conserva la confirmación al cambiar la memoria; un cambio por cualquier otro actor nunca la conserva.
- Añadir o corregir evidencia no crea versión ni retira la confirmación de la versión vigente; solo reevalúa `verified_fact` (§6).
- En una memoria confirmada, `verified_fact` solo lo fija la evidencia comprobable de la versión; un agente no lo sube ni lo rebaja si la evidencia no cambia.
- Todo cambio de contenido crea una versión nueva y reevalúa `verified_fact` para esa versión (§6).
- Un agente no puede cambiar ningún campo de una decisión confirmada: ni `content`, `source`, `retrieval_cue`, `relevance`, `confidence`, `entities`, `memory_type`, `scope`, `valid_from`, `valid_until`, `epistemic_status`, `topic_key` ni `scope_component`. Propone el cambio en un caso `approval` y la memoria no cambia. La única escritura directa que un agente puede hacer sobre una decisión confirmada es añadir o corregir evidencia (§6).
- Un agente no puede llevar una memoria a `global` por `save` ni por `update`: propone; la memoria permanece en su proyecto con un caso `approval`.
- Un agente no puede reemplazar una memoria global con contenido nuevo: recibe `forbidden`; sí puede usar una `replacement_id` global existente (§15).
- Un agente no puede enviar `provenance_level` `selected` ni `cited`, ni en `save` ni en `update`: recibe `forbidden`. Un agente solo crea versiones `declared`.
- Ninguna operación de proceso borra una memoria (§14): la curación, el vencimiento, el reemplazo, el duplicado, la marca de preliminar y el rechazo de una propuesta conservan la memoria y su historial. Ninguna operación de un agente dispara un borrado.

*(propuesta)* Matriz de `actor_kind` por acción:

| Acción | `person` (cliente de confianza) | `agent` | `mnemora` |
|---|---|---|---|
| Crear memoria en su proyecto | Permitido | Permitido con origen `declared` | — |
| Crear memoria global | Permitido | Prohibido: propone con caso `approval`; queda en su proyecto | — |
| Modificar memoria no confirmada | Permitido | Permitido; nace `declared` si cambia contenido de una `cited` o `selected` | Reflejo de estado (`expired`, `preliminary`) |
| Modificar decisión confirmada | Permitido; la vía de `TrustedClientPort` conserva la confirmación en la versión nueva | Prohibido: propone con caso `approval`; la memoria no cambia | — |
| Reemplazar memoria no confirmada (`supersede`) | Permitido | Permitido, con historial; nunca por una memoria de otro proyecto; con contenido nuevo sobre una memoria global devuelve `forbidden`; sí puede usar una `replacement_id` global existente | — |
| Reemplazar decisión confirmada (`supersede`) | Permitido | Prohibido: propone con caso `approval`; la memoria no cambia | — |
| Proponer un reemplazo voluntario (`propose_only: true`, diferido a la etapa 4) | Permitido (diferido a la etapa 4) | Permitido sobre cualquier memoria en la etapa 4; candidata `pending_approval` y caso `approval`; la memoria no cambia | — |
| Marcar una contradicción (`link` con `relation_type='contradicts'` o `relationships` en `save`, con motivo) | Permitido | Permitido | — |
| Resolver caso `contradiction` entre memorias no confirmadas | Permitido | Permitido, con motivo y registro de quién lo hizo | — |
| Resolver caso `contradiction` en el que participa una decisión confirmada | Permitido | Prohibido (`forbidden`) | — |
| Llevar a `global` por `save` o `update` | Permitido con confirmación | Prohibido: propone con caso `approval` | — |
| Registrar `verified_fact` | Permitido con evidencia comprobable | Solo con evidencia comprobable; si no, se rebaja (§6) | — |
| Añadir evidencia | Permitido | Permitido; no crea versión, no retira confirmación, reevalúa `verified_fact`; no sube `authority` | — |
| Leer señales y ejecutar curación mecánica (`status` con `curate: true`) | Permitido; sin `path` cura todo | Permitido; no usa criterio, no resuelve casos; exige `path` (`invalid_input` en `path` si falta) | — |
| Enlazar memorias (`link`) | Permitido | Permitido | — |
| Resolver caso `approval` o `succession` | Permitido | Prohibido (`forbidden`) | — |
| Cerrar caso mecánico | Prohibido (`forbidden`) | Prohibido (`forbidden`) | Se cierra solo cuando desaparece la causa |
| Confirmar vínculo de proyecto, reubicación o duplicado | Permitido | Prohibido (`forbidden`) | — |
| Limpieza física (`status` con `cleanup: true`) | Permitido | Prohibido (`forbidden`) | — |
| Vista previa del borrado (`delete_preview`) | Permitido | Prohibido (`forbidden`) | — |
| Borrado definitivo | Permitido | Prohibido (`forbidden`) | — |

*(propuesta)* Propuestas y aprobación:

- Un cambio propuesto sobre una decisión confirmada crea un caso `approval` con `proposed_change`, `proposed_fields`, `proposed_for_memory_id` y `proposed_for_version`; la memoria no cambia.
- `supersede` acepta `replacement_id` (memoria existente) o el contenido de una memoria nueva. Un reemplazo propuesto por un agente sobre una decisión confirmada con el contenido de una memoria nueva crea, en una sola transacción, una memoria candidata con `proposal_state='pending_approval'`, `proposal_for_memory_id` y `proposal_for_version`, y UN solo caso `approval` (`cause_code='confirmed_decision_change'`), el del reemplazo; no se abre además un caso `unconfirmed_decision` para la candidata. Las candidatas con `pending_approval` existen solo para contenido nuevo. Si el reemplazo usa una `replacement_id` existente, no se crea candidata ni se escribe `proposal_state` en esa memoria: la propuesta es el caso `approval` (`confirmed_decision_change`), que guarda en `proposed_change` el id y la versión de la memoria de reemplazo; esa memoria sigue visible y sin cambios. *(propuesta)* Una decisión confirmada puede proponerse como `replacement_id`. Al rechazar esa propuesta, la memoria de reemplazo queda como estaba: `rejected` y `declined` se aplican solo a candidatas de contenido nuevo.
- *(propuesta)* El caso `approval` de un reemplazo guarda el id y la versión de la memoria propuesta, sea una candidata de contenido nuevo (`proposal_for_memory_id` y `proposal_for_version`) o una `replacement_id` existente (en `proposed_change`); al aprobar, esa memoria debe seguir en esa versión y ser la vigente, y si no, `resolve` devuelve `version_conflict` y el caso sigue abierto. Una candidata con `pending_approval` no es editable: `update` devuelve `version_conflict` (§4).
- Al aprobar un reemplazo que usa una `replacement_id` existente cuyo caso `unconfirmed_decision` sigue abierto, ese caso se absorbe en el caso del reemplazo: queda cerrado con `resolution='cause_gone'` y el caso del reemplazo lo sustituye. En la misma transacción se confirma la versión exacta registrada de esa memoria, sin insertar versión nueva: `provenance_level='selected'`, `authority='user_confirmed'` y su confirmación, como al aprobar un caso `unconfirmed_decision`; si ya estaba confirmada, nada cambia. Si la memoria no es una decisión, recibe la confirmación del usuario de esa versión (`approve_memory`). Proponer el reemplazo no absorbe ni cierra ningún caso. Los demás casos abiertos de esa `replacement_id` (por ejemplo `contradiction`, `mechanical` o de otra causa) nunca se absorben: siguen abiertos, la siguen, y se muestran al usuario antes de aprobar (§3, §12).
- Al hacer `supersede` directo, el caso `unconfirmed_decision` abierto de la memoria reemplazada se cierra con `resolution='cause_gone'`; los demás casos abiertos de esa memoria no se cierran y siguen abiertos (§13).
- Si ya existe un caso `approval` abierto de la misma causa sobre la misma memoria (`confirmed_decision_change`, `global_scope` o `voluntary_proposal`), un segundo `update` o `supersede` no crea ni escribe nada y devuelve `proposal_exists` con `open_case_id`; el agente sabe que su propuesta no quedó guardada.
- Un agente que trabaja con el usuario puede reemplazar directamente una memoria no confirmada; si lo hace mientras hay una propuesta abierta sobre ella, la propuesta necesita revisión otra vez porque cambió la versión o el estado, no desaparece y el caso sigue abierto (T134).
- `resolve` con `approved` exige que `expected_version` coincida con `proposed_for_version` y con la versión actual confirmada. Si cambió, devuelve `version_conflict`, el caso sigue abierto y el cambio debe revisarse de nuevo. En un reemplazo con `replacement_id`, `resolve` con `approved` exige además que la versión de la memoria de reemplazo coincida con la guardada en el caso; si cambió, devuelve `version_conflict`. En un reemplazo de contenido nuevo, la candidata debe seguir en la versión propuesta; si no, `version_conflict`. Si la candidata tiene su propio `valid_until` ya pasado, `resolve` devuelve `version_conflict` y el caso sigue abierto.
- Aprobar cualquier propuesta de cambio o de reemplazo cuyo objetivo ya no esté vigente (por ejemplo porque ya fue reemplazado) devuelve `version_conflict` aunque `expected_version` coincida. El caso sigue abierto para que el usuario lo rechace o se rehaga.
- Aprobar un caso `unconfirmed_decision` confirma la versión propuesta: `provenance_level='selected'`, `decision_confirmation='confirmed'` y confirmación del usuario para esa versión. Rechazarlo deja la memoria sin confirmar con `decision_confirmation='declined'` y sin nuevo caso para esa versión (§17).
- Al aprobar un cambio se inserta una versión nueva con `provenance_level='selected'` y confirmación del usuario; la versión nueva aplica exactamente los valores propuestos que se mostraron al usuario, sin que el contenido pueda alterar otros campos. Al aprobar un reemplazo de contenido nuevo, la candidata pasa a `proposal_state='approved'`, `provenance_level='selected'` y autoridad `user_confirmed`; como las versiones son inmutables, la aprobación inserta una versión nueva con ese nivel y su confirmación, que conserva la evidencia y las entidades de la candidata, y su vigencia empieza en el instante de la aprobación o en su `valid_from` explícito si es posterior. La reemplazada pasa a `superseded` con `valid_until` fijado, nunca de forma retroactiva: se cierra en el momento posterior entre el inicio del reemplazo y el instante de la aprobación, porque hasta que el usuario aprueba la decisión confirmada estaba vigente; si la reemplazada tiene su propio fin anterior V, el cierre conserva V y nunca lo amplía, y entre V y el inicio puede no haber ninguna memoria vigente. Esto difiere de un `supersede` directo, que conserva la regla general de §10. Al aprobar un reemplazo con `replacement_id` existente, esa memoria queda como reemplazo y la reemplazada pasa a `superseded` por las mismas reglas, sin crear candidata; la `replacement_id` se confirma sobre su versión registrada sin versión nueva (§5).
- Al borrar una memoria, los casos abiertos de otra memoria cuya propuesta la nombra se cierran con `memory_deleted` y esa otra memoria no cambia; una candidata de contenido nuevo propuesta para la memoria borrada queda `rejected`, se conserva y se muestra en la lista de memorias enlazadas (§14).
- Al rechazar un reemplazo, la memoria confirmada queda intacta. Si el reemplazo era contenido nuevo, la candidata queda `proposal_state='rejected'`, `decision_confirmation='declined'`, nunca vigente, fuera de la búsqueda por omisión y sin nueva pregunta para esa versión; la candidata no se borra (§14). Si el reemplazo usaba una `replacement_id` existente, esa memoria queda sin cambios y sigue visible; `rejected` y `declined` se aplican solo a candidatas de contenido nuevo.
- Al rechazar un cambio, el cambio propuesto se descarta y la memoria confirmada queda intacta.
- Un caso `succession` se abre al borrar una memoria que era el reemplazo aplicado de otra que sigue `superseded` (cualquier tipo; no para candidatas pendientes ni rechazadas); `memory_id` es la memoria anterior. Solo el usuario lo resuelve: `approved` la restaura insertando una versión nueva válida desde ahora, de nuevo `active` y confirmada por esa respuesta si es una decisión; `rejected` la deja `superseded` (§14, §4). Si el reemplazo estaba programado y se borra antes de su inicio, no se abre `succession`: el reemplazo se anula y la anterior recupera su vigencia original (§14).
- Un `save` del usuario por `TrustedClientPort` cuyo contenido es duplicado exacto de una memoria existente no crea memoria: devuelve `duplicate_of` y registra la confirmación sobre la memoria y versión existentes: `approve_decision` si es una decisión, `approve_memory` si no (§11).
- Un `save` o `update` directo del usuario con `scope='global'` por `TrustedClientPort` lleva su propia confirmación `confirm_global`; no requiere un caso de aprobación.
- Aprobar `global_scope`: la misma memoria (`memory_id` igual) pasa a `scope='global'` con `project_id` nulo y conserva el proyecto de origen en `origin_project_id`, que es procedencia y no se muestra a otros proyectos. Sus vínculos con entidades se trasladan a entidades globales por nombre y tipo. Las relaciones con memorias de su proyecto de origen no se muestran fuera de ese proyecto. Si existe un duplicado exacto entre las memorias globales vigentes (§11), se informa al usuario antes de aprobar y nunca se fusiona por sí mismo; al aprobar, la nueva queda global y el duplicado no cambia (§17).

**Decisión confirmada** *(cambio de memorias no confirmadas)*: el agente que trabaja con el usuario puede hacer `supersede` directamente sobre una memoria que el usuario no ha confirmado, conservando el historial; el curador (etapa 4) solo propone; una decisión confirmada nunca cambia sin el usuario. La matriz, §4 y §15 reflejan esta regla.

*(propuesta)* **Diferido hasta la etapa 4:** `supersede` con `propose_only: true` sobre cualquier memoria crea la candidata `pending_approval` y un caso `approval` sin cambiar la actual. La causa es `voluntary_proposal` solo cuando la memoria no está confirmada; sobre una decisión confirmada usa `confirmed_decision_change`, de modo que una acción nunca se archiva con dos causas. Sigue las reglas de las propuestas sobre decisiones confirmadas (resuelve el usuario, `proposal_exists`, visibilidad y rechazo). El modelo lo admite sin cambio incompatible.

*(propuesta)* Contradicciones:

- Mnemora no decide que dos memorias se contradicen: `save` y `search` devuelven memorias similares como candidatas. Cuando un cliente reconoce una contradicción, clara o dudosa, la marca siempre: `link` con `relation_type='contradicts'` y un `reason` obligatorio, también admitido en `relationships` de `save`. Se crea la relación y, en la misma transacción, un caso `contradiction` abierto por par sin orden de memorias (`memory_id` y `second_memory_id`); como máximo uno por par. Ambas memorias quedan como estaban.
- `search`, `get` y `pending` muestran la contradicción abierta (etiqueta `contradiction` con el par y el motivo).
- **Decisión confirmada** *(confirmada para este borrador)*: un `agent` o el usuario pueden resolver una contradicción entre memorias no confirmadas, siempre con motivo y registro de quién lo hizo; si participa una decisión confirmada, solo el usuario, aunque después esa decisión se haya reemplazado o haya caducado. El caso pertenece al proyecto de la memoria de proyecto cuando une una de proyecto con una global; otros proyectos no ven el caso, ni la etiqueta, ni la memoria de proyecto a través de la global. `contradicts` admite un par de proyecto con global; el caso resultante es del proyecto de la memoria de proyecto.
- Desenlaces de `resolve` para `contradiction`: `dissolved` (contextos distintos, sin conflicto real), `replaced` (una reemplaza a la otra; el reemplazo se hace por `supersede`), `corrected` (una era errónea y se corrigió por `update`). `memory_deleted` es reservado del núcleo al borrar una de las dos (§14).
- Reemplazar o corregir una de las memorias no cierra el caso por sí solo: el cierre exige `resolution_reason` y registra `resolved_by_actor_kind`, `resolved_by_person_id`, `resolved_by_agent_id` o `resolved_by_device_id` según corresponda, y `resolved_at`. El cierre queda visible en `history` de ambas memorias.

## 6. Evidencia comprobable (C6)

*(propuesta)* Clases de evidencia y quién asigna el origen:

| `kind` | Descripción | `origin` | Comprobable |
|---|---|---|---|
| `command_result` | Resultado de comando capturado por cliente de confianza desde el evento del harness | `trusted_client` | Sí: exige `command`, `exit_code`, `commit`, `captured_at` |
| `file_excerpt` | Fragmento literal de un archivo | `trusted_client` o `agent` | Sí: exige `file_path`, `commit`, `excerpt` y `fingerprint` que Mnemora recalcula sobre el archivo actual en la carpeta de trabajo; el commit es informativo (§9) |
| `url` | Referencia a una URL, con `source_name`, `source_version` y `retrieved_at` opcionales; extracto breve, nunca la documentación completa | `agent` o `trusted_client` | Nunca |
| `report` | Informe de un agente | `agent` | Nunca |
| `uncaptured_command` | Comando no capturado por cliente de confianza, incluido un `command_result` que llega por la vía de agente | `agent` | Nunca |

- `origin` lo asigna el núcleo y no se acepta como entrada. Un `command_result` que no llega por `TrustedClientPort` se guarda como `uncaptured_command`.
- Una URL, un informe o un comando no capturado respaldan como máximo `observation`.
- Una confirmación del usuario prueba una decisión, no un hecho técnico: no respalda `verified_fact`.
- **Límite honesto:** Mnemora comprueba que la evidencia existe y coincide; no comprueba que demuestre lógicamente el contenido.
- Si se pide `verified_fact` sin evidencia comprobable para esa versión, se guarda rebajado y la respuesta lo declara en `epistemic_status_lowered`: `observation` si hay alguna evidencia no comprobable y `inference` si no hay evidencia.
- Todo `update` que cambie contenido crea una versión nueva y reevalúa `verified_fact` para esa versión: si no tiene evidencia comprobable, se rebaja y la respuesta lo declara.
- Añadir o corregir evidencia no crea versión (§3). Si la versión declara `verified_fact`, se reevalúa contra la evidencia comprobable y, si no queda ninguna, se rebaja a `observation` o `inference` con `epistemic_status_lowered`; eso vale también para una decisión confirmada, cuya confirmación no se retira. Añadir evidencia no sube por sí solo `observation`, `inference` ni `hypothesis` a `verified_fact`: para eso hace falta un `update` que lo pida y evidencia comprobable.

## 7. Filtro de secretos (C7)

*(propuesta)*

- Se ejecuta antes de cualquier escritura sobre todo campo de texto libre: `content`, `retrieval_cue`, `relevance`, `source`, extracto y comando de evidencia, nombres y alias de entidades, `scope_component`, `topic_key`, `proposed_change`, resultado guardado de idempotencia, registros e índice de texto.
- **Decisión confirmada** *(2026-12-30)*. La ruta resuelta, el common dir de Git, el remoto normalizado y la ruta del worktree no se enmascaran ni se marcan: si el filtro de secretos encuentra un secreto en alguno, `save` con esa ruta, `status` con ella y `confirm_project_link` se rechazan con `invalid_input` en `path` y los marcadores en `secret_markers` de los datos, nunca el valor, y no escriben nada (§8).
- Un secreto detectado se sustituye por una marca tipada `[secret:<kind>]`; los tipos iniciales son `api_key`, `token`, `private_key`, `password` y `connection_string`.
- La respuesta informa `{field, kind}` y nunca el valor; los registros tampoco guardan el valor.
- **Decisión confirmada.** Se reemplaza el secreto detectado y se conserva el resto. La memoria se rechaza con `secret_rejected` solo si tras filtrar no queda nada útil.
- **Decisión confirmada.** Ante la duda, oculta lo que sigue a un nombre de credencial con asignación, y se acepta el coste de que una palabra inocente quede oculta y el resto de la memoria se conserve.
- *(propuesta)* Lo que no puede ser un secreto, como tipos, variables, cantidades y prosa ordinaria, se queda. Los límites conocidos de esta política se enumeran en la documentación del código del detector.
- **Límite honesto:** la detección por patrones puede no detectar un secreto y puede marcar texto inocente. Es un filtro, no una garantía. Una lista blanca local de falsos positivos, si existe, solo la edita el usuario (§ Pendientes de resolver con pruebas).

## 8. Identidad de proyecto (C8)

*(propuesta)* Regla adoptada en este borrador; cubre la antigua pregunta sobre carpetas sin Git, movimientos y clones.

| Regla | Comportamiento |
|---|---|
| Identificador | Lo genera Mnemora siempre; nunca la ruta ni el nombre de carpeta |
| Ubicaciones *(propuesta)* | Un proyecto tiene una o más ubicaciones en `project_locations`. La primera vez que se usa una carpeta se crea el proyecto y su primera ubicación; confirmar un clon o una carpeta movida AÑADE una ubicación al mismo proyecto. Las ubicaciones solo se añaden: la antigua y la nueva resuelven al mismo `project_id` |
| Repositorio Git | Se vincula por su common dir de Git; los worktrees comparten `project_id` y cada memoria registra el worktree de origen |
| Remoto | El remoto normalizado es solo indicio |
| Clon | Un clon se ofrece como posible coincidencia; el usuario confirma y nunca se une automáticamente |
| Carpeta sin Git | Se registra por ruta absoluta |
| Proyecto movido | Tras confirmación del usuario se añade una ubicación al mismo proyecto; la carpeta antigua sigue resolviendo a él |
| Remoto cambiado *(propuesta)* | Si el remoto normalizado actual de una ubicación conocida difiere del guardado, no se resuelve en silencio: otra cosa puede ocupar la carpeta ahora y `status` devuelve `possible_match`. Si el usuario lo confirma, se añade una fila de ubicación con el remoto nuevo. La fila más reciente de un common dir es la que se compara. Límite honesto: si no hay remoto en ninguno de los dos lados, no hay nada que comparar |
| Resolución | `status` con `path` devuelve `linked`, `new` o `possible_match` con candidato y `match_token`; `confirm_project_link` exige `actor_kind='person'` y deja su fila en `user_confirmations` con `project_id` y `location_id` |
| Ruta con secreto *(propuesta)* | La ruta identifica la ubicación, así que nunca se guarda ni se compara enmascarada: si el filtro de secretos encuentra un secreto en la ruta resuelta, en el common dir de Git, en el remoto normalizado o en la ruta del worktree, `save` con esa ruta, `status` con ella y `confirm_project_link` la rechazan con `invalid_input` en `path` y los marcadores en `secret_markers` de los datos, nunca el valor, y no escriben nada. Enmascararla mezclaría proyectos distintos bajo la misma ruta marcada. |

## 9. Estado del código a nivel de archivo (C9)

*(propuesta)* Cuando una memoria se apoya en código, se registran al guardar, actualizar, reemplazar o aprobar la huella de cada archivo relevante, el commit y si había cambios sin confirmar. La comprobación recalcula la huella.

| Resultado | Significado | Cuándo |
|---|---|---|
| `match` | Coincide (`coincide`) | La huella del archivo coincide; el commit es informativo y no decide |
| `changed` | Cambió (`cambió`) | La huella del archivo no coincide |
| `unchecked` | Sin comprobar (`sin comprobar`) | Falta huella, archivos o acceso al repositorio; cualquier información incompleta da `unchecked` |

Cada resultado `unchecked` lleva un motivo en `reason_code`: `no_fingerprint` (la versión no guardó huella para ese archivo), `file_missing` (el archivo no existe en la carpeta de trabajo), `file_unreadable` (no se pudo leer, no es un archivo regular, es un enlace simbólico o supera el límite de tamaño) o `no_worktree` (la memoria no tiene `worktree_path`).

Un cambio significa «revísala», no «es falsa». Un commit distinto con el mismo contenido da `match`. La comprobación es por archivo; la precisión por símbolo es de una etapa posterior. `get` devuelve el resultado por archivo.

- **Rutas.** `file_path` es relativo al `worktree_path` de la memoria y debe quedar dentro de él; pasa el filtro de secretos (§7), nunca sigue enlaces simbólicos y usa el mismo límite de tamaño que la lectura de evidencia: 4 MiB (`evidenceMaxFileBytes = 4 << 20`, en `internal/app/evidence.go`). Toda ruta rechazada al escribir —absoluta, que escapa del `worktree_path`, con un secreto, o un archivo ausente, ilegible, enlace simbólico o mayor de 4 MiB— da `invalid_input` en `file_path` y no escribe nada; si la ruta lleva un secreto, la respuesta informa además sus marcadores en `secret_markers`, nunca el valor (misma regla que la fila «Ruta con secreto» de §8). Mnemora calcula la huella (SHA-256 en hexadecimal minúscula de los bytes del archivo); el cliente nunca la aporta.
- **Git solo al escribir.** El commit y el indicador de cambios sin confirmar se leen al escribir la versión, con el inspector de repositorio; `get` nunca ejecuta Git.
- **Carpeta sin Git.** Una carpeta sin Git también da `match` o `changed`, porque la huella no necesita Git; el commit y el indicador de cambios sin confirmar quedan ausentes.
- **Versiones.** Un `update` sin `code_state` conserva los archivos y las huellas de la versión anterior sin cambios; con `code_state` los sustituye por los recién calculados. `supersede` y las aprobaciones que insertan versión nueva registran el estado del código de la versión nueva; un `update` que solo añade evidencia no cambia el estado del código.

## 10. Tiempo (C10)

*(propuesta)*

- Tiempo de validez: `valid_from` y `valid_until`. Tiempo de registro: `created_at` y las versiones.
- `search` consulta por defecto memorias vigentes en el instante actual. La vigencia se calcula en la consulta: `valid_from` menor o igual que el instante y `valid_until` nulo o mayor que el instante. No depende de que la curación haya corrido; `status='expired'` es solo reflejo (§4).
- `supersede` cierra la validez: fija el `valid_until` de la memoria reemplazada al `valid_from` de la nueva.
- **Decisión confirmada** *(usuario, 2027-01-01)*. Si la memoria nueva empezó antes o a la vez que la reemplazada, la reemplazada termina en el momento del reemplazo: su `valid_until` es el instante del reemplazo, no el `valid_from` de la nueva. Las consultas para fechas anteriores al reemplazo muestran ambas memorias.
- **Decisión confirmada** *(usuario, 2027-01-01)*. Si la memoria nueva empieza en una fecha futura, hasta ese día la búsqueda normal devuelve la anterior, marcada como con reemplazo programado; ese día aparece la nueva. La anterior sigue vigente hasta su `valid_until` cerrado, así que cuenta en la búsqueda, en la detección de duplicados, en las memorias parecidas y en `topic_matches`; el recorrido de relaciones, fuera del núcleo, la excluye (límite conocido). Si el reemplazo programado se anula, o se borra la memoria nueva antes de empezar, el reemplazo queda anulado y la anterior recupera su vigencia original, conservada en su versión inmutable; el rastro queda solo en el registro de borrado (`replaced_memory_ids`/`replacing_memory_ids`), legible en `history` de la borrada, y el `history` de la anterior muestra una entrada neutra con el id de la borrada (§14).
- *(propuesta)* Al aprobar un reemplazo de contenido nuevo, la vigencia de la nueva empieza en el instante de la aprobación o en su `valid_from` explícito si es posterior; con una `replacement_id` existente, esa memoria conserva su `valid_from` sin cambios. En ambos casos la anterior se cierra en el momento posterior entre el inicio del reemplazo y el instante de la aprobación, nunca de forma retroactiva, porque hasta que el usuario aprueba la decisión confirmada estaba vigente. Si la anterior tiene su propio fin anterior V, el cierre conserva V y nunca lo amplía; entre V y el inicio puede no haber ninguna memoria vigente. Un `supersede` directo conserva la regla general de esta sección.
- `as_of` devuelve las memorias cuya validez contiene esa fecha: la reemplazada aparece hasta el fin de su validez, etiquetada `superseded`; desde el inicio de la nueva aparece la nueva, y si la nueva empezó antes o a la vez que la reemplazada, las fechas anteriores al reemplazo muestran ambas. Sin `as_of`, la reemplazada no se devuelve, salvo que su reemplazo empiece en una fecha futura: hasta ese día se sigue devolviendo la anterior, marcada como con reemplazo programado.
- **Decisión confirmada.** Una memoria caduca solo si tiene `valid_until`, nunca por antigüedad ni por tipo. Una decisión antigua con validez vigente se sigue devolviendo.
- Si `valid_from` falta, se usa `created_at`.

## 11. Duplicados y candidatos (C11)

*(propuesta)* Normalización de contenido: recortar extremos, unir espacios repetidos, minúsculas y forma Unicode NFC.

| Caso | Comportamiento |
|---|---|
| Duplicado exacto | Mismo contenido normalizado, mismo `memory_type`, mismo `scope` y mismo `scope_component`; solo dentro del mismo proyecto o entre memorias globales ambas; solo contra memorias vigentes en el instante actual (no las vencidas ni las reemplazadas cuyo reemplazo ya empezó; la anterior de un reemplazo programado sigue vigente hasta su `valid_until` y cuenta) |
| Duplicado exacto encontrado | No crea otra memoria; añade la evidencia a la existente y devuelve `duplicate_of`. Nunca revela ni adjunta contenido de otro proyecto |
| Confirmación del usuario sobre un duplicado exacto | Un `save` del usuario por `TrustedClientPort` cuyo contenido es duplicado exacto no crea memoria: devuelve `duplicate_of` y registra la confirmación sobre la versión existente (`approve_decision` si es una decisión, `approve_memory` si no) |
| Añadir evidencia a una memoria existente | No cambia `provenance_level` ni eleva `authority` |
| Memoria parecida según la búsqueda por texto | Se devuelve en `candidates` y nunca se fusiona; el cliente juzga y los dudosos pasan a `pending`, como `contradiction` si los marca (§5) |

### 11.1. Tema compartido: `topic_key`

**Decisión confirmada.** `topic_key` es una etiqueta estable opcional que dice que varias memorias tratan el mismo tema. Si ya existe una memoria con esa clave, Mnemora avisa y la muestra, pero nunca la modifica por sí sola.

*(propuesta)*

- La aporta el agente, es opcional y no es única: identifica un tema, no una memoria. Su ausencia no hace preliminar la memoria. Se normaliza (minúsculas, sin acentos, guiones y barra como separador; por ejemplo `base-de-datos/motor`). Pasa el filtro de secretos (§7).
- `save` guarda la memoria como siempre (solo se rechaza si falta `content`, `scope` o `source`) y devuelve `topic_matches`: memorias vigentes con la misma clave del mismo proyecto, más las globales; nunca revela memorias de otros proyectos.
- Con `topic_matches`, el agente decide: `supersede`, `update` la existente, marcar `contradicts` (§5) o conservar ambas. Una decisión confirmada mantiene su protección: un agente solo puede proponer (§5).
- Varias memorias vigentes con la misma clave son una señal de curación, no un caso ni un error (§13).
- `search` puede filtrar por `topic_key` y el índice breve lo muestra. El cambio de `topic_key` sigue los mismos límites de autoridad que los demás campos, crea una versión nueva y `history` muestra la clave anterior y la nueva. Al hacer `supersede`, la memoria nueva conserva la clave salvo que se indique otra.
- No se guarda en el registro de borrado (`deletion_marks`) porque puede describir el contenido borrado (§14).

## 12. Búsqueda por texto (C12)

*(propuesta)*

- Mecanismo previsto: SQLite FTS5. La tokenización exacta queda pendiente de pruebas (candidatos: `unicode61` con `remove_diacritics 2` y separación de identificadores).
- Debe encontrar en español y en inglés, sin distinguir acentos, y también identificadores de código exactos.
- Coincidencia: `search` devuelve las memorias que comparten **cualquier** término de la consulta (disyunción), ordenadas por relevancia (bm25, con el `memory_id` como desempate determinista); coincidir con más términos suele subir la relevancia, pero no es una garantía estricta (también pesan la rareza del término, su frecuencia y la longitud del texto). Los operadores que escriba el cliente (`OR`, `AND`, `NOT`, `NEAR`, comillas, `*`) se leen como texto literal, nunca como sintaxis FTS5. La búsqueda de memorias parecidas de §11 sigue exigiendo **todos** los términos: con disyunción casi cualquier texto largo se marcaría como parecido.
- Filtros aplicados antes de ordenar: proyecto, global, vigencia calculada (§10), estado y `topic_key` opcional (§11.1). Por omisión excluye las reemplazadas (§10: las que ya terminaron por un reemplazo aplicado) y las propuestas con `proposal_state` en {`pending_approval`,`rejected`}; el resto (`none` y `approved`) se devuelve con normalidad. La anterior de un reemplazo programado no ha terminado y se devuelve etiquetada `scheduled_replacement`. Con `as_of` aparecen las reemplazadas que estaban vigentes en esa fecha, etiquetadas `superseded`. Con `include_proposals` aparecen también las propuestas etiquetadas `pending_approval` o `rejected` y con su `proposal_for_memory_id`.
- `limit` es opcional: por omisión 20 y máximo 100; fuera de rango devuelve `invalid_input` (§15).
- Resultado: índice breve con `memory_id`, `retrieval_cue`, `memory_type`, `topic_key` si existe, `status`, `provenance_level`, `valid_from`, `valid_until`, etiqueta de preliminar, etiqueta `no confirmada` cuando `decision_confirmation` es `pending` o `declined`, `pending_proposal` cuando la memoria confirmada tiene una propuesta abierta, etiqueta `scheduled_replacement` cuando la memoria tiene un reemplazo con `valid_from` futuro (§10) y `contradiction` cuando participa en una contradicción abierta (§5), con el par y el motivo. El detalle llega con `get`.
- Las memorias preliminares se devuelven etiquetadas como preliminares.

## 13. Curación mecánica (C13)

*(propuesta)* Sin modelo generativo. Se ejecuta al final de cada escritura que deja una memoria en vigor (`save`, `update`, `supersede`, aprobaciones y restauración) y en `status` con `curate: true`.

| Causa (`cause_code`) | Detección | Caso | Cierre |
|---|---|---|---|
| `duplicate` | Dos memorias vigentes del mismo proyecto o ambas globales, mismo componente, contenido normalizado, tipo y ámbito iguales. Se detecta al final de toda escritura que deja una memoria en vigor: `update`, `supersede`, aprobaciones y restauración, además de `save` y `global_scope`. Nunca entre una memoria y su propio reemplazo programado, ni para candidatas que no están en vigor. | Caso mecánico; uno por par sin orden (`memory_id`, `second_memory_id`) | Cuando dejan de ser duplicadas o cuando la memoria deja de estar en vigor (`cause_gone`) |
| `broken_reference` | Relación, evidencia o caso abierto apunta a un destino inexistente. Los casos cerrados de memorias borradas y los casos `succession`, que citan una memoria borrada a propósito, no son referencias rotas. | Caso mecánico | Cuando se corrige o se elimina la referencia |
| `entity_missing` | Vínculo con una entidad inexistente | Caso mecánico | Cuando la entidad existe o el vínculo se corrige |
| `incomplete_memory` | Memoria en `preliminary` con campos esperados ausentes; el caso lista `missing_fields` | Caso mecánico | Se cierra al completarse la memoria o cuando la memoria deja de estar en vigor (`cause_gone`) |

- Como máximo un caso abierto por causa y sujeto, salvo `duplicate`, que es uno por par sin orden (`memory_id`, `second_memory_id`) como `contradiction` (§3). Un caso mecánico se cierra solo cuando desaparece la causa (`resolution='cause_gone'`, `actor_kind='mnemora'`); un cliente no puede resolverlo.
- La caducidad por tiempo no escribe nada: `incomplete_memory` y `duplicate` se cierran con `cause_gone` en la siguiente escritura que toca la memoria o en la siguiente curación; `pending` nunca escribe.
- Los casos de criterio (`contradiction`, `approval`, `succession`) nunca se cierran automáticamente, con excepciones que dejan registro: el cierre con `cause_gone` del caso `unconfirmed_decision` de la memoria reemplazada al hacer `supersede` directo, y el del caso `unconfirmed_decision` de la `replacement_id` existente absorbido al aprobar el reemplazo (§5); y el cierre por borrado de la memoria (`memory_deleted`, §14), que alcanza a sus casos abiertos y hace perder el texto a todos, cerrados o no; los ya cerrados conservan su resolución, fecha y quién los resolvió. Los demás casos abiertos nunca se absorben ni se cierran solos.
- La curación mecánica y las señales no usan criterio: cualquier actor, incluido `agent`, puede leer las señales y ejecutar la curación con `status` (`curate: true`); no resuelve casos de criterio. `status` con `curate: true` es idempotente por construcción (como máximo un caso abierto por causa y sujeto, en una transacción) y no necesita `idempotency_key`. Con `path` cura el proyecto vinculado y las memorias globales; si la ruta no está vinculada, solo las globales, y nunca crea un proyecto. Sin `path`, un `person` cura todo y un `agent` recibe `invalid_input` en `path`.
- Señales, no casos: `status` con `curate: true` devuelve en `signals` las memorias aisladas (vigentes sin entidades ni relaciones), las memorias con `entities` o `evidence` vacías y los `topic_key` compartidos por varias memorias vigentes del mismo proyecto o globales (§11.1). Cada memoria aparece una vez con su lista de motivos; los `topic_key` compartidos se listan por clave; cada lista devuelve como máximo 100 entradas en un orden estable e informa del total completo. Una memoria aislada es una señal, no un error, y no abre caso.
- La caducidad no abre caso: es un reflejo de `valid_until` (§10).

## 14. Borrado definitivo (C14)

**Decisión confirmada.** Ninguna memoria se borra salvo por autorización del usuario; aun así se conserva el registro del borrado y los datos esenciales. Solo `delete`, ejecutado por el usuario mediante cliente de confianza, elimina datos de una memoria. Ninguna otra operación —curación, vencimiento, reemplazo, duplicado, memoria preliminar, propuesta rechazada ni un agente— borra una memoria ni una de sus versiones. Un agente que llama a `delete`, a la vista previa o a la limpieza física recibe `forbidden`. Ninguna operación de un agente dispara un borrado.

**Decisión confirmada** *(usuario, 2027-01-01)*. Si un agente guarda otra vez el mismo texto después de un borrado, se guarda como memoria nueva: no queda rastro del texto borrado.

**Decisión confirmada** *(usuario, 2027-01-01)*. El motivo del borrado es una lista fija, sin texto libre: `incorrect`, `sensitive_data`, `no_longer_useful`, `duplicate`, `other`.

**Decisión confirmada** *(usuario, 2027-01-01)*. Si hay memorias enlazadas que pueden contener casi el mismo texto, Mnemora se las muestra al usuario y él elige: antes de confirmar, la persona ve las memorias enlazadas; solo las marcadas se borran, cada una con su propio registro.

**Decisión confirmada** *(usuario, 2027-01-01)*. Todo o nada, en una sola operación: cuando se eligen varias memorias, Mnemora comprueba todas las marcas y las borra juntas; si algo cambió o falla, no se borra ninguna; cada una conserva su propio registro.

*(propuesta)* Vista previa y confirmación:

- `delete_preview` es una operación de solo lectura para la persona: devuelve qué se perderá y qué se conservará, los recuentos de evidencia y de casos, las memorias enlazadas (la que reemplazó, la que la reemplazó, candidatas, propuestas que la nombran y contradicciones), qué pasará con la memoria anterior y una marca de estado. `delete` exige esa marca además de `expected_version`; si cambiaron la versión, la evidencia, los casos, las relaciones o el efecto sobre la anterior, devuelve `version_conflict` y no borra nada. La marca no se guarda nunca.
- Varias memorias elegidas se borran juntas en una sola operación y en una transacción: `delete` recibe las demás elegidas con su versión y su marca; deben estar enlazadas a la principal; hay un solo motivo para todas; se borran primero las enlazadas y la principal al final, y la respuesta lista todas las borradas. Cada una conserva su propio registro. La confirmación cubre exactamente el conjunto marcado; si algo cambió o falla, no se borra ninguna.

*(propuesta)* En una sola transacción, `delete`:

- elimina: la memoria, sus versiones, evidencias, relaciones, estado de código, confirmaciones que la referencian, filas del índice de texto, filas de `idempotency_keys` de otras operaciones que la referencian (que quedan reducidas a `key` y `operation`, sin resultado ni huella), las propuestas y los cambios propuestos en cualquier caso que se refieran a ella, y cada entidad y alias solo si ninguna otra memoria los usa. No elimina casos: los cierra (§ siguiente). Nunca elimina datos de otras memorias;
- las claves de idempotencia reducidas alcanzan también a las operaciones sobre las relaciones y los casos de la memoria borrada (su huella resume el motivo escrito): reutilizarlas devuelve `memory_deleted`. Las respuestas guardadas de OTRAS memorias pierden las entradas que nombran a la borrada, porque pueden llevar su pista de recuperación; si una mención no se puede quitar, se reduce la respuesta entera;
- las claves de idempotencia reducidas de operaciones que la referencian hacen que reutilizar una de ellas devuelva el error `memory_deleted`, así que un reintento tardío de un `save` antiguo nunca recrea la memoria; un `save` posterior con una clave nueva se permite (§15);
- la clave de la propia operación `delete` se conserva con `memory_id` y el resultado mínimo; la misma clave con otro `memory_id` devuelve `idempotency_conflict`;
- lee antes las relaciones `supersedes` que la tocan para escribir `replaced_memory_ids` y `replacing_memory_ids` en el registro de borrado. Si la memoria borrada era un reemplazo programado que aún no había empezado (`valid_from` futuro), no se abre `succession`: el reemplazo se anula; como borrar elimina también sus relaciones, el único rastro es el registro de borrado (`replaced_memory_ids`/`replacing_memory_ids`), legible en `history` de la borrada, y el `history` de la memoria anterior muestra una entrada neutra con el id de la borrada; solo la memoria anterior DIRECTA recupera su vigencia original con el `valid_until` de su versión inmutable y vuelve a `active` (las anteriores de la cadena abren una pregunta); si la anterior era una decisión no confirmada, se reabre su caso `approval` (`unconfirmed_decision`) (§5, §10). Borrar una memoria ya reemplazada no tiene efecto sobre su reemplazada. Si la memoria borrada era el reemplazo aplicado vigente de otra que sigue `superseded`, se abre un caso `succession` (`cause_code='deletion_succession'`) con `memory_id` igual a la memoria anterior que sobrevive más cercana, caminando los registros de borrado; solo el usuario lo resuelve (§5): `approved` la restaura insertando una versión nueva desde la última, válida desde ahora, que conserva entidades y evidencia y reevalúa `verified_fact`, `active` otra vez y confirmada por esa respuesta si es decisión por la misma vía que aprobar un reemplazo; `as_of` para una fecha anterior no la devuelve y `history` conserva las fechas originales (límite conocido); `rejected` la deja `superseded`. En una cadena A←B←C, borrar B (ya reemplazada por C) no abre nada; borrar C ofrece a A. No se abre caso para candidatas pendientes o rechazadas ni cuando la borrada no estaba en vigor como reemplazo aplicado; una propuesta de reemplazo borrada nunca da validez a la anterior. El registro guarda el id de la reemplazada en `replacing_memory_ids` sin mostrarlo a otros proyectos;
- cierra los casos ABIERTOS de la memoria con `resolution='memory_deleted'` — de cualquier `kind` — conservando solo ids, fechas, `kind`, `cause_code` y actor, sin contenido, propuestas ni motivos que la citen; los casos ya cerrados antes conservan su `resolution`, fecha y quién los resolvió y solo pierden su texto; ningún caso se elimina. Un caso de OTRA memoria cuya propuesta nombra la borrada se cierra con `memory_deleted` y esa otra memoria no cambia; una candidata de contenido nuevo propuesta para la borrada queda `rejected` y se conserva (§5);
- escribe el registro permanente en `deletion_marks` con los campos de §3: `memory_id`, `memory_type`, `scope`, `project_id`, `origin_project_id`, `created_at` y quién la creó, último `status`, `provenance_level`, `authority`, número de versiones, `valid_from`, `valid_until`, ids de la memoria que reemplazó o que la reemplazó, fecha del borrado, quién lo autorizó (`person_id`, `device_id`) y `reason_code` de la lista fija. La bandera de limpieza pendiente no vive en el registro, que es inmutable: es una clave en `metadata`, escrita en la transacción de borrado y retirada tras truncar el WAL;
- el registro solo se puede leer desde su propio proyecto, o desde cualquier proyecto si la memoria era global; desde otro proyecto, o con un id inexistente, `get` y `history` devuelven `not_found`;
- el registro nunca guarda contenido, pista de recuperación, texto de evidencia, nombres de entidades, `topic_key` ni huellas: el borrado definitivo debe hacerlos irrecuperables. El registro no puede eliminarse por ninguna operación de esta etapa.
- `get` sin `include_deleted` sobre una memoria borrada devuelve `not_found`; `get` con `include_deleted: true` devuelve el registro de borrado. `history` de una memoria borrada devuelve el registro de borrado en lugar de `not_found`.
- `get` recibe `project_id` opcional, obligatorio con `include_deleted` (`invalid_input` antes de buscar nada); `history` recibe `project_id` opcional. De una memoria borrada, `history` muestra su registro y solo los casos de ese proyecto o sin proyecto; de una memoria viva, lista sus reemplazos borrados (id y fecha). De un registro global, otro proyecto no ve el proyecto de origen ni los ids de reemplazo.
- **Eliminación física obligatoria.** Al completarse `delete`, el contenido borrado no debe poder recuperarse del archivo SQLite ni del WAL. Se logra con la transacción de borrado más el manejo específico de SQLite: `secure_delete`, el índice de texto con su opción de borrado seguro, limpieza y truncado del WAL. Sin la opción de borrado seguro del índice, las palabras sobreviven al borrado, al checkpoint y a `VACUUM`; con ella no queda nada tras el checkpoint, así que `VACUUM` no forma parte de cada borrado, pues reescribe el archivo completo bajo un bloqueo exclusivo. Una bandera de limpieza pendiente se escribe en `metadata` dentro de la transacción de borrado y se retira tras truncar el WAL con éxito; al abrir la base o en `status` con `cleanup: true` se reintenta. La prueba busca un texto único de la memoria borrada en el archivo de base de datos y en los archivos `-wal` y `-shm` y exige cero coincidencias.
- Si la limpieza física no puede completarse, la respuesta lo informa como `physical_cleanup='incomplete'` y un `status` con `cleanup: true` la reintenta hasta completarla. Los datos lógicos ya están eliminados.
- El borrado definitivo no elimina memorias de otros proyectos ni datos de otras memorias.
- **Límite honesto:** quedan fuera las copias de seguridad, las instantáneas del sistema de archivos y las copias hechas fuera de Mnemora.

## 15. Contrato de operaciones (C15)

*(propuesta)* Reglas comunes:

- Toda operación recibe `actor_kind`, `person_id` cuando corresponda, `agent_id` cuando `actor_kind='agent'` y `device_id`.
- Las escrituras exigen `idempotency_key`: reintentar con la misma clave devuelve el resultado original sin duplicar; con distinto contenido devuelve `idempotency_conflict`. Excepción: `status` con `curate: true` no necesita `idempotency_key`, porque es idempotente por construcción (como máximo un caso abierto por causa y sujeto, en una transacción; §13).
- `update`, `supersede`, `resolve` de aprobación y `delete` exigen `expected_version`; si no coincide, devuelven `version_conflict` y no escriben.
- Errores tipados con códigos estables: `invalid_input`, `secret_rejected`, `version_conflict`, `not_found`, `forbidden`, `idempotency_conflict`, `schema_too_new`, `proposal_exists`, `memory_deleted`.
- Cada escritura ocupa una transacción atómica: o se aplica todo o nada.
- En esta etapa `access_policy` no se almacena: se deriva de `scope` (`project` o `global`). *(propuesta)* Los permisos por cliente llegan con la identificación de clientes (Pendientes de resolver con pruebas).
- Una escritura rechazada (`secret_rejected`, `invalid_input`, `forbidden`, `version_conflict`) no guarda clave de idempotencia; el reintento se evalúa de nuevo.
- Reutilizar una clave de idempotencia reducida de una operación que referenciaba una memoria borrada, o de una operación sobre sus relaciones o casos, devuelve `memory_deleted` (§14).
- El motivo de una contradicción y el de su resolución pasan el filtro de secretos (§7).
- Los textos de interfaz están separados del núcleo: el núcleo devuelve códigos estables y datos, no frases; el comando de terminal y los demás clientes aportan los textos en español o en inglés. Los errores se identifican por su código.
- Toda escritura cuyo resultado el cliente no recibió se repite con la MISMA `idempotency_key`; el núcleo nunca necesita un resultado «incierto».
- El comando de terminal de §16 no añade operaciones al núcleo: sirve para revisar los casos pendientes, confirmar vínculos de proyecto y ejecutar un borrado (desde el corte E5) con vista previa, memorias enlazadas, selección y motivo de la lista fija, en español o inglés y sin necesitar entrada interactiva por stdin; el borrado no es un caso pendiente. En el corte E7 ofrece además `save`, `search`, `get`, `history`, `update`, `link` y `supersede` con salida JSON, como la pieza universal que usan los clientes; una llamada de un `agent` por el comando nunca le da autoridad de usuario.
- Un `agent` no puede reemplazar una memoria global con contenido nuevo: recibe `forbidden` (§5).
- `update` sobre una memoria `superseded` devuelve `version_conflict`, también en la ventana programada; cambiar el `valid_from` de una memoria que reemplaza a otra devuelve `invalid_input` (§4).
- `limit` en `search`: por omisión 20, máximo 100; fuera de rango devuelve `invalid_input` (§12).
- Campos esperados en `save`: `memory_type`, `retrieval_cue`, `epistemic_status` y `relevance`. `confidence` no es campo esperado: si falta, la memoria no es preliminar; cuando se informa, sus valores son `low`, `medium` o `high`, y cualquier otro es `invalid_input`. `entities` y `evidence` vacíos se permiten y se informan. Se rechaza solo si falta `content`, `scope` o `source` (`invalid_input`). `provenance_level` por omisión es `declared`.
- La respuesta de `save` y `update` informa `missing_fields` y `empty_fields`.
- `save` y `update` reciben `provenance_level='selected'` solo por la vía de confirmación propia de Mnemora (`TrustedClientPort`); por la vía de un agente o de un cliente que no confirma, `selected` no se acepta como entrada. Una elección capturada de la pregunta de otra herramienta entra como `cited` con su prueba.
- El comando de terminal de §16 usa `pending` para listar, `resolve` para cerrar casos, `status` con `path` y su confirmación para vínculos y `delete` para borrar, siempre por `TrustedClientPort`.

| Operación | Quién (`actor_kind`) | Entradas (obligatorias con *) | Resultado | Errores |
|---|---|---|---|---|
| `status` | Todos; confirmar vínculo y `cleanup` solo `person`; `cleanup` devuelve `forbidden` a un `agent` antes de validar la entrada | `path`, `confirm_project_link`, `curate`, `cleanup` opcionales; `cleanup` no se combina con otras peticiones (`invalid_input`); `idempotency_key`* si confirma o limpia, no con `curate` | Versión de interfaz, versión de esquema, capacidades; con `path`: `project_id` y estado `linked`/`new`/`possible_match` con candidato y `match_token`; con `curate`: casos y señales, con `path` sobre el proyecto vinculado y las globales, sin `path` sobre todo un `person` y `invalid_input` en `path` a un `agent`, y sin crear proyecto si la ruta no está vinculada; con `cleanup`: resultado de la limpieza física, y reintenta la limpieza pendiente; dice `complete` solo con prueba | `invalid_input`, `not_found`, `forbidden`, `idempotency_conflict` |
| `save` | `person`, `agent` | `content`*, `scope`*, `source`*, `idempotency_key`*; `project_id`* si `scope='project'`; `memory_type`, `retrieval_cue`, `epistemic_status`, `provenance_level`, `entities`, `evidence`, `relevance`, `confidence`, `valid_from`, `valid_until`, `relationships` (incluye `contradicts` con su motivo), `code_state`, `scope_component`, `topic_key` opcionales | `memory_id`, `version`, `status`, `provenance_level`, `authority`, `decision_confirmation`, `epistemic_status`, `epistemic_status_lowered`, `duplicate_of`, `candidates`, `topic_matches`, `pending_case_id`, `missing_fields`, `empty_fields`, `secret_markers` (campo y tipo) | `invalid_input`, `secret_rejected`, `forbidden`, `not_found`, `idempotency_conflict` |
| `search` | Todos | `query`*, `project_id`*; `scope_filter` (`project`\|`global`\|`both`), `status_filter`, `as_of`, `topic_key`, `limit` (por omisión 20, máximo 100), `include_proposals` opcionales | Índice breve de §12 | `invalid_input`, `not_found` |
| `get` | Todos | `memory_id`*; `project_id`, `include_deleted` opcionales (`project_id`* con `include_deleted`) | Memoria completa (incluidos `valid_from` y `valid_until` vigentes y relaciones `supersedes`) con evidencia, resultado de estado de código, relaciones, contradicciones abiertas, casos abiertos, `decision_confirmation`, etiqueta `no confirmada` si es `pending` o `declined`, `pending_proposal` y, en una propuesta, `proposal_state`, `proposal_for_memory_id` y `proposal_for_version`. Si la memoria fue borrada: sin `include_deleted` devuelve `not_found`; con `include_deleted: true` devuelve el registro de borrado de §14 | `invalid_input`, `not_found` |
| `history` | Todos | `memory_id`*, `project_id` opcional | Versiones (número, fecha, `actor_kind`, `person_id`, `agent_id`, `device_id`, `provenance_level`, `valid_from`, `valid_until` original de cada versión, campos cambiados) y casos de la memoria, con sus cierres y quién los resolvió; el cierre de vigencia se ve en `get` y en la relación `supersedes`; si la memoria fue borrada, el registro de borrado y solo los casos de ese proyecto o sin proyecto; si sigue viva, sus reemplazos borrados (id y fecha); de un registro global, otro proyecto no ve el origen ni los ids de reemplazo | `invalid_input`, `not_found` |
| `link` | `person`, `agent` | `from_memory_id`*, `to_memory_id`*, `relation_type`* (`relates_to` o `contradicts`), `idempotency_key`*, `reason`* si `contradicts` | `relation_id`; si `contradicts`, `case_id` y la contradicción visible en `search`, `get` y `pending` | `invalid_input`, `not_found`, `idempotency_conflict` |
| `update` | `person`, `agent` | `memory_id`*, `expected_version`*, `idempotency_key`*; campos a corregir (incluidos `topic_key` y `code_state`) | `memory_id`, versión nueva o `unchanged_version` si solo cambia evidencia, `provenance_level`, `authority`, `decision_confirmation`, campos cambiados, `status`, `epistemic_status_lowered`, `pending_case_id`, `missing_fields`, `secret_markers`; si cambia `topic_key`, `topic_matches` (§11.1) | `invalid_input`, `version_conflict`, `not_found`, `forbidden`, `secret_rejected`, `idempotency_conflict`, `proposal_exists` |
| `supersede` | `person`; `agent` sobre memoria no confirmada (regla confirmada §5); sobre decisión confirmada `agent` solo propone; con contenido nuevo sobre una memoria global `agent` recibe `forbidden` (§5). `propose_only` (diferido a la etapa 4) se marca aparte | `memory_id`*, `expected_version`*, `idempotency_key`*, y o bien `replacement_id` o bien el contenido de una memoria nueva; `propose_only` opcional (diferido a la etapa 4) | `status` de la reemplazada, `valid_until` fijado, `relation_id`, `pending_case_id`, `proposal_state` y `memory_id` de la candidata; con `replacement_id` existente no hay candidata ni `proposal_state` y la propuesta es el caso con el id y la versión de la memoria de reemplazo; si se cierra el caso `unconfirmed_decision` de la reemplazada, `closed_case_id` | `invalid_input`, `version_conflict`, `not_found`, `forbidden`, `idempotency_conflict`, `proposal_exists` |
| `pending` | Todos | `project_id`, `kind` opcionales | Lista de casos abiertos con `case_id`, `kind`, `cause_code`, `memory_id`, `second_memory_id`, `reason`, `proposed_fields`, `missing_fields`, `proposed_for_memory_id`, `proposed_for_version`, propuesta y fecha. Sin `project_id`, un `person` ve los casos de todos los proyectos y un `agent` recibe `invalid_input` en `project_id`; un caso `duplicate` abierto entre dos memorias globales se lista en todo proyecto sin revelar el proyecto de origen. `pending` nunca escribe | `invalid_input`, `not_found` |
| `resolve` | `person` (también `succession`); `agent` solo `contradiction` entre memorias no confirmadas | `case_id`*, `resolution`*, `resolution_reason`*, `idempotency_key`*; `expected_version`* si es `approval`; `resolution` en {`approved`,`rejected`,`dissolved`,`replaced`,`corrected`} | Caso cerrado con `resolution_reason`, quién lo resolvió y fecha; cambios aplicados. En `approval` de reemplazo, al aprobar se absorbe el caso `unconfirmed_decision` de la `replacement_id` si sigue abierto y se confirma su versión registrada sin versión nueva (§5). En `succession`, `approved` restaura la anterior con versión nueva desde ahora; `rejected` la deja `superseded` | `invalid_input`, `version_conflict`, `not_found`, `forbidden`, `idempotency_conflict` |
| `delete_preview` | Solo `person` | `memory_id`* | Solo lectura: qué se pierde y qué se conserva, recuentos de evidencia y casos, memorias enlazadas (reemplazada, reemplazante, candidatas, propuestas que la nombran, contradicciones) y marca de estado para `delete`; la marca no se guarda | `invalid_input`, `not_found`, `forbidden` |
| `delete` | Solo `person` con confirmación capturada | `memory_id`*, `expected_version`*, `idempotency_key`*, marca de estado de `delete_preview`*, `reason_code`* de la lista fija; `also` opcional con las demás elegidas, cada una con su versión y su marca, enlazadas a la principal | Registro de borrado escrito, lista de todas las borradas, conteo de elementos eliminados, `succession_case_id` si aplica, `closed_case_ids` de todos sus casos cerrados con `memory_deleted`, `physical_cleanup` (`complete`\|`incomplete`) | `invalid_input`, `version_conflict`, `not_found`, `forbidden`, `idempotency_conflict`, `memory_deleted` |

*(propuesta)* Al borrar se conserva la clave de la propia operación `delete` con `memory_id` y su resultado mínimo, para que el reintento siga siendo idempotente; no guarda contenido ni huella ni la de la petición: la misma clave devuelve el resultado almacenado sin comparar huellas, y la misma clave con otro `memory_id` devuelve `idempotency_conflict` (§3, §14).

## 16. Aprobación en la etapa 1 y modelo de amenaza (C16)

**Decisión confirmada.** Antes de que exista el adaptador del harness, el usuario confirma por un comando que ejecuta en su propia terminal; el comando tiene tres usos para la confirmación del usuario: revisar los casos pendientes y pedir confirmación interactiva, confirmar vínculos de proyecto y borrar una memoria (desde el corte E5), mostrando antes qué se conserva y qué se pierde. El borrado no es un caso pendiente. El comando forma parte de la etapa 1. En el corte E7 el comando se amplía a comando completo: ofrece `save`, `search`, `get`, `history`, `update`, `link` y `supersede` con salida JSON, como la pieza universal que usan los clientes, y es anterior a la extensión de la etapa 2. Una llamada de un agente por el comando nunca le da autoridad de usuario: el actor y sus permisos no cambian (§5, §15). Límite honesto: un agente con acceso a esa terminal podría ejecutar el comando.

*(propuesta)* El nombre del comando, su sintaxis y sus detalles.

- El núcleo recibe las confirmaciones del usuario por `TrustedClientPort`; solo ese puerto escribe `user_confirmations` y puede originar `selected`, aportar el mensaje o la elección original para `cited`, confirmar vínculos y duplicados y ejecutar `delete`. El comando de terminal usa este puerto y registra `person_id` y `device_id`.
- **Decisión confirmada.** Solo confirma la respuesta del usuario en la confirmación propia de Mnemora. En la etapa 1 es el comando de terminal; en la etapa 2 será el diálogo del adaptador. Una elección en la pregunta de otra herramienta se guarda como `cited` y abre el caso de confirmación; nunca se guarda como `selected`.
- **Aislamiento entre proyectos.** Mientras no se identifiquen los clientes, quien llama a los casos de uso puede pasar un `project_id` ajeno. El núcleo nunca mezcla proyectos dentro de una llamada; la separación entre llamadas depende de la identificación de clientes, pendiente técnica. Sin `project_id`, `pending` solo lista todos los proyectos a un `person`; un `agent` recibe `invalid_input` en `project_id`. Un caso `duplicate` abierto entre dos memorias globales se lista en cualquier proyecto, sin revelar el proyecto de origen (§13, §15).
- Mnemora impide que un agente que usa la interfaz se conceda autoridad a sí mismo (§5).
- **No** protege contra un programa que corre con el mismo usuario del sistema operativo, que puede editar la base de datos o hacerse pasar por un cliente de confianza.
- **Curador externo (etapa 4).** La regla «el curador solo propone» se aplicará en la etapa 4 limitando las operaciones del cliente curador; el núcleo todavía no identifica clientes y `agent_id` es informativo, no una credencial. Por eso, en la etapa 1 nada en el núcleo distingue al curador de otro agente.
- Para el borrado, el comando de terminal muestra primero la vista previa de `delete_preview`, incluidas las memorias enlazadas que pueden contener casi el mismo texto, y solo borra con motivo de la lista fija y marca de estado; las enlazadas llevan su propia marca, todas se comprueban y se borran juntas en una sola operación y transacción, las enlazadas primero y la principal al final; en español o inglés, sin necesitar entrada interactiva por stdin; una sola confirmación cubre el conjunto marcado y cada memoria conserva su propio registro (§14). La limpieza física se pide con `status --cleanup`.
- El comando de terminal lista los casos abiertos de `pending_cases` con su `case_id`, `kind`, `cause_code`, `memory_id`, `second_memory_id`, `reason`, `proposed_fields` y `proposed_for_version`. Antes de pedir confirmación, en un caso `approval` muestra el contenido propuesto junto al contenido actual de la memoria confirmada, con su `provenance_level` y su evidencia, y los demás casos abiertos de la memoria candidata cuando el reemplazo usa una memoria existente. Para el borrado (no es un caso pendiente) muestra antes qué datos esenciales se conservarán en el registro y qué se perderá, y pide la confirmación capturada de §14. El contenido y la evidencia se muestran como datos: los caracteres de control se neutralizan (se escapan o se sustituyen por su representación visible) para que el texto almacenado no pueda alterar la terminal ni escribir secuencias de control. Después pide confirmación interactiva y resuelve el caso con `resolve` o confirma un vínculo de proyecto, todo por `TrustedClientPort`. Si confirma un contenido que es duplicado exacto, registra la confirmación sobre la memoria existente (§11). El rechazo de una decisión no confirmada deja la etiqueta `no confirmada` (§5).


## Plan de entregas

*(propuesta)* La etapa 1 se entrega en cortes pequeños, cada uno usable y probado antes del siguiente. Cada prueba está en el corte más temprano en que existen todas las operaciones, estados y reglas que usa; si mezcla dos cortes, se parte en dos filas con sufijo. La regla que protege un dato rige desde el corte en que el dato aparece: hasta E3 un agente no puede crear nada confirmado ni global, y hasta E5 no existe `delete`. La búsqueda filtra por vigencia actual desde E2; `supersede` y `as_of` llegan en E4. Si una dependencia real exige mover algo de corte, se mueve y se dice por qué.

| Corte | Qué puede comprobar el usuario al final | Secciones | Pruebas |
|---|---|---|---|
| E1 Guardar y trazar | Guardas memorias con procedencia y las ves en su historial | §1–§4, §7–§10, §15 (`status`, `save`, `get`, `history`, `update`) | T01, T02, T03, T04, T09, T11, T12, T13, T14, T15, T16, T17, T24, T25, T26, T27, T27b, T46, T47, T52b, T66, T67, T83, T84c, T99, T103 |
| E2 Encontrar | Buscas por texto y tema, y detectas duplicados | §11, §12, §15 (`search`) | T12b, T14b, T31, T32, T33, T34, T41, T42, T43, T44, T55, T56, T57, T74, T112, T113, T115, T116, T118, T119, T120, T122, T140 |
| E3 Autoridad | Confirmas decisiones, evidencia y ámbito global con casos que aprueba el usuario | §5, §6, §16, §15 (`link`, `resolve`, `pending`) | T07, T08, T10, T16b, T18, T19, T20, T21, T22, T23, T45, T49, T50, T51, T52, T53, T54, T54b, T58, T61, T61b, T62, T70, T71, T72, T73, T73b, T75, T76, T77, T80, T81, T85, T86, T87, T88, T89, T90, T100, T101, T104, T107, T109, T114, T123, T124, T125, T126, T127, T128, T129, T137, T141, T142, T147, T148 |
| E4 Cambiar | Cierras vigencias, reemplazas y resuelves contradicciones | §5 (propuestas), §10, §15 (`supersede`, `as_of`) | T05, T06, T32b, T57b, T63, T64, T65, T78, T79, T91, T93, T94, T95, T96, T97, T105, T108, T109b, T110, T111, T138, T145, T146, T151, T152, T153, T154, T155, T156, T157, T158, T159, T161, T162, T163, T164, T165, T166, T167 |
| E5 Borrar | Borras definitivamente, ves qué se conserva y consultas el registro de borrado | §14, §15 (`delete_preview`, `delete`, `status` con `cleanup`) | T38, T38b, T38c, T38d, T39, T39b, T39c, T40, T48, T60, T68, T69, T82, T84b, T92, T106, T121, T143, T144, T146b, T149, T150, T160, T168, T169, T170, T171, T172, T173, T174, T175, T176, T177, T178, T179, T180, T181, T182, T183, T184, T185 |
| E6 Mantener | Ves el estado del código y las señales de curación mecánica | §9, §13, §15 (`status` con `curate`, `pending`) | T12c, T28, T29, T30, T32c, T35, T36, T37, T49b, T59, T61c, T70b, T84, T101b, T102, T105b, T117, T186, T187, T188, T189, T190, T191, T192, T193, T194, T195, T196, T197, T198, T199, T200, T201, T202 |
| E7 Comando completo | `mnemora` ofrece save, search, get, history, update, link y supersede con salida JSON, como la pieza universal que usan los clientes, antes de la extensión de la etapa 2; una llamada de un agente por el comando nunca le da autoridad de usuario | §15, §16 | Por especificar |
| Diferido | El curador externo, en la etapa 4, propone reemplazos que el usuario aprueba o rechaza; hasta que existan las relaciones, los alias de entidades quedan como candidatos | §11.1, §3 (`entity_aliases`) | T130, T131, T132, T133, T134, T136, T139 |

## 17. Casos de prueba (C17)

Pruebas de comportamiento a través de los casos de uso, con estado observable y sin tocar almacenamiento interno.

| ID | Regla | Escenario | Resultado observable |
|---|---|---|---|
| T01 | C2, C15 | `save` completo válido | `status='active'`, `version=1`, ids UUIDv7, `actor_kind`, `person_id` y `device_id` registrados, `authority` calculada |
| T02 | C15 | Reintento de `save` con la misma `idempotency_key` | Mismo resultado, una sola memoria |
| T03 | C15 | Misma clave con distinto contenido | `idempotency_conflict`; almacén sin cambios |
| T04 | C15 | `update` con `expected_version` vieja tras otra escritura | `version_conflict`; versión y contenido sin cambios |
| T05 | §9.2 (confirmada), C5 | Agente intenta `supersede` sobre decisión confirmada con el contenido de una memoria nueva | Caso `approval` (`cause_code='confirmed_decision_change'`) y candidata `pending_approval`; `pending` y `get` muestran la propuesta apuntando a la confirmada; la confirmada intacta |
| T06 | C5 | Propuesta sobre versión 1, la memoria pasa a versión 2 y el usuario aprueba | `version_conflict`; caso abierto; memoria sin cambios |
| T07 | §9.2 (confirmada), C5 | Agente guarda con `scope='global'` | Queda en scope `project`; caso `approval` (`cause_code='global_scope'`) en `pending`; no aparece en `search` global desde otro proyecto |
| T08 | §8.1 (confirmada) | Usuario guarda directamente con `scope='global'` por `TrustedClientPort` | `scope='global'`; confirmación `confirm_global` registrada; visible desde otro proyecto |
| T09 | C5 | Cliente envía `authority` en `save` | `invalid_input`; nada escrito |
| T10 | §9.1 (confirmada), C5 | Agente envía `provenance_level='selected'` o `'cited'` | `forbidden`; nada escrito |
| T11 | §10.1 (confirmada) | `save` sin `content`, sin `scope` o sin `source` | `invalid_input` en cada caso; nada escrito |
| T12 | §10.1 (confirmada), C15 | `save` sin `retrieval_cue` | `preliminary`, `missing_fields=['retrieval_cue']`; al completarla con `update` pasa a `active` |
| T12b | §10.1 (confirmada), C12 | `search` sobre la memoria preliminar | La devuelve etiquetada como preliminar |
| T12c | C13 | Curación de una memoria preliminar | Caso mecánico `incomplete_memory`; se cierra con `cause_gone` al completar la memoria |
| T13 | C4, C15 | `update` completa los campos ausentes | `preliminary` pasa a `active`; `missing_fields` vacío |
| T14 | C7 | Secreto en `content` | Marcado `[secret:<kind>]`; respuesta informa campo y tipo; valor ausente en `get` y registros |
| T14b | C7, C12 | Secreto en `content` y búsqueda | El valor del secreto no aparece en `search` |
| T15 | C7 | Secreto en `retrieval_cue`, `relevance`, `source`, `scope_component`, entidad o alias | Igual que T14 en cada campo |
| T16 | C7 | Secreto en ruta de proyecto | `save` con esa ruta, `status` con ella y `confirm_project_link` se rechazan con `invalid_input` en `path` y los marcadores en `secret_markers` de los datos, nunca el valor; nada escrito |
| T16b | C7 | Secreto en extracto o comando de evidencia, o en carga de caso pendiente | La evidencia o el caso guardan la marca; la respuesta informa campo y tipo |
| T17 | C7 | `content` contiene solo un secreto | `secret_rejected`; nada escrito |
| T18 | §9.2 (confirmada), C6 | `verified_fact` con evidencia `url` o `report` | Guardada `observation`; respuesta con `epistemic_status_lowered` |
| T19 | §9.2 (confirmada), C6 | `verified_fact` sin ninguna evidencia | Guardada `inference`; respuesta con `epistemic_status_lowered` |
| T20 | C6 | `verified_fact` con `command_result` capturado por `TrustedClientPort` | Guardada `verified_fact`; `origin='trusted_client'` |
| T21 | C6 | `command_result` enviado por agente, `report` o `uncaptured_command` | No comprobable; se guarda `uncaptured_command` con `origin='agent'`; `verified_fact` se rebaja |
| T22 | C6 | `file_excerpt` con huella que no coincide o `excerpt` ausente | Evidencia no comprobable; `verified_fact` se rebaja |
| T23 | C6 | Usuario confirma una decisión sobre un hecho técnico | Decisión con `authority='user_confirmed'`; no habilita `verified_fact` |
| T24 | C8 | Dos proyectos distintos con la misma carpeta de nombre | Dos `project_id` distintos |
| T25 | C8 | Dos worktrees del mismo repositorio | Mismo `project_id`; cada memoria registra su worktree |
| T26 | C8 | Ruta de un clon de un proyecto conocido | `status` devuelve `possible_match`; no se une sin confirmar; confirmar como agente da `forbidden`; al confirmar el usuario se AÑADE una ubicación al mismo `project_id` y la carpeta original sigue resolviendo a él |
| T27 | C8 | Carpeta sin Git | Se registra por ruta absoluta |
| T27b | C8 | Proyecto movido | Tras confirmar el usuario, la ruta nueva resuelve al mismo `project_id` y la ruta antigua también |
| T28 | §10.5 (confirmada), C9 | Archivo relevante sin cambios | Resultado `match` |
| T29 | §10.5 (confirmada), C9 | Archivo relevante modificado | Resultado `changed` |
| T30 | §10.5 (confirmada), C9 | Falta huella o archivo, o falta acceso a la huella | Resultado `unchecked` |
| T31 | C10 | Decisión antigua con `valid_until` futuro | Se devuelve en `search` por defecto |
| T32 | C10, C12 | Memoria con `valid_until` pasado, sin ejecutar curación | Excluida de `search` por defecto con vigencia calculada en la consulta |
| T32b | C10 | Memoria con `valid_until` pasado, consulta `as_of` y `get` | Visible con `as_of` dentro del rango; `get` muestra vigencia calculada |
| T32c | C13 | `status` con `curate: true` tras vencer | `status='expired'` como reflejo; la vigencia no cambia |
| T33 | C11 | Duplicado exacto con evidencia nueva | Sin memoria nueva; `duplicate_of`; evidencia sumada; `authority` sin cambio |
| T34 | C11 | Memoria parecida por texto | Devuelta en `candidates`; no se fusiona |
| T35 | C13 | Memoria vigente sin entidades ni relaciones | `status` con `curate: true` la devuelve en `signals`; no abre caso |
| T36 | C13 | Referencia rota y segunda ejecución de curación | Un solo caso abierto; al corregir la referencia se cierra |
| T37 | C13 | Entidad inexistente y caso de contradicción | Caso `entity_missing` que se cierra al existir la entidad; el de contradicción sigue abierto |
| T38 | C14 | Agente llama a `delete` | `forbidden`; memoria intacta |
| T38c | C14 | Agente llama a `delete_preview` o a `status` con `cleanup: true` | `forbidden`; nada escrito ni borrado |
| T38b | C14 | Usuario llama a `delete` sin confirmación capturada o con un actor no reconocido como cliente de confianza | `forbidden`; memoria intacta |
| T38d | C14 | `delete` sin la marca de estado de `delete_preview`, o con `expected_version` vieja, o cuando cambiaron versión, evidencia, casos o relaciones | `version_conflict` o `invalid_input` según el caso; nada borrado |
| T39 | §12 (confirmada), C14 | Usuario borra memoria con historial y evidencia | `get` sin `include_deleted` da `not_found`; `get` con `include_deleted: true` y `history` devuelven el registro de borrado; sin versiones, evidencia, relaciones, índice, casos abiertos ni confirmaciones; el registro guarda `memory_id`, tipo, ámbito, proyecto, fechas, creador, último estado, procedencia, autoridad, número de versiones, validez, ids de reemplazo, fecha, quién lo autorizó y `reason_code` de la lista fija; sin contenido, pista, evidencia, entidades, `topic_key` ni huella |
| T39b | C14 | Usuario borra una memoria con una contradicción abierta y casos ya cerrados antes | El caso `contradiction` abierto se cierra con `resolution='memory_deleted'`, conserva solo ids, fechas, `kind`, `cause_code` y actor, sin contenido ni motivos que citen la memoria, y sigue visible en `history` de la otra memoria; los casos ya cerrados conservan su resolución, fecha y quién los resolvió, y solo pierden su texto |
| T39c | C14 | `delete` con un `reason_code` fuera de la lista fija, o con texto libre | `invalid_input`; nada borrado; el registro solo admite `incorrect`, `sensitive_data`, `no_longer_useful`, `duplicate`, `other` |
| T40 | C14 | Borrar la memoria que era el reemplazo aplicado vigente de otra | La anterior sigue `superseded`; caso `succession` abierto sin contenido de la borrada; antes de eliminar la relación se lee `supersedes` y el registro guarda `replaced_memory_ids`/`replacing_memory_ids` (fusiona el antiguo T98, la misma regla) |
| T41 | C12 | Búsqueda con acentos y sin ellos («sesión» / «sesion») en español y en inglés | Devuelve la misma memoria en ambos casos |
| T42 | C12 | Búsqueda de identificador de código | Devuelve la memoria que lo menciona |
| T43 | C12, C15 | Búsqueda con memoria de otro proyecto y memoria global | La de otro proyecto no aparece; la global sí |
| T44 | C12 | Resultado de `search` | Solo el índice breve de §12; preliminar etiquetada |
| T45 | §9.1 (confirmada), C4 | Decisión citada sin aprobar | `decision_confirmation='pending'`, caso `approval` abierto, `authority='user_cited'`; al aprobarla por la vía propia de Mnemora, el nivel de origen `cited` se conserva en la versión y las operaciones devuelven el nivel efectivo `selected` y `authority='user_confirmed'`; `history` muestra ambos |
| T46 | C3 | Base con `schema_version` mayor que la soportada | Error `schema_too_new`; archivo sin cambios |
| T47 | C3 | `update` sobre memoria existente | Versión anterior conservada sin cambios en `history` |
| T48 | C15 | Reintento de `delete` con la misma clave y el mismo `memory_id` | Mismo resultado; una sola marca; misma clave con otro `memory_id` da `idempotency_conflict` |
| T49 | C13, C15 | Agente intenta cerrar caso `approval` | `forbidden`; caso abierto |
| T49b | C13, C15 | Agente intenta cerrar caso mecánico | `forbidden`; caso abierto |
| T50 | C5 | Agente actualiza el contenido de una memoria `cited` | Versión nueva con `provenance_level='declared'`; `authority='agent_declared'`; no hereda `cited` |
| T51 | C5 | Agente intenta cambiar `memory_type`, `valid_until` o `epistemic_status` de una decisión confirmada | Caso `approval` (`cause_code='confirmed_decision_change'`); tipo, validez, estado epistémico y contenido sin cambios |
| T52 | C5 | Agente intenta `update` con `scope='global'` | Caso `approval` (`cause_code='global_scope'`); `scope` sigue `project` |
| T52b | C3 | Se crea dos veces la misma entidad en el mismo proyecto, ámbito, tipo y nombre normalizado | Una sola entidad; el duplicado devuelve `invalid_input` |
| T53 | C6 | `update` de `verified_fact` sin evidencia comprobable para la versión nueva | Versión nueva rebajada; `epistemic_status_lowered` informado |
| T54 | C5 | Confirmación del usuario sobre la versión 1 y luego `update` del usuario por `TrustedClientPort` | La versión 2 es nueva con nivel de origen `selected` y `authority='user_confirmed'`; la versión 1 conserva su origen y la confirmación de la 1 no se mueve |
| T54b | C5 | `update` de una memoria confirmada por un actor que no es el usuario (un agente) | Prohibido: caso `approval`; la memoria no cambia |
| T55 | C11 | Mismo contenido en dos proyectos distintos | No es duplicado; no se revela ni se adjunta nada del otro proyecto |
| T56 | C11 | Mismo contenido, mismo proyecto, distinto `scope_component` | No es duplicado |
| T57 | C11 | Mismo contenido que una memoria vencida | No es duplicado; se guarda una memoria nueva |
| T57b | C11 | Mismo contenido que una memoria reemplazada | No es duplicado; se guarda una memoria nueva |
| T58 | C11 | Usuario guarda por `TrustedClientPort` un contenido que es duplicado exacto de una memoria existente | No se crea otra memoria; devuelve `duplicate_of` y registra la confirmación sobre la versión existente: `approve_decision` si es decisión, `approve_memory` si no |
| T59 | C9 | Comprobación con otro commit y la misma huella | Resultado `match`; el commit solo se informa |
| T60 | C14 | Borrado de memoria que comparte entidad, alias y casos con otra memoria | Se eliminan sus datos; sus casos abiertos (de cualquier `kind`) se cierran con `memory_deleted` y siguen existiendo sin propuestas ni motivos; los ya cerrados conservan su resolución, fecha y quién los resolvió y pierden su texto; la entidad, el alias y los casos de la otra memoria permanecen intactos |
| T61 | C2, C15 | Registro de actuación de usuario y agente en `save` y `update` | Cada registro guarda `actor_kind`, `person_id` cuando existe, `agent_id` cuando es agente y `device_id` |
| T61b | C2, C5 | Toda confirmación del usuario | Guarda `person_id` y `device_id` |
| T61c | C2, C13 | Mnemora ejecuta curación o refleja vencimiento | El registro guarda `actor_kind='mnemora'` y `device_id` del núcleo |
| T62 | C6 | Cliente intenta fijar `origin='trusted_client'` en un `command_result` por la vía de agente | El núcleo asigna `origin='agent'` y guarda `uncaptured_command`; no comprobable |
| T63 | C10 | `supersede` y consulta `as_of` antes y después del inicio de la nueva, con la nueva empezando después de la vieja | `valid_until` de la vieja igual al `valid_from` de la nueva; `as_of` anterior devuelve la vieja etiquetada `superseded`; posterior devuelve la nueva |
| T64 | C5 | Propuesta de reemplazo de contenido nuevo pendiente de aprobación | Fuera de `search` por omisión; con `include_proposals` aparece etiquetada `pending_approval` y con `proposal_for_memory_id`; `get` y `pending` la muestran como propuesta no aprobada. Con una `replacement_id` existente no hay candidata: la memoria sigue visible y sin cambios y `pending` muestra el caso con su id y versión |
| T65 | C5 | Aprobación y rechazo de una propuesta de reemplazo | Aprobada: candidata `approved` confirmada y vieja `superseded`; rechazada: candidata `proposal_state='rejected'`, nunca vigente y fuera de `search` por omisión; con una `replacement_id` existente, al rechazar esa memoria queda sin cambios y sigue visible |
| T66 | C15 | `save` sin `confidence` con `entities` y `evidence` vacíos | `status='active'`, `missing_fields=[]`; `empty_fields=['entities','evidence']` informado; sin caso `incomplete_memory` |
| T67 | C7 | Secreto en `source` de una memoria y en ruta de proyecto | Marcado `[secret:<kind>]` en el campo; el registro informa campo y tipo y no guarda el valor. En la ruta del proyecto, `save` con esa ruta, `status` con ella y `confirm_project_link` se rechazan con `invalid_input` en `path` y los marcadores en `secret_markers` de los datos, nunca el valor; nada escrito |
| T68 | C14 | Tras `delete` y la limpieza física, búsqueda de un texto único de la memoria en el archivo SQLite y en `-wal` y `-shm` | Cero coincidencias; la bandera de limpieza pendiente se escribe en `metadata` en la transacción y se retira tras truncar el WAL |
| T69 | C14 | Limpieza física no completable en el primer intento | `delete` devuelve `physical_cleanup='incomplete'`, datos lógicos eliminados; `status` con `cleanup: true` la completa |
| T70 | C5, C13 | Caso `approval` abierto y una escritura posterior | El caso `approval` nunca se cierra solo |
| T70b | C13 | Memoria `preliminary` con campos ausentes | `incomplete_memory` se cierra al completar la memoria |
| T71 | C16 | El comando de terminal lista los casos pendientes y el usuario confirma una propuesta | La lista muestra, antes de preguntar, el contenido propuesto junto al actual con su procedencia y evidencia; la confirmación por `TrustedClientPort` registra `person_id` y `device_id`, resuelve el caso y aplica el cambio |
| T72 | C16 | El usuario rechaza un caso en el comando de terminal | El caso se cierra con `resolution='rejected'`; la memoria confirmada queda intacta |
| T73 | C16 | El comando de terminal intenta confirmar como agente | `forbidden`; el caso sigue abierto |
| T73b | C16, C13 | El comando de terminal intenta cerrar un caso mecánico | `forbidden`; el caso sigue abierto |
| T74 | C12 | Búsqueda por defecto de una memoria normal guardada con `save` | Aparece en `search` sin `include_proposals`; `proposal_state='none'` no la excluye |
| T75 | C5 | Agente guarda una memoria de tipo `decision` con `provenance_level='declared'` | `decision_confirmation='pending'`, caso `approval` sobre esa versión, `authority='agent_declared'`; `pending` y el comando de terminal lo listan |
| T76 | C5 | El usuario aprueba la decisión propuesta del caso anterior | La versión conserva su nivel de origen `declared`; las operaciones devuelven nivel efectivo `selected`, `authority='user_confirmed'`, `decision_confirmation='confirmed'`; `history` muestra origen y confirmación; caso cerrado |
| T77 | C5 | El usuario rechaza una decisión no confirmada | `decision_confirmation='declined'`, etiqueta `no confirmada` en `search` y `get`, sin nuevo caso para esa versión |
| T78 | C5, §9.2 (confirmada) | Agente hace `supersede` de una memoria no confirmada por otra del mismo proyecto | Permitido: la vieja queda `superseded` con `valid_until` fijado y relación `supersedes`; `history` conserva ambas |
| T79 | C5 (confirmada) | `supersede` con una memoria de otro proyecto como reemplazo | `not_found`, la misma respuesta que con un id inexistente; nada escrito (T108, proyecto contra global, sigue siendo `invalid_input`) |
| T80 | C5, C6 | Agente añade evidencia a una decisión confirmada | Sin versión nueva (`current_version` igual); la confirmación de la versión se conserva; `verified_fact` reevaluado según §6; `authority` igual |
| T81 | C16 | Caso pendiente cuyo contenido propuesto incluye caracteres de control y secuencias de escape de terminal | El comando los neutraliza antes de mostrar; no se ejecuta ninguna secuencia; muestra propuesta, actual, procedencia y evidencia |
| T82 | C3, C14 | Usuario borra una memoria referenciada por filas de `idempotency_keys` de otras operaciones | Esas claves quedan reducidas a `key` y `operation`, sin resultado ni huella; reutilizar una devuelve `memory_deleted` y un `save` posterior con clave nueva se permite; la clave de `delete` se conserva con `memory_id` y resultado mínimo |
| T83 | C2, C15 | Agente ejecuta `save` e `history` | Se guarda `actor_kind='agent'` y el `agent_id` informado por el cliente, marcado como no verificado; `history` lo muestra |
| T84 | C13, C15 | Agente ejecuta `status` con `curate: true` y `path` | Permitido; devuelve señales; no resuelve casos (sin `path`, `invalid_input` en `path`, T188) |
| T84b | C14, C15 | Agente ejecuta `status` con `cleanup: true` | `forbidden`, antes de validar la entrada |
| T84c | C8, C15 | Agente ejecuta `confirm_project_link` | `forbidden` |
| T85 | C5 | Cliente llama a `link` con `relation_type='contradicts'` y motivo entre dos memorias no confirmadas | Se crea la relación y un solo caso `contradiction` abierto para el par sin orden; ambas memorias sin cambios; `search`, `get` y `pending` muestran la contradicción con el motivo |
| T86 | C5 | Cliente marca la misma contradicción dos veces, en orden inverso, o por `relationships` en `save` | Un solo caso abierto por par sin orden; no se duplica |
| T87 | C5 | `link` `contradicts` sin motivo | `invalid_input`; nada escrito |
| T88 | C5 | Agente resuelve una contradicción entre memorias no confirmadas con `dissolved` y motivo | Permitido: caso cerrado con `resolution_reason`, `resolved_by_actor_kind='agent'`, `resolved_by_agent_id`, `resolved_by_device_id` y `resolved_at`; visible en `history` |
| T89 | C5 | Agente intenta resolver una contradicción en la que participa una decisión confirmada | `forbidden`; caso abierto |
| T90 | C5 | `resolve` de una contradicción sin motivo | `invalid_input`; caso abierto |
| T91 | C5 | Se reemplaza una de las dos memorias de una contradicción abierta y luego el usuario resuelve con `replaced` y motivo | El reemplazo no cierra el caso por sí solo; al resolver queda cerrado con `resolved_by_person_id`, motivo y fecha |
| T92 | C14 | `delete` de una memoria con contradicción abierta y motivo del caso | El caso abierto se cierra con `memory_deleted`; su motivo no se conserva; el caso no desaparece |
| T93 | C5 | Agente hace `supersede` de una decisión confirmada con el contenido de una memoria nueva | En una transacción: candidata `pending_approval` y UN caso `approval` (el reemplazo); ningún caso `unconfirmed_decision`; `pending` muestra el caso con la propuesta |
| T94 | C5 | Agente hace `supersede` de una decisión confirmada con una `replacement_id` cuyo caso `unconfirmed_decision` está abierto y el usuario aprueba el reemplazo | Al proponer no se absorbe ni cierra ningún caso; al aprobar, el caso `unconfirmed_decision` se absorbe: `cause_gone`; queda solo el caso del reemplazo |
| T95 | C5 | El usuario aprueba el reemplazo pendiente | Candidata `approved`, con nivel de origen `selected` y `authority='user_confirmed'`; la confirmada `superseded` con `valid_until` fijado y relación `supersedes`; `history` conserva ambas |
| T96 | C5 | El usuario rechaza el reemplazo pendiente | La confirmada queda intacta; la candidata `proposal_state='rejected'`, `decision_confirmation='declined'`, nunca vigente, fuera de `search` por omisión y sin nueva pregunta; no se borra; con una `replacement_id` existente, esa memoria sigue visible sin cambios |
| T97 | C5 | La decisión confirmada cambia de versión antes de aprobar el reemplazo | `resolve` devuelve `version_conflict`; caso abierto; nada cambia |
| T99 | C15 | Escritura rechazada por `secret_rejected`, `invalid_input`, `forbidden` o `version_conflict` y luego reintento con la misma clave | No se guarda clave; el reintento se evalúa de nuevo; la huella se calcula sobre el contenido ya filtrado y no guarda hash de un secreto |
| T100 | C5 | Agente propone `global_scope` y el usuario aprueba el caso | Mismo `memory_id`, `scope='global'`, `project_id` nulo, `origin_project_id` conservado y no mostrado a otros proyectos; entidades movidas a globales por nombre y tipo; relaciones con el proyecto de origen no visibles fuera |
| T101 | C5 | Aprobar `global_scope` cuando ya existe una memoria global con el mismo contenido normalizado, tipo y componente | El usuario ve el duplicado exacto antes de aprobar; al aprobar, la nueva queda global y la existente no se fusiona |
| T101b | C11, C13 | Curación tras aprobar un `global_scope` que duplica una memoria global | Se abre un caso mecánico `duplicate`; al desaparecer el duplicado se cierra con `cause_gone` |
| T102 | C13 | `update` de una memoria hasta igualar contenido normalizado, tipo y componente de otra vigente del mismo proyecto | Los duplicados por `save` no se crean; el caso `duplicate` aparece por `update` |
| T103 | C10 | `save` sin `valid_from` | `valid_from` igual a `created_at` |
| T104 | C5 | Agente envía `provenance_level='selected'` o `'cited'` en `update` | `forbidden`; nada escrito |
| T105 | C14 | Expiración, reemplazo, propuesta rechazada y agente intentan eliminar memorias | Ninguna elimina una memoria ni una versión; todas permanecen y su historial se conserva |
| T105b | C14, C13 | Curación, duplicado y marca de preliminar | Ninguna elimina una memoria ni una versión; todas permanecen |
| T106 | C14 | `delete` autorizado y luego cualquier operación de esta etapa intenta eliminar el registro de borrado | El registro permanece |
| T107 | C5 | `link` `contradicts` entre una memoria de proyecto y una memoria global | Relación y caso `contradiction` del proyecto de la memoria de proyecto; otro proyecto no ve el caso, ni la etiqueta, ni la memoria de proyecto a través de la global |
| T108 | C3 | `supersede` entre una memoria de proyecto y una global | `invalid_input`; nada escrito |
| T109 | C5 | Dos agentes proponen a la vez un mismo cambio de una decisión confirmada | El primer caso se crea; el segundo devuelve `proposal_exists` con `open_case_id`; no escribe nada |
| T109b | C5 | Dos agentes proponen a la vez un reemplazo de una decisión confirmada | El primer caso se crea; el segundo devuelve `proposal_exists` con `open_case_id`; no escribe nada |
| T110 | C5 | Se resuelve con `agent` una contradicción en la que participó una decisión confirmada y esa decisión fue reemplazada después | `forbidden`; el caso sigue abierto |
| T111 | C5 | `supersede` con `replacement_id` que tiene un caso `contradiction` abierto además del `unconfirmed_decision`, y el usuario aprueba el reemplazo | Al aprobar solo se absorbe `unconfirmed_decision`; el caso `contradiction` sigue abierto y se muestra al usuario antes de aprobar |
| T112 | C11 | `save` con `topic_key` que ya existe en una memoria vigente del mismo proyecto | Memoria guardada normal; `topic_matches` incluye la existente; la existente no se modifica |
| T113 | C11 | `save` con `topic_key` que solo existe en otro proyecto | `topic_matches` vacío; no se revela nada del otro proyecto |
| T114 | C11 | `save` con `topic_key` que coincide con una decisión confirmada | `topic_matches` la muestra; el agente solo puede proponer `supersede`/`update` con caso `approval`; la confirmada no cambia |
| T115 | C11 | `topic_key` erróneo o inexistente | Nada se altera; `topic_matches` vacío |
| T116 | C11 | `save` sin `topic_key` | `status='active'`; `missing_fields=[]`; `topic_matches` vacío; sin caso ni señal |
| T117 | C13 | Dos memorias vigentes del mismo proyecto con la misma `topic_key` | `status` con `curate: true` lo devuelve en `signals`; no abre caso ni error |
| T118 | C11 | Normalización de `topic_key` («Base de Datos / Motor» y «base-de-datos/motor») | Ambas se normalizan a la misma clave; `save` las empareja |
| T119 | C7 | `topic_key` con un secreto | Marcado `[secret:<kind>]`; la respuesta informa campo y tipo; el valor no se guarda |
| T120 | C12 | `search` con filtro `topic_key` y lectura del índice breve | Devuelve solo memorias con esa clave; el índice breve muestra `topic_key` |
| T121 | C14 | `delete` de una memoria con `topic_key` | El registro de borrado no guarda `topic_key` |
| T122 | C3 | `update` cambia `topic_key` de una memoria | Versión nueva; `history` muestra la clave anterior y la nueva; el espejo en `memories` refleja la vigente |
| T123 | C3, C5 | Agente cambia solo `scope_component` o `topic_key` de una memoria `cited` no confirmada | Versión nueva con `provenance_level='cited'`; `authority='user_cited'`; `history` muestra el cambio |
| T124 | C3, C5 | Agente cambia el contenido de una memoria `cited` no confirmada | Versión nueva con `provenance_level='declared'`; no aplica la excepción |
| T125 | C3, C5 | Cambio de `scope_component` en una memoria `cited` no confirmada y luego en `history` | El componente anterior se conserva en la versión inmutable; el nuevo es el vigente |
| T126 | C3, C5 | Cambio de `scope` por aprobación de `global_scope` | El cambio queda trazado por el caso `approval` y la confirmación `confirm_global`; `history` lo muestra |
| T127 | C5 | Agente intenta cambiar `topic_key` o `scope_component` de una decisión confirmada | Caso `approval`; la confirmada no cambia |
| T128 | C6 | Evidencia `url` con `source_name`, `source_version` y `retrieved_at` y `verified_fact` pedido | Guardada `observation`; `epistemic_status_lowered`; la evidencia no es comprobable |
| T129 | C6 | Evidencia `url` con un extracto que contiene un secreto | El extracto pasa el filtro de secretos; la respuesta informa campo y tipo; no se guarda el valor |
| T130 | C5, diferido (etapa 4) | `supersede` con `propose_only: true` sobre una memoria no confirmada | Candidata `pending_approval` y caso `approval` (`voluntary_proposal`); la memoria actual no cambia; `pending` y `get` muestran la propuesta |
| T131 | C5, diferido (etapa 4) | El usuario aprueba una propuesta voluntaria | Candidata `approved`, nivel de origen `selected`, `authority='user_confirmed'`; la reemplazada `superseded` con `valid_until` fijado |
| T132 | C5, diferido (etapa 4) | El usuario rechaza una propuesta voluntaria | Candidata `proposal_state='rejected'`, nunca vigente, fuera de `search` por omisión; no se borra |
| T133 | C5, diferido (etapa 4) | Segundo `supersede` con `propose_only: true` sobre la misma memoria con una propuesta abierta | `proposal_exists` con `open_case_id`; nada escrito |
| T134 | C5, diferido (etapa 4) | Agente reemplaza directamente una memoria no confirmada con una propuesta voluntaria abierta | El reemplazo directo se aplica; la propuesta sigue abierta y necesita revisión otra vez; no desaparece |
| T136 | C5, diferido (etapa 4) | Tras T134, la propuesta abierta se resuelve con `expected_version` viejo | `version_conflict`; el caso sigue abierto y debe revisarse de nuevo |
| T137 | C5 | Agente cambia solo `topic_key` o `scope_component` de una memoria `selected` que no es decisión confirmada | Versión nueva con `provenance_level='selected'`; `authority='user_confirmed'`; `history` muestra el cambio |
| T138 | C5 | Aprobar una propuesta de reemplazo cuyo objetivo ya fue reemplazado, con `expected_version` igual a la propuesta | `version_conflict`; el caso sigue abierto para rechazarlo o rehacerlo |
| T139 | C5, diferido (etapa 4) | `supersede` con `propose_only: true` sobre una decisión confirmada | Candidata `pending_approval` y un solo caso `approval` con `cause_code='confirmed_decision_change'`; ningún caso `voluntary_proposal` |
| T140 | C11 | `update` que cambia `topic_key` | La respuesta incluye `topic_matches` con las memorias vigentes del mismo proyecto y globales con la clave nueva |
| T141 | §9.1 (confirmada), C5 | Cliente de confianza guarda una elección hecha en la pregunta de otra herramienta | Se guarda con `provenance_level='cited'`, `decision_confirmation='pending'`, caso `approval` abierto y `authority='user_cited'`; la confirmación propia de Mnemora confirma esa versión: las operaciones devuelven el nivel efectivo `selected` y su nivel de origen no cambia |
| T142 | C15 | Error devuelto por una operación del núcleo | Viene con código estable (por ejemplo `version_conflict`) y datos, sin frase de interfaz; el comando de terminal traduce el código a español o inglés |
| T143 | C5, §14 | Usuario resuelve un caso `succession` con `approved` | La memoria anterior recupera `status='active'` con una versión nueva desde la última, válida desde ahora, que conserva entidades y evidencia y reevalúa `verified_fact`; si es decisión, confirmada por esa respuesta por la misma vía que aprobar un reemplazo; el caso se cierra con motivo, actor y fecha |
| T144 | C5, §14 | Usuario resuelve un caso `succession` con `rejected` | La memoria anterior sigue `superseded`; el caso se cierra con motivo, actor y fecha |
| T145 | C3, §4 | Candidata de un reemplazo propuesto en `pending_approval` | Tiene `status` calculado como cualquier memoria, pero no es vigente ni aparece en `search` por omisión; pasa a vigente al aprobar |
| T146 | C13 | Absorción de un caso `unconfirmed_decision` al aprobar un reemplazo con `replacement_id` existente | El caso absorbido se cierra con `cause_gone` y queda registro de la absorción; proponer el reemplazo no lo había cerrado |
| T146b | C13 | Cierre de un caso abierto por borrado de la memoria, con otro caso ya cerrado antes | El caso abierto se cierra con `memory_deleted` y queda registro; el ya cerrado conserva su resolución, fecha y quién lo resolvió y pierde su texto |
| T147 | C5, §4 | Decisión en `preliminary` que un agente completa con `update` | Pasa a `active`, queda etiquetada `no confirmada` y abre su caso `approval` (`unconfirmed_decision`) sobre la versión nueva |
| T148 | C3 | `link` `contradicts` o cualquier relación con una memoria de otro proyecto | `not_found`; no se revela que la memoria existe |
| T149 | C16, C15 | Comando de terminal ejecuta un borrado en el corte E5 | No lo trata como caso pendiente; muestra la vista previa, las memorias enlazadas que pueden contener casi el mismo texto, permite marcar cuáles borrar y pide un `reason_code` de la lista fija, en español o inglés, sin entrada interactiva por stdin; pide la confirmación capturada y borra cada marcada con su propio `delete` y su registro |
| T150 | C15 | Reintento de `delete` con la misma clave y otro `memory_id` | `idempotency_conflict`; la otra memoria intacta; no se guarda huella de la petición |
| T151 | C3 | `supersede` creado en un proyecto y después la memoria nueva pasa a `global` | La restricción de ámbito se comprobó al crear la relación; la relación antigua queda como historial y no se muestra a otros proyectos |
| T152 | C10 (confirmada) | `supersede` con una memoria nueva que empezó antes o a la vez que la reemplazada | `valid_until` de la reemplazada igual al instante del reemplazo; `as_of` para fechas anteriores al reemplazo devuelve ambas memorias; desde el reemplazo solo la nueva |
| T153 | C10 (confirmada) | `supersede` con una memoria nueva que empieza en una fecha futura | `valid_until` de la reemplazada igual al `valid_from` de la nueva; la búsqueda normal sin `as_of` sigue devolviendo la anterior etiquetada `scheduled_replacement` hasta esa fecha, y ese día devuelve la nueva |
| T154 | C10, C11, C12 | Reemplazo programado con inicio futuro y memoria anterior | La anterior sigue vigente hasta su `valid_until` cerrado: se devuelve en `search` con `scheduled_replacement`, cuenta como duplicado exacto, como memoria parecida y en `topic_matches`; el recorrido de relaciones la excluye (límite conocido) |
| T155 | C4, C5 | `update` sobre una memoria `superseded` y `update` que cambia el `valid_from` de una memoria que reemplaza a otra | El primer `update` devuelve `version_conflict`, también en la ventana programada; el segundo devuelve `invalid_input`; nada escrito |
| T156 | C5, C13 | `supersede` directo sobre una memoria con un caso `unconfirmed_decision` abierto y otro caso abierto de otra causa | El caso `unconfirmed_decision` se cierra con `cause_gone`; el otro caso sigue abierto |
| T157 | C10 | Aprobar un reemplazo de contenido nuevo cuya anterior tiene su propio fin anterior V, con inicio futuro | El cierre conserva V y nunca lo amplía; puede no haber ninguna memoria vigente entre V y el inicio futuro; la aprobación inserta una versión nueva con `provenance_level='selected'` que conserva la evidencia y las entidades de la candidata |
| T158 | C5 | Agente intenta `supersede` de una memoria global con contenido nuevo | `forbidden`; nada escrito; con una `replacement_id` global existente sí puede |
| T159 | C3, C10, C15 | `history`, `get` y relación `supersedes` de una memoria reemplazada | `history` muestra el `valid_until` original de cada versión; el cierre se ve en `get` y en la relación `supersedes` |
| T160 | C14, C10 | Se borra el reemplazo programado antes de su inicio | No se abre `succession`; el reemplazo queda anulado y el único rastro es el registro de borrado (`replaced_memory_ids`/`replacing_memory_ids`), legible en `history` de la borrada; el `history` de la anterior muestra una entrada neutra con el id de la borrada; la anterior recupera su vigencia original con el `valid_until` de su versión inmutable y vuelve a `active`; si era decisión no confirmada, se reabre su caso `unconfirmed_decision` |
| T161 | C5, C4 | Candidata de contenido nuevo en `pending_approval` que un `agent` intenta `update`, y caso de reemplazo que guarda id y versión de la memoria propuesta | El `update` devuelve `version_conflict` y la candidata no cambia; el caso guarda id y versión de la candidata o de la `replacement_id` existente, y al aprobar esa memoria debe seguir en esa versión |
| T162 | C5 | La versión de la memoria propuesta cambia antes de aprobar el reemplazo, sea la candidata de contenido nuevo o la `replacement_id` existente | `resolve` con `approved` devuelve `version_conflict`; el caso sigue abierto y nada cambia |
| T163 | C5 | Aprobar un reemplazo con una `replacement_id` existente que es una decisión no confirmada, y otro que ya estaba confirmada | En el primero se absorbe el caso `unconfirmed_decision` con `cause_gone` y en la misma transacción se confirma la versión registrada, sin versión nueva, con `provenance_level='selected'`, `authority='user_confirmed'` y su confirmación; en el segundo nada cambia. Si la `replacement_id` no es una decisión, recibe la confirmación del usuario de esa versión (`approve_memory`) |
| T164 | C5 | Un `agent` intenta `update` cambiando solo `content` de una decisión confirmada | Caso `approval` (`cause_code='confirmed_decision_change'`); la memoria no cambia: versión, contenido y confirmación intactos |
| T165 | C5 | El usuario aprueba el cambio propuesto con un `content` que imita líneas de campos (por ejemplo `source: ...` o `scope: global`) | La versión nueva aplica exactamente los valores propuestos mostrados; el contenido queda como texto y no altera `source`, `scope` ni ningún otro campo |
| T166 | C5 | Para cada operación disponible de un `agent` se ejecuta contra una decisión confirmada | La decisión confirmada permanece sin cambios (versión, contenido, confirmación, vigencia); solo se añaden propuestas, evidencia, relaciones y casos; incluye `delete`, `delete_preview` y `cleanup`, que dan `forbidden` |
| T167 | C10, C5 | Aprobar un reemplazo con una `replacement_id` existente que empezó entre la decisión confirmada y la aprobación | La confirmada se cierra en el instante de la aprobación (posterior entre el inicio del reemplazo y la aprobación); `as_of` para una fecha entre el inicio del reemplazo y la aprobación sigue devolviendo la decisión confirmada |
| T168 | C14 | `save` de un agente con el mismo texto después de un borrado, con clave nueva | Se guarda como memoria nueva; no queda rastro del texto borrado |
| T169 | C14 | `delete_preview` sobre una memoria con evidencia, casos y memorias enlazadas | Devuelve solo lectura con lo que se pierde y se conserva, recuentos, memorias enlazadas (reemplazada, reemplazante, candidatas, propuestas que la nombran, contradicciones) y marca de estado; la marca no se guarda |
| T170 | C14 | `delete_preview` y `delete` con memorias enlazadas que pueden contener casi el mismo texto | La persona ve las enlazadas; solo las marcadas se borran, todas en una sola operación y transacción, con su confirmación, un solo motivo y su propio registro; las enlazadas primero y la principal al final; la respuesta lista todas las borradas; si algo cambia o falla no se borra ninguna |
| T171 | C14 | Borrar una memoria con casos ya cerrados antes | Esos casos conservan su `resolution`, fecha y quién los resolvió y pierden su texto; solo los abiertos se cierran con `memory_deleted` |
| T172 | C14 | Borrar una memoria nombrada en la propuesta de un caso de OTRA memoria, y borrar una memoria con una candidata de contenido nuevo propuesta para ella | El caso de la otra memoria se cierra con `memory_deleted` y esa otra memoria no cambia; la candidata queda `rejected`, se conserva y aparece en la lista de memorias enlazadas |
| T173 | C14 | Leer el registro de borrado desde otro proyecto, o con un id inexistente | `not_found`, la misma respuesta que con un id inexistente; si la memoria era global se lee desde cualquier proyecto |
| T174 | C14, C15 | Cadena A←B←C: borrar B (ya reemplazada por C) y luego borrar C | Borrar B no abre nada; borrar C abre `succession` con la anterior superviviente más cercana caminando los registros de borrado |
| T175 | C14 | Borrar una memoria que no estaba en vigor como reemplazo aplicado | No se abre `succession` |
| T176 | C14 | Limpieza física: índice de texto con borrado seguro y bandera de limpieza pendiente en `metadata` | Sin la opción de borrado seguro las palabras sobreviven al borrado, al checkpoint y a `VACUUM`; con ella y `secure_delete` no queda nada tras el checkpoint, sin `VACUUM`; la bandera se escribe en `metadata` en la transacción de borrado y se retira tras truncar el WAL; abrir la base o `status` con `cleanup` reintenta |
| T177 | C3 | Migración a la versión de esquema 4 con una base existente | Añade el registro de borrado inmutable, permite borrar aunque un caso o una propuesta cite la memoria, elimina el texto de casos cerrados solo en la ventana de borrado autorizada y reconstruye el índice de texto |
| T178 | C14 | Prueba de extremo a extremo: un texto marcador colocado en cada lugar que puede guardar contenido | Se borra la memoria y el marcador no aparece en los bytes de ningún archivo de la base de datos; se buscó en `content`, pista, `source`, extracto y ruta de evidencia, entidad, `topic_key`, motivo del caso, cambio propuesto y respuesta guardada |
| T179 | C14 | Reutilizar la clave de una operación sobre una relación o un caso de la memoria borrada, y leer la respuesta guardada de otra memoria que la nombraba | La clave reducida devuelve `memory_deleted`; la respuesta de la otra memoria pierde las entradas que nombran la borrada, o se reduce entera si la mención no se puede quitar |
| T180 | C14, C15 | `get` con `include_deleted` sin `project_id`, `get`/`history` sobre una borrada, y `history` de una viva con reemplazos borrados | `invalid_input` antes de buscar nada; `history` de la borrada muestra su registro y solo los casos de ese proyecto o sin proyecto; `history` de la viva lista sus reemplazos borrados (id y fecha); de un registro global, otro proyecto no ve el origen ni los ids de reemplazo |
| T181 | C14, C10 | Borrar un reemplazo programado en una cadena y borrar una memoria ya reemplazada; vista previa | La vista previa dice qué pasará con la anterior y la marca cubre ese efecto; solo la anterior directa se restaura y las anteriores de la cadena abren `succession`; borrar una ya reemplazada no tiene efecto |
| T182 | C14, C10 | Restaurar la memoria anterior tras borrar su reemplazo y consultar `as_of` anterior y `history` | La versión nueva de la anterior empieza ahora; una memoria borrada nunca vuelve; `as_of` para una fecha anterior no devuelve la restaurada; `history` conserva las fechas originales (límite conocido) |
| T183 | C15 | `status` con `cleanup` y otra petición a la vez, y limpieza que no puede probarse | `invalid_input` al combinar; `complete` solo con prueba |
| T184 | C16, C15 | Comando de terminal borra la principal y una enlazada marcada | Muestra primero la vista previa; solo borra con motivo y marca; comprueba todas las marcas y las borra juntas en una transacción; borra las enlazadas primero y la principal al final; `status --cleanup` para la limpieza |
| T185 | C14 | Una de las memorias elegidas cambia después de la vista previa | `delete` devuelve `version_conflict`; ninguna se borra y no queda registro |
| T186 | C15, C16 | `pending` sin `project_id` con casos abiertos de dos proyectos | Un `person` ve los casos de todos los proyectos; un `agent` recibe `invalid_input` en `project_id`; nada escrito |
| T187 | C13, C15 | Caso `duplicate` abierto entre dos memorias globales | `pending` lo lista en cualquier proyecto sin revelar el proyecto de origen |
| T188 | C13, C15 | `status` con `curate: true` sin `idempotency_key`, con `path` vinculado, con `path` no vinculado y sin `path` | Idempotente por construcción: dos ejecuciones dan el mismo resultado; con `path` vinculado cura ese proyecto y las globales; con `path` no vinculado cura solo las globales y nunca crea proyecto; sin `path`, un `person` cura todo y un `agent` recibe `invalid_input` en `path` |
| T189 | C13 | `duplicate` al final de `supersede`, de una aprobación y de una restauración | Un caso `duplicate` abierto por par sin orden (`memory_id`, `second_memory_id`); repetir la escritura no lo duplica |
| T190 | C13 | Memoria y su reemplazo programado con el mismo contenido, y candidata que no está en vigor | No se abre caso `duplicate` |
| T191 | C13 | `incomplete_memory` y `duplicate` abiertos sobre una memoria que deja de estar en vigor por reemplazo o por vencimiento | Se cierran con `cause_gone` en la siguiente escritura que toca la memoria o en la siguiente curación; el vencimiento por tiempo solo no escribe nada y `pending` nunca escribe |
| T192 | C6, C9 | `file_excerpt` guardado con un commit antiguo y el archivo actual en la carpeta de trabajo | La huella se recalcula sobre el archivo actual y la evidencia es comprobable; el commit es informativo |
| T193 | C13 | Señales con una memoria aislada por varias causas, una con `entities` o `evidence` vacías, dos memorias con la misma `topic_key` y 150 memorias con otra clave compartida | Cada memoria aparece una vez con su lista de motivos; las claves compartidas se listan por clave; cada lista devuelve como máximo 100 entradas en orden estable e informa del total completo |
| T194 | C9 | Cada resultado `unchecked` de `get` | Lleva `reason_code`: `no_fingerprint` sin huella, `file_missing` sin archivo, `file_unreadable` ilegible, enlace simbólico o demasiado grande, `no_worktree` sin `worktree_path`; T30 sigue dando `unchecked` |
| T195 | C9 | Memoria en carpeta sin Git | `get` da `match` o `changed` según la huella; commit e indicador de cambios sin confirmar ausentes |
| T196 | C9, C7 | `code_state` al escribir con ruta absoluta, ruta que escapa del `worktree_path`, secreto en la ruta, archivo ausente, ilegible, enlace simbólico o mayor de 4 MiB, y con ruta relativa válida hasta 4 MiB | Toda ruta rechazada da `invalid_input` en `file_path` y no escribe nada; si la ruta lleva un secreto, la respuesta informa además sus marcadores en `secret_markers`, nunca el valor; el válido registra la huella |
| T197 | C9 | Cliente envía `fingerprint` en `code_state` | `invalid_input`; Mnemora calcula la huella y nunca la acepta como entrada |
| T198 | C9 | `update` sin `code_state` y `update` con `code_state` | Sin `code_state` conserva archivos y huellas de la versión anterior; con `code_state` los sustituye por los recién calculados |
| T199 | C13 | Caso cerrado de una memoria borrada y caso `succession`, frente a una relación, evidencia o caso abierto roto | `broken_reference` examina solo relaciones, evidencia y casos abiertos; el caso cerrado y el `succession` no abren caso |
| T200 | C3 | Migración a la versión de esquema 5 con una base existente | Añade `code_state_files`, `commit` en `memory_versions` y el índice único de `duplicate` por par sin orden; reconstruye el índice de texto |
| T201 | C3, C14 | `delete` de una memoria con estado de código | Elimina sus filas de `code_state_files` |
| T202 | C9 | `get` de una memoria con estado de código en un repositorio cuyo Git no está disponible | `get` nunca ejecuta Git y devuelve `match` o `changed` por huella |

## Preguntas abiertas

Ninguna. Las decisiones que quedaban pendientes están confirmadas por el usuario y se recogen en el cuerpo del documento: confirmación por comando de terminal en la etapa 1 (§16), caducidad solo por `valid_until` (§10), secreto reemplazado conservando el resto (§7), resolución de contradicciones por agente o usuario entre memorias no confirmadas y solo por el usuario si participa una decisión confirmada (§5), y ningún borrado de memoria salvo por autorización del usuario, con registro permanente del borrado (§14).

## Pendientes de resolver con pruebas

Items técnicos, sin decisión de usuario:

- Identificación de clientes de confianza y separación de su puerto.
- Lista blanca local de falsos positivos del filtro de secretos, editable solo por el usuario.
- Tokenización FTS5 para español, inglés, acentos e identificadores de código.
- Manejo de la eliminación física en SQLite: páginas libres, WAL y `secure_delete`.
- Formato del remoto normalizado y detección de clones.
- Algoritmo de huella de archivo y verificación de extractos literales.
- Generación y ordenación de UUIDv7.
- El valor por omisión y el máximo de `limit` en `search` quedaron fijados en §12 y §15.
