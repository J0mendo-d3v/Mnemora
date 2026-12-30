# Corpus y líneas base léxicas de la ronda 2

Fase de preparación de la ronda 2 de la evaluación de embeddings de Mnemora.
**No se descarga ningún modelo ni ninguna librería**: solo se leen metadatos de
la API y de las tarjetas de Hugging Face (los JSON quedan en `data/hf/`), y se
miden las líneas base léxicas y un banco de escaneo de vectores sintético, que
no necesitan modelo.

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
go run . -data ../data -out ../data/baseline-report.json -dump ../data/baseline-dump.json
go run ./cmd/scanbench -out ../data/scanbench.json
```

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

Métricas por grupo y por split (`dev` / `test`): recall@5, recall@10 y MRR@10,
más lo que devuelve cada línea base en las 12 consultas sin respuesta. La tabla
de resultados está en la sección 3 de `../embeddings-eval-2.md`.

El harness escribe solo el `-out` y el `-dump` que se le pasan; sus bases
SQLite de trabajo viven en el directorio temporal del sistema y se borran solas.
