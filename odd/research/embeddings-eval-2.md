# Evaluación de embeddings para Mnemora — ronda 2 (plan pre-registrado)

Estado: **plan escrito y sellado antes de ejecutar ningún modelo**. Todo lo que
sigue se redacta y se fecha **antes** de medir ningún modelo de la ronda 2; si
una consulta del usuario o una corrección de etiquetas obliga a cambiar algo,
se anota en la sección 11 como cambio posterior con su motivo y la fecha.

Fecha de cierre de este plan: 2026-12-30.
Máquina de las mediciones: Intel Core i5-4200M @ 2.50 GHz, 4 CPU lógicas (2
núcleos), 11 GB de RAM, CPU solo, sin GPU. Todos los tiempos de este informe
son de esa máquina y son un caso pesimista.

Preparado en la fase 1 de la ronda 2 (corpus, consultas, líneas base léxicas,
metadatos de candidatos, banco de escaneo sin modelo). Esa fase **no descarga
ningún modelo ni ninguna librería**: solo lee metadatos de la API y de las
tarjetas de Hugging Face.

---

## 1. Qué se corrige respecto a la ronda 1

La ronda 1 (`odd/research/embeddings-eval.md`) midió 60 memorias y 29 consultas
y dejó cuatro límites escritos:

1. La línea base FTS5 de Mnemora es una conjunción de todos los tokens
   entrecomillados; en paráfrasis devuelve cero filas y su recall@5 fue 0.00,
   así que el criterio (a) probaba cualquier cosa. La ronda 2 mide contra una
   línea base **justa** (FTS5 con OR entre tokens ordenado por bm25, y un BM25
   en Go como comprobación).
2. El corpus de 60 memorias es pequeño: una selección aleatoria de 5 acierta el
   8%. La ronda 2 amplía a 1 135 memorias y añade grupos de distractores duros.
3. Las etiquetas eran un borrador de una IA. La ronda 2 trae `data/review.md`
   para que el usuario las revise antes de dar por buenas las cifras.
4. La diferencia de velocidad entre Potion y Blink (≈100×) no estaba
   explicada. La sección 7 fija cómo se perfila.

Y de la ronda 1 se arrastran dos cosas que siguen valiendo: **ningún umbral
simple de coseno separa las consultas sin respuesta** (sección 6) y **el
tamaño del modelo cuenta** (≤ 500 MB; si se supera, se justifica, no se
descarta).

---

## 2. Corpus y consultas de la ronda 2

Todo bajo `odd/research/embeddings-eval-2/`. La ronda 1 no se toca.

- `data/memories.jsonl`: **1 135 memorias** con `id`, `retrieval_cue`,
  `content`, `language`, `memory_type` y `provenance`.
  - **924 derivadas** (`provenance: "derived"`), construidas mecánicamente y de
    forma reproducible con `tools/derive.py` a partir del propio repositorio:
    35 decisiones (D1…D13, D-E2-…, D-E3-…) de `odd/tasks/*.md`, 187 bloques
    de documentación Go de declaraciones exportadas de `internal/`, 174 reglas
    de prueba T01…T151 y 154 filas de las demás tablas de contrato de
    `docs/especificacion-nucleo.md` (modelo de datos, operaciones, autoridad,
    casos, identidad de proyecto y glosario), más 374 pruebas Go de
    `internal/**/*_test.go`.
  - **211 escritas a mano** (`provenance: "written"`), con forma de memoria
    realista de agente (decisiones, observaciones, procedimientos, causas de
    fallo) en español, inglés y español mezclado con identificadores ingleses
    tomados de este repositorio. 39 grupos de distractores duros: memorias del
    mismo tema con respuestas distintas (incluidas **alternativas descartadas**
    y decisiones antiguas revocadas) y casi duplicados.
  - Idiomas: 431 español, 677 inglés, 27 mezcladas. Ningún dato privado.
- `data/queries.jsonl`: **95 consultas** con `id`, `lang`, `kind`, `split`,
  `group`, `query` y `expected` (la lista de **todos** los ids que responden).
  - 45 paráfrasis (25 español, 20 inglés) que comparten pocas palabras con el
    objetivo; 16 de identificadores (9 exactas, 7 con otro formato o
    separación); 7 descripciones en lenguaje natural de código; 15 frases
    mixtas español + identificador inglés; 12 sin respuesta (`expected: []`).
  - Mitades: **dev = 29** (8 español, 7 inglés, 10 identificadores/mixtas, 4
    sin respuesta) y **test = 66** (17 español, 13 inglés, 28
    identificadores/mixtas, 8 sin respuesta). Todo umbral se ajusta en `dev` y
    se informa en `test`.
- `data/queries-user.jsonl`: plantilla vacía para las 10–15 consultas del
  usuario, con la descripción de campos en la cabecera. No se cuenta en las
  cifras hasta que el usuario las escriba y marque sus respuestas.
- `data/review.md`: hoja de revisión en español (texto de cada consulta, grupo
  y pista + primera línea de cada respuesta marcada, con casillas ok / mal /
  ambigua) para revisar en unos 30 minutos.

**Consistencia comprobada** por el harness al arrancar (`checkConsistency`):
ningún id de memoria duplicado, ningún id esperado inexistente, ninguna
consulta sin respuesta con ids esperados y toda consulta con `split` válido.

---

## 3. Las líneas base léxicas justas (ya medidas en la fase 1)

Corridas por el harness de `odd/research/embeddings-eval-2/harness` sobre las
1 135 memorias. El texto indexado es el mismo que verá un modelo:
`retrieval_cue + " \n " + primeros 300 caracteres de content` (para el BM25 en
Go se indexa además el contenido completo, por si la cola de 300 caracteres
importa; se etiqueta aparte).

1. `fts5_conjunction`: la consulta de producto de Mnemora (tokens
   entrecomillados unidos por espacio, `unicode61 remove_diacritics 2`,
   `ORDER BY bm25`), igual que `internal/adapter/sqlite/search.go`.
2. `fts5_or_bm25`: **la línea base justa**: los mismos tokens entrecomillados
   unidos por `OR`, ordenados por el mismo `bm25`.
3. `go_bm25_full_content`: Okapi BM25 en Go puro sobre el contenido completo,
   como comprobación de (2) sin depender del `bm25` de SQLite ni de FTS5.

Resultados (recall@5 / recall@10 / MRR@10), en `data/baseline-report.json`:

### Conjunto de test (66 consultas; 58 con respuesta)

| Línea base | Español (17) | Inglés (13) | Identificadores (16) | Mixtas (12) | Global (58) | Paráfrasis (30) |
|---|---|---|---|---|---|---|
| `fts5_conjunction` | 0.000 / 0.000 / 0.000 | 0.000 / 0.000 / 0.000 | 0.562 / 0.562 / 0.385 | 0.000 / 0.000 / 0.000 | 0.155 / 0.155 / 0.106 | 0.000 / 0.000 / 0.000 |
| `fts5_or_bm25` | 0.353 / 0.471 / 0.223 | 0.769 / 0.769 / 0.669 | 0.938 / 0.938 / 0.667 | 1.000 / 1.000 / 0.917 | **0.741 / 0.776 / 0.589** | **0.533 / 0.600 / 0.416** |
| `go_bm25_full_content` | 0.353 / 0.353 / 0.201 | 0.769 / 0.846 / 0.679 | 0.938 / 0.938 / 0.661 | 1.000 / 1.000 / 0.875 | 0.741 / 0.759 / 0.575 | 0.533 / 0.567 / 0.408 |

### Conjunto de dev (29 consultas; 25 con respuesta)

| Línea base | Español (8) | Inglés (7) | Identificadores (7) | Mixtas (3) | Global (25) | Paráfrasis (15) |
|---|---|---|---|---|---|---|
| `fts5_conjunction` | 0.000 / 0.000 / 0.000 | 0.000 / 0.000 / 0.000 | 0.429 / 0.429 / 0.357 | 0.000 / 0.000 / 0.000 | 0.120 / 0.120 / 0.100 | 0.000 / 0.000 / 0.000 |
| `fts5_or_bm25` | 0.750 / 0.750 / 0.667 | 0.571 / 0.571 / 0.476 | 0.714 / 0.714 / 0.571 | 1.000 / 1.000 / 1.000 | 0.720 / 0.720 / 0.627 | 0.667 / 0.667 / 0.578 |
| `go_bm25_full_content` | 0.750 / 0.875 / 0.682 | 0.571 / 0.571 / 0.476 | 0.714 / 0.714 / 0.571 | 1.000 / 1.000 / 1.000 | 0.720 / 0.760 / 0.632 | 0.667 / 0.733 / 0.586 |

