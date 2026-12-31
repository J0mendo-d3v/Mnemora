# E3 Autoridad — tareas

Corte E3 de la etapa 1: confirmaciones del usuario, evidencia, casos pendientes, ámbito global y contradicciones.
Documento leído por los escritores: leer hasta `## Log` antes de empezar. Las citas son literales de `docs/especificacion-nucleo.md`.

## Specs

### S1. Modelo de datos (§3)

> | `evidence` | `memory_id`, `added_at_version`, `kind`, `origin`, `command`, `exit_code`, `commit`, `captured_at`, `file_path`, `fingerprint`, `excerpt`, `url`, `source_name` opcional, `source_version` opcional, `retrieved_at` opcional, opcionales según `kind` | `kind` en {`command_result`,`file_excerpt`,`url`,`report`,`uncaptured_command`}. En `url`: `source_name` (biblioteca), `source_version` y `retrieved_at` opcionales; el extracto breve pasa el filtro de secretos y nunca se copia la documentación completa. `origin` en {`trusted_client`,`agent`}; lo asigna el núcleo, nunca el cliente (§6). Añadir o cambiar evidencia no cambia `provenance_level` ni sube `authority`, y reevalúa `verified_fact` (§6). |
> | `relations` | `relation_type`, `from_memory_id`, `to_memory_id`, `reason` opcional | `relation_type` en {`supersedes`,`relates_to`,`contradicts`}. `supersedes` va de la memoria nueva a la reemplazada y solo lo crea `supersede`; su restricción de ámbito (mismo proyecto o ambas globales) se comprueba al crear la relación; si una memoria pasa después a global, la relación antigua queda como historial y no se muestra a otros proyectos. `contradicts` exige `reason` no vacío, es simétrica y puede unir una memoria de proyecto con una global, o dos del mismo proyecto, o dos globales; su caso pertenece al proyecto de la memoria de proyecto cuando una es global y otra de proyecto. Cualquier relación con una memoria de otro proyecto devuelve `not_found`, sin revelar que existe. No puede repetirse para el mismo par sin orden mientras haya un caso `contradiction` abierto. `from_memory_id` distinto de `to_memory_id`. Una memoria reemplazada tiene como máximo un `supersedes` vigente. |
> | `pending_cases` | `kind`, `cause_code`, `project_id`, `memory_id` opcional, `second_memory_id` opcional, `reason` opcional, `proposed_change` opcional, `proposed_fields` opcional, `missing_fields` opcional, `proposed_for_memory_id` opcional, `proposed_for_version` opcional, `status`, `resolution` opcional, `resolution_reason` opcional, `resolved_by_actor_kind` opcional, `resolved_by_person_id` opcional, `resolved_by_agent_id` opcional, `resolved_by_device_id` opcional, `resolved_at` opcional | `kind` en {`approval`,`contradiction`,`mechanical`,`succession`}. `cause_code` en {`duplicate`,`broken_reference`,`entity_missing`,`incomplete_memory`} para mecánicos; {`unconfirmed_decision`,`confirmed_decision_change`,`global_scope`,`voluntary_proposal`} para `approval`; `deletion_succession` para `succession`; `contradiction` para `contradiction`. `status` en {`open`,`closed`}. `resolution` en {`cause_gone`,`memory_deleted`} para mecánicos; {`approved`,`rejected`,`memory_deleted`} para `approval` y `succession`; {`dissolved`,`replaced`,`corrected`,`memory_deleted`} para `contradiction`. Como máximo un caso abierto por (`kind`,`cause_code`,`memory_id`) y, en `contradiction`, uno por par sin orden (`memory_id`,`second_memory_id`). Un caso `approval` abierto por causa `unconfirmed_decision`, `confirmed_decision_change`, `global_scope` o `voluntary_proposal` impide crear otro de la misma causa sobre la misma memoria mientras siga abierto (§5, §15). En `contradiction`, `memory_id` y `second_memory_id` son obligatorios y distintas; `reason` es el motivo declarado por el cliente. `proposed_change` y `reason` pasan por el filtro de secretos. `missing_fields` lista los campos esperados ausentes en `incomplete_memory`. Cerrar un caso exige `resolution_reason` y registra `resolved_by_*` y `resolved_at`, salvo el cierre por borrado (`memory_deleted`), que conserva solo ids, fechas, `kind`, `cause_code` y actor (§14). Los casos de una memoria borrada no se eliminan: quedan cerrados con `resolution='memory_deleted'` y conservan solo ids, `kind`, `cause_code`, fechas y actor (§14). |
> | `user_confirmations` | `memory_id` opcional, `memory_version` obligatoria si se refiere a una memoria, `case_id` opcional, `project_id` opcional, `location_id` opcional, `action`, `person_id`, `device_id`, `captured_at` | Inmutable. Solo la escribe `TrustedClientPort` (§16). La confirmación se aplica a esa versión exacta. `action` en {`approve_decision`,`approve_memory`,`approve_change`,`confirm_global`,`confirm_project_link`,`delete`,`resolve`}; no se admite `select` porque una elección ajena no confirma (§16). *(propuesta)* En `confirm_project_link`, `project_id` y `location_id` son obligatorios y dicen qué proyecto y qué ubicación se confirmaron. |

> **Inmutabilidad y versiones.** Toda versión es inmutable y ninguna operación de proceso elimina una memoria: ni la curación, ni el vencimiento, ni el reemplazo, ni el duplicado, ni la marca de preliminar, ni el rechazo de una propuesta. Solo `delete`, autorizado por el usuario, borra datos de una memoria y deja su registro permanente (§14). `update` inserta una versión nueva y avanza `current_version` cuando cambia un campo versionado: `content`, `retrieval_cue`, `relevance`, `memory_type`, `source`, `epistemic_status`, `provenance_level`, `valid_from`, `valid_until`, `topic_key` o `scope_component`. Todo campo versionado conserva su valor anterior en la versión inmutable y se ve en `history`. No crean versión añadir o corregir evidencia, entidades o relaciones: se escriben en sus tablas con `added_at_version` o `version_added` igual a la versión vigente, sin cambiar `current_version` ni la confirmación de esa versión (§5, §6).
>
> **Trazabilidad de campos mutables de `memories`** *(propuesta)*:
>
> | Campo | Dónde vive el cambio | Cómo se traza |
> |---|---|---|
> | `topic_key` | `memory_versions` (espejo en `memories`) | Versión nueva y `history`; conserva la clave anterior |
> | `scope_component` | `memory_versions` (espejo en `memories`) | Versión nueva y `history`; conserva el componente anterior |
> | `memory_type` | `memory_versions` | Versión nueva y `history` |
> | `scope` | `memories` | Caso `approval` (`global_scope`) y confirmación en `user_confirmations` (`confirm_global`); no cambia sin aprobación |
> | `proposal_state` | `memories` | Caso `approval` abierto, cerrado con `approved`/`rejected`, o `cause_gone` al absorber; `history` lo muestra |
> | `decision_confirmation` | `memories` | Caso `approval` (`unconfirmed_decision`), confirmación en `user_confirmations` y resolución del caso |
> | `status` | `memories` | Versión nueva al completar (preliminary→active), relación `supersedes` con `valid_until` (superseded) y tiempo (expired); casos y `history` |
> | `authority` | Derivado | Se calcula de la versión y sus confirmaciones (§5); no se almacena como entrada |
>
> Ningún cambio de estos campos queda sin rastro: si no cambia la versión, lo registra un caso, una confirmación o una relación.

### S2. Autoridad, propuestas y contradicciones (§5)

