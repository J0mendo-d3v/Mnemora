# Revisión del corpus y las consultas de la ronda 2

Este documento existe para que puedas comprobar en unos 30 minutos si cada
consulta está bien etiquetada: es decir, si las memorias marcadas como
respuesta son realmente las que responden a la pregunta, y si falta alguna
o sobra alguna. Toda cifra de la ronda 2 es provisional hasta que revises
esto.

- Corpus: `data/memories.jsonl` (1135 memorias: 924 derivadas de este repositorio y 211 escritas a mano).
- Consultas: `data/queries.jsonl` (95 consultas: 29 dev y 66 test).
- Cada consulta tiene: `id`, `lang`, `kind`, `split`, `group` (el grupo de
  distractores que toca), `query` y `expected` (los ids de TODAS las memorias
  que la responden).

## Cómo marcar

Para cada consulta hay una línea con tres casillas. Deja una `x` en la que
corresponda (o sustituye `[ ]` por `[x]`):

- `ok`: las memorias marcadas son correctas y no falta ninguna.
- `mal`: alguna memoria marcada no responde a la consulta, o falta una que
  sí responde. En ese caso, anota al lado qué id sobra o falta (los ids están
  en la lista de abajo, y los puedes buscar en `memories.jsonl`).
- `ambigua`: la consulta admite varias lecturas y no está claro qué debería
  responder.

Las consultas `dev` se usan para ajustar los umbrales de la ronda 2 y las
`test` solo para informar del resultado. Si cambias una etiqueta de `test`,
anótalo: la medición se repite.

## Resumen para marcar

| id | split | grupo | consulta (recortada) | ok | mal | ambigua | nota |
|---|---|---|---|---|---|---|---|
| `es-p01` | dev | español | por qué la búsqueda se queda vacía si la frase trae una palabra que… | [ ] | [ ] | [ ] | |
| `es-p02` | test | español | consejo vigente para que dos procesos no se pisen al escribir en la… | [ ] | [ ] | [ ] | |
| `es-p03` | test | español | valor que tiene ahora el tiempo de espera de bloqueo de SQLite | [ ] | [ ] | [ ] | |
| `es-p04` | dev | español | una carpeta de trabajo cuyo nombre incluye una clave: qué hace… | [ ] | [ ] | [ ] | |
| `es-p05` | test | español | por qué buscar sin tildes encuentra igualmente las notas escritas con… | [ ] | [ ] | [ ] | |
| `es-p06` | test | español | qué queda registrado después de un borrado definitivo y qué… | [ ] | [ ] | [ ] | |
| `es-p07` | dev | español | quién calcula el nivel de confianza de una nota y si un asistente… | [ ] | [ ] | [ ] | |
| `es-p08` | test | español | una nota que dice ser un hecho comprobado pero no trae prueba: qué se… | [ ] | [ ] | [ ] | |
| `es-p09` | test | español | nota antigua cuando se cambia solo añadiendo una prueba nueva | [ ] | [ ] | [ ] | |
| `es-p10` | dev | español | por qué no basta con cortar los resultados por parecido cuando una… | [ ] | [ ] | [ ] | |
| `es-p11` | test | español | cómo se combinan dos listas ordenadas de resultados sin usar sus… | [ ] | [ ] | [ ] | |
| `es-p12` | test | español | reconocer un directorio que se movió de sitio dentro del mismo… | [ ] | [ ] | [ ] | |
| `es-p13` | dev | español | qué se hace con el valor que va después de la palabra token cuando no… | [ ] | [ ] | [ ] | |
| `es-p14` | test | español | al corregir una nota, qué pasa con las entidades que tenía en la… | [ ] | [ ] | [ ] | |
| `es-p15` | test | español | cómo evitar que el texto de una nota ejecute comandos raros al… | [ ] | [ ] | [ ] | |
| `es-p16` | dev | español | código que no puede ejecutarse en la máquina donde se instala Mnemora | [ ] | [ ] | [ ] | |
| `es-p17` | test | español | cuándo dos notas distintas cuentan como la misma nota repetida | [ ] | [ ] | [ ] | |
| `es-p18` | test | español | el usuario borra la nota que había sustituido a otra: qué pasa con la… | [ ] | [ ] | [ ] | |
| `es-p19` | dev | español | avisos que se cierran solos cuando desaparece la causa y avisos que… | [ ] | [ ] | [ ] | |
| `es-p20` | test | español | cuánto ocupa y cuánto tarda en la tarjeta cada modelo de vectores… | [ ] | [ ] | [ ] | |
| `es-p21` | test | español | por qué cada escritura va metida en una sola transacción | [ ] | [ ] | [ ] | |
| `es-p22` | dev | español | cuándo una memoria deja de usarse porque se pasó su fecha límite | [ ] | [ ] | [ ] | |
| `es-p23` | test | español | dónde guarda la librería el modelo descargado y cuándo deja de… | [ ] | [ ] | [ ] | |
| `es-p24` | test | español | cómo comprobar desde fuera si una memoria confirmada tiene un cambio… | [ ] | [ ] | [ ] | |
| `es-p25` | test | español | se cortó la conexión después de guardar y el cliente lo reintenta:… | [ ] | [ ] | [ ] | |
| `en-p01` | dev | inglés | what the search sends to the full-text engine so user input cannot… | [ ] | [ ] | [ ] | |
| `en-p02` | test | inglés | why concurrent writers hit a lock error even in WAL mode | [ ] | [ ] | [ ] | |
| `en-p03` | test | inglés | a repository folder whose path embeds a credential is refused instead… | [ ] | [ ] | [ ] | |
| `en-p04` | dev | inglés | the tokenizer setting that lets queries ignore written accents | [ ] | [ ] | [ ] | |
| `en-p05` | test | inglés | why a simple flagged-deletion design was turned down in favour of… | [ ] | [ ] | [ ] | |
| `en-p06` | test | inglés | how the second write after a lost reply stays idempotent without… | [ ] | [ ] | [ ] | |
| `en-p07` | dev | inglés | who is allowed to mark a memory as individually chosen rather than… | [ ] | [ ] | [ ] | |
| `en-p08` | test | inglés | what makes a memory preliminary and which fields are expected | [ ] | [ ] | [ ] | |
| `en-p09` | test | inglés | adding two rankings by their positions instead of blending their… | [ ] | [ ] | [ ] | |
| `en-p10` | dev | inglés | stitching a new copy of a repository to the existing workspace only… | [ ] | [ ] | [ ] | |
| `en-p11` | test | inglés | how the tool behaves after a credential label when it cannot tell an… | [ ] | [ ] | [ ] | |
| `en-p12` | test | inglés | each revision keeps the full set of named things it mentioned,… | [ ] | [ ] | [ ] | |
| `en-p13` | dev | inglés | why the core returns codes and clients phrase the human messages | [ ] | [ ] | [ ] | |
| `en-p14` | test | inglés | what happens to the database file when the process dies mid-write | [ ] | [ ] | [ ] | |
| `en-p15` | test | inglés | a project search with an empty project identifier must match nothing… | [ ] | [ ] | [ ] | |
| `en-p16` | dev | inglés | a deletion closes every open case of the memory keeping only minimal… | [ ] | [ ] | [ ] | |
| `en-p17` | test | inglés | the round-1 corpus was too small and its labels were an AI draft | [ ] | [ ] | [ ] | |
| `en-p18` | test | inglés | why the checksum of the model file stops matching after the first load | [ ] | [ ] | [ ] | |
| `en-p19` | dev | inglés | why the native llama.cpp build must match the Go binding exactly | [ ] | [ ] | [ ] | |
| `en-p20` | test | inglés | why a dense retriever cannot simply return nothing when the topic is… | [ ] | [ ] | [ ] | |
| `id-01` | dev | identificadores | ExactDuplicate | [ ] | [ ] | [ ] | |
| `id-02` | test | identificadores | buildFTSExpression | [ ] | [ ] | [ ] | |
| `id-03` | test | identificadores | SaveMemory | [ ] | [ ] | [ ] | |
| `id-04` | dev | identificadores | NormalizeTopicKey | [ ] | [ ] | [ ] | |
| `id-05` | test | identificadores | EffectiveAuthority | [ ] | [ ] | [ ] | |
| `id-06` | test | identificadores | DeleteMemory | [ ] | [ ] | [ ] | |
| `id-07` | test | identificadores | EvaluateCompleteness | [ ] | [ ] | [ ] | |
| `id-08` | dev | identificadores | SQLITE_BUSY | [ ] | [ ] | [ ] | |
| `id-09` | test | identificadores | schema_too_new | [ ] | [ ] | [ ] | |
| `id-10` | test | identificadores | exact duplicate | [ ] | [ ] | [ ] | |
| `id-11` | dev | identificadores | build fts expression | [ ] | [ ] | [ ] | |
| `id-12` | test | identificadores | normalize content | [ ] | [ ] | [ ] | |
| `id-13` | test | identificadores | project location by common dir | [ ] | [ ] | [ ] | |
| `id-14` | dev | identificadores | DELETE MEMORY | [ ] | [ ] | [ ] | |
| `id-15` | test | identificadores | resolve pending case | [ ] | [ ] | [ ] | |
| `id-16` | test | identificadores | memory type valid | [ ] | [ ] | [ ] | |
| `id-17` | dev | identificadores | the function that decides the authority of a version from provenance… | [ ] | [ ] | [ ] | |
| `id-18` | test | identificadores | the code that turns a raw query into a safe full-text expression | [ ] | [ ] | [ ] | |
| `id-19` | test | identificadores | the record kept forever after a memory is erased, without its text | [ ] | [ ] | [ ] | |
| `id-20` | test | identificadores | the check that refuses to open a database written by a newer schema… | [ ] | [ ] | [ ] | |
| `id-21` | dev | identificadores | the lookup that finds an identical memory by normalised content and… | [ ] | [ ] | [ ] | |
| `id-22` | test | identificadores | the function that lowercases and strips accents from a topic label | [ ] | [ ] | [ ] | |
| `id-23` | test | identificadores | the check that lists which expected fields a memory still lacks | [ ] | [ ] | [ ] | |
| `mix-01` | dev | identificadores | si delete devuelve physical_cleanup incomplete qué hay que hacer… | [ ] | [ ] | [ ] | |
| `mix-02` | test | identificadores | cuando buildFTSExpression recibe una consulta con comillas qué genera… | [ ] | [ ] | [ ] | |
| `mix-03` | test | identificadores | por qué ExactDuplicate excluye el propio memory_id al actualizar | [ ] | [ ] | [ ] | |
| `mix-04` | test | identificadores | por qué un search devuelve SQLITE_BUSY durante una migración | [ ] | [ ] | [ ] | |
| `mix-05` | dev | identificadores | qué campos devuelve SaveMemory cuando la memoria queda preliminary | [ ] | [ ] | [ ] | |
| `mix-06` | test | identificadores | cómo se responde a confirm_project_link si la ruta lleva un secreto | [ ] | [ ] | [ ] | |
| `mix-07` | test | identificadores | dónde vive secretdetect y por qué no se llama secrets | [ ] | [ ] | [ ] | |
| `mix-08` | test | identificadores | qué hace include_proposals cuando todavía no existe ninguna propuesta | [ ] | [ ] | [ ] | |
| `mix-09` | dev | identificadores | qué es el match_token que devuelve status cuando hay possible_match | [ ] | [ ] | [ ] | |
| `mix-10` | test | identificadores | por qué topic_key no se guarda en deletion_marks | [ ] | [ ] | [ ] | |
| `mix-11` | test | identificadores | qué devuelve curate true en status además de los casos | [ ] | [ ] | [ ] | |
| `mix-12` | test | identificadores | qué borra DeleteMemory de idempotency_keys y qué conserva | [ ] | [ ] | [ ] | |
| `mix-13` | test | identificadores | por qué con yzma el segundo texto fallaba hasta limpiar la caché KV | [ ] | [ ] | [ ] | |
| `mix-14` | test | identificadores | qué constante usa rrf_k en la fusión por rango recíproco | [ ] | [ ] | [ ] | |
| `mix-15` | test | identificadores | qué valores acepta resolve en resolution y quién puede usarlo | [ ] | [ ] | [ ] | |
| `na-01` | dev | sin respuesta | cómo se configura la replicación de PostgreSQL en Kubernetes | [ ] | [ ] | [ ] | |
| `na-02` | test | sin respuesta | how to configure PostgreSQL replication on Kubernetes | [ ] | [ ] | [ ] | |
| `na-03` | test | sin respuesta | cuál es la política de vacaciones del equipo de ventas | [ ] | [ ] | [ ] | |
| `na-04` | test | sin respuesta | receta de arepas con queso para el desayuno del domingo | [ ] | [ ] | [ ] | |
| `na-05` | test | sin respuesta | best noise-cancelling headphones for open plan offices | [ ] | [ ] | [ ] | |
| `na-06` | dev | sin respuesta | cómo renovar el pasaporte en la comisaría del barrio | [ ] | [ ] | [ ] | |
| `na-07` | test | sin respuesta | how to set up a Tailscale exit node on a Raspberry Pi | [ ] | [ ] | [ ] | |
| `na-08` | test | sin respuesta | qué planta trepadora aguanta mejor el sol de la tarde en un balcón | [ ] | [ ] | [ ] | |
| `na-09` | dev | sin respuesta | which programming language is fastest for plotting financial time… | [ ] | [ ] | [ ] | |
| `na-10` | test | sin respuesta | horario de apertura de la biblioteca municipal en agosto | [ ] | [ ] | [ ] | |
| `na-11` | test | sin respuesta | how much RAM does the latest iPhone need for video editing | [ ] | [ ] | [ ] | |
| `na-12` | dev | sin respuesta | cómo se declara una donación de sangre en la comunidad autónoma | [ ] | [ ] | [ ] | |