**Lectura para leer antes de las cifras de modelos:**

- La línea base que un modelo tiene que batir es **`fts5_or_bm25`**, no la
  conjunción: en test da **recall@5 global 0.741** y **recall@5 de paráfrasis
  0.533** (0.600 con recall@10), y en identificadores 0.938. La conjunción de
  Mnemora da 0.155 global y 0.000 en paráfrasis: sirve para ver el techo
  léxico actual, no como barra.
- El techo léxico en **español** es bajo (0.353 recall@5 en test, 0.471 con
  recall@10): las paráfrasis españolas comparten casi ninguna palabra con la
  memoria. Ahí es donde un modelo de embeddings tiene que aportar.
- Las cifras de **dev** son más altas que las de **test** (0.720 frente a
  0.741 global son parecidas, pero español 0.750 frente a 0.353): dev se usó
  para curar los grupos y las etiquetas, así que el ajuste de umbrales se hace
  en dev y el resultado se juzga en test.
- Las tres consultas sin respuesta que devolvieron 0 filas en FTS5 en la ronda
  1 ya no son el caso: con OR **cualquier** consulta sin respuesta devuelve
  hasta 100 filas léxicas. En `data/baseline-report.json` están las filas
  `no_answer` con lo que devuelve cada línea base en dev y en test.
- El BM25 en Go y el OR-bm25 de FTS5 coinciden en recall@5 (0.741 global) y
  difieren en 0.02 de MRR@10 por el peso distinto de bm25 y por indexar el
  contenido completo; sirve como comprobación de que la línea base OR no es un
  accidente de SQLite.

---

## 4. Modelos candidatos y texto vectorizado

### 4.1 Texto exacto que se vectoriza

Lo mismo que en la ronda 1, acordado con el usuario:

- **Memoria**: `retrieval_cue` + `" \n "` + los **primeros 300 caracteres
  (runas)** de `content`.
- **Consulta**: el texto `query` tal cual, entero.
- Los modelos con formato de consulta (Qwen3-Embedding, multilingual-e5-small)
  reciben su instrucción o prefijo documentado: Qwen3, `Instruct: Given a web
  search query, retrieve relevant passages that answer the query\nQuery: `
  delante de la consulta y nada delante de los documentos; e5, `query: ` y
  `passage: ` delante de consulta y documento respectivamente. Los modelos
  estáticos (blink, potion, bekko) no llevan prefijo.
- Normalización: coseno con vectores L2-normalizados (los modelos estáticos de
  model2vec ya salen normalizados; si un modelo no lo hace, se normaliza en el
  harness antes de comparar).
- Pooling: el del modelo; para Qwen3 se fija `last` como en la ronda 1.

`hash` de texto vectorizado: `sha256` de los bytes UTF-8 del texto exacto
(vectorizado), guardado por memoria junto al vector (sección 9).

### 4.2 Modelos de la ronda 2

Todos se descargan y se miden en la fase 2 (ninguno se ha descargado en la
fase 1). El orden es el de preferencia si empatan en criterios.

| Modelo | Repositorio HF | Servido por | Por qué está |
|---|---|---|---|
| **blink-multilingual-64M** | `minishlab/blink-multilingual-64M` | go-potion v0.2.1 (sin cgo) | Único que cumple los cuatro criterios de la ronda 1; 256 dimensiones, 268 MB. Es el candidato a recomendación. |
| **blink-code-16M** | `minishlab/blink-code-16M` | no: no está en go-potion | 64 MB, 256 dimensiones, entrenado para código; comprobaría si el grupo de identificadores mejora, pero exigiría añadirlo a go-potion o cargarlo a mano. Se mide el coste de cargarlo si el usuario lo aprueba. |
| **bekko-static-embedding-v1** | `hotchpotch/bekko-static-embedding-v1` | no: go-potion no lo conoce | 409.6 MB (F16), 1024 dimensiones con truncado Matryoshka a 512/256/128/64/32; mejor retrieval publicado entre estáticos multilingües. |
| **multilingual-e5-small** | `intfloat/multilingual-e5-small` | no: es un transformer, no un model2vec | 471 MB, 384 dimensiones, 94 idiomas; referencia de un transformer pequeño con ONNX disponible. |
| **potion-multilingual-128M** | `minishlab/potion-multilingual-128M` | go-potion v0.2.1 | Se repite como control de la ronda 1 y por la duda de velocidad. 531 MB, excede el límite. |
| **shimmer-multilingual** | `minishlab/shimmer-multilingual` | no: es un modelo disperso, no denso | 26 MB, 3 M parámetros, 117 idiomas. No produce vectores densos: se mide solo si el usuario lo pide, y con su API dispersa; fuera del criterio de "embedding denso". |

Qwen3-Embedding-0.6B **no** se repite: en la ronda 1 incumplió tiempo (p95
1425 ms, 20× el límite) y tamaño (639 MB + 60 MB de librerías nativas), y su
única ventaja (MRR de identificadores) no compensa. Se mide solo si el usuario
lo pide.

### 4.3 Dimensiones y dtype (impacto en coste y en el banco de escaneo)

| Modelo | Dimensión | dtype del tensor | Bytes por vector | Fichero del modelo | VERIFICADO en |
|---|---|---|---|---|---|
| blink-multilingual-64M | 256 | F32 | 1 024 B | 256 000 088 B (244 MiB) + tokenizer 11 647 800 B | cabecera de `model.safetensors` y API (ronda 2) |
| blink-code-16M | 256 | F32 | 1 024 B | 64 000 088 B (61 MiB) + tokenizer 1 565 224 B | cabecera y API (ronda 2) |
| potion-multilingual-128M | 256 | F32 | 1 024 B | 512 000 000 B + tokenizer 18,6 MB → 531 MB | cabecera y API (ronda 1) |
| bekko-static-embedding-v1 | 1024 (truncable a 512/256/128/64/32 según la tarjeta) | F16 | 2 048 B (F16) / 1 024 B si se guarda en F32 a 256 dims tras truncar | 409 600 096 B + tokenizer 5 104 874 B | cabecera y tarjeta (ronda 2) |
| multilingual-e5-small | 384 | F32 | 1 536 B | 470 641 600 B + tokenizer 17 082 730 B | cabecera y tarjeta (ronda 2) |
| Qwen3-Embedding-0.6B | 1024 (truncable de 32 a 1024 según la tarjeta) | BF16 (F32 en config) | 4 096 B | 1 191 586 416 B F32; GGUF Q8_0 639 150 592 B | API y tarjeta (ronda 1 y 2) |
| shimmer-multilingual | disperso, 250 000 tokens | sparse F32/I32 + índice CSR de 3 020 282 valores | no es un vector denso | 26 162 584 B + tokenizer 7 417 392 B | cabecera y tarjeta (ronda 2) |

Un vector de 256 dimensiones en F32 ocupa 1 KiB y en int8 256 B; 10 000
memorias con blink son 10 MB en F32 o 2.4 MB en int8 (sección 8).

---

## 5. Criterios de éxito (pre-registrados)

Un modelo solo pasa si cumple los cuatro. Las cifras se calculan **en el
conjunto de test**; `dev` solo se usa para elegir el umbral (sección 6) y el
peso de la fusión si lo hay.

- **(a) Paráfrasis.** La fusión por rango recíproco (RRF, `k = 60`) del modelo
  con la línea base `fts5_or_bm25` debe superar el recall@5 de paráfrasis de
  la **mejor** línea base léxica (según la tabla de test de la sección 3) en al
  menos **0.15 absoluto**. Con la barra medida (`fts5_or_bm25` = 0.533 en test),
  hace falta **≥ 0.683** de recall@5 en las 30 paráfrasis de test. Se informa
  también del modelo solo.
- **(b) Identificadores.** La misma fusión RRF no puede perder más de **0.05**
  de recall@5 en las 16 consultas de identificadores de test frente a la mejor
  línea base léxica (0.938 hoy, luego **≥ 0.888**), ni perder más de **0.05**
  de recall@5 en las 12 consultas mixtas de test (1.000 hoy, luego ≥ 0.950).
  Se informa del modelo solo por separado.
