# Evaluación de modelos de embeddings para Mnemora

Estado: **borrador de la investigación**. Los criterios de éxito se fijaron
antes de ejecutar ninguna consulta (sección 1) y no se modificaron después.
Todas las cifras son **provisionales** hasta que el usuario revise el conjunto
de memorias y consultas: las etiquetas son un borrador escrito por una IA
(`odd/research/embeddings-eval/data/`).

## 1. Criterios de éxito (fijados antes de medir)

Un modelo solo sirve para Mnemora si cumple los cuatro criterios siguientes:

- **(a)** En las consultas de paráfrasis, su recall@5 supera al de la línea
  base FTS5 en al menos 0.15 absoluto.
- **(b)** Combinado con FTS5 mediante fusión por rango recíproco (RRF), no
  pierde más de 0.05 de recall@5 en las consultas de identificadores frente a
  FTS5 solo.
- **(c)** Incrusta una memoria en 200 ms o menos en el p95, en la CPU de esta
  máquina.
- **(d)** El tamaño del fichero del modelo es de 500 MB o menos, o existe una
  justificación explícita cuando lo supera.

También se miden, sin ser criterio, cada modelo por separado y fusionado con
FTS5 (recall@5 y MRR@10 por grupo y global) y las tres consultas sin respuesta.

## 2. Corpus y consultas

- 60 memorias en `odd/research/embeddings-eval/data/memories.jsonl`: 20 en
  español, 20 en inglés y 20 con contenido que cita identificadores tomados de
  este repositorio (`ExactDuplicate`, `buildFTSExpression`, `SQLITE_BUSY`,
  `NormalizeTopicKey`, `memory_search`, `TestT33SaveExactDuplicateAnswersDuplicateOfAndWritesNoMemory`,
  etc.). Cada memoria tiene `retrieval_cue` y `content`.
- 29 consultas en `queries.jsonl`: 10 paráfrasis en español que comparten
  pocas palabras con el objetivo, 10 paráfrasis en inglés, 6 de identificadores
  (2 exactas, 2 con otro formato o separación del mismo nombre, 2 descripción
  en lenguaje natural de lo que hace el código) y 3 sin respuesta.
- **Autoría de las etiquetas: borrador de una IA**, pendiente de revisión del
  usuario. Toda cifra de este informe es provisional hasta esa revisión.

## 3. Procedimiento

- Texto vectorizado por memoria: `retrieval_cue + " \n " + primeros 300
  caracteres de content` (lo acordado con el usuario).
- Línea base: SQLite FTS5 con `modernc.org/sqlite`, `tokenize = 'unicode61
  remove_diacritics 2'`, consulta en conjunción de tokens entrecomillados y
  `ORDER BY bm25(...)`, el mismo método que `internal/adapter/sqlite/search.go`.
- Potion y Blink: `github.com/trengrj/go-potion v0.2.1`, sin cgo.
- Qwen3-Embedding-0.6B Q8_0: `github.com/hybridgroup/yzma v1.36.0` sobre las
  librerías de llama.cpp que yzma fija (release `v1.2.0`, build upstream
  `b13368`), pooling `last`, con la instrucción de consulta del model card
  (`Instruct: Given a web search query, retrieve relevant passages that answer
  the query\nQuery: <texto>`) y los documentos sin instrucción.
- Fusión RRF: `score = Σ 1/(60 + rango)`, rango 1-based de cada vía.
- Métricas: recall@5 (≥1 esperado dentro de los 5 primeros) y MRR@10, por grupo
  y global.
- Máquina: Intel Core i5-4200M @ 2.50 GHz, 4 CPU lógicas (2 núcleos), 11 GB de
  RAM, CPU solo, sin GPU.

### Estado de las pruebas y muestras de go-potion

- `go test ./...` en `go-potion` (commit `175317acbf4d70c69bd9b43d2e9719479c2bd5ce`,
  tag `v0.2.1`): **pasa**. Salida `ok github.com/trengrj/go-potion 64.667s`,
  exit 0. Incluye `TestLoadAndEncode` y `TestTokenization`, que comparan la
  salida con los 11 ficheros de `validation/samples/` (entre ellos
  `MULTILINGUAL128M.json` y `BLINKMULTILINGUAL64M.json`) generados con
  model2vec: los vectores de go-potion coinciden con la referencia.

