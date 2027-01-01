# E4 Cambiar — tareas

Corte E4 de la etapa 1: cierre de vigencias por reemplazo, propuestas de reemplazo sobre decisiones confirmadas, `as_of` y contradicciones con memorias reemplazadas.
Documento leído por los escritores: leer hasta `## Log` antes de empezar. Las citas son literales de `docs/especificacion-nucleo.md`.

## Specs

### S1. Relación `supersedes` (§3)

> | `relations` | `relation_type`, `from_memory_id`, `to_memory_id`, `reason` opcional | `relation_type` en {`supersedes`,`relates_to`,`contradicts`}. `supersedes` va de la memoria nueva a la reemplazada y solo lo crea `supersede`; su restricción de ámbito (mismo proyecto o ambas globales) se comprueba al crear la relación; si una memoria pasa después a global, la relación antigua queda como historial y no se muestra a otros proyectos. `contradicts` exige `reason` no vacío, es simétrica y puede unir una memoria de proyecto con una global, o dos del mismo proyecto, o dos globales; su caso pertenece al proyecto de la memoria de proyecto cuando una es global y otra de proyecto. Cualquier relación con una memoria de otro proyecto devuelve `not_found`, sin revelar que existe. No puede repetirse para el mismo par sin orden mientras haya un caso `contradiction` abierto. `from_memory_id` distinto de `to_memory_id`. Una memoria reemplazada tiene como máximo un `supersedes` vigente. |

### S2. Propuestas de reemplazo y aprobación (§5)

> *(propuesta)* Propuestas y aprobación:
> - `supersede` acepta `replacement_id` (memoria existente) o el contenido de una memoria nueva. Un reemplazo propuesto por un agente sobre una decisión confirmada crea, en una sola transacción, una memoria candidata con `proposal_state='pending_approval'`, `proposal_for_memory_id` y `proposal_for_version`, y UN solo caso `approval` (`cause_code='confirmed_decision_change'`), el del reemplazo; no se abre además un caso `unconfirmed_decision` para la candidata.
> - Si el reemplazo apunta a una `replacement_id` existente cuyo caso `unconfirmed_decision` sigue abierto, ese caso se absorbe en el caso del reemplazo: queda cerrado con `resolution='cause_gone'` y el caso del reemplazo lo sustituye. Los demás casos abiertos de esa `replacement_id` (por ejemplo `contradiction`, `mechanical` o de otra causa) no se absorben: siguen abiertos, la siguen, y se muestran al usuario antes de aprobar (§3, §12).
> - Si ya existe un caso `approval` abierto de la misma causa sobre la misma memoria (`confirmed_decision_change`, `global_scope` o `voluntary_proposal`), un segundo `update` o `supersede` no crea ni escribe nada y devuelve `proposal_exists` con `open_case_id`; el agente sabe que su propuesta no quedó guardada.
> - Un agente que trabaja con el usuario puede reemplazar directamente una memoria no confirmada; si lo hace mientras hay una propuesta abierta sobre ella, la propuesta necesita revisión otra vez porque cambió la versión o el estado, no desaparece y el caso sigue abierto (T134).
> - `resolve` con `approved` exige que `expected_version` coincida con `proposed_for_version` y con la versión actual confirmada. Si cambió, devuelve `version_conflict`, el caso sigue abierto y el cambio debe revisarse de nuevo.
> - Aprobar cualquier propuesta de reemplazo cuyo objetivo ya no esté vigente (por ejemplo porque ya fue reemplazado) devuelve `version_conflict` aunque `expected_version` coincida. El caso sigue abierto para que el usuario lo rechace o se rehaga.
> - Al aprobar un cambio se inserta una versión nueva con `provenance_level='selected'` y confirmación del usuario; al aprobar un reemplazo, la candidata pasa a `proposal_state='approved'`, `provenance_level='selected'` y autoridad `user_confirmed`, y la reemplazada pasa a `superseded` con `valid_until` fijado (§10).
> - Al rechazar un reemplazo, la memoria confirmada queda intacta y la candidata queda `proposal_state='rejected'`, `decision_confirmation='declined'`, nunca vigente, fuera de la búsqueda por omisión y sin nueva pregunta para esa versión; la candidata no se borra (§14).
> **Decisión confirmada** *(cambio de memorias no confirmadas)*: el agente que trabaja con el usuario puede hacer `supersede` directamente sobre una memoria que el usuario no ha confirmado, conservando el historial; el curador (etapa 4) solo propone; una decisión confirmada nunca cambia sin el usuario. La matriz, §4 y §15 reflejan esta regla.
> *(propuesta)* **Diferido hasta la etapa 4:** `supersede` con `propose_only: true` sobre cualquier memoria crea la candidata `pending_approval` y un caso `approval` sin cambiar la actual. La causa es `voluntary_proposal` solo cuando la memoria no está confirmada; sobre una decisión confirmada usa `confirmed_decision_change`, de modo que una acción nunca se archiva con dos causas. Sigue las reglas de las propuestas sobre decisiones confirmadas (resuelve el usuario, `proposal_exists`, visibilidad y rechazo). El modelo lo admite sin cambio incompatible.