> *(propuesta)* `authority` se calcula en el dominio para la versión vigente a partir del nivel efectivo de esa versión y de las confirmaciones del usuario sobre esa versión exacta. Nunca se acepta como entrada: si un cliente envía `authority`, la operación falla con `invalid_input`.
>
> **Decisión confirmada** *(inmutabilidad)*: aprobar nunca reescribe una versión. La versión conserva su nivel de origen para siempre; una confirmación del usuario sobre esa versión exacta hace que las operaciones devuelvan el nivel efectivo `provenance_level='selected'` y `authority='user_confirmed'`. `history` muestra el nivel de origen y la confirmación. Aprobar un cambio o un reemplazo inserta una versión nueva con nivel de origen `selected` y su confirmación; nunca modifica una anterior.
>
> | Condición sobre la versión vigente | `authority` |
> |---|---|
> | Confirmación del usuario sobre esa versión exacta (nivel efectivo `selected`), o nivel de origen `selected` | `user_confirmed` |
> | Nivel de origen `cited` sin confirmación sobre esa versión | `user_cited` |
> | Nivel de origen `declared` sin confirmación sobre esa versión | `agent_declared` |
>
> **Decisión confirmada** *(descripción 9.1 y decisión confirmada para este borrador)*: una memoria es una decisión confirmada solo cuando es de tipo `decision` y el usuario respondió en la confirmación propia de Mnemora (el comando de terminal en la etapa 1; su diálogo en la etapa 3). Una elección hecha en la pregunta de otra herramienta se guarda como `cited`, nunca como `selected`, y abre el caso de confirmación como cualquier decisión no confirmada. Para `cited`, el cliente de confianza puede aportar el mensaje original o la elección como prueba. Lo que solo se cita o se declara permanece sin confirmar hasta que el usuario lo apruebe.
>
> *(propuesta)* Toda memoria de tipo `decision` completa que no sea confirmada al guardarse o al pasar a ese tipo nace con `decision_confirmation='pending'` y abre un caso `approval` (`cause_code='unconfirmed_decision'`) sobre esa versión exacta. Una decisión en `preliminary` no puede confirmarse hasta estar completa: al completarse con `update` pasa a `active`, abre su caso de confirmación y queda etiquetada `no confirmada`; si la completa el usuario por `TrustedClientPort`, su confirmación acompaña a la versión nueva (§4). El usuario lo ve en `pending` y en el comando de terminal (§16), que muestra el contenido propuesto. Al aprobarlo por la vía propia de Mnemora, esa versión queda confirmada; las operaciones devuelven el nivel efectivo `selected` y su nivel de origen no cambia; `decision_confirmation='confirmed'`. Al rechazarlo, la memoria sigue sin confirmar, con `decision_confirmation='declined'`, etiquetada `no confirmada` en `search`, `get` y `pending`, con `authority` según su `provenance_level`, y no se vuelve a preguntar por esa versión. Una versión nueva vuelve a abrir caso si no está confirmada. Solo el usuario confirma; un agente no puede.
>
> *(propuesta)* Reglas que impiden heredar autoridad:
>
> - Una confirmación vale solo para la versión confirmada. Si la versión cambia, la nueva no hereda la confirmación.
> - Si un agente cambia el contenido o el significado de una memoria `cited` o `selected`, la versión nueva nace con `provenance_level='declared'`; nunca hereda `cited` ni `selected`. Excepción: si el único cambio de un agente es `topic_key` o `scope_component` en una memoria que no es una decisión confirmada, con `provenance_level` `cited` o `selected`, no cambia el significado y la versión nueva conserva ese nivel de procedencia (no se convierte en `declared`); `authority` se recalcula con ese nivel.
> - Un cambio hecho por el usuario a través de `TrustedClientPort` incluye su confirmación expresa de la versión nueva: la versión nueva queda confirmada con `provenance_level='selected'` y su confirmación se registra para esa versión. Esa vía es la única que conserva la confirmación al cambiar la memoria; un cambio por cualquier otro actor nunca la conserva.
> - Añadir o corregir evidencia no crea versión ni retira la confirmación de la versión vigente; solo reevalúa `verified_fact` (§6).
> - En una memoria confirmada, `verified_fact` solo lo fija la evidencia comprobable de la versión; un agente no lo sube ni lo rebaja si la evidencia no cambia.
> - Todo cambio de contenido crea una versión nueva y reevalúa `verified_fact` para esa versión (§6).
> - Un agente no puede cambiar `memory_type`, `scope`, `valid_from`, `valid_until`, `epistemic_status`, `topic_key` ni `scope_component` de una decisión confirmada: propone el cambio en un caso `approval` y la memoria no cambia.
> - Un agente no puede llevar una memoria a `global` por `save` ni por `update`: propone; la memoria permanece en su proyecto con un caso `approval`.
> - Un agente no puede enviar `provenance_level` `selected` ni `cited`, ni en `save` ni en `update`: recibe `forbidden`. Un agente solo crea versiones `declared`.
> - Ninguna operación de proceso borra una memoria (§14): la curación, el vencimiento, el reemplazo, el duplicado, la marca de preliminar y el rechazo de una propuesta conservan la memoria y su historial.
>
> *(propuesta)* Matriz de `actor_kind` por acción:
>
> | Acción | `person` (cliente de confianza) | `agent` | `mnemora` |
> |---|---|---|---|
> | Crear memoria en su proyecto | Permitido | Permitido con origen `declared` | — |
> | Crear memoria global | Permitido | Prohibido: propone con caso `approval`; queda en su proyecto | — |
> | Modificar memoria no confirmada | Permitido | Permitido; nace `declared` si cambia contenido de una `cited` o `selected` | Reflejo de estado (`expired`, `preliminary`) |
> | Modificar decisión confirmada | Permitido; la vía de `TrustedClientPort` conserva la confirmación en la versión nueva | Prohibido: propone con caso `approval`; la memoria no cambia | — |
> | Reemplazar memoria no confirmada (`supersede`) | Permitido | Permitido, con historial; nunca por una memoria de otro proyecto | — |
> | Reemplazar decisión confirmada (`supersede`) | Permitido | Prohibido: propone con caso `approval`; la memoria no cambia | — |
> | Proponer un reemplazo voluntario (`propose_only: true`, diferido a la etapa 4) | Permitido (diferido a la etapa 4) | Permitido sobre cualquier memoria en la etapa 4; candidata `pending_approval` y caso `approval`; la memoria no cambia | — |
> | Marcar una contradicción (`link` con `relation_type='contradicts'` o `relationships` en `save`, con motivo) | Permitido | Permitido | — |
> | Resolver caso `contradiction` entre memorias no confirmadas | Permitido | Permitido, con motivo y registro de quién lo hizo | — |
> | Resolver caso `contradiction` en el que participa una decisión confirmada | Permitido | Prohibido (`forbidden`) | — |
> | Llevar a `global` por `save` o `update` | Permitido con confirmación | Prohibido: propone con caso `approval` | — |
> | Registrar `verified_fact` | Permitido con evidencia comprobable | Solo con evidencia comprobable; si no, se rebaja (§6) | — |
> | Añadir evidencia | Permitido | Permitido; no crea versión, no retira confirmación, reevalúa `verified_fact`; no sube `authority` | — |
> | Leer señales y ejecutar curación mecánica (`status` con `curate: true`) | Permitido | Permitido; no usa criterio, no resuelve casos | — |
> | Enlazar memorias (`link`) | Permitido | Permitido | — |
> | Resolver caso `approval` o `succession` | Permitido | Prohibido (`forbidden`) | — |
> | Cerrar caso mecánico | Prohibido (`forbidden`) | Prohibido (`forbidden`) | Se cierra solo cuando desaparece la causa |
> | Confirmar vínculo de proyecto, reubicación o duplicado | Permitido | Prohibido (`forbidden`) | — |
> | Limpieza física (`status` con `cleanup: true`) | Permitido | Prohibido (`forbidden`) | — |
> | Borrado definitivo | Permitido | Prohibido (`forbidden`) | — |
>
> *(propuesta)* Propuestas y aprobación:
>
> - Un cambio propuesto sobre una decisión confirmada crea un caso `approval` con `proposed_change`, `proposed_fields`, `proposed_for_memory_id` y `proposed_for_version`; la memoria no cambia.
> - `supersede` acepta `replacement_id` (memoria existente) o el contenido de una memoria nueva. Un reemplazo propuesto por un agente sobre una decisión confirmada crea, en una sola transacción, una memoria candidata con `proposal_state='pending_approval'`, `proposal_for_memory_id` y `proposal_for_version`, y UN solo caso `approval` (`cause_code='confirmed_decision_change'`), el del reemplazo; no se abre además un caso `unconfirmed_decision` para la candidata.
> - Si el reemplazo apunta a una `replacement_id` existente cuyo caso `unconfirmed_decision` sigue abierto, ese caso se absorbe en el caso del reemplazo: queda cerrado con `resolution='cause_gone'` y el caso del reemplazo lo sustituye. Los demás casos abiertos de esa `replacement_id` (por ejemplo `contradiction`, `mechanical` o de otra causa) no se absorben: siguen abiertos, la siguen, y se muestran al usuario antes de aprobar (§3, §12).
> - Si ya existe un caso `approval` abierto de la misma causa sobre la misma memoria (`confirmed_decision_change`, `global_scope` o `voluntary_proposal`), un segundo `update` o `supersede` no crea ni escribe nada y devuelve `proposal_exists` con `open_case_id`; el agente sabe que su propuesta no quedó guardada.
> - Un agente que trabaja con el usuario puede reemplazar directamente una memoria no confirmada; si lo hace mientras hay una propuesta abierta sobre ella, la propuesta necesita revisión otra vez porque cambió la versión o el estado, no desaparece y el caso sigue abierto (T134).
> - `resolve` con `approved` exige que `expected_version` coincida con `proposed_for_version` y con la versión actual confirmada. Si cambió, devuelve `version_conflict`, el caso sigue abierto y el cambio debe revisarse de nuevo.
> - Aprobar cualquier propuesta de reemplazo cuyo objetivo ya no esté vigente (por ejemplo porque ya fue reemplazado) devuelve `version_conflict` aunque `expected_version` coincida. El caso sigue abierto para que el usuario lo rechace o se rehaga.
> - Aprobar un caso `unconfirmed_decision` confirma la versión propuesta: `provenance_level='selected'`, `decision_confirmation='confirmed'` y confirmación del usuario para esa versión. Rechazarlo deja la memoria sin confirmar con `decision_confirmation='declined'` y sin nuevo caso para esa versión (§17).
> - Al aprobar un cambio se inserta una versión nueva con `provenance_level='selected'` y confirmación del usuario; al aprobar un reemplazo, la candidata pasa a `proposal_state='approved'`, `provenance_level='selected'` y autoridad `user_confirmed`, y la reemplazada pasa a `superseded` con `valid_until` fijado (§10).
> - Al rechazar un reemplazo, la memoria confirmada queda intacta y la candidata queda `proposal_state='rejected'`, `decision_confirmation='declined'`, nunca vigente, fuera de la búsqueda por omisión y sin nueva pregunta para esa versión; la candidata no se borra (§14).
> - Al rechazar un cambio, el cambio propuesto se descarta y la memoria confirmada queda intacta.
> - Un caso `succession` se abre al borrar una memoria que era el reemplazo aplicado de otra que sigue `superseded` (cualquier tipo; no para candidatas pendientes ni rechazadas); `memory_id` es la memoria anterior. Solo el usuario lo resuelve: `approved` la restaura insertando una versión nueva válida desde ahora, de nuevo `active` y confirmada por esa respuesta si es una decisión; `rejected` la deja `superseded` (§14, §4).
> - Un `save` del usuario por `TrustedClientPort` cuyo contenido es duplicado exacto de una memoria existente no crea memoria: devuelve `duplicate_of` y registra la confirmación sobre la memoria y versión existentes: `approve_decision` si es una decisión, `approve_memory` si no (§11).
> - Un `save` o `update` directo del usuario con `scope='global'` por `TrustedClientPort` lleva su propia confirmación `confirm_global`; no requiere un caso de aprobación.
> - Aprobar `global_scope`: la misma memoria (`memory_id` igual) pasa a `scope='global'` con `project_id` nulo y conserva el proyecto de origen en `origin_project_id`, que es procedencia y no se muestra a otros proyectos. Sus vínculos con entidades se trasladan a entidades globales por nombre y tipo. Las relaciones con memorias de su proyecto de origen no se muestran fuera de ese proyecto. Si existe un duplicado exacto entre las memorias globales vigentes (§11), se informa al usuario antes de aprobar y nunca se fusiona por sí mismo; al aprobar, la nueva queda global y el duplicado no cambia (§17).
>
> **Decisión confirmada** *(cambio de memorias no confirmadas)*: el agente que trabaja con el usuario puede hacer `supersede` directamente sobre una memoria que el usuario no ha confirmado, conservando el historial; el curador (etapa 4) solo propone; una decisión confirmada nunca cambia sin el usuario. La matriz, §4 y §15 reflejan esta regla.
>
> *(propuesta)* **Diferido hasta la etapa 4:** `supersede` con `propose_only: true` sobre cualquier memoria crea la candidata `pending_approval` y un caso `approval` sin cambiar la actual. La causa es `voluntary_proposal` solo cuando la memoria no está confirmada; sobre una decisión confirmada usa `confirmed_decision_change`, de modo que una acción nunca se archiva con dos causas. Sigue las reglas de las propuestas sobre decisiones confirmadas (resuelve el usuario, `proposal_exists`, visibilidad y rechazo). El modelo lo admite sin cambio incompatible.
>
> *(propuesta)* Contradicciones:
>
> - Mnemora no decide que dos memorias se contradicen: `save` y `search` devuelven memorias similares como candidatas. Cuando un cliente reconoce una contradicción, clara o dudosa, la marca siempre: `link` con `relation_type='contradicts'` y un `reason` obligatorio, también admitido en `relationships` de `save`. Se crea la relación y, en la misma transacción, un caso `contradiction` abierto por par sin orden de memorias (`memory_id` y `second_memory_id`); como máximo uno por par. Ambas memorias quedan como estaban.
> - `search`, `get` y `pending` muestran la contradicción abierta (etiqueta `contradiction` con el par y el motivo).
> - **Decisión confirmada** *(confirmada para este borrador)*: un `agent` o el usuario pueden resolver una contradicción entre memorias no confirmadas, siempre con motivo y registro de quién lo hizo; si participa una decisión confirmada, solo el usuario, aunque después esa decisión se haya reemplazado o haya caducado. El caso pertenece al proyecto de la memoria de proyecto cuando une una de proyecto con una global; otros proyectos no ven el caso, ni la etiqueta, ni la memoria de proyecto a través de la global. `contradicts` admite un par de proyecto con global; el caso resultante es del proyecto de la memoria de proyecto.
> - Desenlaces de `resolve` para `contradiction`: `dissolved` (contextos distintos, sin conflicto real), `replaced` (una reemplaza a la otra; el reemplazo se hace por `supersede`), `corrected` (una era errónea y se corrigió por `update`). `memory_deleted` es reservado del núcleo al borrar una de las dos (§14).
> - Reemplazar o corregir una de las memorias no cierra el caso por sí solo: el cierre exige `resolution_reason` y registra `resolved_by_actor_kind`, `resolved_by_person_id`, `resolved_by_agent_id` o `resolved_by_device_id` según corresponda, y `resolved_at`. El cierre queda visible en `history` de ambas memorias.