- **(c) Tiempo de incrustación.** p95 por memoria **≤ 200 ms** en esta CPU,
  medido como en la ronda 1 (200+ memorias indexadas, muestra por memoria), y
  la mediana y el p95 por consulta (para que una búsqueda no tarde más que un
  índice).
- **(d) Tamaño.** Ficheros del modelo (pesos + tokenizador + cualquier
  librería nativa que necesite) **≤ 500 MB**, o una justificación explícita
  escrita antes de decidir no descartarlo. Blink multilingual cumple (268 MB);
  potion (531 MB) y bekko (410 MB, cumple) se comparan con la regla.

Además, sin ser criterio: recall@5, recall@10 y MRR@10 por grupo y split,
global y por paráfrasis; y el comportamiento con las 12 consultas sin
respuesta (sección 6).

El coste de un escaneo completo se mide sin modelo (sección 8) para separar el
coste del modelo del coste de comparar vectores.

---

## 6. Regla para responder «nada relevante» (sin corte de coseno)

La ronda 1 mostró que **ningún umbral simple de coseno separa** las consultas
sin respuesta de las respondidas: en los tres modelos la consulta sin respuesta
mejor puntuada quedaba por encima de la peor consulta respondida (tabla de la
ronda 1: potion 0.389, blink 0.293, qwen3 0.363). Un corte de similitud no
sirve, y no se va a usar uno.

La regla pre-registrada, ajustada en **dev** y juzgada en **test**, es una
**regla de acuerdo entre vías** (se rechaza una respuesta solo cuando ninguna
vía la sostiene con evidencia léxica y el modelo no aporta separación clara):

1. La fusión RRF devuelve su top-5 con puntuación RRF por vía.
2. Se considera que **hay respuesta** si y solo si se cumple alguna de estas
   condiciones, con el umbral `τ` ajustado en dev:
   - **(i) acuerdo léxico**: al menos una memoria del top-5 de la fusión
     contiene **todos** los tokens significativos que la línea base encontró en
     su top-3 (intersección no vacía con el mejor resultado léxico), o
   - **(ii) margen semántico**: el margen relativo entre el 1.º y el 5.º
     coseno del modelo, `(s1 - s5) / s1`, supera `τ` **y** el 1.º está también
     en el top-10 de la vía léxica, o
   - **(iii) consulta de identificador**: la consulta tiene forma de
     identificador (un solo token con mayúsculas internas, guion bajo o punto,
     o tokens de código) y el bm25 la coloca en el top-3.
3. Si no se cumple ninguna, la respuesta es **«nada relevante»** y se devuelve
   la lista vacía (o se marca el resultado como `no_match`).

`τ` se elige en dev como el valor que **maximiza el F1** entre (a) responder
las 25 consultas con respuesta de dev y (b) no responder las 4 consultas sin
respuesta de dev, con la restricción de que no se puede responder ninguna
consulta sin respuesta de dev (precisión 1.0 sobre dev). Si ningún `τ` cumple
la restricción, se usa `τ = 1.0`, es decir, la regla se queda solo con (i) y
(iii), y se informa que (ii) no aporta.

Métrica con la que se juzga en test: **tasa de falsos positivos en las 8
consultas sin respuesta de test** (debe ser 0) y **tasa de verdes perdidos en
las 58 consultas con respuesta de test** (no debe superar 0.05, es decir, como
mucho 3 consultas respondidas fuera). Sin las dos condiciones a la vez, la
regla no se adopta y se recomienda que el cliente juzgue los candidatos, como
ya hace con las contradicciones.

---

## 7. Plan para explicar la diferencia Potion frente a Blink

La ronda 1 midió p50 6.9 ms para potion-multilingual-128M y 0.07 ms para
blink-multilingual-64M (≈100×) sin explicarlo. Antes de usar cualquier cifra de
tiempo de un modelo estático se perfila por separado, con el mismo corpus de
1 135 memorias y una sola aplicación de harness con instrumentación:

1. **Tokenizador**: tiempo solo de `Tokenize` de cada modelo (`go-potion`
   expone `Tokenize`), sin pooling. Se mide con el texto de 300 memorias y se
   compara Unigram (potion) frente a WordPiece + tokens añadidos (blink).
2. **Carga de tabla**: tiempo de `New` (lectura/mapeo del safetensors y del
   `tokenizer.json`) y bytes mapeados; se añade una llamada al `alignSafetensors`
   para ver si la primera carga reescribe el fichero de 256 MB.
3. **Coste por llamada**: `Encode` completo menos `Tokenize` (el pooling es el
   resto). Se repite con la tabla "caliente" (después de N llamadas) para
   separar el coste de las páginas del modelo del coste de la aritmética.
4. Se divide el tiempo de cada uno de los tres por su número de tokens y por su
   dimensión, y se publican los tres números en ms y en µs por token, para que
   la comparación sea justa en tamaño de tabla y de vocabulario.

Hipótesis a comprobar, no conclusiones: (H1) el tokenizador Unigram de potion
recorre el texto con Viterbi y es la mayor parte de los 6.9 ms; (H2) la tabla
de potion es 2.9 veces más grande (500 353 filas frente a 250 000) y la caché
de la CPU influye; (H3) la diferencia está en el harness (medida del tiempo,
calentamiento, una sola llamada) y no en la librería. Lo que salga decide si
blink sigue siendo el recomendado por velocidad o si potion sería viable si se
justifica su tamaño.

---

## 8. Escaneo de vectores sin modelo (banco en Go puro)

Ejecutado **ahora** en esta máquina, sin descargar nada, con
`go run ./cmd/scanbench`, sobre vectores aleatorios normalizados en `[-1, 1]`
(semilla 20261230), 200 consultas por fila, coseno por fuerza bruta con
selección del top-5, y carga de los vectores desde una columna BLOB de SQLite
con `modernc.org/sqlite`. Números medidos (no extrapolados), p50 y p95 por
consulta, memoria del vector set y tiempo de carga completo:

| Vectores | Dim | dtype | Memoria | p50 por consulta | p95 por consulta | Carga SQLite (BLOB) |
|---|---|---|---|---|---|---|
| 1 000 | 256 | f32 | 1.0 MB | 0.33 ms | 0.57 ms | 2.4 ms |
| 1 000 | 256 | int8 | 0.2 MB | 0.38 ms | 0.70 ms | 1.0 ms |
| 1 000 | 384 | f32 | 1.5 MB | 0.52 ms | 0.79 ms | 2.7 ms |
| 1 000 | 384 | int8 | 0.4 MB | 0.54 ms | 0.76 ms | 0.8 ms |
| 1 000 | 768 | f32 | 2.9 MB | 1.00 ms | 1.30 ms | 7.3 ms |
| 1 000 | 768 | int8 | 0.7 MB | 1.08 ms | 1.42 ms | 1.7 ms |
| 1 000 | 1024 | f32 | 3.9 MB | 1.40 ms | 2.39 ms | 10.9 ms |
| 1 000 | 1024 | int8 | 1.0 MB | 1.52 ms | 2.49 ms | 3.0 ms |
| 10 000 | 256 | f32 | 9.8 MB | 4.18 ms | 6.39 ms | 27.4 ms |
| 10 000 | 256 | int8 | 2.4 MB | 4.59 ms | 7.11 ms | 10.6 ms |
| 10 000 | 384 | f32 | 14.6 MB | 5.66 ms | 7.53 ms | 33.4 ms |
| 10 000 | 384 | int8 | 3.7 MB | 6.10 ms | 9.17 ms | 16.7 ms |
| 10 000 | 768 | f32 | 29.3 MB | 11.31 ms | 14.41 ms | 67.4 ms |
| 10 000 | 768 | int8 | 7.3 MB | 14.65 ms | 20.44 ms | 22.9 ms |
| 10 000 | 1024 | f32 | 39.1 MB | 16.13 ms | 26.29 ms | 84.5 ms |
| 10 000 | 1024 | int8 | 9.8 MB | 15.48 ms | 18.94 ms | 32.3 ms |
| 100 000 | 256 | f32 | 97.7 MB | 37.54 ms | 45.53 ms | 207.6 ms |
| 100 000 | 256 | int8 | 24.4 MB | 40.81 ms | 50.46 ms | 119.6 ms |
| 100 000 | 384 | f32 | 146.5 MB | 56.77 ms | 62.94 ms | 296.9 ms |
| 100 000 | 384 | int8 | 36.6 MB | 62.48 ms | 94.36 ms | 153.6 ms |
| 100 000 | 768 | f32 | 293.0 MB | 127.83 ms | 217.64 ms | 632.7 ms |
| 100 000 | 768 | int8 | 73.2 MB | 135.15 ms | 190.79 ms | 184.8 ms |
| 100 000 | 1024 | f32 | 390.6 MB | 169.43 ms | 278.47 ms | 753.6 ms |
| 100 000 | 1024 | int8 | 97.7 MB | 159.75 ms | 207.61 ms | 193.0 ms |