## Consultas una a una

En cada una: el texto exacto de la consulta, su grupo y, para cada memoria
marcada como respuesta, su pista de recuperación (`retrieval_cue`) y la
primera línea de su contenido (`content`). Las memorias derivadas llevan
`[derivada]` y las escritas `[escrita]`; su procedencia está también en el
campo `provenance` de `memories.jsonl`.

---

### Bloque dev (ajuste)

#### `es-p01` — español · paráfrasis · grupo de distractores: `fts-expression`

> por qué la búsqueda se queda vacía si la frase trae una palabra que no aparece en ninguna nota

Respuestas marcadas (2):

- `w-018` [escrita] **Pista:** Una consulta en lenguaje natural con una palabra que no está da cero resultados
  **Contenido:** Con la conjunción de tokens, cualquier paráfrasis que incluya una palabra ausente de la memoria exige todos los términos y devuelve lista vacía. Es la causa…
- `w-096` [escrita] **Pista:** Why the round-1 FTS5 baseline showed zero on paraphrases
  **Contenido:** Mnemora's FTS5 query is a conjunction of every quoted token, so a natural-language paraphrase with one absent word returns nothing: recall@5 was 0.00 in…

Distractores del mismo tema (NO son respuesta): `w-015`, `w-016`, `w-017`, `w-019`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `es-p02` — español · paráfrasis · grupo de distractores: `wal-lock`

> consejo vigente para que dos procesos no se pisen al escribir en la base

Respuestas marcadas (2):

- `w-001` [escrita] **Pista:** Por qué la búsqueda devuelve SQLITE_BUSY si hay otra escritura abierta
  **Contenido:** El adaptador SQLite abre la base en modo WAL y fija busy_timeout a 1000 ms. Si una escritura mantiene el lock más que el timeout, la búsqueda por texto falla…
- `w-003` [escrita] **Pista:** How the adapter avoids concurrent write contention
  **Contenido:** SQLite WAL keeps readers from blocking writers, but two writers still serialize. The adapter keeps busy_timeout at 1000 ms and expects a single owning process;…

Distractores del mismo tema (NO son respuesta): `w-002`, `w-004`, `w-005`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `es-p03` — español · paráfrasis · grupo de distractores: `wal-lock`

> valor que tiene ahora el tiempo de espera de bloqueo de SQLite

Respuestas marcadas (1):

- `w-005` [escrita] **Pista:** Valor vigente de busy_timeout en el adaptador sqlite
  **Contenido:** busy_timeout = 1000 ms, journal_mode = WAL, foreign_keys = on. Cualquier otro valor en una propuesta debe justificarse y probarse con la prueba de aislamiento…

Distractores del mismo tema (NO son respuesta): `w-001`, `w-002`, `w-003`, `w-004`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `es-p04` — español · paráfrasis · grupo de distractores: `secret-path`

> una carpeta de trabajo cuyo nombre incluye una clave: qué hace Mnemora con ella

Respuestas marcadas (3):

- `w-006` [escrita] **Pista:** Qué hacer si una ruta de proyecto contiene un secreto
  **Contenido:** Una ruta es identidad y nunca se guarda enmascarada. Si el filtro de secretos la encuentra en la ruta resuelta, en el common dir de Git o en el remoto…
- `w-009` [escrita] **Pista:** Cómo comprobar a mano que una ruta con secreto se rechaza
  **Contenido:** Pasa una ruta con un valor que parezca credencial a save o status: la respuesta debe traer invalid_input sobre path, secret_markers con la clase detectada y…
- `d-d13` [derivada] **Pista:** Decision D13 recorded in odd/tasks/core-save-and-trace.md: A path is identity, so it is never stored or compared masked.
  **Contenido:** A path is identity, so it is never stored or compared masked. If the filter finds a secret in the resolved path, the Git common directory, the normalised…

Distractores del mismo tema (NO son respuesta): `w-007`, `w-008`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `es-p05` — español · paráfrasis · grupo de distractores: `fts-tokenizer`

> por qué buscar sin tildes encuentra igualmente las notas escritas con tilde

Respuestas marcadas (3):

- `w-011` [escrita] **Pista:** Why the FTS5 tokenizer strips accents
  **Contenido:** unicode61 remove_diacritics 2 removes diacritics up to level 2, so 'memoria descripcion' matches 'memoría descripción' without a normalized column. It handles…
- `w-010` [escrita] **Pista:** Tokenizador elegido para el índice de texto
  **Contenido:** El tokenizador base del índice FTS5 es unicode61 con remove_diacritics 2: encuentra en español e inglés sin distinguir acentos. La separación de…
- `w-014` [escrita] **Pista:** Cómo se tratan guiones y barras en la búsqueda de texto
  **Contenido:** unicode61 separa por guiones, barras y guiones bajos: 'topic-key' y 'topic_key' producen los tokens 'topic' y 'key'. Los tokens se citan siempre para que la…

Distractores del mismo tema (NO son respuesta): `w-012`, `w-013`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `es-p06` — español · paráfrasis · grupo de distractores: `delete`

> qué queda registrado después de un borrado definitivo y qué desaparece para siempre

Respuestas marcadas (2):

- `w-058` [escrita] **Pista:** Qué guarda el registro de borrado y qué no guarda nunca
  **Contenido:** deletion_marks conserva memory_id, tipo, ámbito, proyecto, fechas, autoridad, versión y motivo opcional. Nunca guarda contenido, retrieval_cue, evidencia,…
- `d-s-049` [derivada] **Pista:** Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `deletion_marks`
  **Contenido:** `deletion_marks` — `memory_id`, `memory_type`, `scope`, `project_id`, `origin_project_id`, `created_at`, `created_by_actor_kind`, `created_by_person_id`,…

Distractores del mismo tema (NO son respuesta): `w-059`, `w-060`, `w-061`, `w-062`, `w-063`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `es-p07` — español · paráfrasis · grupo de distractores: `authority`

> quién calcula el nivel de confianza de una nota y si un asistente puede declarárselo solo

Respuestas marcadas (2):

- `w-026` [escrita] **Pista:** De qué depende la autoridad de una versión de memoria
  **Contenido:** authority se calcula, no se acepta como entrada: combina provenance_level, si la memoria es una decisión confirmada por el usuario y el ámbito. Un agente nunca…
