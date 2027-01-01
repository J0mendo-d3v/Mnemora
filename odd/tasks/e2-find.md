# E2 Encontrar — tareas

Corte E2 de la etapa 1: búsqueda por texto y tema, y detección de duplicados.
Documento leído por los escritores: leer hasta `## Log` antes de empezar.

## Specs

### S1. Duplicado exacto (§11, C11)

> | Duplicado exacto | Mismo contenido normalizado, mismo `memory_type`, mismo `scope` y mismo `scope_component`; solo dentro del mismo proyecto o entre memorias globales ambas; solo contra memorias vigentes en el instante actual (no reemplazadas ni vencidas) |
> | Duplicado exacto encontrado | No crea otra memoria; añade la evidencia a la existente y devuelve `duplicate_of`. Nunca revela ni adjunta contenido de otro proyecto |

Y la normalización: «recortar extremos, unir espacios repetidos, minúsculas y forma Unicode NFC».

### S2. `topic_key` (§11.1, C11)

> - La aporta el agente, es opcional y no es única: identifica un tema, no una memoria. Su ausencia no hace preliminar la memoria. Se normaliza (minúsculas, sin acentos, guiones y barra como separador; por ejemplo `base-de-datos/motor`). Pasa el filtro de secretos (§7).
> - `save` guarda la memoria como siempre (solo se rechaza si falta `content`, `scope` o `source`) y devuelve `topic_matches`: memorias vigentes con la misma clave del mismo proyecto, más las globales; nunca revela memorias de otros proyectos.
> - `search` puede filtrar por `topic_key` y el índice breve lo muestra. El cambio de `topic_key` sigue los mismos límites de autoridad que los demás campos, crea una versión nueva y `history` muestra la clave anterior y la nueva.
> - Varias memorias vigentes con la misma clave son una señal de curación, no un caso ni un error (§13).

### S3. Búsqueda por texto (§12, C12)

> - Mecanismo previsto: SQLite FTS5. La tokenización exacta queda pendiente de pruebas (candidatos: `unicode61` con `remove_diacritics 2` y separación de identificadores).
> - Debe encontrar en español y en inglés, sin distinguir acentos, y también identificadores de código exactos.
> - Filtros aplicados antes de ordenar: proyecto, global, vigencia calculada (§10), estado y `topic_key` opcional (§11.1). Por omisión excluye reemplazadas y las propuestas con `proposal_state` en {`pending_approval`,`rejected`}; el resto (`none` y `approved`) se devuelve con normalidad. Con `include_proposals` aparecen también las propuestas etiquetadas `pending_approval` o `rejected` y con su `proposal_for_memory_id`.
> - Resultado: índice breve con `memory_id`, `retrieval_cue`, `memory_type`, `topic_key` si existe, `status`, `provenance_level`, `valid_from`, `valid_until`, etiqueta de preliminar, etiqueta `no confirmada` cuando `decision_confirmation` es `pending` o `declined`, `pending_proposal` cuando la memoria confirmada tiene una propuesta abierta y `contradiction` cuando participa en una contradicción abierta (§5), con el par y el motivo. El detalle llega con `get`.
> - Las memorias preliminares se devuelven etiquetadas como preliminares.

### S4. Operación `search` (§15, C15)

> | `search` | Todos | `query`*, `project_id`*; `scope_filter` (`project`\|`global`\|`both`), `status_filter`, `as_of`, `topic_key`, `limit`, `include_proposals` opcionales | Índice breve de §12 | `invalid_input`, `not_found` |

### S5. Alcance del corte E2 (Plan de entregas)

> | E2 Encontrar | Buscas por texto y tema, y detectas duplicados | §11, §12, §15 (`search`) | T12b, T14b, T31, T32, T33, T34, T41, T42, T43, T44, T55, T56, T57, T74, T112, T113, T115, T116, T118, T119, T120, T122, T140 |

> La búsqueda filtra por vigencia actual desde E2; `supersede` y `as_of` llegan en E4.

### S6. Memoria parecida (§11, C11)

> | Memoria parecida según la búsqueda por texto | Se devuelve en `candidates` y nunca se fusiona; el cliente juzga y los dudosos pasan a `pending`, como `contradiction` si los marca (§5) |

En E2 `candidates` aparece en la respuesta de `save` como índice breve (§12) de memorias parecidas del mismo proyecto o globales.

## Tasks