Lectura (máquina i5-4200M de 2013, un solo hilo, Go puro sin SIMD):

- **Con el tamaño de Mnemora (10 000 memorias), un escaneo completo es de
  milisegundos**: 4.2 ms p50 a 256 dims (el caso de blink) y 16 ms a 1024
  dims (bekko). A 100 000 memorias, 256 dims son 38 ms p50 y 1024 dims 169 ms
  p50 (278 ms p95): incluso a esa escala es usable sin índice aproximado.
- int8 **no** ahorra tiempo en Go puro sin SIMD: convierte cada byte a float y
  cuesta lo mismo o algo más que float32 (el ahorro es de memoria: 4× menos).
  Solo interesaría si se añadiera una ruta SIMD o para caber en caché.
- La carga desde SQLite de un BLOB es lineal: 10 000 × 256 dims en F32 tarda
  27 ms (10 MB) y 100 000 × 256 dims 208 ms (98 MB). Un vector set de 100 000
  de 1024 dims en F32 ocupa 390 MB y tarda 754 ms en cargarse de SQLite.
- La memoria indicada es la del propio vector set, no la del proceso (pico RSS
  del proceso de benchmark ~20 MB aparte).

Consecuencia para la ronda 2: un vector set denso de blink (256 dims) a 10 000
memorias son 10 MB en F32 (2.4 MB en int8) y **no** hace falta un índice
aproximado (HNSW, IVF) para Mnemora; brute-force en Go puro basta hasta cientos
de miles de memorias. Esto no añade complejidad al proyecto, que era requisito
del usuario.

---

## 9. Qué se guarda con cada vector para que un cambio de modelo sea seguro

Una tabla `memory_vectors` (o el nombre que decida el diseño de la etapa de
embeddings) guarda por memoria, o por versión de memoria:

- `memory_id`, `version_number` (o `hash` del texto, ver abajo);
- `model_id` (p. ej. `minishlab/blink-multilingual-64M`) y `model_version`
  (la revisión `sha` del repositorio en Hugging Face o el SHA-256 del fichero
  de pesos descargado, para que unaactualización del mismo nombre no reutilice
  el índice viejo);
- `dimension` (256, 384, 768, 1024…), `dtype` (`f32`, `f16`, `int8` si se
  almacena cuantizado);
- `pooling` (p. ej. `mean` para model2vec, `last` para Qwen3) y
  `normalization` (`l2` al guardar, coseno al comparar);
- `recipe` (versión corta del texto vectorizado, p. ej.
  `cue+newline+content[:300]`, para distinguir recetas futuras);
- `text_hash`: `sha256` del texto exacto vectorizado (la receta aplicada a la
  memoria). Permite detectar un texto cambiado sin recalcular el vector y
  reconstruir el índice sin volver a tokenizar: si el `memory_id` cambia de
  receta o de versión, su hash cambia y se re-embebe;
- `model_hash`: `sha256` de los ficheros de modelo+tokenizador usados.

Al arrancar o al buscar, si el `model_id`/`model_version`/`dimension`/`recipe`
de la configuración no coinciden con lo guardado, el índice de vectores **se
reconstruye**: se borran los vectores de esa memoria con la versión vieja y se
re-embeben las memorias vigentes (no se comparan vectores de dimensiones o
modelos distintos). Lo mismo si `text_hash` no coincide. El índice FTS5 no se
toca: es independiente de los vectores. Con 10 000 memorias y blink (0.07 ms p50
en la ronda 1) un re-embebido completo son menos de 10 segundos; con potion
(6.9 ms p50) son ≈70 s; con Qwen3 (1 080 ms p50) son ≈3 h, otro motivo para no
recomendarlo. El coste real por memoria se remide en la fase 2 (sección 7).

---

## 10. Qué cambia un aprobado y qué cambia un suspenso

La recomendación de partida, a confirmar con la fase 2, es
**blink-multilingual-64M con go-potion en híbrido con FTS5** (fusionados por
RRF con `fts5_or_bm25`).

- **Si blink-multilingual-64M (o el modelo que se elija) aprueba los cuatro
  criterios y la regla de «nada relevante» se cumple en test:**
  - Se recomienda ese modelo, descargado al instalar Mnemora desde
    huggingface.co (requisito del usuario), con `go-potion` y sin cgo.
  - El índice de texto se queda con FTS5; la búsqueda híbrida = RRF de FTS5
    con OR y el modelo. La consulta de Mnemora cambia de conjunción a OR
    también en la búsqueda de texto sola, si el usuario lo aprueba (la línea
    base muestra que OR-bm25 es mucho mejor que la conjunción: 0.741 frente a
    0.155 global en test); el criterio de fidelidad de identificadores dice
    que OR no pierde frente a la conjunción en identificadores (0.938 frente a
    0.562).
  - Se guarda la tabla de vectores con los metadatos de la sección 9.
  - La regla de «nada relevante» (sección 6) se incorpora al resultado de
    `search` como `no_match` / lista vacía, si pasa sus dos condiciones en
    test.
- **Si el criterio (a) suspende** (la fusión no supera la línea base léxica en
  paráfrasis por el margen): no se añade modelo en esta etapa; se recomienda
  mejorar primero FTS5 (OR, separación de identificadores, sinónimos) y repetir
  la medición. Blink no entra "porque sí".
- **Si (b) suspende** (pierde identificadores o mixtas): la fusión se sube a un
  peso o se filtra por la vía léxica para identificadores (el bm25 manda cuando
  la consulta es un identificador), y si aun así no cumple, no se fusiona: se
  usa el modelo solo para paráfrasis y FTS5 para identificadores, a costa de
  más complejidad, que el usuario tendría que aprobar.
- **Si (c) suspende**: el modelo se descarta para indexar en línea; se podrían
  vectorizar en diferido, pero eso añade complejidad no pedida.
- **Si (d) suspende** (supera 500 MB): el usuario decide si justifica la
  excepción; si no, se descarta y se busca un modelo ≤ 500 MB (blink-code-16M
  es 64 MB pero es solo de código; bekko cumple con 410 MB pero exige un
  runtime distinto de go-potion).
- **Si la regla de «nada relevante» no cumple en test**: no se adopta una
  regla automática; `search` devuelve los candidatos y el cliente juzga, como
  ya hace con las contradicciones (la recomendación de la ronda 1).
- **Fuera de esta decisión**: si blink aprueba pero otro candidato no medido o
  un `multilingual-e5-small` con ONNX/yzma diera más calidad a un coste
  razonable, eso exige una ronda 3 y un plan nuevo; no se decide aquí.

---

## 11. Cambios posteriores al cierre de este plan

Ninguno en las secciones 1–10 ni en sus cifras. Cualquier cambio (corrección de
una etiqueta tras la revisión del usuario, una consulta nueva del usuario, un
modelo añadido) se anota aquí con fecha, qué cambia y por qué, para que se
pueda distinguir lo pre-registrado de lo decidido después de ver cifras.

- **2026-12-30 — Adenda 1: competidores léxicos con morfología (A, B y C).**
  A petición del usuario se añade un competidor léxico que trate plurales,
  conjugaciones y género en español, para comprobar si parte de la brecha
  española (0.353 de recall@5 en test frente a 0.769 en inglés) es morfológica
  y no semántica. Las secciones 3 y 5 no se tocan: sus cifras y sus umbrales
  siguen como se escribieron. Si el competidor nuevo supera a `fts5_or_bm25`,
  la barra del criterio (a) sube a esa nueva mejor línea base + 0.15. El
  diseño completo, fijado antes de ejecutar nada, está en la **Adenda 1** al
  final de este documento.

---

## Anexo A. Metadatos de candidatos (leído de la API y las tarjetas de Hugging Face el 2026-12-30; nada descargado)

Todas las cifras de esta tabla están **VERIFICADAS** contra la URL indicada
(API `https://huggingface.co/api/models/<repo>` o el `config.json` /
`README.md` / cabecera de `model.safetensors` del repositorio), salvo lo que
se marque **NO VERIFICADO**. Los hashes son el `sha256` del LFS tal como lo
publica la API.