### S3. Evidencia comprobable (§6)

> *(propuesta)* Clases de evidencia y quién asigna el origen:
>
> | `kind` | Descripción | `origin` | Comprobable |
> |---|---|---|---|
> | `command_result` | Resultado de comando capturado por cliente de confianza desde el evento del harness | `trusted_client` | Sí: exige `command`, `exit_code`, `commit`, `captured_at` |
> | `file_excerpt` | Fragmento literal de un archivo | `trusted_client` o `agent` | Sí: exige `file_path`, `commit`, `excerpt` y `fingerprint` que Mnemora recalcula sobre el archivo en ese commit |
> | `url` | Referencia a una URL, con `source_name`, `source_version` y `retrieved_at` opcionales; extracto breve, nunca la documentación completa | `agent` o `trusted_client` | Nunca |
> | `report` | Informe de un agente | `agent` | Nunca |
> | `uncaptured_command` | Comando no capturado por cliente de confianza, incluido un `command_result` que llega por la vía de agente | `agent` | Nunca |
>
> - `origin` lo asigna el núcleo y no se acepta como entrada. Un `command_result` que no llega por `TrustedClientPort` se guarda como `uncaptured_command`.
> - Una URL, un informe o un comando no capturado respaldan como máximo `observation`.
> - Una confirmación del usuario prueba una decisión, no un hecho técnico: no respalda `verified_fact`.
> - **Límite honesto:** Mnemora comprueba que la evidencia existe y coincide; no comprueba que demuestre lógicamente el contenido.
> - Si se pide `verified_fact` sin evidencia comprobable para esa versión, se guarda rebajado y la respuesta lo declara en `epistemic_status_lowered`: `observation` si hay alguna evidencia no comprobable y `inference` si no hay evidencia.
> - Todo `update` que cambie contenido crea una versión nueva y reevalúa `verified_fact` para esa versión: si no tiene evidencia comprobable, se rebaja y la respuesta lo declara.
> - Añadir o corregir evidencia no crea versión (§3). Si la versión declara `verified_fact`, se reevalúa contra la evidencia comprobable y, si no queda ninguna, se rebaja a `observation` o `inference` con `epistemic_status_lowered`; eso vale también para una decisión confirmada, cuya confirmación no se retira. Añadir evidencia no sube por sí solo `observation`, `inference` ni `hypothesis` a `verified_fact`: para eso hace falta un `update` que lo pida y evidencia comprobable.