### S3. Contradicciones y reemplazo (§5)

> *(propuesta)* Contradicciones:
>
> - Mnemora no decide que dos memorias se contradicen: `save` y `search` devuelven memorias similares como candidatas. Cuando un cliente reconoce una contradicción, clara o dudosa, la marca siempre: `link` con `relation_type='contradicts'` y un `reason` obligatorio, también admitido en `relationships` de `save`. Se crea la relación y, en la misma transacción, un caso `contradiction` abierto por par sin orden de memorias (`memory_id` y `second_memory_id`); como máximo uno por par. Ambas memorias quedan como estaban.
> - `search`, `get` y `pending` muestran la contradicción abierta (etiqueta `contradiction` con el par y el motivo).
> - **Decisión confirmada** *(confirmada para este borrador)*: un `agent` o el usuario pueden resolver una contradicción entre memorias no confirmadas, siempre con motivo y registro de quién lo hizo; si participa una decisión confirmada, solo el usuario, aunque después esa decisión se haya reemplazado o haya caducado. El caso pertenece al proyecto de la memoria de proyecto cuando une una de proyecto con una global; otros proyectos no ven el caso, ni la etiqueta, ni la memoria de proyecto a través de la global. `contradicts` admite un par de proyecto con global; el caso resultante es del proyecto de la memoria de proyecto.
> - Desenlaces de `resolve` para `contradiction`: `dissolved` (contextos distintos, sin conflicto real), `replaced` (una reemplaza a la otra; el reemplazo se hace por `supersede`), `corrected` (una era errónea y se corrigió por `update`). `memory_deleted` es reservado del núcleo al borrar una de las dos (§14).
> - Reemplazar o corregir una de las memorias no cierra el caso por sí solo: el cierre exige `resolution_reason` y registra `resolved_by_actor_kind`, `resolved_by_person_id`, `resolved_by_agent_id` o `resolved_by_device_id` según corresponda, y `resolved_at`. El cierre queda visible en `history` de ambas memorias.

### S4. Tiempo y vigencia (§10)