| Modelo | Licencia | Ficheros y tamaños | Parámetros | Idiomas | Creación (API `createdAt`) | Gated | Hash publicado (LFS sha256) | ¿go-potion? |
|---|---|---|---|---|---|---|---|---|
| **blink-multilingual-64M** `minishlab/blink-multilingual-64M` | MIT (VERIFICADO: API `cardData.license`) | `model.safetensors` 256 000 088 B; `tokenizer.json` 11 647 800 B; total 268 MB (VERIFICADO: API `siblings[].size`) | 64 000 000 (F32, 250 000 × 256) (VERIFICADO: API `safetensors` y cabecera) | 117 (`multilingual` + 116 códigos) (VERIFICADO: API `cardData.language`) | 2026-11-17T05:06:24Z (VERIFICADO: API `createdAt`) | No (VERIFICADO: API `gated: false`) | `model.safetensors` `e5709f744dde2ccdff6799e608308765cb55f7ca9287f33f38bfe2d4a965b3d0`; `tokenizer.json` `ef35c27d219591f17dede1e0c14f4c5b9ccf5240faad4b1bb24bcbf51470b97d` (VERIFICADO: API `siblings[].lfs.sha256`) | **Sí** (`potion.BLINKMULTILINGUAL64M`; README y `potion.go` de go-potion v0.2.1, `modelRepos` y tokenizer WordPiece + added tokens; NO ejecutado en esta fase) |
| **blink-code-16M** `minishlab/blink-code-16M` | MIT (VERIFICADO) | `model.safetensors` 64 000 088 B; `tokenizer.json` 1 565 224 B; total 65 MB (VERIFICADO) | 16 000 000 (F32, 62 500 × 256) (VERIFICADO: API y cabecera) | 1: `code` (VERIFICADO: API `cardData.language`) | 2026-11-19T12:33:35Z (VERIFICADO) | No (VERIFICADO) | `model.safetensors` `0ed06d11fb406a1292d0d06841742dc67292879edc25154217e29e546c901248`; `tokenizer.json` sin LFS (blob `bafc9bd8b8707531ec392133b2c02a57d566c098`, VERIFICADO) | **No**: no está en `modelRepos` ni en `Models()` de go-potion v0.2.1 (VERIFICADO en `potion.go`). Cargarlo exigiría añadirlo a la librería o copiarlo con una ruta local (cambio fuera de este alcance) |
| **shimmer-multilingual** `minishlab/shimmer-multilingual` | MIT (VERIFICADO) | `model.safetensors` 26 162 584 B; `tokenizer.json` 7 417 392 B; total 34 MB (VERIFICADO) | 6 290 565 (I64 250 001, F32 3 020 282, I32 3 020 282) (VERIFICADO: API y cabecera) | 117 (VERIFICADO) | 2026-12-08T18:43:06Z (VERIFICADO) | No (VERIFICADO) | `model.safetensors` `3cc6696d071b452e0fed002bde562e1fc3b9adc6325466ea59ea078cf896845d`; `tokenizer.json` sin LFS (blob `97f9096e777a767826e349679a78332977877ff5`, VERIFICADO) | **No**: además de no estar en go-potion, **no es un modelo denso**: su cabecera trae `embeddings.indptr`/`indices`/`data` (CSR disperso) y la tarjeta dice que es un `SparseStaticModel` que sustituye a BM25 (VERIFICADO en tarjeta y cabecera). go-potion no lo puede cargar ni devolvería un vector denso |
| **bekko-static-embedding-v1** `hotchpotch/bekko-static-embedding-v1` | MIT (VERIFICADO; nota: el repo `minishlab/bekko-static-embedding-v1` no existe en la API: error de autenticación/404; el modelo es de `hotchpotch/bekko-static-embedding-v1`, búsqueda API `?search=bekko`) | `model.safetensors` 409 600 096 B; `tokenizer.json` 5 104 874 B; total 415 MB (VERIFICADO) | 204 800 000 (F16, 200 000 × 1024) (VERIFICADO: API y cabecera) | 41 (VERIFICADO: API `cardData.language`) | 2026-09-14T00:55:14Z (VERIFICADO) | No (VERIFICADO) | `model.safetensors` `586e165a868f306822174e8110020fa8759577cc62a537a702941747732858f8`; `tokenizer.json` sin LFS (blob `9a3f969059333544eee3a154dcb8947bc88ff13f`, VERIFICADO) | **No**: no está en go-potion. Además su tensor se llama `embedding.weight` y es **F16**; go-potion busca un tensor llamado `embeddings` y espera F32/F16 (VERIFICADO: `potion.go` `loadEmbeddings` y cabecera). Cargarlo exigiría código nuevo; la tarjeta dice que es sentence-transformers, no model2vec |
| **multilingual-e5-small** `intfloat/multilingual-e5-small` | MIT (VERIFICADO) | `model.safetensors` 470 641 600 B; `tokenizer.json` 17 082 730 B; total 487 MB; ONNX `onnx/model.onnx` 470 268 510 B, `onnx/model_qint8_avx512_vnni.onnx` 118 346 824 B, `onnx/model_O4.onnx` 235 052 531 B (VERIFICADO) | 117 654 272 (F32, 38 capas BERT, 384 dims) (VERIFICADO: API y `config.json`) | 94 (VERIFICADO: API `cardData.language`) | 2023-06-30T07:31:03Z (VERIFICADO) | No (VERIFICADO) | `model.safetensors` `1a55775f53449dac10a2bcbc312469fac40b96d53198c407081a831f81c98477`; `onnx/model.onnx` `ca456c06b3a9505ddfd9131408916dd79290368331e7d76bb621f1cba6bc8665`; `onnx/model_qint8_avx512_vnni.onnx` `dd476dd0c2514e9b9be83aeb3853fac0763e0bdf4a71645407587d77c48a2d88`; `tokenizer.json` `0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39` (VERIFICADO) | **No**: es un transformer BERT, no model2vec; go-potion no lo carga. ONNX disponible (4 variantes, VERIFICADO); un runtime Go puro para ONNX (p. ej. yzma/llama.cpp con GGUF, u ONNX Runtime con cgo) no está verificado en esta fase. **ONNX en Go puro: NO VERIFICADO** |
| Qwen3-Embedding-0.6B `Qwen/Qwen3-Embedding-0.6B` (y `Qwen3-Embedding-0.6B-GGUF`) | Apache-2.0 (VERIFICADO) | `model.safetensors` 1 191 586 416 B; GGUF Q8_0 639 150 592 B (VERIFICADO: API) | 595 776 512 (BF16) (VERIFICADO) | multilingüe (tarjeta de la ronda 1; API `language` vacío) | 2025-06-03T14:25:32Z (VERIFICADO) | No (VERIFICADO) | `model.safetensors` `0437e45c94563b09e13cb7a64478fc406947a93cb34a7e05870fc8dcd48e23fd`; GGUF `06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439` (VERIFICADO; el GGUF coincide con el de la ronda 1) | **No**: no es model2vec; se usó con yzma en la ronda 1 |
| google/embeddinggemma-300m (contexto; no candidato por licencia y gated) | Gemma (VERIFICADO) | `model.safetensors` 1 211 486 072 B (VERIFICADO: API) | 302 863 104 (F32) (VERIFICADO) | multilingüe (tarjeta; **NO VERIFICADO** por `gated: manual`) | 2025-07-17T19:53:55Z (VERIFICADO) | **Sí, manual** (VERIFICADO: API `gated: "manual"`) | `model.safetensors` `cbf5a78393b6a033e0b8a63a57549964f7ed5c6fbeb4ba0694214f36123f2fd2` (VERIFICADO: API) | No; dims 768 con truncado 512/256/128 según tarjeta citada por el usuario (VERIFICADO en la API? el `config.json` está restringido: **dims 768 NO VERIFICADO** en esta máquina) |
| BAAI/bge-m3 (contexto; no candidato) | MIT (VERIFICADO) | `pytorch_model.bin` 2 271 145 830 B; ONNX `onnx/model.onnx_data` 2 266 820 608 B (VERIFICADO) | **NO VERIFICADO** (la API no publica `safetensors`; `config.json` dice `hidden_size: 1024`, XLMRoberta) | multilingüe (tarjeta; `language` vacío en API) | 2024-01-27T17:07:29Z (VERIFICADO) | No (VERIFICADO) | `onnx/tokenizer.json` `21106b6d7dab2952c1d496fb21d5dc9db75c28ed361a05f5020bbba27810dd08` (VERIFICADO) | No; 1024 dims (VERIFICADO en `config.json`) |