## Límites que hay que leer antes de las cifras

- **El criterio (a) no discrimina.** La línea base FTS5 es la búsqueda actual
  de Mnemora, una conjunción de todos los tokens entrecomillados: cualquier
  paráfrasis en lenguaje natural con una palabra que no esté en la memoria
  devuelve cero resultados, y por eso su recall@5 es 0.00 en español y 0.00 en
  inglés. Cualquier modelo por encima de 0.15 aprueba (a) trivialmente. El
  informe no mide cuánto añade un modelo frente a una línea base léxica justa
  (por ejemplo FTS5 con OR entre tokens ordenado por bm25). Queda como medición
  pendiente.
- **El corpus tiene 60 memorias y recall@5 sale fácil.** Una selección
  aleatoria de 5 memorias ya contiene el objetivo el 8% de las veces (5/60). La
  calidad con 10 000 memorias no está medida, y las diferencias entre los tres
  modelos (0.885, 0.923, 0.885 global) caben dentro de una sola consulta de
  diferencia.
- **La diferencia de velocidad entre Potion y Blink no está explicada.**
  Potion da p50 6.9 ms y Blink p50 0.07 ms, un factor de ~100 para dos modelos
  estáticos de la misma familia. No se ha determinado si viene del tokenizador
  (Unigram frente a WordPiece), del tamaño de la tabla o del propio harness;
  hay que comprobarlo antes de fiarse de esa cifra.
- **La máquina es pesimista.** Intel Core i5-4200M de 2013 con 2 núcleos: los
  tiempos son un caso pesimista, no representativo de hardware actual.

## 4. Resultados

**Provisional hasta revisión del usuario.** Línea base FTS5: recall@5 = 0.00
en español, 0.00 en inglés, 0.50 en identificadores, 0.115 global (MRR@10
0.115). FTS5 falla las paráfrasis, como se esperaba, y acierta las consultas
con el nombre exacto o los tokens del identificador.

### Calidad (recall@5 / MRR@10)

| Modelo | Ruta | Español | Inglés | Identificadores | Global |
|---|---|---|---|---|---|
| potion-multilingual-128M | solo | 0.90 / 0.72 | 0.80 / 0.66 | 1.00 / 0.83 | 0.885 / 0.724 |
| potion-multilingual-128M | RRF con FTS5 | 0.90 / 0.72 | 0.80 / 0.66 | 1.00 / 0.92 | 0.885 / 0.743 |
| blink-multilingual-64M | solo | 0.90 / 0.78 | 0.90 / 0.77 | 1.00 / 0.72 | 0.923 / 0.760 |
| blink-multilingual-64M | RRF con FTS5 | 0.90 / 0.78 | 0.90 / 0.77 | 1.00 / 0.81 | 0.923 / 0.779 |
| Qwen3-Embedding-0.6B Q8_0 | solo | 1.00 / 0.78 | 0.70 / 0.62 | 1.00 / 1.00 | 0.885 / 0.772 |
| Qwen3-Embedding-0.6B Q8_0 | RRF con FTS5 | 1.00 / 0.78 | 0.70 / 0.62 | 1.00 / 1.00 | 0.885 / 0.772 |

Nota: Qwen3 acierta las 2 consultas de identificador exactas en la posición 1
(MRR 1.00) y falla 3 de las 10 paráfrasis inglesas; Potion falla 2 paráfrasis
inglesas y 1 española; Blink falla 1 española y 1 inglesa. Con 10 consultas por
grupo, un acierto o un fallo mueve el recall 0.10, así que las diferencias de
calidad entre modelos son del orden del ruido de este corpus.

### Coste (CPU solo)

| Modelo | Tamaño en disco | Carga | RSS pico | p50 por memoria | p95 por memoria | Indexar 10 000 (extrapolado) |
|---|---|---|---|---|---|---|
| potion-multilingual-128M | 531 MB (506 MiB) | 1.2 s | 181 MB | 6.9 ms | 9.3 ms | 69 s |
| blink-multilingual-64M | 268 MB (255 MiB) | 0.95 s | 140 MB | 0.07 ms | 0.15 ms | 0.6 s |
| Qwen3-Embedding-0.6B Q8_0 | 639 MB (610 MiB) | 0.47 s | 956 MB | 1080 ms | 1425 ms | 10 801 s (3 h) |

