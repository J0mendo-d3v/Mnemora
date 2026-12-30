# Corpus y líneas base léxicas de la ronda 2

Fase de preparación de la ronda 2 de la evaluación de embeddings de Mnemora.
**No se descarga ningún modelo**: solo se leen metadatos de la API y de las
tarjetas de Hugging Face (los JSON quedan en `data/hf/`), y se miden las
líneas base léxicas, los competidores léxicos con morfología de la Adenda 1 y
un banco de escaneo de vectores sintético, que no necesitan modelo. La Adenda 1
(2026-12-30) añade una única dependencia Go de red, el stemmer Snowball
`github.com/kljensen/snowball v0.10.0` (MIT), fijada en `go.mod` y `go.sum`.

El plan pre-registrado de la ronda 2 (modelos, criterios, regla de «nada
relevante», perfilado de Potion/Blink y metadatos de candidatos) está en
`../embeddings-eval-2.md`. El informe de la ronda 1 está en
`../embeddings-eval.md`.

## Contenido

| Ruta | Qué es |
|---|---|
| `data/memories.jsonl` | 1 135 memorias (`id`, `retrieval_cue`, `content`, `language`, `memory_type`, `provenance`) |
| `data/queries.jsonl` | 95 consultas (`id`, `lang`, `kind`, `split`, `group`, `query`, `expected`) |
| `data/queries-user.jsonl` | plantilla vacía para las 10–15 consultas del usuario |
| `data/review.md` | hoja de revisión en español de todas las consultas |
| `data/hard-groups.json` | los 39 grupos de distractores duros (id → grupo) |
| `data/memories-derived.jsonl` | salida intermedia de `tools/derive.py` |
| `data/baseline-report.json` | resultado de las tres líneas base léxicas |
| `data/baseline-dump.json` | top-5 de cada consulta en cada línea base |
| `data/lexical-report.json` | resultado de las tres líneas base más los competidores léxicos de la Adenda 1 (A, B, C y la variante extra de trigram) |
| `data/lexical-dump.json` | top-5 de cada consulta en cada una de esas rutas |
| `data/scanbench.json` | banco de escaneo de vectores sin modelo |
| `data/hf/` | respuestas de la API y tarjetas de Hugging Face leídas para el anexo |
| `tools/` | generadores reproducibles del corpus, las consultas y la revisión |
| `harness/` | módulo Go propio con las líneas base y `cmd/scanbench` |

## Reproducir

Todo desde `odd/research/embeddings-eval-2/` (Python 3 y Go 1.27):

```bash
python3 tools/derive.py        # memorias derivadas de docs/, odd/tasks/ e internal/
python3 tools/build_corpus.py  # memories.jsonl (1135) y hard-groups.json
python3 tools/queries.py       # queries.jsonl (95), comprueba ids esperados
python3 tools/review.py        # review.md

cd harness
gofmt -l .                     # vacío
go vet ./...                   # vacío
go test ./...                  # tests del stemmer y de la fusión RRF
go run . -data ../data -out ../data/lexical-report.json -dump ../data/lexical-dump.json
```

La última orden es la **única** que hace falta para reproducir todas las cifras
de la sección 3 y de la Adenda 1 (las tres líneas base se reejecutan en la
misma corrida y dan exactamente las cifras de la sección 3). El
`data/baseline-report.json` y `data/baseline-dump.json` de la fase 1 quedan
como estaban; la Adenda 1 de `../embeddings-eval-2.md` es la que manda para los
competidores nuevos. La dependencia nueva es
`github.com/kljensen/snowball v0.10.0` (MIT), fijada en `go.mod` y `go.sum`;
el tokenizador `trigram` lo trae el SQLite 3.54.1 de
`modernc.org/sqlite v1.64.0`.

`derive.py` lee `docs/especificacion-nucleo.md`, `odd/tasks/*.md` e
`internal/**/*.go` del repositorio y es determinista: la misma entrada produce
el mismo `memories-derived.jsonl` y los mismos ids.

## Qué mide el harness léxico

- `fts5_conjunction`: la consulta de producto de Mnemora (tokens
  entrecomillados unidos por espacio, `unicode61 remove_diacritics 2`,
  `ORDER BY bm25`), igual que `internal/adapter/sqlite/search.go`.
- `fts5_or_bm25`: los mismos tokens unidos por `OR`, ordenados por `bm25`. Es
  la línea base justa a batir.
- `go_bm25_full_content`: Okapi BM25 en Go puro sobre el contenido completo,
  comprobación de la anterior.

Y, desde la Adenda 1 (2026-12-30), los competidores léxicos con morfología, con
las reglas de idioma fijadas antes de medir en la Adenda 1:

- `fts5_stem_bm25` (A): FTS5 con `unicode61 remove_diacritics 2 tokenchars '_'`
  sobre el texto stemizado (Snowball de español e inglés, dependencia
  `github.com/kljensen/snowball v0.10.0`, MIT); la memoria usa el stemmer de su
  `language` y las memorias `mixed` y todas las consultas usan los dos; los
  identificadores y tokens de código no se stemizan.
- `fts5_trigram_bm25` (B): FTS5 con el tokenizador `trigram remove_diacritics 1`
  sobre el texto original, sin stemmer. Variante extra:
  `fts5_trigram_plain_bm25` (`trigram` sin plegar tildes).
- `lexical_hybrid_stem` y `lexical_hybrid_trigram` (C): RRF (`k = 60`) de
  `fts5_or_bm25` con `fts5_stem_bm25` y con `fts5_trigram_bm25`,
  respectivamente. La pareja designada como «híbrido léxico» se elige en dev
  (ganó `lexical_hybrid_trigram`, pero `lexical_hybrid_stem` es el mejor en
  test; se informan las dos).

Métricas por grupo y por split (`dev` / `test`): recall@5, recall@10 y MRR@10,
más lo que devuelve cada ruta en las 12 consultas sin respuesta. La tabla de
resultados está en la sección 3 y en la Adenda 1 de `../embeddings-eval-2.md`.

El harness escribe solo el `-out` y el `-dump` que se le pasan; sus bases
SQLite de trabajo viven en el directorio temporal del sistema y se borran solas.