### S4. Duplicados (§11)

> *(propuesta)* Normalización de contenido: recortar extremos, unir espacios repetidos, minúsculas y forma Unicode NFC.
>
> | Caso | Comportamiento |
> |---|---|
> | Duplicado exacto | Mismo contenido normalizado, mismo `memory_type`, mismo `scope` y mismo `scope_component`; solo dentro del mismo proyecto o entre memorias globales ambas; solo contra memorias vigentes en el instante actual (no reemplazadas ni vencidas) |
> | Duplicado exacto encontrado | No crea otra memoria; añade la evidencia a la existente y devuelve `duplicate_of`. Nunca revela ni adjunta contenido de otro proyecto |
> | Confirmación del usuario sobre un duplicado exacto | Un `save` del usuario por `TrustedClientPort` cuyo contenido es duplicado exacto no crea memoria: devuelve `duplicate_of` y registra la confirmación sobre la versión existente (`approve_decision` si es una decisión, `approve_memory` si no) |
> | Añadir evidencia a una memoria existente | No cambia `provenance_level` ni eleva `authority` |
> | Memoria parecida según la búsqueda por texto | Se devuelve en `candidates` y nunca se fusiona; el cliente juzga y los dudosos pasan a `pending`, como `contradiction` si los marca (§5) |

### S5. Reglas comunes y operaciones (§15)

> *(propuesta)* Reglas comunes:
>
> - Toda operación recibe `actor_kind`, `person_id` cuando corresponda, `agent_id` cuando `actor_kind='agent'` y `device_id`.
> - Las escrituras exigen `idempotency_key`: reintentar con la misma clave devuelve el resultado original sin duplicar; con distinto contenido devuelve `idempotency_conflict`.
> - `update`, `supersede`, `resolve` de aprobación y `delete` exigen `expected_version`; si no coincide, devuelven `version_conflict` y no escriben.
> - Errores tipados con códigos estables: `invalid_input`, `secret_rejected`, `version_conflict`, `not_found`, `forbidden`, `idempotency_conflict`, `schema_too_new`, `proposal_exists`.
> - Cada escritura ocupa una transacción atómica: o se aplica todo o nada.
> - En esta etapa `access_policy` no se almacena: se deriva de `scope` (`project` o `global`). *(propuesta)* Los permisos por cliente llegan con la identificación de clientes (Pendientes de resolver con pruebas).
> - Una escritura rechazada (`secret_rejected`, `invalid_input`, `forbidden`, `version_conflict`) no guarda clave de idempotencia; el reintento se evalúa de nuevo.
> - El motivo de una contradicción y el de su resolución pasan el filtro de secretos (§7).
> - Los textos de interfaz están separados del núcleo: el núcleo devuelve códigos estables y datos, no frases; el comando de terminal y los demás clientes aportan los textos en español o en inglés. Los errores se identifican por su código.
> - Toda escritura cuyo resultado el cliente no recibió se repite con la MISMA `idempotency_key`; el núcleo nunca necesita un resultado «incierto».
> - El comando de terminal de §16 no añade operaciones: sirve para revisar los casos pendientes, confirmar vínculos de proyecto y ejecutar un borrado (desde el corte E5); el borrado no es un caso pendiente.
> - Campos esperados en `save`: `memory_type`, `retrieval_cue`, `epistemic_status` y `relevance`. `confidence` no es campo esperado: si falta, la memoria no es preliminar; cuando se informa, sus valores son `low`, `medium` o `high`, y cualquier otro es `invalid_input`. `entities` y `evidence` vacíos se permiten y se informan. Se rechaza solo si falta `content`, `scope` o `source` (`invalid_input`). `provenance_level` por omisión es `declared`.
> - La respuesta de `save` y `update` informa `missing_fields` y `empty_fields`.
> - `save` y `update` reciben `provenance_level='selected'` solo por la vía de confirmación propia de Mnemora (`TrustedClientPort`); por la vía de un agente o de un cliente que no confirma, `selected` no se acepta como entrada. Una elección capturada de la pregunta de otra herramienta entra como `cited` con su prueba.
> - El comando de terminal de §16 usa `pending` para listar, `resolve` para cerrar casos, `status` con `path` y su confirmación para vínculos y `delete` para borrar, siempre por `TrustedClientPort`.