El tiempo de indexar 10 000 memorias es **extrapolado** (p50 × 10 000), no
medido. La carga de Qwen3 es baja porque el GGUF se mapea en memoria; el RSS
pico de 956 MB incluye el contexto y el peso activo.

### Consultas sin respuesta

Blink (268 MB) cumple el umbral de tamaño ≤ 500 MB; Potion (531 MB) y Qwen3
(639 MB) lo superan. Los tres devuelven una puntuación coseno alta a consultas
sin respuesta:

| Modelo | Top de noans01 | Top de noans02 | Top de noans03 | Mejor top respondido |
|---|---|---|---|---|
| potion-multilingual-128M | 0.389 (en01) | 0.303 (code04) | 0.290 (es16) | 0.364 |
| blink-multilingual-64M | 0.293 (es05) | 0.271 (en02) | 0.072 (en19) | 0.207 |
| Qwen3-Embedding-0.6B Q8_0 | 0.363 (code14) | 0.346 (en20) | 0.255 (code13) | 0.351 |

Ningún umbral de coseno simple separa las consultas sin respuesta de las
respondidas en ningún modelo: la puntuación más alta de una consulta sin
respuesta queda por encima de la peor puntuación de una consulta con respuesta.
FTS5 devolvió cero resultados en las tres, como le corresponde.

### Qué criterio cumple cada modelo

| Criterio | potion-multilingual-128M | blink-multilingual-64M | Qwen3-Embedding-0.6B Q8_0 |
|---|---|---|---|
| (a) recall@5 paráfrasis ≥ FTS5 + 0.15 | Cumple (0.85 vs 0.00) | Cumple (0.90 vs 0.00) | Cumple (0.85 vs 0.00) |
| (b) RRF no pierde > 0.05 en identificadores | Cumple (1.00 vs 0.50) | Cumple (1.00 vs 0.50) | Cumple (1.00 vs 0.50) |
| (c) p95 ≤ 200 ms por memoria | Cumple (9.3 ms) | Cumple (0.15 ms) | **No cumple** (1425 ms) |
| (d) ≤ 500 MB o justificación | **Supera: 531 MB** | Cumple (268 MB) | **Supera: 639 MB** |

Los tres cumplen (a) y (b); Blink cumple (c) y (d); Potion supera tamaño por
31 MB; Qwen3 no cumple (c) y supera tamaño.

## 5. Qué añade cada modelo al proyecto

Mnemora se distribuye como un único programa Go sin cgo y debe descargarse al
instalarse (requisito del usuario). Lo que pide cada ruta:

| Concepto | potion-multilingual-128M | blink-multilingual-64M | Qwen3-Embedding-0.6B Q8_0 |
|---|---|---|---|
| Ficheros del modelo | `model.safetensors` (512 MB) + `tokenizer.json` (18.6 MB) | `model.safetensors` (256 MB) + `tokenizer.json` (11.6 MB) | `Qwen3-Embedding-0.6B-Q8_0.gguf` (639 MB) |
| Librería Go | `github.com/trengrj/go-potion` (MIT, 1 mantenedor), sin cgo | igual | `github.com/hybridgroup/yzma` (Apache-2.0) + `purego`/`ffi`, sin cgo |
| Dependencias transitivas | `safetensors`, `rivo/uniseg`, `x/sys`, `x/text` | igual | ~81 líneas de requisitos en `go.mod` de yzma (muchas indirectas) |
| Librería nativa | ninguna | ninguna | 63 ficheros (60 MB) de librerías `.so` de llama.cpp (`libggml`, `libggml-base`, `libllama` y backends CPU), cargadas en ejecución con `purego` |
| Descarga al instalar | 531 MB desde huggingface.co | 268 MB desde huggingface.co | 639 MB + 60 MB de librerías (desde github.com) |
| Código de pegamento | ~30 líneas para `potion.New` + `Encode` (medido: 6 líneas en el harness) | igual | ~120 líneas para cargar yzma, fijar pooling, tokenizar, limpiar la caché KV entre textos, procesar y normalizar; más el instalador de librerías |
| Acoplamiento a plataforma | ninguno | ninguno | librerías nativas por SO/arquitectura (Linux/macOS/Windows, x64/arm64, variantes CPU/CUDA/Vulkan): más superficie de instalación y de versiones |

Hechos concretos observados:

- `go-potion` usó **6 líneas** en el harness (`potion.New` + `Encode`).
- `yzma` usó **120 líneas** en el harness, y exigió resolver dos problemas que
  go-potion no tiene: usar el build exacto de llama.cpp que yzma declara (un
  build más nuevo provocó un SIGSEGV en `llama_init_from_model` por un cambio
  de layout de `llama_context_params`) y limpiar la caché KV entre textos o
  llama.cpp rechaza el segundo batch.
- `go-potion` **reescribe el fichero `model.safetensors` en disco** al cargarlo
  (`alignSafetensors`), para alinear el tensor; el SHA-256 deja de coincidir
  con el publicado tras la primera carga. Es un efecto secundario de la
  librería a tener en cuenta si se verifica integridad.

## 6. Límites honestos

- **60 memorias es un corpus pequeño.** 10 consultas por grupo: un acierto
  mueve el recall 0.10. Las diferencias de calidad entre modelos no son
  concluyentes.
- **Las etiquetas son un borrador de una IA**, no revisadas por el usuario. Las
  consultas y las respuestas esperadas pueden estar sesgadas hacia lo que el
  modelo de lenguaje que las escribió cree relevante.
- **Una sola máquina y una sola ejecución**: Intel i5-4200M de 2013, 2 núcleos.
  Los tiempos de Qwen3 en particular serían otros en hardware más reciente.
- El coste de indexar 10 000 memorias es una extrapolación, no una medición.
- La instrucción de consulta de Qwen3 se aplicó tal como la publica el model
  card; no se ajustó al dominio de Mnemora.
- Blink y Potion se midieron con el pooling y el tokenizador que trae go-potion;
  Qwen3 con pooling `last`.
- El umbral de "sin respuesta" no se cumplió en ningún modelo, pero con 3
  consultas sin respuesta la conclusión sobre umbrales es débil.
- FTS5 se midió sin filtros de proyecto/vigencia (el corpus no los tiene) y con
  el mismo tokenizador de Mnemora; un FTS5 con separación de identificadores
  (pendiente en la especificación) puntuaría distinto en el grupo de código.

## 7. Hechos que debe decidir el usuario

- **Revisar el corpus y las consultas** (`data/memories.jsonl`,
  `data/queries.jsonl`): cambiar las etiquetas obliga a repetir la medición.
- **Blink-multilingual-64M** es el único que cumple los cuatro criterios tal
  como están escritos: 268 MB, 0.15 ms p95, 0.90/0.90/1.00 de recall y sin
  librerías nativas. La decisión no es automática: con este corpus, su ventaja
  de calidad sobre los otros dos no es significativa.
- **potion-multilingual-128M** supera el límite de tamaño por 31 MB (531 MB
  contando tokenizer). Si el usuario mantiene el límite, hay que justificar la
  excepción o descartarlo.
- **Qwen3-Embedding-0.6B** supera el tamaño (639 MB), no cumple el tiempo por
  memoria (1425 ms p95, 20 veces el límite) y añade ~60 MB de librerías
  nativas y ~120 líneas de pegamento. Su única ventaja observada es el MRR en
  identificadores (1.00 frente a 0.81–0.92) y 1.00 en español; no compensa los
  criterios que incumple con este corpus.
- **Umbral de "sin respuesta"**: ninguno de los tres modelos permite un umbral
  simple de coseno. Decidir si Mnemora necesita una puntuación de corte o si el
  cliente juzga los candidatos, como ya hace con las contradicciones.
- **La descarga al instalar**: Blink son 268 MB desde huggingface.co; decidir si
  se descarga en la instalación, en el primer uso o si es opcional.
- **Verificar el SHA-256 antes de la primera carga**: go-potion reescribe
  `model.safetensors` en disco al cargarlo (`alignSafetensors`), así que el
  SHA-256 publicado deja de coincidir con el fichero después; la verificación
  de integridad tiene que hacerse antes de la primera carga.
- **yzma exige el build exacto de llama.cpp que fija**: un build más nuevo
  provoca un SIGSEGV en `llama_init_from_model`; el instalador tiene que fijar
  la versión (y verificarla contra el manifiesto de digests).
- **Ningún umbral simple de coseno separa las consultas sin respuesta**:
  "nada relevante" tiene que salir de la lógica de ranking y fusión, no de un
  corte de puntuación.