> *(propuesta)*
> - Tiempo de validez: `valid_from` y `valid_until`. Tiempo de registro: `created_at` y las versiones.
> - `search` consulta por defecto memorias vigentes en el instante actual. La vigencia se calcula en la consulta: `valid_from` menor o igual que el instante y `valid_until` nulo o mayor que el instante. No depende de que la curación haya corrido; `status='expired'` es solo reflejo (§4).
> - `supersede` cierra la validez: fija el `valid_until` de la memoria reemplazada al `valid_from` de la nueva.
> - **Decisión confirmada** *(usuario, 2027-01-01)*. Si la memoria nueva empezó antes o a la vez que la reemplazada, la reemplazada termina en el momento del reemplazo: su `valid_until` es el instante del reemplazo, no el `valid_from` de la nueva. Las consultas para fechas anteriores al reemplazo muestran ambas memorias.
> - **Decisión confirmada** *(usuario, 2027-01-01)*. Si la memoria nueva empieza en una fecha futura, hasta ese día la búsqueda normal devuelve la anterior, marcada como con reemplazo programado; ese día aparece la nueva.
> - `as_of` devuelve las memorias cuya validez contiene esa fecha: la reemplazada aparece hasta el fin de su validez, etiquetada `superseded`; desde el inicio de la nueva aparece la nueva, y si la nueva empezó antes o a la vez que la reemplazada, las fechas anteriores al reemplazo muestran ambas. Sin `as_of`, la reemplazada no se devuelve, salvo que su reemplazo empiece en una fecha futura: hasta ese día se sigue devolviendo la anterior, marcada como con reemplazo programado.
> - **Decisión confirmada.** Una memoria caduca solo si tiene `valid_until`, nunca por antigüedad ni por tipo. Una decisión antigua con validez vigente se sigue devolviendo.
> - Si `valid_from` falta, se usa `created_at`.

### S5. Operaciones `search`, `supersede` y `resolve` (§15)

> | `search` | Todos | `query`*, `project_id`*; `scope_filter` (`project`\|`global`\|`both`), `status_filter`, `as_of`, `topic_key`, `limit`, `include_proposals` opcionales | Índice breve de §12 | `invalid_input`, `not_found` |
> | `supersede` | `person`; `agent` sobre memoria no confirmada (regla confirmada §5); sobre decisión confirmada `agent` solo propone. `propose_only` (diferido a la etapa 4) se marca aparte | `memory_id`*, `expected_version`*, `idempotency_key`*, y o bien `replacement_id` o bien el contenido de una memoria nueva; `propose_only` opcional (diferido a la etapa 4) | `status` de la reemplazada, `valid_until` fijado, `relation_id`, `pending_case_id`, `proposal_state` y `memory_id` de la candidata | `invalid_input`, `version_conflict`, `not_found`, `forbidden`, `idempotency_conflict`, `proposal_exists` |
> | `resolve` | `person` (también `succession`); `agent` solo `contradiction` entre memorias no confirmadas | `case_id`*, `resolution`*, `resolution_reason`*, `idempotency_key`*; `expected_version`* si es `approval`; `resolution` en {`approved`,`rejected`,`dissolved`,`replaced`,`corrected`} | Caso cerrado con `resolution_reason`, quién lo resolvió y fecha; cambios aplicados. En `succession`, `approved` restaura la anterior con versión nueva desde ahora; `rejected` la deja `superseded` | `invalid_input`, `version_conflict`, `not_found`, `forbidden`, `idempotency_conflict` |

### S6. Casos de prueba (C17)