> | `save` | `person`, `agent` | `content`*, `scope`*, `source`*, `idempotency_key`*; `project_id`* si `scope='project'`; `memory_type`, `retrieval_cue`, `epistemic_status`, `provenance_level`, `entities`, `evidence`, `relevance`, `confidence`, `valid_from`, `valid_until`, `relationships` (incluye `contradicts` con su motivo), `code_state`, `scope_component`, `topic_key` opcionales | `memory_id`, `version`, `status`, `provenance_level`, `authority`, `decision_confirmation`, `epistemic_status`, `epistemic_status_lowered`, `duplicate_of`, `candidates`, `topic_matches`, `pending_case_id`, `missing_fields`, `empty_fields`, `secret_markers` (campo y tipo) | `invalid_input`, `secret_rejected`, `forbidden`, `not_found`, `idempotency_conflict` |
> | `get` | Todos | `memory_id`*; `include_deleted` opcional | Memoria completa con evidencia, resultado de estado de código, relaciones, contradicciones abiertas, casos abiertos, `decision_confirmation`, etiqueta `no confirmada` si es `pending` o `declined`, `pending_proposal` y, en una propuesta, `proposal_state`, `proposal_for_memory_id` y `proposal_for_version`. Si la memoria fue borrada: sin `include_deleted` devuelve `not_found`; con `include_deleted: true` devuelve el registro de borrado de §14 | `invalid_input`, `not_found` |
> | `history` | Todos | `memory_id`* | Versiones (número, fecha, `actor_kind`, `person_id`, `agent_id`, `device_id`, `provenance_level`, campos cambiados) y casos de la memoria, con sus cierres y quién los resolvió; si la memoria fue borrada, el registro de borrado | `invalid_input`, `not_found` |
> | `link` | `person`, `agent` | `from_memory_id`*, `to_memory_id`*, `relation_type`* (`relates_to` o `contradicts`), `idempotency_key`*, `reason`* si `contradicts` | `relation_id`; si `contradicts`, `case_id` y la contradicción visible en `search`, `get` y `pending` | `invalid_input`, `not_found`, `idempotency_conflict` |
> | `update` | `person`, `agent` | `memory_id`*, `expected_version`*, `idempotency_key`*; campos a corregir (incluido `topic_key`) | `memory_id`, versión nueva o `unchanged_version` si solo cambia evidencia, `provenance_level`, `authority`, `decision_confirmation`, campos cambiados, `status`, `epistemic_status_lowered`, `pending_case_id`, `missing_fields`, `secret_markers`; si cambia `topic_key`, `topic_matches` (§11.1) | `invalid_input`, `version_conflict`, `not_found`, `forbidden`, `secret_rejected`, `idempotency_conflict`, `proposal_exists` |
> | `pending` | Todos | `project_id`, `kind` opcionales | Lista de casos abiertos con `case_id`, `kind`, `cause_code`, `memory_id`, `second_memory_id`, `reason`, `proposed_fields`, `missing_fields`, `proposed_for_memory_id`, `proposed_for_version`, propuesta y fecha | `invalid_input`, `not_found` |
> | `resolve` | `person` (también `succession`); `agent` solo `contradiction` entre memorias no confirmadas | `case_id`*, `resolution`*, `resolution_reason`*, `idempotency_key`*; `expected_version`* si es `approval`; `resolution` en {`approved`,`rejected`,`dissolved`,`replaced`,`corrected`} | Caso cerrado con `resolution_reason`, quién lo resolvió y fecha; cambios aplicados. En `succession`, `approved` restaura la anterior con versión nueva desde ahora; `rejected` la deja `superseded` | `invalid_input`, `version_conflict`, `not_found`, `forbidden`, `idempotency_conflict` |

### S6. Aprobación y comando de terminal (§16)

> **Decisión confirmada.** Antes de que exista el adaptador del harness, el usuario confirma por un comando que ejecuta en su propia terminal; el comando tiene tres usos: revisar los casos pendientes y pedir confirmación interactiva, confirmar vínculos de proyecto y borrar una memoria (desde el corte E5), mostrando antes qué se conserva y qué se pierde. El borrado no es un caso pendiente. El comando forma parte de la etapa 1. Límite honesto: un agente con acceso a esa terminal podría ejecutar el comando.
>
> *(propuesta)* El nombre del comando, su sintaxis y sus detalles.
>
> - El núcleo recibe las confirmaciones del usuario por `TrustedClientPort`; solo ese puerto escribe `user_confirmations` y puede originar `selected`, aportar el mensaje o la elección original para `cited`, confirmar vínculos y duplicados y ejecutar `delete`. El comando de terminal usa este puerto y registra `person_id` y `device_id`.
> - **Decisión confirmada.** Solo confirma la respuesta del usuario en la confirmación propia de Mnemora. En la etapa 1 es el comando de terminal; en la etapa 3 será el diálogo del adaptador. Una elección en la pregunta de otra herramienta se guarda como `cited` y abre el caso de confirmación; nunca se guarda como `selected`.
> - **Aislamiento entre proyectos.** Mientras no se identifiquen los clientes, quien llama a los casos de uso puede pasar un `project_id` ajeno. El núcleo nunca mezcla proyectos dentro de una llamada; la separación entre llamadas depende de la identificación de clientes, pendiente técnica.
> - Mnemora impide que un agente que usa la interfaz se conceda autoridad a sí mismo (§5).
> - **No** protege contra un programa que corre con el mismo usuario del sistema operativo, que puede editar la base de datos o hacerse pasar por un cliente de confianza.
> - **Curador externo (etapa 4).** La regla «el curador solo propone» se aplicará en la etapa 4 limitando las operaciones del cliente curador; el núcleo todavía no identifica clientes y `agent_id` es informativo, no una credencial. Por eso, en la etapa 1 nada en el núcleo distingue al curador de otro agente.
> - El comando de terminal lista los casos abiertos de `pending_cases` con su `case_id`, `kind`, `cause_code`, `memory_id`, `second_memory_id`, `reason`, `proposed_fields` y `proposed_for_version`. Antes de pedir confirmación, en un caso `approval` muestra el contenido propuesto junto al contenido actual de la memoria confirmada, con su `provenance_level` y su evidencia, y los demás casos abiertos de la memoria candidata cuando el reemplazo usa una memoria existente. Para el borrado (no es un caso pendiente) muestra antes qué datos esenciales se conservarán en el registro y qué se perderá, y pide la confirmación capturada de §14. El contenido y la evidencia se muestran como datos: los caracteres de control se neutralizan (se escapan o se sustituyen por su representación visible) para que el texto almacenado no pueda alterar la terminal ni escribir secuencias de control. Después pide confirmación interactiva y resuelve el caso con `resolve` o confirma un vínculo de proyecto, todo por `TrustedClientPort`. Si confirma un contenido que es duplicado exacto, registra la confirmación sobre la memoria existente (§11). El rechazo de una decisión no confirmada deja la etiqueta `no confirmada` (§5).

### S7. Pruebas de E3 (§17)

