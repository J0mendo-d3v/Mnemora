# Harness de evaluación de embeddings

Módulo Go propio, separado del módulo de Mnemora (`go.mod` propio): no afecta a
`go build ./...` ni a las pruebas del repositorio. Lee el corpus de
`../data/` y escribe un JSON con las métricas y el coste medido.

## Corpus

- `../data/memories.jsonl`: 60 memorias (`id`, `lang`, `retrieval_cue`, `content`).
- `../data/queries.jsonl`: 49 consultas (`id`, `lang`, `kind`, `query`, `expected`).

Edita esos ficheros como texto plano. Las etiquetas son un borrador escrito por
una IA: el usuario las revisa.

## Descargar los modelos (solo desde huggingface.co y github.com)

Directorio base sugerido: `/tmp/mnemora-embeds-eval/` (fuera del repositorio).

```bash
BASE=/tmp/mnemora-embeds-eval
mkdir -p $BASE/downloads/potion-cache/MULTILINGUAL128M \
         $BASE/downloads/potion-cache/BLINKMULTILINGUAL64M \
         $BASE/downloads/qwen3-gguf

# go-potion: safetensors + tokenizer.json (mismo layout que su caché)
for f in model.safetensors tokenizer.json; do
  curl -sSL -o $BASE/downloads/potion-cache/MULTILINGUAL128M/$f \
    https://huggingface.co/minishlab/potion-multilingual-128M/resolve/main/$f
  curl -sSL -o $BASE/downloads/potion-cache/BLINKMULTILINGUAL64M/$f \
    https://huggingface.co/minishlab/blink-multilingual-64M/resolve/main/$f
done

# Qwen3-Embedding-0.6B Q8_0
curl -sSL -o $BASE/downloads/qwen3-gguf/Qwen3-Embedding-0.6B-Q8_0.gguf \
  https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/main/Qwen3-Embedding-0.6B-Q8_0.gguf
```

Hashes SHA-256 publicados (LFS) y comprobados con `sha256sum`:

| Fichero | SHA-256 |
|---|---|
| `potion-multilingual-128M/model.safetensors` | `14b5eb39cb4ce5666da8ad1f3dc6be4346e9b2d601c073302fa0a31bf7943397` |
| `potion-multilingual-128M/tokenizer.json` | `19f1909063da3cfe3bd83a782381f040dccea475f4816de11116444a73e1b6a1` |
| `blink-multilingual-64M/model.safetensors` | `e5709f744dde2ccdff6799e608308765cb55f7ca9287f33f38bfe2d4a965b3d0` |
| `blink-multilingual-64M/tokenizer.json` | `ef35c27d219591f17dede1e0c14f4c5b9ccf5240faad4b1bb24bcbf51470b97d` |
| `Qwen3-Embedding-0.6B-Q8_0.gguf` | `06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439` |

## Librerías de llama.cpp para Qwen3

`yzma v1.36.0` declara las firmas ffi de un build concreto de llama.cpp. Este
harness usa su instalador, que verifica cada asset contra el manifiesto de
digests del release:

```bash
cd odd/research/embeddings-eval/harness
go run ./cmd/fetchlibs -dest $BASE/downloads/llama-libs-yzma-pin
```

Usar un build más nuevo (por ejemplo `b13833`) provoca un SIGSEGV dentro de
`llama_init_from_model`: `llama_context_params` cambió de layout.

## Ejecutar

```bash
cd odd/research/embeddings-eval/harness
go build -o $BASE/harness .

# go-potion (la caché se pasa como GO_POTION_HOME)
$BASE/harness -data ../data -model potion-multilingual-128M -kind MULTILINGUAL128M \
  -model-dir $BASE/downloads/potion-cache -out $BASE/result-potion128m.json -dump $BASE/dump-potion128m.json
$BASE/harness -data ../data -model blink-multilingual-64M -kind BLINKMULTILINGUAL64M \
  -model-dir $BASE/downloads/potion-cache -out $BASE/result-blink64m.json -dump $BASE/dump-blink64m.json

# Qwen3 (pooling last, instrucción de consulta del model card)
$BASE/harness -data ../data -model qwen3-embedding-0.6b-q8_0 -kind qwen3-0.6b \
  -gguf $BASE/downloads/qwen3-gguf/Qwen3-Embedding-0.6B-Q8_0.gguf \
  -lib $BASE/downloads/llama-libs-yzma-pin -pooling last \
  -out $BASE/result-qwen3.json -dump $BASE/dump-qwen3.json
```

## Qué mide

- `fts5`: línea base con `modernc.org/sqlite`, tabla FTS5 `unicode61
  remove_diacritics 2`, consulta en conjunción de tokens entrecomillados y
  `ORDER BY bm25(...)`, igual que `internal/adapter/sqlite/search.go`.
- `model_alone`: cosine entre la consulta y `retrieval_cue + " \n " + primeros
  300 caracteres de content`.
- `fused_rrf`: fusión por rango recíproco (`k = 60`) de `fts5` y `model_alone`.
- `cost`: tamaño en disco, tiempo de carga, RSS pico, p50/p95 por memoria y una
  extrapolación a 10 000 memorias etiquetada como extrapolada.
- `no_answer_separation`: puntuación más alta de las consultas sin respuesta y
  la del mejor resultado de las respondidas, para ver si un umbral separa.

## Pruebas de go-potion

```bash
git clone --depth 1 https://github.com/trengrj/go-potion $BASE/downloads/go-potion
cd $BASE/downloads/go-potion
GO_POTION_HOME=$BASE/downloads/potion-cache go test ./...
```

Resultado observado: `ok github.com/trengrj/go-potion 64.667s` (exit 0). El
propio test compara los 11 ficheros de `validation/samples/` con la salida de
go-potion.