Notas del anexo:

- **`minishlab/bekko-static-embedding-v1` no existe**: la API devuelve
  «Invalid username or password» para ese nombre; el modelo real es
  `hotchpotch/bekko-static-embedding-v1`. Se documenta la corrección para que
  no se busque un repo que no está.
- **`go-potion` v0.2.1** (commit `175317acbf4d70c69bd9b43d2e9719479c2bd5ce`)
  declara en `potion.go` los modelos `BASE2M, BASE4M, BASE8M, BASE32M,
  RETRIEVAL32M, SCIENCE32M, CODE16M, CODE16MV2, MULTILINGUAL128M, BLINK8M,
  BLINKMULTILINGUAL64M`; `New` solo acepta esa lista y descarga
  `model.safetensors` + `tokenizer.json` desde `modelRepos`. Para cargar
  blink-code-16M, shimmer, bekko o e5 con `go-potion` habría que modificar la
  librería (y shimmer además no es denso); eso es lo que se marca como «no».
- **Dimensiones**: verificadas en la cabecera de `model.safetensors` para
  blink-multilingual-64M (250 000 × 256 F32), blink-code-16M (62 500 × 256
  F32), potion-multilingual-128M (500 353 × 256 F32, ronda 1),
  bekko-static-embedding-v1 (200 000 × 1024 F16, tensor `embedding.weight`),
  multilingual-e5-small (250 037 × 384 F32, `embeddings.word_embeddings.weight`,
  más 12 capas BERT) y shimmer (CSR disperso, 250 000 tokens). Qwen3: 1024
  (`hidden_size` en `config.json`, truncable 32–1024 según tarjeta, **NO
  VERIFICADO** en la cabecera porque el fichero es 1.19 GB y no se descarga en
  esta fase). EmbeddingGemma: 768/512/256/128 citado por el usuario; el
  `config.json` está restringido, **NO VERIFICADO**. bge-m3: 1024 (`hidden_size`
  en `config.json`, VERIFICADO).

---

## Anexo B. Reproducción

Todo se reproduce sin red y sin modelos, desde `odd/research/embeddings-eval-2/`:

```bash
python3 tools/derive.py        # 924 memorias derivadas -> data/memories-derived.jsonl
python3 tools/build_corpus.py  # memories.jsonl (1135) + hard-groups.json
python3 tools/queries.py       # queries.jsonl (95; comprueba ids esperados)
python3 tools/review.py        # review.md (hoja de revisión en español)

cd harness
gofmt -l .                     # debe salir vacío
go vet ./...                   # debe salir vacío
go run . -data ../data -out ../data/baseline-report.json -dump ../data/baseline-dump.json
go run ./cmd/scanbench -out ../data/scanbench.json
```

El harness no escribe en el repositorio salvo el `-out` y el `-dump` que se le
pasan; sus bases SQLite de trabajo viven en el directorio temporal del sistema
y se borran al terminar.

---

## Adenda 1 (2026-12-30) — competidores léxicos con morfología

Escrita **antes de ejecutar** ningún competidor nuevo (el diseño, las reglas y
los nombres de variante de esta sección se fijan primero; los resultados se
añaden al final de la sección en el apartado «Resultados medidos»). No cambia
ninguna cifra ni ningún criterio de las secciones 1–10. Añade tres
competidores léxicos al harness de `odd/research/embeddings-eval-2/harness`,
sin modelo y sin red (solo el módulo Go del stemmer).

### A1. Reglas de idioma y de tokens (fijadas antes de medir)

Texto indexado por memoria: el mismo que en las líneas base (el harness guarda
`retrieval_cue` y `content` en dos columnas indexadas y ordena por
`bm25(memory_search)`); el competidor A guarda esas dos columnas ya
transformadas por la regla de abajo, y B las guarda tal cual.

**Tokenización** (igual en documento y en consulta): se corta por todo lo que no
sea letra, dígito, guion bajo o marca combinante (la misma regla que
`ftsTokens` del harness). Antes de stemizar se **pliegan las tildes** con la
misma tabla que `foldAccent` del harness, para que `búsqueda` y `busqueda`
produzcan el mismo stem: el índice base ya es insensible a tildes
(`remove_diacritics 2`) y el stemmer debe serlo también.

**Tokens que no se tocan (identificadores y código)**: un token se deja sin
stemizar (solo se pasa a minúsculas; FTS5 pliega tildes con
`remove_diacritics 2`) si cumple alguna de:

1. contiene `_` o algún dígito (`SQLITE_BUSY`, `buildFTSExpression`, `w_018`,
   `FTS5`, `T140`);
2. tiene una mayúscula después de la primera letra (`ExactDuplicate`,
   `SaveMemory`, `buildFTSExpression`);
3. es todo mayúsculas y mide 2 o más letras (`WAL`, `RRF`, `E1`).

El resto de tokens (palabras normales, también las capitalizadas al principio
de frase como `Bloqueo` o `The`) se stemizan.

**Idioma del stemmer**: `github.com/kljensen/snowball` v0.10.0 (MIT,
Snowball para español e inglés), con `stemStopWords=false` (las palabras vacías
de su lista se dejan tal cual; la regla es simétrica en documento y consulta).

- Memoria con `language: "es"` → stemmer español.
- Memoria con `language: "en"` → stemmer inglés.
- Memoria con `language: "mixed"` → **ambos** stemmers; si los dos stems
  coinciden se emite una sola vez, si no se emiten los dos.
- Consulta (cualquiera que sea su `lang`) → **ambos** stemmers; se emiten los
  dos stems de cada token (deduplicados) y todos los términos se unen con `OR`.

**Token que es identificador**: se emite tal cual (minúsculas) en documento y
en consulta. Una misma regla para los dos lados, sin excepciones por consulta.
El índice de A lleva además `tokenchars '_'` en el tokenizador para que el
guion bajo no parta el identificador en dos tokens (`SQLITE_BUSY` es un token,
no `sqlite` + `busy`); es la única diferencia de tokenizador frente al índice
de la línea base.

### A2. Competidores pre-registrados

Todos corren sobre las 1 135 memorias y las 95 consultas, en la misma corrida
que las tres líneas base de la sección 3 (que se reejecutan sin cambios para
que todas las cifras salgan de una sola orden).

- **A. `fts5_stem_bm25`**: FTS5 con `tokenize = 'unicode61 remove_diacritics 2
  tokenchars ''_'''` sobre el texto transformado por las reglas de A1, consulta
  `OR` de los términos entrecomillados y `ORDER BY bm25` (límite 100).
- **B. `fts5_trigram_bm25`**: FTS5 con `tokenize = 'trigram remove_diacritics 1'`
  sobre el texto original (sin stemmer), consulta con los mismos tokens y
  entrecomillado que `fts5_or_bm25` unidos por `OR`, `ORDER BY bm25` (límite
  100). Se elige `remove_diacritics 1` porque las líneas base son insensibles a
  tildes (`remove_diacritics 2`) y así el trigrama mide «sin stemmer» y no
  «con tildes». El tokenizador `trigram` existe en el SQLite 3.54.1 de
  `modernc.org/sqlite v1.64.0` (comprobado antes de esta adenda). Un trozo de
  consulta de menos de 3 caracteres no casa en trigram: forma parte de la
  variante y se informa. Variante extra pre-registrada:
  `fts5_trigram_plain_bm25` (tokenizador `trigram` sin `remove_diacritics`),
  para ver cuánto pesa la tilde.
- **C. Híbrido léxico**: fusión por rango recíproco (RRF, `k = 60`, rangos
  1-based sobre el top-100 de cada vía, empate por `memory_id` ascendente)
  entre `fts5_or_bm25` y el mejor de A y B. El mejor de A y B se decide **en
  dev** por recall@5 global (empate: recall@10 global en dev; si sigue el
  empate, orden alfabético del nombre). Variantes pre-registradas:
  `lexical_hybrid_stem` = RRF(`fts5_or_bm25`, `fts5_stem_bm25`) y
  `lexical_hybrid_trigram` = RRF(`fts5_or_bm25`, `fts5_trigram_bm25`); el
  competidor que se designa «híbrido léxico» es el de la pareja ganadora en
  dev. Se informan las dos.

