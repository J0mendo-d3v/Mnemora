package main

import (
	"context"
	"fmt"
	"math"
	"os"
	"strings"

	"github.com/hybridgroup/yzma/pkg/llama"
	potion "github.com/trengrj/go-potion"
)

// openEmbedder builds the embedder for a model kind. The two go-potion models
// are opened by kind; Qwen3-Embedding-0.6B is opened from the GGUF and the
// llama.cpp shared libraries.
func openEmbedder(ctx context.Context, kind, modelDir, gguf, libDir, pooling string) (Embedder, error) {
	switch kind {
	case "potion-multilingual-128M", "MULTILINGUAL128M":
		return openPotion(ctx, potion.MULTILINGUAL128M, modelDir)
	case "blink-multilingual-64M", "BLINKMULTILINGUAL64M":
		return openPotion(ctx, potion.BLINKMULTILINGUAL64M, modelDir)
	case "qwen3-0.6b", "Qwen3-Embedding-0.6B":
		return openQwen3(gguf, libDir, pooling)
	}
	return nil, fmt.Errorf("unknown model kind %q", kind)
}

// openPotion loads a go-potion model from the cache directory set through
// GO_POTION_HOME, so nothing is downloaded outside that directory.
func openPotion(ctx context.Context, kind potion.Model, modelDir string) (Embedder, error) {
	if modelDir == "" {
		return nil, fmt.Errorf("-model-dir is required for a go-potion model")
	}
	if err := os.Setenv("GO_POTION_HOME", modelDir); err != nil {
		return nil, err
	}
	p, err := potion.New(ctx, kind)
	if err != nil {
		return nil, err
	}
	return &potionEmbedder{p: p}, nil
}

type potionEmbedder struct {
	p *potion.Potion
}

// Embed ignores query: potion models have no instruction format.
func (e *potionEmbedder) Embed(text string, query bool) ([]float32, error) {
	return e.p.Encode(text)
}

func (e *potionEmbedder) Close() error { return e.p.Close() }

// qwenQueryInstruction is the one-sentence task instruction from the model
// card's get_detailed_instruct helper. Queries carry it; documents do not.
const qwenQueryInstruction = "Given a web search query, retrieve relevant passages that answer the query"

// openQwen3 loads the GGUF through yzma and llama.cpp's shared libraries.
func openQwen3(gguf, libDir, pooling string) (Embedder, error) {
	if gguf == "" {
		return nil, fmt.Errorf("-gguf is required for the Qwen3 model")
	}
	if libDir == "" {
		libDir = os.Getenv("YZMA_LIB")
	}
	if libDir == "" {
		return nil, fmt.Errorf("-lib or YZMA_LIB is required for the Qwen3 model")
	}
	if err := llama.Load(libDir); err != nil {
		return nil, fmt.Errorf("load llama.cpp libraries from %s: %w", libDir, err)
	}
	if os.Getenv("HARNESS_VERBOSE") == "" {
		llama.LogSet(llama.LogSilent())
	}
	llama.Init()

	// The GGUF is memory-mapped by llama.cpp, so a warm page cache makes the
	// load fast; the harness reports the wall time it measured either way.
	model, err := llama.ModelLoadFromFile(gguf, llama.ModelDefaultParams())
	if err != nil {
		return nil, fmt.Errorf("load GGUF %s: %w", gguf, err)
	}
	if model == 0 {
		return nil, fmt.Errorf("load GGUF %s: empty model handle", gguf)
	}

	params := llama.ContextDefaultParams()
	params.NCtx = 2048
	params.NBatch = 2048
	params.Embeddings = 1
	switch strings.ToLower(pooling) {
	case "last":
		params.PoolingType = llama.PoolingTypeLast
	case "mean":
		params.PoolingType = llama.PoolingTypeMean
	case "cls":
		params.PoolingType = llama.PoolingTypeCLS
	default:
		llama.ModelFree(model)
		return nil, fmt.Errorf("unknown pooling type %q", pooling)
	}
	lctx, err := llama.InitFromModel(model, params)
	if err != nil {
		llama.ModelFree(model)
		return nil, fmt.Errorf("init context: %w", err)
	}
	mem, err := llama.GetMemory(lctx)
	if err != nil {
		llama.Free(lctx)
		llama.ModelFree(model)
		return nil, fmt.Errorf("get memory: %w", err)
	}
	return &qwenEmbedder{model: model, ctx: lctx, vocab: llama.ModelGetVocab(model), mem: mem}, nil
}

type qwenEmbedder struct {
	model llama.Model
	ctx   llama.Context
	vocab llama.Vocab
	mem   llama.Memory
}

// Embed runs one text through the encoder and normalizes the pooled vector.
// The query instruction is prepended for queries only, as the model card
// prescribes.
func (e *qwenEmbedder) Embed(text string, query bool) ([]float32, error) {
	input := text
	if query {
		input = "Instruct: " + qwenQueryInstruction + "\nQuery: " + text
	}
	tokens := llama.Tokenize(e.vocab, input, true, false)
	if len(tokens) == 0 {
		return nil, fmt.Errorf("empty tokenization")
	}
	// Clear the KV cache between texts: a second sequence would otherwise
	// start at a non-zero position and llama.cpp rejects the batch.
	if err := llama.MemoryClear(e.mem, true); err != nil {
		return nil, err
	}
	batch, err := llama.BatchExtInit(e.ctx)
	if err != nil {
		return nil, err
	}
	defer llama.BatchExtFree(batch)

	for i, token := range tokens {
		idx, err := llama.BatchExtAddToken(batch, 0, token)
		if err != nil {
			return nil, err
		}
		if err := llama.BatchExtSetPos(batch, idx, llama.Pos(i)); err != nil {
			return nil, err
		}
		if err := llama.BatchExtSetOutputEmbd(batch, idx, true); err != nil {
			return nil, err
		}
	}
	// Decoder-only embedding models (Qwen3) run the batch as decode; encoder
	// models run it as encode, the same choice llama-embedding makes.
	processType := llama.ProcessTypeDecode
	if llama.ModelHasEncoder(e.model) {
		processType = llama.ProcessTypeEncode
	}
	if ret, err := llama.Process(e.ctx, processType, batch); err != nil {
		return nil, err
	} else if ret != 0 {
		return nil, fmt.Errorf("process returned %d", ret)
	}
	nEmbd := llama.ModelNEmbd(e.model)
	vec, err := llama.GetEmbeddingsSeq(e.ctx, 0, nEmbd)
	if err != nil {
		return nil, err
	}
	if len(vec) == 0 {
		return nil, fmt.Errorf("empty embedding")
	}
	var sum float64
	for _, v := range vec {
		sum += float64(v * v)
	}
	if sum == 0 {
		return vec, nil
	}
	norm := float32(1.0 / math.Sqrt(sum))
	out := make([]float32, len(vec))
	for i, v := range vec {
		out[i] = v * norm
	}
	return out, nil
}

func (e *qwenEmbedder) Close() error {
	if e.ctx != 0 {
		llama.Free(e.ctx)
	}
	if e.model != 0 {
		llama.ModelFree(e.model)
	}
	llama.Close()
	return nil
}