| id | Origen | Caso | Resultado esperado |
|---|---|---|---|
| T07 | §9.2 (confirmada), C5 | Agente guarda con `scope='global'` | Queda en scope `project`; caso `approval` (`cause_code='global_scope'`) en `pending`; no aparece en `search` global desde otro proyecto |
| T08 | §8.1 (confirmada) | Usuario guarda directamente con `scope='global'` por `TrustedClientPort` | `scope='global'`; confirmación `confirm_global` registrada; visible desde otro proyecto |
| T10 | §9.1 (confirmada), C5 | Agente envía `provenance_level='selected'` o `'cited'` | `forbidden`; nada escrito |
| T16b | C7 | Secreto en extracto o comando de evidencia, o en carga de caso pendiente | La evidencia o el caso guardan la marca; la respuesta informa campo y tipo |
| T18 | §9.2 (confirmada), C6 | `verified_fact` con evidencia `url` o `report` | Guardada `observation`; respuesta con `epistemic_status_lowered` |
| T19 | §9.2 (confirmada), C6 | `verified_fact` sin ninguna evidencia | Guardada `inference`; respuesta con `epistemic_status_lowered` |
| T20 | C6 | `verified_fact` con `command_result` capturado por `TrustedClientPort` | Guardada `verified_fact`; `origin='trusted_client'` |
| T21 | C6 | `command_result` enviado por agente, `report` o `uncaptured_command` | No comprobable; se guarda `uncaptured_command` con `origin='agent'`; `verified_fact` se rebaja |
| T22 | C6 | `file_excerpt` con huella que no coincide o `excerpt` ausente | Evidencia no comprobable; `verified_fact` se rebaja |
| T23 | C6 | Usuario confirma una decisión sobre un hecho técnico | Decisión con `authority='user_confirmed'`; no habilita `verified_fact` |
| T45 | §9.1 (confirmada), C4 | Decisión citada sin aprobar | `decision_confirmation='pending'`, caso `approval` abierto, `authority='user_cited'`; al aprobarla por la vía propia de Mnemora, el nivel de origen `cited` se conserva en la versión y las operaciones devuelven el nivel efectivo `selected` y `authority='user_confirmed'`; `history` muestra ambos |
| T49 | C13, C15 | Agente intenta cerrar caso `approval` | `forbidden`; caso abierto |
| T50 | C5 | Agente actualiza el contenido de una memoria `cited` | Versión nueva con `provenance_level='declared'`; `authority='agent_declared'`; no hereda `cited` |
| T51 | C5 | Agente intenta cambiar `memory_type`, `valid_until` o `epistemic_status` de una decisión confirmada | Caso `approval` (`cause_code='confirmed_decision_change'`); tipo, validez, estado epistémico y contenido sin cambios |
| T52 | C5 | Agente intenta `update` con `scope='global'` | Caso `approval` (`cause_code='global_scope'`); `scope` sigue `project` |
| T53 | C6 | `update` de `verified_fact` sin evidencia comprobable para la versión nueva | Versión nueva rebajada; `epistemic_status_lowered` informado |
| T54 | C5 | Confirmación del usuario sobre la versión 1 y luego `update` del usuario por `TrustedClientPort` | La versión 2 es nueva con nivel de origen `selected` y `authority='user_confirmed'`; la versión 1 conserva su origen y la confirmación de la 1 no se mueve |
| T54b | C5 | `update` de una memoria confirmada por un actor que no es el usuario (un agente) | Prohibido: caso `approval`; la memoria no cambia |
| T58 | C11 | Usuario guarda por `TrustedClientPort` un contenido que es duplicado exacto de una memoria existente | No se crea otra memoria; devuelve `duplicate_of` y registra la confirmación sobre la versión existente: `approve_decision` si es decisión, `approve_memory` si no |
| T61 | C2, C15 | Registro de actuación de usuario y agente en `save` y `update` | Cada registro guarda `actor_kind`, `person_id` cuando existe, `agent_id` cuando es agente y `device_id` |
| T61b | C2, C5 | Toda confirmación del usuario | Guarda `person_id` y `device_id` |
| T62 | C6 | Cliente intenta fijar `origin='trusted_client'` en un `command_result` por la vía de agente | El núcleo asigna `origin='agent'` y guarda `uncaptured_command`; no comprobable |
| T70 | C5, C13 | Caso `approval` abierto y una escritura posterior | El caso `approval` nunca se cierra solo |
| T71 | C16 | El comando de terminal lista los casos pendientes y el usuario confirma una propuesta | La lista muestra, antes de preguntar, el contenido propuesto junto al actual con su procedencia y evidencia; la confirmación por `TrustedClientPort` registra `person_id` y `device_id`, resuelve el caso y aplica el cambio |
| T72 | C16 | El usuario rechaza un caso en el comando de terminal | El caso se cierra con `resolution='rejected'`; la memoria confirmada queda intacta |
| T73 | C16 | El comando de terminal intenta confirmar como agente | `forbidden`; el caso sigue abierto |
| T73b | C16, C13 | El comando de terminal intenta cerrar un caso mecánico | `forbidden`; el caso sigue abierto |
| T75 | C5 | Agente guarda una memoria de tipo `decision` con `provenance_level='declared'` | `decision_confirmation='pending'`, caso `approval` sobre esa versión, `authority='agent_declared'`; `pending` y el comando de terminal lo listan |
| T76 | C5 | El usuario aprueba la decisión propuesta del caso anterior | La versión conserva su nivel de origen `declared`; las operaciones devuelven nivel efectivo `selected`, `authority='user_confirmed'`, `decision_confirmation='confirmed'`; `history` muestra origen y confirmación; caso cerrado |
| T77 | C5 | El usuario rechaza una decisión no confirmada | `decision_confirmation='declined'`, etiqueta `no confirmada` en `search` y `get`, sin nuevo caso para esa versión |
| T80 | C5, C6 | Agente añade evidencia a una decisión confirmada | Sin versión nueva (`current_version` igual); la confirmación de la versión se conserva; `verified_fact` reevaluado según §6; `authority` igual |
| T81 | C16 | Caso pendiente cuyo contenido propuesto incluye caracteres de control y secuencias de escape de terminal | El comando los neutraliza antes de mostrar; no se ejecuta ninguna secuencia; muestra propuesta, actual, procedencia y evidencia |
| T85 | C5 | Cliente llama a `link` con `relation_type='contradicts'` y motivo entre dos memorias no confirmadas | Se crea la relación y un solo caso `contradiction` abierto para el par sin orden; ambas memorias sin cambios; `search`, `get` y `pending` muestran la contradicción con el motivo |
| T86 | C5 | Cliente marca la misma contradicción dos veces, en orden inverso, o por `relationships` en `save` | Un solo caso abierto por par sin orden; no se duplica |
| T87 | C5 | `link` `contradicts` sin motivo | `invalid_input`; nada escrito |
| T88 | C5 | Agente resuelve una contradicción entre memorias no confirmadas con `dissolved` y motivo | Permitido: caso cerrado con `resolution_reason`, `resolved_by_actor_kind='agent'`, `resolved_by_agent_id`, `resolved_by_device_id` y `resolved_at`; visible en `history` |
| T89 | C5 | Agente intenta resolver una contradicción en la que participa una decisión confirmada | `forbidden`; caso abierto |
| T90 | C5 | `resolve` de una contradicción sin motivo | `invalid_input`; caso abierto |
| T100 | C5 | Agente propone `global_scope` y el usuario aprueba el caso | Mismo `memory_id`, `scope='global'`, `project_id` nulo, `origin_project_id` conservado y no mostrado a otros proyectos; entidades movidas a globales por nombre y tipo; relaciones con el proyecto de origen no visibles fuera |
| T101 | C5 | Aprobar `global_scope` cuando ya existe una memoria global con el mismo contenido normalizado, tipo y componente | El usuario ve el duplicado exacto antes de aprobar; al aprobar, la nueva queda global y la existente no se fusiona |
| T104 | C5 | Agente envía `provenance_level='selected'` o `'cited'` en `update` | `forbidden`; nada escrito |
| T107 | C5 | `link` `contradicts` entre una memoria de proyecto y una memoria global | Relación y caso `contradiction` del proyecto de la memoria de proyecto; otro proyecto no ve el caso, ni la etiqueta, ni la memoria de proyecto a través de la global |
| T109 | C5 | Dos agentes proponen a la vez un mismo cambio de una decisión confirmada | El primer caso se crea; el segundo devuelve `proposal_exists` con `open_case_id`; no escribe nada |
| T114 | C11 | `save` con `topic_key` que coincide con una decisión confirmada | `topic_matches` la muestra; el agente solo puede proponer `supersede`/`update` con caso `approval`; la confirmada no cambia |
| T123 | C3, C5 | Agente cambia solo `scope_component` o `topic_key` de una memoria `cited` no confirmada | Versión nueva con `provenance_level='cited'`; `authority='user_cited'`; `history` muestra el cambio |
| T124 | C3, C5 | Agente cambia el contenido de una memoria `cited` no confirmada | Versión nueva con `provenance_level='declared'`; no aplica la excepción |
| T125 | C3, C5 | Cambio de `scope_component` en una memoria `cited` no confirmada y luego en `history` | El componente anterior se conserva en la versión inmutable; el nuevo es el vigente |
| T126 | C3, C5 | Cambio de `scope` por aprobación de `global_scope` | El cambio queda trazado por el caso `approval` y la confirmación `confirm_global`; `history` lo muestra |
| T127 | C5 | Agente intenta cambiar `topic_key` o `scope_component` de una decisión confirmada | Caso `approval`; la confirmada no cambia |
| T128 | C6 | Evidencia `url` con `source_name`, `source_version` y `retrieved_at` y `verified_fact` pedido | Guardada `observation`; `epistemic_status_lowered`; la evidencia no es comprobable |
| T129 | C6 | Evidencia `url` con un extracto que contiene un secreto | El extracto pasa el filtro de secretos; la respuesta informa campo y tipo; no se guarda el valor |
| T137 | C5 | Agente cambia solo `topic_key` o `scope_component` de una memoria `selected` que no es decisión confirmada | Versión nueva con `provenance_level='selected'`; `authority='user_confirmed'`; `history` muestra el cambio |
| T141 | §9.1 (confirmada), C5 | Cliente de confianza guarda una elección hecha en la pregunta de otra herramienta | Se guarda con `provenance_level='cited'`, `decision_confirmation='pending'`, caso `approval` abierto y `authority='user_cited'`; la confirmación propia de Mnemora confirma esa versión: las operaciones devuelven el nivel efectivo `selected` y su nivel de origen no cambia |
| T142 | C15 | Error devuelto por una operación del núcleo | Viene con código estable (por ejemplo `version_conflict`) y datos, sin frase de interfaz; el comando de terminal traduce el código a español o inglés |
| T147 | C5, §4 | Decisión en `preliminary` que un agente completa con `update` | Pasa a `active`, queda etiquetada `no confirmada` y abre su caso `approval` (`unconfirmed_decision`) sobre la versión nueva |
| T148 | C3 | `link` `contradicts` o cualquier relación con una memoria de otro proyecto | `not_found`; no se revela que la memoria existe |