### A3. Disciplina de medición

- Ninguna variante se elige con el split de test. Las variantes y la regla de
  desempate están fijadas arriba; el split de test se ejecuta una sola vez al
  final para todas.
- Se informa de todas las variantes ejecutadas, también de las que pierden:
  recall@5, recall@10 y MRR@10 por grupo (español, inglés, identificadores,
  mixtas, paráfrasis, global) en dev y en test, y qué devuelve cada una en las
  12 consultas sin respuesta.
- La barra para un modelo de la sección 5(a) pasa a ser el mayor recall@5 de
  paráfrasis en test entre todas las líneas base léxicas medidas (las tres de
  la sección 3 más A, B y C), más 0.15. Las demás condiciones no cambian.
- Ficheros de salida nuevos: `data/lexical-report.json` y
  `data/lexical-dump.json`; `data/baseline-report.json` y
  `data/baseline-dump.json` quedan como estaban.

### A4. Resultados medidos

Corrida única del 2026-12-30 con
`go run . -data ../data -out ../data/lexical-report.json -dump ../data/lexical-dump.json`
desde `odd/research/embeddings-eval-2/harness`, sobre las 1 135 memorias y las
95 consultas. Las tres líneas base de la sección 3 se reejecutaron en la misma
orden y dan **exactamente** las cifras de la sección 3 (comprobado fila a
fila). Salida completa en `data/lexical-report.json` y top-5 por consulta en
`data/lexical-dump.json`; `data/baseline-report.json` no se ha tocado.

Dependencia añadida: `github.com/kljensen/snowball v0.10.0` (MIT, fijada en
`go.mod` y `go.sum`); es un stemmer Snowball para español e inglés en Go puro.
El tokenizador `trigram` existe en el SQLite 3.54.1 de
`modernc.org/sqlite v1.64.0` (comprobado con una consulta previa a la corrida).

**Variantes ejecutadas (todas, también las que pierden).** Además de A, B y las
dos parejas de C se ejecutó la variante extra pre-registrada
`fts5_trigram_plain_bm25` (trigram sin plegar tildes). La pareja designada
como «híbrido léxico» según la regla de dev de A2 es
**`lexical_hybrid_trigram`** (B ganó dev: 0.760 de recall@5 global frente a
0.680 de A); se informan las dos parejas.

Resultados (recall@5 / recall@10 / MRR@10):

#### Conjunto de test (66 consultas; 58 con respuesta)

| Ruta | Español (17) | Inglés (13) | Identificadores (16) | Mixtas (12) | Global (58) | Paráfrasis (30) |
|---|---|---|---|---|---|---|
| `fts5_conjunction` | 0.000 / 0.000 / 0.000 | 0.000 / 0.000 / 0.000 | 0.562 / 0.562 / 0.385 | 0.000 / 0.000 / 0.000 | 0.155 / 0.155 / 0.106 | 0.000 / 0.000 / 0.000 |
| `fts5_or_bm25` | 0.353 / 0.471 / 0.223 | 0.769 / 0.769 / 0.669 | 0.938 / 0.938 / 0.667 | 1.000 / 1.000 / 0.917 | 0.741 / 0.776 / 0.589 | 0.533 / 0.600 / 0.416 |
| `go_bm25_full_content` | 0.353 / 0.353 / 0.201 | 0.769 / 0.846 / 0.679 | 0.938 / 0.938 / 0.661 | 1.000 / 1.000 / 0.875 | 0.741 / 0.759 / 0.575 | 0.533 / 0.567 / 0.408 |
| **A** `fts5_stem_bm25` | 0.412 / 0.529 / 0.286 | 0.769 / 0.846 / 0.782 | 0.812 / 0.875 / 0.715 | 0.917 / 1.000 / 0.864 | 0.707 / 0.793 / 0.635 | 0.567 / 0.667 / 0.501 |
| **B** `fts5_trigram_bm25` | 0.294 / 0.412 / 0.204 | 0.769 / 0.769 / 0.583 | 0.812 / 0.938 / 0.604 | 1.000 / 1.000 / 0.840 | 0.690 / 0.759 / 0.531 | 0.500 / 0.567 / 0.369 |
| B extra `fts5_trigram_plain_bm25` | 0.235 / 0.471 / 0.270 | 0.769 / 0.769 / 0.583 | 0.812 / 0.938 / 0.610 | 0.917 / 0.917 / 0.662 | 0.655 / 0.759 / 0.515 | 0.467 / 0.600 / 0.406 |
| **C** `lexical_hybrid_stem` | 0.412 / 0.471 / 0.235 | 0.846 / 0.846 / 0.708 | 0.938 / 0.938 / 0.695 | 1.000 / 1.000 / 0.903 | **0.776 / 0.793 / 0.606** | **0.600 / 0.633 / 0.440** |
| **C** `lexical_hybrid_trigram` (designada) | 0.353 / 0.529 / 0.224 | 0.769 / 0.769 / 0.673 | 0.938 / 0.938 / 0.760 | 1.000 / 1.000 / 0.861 | 0.741 / 0.793 / 0.604 | 0.533 / 0.633 / 0.419 |

#### Conjunto de dev (29 consultas; 25 con respuesta)

| Ruta | Español (8) | Inglés (7) | Identificadores (7) | Mixtas (3) | Global (25) | Paráfrasis (15) |
|---|---|---|---|---|---|---|
| `fts5_conjunction` | 0.000 / 0.000 / 0.000 | 0.000 / 0.000 / 0.000 | 0.429 / 0.429 / 0.357 | 0.000 / 0.000 / 0.000 | 0.120 / 0.120 / 0.100 | 0.000 / 0.000 / 0.000 |
| `fts5_or_bm25` | 0.750 / 0.750 / 0.667 | 0.571 / 0.571 / 0.476 | 0.714 / 0.714 / 0.571 | 1.000 / 1.000 / 1.000 | 0.720 / 0.720 / 0.627 | 0.667 / 0.667 / 0.578 |
| `go_bm25_full_content` | 0.750 / 0.875 / 0.682 | 0.571 / 0.571 / 0.476 | 0.714 / 0.714 / 0.571 | 1.000 / 1.000 / 1.000 | 0.720 / 0.760 / 0.632 | 0.667 / 0.733 / 0.586 |
| **A** `fts5_stem_bm25` | 0.625 / 0.750 / 0.297 | 0.571 / 0.571 / 0.386 | 0.714 / 0.714 / 0.571 | 1.000 / 1.000 / 0.833 | 0.680 / 0.720 / 0.463 | 0.600 / 0.667 / 0.338 |
| **B** `fts5_trigram_bm25` | 0.875 / 0.875 / 0.646 | 0.429 / 0.571 / 0.446 | 0.857 / 0.857 / 0.540 | 1.000 / 1.000 / 1.000 | 0.760 / 0.800 / 0.603 | 0.667 / 0.733 / 0.553 |
| B extra `fts5_trigram_plain_bm25` | 0.875 / 0.875 / 0.667 | 0.429 / 0.571 / 0.446 | 0.857 / 0.857 / 0.540 | 1.000 / 1.000 / 1.000 | 0.760 / 0.800 / 0.610 | 0.667 / 0.733 / 0.564 |
| **C** `lexical_hybrid_stem` | 0.750 / 0.750 / 0.604 | 0.571 / 0.571 / 0.500 | 0.714 / 0.714 / 0.571 | 1.000 / 1.000 / 1.000 | 0.720 / 0.720 / 0.613 | 0.667 / 0.667 / 0.556 |
| **C** `lexical_hybrid_trigram` | 0.750 / 0.750 / 0.625 | 0.571 / 0.571 / 0.476 | 0.714 / 0.714 / 0.548 | 1.000 / 1.000 / 1.000 | 0.720 / 0.720 / 0.607 | 0.667 / 0.667 / 0.556 |

#### Qué devuelve cada competidor en las 12 consultas sin respuesta

`returned` es cuántas memorias devuelve (límite 100) y `top` son las 5 primeras.
Ningún competidor devuelve la lista vacía en ninguna de las 12 consultas: la
regla de «nada relevante» de la sección 6 sigue haciendo falta.