| id | Task | Specs | Tests | Route | Status | Commit |
|---|---|---|---|---|---|---|
| E2T1 | Storage: `topic_key` en versiones (normalización y filtro), índice FTS5 sobre el texto ya filtrado, contenido normalizado para duplicados, versionado del esquema con migración desde la versión E1, y consultas de duplicado/parecido/tema/búsqueda con filtros en el adaptador SQLite y sus puertos | S1, S2, S3 | T41, T42, T46 (regresión), T118, T119, T57, T55, T56 | gentle-ai-worker | [x] | c27a684, 8351c02 |
| E2T2 | Caso de uso `search`: contrato §15 con filtros, vigencia calculada, exclusión de reemplazadas, etiquetas del índice breve, `limit` | S3, S4, S5 | T12b, T14b, T31, T32, T43, T44, T74, T120 | gentle-ai-worker | [x] | 7c50a21 |
| E2T3 | `save`/`update`: entrada `topic_key` (también en `update`, con versión nueva), `topic_matches`, `duplicate_of` sin crear memoria nueva, `candidates`; rechazos de entradas de cortes posteriores (`as_of` en `search`, evidencia no vacía) | S1, S2, S5, S6 | T33 (parte duplicado), T34, T112, T113, T115, T116, T122, T140 | gentle-ai-worker | [x] | 1d54b7c, a088359 |

Dependencies: E2T1 first; E2T2 after E2T1; E2T3 after E2T2.

## Decisions

- D-E2-1. T33 se parte: en E2 el duplicado exacto devuelve `duplicate_of` y no crea memoria; «añade la evidencia a la existente» llega en E3, cuando la evidencia exista como entrada (D1 de E1 sigue: evidencia no vacía se rechaza con `invalid_input`).
- D-E2-2. `as_of` es entrada de E4: en E2, `search` con `as_of` se rechaza con `invalid_input` nombrando el campo y diciendo que aún no está disponible (regla D1 de E1).
- D-E2-3. El índice FTS5 se alimenta del texto ya pasado por el filtro de secretos: el valor oculto jamás entra al índice (T14b).
- D-E2-4. `include_proposals` se acepta en E2 (T74) aunque no existan propuestas; por ahora no cambia el resultado y se comprueba que no rompe nada.
- D-E2-5. El tokenizador se decide por pruebas (T41, T42): `unicode61` con `remove_diacritics 2` como base; la separación de identificadores se evalúa y se registra el resultado aquí.
- D-E2-6. Driver ya fijado en E1: `modernc.org/sqlite` v1.64.0 (sin cgo); comprobar en E2T1 que FTS5 está disponible en él antes de construir encima.
- D-E2-7. Convenio de E1 vigente: código, tests y commits en inglés; documentos del proyecto en español; `gofmt`, `go vet`, `go test ./...` en verde; secretos de prueba falsos construidos en tiempo de ejecución.
- D-E2-8. Revisión nativa del candidato de almacenamiento (linaje `review-b7935aad3b709f57`, aprobada): el corte E2T1 se tomó como una sola unidad (c27a684, ~2220 líneas con pruebas y migración; corrección 8351c02 de 21 líneas) porque migración, índice y puertos forman un comportamiento inseparable. Hallazgos no bloqueantes registrados como trabajo posterior: (a) `ExactDuplicate` no valida `MemoryType` → doblegar en E2T3; (b) `buildFTSExpression` cita tokens por separado (AND implícito, no frase) y ningún test exige adyacencia → resolver en E2T2 con prueba de adyacencia y comentario corregido; (c) `topic_key` que normaliza a vacío se ignora en `searchText` pero `TopicMatches` responde vacío → unificar en E2T2/E2T3 con `invalid_input` sobre `topic_key` explícito degenerado.
- D-E2-9. Corrección de la revisión (commit 8351c02): la rama `ScopeFilterProject` de `searchText` liga `m.project_id` además de `m.scope='project'`; con `ProjectID` vacío una búsqueda de proyecto devuelve cero filas, no todas (igual que la rama `both`).
- D-E2-10. Límite honesto del duplicado en `update`: el caso mecánico `duplicate` de §13 necesita el sistema de casos de E3 y la vía `global_scope` no existe aún; en E2, `update` solo informa `duplicate_of` en la respuesta (y solo cuando el cambio toca contenido, `memory_type` o `scope_component`); no abre caso. Un `save` duplicado guarda su clave de idempotencia con la respuesta (nada más se escribe).
- D-E2-11. Disposición de revisiones de E2: E2T1 revisada y aprobada (linaje `review-b7935aad3b709f57`). E2T3 se dejó primero sin revisar por error, ya que pasa `topic_key` por el filtro de secretos y los secretos están en la lista del usuario; después se revisó y se aprobó el 2026-12-30 (linaje `review-c9de201b6078abca`, lentes risk+reliability) con un aviso no bloqueante, R3-update-self-duplicate (`update` puede informar una memoria como duplicada de sí misma), reproducido con pruebas y corregido en a088359. E2T2 no tuvo revisión independiente (operación de solo lectura)..
- D-E2-12. `search` pasa de conjunción a disyunción de términos (§12): los tokens citados se unen con `OR` y el orden sigue siendo `bm25` con el `memory_id` como desempate, de modo que una paráfrasis con una palabra ausente ya devuelve resultados (recall@5 de paráfrasis medido: 0.000 → 0.533). La búsqueda de memorias parecidas de §11 (`SimilarCandidates`, usada al guardar y actualizar) conserva la conjunción: con `OR` casi cualquier contenido largo se reportaría como parecido. Los filtros (proyecto, ámbito, estado, vigencia, propuestas, `topic_key`, `limit`) no cambian y se aplican antes de ordenar; los operadores escritos por el usuario siguen siendo texto literal. Sin embeddings, stemming, stopwords, cambios de esquema ni opciones nuevas.