## Tasks

| id | Task | Specs | Tests | Depends | Zona delicada | Route | Status | Commit |
|---|---|---|---|---|---|---|---|---|
| E3T0 | Refuerzo de pruebas de E1 y E2 según la auditoría de trazabilidad: T99 (reintento tras `version_conflict`), T41 y T42 (por el caso de uso `search`), T57 (por `save`) y cinco pruebas débiles. T66 espera a E3T1 y T16 y T67 esperan una decisión del usuario | S5 | T99, T41, T42, T57 | — | pruebas | gentle-ai-worker | [x] | c2ed2aa |
| E3T1 | Almacenamiento: esquema v3 con `pending_cases`, `relations` y `evidence`, unicidad de casos abiertos, migración desde v2 que abre los casos de decisiones ya guardadas (D-E3-1), y puertos | S1 | — | — | base de datos | gentle-ai-worker | [x] | 37938f3, f4e770c |
| E3T2 | Evidencia en `save`, `update` y `get`: tipos, origen asignado por el núcleo, `verified_fact` según evidencia, filtro de secretos; evidencia sumada en duplicados | S1, S2, S3, S4, S5 | T16b, T18, T19, T20, T21, T22, T53, T62, T128, T129 | E3T1 | autoridad, secretos | gentle-ai-worker | [x] | dad6367, bd35dfc |
| E3T3 | Decisiones sin confirmar: caso `unconfirmed_decision`, operaciones `pending` y `resolve`, confirmación por versión | S1, S2, S5, S6 | T23, T49, T70, T75, T76, T77, T80, T147 | E3T2 | autoridad | gentle-ai-worker | [x] | e330e19, 097b754 |
| E3T4 | Propuestas del agente: `confirmed_decision_change` y `global_scope`, `proposal_exists`, aprobación y rechazo | S1, S2, S4, S5 | T07, T51, T52, T54b, T100, T101, T109, T114, T126, T127 | E3T3 | autoridad, base de datos | gentle-ai-worker | [x] | 857328a, 5d901be |
| E3T5 | Vía de confianza del usuario: `selected`, `cited`, ámbito global y confirmaciones en `save` y `update` | S2, S4, S5, S6 | T08, T10, T45, T54, T58, T61, T61b, T104, T141 | E3T4 | autoridad | gentle-ai-worker | [x] | 172e61c |
| E3T5b | Correcciones de la revisión de E3T5: verificar cada aviso R3-001 a R3-006 y R4-001 y arreglar los reales; la migración de R3-005 se decide aparte | S2, S4, S5 | — | E3T5 | autoridad | gentle-ai-worker | [ ] | - |
| E3T6 | Herencia de procedencia cuando un agente cambia una memoria `cited` o `selected` | S2 | T50, T123, T124, T125, T137 | E3T5 | autoridad | gentle-ai-worker | [ ] | - |
| E3T7 | Relaciones y contradicciones: `link`, `relationships`, etiquetas y resolución | S1, S2, S5 | T85, T86, T87, T88, T89, T90, T107, T148 | E3T4 | autoridad | gentle-ai-worker | [x] | 4746485, 3b482b6 |
| E3T8a | Presentación en terminal: textos en español e inglés a partir de códigos y neutralización de caracteres de control | S5, S6 | T81 (función), T142 (textos) | — | — | gentle-ai-worker | [x] | 73def4d |
| E3T8b | Comando de terminal `cmd/mnemora`: listar, resolver y confirmar vínculos, con salida neutralizada | S5, S6 | T71, T72, T73, T73b, T81, T142 | E3T5, E3T7, E3T8a | vía de confirmación del usuario | gentle-ai-worker | [ ] | - |

## Decisions

- D-E3-1. La migración v2→v3 abre un caso `approval` / `unconfirmed_decision` por cada decisión `active` con `decision_confirmation='pending'` (D5 de E1), sobre su versión vigente. Las decisiones `preliminary` abren el suyo al completarse (§5).
- D-E3-2. Al aprobar `global_scope`, los vínculos de la versión vigente pasan a verse como entidades globales sin borrar ni reescribir filas de `memory_entities`, que son inmutables (D12): se añaden vínculos a entidades globales y los de proyecto quedan como historial, no visibles fuera de su proyecto. No se crea versión nueva, porque `scope` no es un campo versionado (§3).
- D-E3-3. La vía de confianza sigue siendo un punto de entrada del núcleo y no un puerto (D8 de E1).
- D-E3-4. El mensaje o la elección que respalda un `cited` se guarda como evidencia `report` con origen `trusted_client`; no hace comprobable un `verified_fact`.
- D-E3-5. T33b: la parte de T33 aplazada en D-E2-1 (sumar evidencia a la memoria existente al guardar un duplicado) entra en E3T2.
- D-E3-6. T16b se reparte: la evidencia en E3T2 y la carga de un caso (`proposed_change`, `reason`) en E3T4 y E3T7. De T100, la visibilidad de relaciones se prueba en E3T7, cuando existan.
- D-E3-7. Siguen fuera de E3: el caso mecánico `duplicate` (E6), `supersede`, `as_of` y las propuestas de reemplazo (E4), y `delete` (E5). Sus entradas se rechazan con `invalid_input`. T73b siembra el caso mecánico a través del almacén.
- D-E3-8. Las tareas con zona delicada (base de datos, autoridad, secretos) llevan revisión independiente antes de fusionarse, según la regla del usuario (L6 de E1).
- D-E3-9. Convenio vigente de E1 y E2: código, pruebas y commits en inglés; documentos en español; prueba primero; `gofmt`, `go vet` y `go test ./...` en verde.
- D-E3-10. Trabajo en paralelo pedido por el usuario (L2), por etapas y con cada escritor en su propio worktree y rama: (1) E3T1 y E3T8a; (2) E3T2 y E3T3; (3) E3T4 y E3T7; (4) E3T5; (5) E3T6 y E3T8b. Una etapa empieza cuando la anterior está integrada y en verde en `feat/e3-authority`. T23 y T80 necesitan E3T2 y E3T3 juntas, así que se prueban al integrar la etapa 2. Nunca hay más de dos escritores a la vez, porque casi todas las tareas tocan `save` y `update`.
- D-E3-11. Una ruta con un secreto se rechaza con `invalid_input` sobre `path` y nunca se guarda tapada (D13 de E1), porque la ruta es identidad. El usuario eligió esta opción el 2026-12-30. Las filas T16 y T67 de `docs/especificacion-nucleo.md` y cualquier texto de §7 y §8 que diga «marcar» para una ruta se corrigen en un escritor de solo documentación cuando quede un hueco (máximo dos escritores, D-E3-10); después T16 y T67 quedan cubiertas por `internal/app/t5_d13_test.go`.
- D-E3-12. El caso abierto de una decisión sigue a la versión vigente (L6 de E3T3).
- D-E3-13. Un save de confianza cuyo contenido es duplicado exacto de una decisión con caso `unconfirmed_decision` abierto registra la confirmación sobre la versión exacta, cierra el caso con `resolution='cause_gone'` (actor núcleo `mnemora`, motivo `confirmed_by_user`, fecha del reloj) y pone `decision_confirmation='confirmed'`. Solo el núcleo cierra así; los clientes siguen sin poder cerrar un caso `approval` con `cause_gone` (probado).
- D-E3-14. En la vía de confianza, un `save`/`update` sin `provenance_level` explícito nace `selected` y confirmado: §5 prevalece sobre el «por omisión `declared`» de §15.
- D-E3-15. En un save `cited`, el núcleo sintetiza la evidencia `report` con origen `trusted_client` cuando el cliente no la envía (D-E3-4); si el cliente la envía, se usa la del cliente.