> | T05 | §9.2 (confirmada), C5 | Agente intenta `supersede` sobre decisión confirmada | Caso `approval` (`cause_code='confirmed_decision_change'`) y candidata `pending_approval`; `pending` y `get` muestran la propuesta apuntando a la confirmada; la confirmada intacta |
> | T06 | C5 | Propuesta sobre versión 1, la memoria pasa a versión 2 y el usuario aprueba | `version_conflict`; caso abierto; memoria sin cambios |
> | T32b | C10 | Memoria con `valid_until` pasado, consulta `as_of` y `get` | Visible con `as_of` dentro del rango; `get` muestra vigencia calculada |
> | T57b | C11 | Mismo contenido que una memoria reemplazada | No es duplicado; se guarda una memoria nueva |
> | T63 | C10 | `supersede` y consulta `as_of` antes y después del inicio de la nueva | `valid_until` de la vieja igual al `valid_from` de la nueva; `as_of` anterior devuelve la vieja etiquetada `superseded`; posterior devuelve la nueva |
> | T64 | C5 | Propuesta de reemplazo pendiente de aprobación | Fuera de `search` por omisión; con `include_proposals` aparece etiquetada `pending_approval` y con `proposal_for_memory_id`; `get` y `pending` la muestran como propuesta no aprobada |
> | T65 | C5 | Aprobación y rechazo de una propuesta de reemplazo | Aprobada: candidata `approved` confirmada y vieja `superseded`; rechazada: `proposal_state='rejected'`, nunca vigente y fuera de `search` por omisión |
> | T78 | C5, §9.2 (confirmada) | Agente hace `supersede` de una memoria no confirmada por otra del mismo proyecto | Permitido: la vieja queda `superseded` con `valid_until` fijado y relación `supersedes`; `history` conserva ambas |
> | T79 | C5 (confirmada) | `supersede` con una memoria de otro proyecto como reemplazo | `not_found`, la misma respuesta que con un id inexistente; nada escrito (T108, proyecto contra global, sigue siendo `invalid_input`) |
> | T91 | C5 | Se reemplaza una de las dos memorias de una contradicción abierta y luego el usuario resuelve con `replaced` y motivo | El reemplazo no cierra el caso por sí solo; al resolver queda cerrado con `resolved_by_person_id`, motivo y fecha |
> | T93 | C5 | Agente hace `supersede` de una decisión confirmada con el contenido de una memoria nueva | En una transacción: candidata `pending_approval` y UN caso `approval` (el reemplazo); ningún caso `unconfirmed_decision`; `pending` muestra el caso con la propuesta |
> | T94 | C5 | Agente hace `supersede` de una decisión confirmada con una `replacement_id` cuyo caso `unconfirmed_decision` está abierto | Ese caso se absorbe: `cause_gone`; queda solo el caso del reemplazo |
> | T95 | C5 | El usuario aprueba el reemplazo pendiente | Candidata `approved`, con nivel de origen `selected` y `authority='user_confirmed'`; la confirmada `superseded` con `valid_until` fijado y relación `supersedes`; `history` conserva ambas |
> | T96 | C5 | El usuario rechaza el reemplazo pendiente | La confirmada queda intacta; la candidata `proposal_state='rejected'`, `decision_confirmation='declined'`, nunca vigente, fuera de `search` por omisión y sin nueva pregunta; no se borra |
> | T97 | C5 | La decisión confirmada cambia de versión antes de aprobar el reemplazo | `resolve` devuelve `version_conflict`; caso abierto; nada cambia |
> | T105 | C14 | Expiración, reemplazo, propuesta rechazada y agente intentan eliminar memorias | Ninguna elimina una memoria ni una versión; todas permanecen y su historial se conserva |
> | T108 | C3 | `supersede` entre una memoria de proyecto y una global | `invalid_input`; nada escrito |
> | T109b | C5 | Dos agentes proponen a la vez un reemplazo de una decisión confirmada | El primer caso se crea; el segundo devuelve `proposal_exists` con `open_case_id`; no escribe nada |
> | T110 | C5 | Se resuelve con `agent` una contradicción en la que participó una decisión confirmada y esa decisión fue reemplazada después | `forbidden`; el caso sigue abierto |
> | T111 | C5 | `supersede` con `replacement_id` que tiene un caso `contradiction` abierto además del `unconfirmed_decision` | Solo se absorbe `unconfirmed_decision`; el caso `contradiction` sigue abierto y se muestra al usuario antes de aprobar |
> | T138 | C5 | Aprobar una propuesta de reemplazo cuyo objetivo ya fue reemplazado, con `expected_version` igual a la propuesta | `version_conflict`; el caso sigue abierto para rechazarlo o rehacerlo |
> | T145 | C3, §4 | Candidata de un reemplazo propuesto en `pending_approval` | Tiene `status` calculado como cualquier memoria, pero no es vigente ni aparece en `search` por omisión; pasa a vigente al aprobar |
> | T146 | C13 | Absorción de un caso `unconfirmed_decision` por un caso de reemplazo | El caso absorbido se cierra con `cause_gone` y queda registro de la absorción |
> | T151 | C3 | `supersede` creado en un proyecto y después la memoria nueva pasa a `global` | La restricción de ámbito se comprobó al crear la relación; la relación antigua queda como historial y no se muestra a otros proyectos |
> | T152 | C10 (confirmada) | `supersede` con una memoria nueva que empezó antes o a la vez que la reemplazada | `valid_until` de la reemplazada igual al instante del reemplazo; `as_of` para fechas anteriores al reemplazo devuelve ambas memorias; desde el reemplazo solo la nueva |
> | T153 | C10 (confirmada) | `supersede` con una memoria nueva que empieza en una fecha futura | `valid_until` de la reemplazada igual al `valid_from` de la nueva; la búsqueda normal sin `as_of` sigue devolviendo la anterior etiquetada `scheduled_replacement` hasta esa fecha, y ese día devuelve la nueva |