- `d-s-060` [derivada] **Pista:** Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `authority`
  **Contenido:** `authority` — Derivado — Se calcula de la versión y sus confirmaciones (§5); no se almacena como entrada (sección «3. Modelo de datos (C3)» de…

Distractores del mismo tema (NO son respuesta): `w-027`, `w-028`, `w-029`, `w-030`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `es-p08` — español · paráfrasis · grupo de distractores: `authority`

> una nota que dice ser un hecho comprobado pero no trae prueba: qué se guarda realmente

Respuestas marcadas (3):

- `w-050` [escrita] **Pista:** Qué se guarda cuando alguien declara verified_fact en E1
  **Contenido:** D3: verified_fact no se puede probar en E1, así que por especificación se guarda como inference y la respuesta lo informa en epistemic_status_lowered. El valor…
- `w-051` [escrita] **Pista:** Decisión descartada: guardar verified_fact sin rebajarlo
  **Contenido:** Alternativa considerada: aceptar verified_fact tal cual en E1. Se rechazó porque ninguna prueba de procedencia existe todavía en E1; se rebaja a inference y se…
- `d-d03` [derivada] **Pista:** Decision D3 recorded in odd/tasks/core-save-and-trace.md: `epistemic_status='verified_fact'` cannot be proved in E1, so by the specification it is stored as `inference` and reported in…
  **Contenido:** `epistemic_status='verified_fact'` cannot be proved in E1, so by the specification it is stored as `inference` and reported in `epistemic_status_lowered`.

Distractores del mismo tema (NO son respuesta): `w-026`, `w-027`, `w-028`, `w-029`, `w-030`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `es-p09` — español · paráfrasis · grupo de distractores: `epistemic`

> nota antigua cuando se cambia solo añadiendo una prueba nueva

Respuestas marcadas (3):

- `w-046` [escrita] **Pista:** Which fields create a new version on update
  **Contenido:** update inserts a new version and advances current_version when content, retrieval_cue, relevance, memory_type, source, epistemic_status, provenance_level,…
- `w-195` [escrita] **Pista:** Adding evidence to an existing memory does not create a version
  **Contenido:** Evidence rows carry added_at_version equal to the current version; current_version and the confirmation of that version do not change. That is why T33b can add…
- `d-t80` [derivada] **Pista:** Regla de prueba T80 de la especificación: Agente añade evidencia a una decisión confirmada
  **Contenido:** La prueba T80 (C5, C6) cubre: Agente añade evidencia a una decisión confirmada Su resultado observable es: Sin versión nueva (`current_version` igual); la…

Distractores del mismo tema (NO son respuesta): `w-050`, `w-051`, `w-052`, `w-053`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `es-p10` — español · paráfrasis · grupo de distractores: `no-answer`

> por qué no basta con cortar los resultados por parecido cuando una pregunta no tiene respuesta

Respuestas marcadas (2):

- `w-111` [escrita] **Pista:** No single cosine cut-off separates unanswered queries in round 1
  **Contenido:** Every round-1 model scored some no-answer query above its lowest answered top score: potion 0.389, blink 0.293, qwen3 0.363. So a plain similarity threshold…
- `w-112` [escrita] **Pista:** Alternativa descartada: cortar resultados con coseno mayor que 0.35
  **Contenido:** Se propuso devolver vacío cuando el mejor coseno fuera menor que 0.35. Se rechazó tras la ronda 1: hay consultas respondidas con coseno 0.207 y consultas sin…

Distractores del mismo tema (NO son respuesta): `w-113`, `w-114`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `es-p11` — español · paráfrasis · grupo de distractores: `rrf`

> cómo se combinan dos listas ordenadas de resultados sin usar sus puntuaciones

Respuestas marcadas (2):

- `w-115` [escrita] **Pista:** How reciprocal rank fusion combines two ranked lists
  **Contenido:** RRF sums 1/(60 + rank) for each route with a 1-based rank and orders by the sum, ties broken by id. In the round-1 harness the routes were the FTS5 baseline…
- `w-117` [escrita] **Pista:** La fusión RRF con la línea base de conjunción no ayudaba a las paráfrasis
  **Contenido:** En la ronda 1 la línea base FTS5 devolvía cero filas en paráfrasis, así que RRF con ella solo dejaba pasar el ranking del modelo. Con una línea base OR justa…

Distractores del mismo tema (NO son respuesta): `w-116`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `es-p12` — español · paráfrasis · grupo de distractores: `project-locations`

> reconocer un directorio que se movió de sitio dentro del mismo proyecto

Respuestas marcadas (3):

- `w-022` [escrita] **Pista:** Matching a moved directory to its earlier project
  **Contenido:** A directory moved on disk is detected because its git common dir still points at the same place. Mnemora matches the location by ProjectLocationByCommonDir and…
- `w-085` [escrita] **Pista:** Cómo saber si una carpeta es un worktree o un clon distinto
  **Contenido:** CommonDir apunta al directorio común de Git; dos carpetas con el mismo CommonDir son el mismo repositorio (worktrees o carpeta movida). Un clon nuevo tiene…
- `d-c-kind` [derivada] **Pista:** Go doc comment of func Kind in internal/app/project.go: Kind reports how the folder is identified: by its Git common directory when it belongs to a repository, by its absolute path otherwise (§8).
  **Contenido:** Kind reports how the folder is identified: by its Git common directory when it belongs to a repository, by its absolute path otherwise (§8). Defined in…

Distractores del mismo tema (NO son respuesta): `w-020`, `w-021`, `w-023`, `w-024`, `w-025`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `es-p13` — español · paráfrasis · grupo de distractores: `secret-filter`

> qué se hace con el valor que va después de la palabra token cuando no está claro si es secreto

Respuestas marcadas (1):

- `w-031` [escrita] **Pista:** Regla vigente cuando no está claro si un valor es un secreto
  **Contenido:** D11, ocultar ante la duda: tras una etiqueta de credencial con asignación se oculta el valor entero salvo que esté en una lista corta de formas inocentes.…

Distractores del mismo tema (NO son respuesta): `w-032`, `w-033`, `w-034`, `w-035`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `es-p14` — español · paráfrasis · grupo de distractores: `entities`

> al corregir una nota, qué pasa con las entidades que tenía en la versión anterior

Respuestas marcadas (2):

- `w-078` [escrita] **Pista:** Qué conjunto de entidades conserva cada versión
  **Contenido:** D12: memory_entities es memory_id, version_number, entity_id y guarda el conjunto completo de cada versión. Al insertar una versión nueva se inserta su…
- `w-081` [escrita] **Pista:** EntityRepository.LinkEntity exige el número de versión
  **Contenido:** LinkEntity y EntitiesOfVersion reciben el número de versión: una entidad enlazada a la versión 1 no aparece en la versión 2 salvo que se enlace también.…

Distractores del mismo tema (NO son respuesta): `w-079`, `w-080`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `es-p15` — español · paráfrasis · grupo de distractores: `terminal`

> cómo evitar que el texto de una nota ejecute comandos raros al mostrarse en pantalla

Respuestas marcadas (1):

- `w-087` [escrita] **Pista:** Cómo se neutralizan los caracteres de control al mostrar contenido
  **Contenido:** Antes de mostrar contenido en la terminal, los caracteres de control se escapan o sustituyen por su representación visible para que una memoria no pueda…

Distractores del mismo tema (NO son respuesta): `w-086`, `w-088`, `w-089`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `es-p16` — español · paráfrasis · grupo de distractores: `storage`

> código que no puede ejecutarse en la máquina donde se instala Mnemora

Respuestas marcadas (2):

- `w-064` [escrita] **Pista:** Driver de SQLite elegido y por qué
  **Contenido:** El driver es modernc.org/sqlite v1.64.0, puro Go sin cgo, con FTS5 disponible. Se eligió frente a otros tras comprobar licencia, FTS5 y los pragmas necesarios;…
- `w-065` [escrita] **Pista:** Alternativa descartada: mattn/go-sqlite3 con cgo
  **Contenido:** Se descartó el driver con cgo porque Mnemora se distribuye como un único binario Go sin cgo y sin compilador C en la instalación. modernc.org/sqlite cubre FTS5…

Distractores del mismo tema (NO son respuesta): `w-066`, `w-067`, `w-068`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `es-p17` — español · paráfrasis · grupo de distractores: `duplicate`

> cuándo dos notas distintas cuentan como la misma nota repetida

Respuestas marcadas (1):

- `w-054` [escrita] **Pista:** Qué condición tiene que darse para considerar duplicado exacto
  **Contenido:** Mismo contenido normalizado, mismo memory_type, mismo scope y mismo scope_component, solo dentro del mismo proyecto o entre memorias globales, y solo contra…

Distractores del mismo tema (NO son respuesta): `w-055`, `w-056`, `w-057`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `es-p18` — español · paráfrasis · grupo de distractores: `delete`

> el usuario borra la nota que había sustituido a otra: qué pasa con la sustituida

Respuestas marcadas (1):

- `w-063` [escrita] **Pista:** Qué pasa con la memoria anterior si se borra su reemplazo aprobado
  **Contenido:** Si la memoria borrada era el reemplazo aplicado de otra que sigue superseded, la anterior no vuelve a ser vigente y se abre un caso succession…

Distractores del mismo tema (NO son respuesta): `w-058`, `w-059`, `w-060`, `w-061`, `w-062`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `es-p19` — español · paráfrasis · grupo de distractores: `cases`

> avisos que se cierran solos cuando desaparece la causa y avisos que solo cierra el usuario

Respuestas marcadas (2):

- `w-090` [escrita] **Pista:** Diferencia entre caso de criterio y caso mecánico
  **Contenido:** Los casos de criterio (contradiction, approval, succession) nunca se cierran solos salvo dos excepciones registradas; los mecánicos (duplicate,…
- `w-207` [escrita] **Pista:** A mechanical case closes itself only when the cause is gone
  **Contenido:** Resolution cause_gone with actor_kind mnemora; a client cannot resolve a mechanical case. Criterion cases (contradiction, approval, succession) never close…

Distractores del mismo tema (NO son respuesta): `w-091`, `w-092`, `w-093`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `es-p20` — español · paráfrasis · grupo de distractores: `emb-round1`

> cuánto ocupa y cuánto tarda en la tarjeta cada modelo de vectores probado

Respuestas marcadas (1):

- `w-100` [escrita] **Pista:** What the round-1 size and speed table measured
  **Contenido:** On the i5-4200M CPU: blink-multilingual-64M 268 MB, load 0.95 s, RSS 140 MB, p50 0.07 ms; potion-multilingual-128M 531 MB, load 1.2 s, RSS 181 MB, p50 6.9 ms;…

Distractores del mismo tema (NO son respuesta): `w-094`, `w-095`, `w-096`, `w-097`, `w-098`, `w-099`, `w-101`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `es-p21` — español · paráfrasis · grupo de distractores: `storage`

> por qué cada escritura va metida en una sola transacción

Respuestas marcadas (1):

- `w-066` [escrita] **Pista:** Why every write runs inside one transaction
  **Contenido:** Each write operation occupies one atomic transaction: all rows or none. A rejected write leaves the store unchanged, which tests assert by reading back the…

Distractores del mismo tema (NO son respuesta): `w-064`, `w-065`, `w-067`, `w-068`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `es-p22` — español · paráfrasis · grupo de distractores: `as-of`

> cuándo una memoria deja de usarse porque se pasó su fecha límite

Respuestas marcadas (1):

- `w-048` [escrita] **Pista:** Cuándo una memoria deja de estar vigente sin supersede
  **Contenido:** Mientras no exista supersede, una memoria deja de estar vigente por valid_until: el filtro de búsqueda y duplicado exige valid_from <= ahora y valid_until nulo…

Distractores del mismo tema (NO son respuesta): `w-044`, `w-045`, `w-046`, `w-047`, `w-049`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `es-p23` — español · paráfrasis · grupo de distractores: `potion-runtime`

> dónde guarda la librería el modelo descargado y cuándo deja de pedirlo por red

Respuestas marcadas (1):

- `w-103` [escrita] **Pista:** Where go-potion caches downloaded models
  **Contenido:** go-potion downloads model.safetensors and tokenizer.json from huggingface.co on first use into GO_POTION_HOME or the per-user cache directory under go-potion.…

Distractores del mismo tema (NO son respuesta): `w-102`, `w-104`, `w-105`, `w-106`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `es-p24` — español · paráfrasis · grupo de distractores: `mixed-id`

> cómo comprobar desde fuera si una memoria confirmada tiene un cambio propuesto sin aplicar

Respuestas marcadas (1):

- `w-186` [escrita] **Pista:** Cómo comprobar si una memoria tiene una propuesta abierta
  **Contenido:** get sobre el memory_id muestra pending_proposal y el proposal_for_memory_id cuando la memoria confirmada tiene una propuesta abierta; pending lista el caso…

Distractores del mismo tema (NO son respuesta): `w-182`, `w-183`, `w-184`, `w-185`, `w-187`, `w-188`, `w-189`, `w-190`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `es-p25` — español · paráfrasis · grupo de distractores: `idempotency`

> se cortó la conexión después de guardar y el cliente lo reintenta: pasa dos veces la nota

Respuestas marcadas (2):

- `w-040` [escrita] **Pista:** Qué pasa si se repite save con la misma idempotency_key
  **Contenido:** Reintentar con la misma clave devuelve el resultado original sin escribir otra memoria. Con la misma clave y distinto contenido, save devuelve…
- `w-041` [escrita] **Pista:** Comprobación de que un reintento tras error de red no duplica
  **Contenido:** Tras un fallo de red después de enviar save, el cliente repite la misma clave. La prueba T02 observa una sola memoria y el mismo memory_id; el núcleo no…

Distractores del mismo tema (NO son respuesta): `w-042`, `w-043`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `en-p01` — inglés · paráfrasis · grupo de distractores: `fts-expression`

> what the search sends to the full-text engine so user input cannot inject syntax

Respuestas marcadas (2):

- `w-017` [escrita] **Pista:** What happens when a query contains quotes or FTS operators
  **Contenido:** A raw query with quotes, asterisks or NEAR never reaches the MATCH expression: every token is wrapped in double quotes, so FTS5 treats the whole input as plain…
- `w-015` [escrita] **Pista:** Cómo se construye la expresión MATCH que se pasa a FTS5
  **Contenido:** buildFTSExpression separa la consulta con las mismas reglas que unicode61, entrecomilla cada token y los une con espacios. FTS5 lee eso como una conjunción de…

Distractores del mismo tema (NO son respuesta): `w-016`, `w-018`, `w-019`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `en-p02` — inglés · paráfrasis · grupo de distractores: `wal-lock`

> why concurrent writers hit a lock error even in WAL mode

Respuestas marcadas (2):

- `w-001` [escrita] **Pista:** Por qué la búsqueda devuelve SQLITE_BUSY si hay otra escritura abierta
  **Contenido:** El adaptador SQLite abre la base en modo WAL y fija busy_timeout a 1000 ms. Si una escritura mantiene el lock más que el timeout, la búsqueda por texto falla…
- `w-003` [escrita] **Pista:** How the adapter avoids concurrent write contention
  **Contenido:** SQLite WAL keeps readers from blocking writers, but two writers still serialize. The adapter keeps busy_timeout at 1000 ms and expects a single owning process;…

Distractores del mismo tema (NO son respuesta): `w-002`, `w-004`, `w-005`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `en-p03` — inglés · paráfrasis · grupo de distractores: `secret-path`

> a repository folder whose path embeds a credential is refused instead of masked

Respuestas marcadas (2):

- `w-006` [escrita] **Pista:** Qué hacer si una ruta de proyecto contiene un secreto
  **Contenido:** Una ruta es identidad y nunca se guarda enmascarada. Si el filtro de secretos la encuentra en la ruta resuelta, en el common dir de Git o en el remoto…
- `w-008` [escrita] **Pista:** Test with a fake key inside the folder path is refused
  **Contenido:** internal/app/t5_d13_test.go builds a path containing a fake credential at run time; save refuses it with invalid_input on path, and the error carries…

Distractores del mismo tema (NO son respuesta): `w-007`, `w-009`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `en-p04` — inglés · paráfrasis · grupo de distractores: `fts-tokenizer`

> the tokenizer setting that lets queries ignore written accents

Respuestas marcadas (2):

- `w-011` [escrita] **Pista:** Why the FTS5 tokenizer strips accents
  **Contenido:** unicode61 remove_diacritics 2 removes diacritics up to level 2, so 'memoria descripcion' matches 'memoría descripción' without a normalized column. It handles…
- `w-010` [escrita] **Pista:** Tokenizador elegido para el índice de texto
  **Contenido:** El tokenizador base del índice FTS5 es unicode61 con remove_diacritics 2: encuentra en español e inglés sin distinguir acentos. La separación de…

Distractores del mismo tema (NO son respuesta): `w-012`, `w-013`, `w-014`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `en-p05` — inglés · paráfrasis · grupo de distractores: `delete`

> why a simple flagged-deletion design was turned down in favour of physical erasure

Respuestas marcadas (1):

- `w-059` [escrita] **Pista:** Alternativa rechazada: borrado lógico que conserva el contenido
  **Contenido:** Se propuso marcar la memoria como borrada y mantener el texto para auditoría. Se rechazó: la especificación exige eliminación física y que el contenido no…

Distractores del mismo tema (NO son respuesta): `w-058`, `w-060`, `w-061`, `w-062`, `w-063`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `en-p06` — inglés · paráfrasis · grupo de distractores: `delete`

> how the second write after a lost reply stays idempotent without keeping erased text

Respuestas marcadas (2):

- `w-043` [escrita] **Pista:** Clave de idempotencia en delete y qué guarda
  **Contenido:** delete conserva solo la clave de su propia operación con el resultado mínimo (conteos y estado), para que el reintento sea idempotente; no guarda contenido, ni…
- `w-209` [escrita] **Pista:** Idempotency keys of other operations are deleted with the memory
  **Contenido:** delete removes idempotency_keys rows of other operations that reference the memory, and the index rows; the key of delete itself is kept in minimal form so a…

Distractores del mismo tema (NO son respuesta): `w-058`, `w-059`, `w-060`, `w-061`, `w-062`, `w-063`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `en-p07` — inglés · paráfrasis · grupo de distractores: `authority`

> who is allowed to mark a memory as individually chosen rather than merely reported

Respuestas marcadas (1):

- `w-029` [escrita] **Pista:** What selected provenance means and who can produce it
  **Contenido:** provenance_level selected is produced only through the TrustedClientPort, when the user confirms in Mnemora's own dialog. An agent sending selected receives…

Distractores del mismo tema (NO son respuesta): `w-026`, `w-027`, `w-028`, `w-030`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `en-p08` — inglés · paráfrasis · grupo de distractores: `epistemic`

> what makes a memory preliminary and which fields are expected

Respuestas marcadas (2):

- `w-075` [escrita] **Pista:** What completeness means for a preliminary memory
  **Contenido:** A memory is preliminary when an expected field is missing; EvaluateCompleteness returns the missing fields. Expected fields are memory_type, retrieval_cue,…
- `w-052` [escrita] **Pista:** Allowed values of confidence and what happens when it is missing
  **Contenido:** confidence is low, medium or high; any other value is invalid_input on confidence. It is not an expected field of save: if absent the memory is not…

Distractores del mismo tema (NO son respuesta): `w-050`, `w-051`, `w-053`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `en-p09` — inglés · paráfrasis · grupo de distractores: `rrf`

> adding two rankings by their positions instead of blending their scores

Respuestas marcadas (1):

- `w-115` [escrita] **Pista:** How reciprocal rank fusion combines two ranked lists
  **Contenido:** RRF sums 1/(60 + rank) for each route with a 1-based rank and orders by the sum, ties broken by id. In the round-1 harness the routes were the FTS5 baseline…

Distractores del mismo tema (NO son respuesta): `w-116`, `w-117`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `en-p10` — inglés · paráfrasis · grupo de distractores: `project-locations`

> stitching a new copy of a repository to the existing workspace only after a human agrees

Respuestas marcadas (4):

- `w-021` [escrita] **Pista:** Decisión descartada: fusionar automáticamente dos clones del mismo remoto
  **Contenido:** Se consideró fusionar dos clones del mismo repositorio comparando el remoto, pero se rechazó: un clon nuevo se muestra como possible_match hasta que una…
- `w-022` [escrita] **Pista:** Matching a moved directory to its earlier project
  **Contenido:** A directory moved on disk is detected because its git common dir still points at the same place. Mnemora matches the location by ProjectLocationByCommonDir and…
- `w-025` [escrita] **Pista:** Cómo confirmar un vínculo de proyecto desde la terminal
  **Contenido:** El comando de terminal llama a status con path para obtener match_token y después confirma por TrustedClientPort con confirm_project_link e idempotency_key.…
- `w-024` [escrita] **Pista:** Why projects no longer stores path or git_common_dir columns
  **Contenido:** After D9 a project is keyed by id only; each folder lives in project_locations with kind path or git. RelinkProject was dropped because adding a location…

Distractores del mismo tema (NO son respuesta): `w-020`, `w-023`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `en-p11` — inglés · paráfrasis · grupo de distractores: `secret-filter`

> how the tool behaves after a credential label when it cannot tell an innocent word from a secret

Respuestas marcadas (2):

- `w-031` [escrita] **Pista:** Regla vigente cuando no está claro si un valor es un secreto
  **Contenido:** D11, ocultar ante la duda: tras una etiqueta de credencial con asignación se oculta el valor entero salvo que esté en una lista corta de formas inocentes.…
- `d-d11` [derivada] **Pista:** Decision D11 recorded in odd/tasks/core-save-and-trace.md: Hide on doubt (user decision 2026-12-29): after a credential label with an assignment the value is hidden whole unless it is in a short closed list…
  **Contenido:** Hide on doubt (user decision 2026-12-29): after a credential label with an assignment the value is hidden whole unless it is in a short closed list of innocent…

Distractores del mismo tema (NO son respuesta): `w-032`, `w-033`, `w-034`, `w-035`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `en-p12` — inglés · paráfrasis · grupo de distractores: `entities`

> each revision keeps the full set of named things it mentioned, earlier ones untouched

Respuestas marcadas (2):

- `w-078` [escrita] **Pista:** Qué conjunto de entidades conserva cada versión
  **Contenido:** D12: memory_entities es memory_id, version_number, entity_id y guarda el conjunto completo de cada versión. Al insertar una versión nueva se inserta su…
- `d-d12` [derivada] **Pista:** Decision D12 recorded in odd/tasks/core-save-and-trace.md: The entities of a memory are the complete set of EACH version: `memory_entities` is `memory_id`, `version_number`, `entity_id`.
  **Contenido:** The entities of a memory are the complete set of EACH version: `memory_entities` is `memory_id`, `version_number`, `entity_id`. Inserting a new version inserts…

Distractores del mismo tema (NO son respuesta): `w-079`, `w-080`, `w-081`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `en-p13` — inglés · paráfrasis · grupo de distractores: `terminal`

> why the core returns codes and clients phrase the human messages

Respuestas marcadas (1):

- `w-088` [escrita] **Pista:** Texts live in clients, error codes in the core
  **Contenido:** The core returns stable error codes and data, never sentences; the terminal command and other clients supply the Spanish or English text. Errors are identified…

Distractores del mismo tema (NO son respuesta): `w-086`, `w-087`, `w-089`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `en-p14` — inglés · paráfrasis · grupo de distractores: `storage`

> what happens to the database file when the process dies mid-write

Respuestas marcadas (3):

- `w-183` [escrita] **Pista:** Qué pasa con el WAL si el proceso muere a mitad de una escritura
  **Contenido:** SQLite recupera el WAL al abrir la base; una transacción incompleta se descarta y el esquema queda en la versión anterior. Por eso las migraciones corren…
- `w-066` [escrita] **Pista:** Why every write runs inside one transaction
  **Contenido:** Each write operation occupies one atomic transaction: all rows or none. A rejected write leaves the store unchanged, which tests assert by reading back the…
- `d-c-open` [derivada] **Pista:** Go doc comment of func Open in internal/adapter/sqlite/store.go: Open opens or initialises the database at path.
  **Contenido:** Open opens or initialises the database at path. It creates the file with mode 0600 only when it does not exist and refuses a missing parent directory instead…

Distractores del mismo tema (NO son respuesta): `w-064`, `w-065`, `w-067`, `w-068`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `en-p15` — inglés · paráfrasis · grupo de distractores: `search-runtime`

> a project search with an empty project identifier must match nothing rather than everything

Respuestas marcadas (2):

- `w-070` [escrita] **Pista:** How the scope filter keeps a project search from leaking another project
  **Contenido:** ScopeFilterProject binds scope='project' AND m.project_id = ?, so an empty project id returns zero rows instead of all. ScopeFilterGlobal returns only global…
- `w-205` [escrita] **Pista:** Why an empty project id must return zero rows and not all rows
  **Contenido:** A project-scoped search with an empty ProjectID is a programming error; returning all project rows would leak other projects' memories. The SQL branch binds…

Distractores del mismo tema (NO son respuesta): `w-069`, `w-071`, `w-072`, `w-073`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `en-p16` — inglés · paráfrasis · grupo de distractores: `delete`

> a deletion closes every open case of the memory keeping only minimal facts

Respuestas marcadas (2):

- `w-061` [escrita] **Pista:** Who may erase a memory and what an agent gets
  **Contenido:** Only a person through a trusted client with captured confirmation may call delete. An agent calling delete receives forbidden. Every case of the memory is…
- `w-090` [escrita] **Pista:** Diferencia entre caso de criterio y caso mecánico
  **Contenido:** Los casos de criterio (contradiction, approval, succession) nunca se cierran solos salvo dos excepciones registradas; los mecánicos (duplicate,…

Distractores del mismo tema (NO son respuesta): `w-058`, `w-059`, `w-060`, `w-062`, `w-063`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `en-p17` — inglés · paráfrasis · grupo de distractores: `emb-round1`

> the round-1 corpus was too small and its labels were an AI draft

Respuestas marcadas (1):

- `w-097` [escrita] **Pista:** Por qué el corpus de 60 memorias no discrimina entre modelos
  **Contenido:** Con 60 memorias, una selección aleatoria de 5 acierta el 8% de las veces y un acierto mueve el recall 0.10. Las diferencias de 0.885, 0.923 y 0.885 entre los…

Distractores del mismo tema (NO son respuesta): `w-094`, `w-095`, `w-096`, `w-098`, `w-099`, `w-100`, `w-101`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `en-p18` — inglés · paráfrasis · grupo de distractores: `potion-runtime`

> why the checksum of the model file stops matching after the first load

Respuestas marcadas (2):

- `w-102` [escrita] **Pista:** How go-potion stores a model file after the first load
  **Contenido:** go-potion's alignSafetensors pads the JSON header of model.safetensors so the embeddings tensor starts on a cache line boundary, rewriting the file on first…
- `w-165` [escrita] **Pista:** go-potion rewrote the model file and the published SHA-256 stopped matching
  **Contenido:** Cause: alignSafetensors pads the safetensors header on first load so the embeddings tensor is aligned. The file hash changes after the first load; integrity…

Distractores del mismo tema (NO son respuesta): `w-103`, `w-104`, `w-105`, `w-106`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `en-p19` — inglés · paráfrasis · grupo de distractores: `yzma-runtime`

> why the native llama.cpp build must match the Go binding exactly

Respuestas marcadas (1):

- `w-107` [escrita] **Pista:** A newer llama.cpp build crashed llama_init_from_model with a segfault
  **Contenido:** Using a newer llama.cpp build (b13833) with yzma v1.36.0 segfaulted inside llama_init_from_model because llama_context_params changed layout. The harness must…

Distractores del mismo tema (NO son respuesta): `w-108`, `w-109`, `w-110`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `en-p20` — inglés · paráfrasis · grupo de distractores: `no-answer`

> why a dense retriever cannot simply return nothing when the topic is absent

Respuestas marcadas (2):

- `w-114` [escrita] **Pista:** Why FTS5 naturally returns empty on an absent topic
  **Contenido:** The conjunction query requires every token to appear in a memory, so an unrelated question with foreign vocabulary matches nothing. That lexical gate is not…
- `w-113` [escrita] **Pista:** FTS5 devolvió cero resultados en las tres consultas sin respuesta de la ronda 1
  **Contenido:** Las tres consultas sin respuesta (replicación de PostgreSQL en Kubernetes, su versión en inglés y la política de vacaciones del equipo de ventas) no tuvieron…

Distractores del mismo tema (NO son respuesta): `w-111`, `w-112`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `id-01` — identificadores · identificador exacto · grupo de distractores: `code-dup`

> ExactDuplicate

Respuestas marcadas (2):

- `w-135` [escrita] **Pista:** Qué hace ExactDuplicate en el adaptador SQLite
  **Contenido:** ExactDuplicate busca una fila de memories unida a memory_versions cuyo normalized_content coincide, con mismo memory_type, scope y scope_component, vigente en…
- `w-136` [escrita] **Pista:** ExactDuplicate did not validate MemoryType before E2T3
  **Contenido:** Finding (a) of the E2T1 review: ExactDuplicate did not validate MemoryType, so an unknown type could be queried. Folded into E2T3 with a validation returning…

Distractores del mismo tema (NO son respuesta): `w-137`, `w-138`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `id-02` — identificadores · identificador exacto · grupo de distractores: `code-search`

> buildFTSExpression

Respuestas marcadas (2):

- `w-015` [escrita] **Pista:** Cómo se construye la expresión MATCH que se pasa a FTS5
  **Contenido:** buildFTSExpression separa la consulta con las mismas reglas que unicode61, entrecomilla cada token y los une con espacios. FTS5 lee eso como una conjunción de…
- `w-130` [escrita] **Pista:** Cómo funciona buildFTSExpression dentro de internal/adapter/sqlite/search.go
  **Contenido:** buildFTSExpression tokeniza la consulta con ftsTokens, que acepta letras, dígitos, guion bajo y marcas combinantes, y devuelve los tokens entrecomillados…

Distractores del mismo tema (NO son respuesta): `w-131`, `w-132`, `w-133`, `w-134`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `id-03` — identificadores · identificador exacto · grupo de distractores: `code-save`

> SaveMemory

Respuestas marcadas (2):

- `w-125` [escrita] **Pista:** Qué hace SaveMemory y qué devuelve
  **Contenido:** SaveMemory en internal/app/save.go valida la entrada, normaliza el contenido, pasa los textos por el detector de secretos y llama al repositorio dentro de una…
- `w-128` [escrita] **Pista:** Cómo guardar una memoria desde un agente y ver el resultado
  **Contenido:** Llama a save con actor_kind agent, content, scope project, project_id, source e idempotency_key. La respuesta trae memory_id y version; después get con ese…

Distractores del mismo tema (NO son respuesta): `w-126`, `w-127`, `w-129`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `id-04` — identificadores · identificador exacto · grupo de distractores: `code-domain`

> NormalizeTopicKey

Respuestas marcadas (1):

- `w-137` [escrita] **Pista:** Qué hace NormalizeTopicKey y cuándo search devuelve invalid_input
  **Contenido:** NormalizeTopicKey pasa a minúsculas, quita acentos y usa guiones y barra como separador. ValidateTopicKeyFilter rechaza con invalid_input sobre topic_key si un…

Distractores del mismo tema (NO son respuesta): `w-139`, `w-140`, `w-141`, `w-142`, `w-143`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `id-05` — identificadores · identificador exacto · grupo de distractores: `code-domain`

> EffectiveAuthority

Respuestas marcadas (2):

- `w-026` [escrita] **Pista:** De qué depende la autoridad de una versión de memoria
  **Contenido:** authority se calcula, no se acepta como entrada: combina provenance_level, si la memoria es una decisión confirmada por el usuario y el ámbito. Un agente nunca…
- `w-139` [escrita] **Pista:** Qué hace EffectiveAuthority en el dominio
  **Contenido:** EffectiveAuthority calcula la autoridad de una versión a partir de provenance_level, si es una decisión confirmada y el ámbito; nunca lee un campo authority de…

Distractores del mismo tema (NO son respuesta): `w-140`, `w-141`, `w-142`, `w-143`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `id-06` — identificadores · identificador exacto · grupo de distractores: `code-delete`

> DeleteMemory

Respuestas marcadas (1):

- `w-152` [escrita] **Pista:** Qué hace DeleteMemory en una sola transacción
  **Contenido:** DeleteMemory elimina la memoria, sus versiones, evidencias, relaciones, estado de código, confirmaciones que la referencian, filas del índice de texto, claves…

Distractores del mismo tema (NO son respuesta): `w-153`, `w-154`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `id-07` — identificadores · identificador exacto · grupo de distractores: `code-cases`

> EvaluateCompleteness

Respuestas marcadas (2):

- `w-141` [escrita] **Pista:** Qué devuelve EvaluateCompleteness y qué campos espera
  **Contenido:** EvaluateCompleteness devuelve missing_fields y empty_fields sobre los campos esperados memory_type, retrieval_cue, epistemic_status y relevance, usando el…
- `w-075` [escrita] **Pista:** What completeness means for a preliminary memory
  **Contenido:** A memory is preliminary when an expected field is missing; EvaluateCompleteness returns the missing fields. Expected fields are memory_type, retrieval_cue,…

Distractores del mismo tema (NO son respuesta): `w-155`, `w-156`, `w-157`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `id-08` — identificadores · identificador exacto · grupo de distractores: `wal-lock`

> SQLITE_BUSY

Respuestas marcadas (2):

- `w-001` [escrita] **Pista:** Por qué la búsqueda devuelve SQLITE_BUSY si hay otra escritura abierta
  **Contenido:** El adaptador SQLite abre la base en modo WAL y fija busy_timeout a 1000 ms. Si una escritura mantiene el lock más que el timeout, la búsqueda por texto falla…
- `w-004` [escrita] **Pista:** Error SQLITE_BUSY al ejecutar search durante la migración
  **Contenido:** En la migración v1→v2 la búsqueda se ejecutó dentro de la misma transacción que la escritura y devolvió SQLITE_BUSY. La causa era el lock retenido por la…

Distractores del mismo tema (NO son respuesta): `w-002`, `w-003`, `w-005`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `id-09` — identificadores · identificador exacto · grupo de distractores: `storage`

> schema_too_new

Respuestas marcadas (1):

- `w-067` [escrita] **Pista:** La versión del esquema se comprueba al abrir la base
  **Contenido:** Al abrir una base con versión de esquema posterior a la conocida, el adaptador devuelve schema_too_new y no escribe. Las migraciones v1→v2 y v2→v3 se aplican…

Distractores del mismo tema (NO son respuesta): `w-064`, `w-065`, `w-066`, `w-068`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `id-10` — identificadores · identificador con otro formato o separación · grupo de distractores: `code-dup`

> exact duplicate

Respuestas marcadas (5):

- `w-054` [escrita] **Pista:** Qué condición tiene que darse para considerar duplicado exacto
  **Contenido:** Mismo contenido normalizado, mismo memory_type, mismo scope y mismo scope_component, solo dentro del mismo proyecto o entre memorias globales, y solo contra…
- `w-135` [escrita] **Pista:** Qué hace ExactDuplicate en el adaptador SQLite
  **Contenido:** ExactDuplicate busca una fila de memories unida a memory_versions cuyo normalized_content coincide, con mismo memory_type, scope y scope_component, vigente en…
- `w-136` [escrita] **Pista:** ExactDuplicate did not validate MemoryType before E2T3
  **Contenido:** Finding (a) of the E2T1 review: ExactDuplicate did not validate MemoryType, so an unknown type could be queried. Folded into E2T3 with a validation returning…
- `d-c-exactduplicate` [derivada] **Pista:** Go doc comment of func ExactDuplicate in internal/adapter/sqlite/search.go: ExactDuplicate implements the exact-duplicate lookup of §11 (S1).
  **Contenido:** ExactDuplicate implements the exact-duplicate lookup of §11 (S1). The comparison is over the normalised content of the current version, and the row must be…
- `d-c-duplicatequery` [derivada] **Pista:** Go doc comment of type DuplicateQuery in internal/port/ports.go: DuplicateQuery is the exact-duplicate lookup of §11: the same normalised content, memory_type, scope and scope_component, only within the same…
  **Contenido:** DuplicateQuery is the exact-duplicate lookup of §11: the same normalised content, memory_type, scope and scope_component, only within the same project or…

Distractores del mismo tema (NO son respuesta): `w-137`, `w-138`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `id-11` — identificadores · identificador con otro formato o separación · grupo de distractores: `code-search`

> build fts expression

Respuestas marcadas (3):

- `w-015` [escrita] **Pista:** Cómo se construye la expresión MATCH que se pasa a FTS5
  **Contenido:** buildFTSExpression separa la consulta con las mismas reglas que unicode61, entrecomilla cada token y los une con espacios. FTS5 lee eso como una conjunción de…
- `w-130` [escrita] **Pista:** Cómo funciona buildFTSExpression dentro de internal/adapter/sqlite/search.go
  **Contenido:** buildFTSExpression tokeniza la consulta con ftsTokens, que acepta letras, dígitos, guion bajo y marcas combinantes, y devuelve los tokens entrecomillados…
- `d-c-searchtext` [derivada] **Pista:** Go doc comment of func SearchText in internal/adapter/sqlite/search.go: SearchText runs the full-text search of §12 with the filters applied before ordering.
  **Contenido:** SearchText runs the full-text search of §12 with the filters applied before ordering. The query is turned into a safe full-text expression, so a raw query…

Distractores del mismo tema (NO son respuesta): `w-131`, `w-132`, `w-133`, `w-134`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `id-12` — identificadores · identificador con otro formato o separación · grupo de distractores: `code-save`

> normalize content

Respuestas marcadas (3):

- `w-127` [escrita] **Pista:** What NormalizeContent does to memory content before duplicate checks
  **Contenido:** NormalizeContent collapses whitespace, trims and lowercases for comparison, and ExactDuplicate compares normalized_content of the current version. The stored…
- `w-143` [escrita] **Pista:** Qué hace NormalizeContent y dónde se usa
  **Contenido:** NormalizeContent vive en internal/domain y se usa para comparar contenido duplicado y para normalizar el texto antes de decidir si queda algo útil tras el…
- `d-f-348` [derivada] **Pista:** Prueba Go TestNormalizeContentAppliesUnicodeNFC en internal/domain/normalization_test.go: same value, otherwise two typings of "sesión" would not be exact duplicates.
  **Contenido:** La prueba TestNormalizeContentAppliesUnicodeNFC vive en internal/domain/normalization_test.go. same value, otherwise two typings of "sesión" would not be exact…

Distractores del mismo tema (NO son respuesta): `w-125`, `w-126`, `w-128`, `w-129`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `id-13` — identificadores · identificador con otro formato o separación · grupo de distractores: `code-project`

> project location by common dir

Respuestas marcadas (3):

- `w-148` [escrita] **Pista:** Qué hace ProjectLocationByCommonDir
  **Contenido:** ProjectLocationByCommonDir busca la ubicación cuyo git_common_dir coincide con el del repositorio; si hay varias filas del mismo common dir dentro del mismo…
- `w-022` [escrita] **Pista:** Matching a moved directory to its earlier project
  **Contenido:** A directory moved on disk is detected because its git common dir still points at the same place. Mnemora matches the location by ProjectLocationByCommonDir and…
- `w-085` [escrita] **Pista:** Cómo saber si una carpeta es un worktree o un clon distinto
  **Contenido:** CommonDir apunta al directorio común de Git; dos carpetas con el mismo CommonDir son el mismo repositorio (worktrees o carpeta movida). Un clon nuevo tiene…

Distractores del mismo tema (NO son respuesta): `w-149`, `w-150`, `w-151`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `id-14` — identificadores · identificador con otro formato o separación · grupo de distractores: `code-delete`

> DELETE MEMORY

Respuestas marcadas (1):

- `w-152` [escrita] **Pista:** Qué hace DeleteMemory en una sola transacción
  **Contenido:** DeleteMemory elimina la memoria, sus versiones, evidencias, relaciones, estado de código, confirmaciones que la referencian, filas del índice de texto, claves…

Distractores del mismo tema (NO son respuesta): `w-153`, `w-154`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `id-15` — identificadores · identificador con otro formato o separación · grupo de distractores: `code-cases`

> resolve pending case

Respuestas marcadas (3):

- `w-155` [escrita] **Pista:** Qué devuelve pending y qué campos lleva cada caso
  **Contenido:** pending lista los casos abiertos con case_id, kind, cause_code, memory_id, second_memory_id, reason, proposed_fields, missing_fields, proposed_for_memory_id,…
- `w-156` [escrita] **Pista:** What resolve accepts and which resolution values exist
  **Contenido:** resolve takes case_id, resolution, resolution_reason and idempotency_key, plus expected_version when the case is an approval. resolution is one of approved,…
- `w-170` [escrita] **Pista:** Cómo revisar los casos pendientes desde la terminal
  **Contenido:** El comando de terminal lista los casos abiertos con su case_id, kind, cause_code, memory_id, second_memory_id, reason, proposed_fields y proposed_for_version.…

Distractores del mismo tema (NO son respuesta): `w-157`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `id-16` — identificadores · identificador con otro formato o separación · grupo de distractores: `code-save`

> memory type valid

Respuestas marcadas (3):

- `w-142` [escrita] **Pista:** Un memory_type desconocido es invalid_input y no un valor libre
  **Contenido:** MemoryType.Valid acepta solo episodic, semantic, procedural, decision y state. working queda fuera de la etapa 1 y se rechaza con invalid_input sobre…
- `w-140` [escrita] **Pista:** What ValidateVersionInput rejects
  **Contenido:** ValidateVersionInput rejects an unknown memory_type, empty content, invalid scope, confidence outside low/medium/high, and valid_until not strictly after…
- `w-171` [escrita] **Pista:** How to add a new memory type value
  **Contenido:** Add the constant in internal/domain/value.go, extend MemoryType.Valid, update the specification table, and add tests for the new value and for an unknown one…

Distractores del mismo tema (NO son respuesta): `w-125`, `w-126`, `w-127`, `w-128`, `w-129`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `id-17` — identificadores · descripción en lenguaje natural del código · grupo de distractores: `code-domain`

> the function that decides the authority of a version from provenance and confirmation

Respuestas marcadas (3):

- `w-139` [escrita] **Pista:** Qué hace EffectiveAuthority en el dominio
  **Contenido:** EffectiveAuthority calcula la autoridad de una versión a partir de provenance_level, si es una decisión confirmada y el ámbito; nunca lee un campo authority de…
- `w-026` [escrita] **Pista:** De qué depende la autoridad de una versión de memoria
  **Contenido:** authority se calcula, no se acepta como entrada: combina provenance_level, si la memoria es una decisión confirmada por el usuario y el ámbito. Un agente nunca…
- `d-s-060` [derivada] **Pista:** Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `authority`
  **Contenido:** `authority` — Derivado — Se calcula de la versión y sus confirmaciones (§5); no se almacena como entrada (sección «3. Modelo de datos (C3)» de…

Distractores del mismo tema (NO son respuesta): `w-140`, `w-141`, `w-142`, `w-143`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `id-18` — identificadores · descripción en lenguaje natural del código · grupo de distractores: `code-search`

> the code that turns a raw query into a safe full-text expression

Respuestas marcadas (4):

- `w-130` [escrita] **Pista:** Cómo funciona buildFTSExpression dentro de internal/adapter/sqlite/search.go
  **Contenido:** buildFTSExpression tokeniza la consulta con ftsTokens, que acepta letras, dígitos, guion bajo y marcas combinantes, y devuelve los tokens entrecomillados…
- `w-015` [escrita] **Pista:** Cómo se construye la expresión MATCH que se pasa a FTS5
  **Contenido:** buildFTSExpression separa la consulta con las mismas reglas que unicode61, entrecomilla cada token y los une con espacios. FTS5 lee eso como una conjunción de…
- `d-c-searchtext` [derivada] **Pista:** Go doc comment of func SearchText in internal/adapter/sqlite/search.go: SearchText runs the full-text search of §12 with the filters applied before ordering.
  **Contenido:** SearchText runs the full-text search of §12 with the filters applied before ordering. The query is turned into a safe full-text expression, so a raw query…
- `d-c-textquery` [derivada] **Pista:** Go doc comment of type TextQuery in internal/port/ports.go: TextQuery is a full-text lookup over the already secret-filtered text of every memory version (§12).
  **Contenido:** TextQuery is a full-text lookup over the already secret-filtered text of every memory version (§12). Text is the raw user query; the store turns it into a safe…

Distractores del mismo tema (NO son respuesta): `w-131`, `w-132`, `w-133`, `w-134`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `id-19` — identificadores · descripción en lenguaje natural del código · grupo de distractores: `code-delete`

> the record kept forever after a memory is erased, without its text

Respuestas marcadas (3):

- `w-058` [escrita] **Pista:** Qué guarda el registro de borrado y qué no guarda nunca
  **Contenido:** deletion_marks conserva memory_id, tipo, ámbito, proyecto, fechas, autoridad, versión y motivo opcional. Nunca guarda contenido, retrieval_cue, evidencia,…
- `w-153` [escrita] **Pista:** What deletion_marks never stores
  **Contenido:** deletion_marks stores ids, dates, memory_type, scope, project ids, actor ids, last_status, provenance_level, authority, version_count, replaced and replacing…
- `d-s-049` [derivada] **Pista:** Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `deletion_marks`
  **Contenido:** `deletion_marks` — `memory_id`, `memory_type`, `scope`, `project_id`, `origin_project_id`, `created_at`, `created_by_actor_kind`, `created_by_person_id`,…

Distractores del mismo tema (NO son respuesta): `w-152`, `w-154`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `id-20` — identificadores · descripción en lenguaje natural del código · grupo de distractores: `storage`

> the check that refuses to open a database written by a newer schema version

Respuestas marcadas (4):

- `w-067` [escrita] **Pista:** La versión del esquema se comprueba al abrir la base
  **Contenido:** Al abrir una base con versión de esquema posterior a la conocida, el adaptador devuelve schema_too_new y no escribe. Las migraciones v1→v2 y v2→v3 se aplican…
- `d-s-037` [derivada] **Pista:** Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `metadata`
  **Contenido:** `metadata` — `key` PK, `value` — `schema_version` es obligatorio. Al abrir, si `schema_version` es mayor que la soportada se rechaza con `schema_too_new` sin…
- `d-t46` [derivada] **Pista:** Regla de prueba T46 de la especificación: Base con `schema_version` mayor que la soportada
  **Contenido:** La prueba T46 (C3) cubre: Base con `schema_version` mayor que la soportada Su resultado observable es: Error `schema_too_new`; archivo sin cambios
- `d-c-schemaversion` [derivada] **Pista:** Go doc comment of const SchemaVersion in internal/adapter/sqlite/store.go: SchemaVersion is the newest schema this adapter opens, migrates to and reports to status (§3).
  **Contenido:** SchemaVersion is the newest schema this adapter opens, migrates to and reports to status (§3). A file that declares a newer one is refused. Version 1 is E1;…

Distractores del mismo tema (NO son respuesta): `w-064`, `w-065`, `w-066`, `w-068`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `id-21` — identificadores · descripción en lenguaje natural del código · grupo de distractores: `code-dup`

> the lookup that finds an identical memory by normalised content and type

Respuestas marcadas (4):

- `w-135` [escrita] **Pista:** Qué hace ExactDuplicate en el adaptador SQLite
  **Contenido:** ExactDuplicate busca una fila de memories unida a memory_versions cuyo normalized_content coincide, con mismo memory_type, scope y scope_component, vigente en…
- `w-054` [escrita] **Pista:** Qué condición tiene que darse para considerar duplicado exacto
  **Contenido:** Mismo contenido normalizado, mismo memory_type, mismo scope y mismo scope_component, solo dentro del mismo proyecto o entre memorias globales, y solo contra…
- `d-c-exactduplicate` [derivada] **Pista:** Go doc comment of func ExactDuplicate in internal/adapter/sqlite/search.go: ExactDuplicate implements the exact-duplicate lookup of §11 (S1).
  **Contenido:** ExactDuplicate implements the exact-duplicate lookup of §11 (S1). The comparison is over the normalised content of the current version, and the row must be…
- `d-c-duplicatequery` [derivada] **Pista:** Go doc comment of type DuplicateQuery in internal/port/ports.go: DuplicateQuery is the exact-duplicate lookup of §11: the same normalised content, memory_type, scope and scope_component, only within the same…
  **Contenido:** DuplicateQuery is the exact-duplicate lookup of §11: the same normalised content, memory_type, scope and scope_component, only within the same project or…

Distractores del mismo tema (NO son respuesta): `w-136`, `w-137`, `w-138`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `id-22` — identificadores · descripción en lenguaje natural del código · grupo de distractores: `code-dup`

> the function that lowercases and strips accents from a topic label

Respuestas marcadas (3):

- `w-137` [escrita] **Pista:** Qué hace NormalizeTopicKey y cuándo search devuelve invalid_input
  **Contenido:** NormalizeTopicKey pasa a minúsculas, quita acentos y usa guiones y barra como separador. ValidateTopicKeyFilter rechaza con invalid_input sobre topic_key si un…
- `w-073` [escrita] **Pista:** Normalización de topic_key y su rechazo cuando queda vacío
  **Contenido:** topic_key se normaliza a minúsculas, sin acentos, con guiones y barra como separador. Si un topic_key explícito normaliza a vacío, la búsqueda responde…
- `d-c-normalizetopickey` [derivada] **Pista:** Go doc comment of func NormalizeTopicKey in internal/domain/normalization.go: NormalizeTopicKey is the topic_key normalisation of §11.1: lowercase, no accents, and hyphen and slash act as separators.
  **Contenido:** NormalizeTopicKey is the topic_key normalisation of §11.1: lowercase, no accents, and hyphen and slash act as separators. A run of whitespace becomes one…

Distractores del mismo tema (NO son respuesta): `w-135`, `w-136`, `w-138`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `id-23` — identificadores · descripción en lenguaje natural del código · grupo de distractores: `code-domain`

> the check that lists which expected fields a memory still lacks

Respuestas marcadas (2):

- `w-141` [escrita] **Pista:** Qué devuelve EvaluateCompleteness y qué campos espera
  **Contenido:** EvaluateCompleteness devuelve missing_fields y empty_fields sobre los campos esperados memory_type, retrieval_cue, epistemic_status y relevance, usando el…
- `w-075` [escrita] **Pista:** What completeness means for a preliminary memory
  **Contenido:** A memory is preliminary when an expected field is missing; EvaluateCompleteness returns the missing fields. Expected fields are memory_type, retrieval_cue,…

Distractores del mismo tema (NO son respuesta): `w-139`, `w-140`, `w-142`, `w-143`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `mix-01` — identificadores · frase mixta español + identificador inglés · grupo de distractores: `code-delete`

> si delete devuelve physical_cleanup incomplete qué hay que hacer después

Respuestas marcadas (1):

- `w-062` [escrita] **Pista:** physical_cleanup incomplete y su reintento
  **Contenido:** Si la limpieza física no puede completarse, delete responde physical_cleanup='incomplete' y los datos lógicos ya están eliminados; status con cleanup:true la…

Distractores del mismo tema (NO son respuesta): `w-152`, `w-153`, `w-154`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `mix-02` — identificadores · frase mixta español + identificador inglés · grupo de distractores: `code-search`

> cuando buildFTSExpression recibe una consulta con comillas qué genera exactamente

Respuestas marcadas (3):

- `w-015` [escrita] **Pista:** Cómo se construye la expresión MATCH que se pasa a FTS5
  **Contenido:** buildFTSExpression separa la consulta con las mismas reglas que unicode61, entrecomilla cada token y los une con espacios. FTS5 lee eso como una conjunción de…
- `w-130` [escrita] **Pista:** Cómo funciona buildFTSExpression dentro de internal/adapter/sqlite/search.go
  **Contenido:** buildFTSExpression tokeniza la consulta con ftsTokens, que acepta letras, dígitos, guion bajo y marcas combinantes, y devuelve los tokens entrecomillados…
- `d-c-textquery` [derivada] **Pista:** Go doc comment of type TextQuery in internal/port/ports.go: TextQuery is a full-text lookup over the already secret-filtered text of every memory version (§12).
  **Contenido:** TextQuery is a full-text lookup over the already secret-filtered text of every memory version (§12). Text is the raw user query; the store turns it into a safe…

Distractores del mismo tema (NO son respuesta): `w-131`, `w-132`, `w-133`, `w-134`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `mix-03` — identificadores · frase mixta español + identificador inglés · grupo de distractores: `code-dup`

> por qué ExactDuplicate excluye el propio memory_id al actualizar

Respuestas marcadas (4):

- `w-136` [escrita] **Pista:** ExactDuplicate did not validate MemoryType before E2T3
  **Contenido:** Finding (a) of the E2T1 review: ExactDuplicate did not validate MemoryType, so an unknown type could be queried. Folded into E2T3 with a validation returning…
- `w-056` [escrita] **Pista:** An update that produces its own duplicate report
  **Contenido:** R3-update-self-duplicate: update could report a memory as a duplicate of itself. Fixed in a088359 by passing the memory id as ExcludeMemoryID to…
- `w-135` [escrita] **Pista:** Qué hace ExactDuplicate en el adaptador SQLite
  **Contenido:** ExactDuplicate busca una fila de memories unida a memory_versions cuyo normalized_content coincide, con mismo memory_type, scope y scope_component, vigente en…
- `d-c-exactduplicate` [derivada] **Pista:** Go doc comment of func ExactDuplicate in internal/adapter/sqlite/search.go: ExactDuplicate implements the exact-duplicate lookup of §11 (S1).
  **Contenido:** ExactDuplicate implements the exact-duplicate lookup of §11 (S1). The comparison is over the normalised content of the current version, and the row must be…

Distractores del mismo tema (NO son respuesta): `w-137`, `w-138`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `mix-04` — identificadores · frase mixta español + identificador inglés · grupo de distractores: `wal-lock`

> por qué un search devuelve SQLITE_BUSY durante una migración

Respuestas marcadas (1):

- `w-004` [escrita] **Pista:** Error SQLITE_BUSY al ejecutar search durante la migración
  **Contenido:** En la migración v1→v2 la búsqueda se ejecutó dentro de la misma transacción que la escritura y devolvió SQLITE_BUSY. La causa era el lock retenido por la…

Distractores del mismo tema (NO son respuesta): `w-001`, `w-002`, `w-003`, `w-005`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `mix-05` — identificadores · frase mixta español + identificador inglés · grupo de distractores: `code-save`

> qué campos devuelve SaveMemory cuando la memoria queda preliminary

Respuestas marcadas (2):

- `w-125` [escrita] **Pista:** Qué hace SaveMemory y qué devuelve
  **Contenido:** SaveMemory en internal/app/save.go valida la entrada, normaliza el contenido, pasa los textos por el detector de secretos y llama al repositorio dentro de una…
- `w-053` [escrita] **Pista:** La respuesta de save informa missing_fields y empty_fields por separado
  **Contenido:** Una memoria en preliminary por falta de campos esperados lista en missing_fields los ausentes y en empty_fields los que llegaron vacíos. Las entidades y la…

Distractores del mismo tema (NO son respuesta): `w-126`, `w-127`, `w-128`, `w-129`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `mix-06` — identificadores · frase mixta español + identificador inglés · grupo de distractores: `code-project`

> cómo se responde a confirm_project_link si la ruta lleva un secreto

Respuestas marcadas (2):

- `w-006` [escrita] **Pista:** Qué hacer si una ruta de proyecto contiene un secreto
  **Contenido:** Una ruta es identidad y nunca se guarda enmascarada. Si el filtro de secretos la encuentra en la ruta resuelta, en el common dir de Git o en el remoto…
- `w-009` [escrita] **Pista:** Cómo comprobar a mano que una ruta con secreto se rechaza
  **Contenido:** Pasa una ruta con un valor que parezca credencial a save o status: la respuesta debe traer invalid_input sobre path, secret_markers con la clase detectada y…

Distractores del mismo tema (NO son respuesta): `w-148`, `w-149`, `w-150`, `w-151`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `mix-07` — identificadores · frase mixta español + identificador inglés · grupo de distractores: `code-secret`

> dónde vive secretdetect y por qué no se llama secrets

Respuestas marcadas (3):

- `w-035` [escrita] **Pista:** Why the detector package is called secretdetect and not secrets
  **Contenido:** The harness guard protects paths named secrets as likely private material, so the package lives in internal/adapter/secretdetect. The port contract and the…
- `w-146` [escrita] **Pista:** Por qué el paquete se llama secretdetect y no secrets
  **Contenido:** D10: el guard del harness protege las rutas llamadas secrets como material privado probable, así que el detector vive en internal/adapter/secretdetect. El…
- `w-033` [escrita] **Pista:** Which secret classes the detector labels
  **Contenido:** internal/adapter/secretdetect recognizes api_key, password, token, private_key and connection strings with credentials. detector.go compiles the rules;…

Distractores del mismo tema (NO son respuesta): `w-144`, `w-145`, `w-147`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `mix-08` — identificadores · frase mixta español + identificador inglés · grupo de distractores: `search-runtime`

> qué hace include_proposals cuando todavía no existe ninguna propuesta

Respuestas marcadas (1):

- `w-071` [escrita] **Pista:** include_proposals se acepta aunque no haya propuestas en E2
  **Contenido:** D-E2-4: include_proposals se acepta desde E2 (T74) aunque no existan propuestas; no cambia el resultado y se comprueba que no rompe nada. Cuando lleguen las…

Distractores del mismo tema (NO son respuesta): `w-069`, `w-070`, `w-072`, `w-073`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `mix-09` — identificadores · frase mixta español + identificador inglés · grupo de distractores: `project-locations`

> qué es el match_token que devuelve status cuando hay possible_match

Respuestas marcadas (2):

- `w-185` [escrita] **Pista:** Qué es el match_token que devuelve status con possible_match
  **Contenido:** El match_token es el identificador efímero con el que confirm_project_link confirma el candidato propuesto; no se guarda en la memoria ni en projects. Si la…
- `w-151` [escrita] **Pista:** Qué devuelve status con path
  **Contenido:** status con path devuelve project_id y el estado linked, new o possible_match, con el candidato y el match_token cuando hay possible_match. Con curate devuelve…

Distractores del mismo tema (NO son respuesta): `w-020`, `w-021`, `w-022`, `w-023`, `w-024`, `w-025`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `mix-10` — identificadores · frase mixta español + identificador inglés · grupo de distractores: `topic-key`

> por qué topic_key no se guarda en deletion_marks

Respuestas marcadas (2):

- `w-076` [escrita] **Pista:** topic_key no se guarda en deletion_marks
  **Contenido:** El registro de borrado omite topic_key porque puede describir el contenido borrado. Un topic_key que normaliza a vacío se ignora en searchText pero…
- `d-s-049` [derivada] **Pista:** Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `deletion_marks`
  **Contenido:** `deletion_marks` — `memory_id`, `memory_type`, `scope`, `project_id`, `origin_project_id`, `created_at`, `created_by_actor_kind`, `created_by_person_id`,…

Distractores del mismo tema (NO son respuesta): `w-074`, `w-075`, `w-077`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `mix-11` — identificadores · frase mixta español + identificador inglés · grupo de distractores: `cases`

> qué devuelve curate true en status además de los casos

Respuestas marcadas (2):

- `w-093` [escrita] **Pista:** Qué señales devuelve status con curate true
  **Contenido:** status con curate:true devuelve en signals las memorias aisladas, las memorias con entities o evidence vacías y los topic_key compartidos por varias memorias…
- `w-200` [escrita] **Pista:** Un topic_key compartido por varias memorias vigentes es una señal, no un caso
  **Contenido:** status con curate:true lo lista en signals junto con las memorias aisladas y las de entidades o evidencia vacías. No abre caso mecánico porque la…

Distractores del mismo tema (NO son respuesta): `w-090`, `w-091`, `w-092`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `mix-12` — identificadores · frase mixta español + identificador inglés · grupo de distractores: `code-delete`

> qué borra DeleteMemory de idempotency_keys y qué conserva

Respuestas marcadas (2):

- `w-209` [escrita] **Pista:** Idempotency keys of other operations are deleted with the memory
  **Contenido:** delete removes idempotency_keys rows of other operations that reference the memory, and the index rows; the key of delete itself is kept in minimal form so a…
- `w-152` [escrita] **Pista:** Qué hace DeleteMemory en una sola transacción
  **Contenido:** DeleteMemory elimina la memoria, sus versiones, evidencias, relaciones, estado de código, confirmaciones que la referencian, filas del índice de texto, claves…

Distractores del mismo tema (NO son respuesta): `w-153`, `w-154`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `mix-13` — identificadores · frase mixta español + identificador inglés · grupo de distractores: `yzma-runtime`

> por qué con yzma el segundo texto fallaba hasta limpiar la caché KV

Respuestas marcadas (1):

- `w-108` [escrita] **Pista:** Second batch rejected unless the KV cache is cleared
  **Contenido:** With llama.cpp through yzma, encoding a second text failed until the KV cache was cleared between texts. The harness glue clears the cache before each input…

Distractores del mismo tema (NO son respuesta): `w-107`, `w-109`, `w-110`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `mix-14` — identificadores · frase mixta español + identificador inglés · grupo de distractores: `rrf`

> qué constante usa rrf_k en la fusión por rango recíproco

Respuestas marcadas (3):

- `w-115` [escrita] **Pista:** How reciprocal rank fusion combines two ranked lists
  **Contenido:** RRF sums 1/(60 + rank) for each route with a 1-based rank and orders by the sum, ties broken by id. In the round-1 harness the routes were the FTS5 baseline…
- `w-116` [escrita] **Pista:** Alternativa descartada: fusionar por puntuación normalizada
  **Contenido:** Se propuso normalizar los cosenos y combinar puntuaciones con bm25 en una media ponderada. Se descartó porque bm25 no tiene rango acotado ni comparable entre…
- `w-117` [escrita] **Pista:** La fusión RRF con la línea base de conjunción no ayudaba a las paráfrasis
  **Contenido:** En la ronda 1 la línea base FTS5 devolvía cero filas en paráfrasis, así que RRF con ella solo dejaba pasar el ranking del modelo. Con una línea base OR justa…

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `mix-15` — identificadores · frase mixta español + identificador inglés · grupo de distractores: `code-cases`

> qué valores acepta resolve en resolution y quién puede usarlo

Respuestas marcadas (2):

- `w-156` [escrita] **Pista:** What resolve accepts and which resolution values exist
  **Contenido:** resolve takes case_id, resolution, resolution_reason and idempotency_key, plus expected_version when the case is an approval. resolution is one of approved,…
- `w-091` [escrita] **Pista:** How a contradiction case is opened and who may resolve it
  **Contenido:** link with relation_type contradicts and a required reason opens a contradiction case between two memories; the case is visible in search, get and pending. An…

Distractores del mismo tema (NO son respuesta): `w-155`, `w-157`

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `na-01` — sin respuesta · sin respuesta · grupo de distractores: `-`

> cómo se configura la replicación de PostgreSQL en Kubernetes

Sin respuesta: ninguna memoria del corpus responde a esta consulta.

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `na-02` — sin respuesta · sin respuesta · grupo de distractores: `-`

> how to configure PostgreSQL replication on Kubernetes

Sin respuesta: ninguna memoria del corpus responde a esta consulta.

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `na-03` — sin respuesta · sin respuesta · grupo de distractores: `-`

> cuál es la política de vacaciones del equipo de ventas

Sin respuesta: ninguna memoria del corpus responde a esta consulta.

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `na-04` — sin respuesta · sin respuesta · grupo de distractores: `-`

> receta de arepas con queso para el desayuno del domingo

Sin respuesta: ninguna memoria del corpus responde a esta consulta.

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `na-05` — sin respuesta · sin respuesta · grupo de distractores: `-`

> best noise-cancelling headphones for open plan offices

Sin respuesta: ninguna memoria del corpus responde a esta consulta.

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `na-06` — sin respuesta · sin respuesta · grupo de distractores: `-`

> cómo renovar el pasaporte en la comisaría del barrio

Sin respuesta: ninguna memoria del corpus responde a esta consulta.

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `na-07` — sin respuesta · sin respuesta · grupo de distractores: `-`

> how to set up a Tailscale exit node on a Raspberry Pi

Sin respuesta: ninguna memoria del corpus responde a esta consulta.

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `na-08` — sin respuesta · sin respuesta · grupo de distractores: `-`

> qué planta trepadora aguanta mejor el sol de la tarde en un balcón

Sin respuesta: ninguna memoria del corpus responde a esta consulta.

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `na-09` — sin respuesta · sin respuesta · grupo de distractores: `-`

> which programming language is fastest for plotting financial time series

Sin respuesta: ninguna memoria del corpus responde a esta consulta.

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque test (solo informe)

#### `na-10` — sin respuesta · sin respuesta · grupo de distractores: `-`

> horario de apertura de la biblioteca municipal en agosto

Sin respuesta: ninguna memoria del corpus responde a esta consulta.

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

#### `na-11` — sin respuesta · sin respuesta · grupo de distractores: `-`

> how much RAM does the latest iPhone need for video editing

Sin respuesta: ninguna memoria del corpus responde a esta consulta.

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

### Bloque dev (ajuste)

#### `na-12` — sin respuesta · sin respuesta · grupo de distractores: `-`

> cómo se declara una donación de sangre en la comunidad autónoma

Sin respuesta: ninguna memoria del corpus responde a esta consulta.

Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua

---

## Grupos de distractores duros

Estos grupos reúnen memorias del mismo tema con respuestas distintas o
casi iguales. Sirven para que encontrar la correcta no sea trivial: una
consulta del grupo debe distinguir la memoria que responde de sus vecinas.

| grupo | memorias | de qué trata |
|---|---|---|
| `agent-obs` | 20 | Al probar la migración con una base real tardó más de lo esperado |
| `as-of` | 6 | Por qué search rechaza as_of en E2 |
| `authority` | 5 | De qué depende la autoridad de una versión de memoria |
| `bug-cause` | 12 | Un save con relaciones no vacías devolvía invalid_input y el test esperaba otra… |
| `cases` | 4 | Diferencia entre caso de criterio y caso mecánico |
| `code-cases` | 3 | Qué devuelve pending y qué campos lleva cada caso |
| `code-delete` | 3 | Qué hace DeleteMemory en una sola transacción |
| `code-domain` | 5 | Qué hace EffectiveAuthority en el dominio |
| `code-dup` | 4 | Qué hace ExactDuplicate en el adaptador SQLite |
| `code-project` | 4 | Qué hace ProjectLocationByCommonDir |
| `code-save` | 5 | Qué hace SaveMemory y qué devuelve |
| `code-search` | 5 | Cómo funciona buildFTSExpression dentro de internal/adapter/sqlite/search.go |
| `code-secret` | 4 | Qué hace detector.go en internal/adapter/secretdetect |
| `conventions` | 7 | Idioma del código, de las pruebas y de los documentos |
| `delete` | 6 | Qué guarda el registro de borrado y qué no guarda nunca |
| `duplicate` | 4 | Qué condición tiene que darse para considerar duplicado exacto |
| `emb-round1` | 8 | Qué texto se vectoriza por memoria en la evaluación de modelos |
| `entities` | 4 | Qué conjunto de entidades conserva cada versión |
| `epistemic` | 4 | Qué se guarda cuando alguien declara verified_fact en E1 |
| `fts-expression` | 5 | Cómo se construye la expresión MATCH que se pasa a FTS5 |
| `fts-index-filter` | 4 | Qué texto entra en el índice FTS5 cuando hay secretos |
| `fts-tokenizer` | 5 | Tokenizador elegido para el índice de texto |
| `git` | 4 | How the git adapter runs commands safely |
| `idempotency` | 4 | Qué pasa si se repite save con la misma idempotency_key |
| `mixed-id` | 10 | Cuando save devuelve duplicate_of conviene mirar la versión vigente |
| `no-answer` | 4 | No single cosine cut-off separates unanswered queries in round 1 |
| `potion-runtime` | 5 | How go-potion stores a model file after the first load |
| `procedure` | 6 | Cómo revisar los casos pendientes desde la terminal |
| `project-locations` | 6 | Cómo se guarda la identidad de un proyecto en varias carpetas |
| `rrf` | 3 | How reciprocal rank fusion combines two ranked lists |
| `search-runtime` | 5 | Filtros que se aplican antes de ordenar y cuáles no se pueden saltar |
| `secret-filter` | 5 | Regla vigente cuando no está claro si un valor es un secreto |
| `secret-path` | 4 | Qué hacer si una ruta de proyecto contiene un secreto |
| `storage` | 5 | Driver de SQLite elegido y por qué |
| `terminal` | 4 | Qué comandos de terminal existen en la etapa 1 y quién puede usarlos |
| `topic-key` | 4 | Qué significa que dos memorias compartan topic_key |
| `wal-lock` | 5 | Por qué la búsqueda devuelve SQLITE_BUSY si hay otra escritura abierta |
| `work-obs` | 6 | La revisión independiente se reserva para las zonas delicadas |
| `yzma-runtime` | 4 | A newer llama.cpp build crashed llama_init_from_model with a segfault |

## Consultas del usuario

`data/queries-user.jsonl` está vacío a propósito: ahí van tus 10–15
consultas, escritas como se las harías a tu agente. El campo `expected` se
deja vacío hasta que tú marques qué memorias responden; el campo `split`
puede quedar vacío (se tratará como test). La descripción de cada campo
está en la cabecera del propio fichero.