## Log

- **L1 (2026-12-30) — arranque:** el usuario aprobó «si vamos¡¡¡¡» a la propuesta de corregir E2, fusionar y empezar E3, y después ordenó la fusión con «fusionalo». Los 9 PRs de E1 y E2 quedaron en `main` (025cb80) y E3 sale de ahí en la rama `feat/e3-authority`.
- **L2 (2026-12-30) — trabajo en paralelo:** «podemos avanzar con multiagente, revisa si es viable y haslo». Viable en parte: se organiza en las etapas de D-E3-10.
- **L3 (2026-12-30) — auditoría de pruebas de E1 y E2:** 42 de 49 cubiertas, 7 parciales, ninguna sin probar. Cinco huecos son de pruebas (E3T0, más T66 en la etapa 2). T16 y T67 divergen de D13: la especificación pide marcar el secreto en una ruta y D13 la rechaza con `invalid_input`; queda a decisión del usuario.
- **L4 (2026-12-30) — decisión sobre rutas con secretos:** el usuario eligió «Rechazar y corregir la especificación». Ver D-E3-11.
- **L5 (2026-12-30) — etapa 1 integrada:** E3T0, E3T1 y E3T8a quedan hechas y fusionadas en `feat/e3-authority` junto a la corrección de la especificación (T16 y T67, D-E3-11). La revisión nativa de E3T1 (`review-0d196ab2d6428fc7`) halló que un caso de contradicción no podía cerrarse al borrar su memoria; se corrigió en f4e770c con pruebas para cada tipo de caso y el validador aprobó. Quedan dos avisos sin bloquear: las restricciones de `memory_versions` renombradas en el esquema v1 hacen que las bases nuevas y las migradas nombren distinto algunas restricciones, y conviene deshacerlo en una limpieza aparte. La revisión de E3T8a (`review-478b670546091133`) dejó cinco avisos de pruebas, que recoge E3T8b.
- **L6 (2026-12-30) — etapa 2 integrada:** E3T2 (evidencia y hechos verificados) y E3T3 (decisiones sin confirmar, pending y resolve) terminadas, cada una con revisión independiente cerrada y aprobada: la de evidencia halló tres críticos (secreto sin filtrar en campos de metadatos, carrera de enlaces simbólicos, aviso de bajada falso) corregidos en bd35dfc; la de decisiones halló el caso que quedaba apuntando a la versión vieja, corregido con la regla del caso que sigue a la versión vigente (097b754, registrada como decisión en memoria). La investigación de odd/research se separó en research/embeddings a petición del usuario para que las revisiones cupieran, y se re-fusionó al integrar. Quedan abiertos: T23 y T80 (evidencia con decisiones, en la integración de la etapa 3), T66 (la comprobación de casos sobre escrituras rechazadas) y los avisos no bloqueantes de las dos revisiones (límite de filas de evidencia por memoria, base distinta entre guardar y leer en proyectos con varias ubicaciones, get re-verifica sin caché, comando de terminal debe enviar siempre expected_version). La rama de decisiones tenía también un linaje detenido por un binding malformado (corrected_candidate_unavailable); su corrección se revisó en un linaje nuevo.
- **L7 (2026-12-30) — etapa 3 integrada:** E3T4 (propuestas del agente y ámbito global) y E3T7 (contradicciones y `link`) terminadas, cada una con revisión independiente cerrada y aprobada. La revisión de propuestas halló que las propuestas se aplicaban a todos los actores (una persona veía descartado su cambio sobre una decisión confirmada); corregido en 5d901be: solo el agente propone, la persona aplica, y un agente que mezcla propuesta con ediciones corrientes ve anotado lo no aplicado. La revisión de contradicciones halló un oráculo de existencia entre proyectos (T148); corregido en 3b482b6: respuesta idéntica para id inexistente y ajeno, y el tipo de relación se recorta en save como en link. Al integrar se actualizaron dos fixtures que fijaban como rechazadas entradas ya admitidas (relationships en save y agente global); la causa voluntary_proposal sigue siendo la entrada de corte posterior rechazada. Quedan abiertos: T23 y T80 (evidencia con decisiones), T66 ya cubierto por E3T4, avisos no bloqueantes para la etapa 6 (límite de filas de evidencia, base estable entre guardar y leer, get re-verifica sin caché) y el requisito del comando de enviar expected_version al rechazar.
- **L8 (2026-12-31) — etapa 4 integrada:** E3T5 (vía de confianza del usuario) terminada con test-first y diferencial contra la base. Antes de la revisión, una auditoría de cobertura del coordinador halló tres huecos de especificación que el usuario decidió (D-E3-13, D-E3-14, D-E3-15) y entraron en la unidad. Revisión nativa de riesgo alto (linaje `review-2607393c4cf29cef`, lentes riesgo/resiliencia/fiabilidad, 3 revisores + refutador): un crítico R1-001 — un agente podía arrancar la confirmación de una memoria `selected` añadiendo solo evidencia, porque el candidato de no-cambio se construía con la procedencia admitida y no con la almacenada — corregido en la misma unidad (corrección de 118 líneas, presupuesto 200; commit enmendado a 172e61c) y aceptado por el validador dirigido; autoridad aprobada y quemada, acuse ejecutado. Avisos no bloqueantes pasan a E3T5b: R3-001 (save global de agente sin proyecto devuelve proyecto vacío en vez de `invalid_input`), R3-002 (`cited`+global no escribe `confirm_global`), R3-003 (global directo sobre decisión pendiente deja autoridad confirmada con etiqueta y caso pendientes), R3-004 (duplicado confirma una decisión `preliminary`), R3-005 (CHECK `ck_resolution_pair` ampliado editando el esquema en sitio: una base v3 anterior conserva la restricción vieja; sin base publicada afectada, la migración se decide aparte), R3-006 (no-op de confianza comparado con la procedencia pedida) y R4-001 (el update de confianza no absorbe el caso de la versión anterior ni el `global_scope` de un agente; reclamo inferido del diff y truncado a 1.024 bytes). El update de confianza que solo añade evidencia no crea versión ni toca confirmación (regresión añadida).