### S7. Alcance del corte E4 (Plan de entregas)

> | E4 Cambiar | Cierras vigencias, reemplazas y resuelves contradicciones | §5 (propuestas), §10, §15 (`supersede`, `as_of`) | T05, T06, T32b, T57b, T63, T64, T65, T78, T79, T91, T93, T94, T95, T96, T97, T105, T108, T109b, T110, T111, T138, T145, T146, T151, T152, T153 |

> *(propuesta)* La etapa 1 se entrega en cortes pequeños, cada uno usable y probado antes del siguiente. Cada prueba está en el corte más temprano en que existen todas las operaciones, estados y reglas que usa; si mezcla dos cortes, se parte en dos filas con sufijo. La regla que protege un dato rige desde el corte en que el dato aparece: hasta E3 un agente no puede crear nada confirmado ni global, y hasta E5 no existe `delete`. La búsqueda filtra por vigencia actual desde E2; `supersede` y `as_of` llegan en E4. Si una dependencia real exige mover algo de corte, se mueve y se dice por qué.

## Tasks

| id | Task | Specs | Tests | Route | Status | Commit |
|---|---|---|---|---|---|---|
| E4T1 | Operación `supersede` aplicada directamente: sobre memoria no confirmada por un `agent` (con historial) o por `person`; con `replacement_id` o con el contenido de una memoria nueva; en una sola transacción crea la relación `supersedes`, fija el `valid_until` de la reemplazada (inicio anterior o igual: instante del reemplazo; inicio futuro: `valid_from` de la nueva), aplica `expected_version`, `idempotency_key`, ámbito y filtro de secretos sobre el contenido nuevo; rechaza `propose_only` con `invalid_input` | S1, S2, S4, S5, S6 | T78, T79, T108, T151, T57b, T152 | gentle-ai-worker | [ ] | |
| E4T2 | `search` con `as_of`, etiqueta `superseded` en el índice breve, exclusión por omisión de las reemplazadas ya terminadas y visibilidad de la anterior con etiqueta `scheduled_replacement` mientras el reemplazo tenga `valid_from` futuro | S4, S5, S6 | T32b, T63, T153 | gentle-ai-worker | [ ] | |
| E4T3 | Reemplazo propuesto por un `agent` sobre una decisión confirmada: en una transacción crea la candidata `pending_approval` con `proposal_for_memory_id` y `proposal_for_version` y UN solo caso `approval` (`confirmed_decision_change`); absorbe el caso `unconfirmed_decision` abierto de la `replacement_id` con `cause_gone`; `proposal_exists` con `open_case_id` ante una segunda propuesta abierta | S2, S5, S6 | T05, T64, T93, T94, T109b, T111, T145, T146 | gentle-ai-worker | [ ] | |
| E4T4 | `resolve` de un caso `approval` de reemplazo: `approved` pasa la candidata a `approved` con nivel de origen `selected` y `authority='user_confirmed'`, la confirmada a `superseded` con `valid_until` fijado y relación `supersedes`; `rejected` deja la confirmada intacta y la candidata `rejected` y `declined`; `expected_version` y objetivo no vigente dan `version_conflict` con el caso abierto; solo `person` resuelve | S2, S5, S6 | T06, T65, T95, T96, T97, T138 | gentle-ai-worker | [ ] | |
| E4T5 | Contradicciones en las que participa una memoria reemplazada (el reemplazo no cierra el caso; solo el usuario lo resuelve si participa una decisión confirmada), regresión de que ninguna operación de proceso borra memorias, y comando de terminal que muestra y resuelve propuestas de reemplazo mostrando los demás casos abiertos de la candidata antes de aprobar | S3, S5, S6 | T91, T105, T110, T111 (parte del comando de terminal) | gentle-ai-worker | [ ] | |