| Consulta | A `fts5_stem_bm25` | B `fts5_trigram_bm25` | B extra `trigram_plain` | C `hybrid_stem` | C `hybrid_trigram` |
|---|---|---|---|---|---|
| `na-01` (dev) | 100: w-113, w-015, d-d18, w-105, d-d26 | 70: w-113, d-c-remotehint, w-015, d-t73, d-t79 | 24: w-113, d-c-remotehint, w-174, w-014, w-077 | 100: w-113, w-015, d-d18, w-105, d-d26 | 100: w-113, w-015, w-105, d-d18, d-d26 |
| `na-06` (dev) | 100: w-021, w-059, w-015, w-172, w-146 | 100: w-105, w-015, d-t38b, w-101, w-172 | 100: w-172, w-110, w-105, w-134, w-092 | 100: w-059, w-021, w-146, w-015, w-172 | 100: w-015, w-146, w-172, w-059, w-101 |
| `na-09` (dev) | 100: d-c-language, d-f-077, d-c-new, d-f-296, d-c-idgenerator-183 | 100: d-c-language, d-f-178, w-005, d-f-172, w-038 | 100: d-c-language, d-f-178, w-005, d-f-172, w-038 | 100: d-c-language, d-c-new, d-f-077, d-c-idgenerator-183, d-f-296 | 100: d-c-language, d-f-077, d-c-new, d-f-296, w-038 |
| `na-12` (dev) | 100: w-085, w-050, w-020, w-030, w-015 | 100: w-050, w-030, w-139, w-015, d-t79 | 100: w-139, w-050, w-030, w-174, w-186 | 100: w-050, w-030, w-015, w-085, w-174 | 100: w-050, w-030, w-015, w-105, w-174 |
| `na-02` (test) | 100: w-113, d-c-caseresolution, d-c-kind, w-102, w-060 | 22: w-113, d-f-301, d-c-caseresolution, d-f-281, d-f-341 | 22: w-113, d-f-301, d-c-caseresolution, d-f-281, d-f-341 | 100: w-113, d-c-caseresolution, d-c-kind, w-102, w-060 | 100: w-113, d-c-caseresolution, d-c-kind, w-060, w-173 |
| `na-03` (test) | 100: w-113, w-069, w-051, d-t54, d-t61b | 100: w-113, d-t106, d-s-084, d-s-127, w-016 | 100: w-113, w-069, d-t92, w-105, w-152 | 100: w-113, w-051, d-t54, d-t61b, d-s-125 | 100: w-113, w-051, d-t92, w-018, w-172 |
| `na-04` (test) | 100: w-010, w-059, w-099, d-s-005, w-095 | 100: w-099, w-117, w-095, w-176, w-010 | 100: w-099, w-095, w-176, w-010, w-148 | 100: w-010, w-059, w-099, d-s-005, w-095 | 100: w-099, w-010, w-095, w-110, w-059 |
| `na-05` (test) | 100: d-c-options, d-s-153, d-c-initialdecisionconfirmation, d-s-152, d-c-open | 100: d-f-088, d-s-153, d-f-084, d-s-152, d-s-149 | 100: d-f-088, d-s-153, d-f-084, d-s-152, d-s-149 | 100: d-s-153, d-s-152, d-c-options, d-s-149, d-s-151 | 100: d-s-153, d-s-152, d-s-149, d-s-151, d-s-154 |
| `na-07` (test) | 100: w-169, w-011, w-103, d-c-caseresolution, w-102 | 40: d-c-caseresolution, d-f-301, d-d12, d-f-287, d-f-080 | 40: d-c-caseresolution, d-f-301, d-d12, d-f-287, d-f-080 | 100: w-169, w-011, d-c-caseresolution, w-102, d-c-kind | 100: d-c-caseresolution, d-d12, w-169, d-c-kind, d-c-memoryentitylink |
| `na-08` (test) | 100: w-192, w-112, w-041, d-t111, w-134 | 100: w-134, w-112, w-002, w-054, d-t113 | 100: w-149, w-134, w-112, w-054, w-043 | 100: w-112, w-134, w-041, d-t129, d-t111 | 100: w-134, w-112, w-176, w-063, w-041 |
| `na-10` (test) | 100: d-s-042, d-s-014, d-s-016, d-s-013, d-t42 | 1: d-s-042 | 1: d-s-042 | 100: d-s-042, d-s-014, d-s-016, d-s-013, d-t42 | 100: d-s-042, d-s-014, d-s-016, d-s-013, d-t42 |
| `na-11` (test) | 100: d-c-lowerepistemicstatus, d-c-normalizename, w-171, d-c-admitabsent, d-c-repositoryinspector | 100: d-c-lowerepistemicstatus, d-c-normalizename, d-c-neutralize, d-f-301, w-173 | 100: d-c-lowerepistemicstatus, d-c-normalizename, d-c-neutralize, d-f-301, w-173 | 100: w-171, d-c-admitabsent, w-127, d-c-lowerepistemicstatus, w-173 | 100: w-171, w-173, d-c-lowerepistemicstatus, d-c-options, d-c-admitabsent |

#### Lectura

- **La sospecha se cumple solo en parte.** El stemmer (A) sube el español en
test de 0.353 a 0.412 de recall@5 (+0.059, una consulta de 17) y de 0.471 a
0.529 de recall@10, y el inglés de 0.669 a 0.782 de MRR@10 con el mismo
recall@5; la paráfrasis sube de 0.533 a 0.567 y su MRR@10 de 0.416 a 0.501.
Pero 0.412 sigue muy lejos de 0.769 en inglés, así que **la mayor parte de la
brecha española no es morfológica**: las paráfrasis españolas comparten casi
ningún lexema con la memoria, y el techo léxico en español es bajo aunque se
steme.
- **A pierde donde no debe**: identificadores 0.938 → 0.812 (−0.125) y mixtas
1.000 → 0.917. La regla de «identificadores sin stemizar» no basta: al plegar
tildes y stemizar el resto, los términos de la consulta de identificadores
compiten con más ruido y el bm25 cambia de orden. El híbrido por RRF recupera
identificadores (0.938) y mixtas (1.000), a costa de parte de la ganancia en
recall@5 de paráfrasis (0.600 → 0.533 en la pareja con trigram).
- **B (trigram) no sirve aquí**: en test cae a 0.294 de español (por debajo de
la línea base) y 0.500 de paráfrasis; gana dev (0.875 de español, 0.760
global) y pierde test (0.690 global). Con 8 consultas españolas en dev, dos
consultas de diferencia cambian el ganador; es exactamente el caso que la
regla de «decidir en dev» no puede salvar, y se informa el resultado aunque la
pareja designada por dev (`lexical_hybrid_trigram`) quede igual que la línea
base en recall@5 (0.741 global, 0.533 paráfrasis) y solo mejore recall@10 y
MRR@10. El trigram también depende de tokens de 3+ caracteres: en `na-10`
devuelve 1 fila y en `na-07` 40, y en `na-01` dev 70.
- **El mejor competidor léxico medido es `lexical_hybrid_stem`**
  (`fts5_or_bm25` + `fts5_stem_bm25` por RRF k=60): en test da 0.776 de
  recall@5 global (el mejor de todos), 0.600 de paráfrasis (el mejor), 0.846
  de inglés, 0.938 de identificadores y 1.000 de mixtas. Frente a
  `fts5_or_bm25`: +0.035 global, +0.067 de paráfrasis, +0.077 de inglés
  (0.769 → 0.846), +0.059 de español, +0.017 de MRR@10 global; en
  identificadores empata en recall@5 y sube MRR@10 (0.667 → 0.695). Aun así,
  **no se elige por mirar test**: la regla pre-registrada de A2 designa
  `lexical_hybrid_trigram` porque B ganó en dev.
- **La barra del criterio (a) sube.** Con la tabla de test, el mayor recall@5 de
  paráfrasis entre todas las líneas base léxicas es 0.600
  (`lexical_hybrid_stem`), así que un modelo debe llegar a **≥ 0.750** en las
  30 paráfrasis de test (antes 0.683 con 0.533). Las condiciones (b) de
  identificadores (≥ 0.888) y mixtas (≥ 0.950) no cambian: la mejor línea base
  léxica sigue en 0.938 y 1.000.
- Nada de esto cambia la decisión de la sección 10: el competidor léxico no
  sustituye al modelo para paráfrasis españolas; a lo sumo, si un modelo entra,
  el híbrido léxico que lo acompañe puede ser `lexical_hybrid_stem` en vez de
  `fts5_or_bm25` (decisión que se tomará en la fase 2 y que exigiría anotarla
  aquí). El stemmer `github.com/kljensen/snowball` v0.10.0 (MIT) es la única
  dependencia nueva.