## Log

- **L1 (2026-12-29) — arranque autorizado por el usuario:** «vamos 1», eligiendo «Arrancar E2 “Encontrar”» de la lista de pendientes presentada (búsqueda por texto y tema, duplicados; publicar la rama y borrar `backup/pre-split` quedaron en espera).
- **L2 (2026-12-29) — E2T1 terminada y revisada:** unidad commiteada en c27a684 (FTS5 `unicode61 remove_diacritics 2`, `topic_key`, contenido normalizado, migración v1→v2, puertos de búsqueda). Revisión nativa (tier alto, lentes risk+reliability, refutador y validador): dos hallazgos severos (fuga entre proyectos en `ScopeFilterProject`, R1-001 y R3-scope-project-leak) corregidos en 8351c02 con pruebas de aislamiento; validador aprobó y el acuse quemó la autoridad. Tres hallazgos informativos quedaron plegados en E2T2 (b y c) y E2T3 (a).
- **L3 (2026-12-29) — E2T2 terminada:** caso de uso `search` commiteado en 7c50a21 (contrato §15, índice breve con banderas estructuradas, `as_of` rechazado hasta E4, límite por omisión 20 y máximo 100, hallazgos b y c plegados). Sin revisión independiente (L6).
- **L4 (2026-12-29) — E2T3 terminada; E2 CERRADA:** integración commiteada en 1d54b7c (`topic_key` en `save`/`update` con versión nueva, `topic_matches`, `duplicate_of` sin escribir memoria, `candidates`, validación de `memory_type` en `ExactDuplicate`). Assess nativo: riesgo medio, `reviewDue: false`. Toda la lista de pruebas de E2 está cubierta: T12b, T14b, T31–T34, T41–T44, T55–T57, T74, T112, T113, T115, T116, T118–T120, T122, T140, con los límites honestos registrados (D-E2-1, D-E2-10). `go vet`, `gofmt` y `go test ./...` en verde. Siguiente: E3 «Autoridad», pendiente de decisión del usuario.
- **L5 (2026-12-30) — corrección de las referencias de commit:** el usuario aprobó las correcciones con «si vamos¡¡¡¡»; las referencias de commit se actualizaron porque el historial se reescribió para usar el correo noreply de GitHub, sin cambiar el contenido de los archivos.
- **L6 (2027-01-01) — búsqueda por disyunción (D-E2-12):** `search` une los términos citados con `OR` y ordena por `bm25` con desempate por `memory_id`; `SimilarCandidates` conserva la conjunción de §11. Pruebas nuevas por la interfaz pública (palabra ausente, orden por relevancia con desempate, cero tokens compartidos, aislamiento entre proyectos y `limit`, operadores literales, conjunción de parecidos en adaptador y en `save`). Se actualizaron solo las pruebas que fijaban la conjunción en `search`: `TestSearchTextMultiTokenQueryIsConjunctionNotPhrase` (pasa a `…MatchesAnyTokenNotPhrase`) y `TestSearchTextBuildsASafeExpression` (el intento de inyección ahora coincide por sus tokens literales). Documentado en §12; T41/T42 siguen en verde.