Dependencies: E4T1 first; E4T2 after E4T1; E4T3 after E4T1; E4T4 after E4T3; E4T5 after E4T4.

## Decisions

- D-E4-1. **Decisión confirmada** *(usuario, 2027-01-01)*. Si alguien intenta reemplazar una memoria por otra que pertenece a otro proyecto, Mnemora responde `not_found`, la misma respuesta que con un identificador inexistente; nada escrito. T79 queda corregido a `not_found`; T108 (proyecto contra global) sigue siendo `invalid_input`.
- D-E4-2. **Decisión confirmada** *(usuario, 2027-01-01)*. Si la memoria que reemplaza ya existía y empezó antes o a la vez que la reemplazada, la reemplazada termina en el momento del reemplazo (`valid_until` igual al instante del reemplazo); las consultas para fechas anteriores al reemplazo muestran ambas memorias. La regla general se conserva: cuando la nueva empieza después, `valid_until` de la vieja es el `valid_from` de la nueva.
- D-E4-3. **Decisión confirmada** *(usuario, 2027-01-01)*. Si la memoria nueva empieza en una fecha futura, la búsqueda normal sin `as_of` sigue devolviendo la anterior hasta ese día, marcada como con reemplazo programado (etiqueta `scheduled_replacement`); ese día aparece la nueva.
- D-E4-4. Lectura del coordinador de la especificación: `get` no tiene `as_of` (§15); T32b usa `as_of` en `search` y `get` muestra la vigencia calculada.
- D-E4-5. Lectura del coordinador de la especificación: `propose_only` sigue diferido a la etapa 4 (§5) y en E4 se rechaza con `invalid_input`.
- D-E4-6. Lectura del coordinador de la especificación: `resolve` con `replaced` no exige una relación `supersedes` existente; la especificación no lo pide y se conserva el comportamiento actual.
- D-E4-7. Lectura del coordinador de la especificación: al aprobar un reemplazo, una candidata sin `valid_from` explícito posterior empieza en el instante de la aprobación (T145, «pasa a vigente al aprobar»); la vigencia de la reemplazada nunca se cierra de forma retroactiva a la fecha de la propuesta.
- D-E4-8. Lectura del coordinador de la especificación: reemplazar una memoria que ya no está vigente (ya reemplazada o vencida) devuelve `version_conflict`, por analogía con §5; un reemplazo nunca extiende la vigencia.
- D-E4-9. Lectura del coordinador de la especificación: no se espera migración de esquema (la versión 3 ya tiene las columnas); queda inferido y lo confirma E4T1. «Un `supersedes` vigente» se comprueba en la transacción.
- D-E4-10. Revisión nativa independiente solo para las tareas delicadas (E4T1, E4T3, E4T4).
- D-E4-11. Convenio vigente: código, tests y commits en inglés; documentos del proyecto en español; `gofmt`, `go vet`, `go test ./...` en verde; secretos de prueba falsos construidos en tiempo de ejecución.

## Log

- **L1 (2027-01-01) — arranque autorizado por el usuario:** «Commit, fusión local y empezar E4 (recomendado)» — «Commit en feat/search-or, fusión a main local sin subir a GitHub, y preparo las tareas de E4 «Cambiar»». Decisiones del usuario, textuales: «No existe» (reemplazar por una memoria de otro proyecto: `not_found`, misma respuesta que un id inexistente; T79 corregido); «En el momento del reemplazo» (si la memoria que reemplaza ya existía y empezó antes o a la vez que la reemplazada, la reemplazada termina en el momento del reemplazo; las fechas pasadas muestran ambas); «La anterior, hasta esa fecha» (si la memoria nueva empieza en una fecha futura, la búsqueda normal devuelve la anterior, marcada como con reemplazo programado, hasta ese día). Con esas decisiones se ampliaron §10 y §12, se corrigió T79 y se añadieron T152 y T153 con su fila en el plan de entregas.
