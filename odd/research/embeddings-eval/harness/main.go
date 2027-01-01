// Command harness measures retrieval quality and cost of candidate embedding
// models for Mnemora against an FTS5 baseline. It reads the corpus from
// plain JSONL files and writes a JSON report; it never writes to the
// repository.
//
// Usage:
//
//	harness -data ../data -model potion-multilingual-128M -model-dir /path/to/model-cache -out result.json
//	harness -data ../data -model qwen3-0.6b -gguf /path/to/model.gguf -lib /path/to/llama-libs -out result.json
package main

import (
	"bufio"
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"time"
)

// Memory is one line of memories.jsonl.
type Memory struct {
	ID           string `json:"id"`
	Lang         string `json:"lang"`
	RetrievalCue string `json:"retrieval_cue"`
	Content      string `json:"content"`
}

// Query is one line of queries.jsonl.
type Query struct {
	ID       string   `json:"id"`
	Lang     string   `json:"lang"`
	Kind     string   `json:"kind"`
	Query    string   `json:"query"`
	Expected []string `json:"expected"`
}

// Group is the evaluation bucket of a query.
func (q Query) Group() string {
	switch {
	case q.Kind == "no_answer":
		return "no_answer"
	case strings.HasPrefix(q.Kind, "identifier"):
		return "identifiers"
	case q.Lang == "es":
		return "spanish"
	case q.Lang == "en":
		return "english"
	}
	return "other"
}

// IndexText is the text vectorized for a memory: retrieval cue plus the first
// 300 characters of content, the shape agreed with the user.
func (m Memory) IndexText() string {
	r := []rune(m.Content)
	if len(r) > 300 {
		r = r[:300]
	}
	return m.RetrievalCue + " \n " + string(r)
}

// Embedder turns text into a normalized vector. Mode says whether the text is
// a query (models with an instruction format may need it) or a document.
type Embedder interface {
	Embed(text string, query bool) ([]float32, error)
	Close() error
}

// ModelStats is the cost and memory report of one model.
type ModelStats struct {
	Model          string    `json:"model"`
	FileBytes      int64     `json:"file_bytes"`
	LoadMs         float64   `json:"load_ms"`
	PeakRSSBytes   int64     `json:"peak_rss_bytes"`
	EmbedP50Ms     float64   `json:"embed_p50_ms"`
	EmbedP95Ms     float64   `json:"embed_p95_ms"`
	EmbedSamplesMs []float64 `json:"embed_samples_ms,omitempty"`
	Index10kSec    float64   `json:"index_10k_seconds"`
	IndexKind      string    `json:"index_10k_kind"`
	Dimensions     int       `json:"dimensions"`
}

// GroupMetrics is the quality of one retrieval path on one group.
type GroupMetrics struct {
	Group     string  `json:"group"`
	Queries   int     `json:"queries"`
	RecallAt5 float64 `json:"recall_at_5"`
	MRRAt10   float64 `json:"mrr_at_10"`
}

// PathResult is one retrieval path (fts5, one model alone, one model fused).
type PathResult struct {
	Path    string         `json:"path"`
	Groups  []GroupMetrics `json:"groups"`
	Overall []GroupMetrics `json:"overall"`
	// NoAnswer is the top score of each no-answer query and whether a
	// threshold separates it from the answered ones.
	NoAnswer []NoAnswerScore `json:"no_answer"`
}

// NoAnswerScore is the top ranked score for a query with no expected memory.
type NoAnswerScore struct {
	QueryID string  `json:"query_id"`
	TopID   string  `json:"top_id"`
	TopRank float64 `json:"top_score"`
}

// Report is the whole measured result of one model plus the FTS5 baseline.
type Report struct {
	GeneratedAt string      `json:"generated_at"`
	Machine     string      `json:"machine"`
	CPU         string      `json:"cpu"`
	Cores       int         `json:"cores"`
	Corpus      CorpusStats `json:"corpus"`
	FTS5        PathResult  `json:"fts5"`
	Model       ModelStats  `json:"cost"`
	Alone       PathResult  `json:"model_alone"`
	Fused       PathResult  `json:"fused_rrf"`
	NoAnswerSep string      `json:"no_answer_separation"`
	Notes       []string    `json:"notes,omitempty"`
}

// CorpusStats records the shape of the dataset.
type CorpusStats struct {
	Memories int            `json:"memories"`
	Queries  int            `json:"queries"`
	ByGroup  map[string]int `json:"queries_by_group"`
}

func main() {
	dataDir := flag.String("data", "", "directory holding memories.jsonl and queries.jsonl")
	modelName := flag.String("model", "", "model label to report")
	modelKind := flag.String("kind", "", "potion model kind (e.g. MULTILINGUAL128M) or qwen3-0.6b")
	modelDir := flag.String("model-dir", "", "go-potion cache directory (GO_POTION_HOME)")
	gguf := flag.String("gguf", "", "path to the Qwen3 GGUF file")
	libDir := flag.String("lib", "", "path to the llama.cpp shared libraries")
	pooling := flag.String("pooling", "last", "pooling type for the Qwen3 model: last|mean|cls")
	out := flag.String("out", "", "path of the JSON result to write")
	dump := flag.String("dump", "", "optional path to write the per-query ranking of every path")
	flag.Parse()

	if *dataDir == "" || *modelName == "" || *modelKind == "" || *out == "" {
		fmt.Fprintln(os.Stderr, "harness: -data, -model, -kind and -out are required")
		os.Exit(2)
	}

	memories, err := readMemories(filepath.Join(*dataDir, "memories.jsonl"))
	if err != nil {
		fail(err)
	}
	queries, err := readQueries(filepath.Join(*dataDir, "queries.jsonl"))
	if err != nil {
		fail(err)
	}
	ctx := context.Background()
	indexTexts := make([]string, len(memories))
	for i, m := range memories {
		indexTexts[i] = m.IndexText()
	}

	// The FTS5 baseline is the same schema and query shape Mnemora uses
	// (internal/adapter/sqlite/schema.go and search.go).
	fts, err := buildFTS5Index(ctx, memories)
	if err != nil {
		fail(fmt.Errorf("fts5 baseline: %w", err))
	}

	// Load the model and measure its cost before any query is run.
	startLoad := time.Now()
	embedder, err := openEmbedder(ctx, *modelKind, *modelDir, *gguf, *libDir, *pooling)
	if err != nil {
		fail(fmt.Errorf("load %s: %w", *modelName, err))
	}
	loadMs := float64(time.Since(startLoad).Microseconds()) / 1000.0
	defer embedder.Close()

	// Embed every memory; the per-memory time is the cost sample.
	vectors := make([][]float32, len(memories))
	samples := make([]float64, 0, len(memories))
	for i, text := range indexTexts {
		t0 := time.Now()
		v, err := embedder.Embed(text, false)
		if err != nil {
			fail(fmt.Errorf("embed memory %s: %w", memories[i].ID, err))
		}
		samples = append(samples, float64(time.Since(t0).Microseconds())/1000.0)
		vectors[i] = v
	}
	dims := 0
	if len(vectors) > 0 {
		dims = len(vectors[0])
	}

	report := &Report{
		GeneratedAt: time.Now().UTC().Format(time.RFC3339),
		Machine:     runtime.GOOS + "/" + runtime.GOARCH,
		CPU:         cpuModel(),
		Cores:       runtime.NumCPU(),
		Corpus:      corpusStats(memories, queries),
		FTS5:        evaluateFTS5(fts, queries),
		Model:       modelStats(*modelName, samples, dims, loadMs),
	}
	report.Model.FileBytes = modelSize(*modelKind, *modelDir, *gguf)

	// Embed the queries and evaluate the model alone and fused.
	alone, fused, noAnswer, perQuery := evaluateVector(embedder, memories, vectors, queries, fts)
	fts.close()
	report.Alone = alone
	report.Fused = fused
	report.NoAnswerSep = noAnswer

	if *dump != "" {
		d, err := json.MarshalIndent(perQuery, "", "  ")
		if err != nil {
			fail(err)
		}
		if err := os.WriteFile(*dump, append(d, '\n'), 0o644); err != nil {
			fail(err)
		}
	}

	data, err := json.MarshalIndent(report, "", "  ")
	if err != nil {
		fail(err)
	}
	if err := os.WriteFile(*out, append(data, '\n'), 0o644); err != nil {
		fail(err)
	}
	fmt.Printf("wrote %s (model=%s, %d memories, %d queries)\n", *out, *modelName, len(memories), len(queries))
}

func fail(err error) {
	fmt.Fprintf(os.Stderr, "harness: %v\n", err)
	os.Exit(1)
}

func readMemories(path string) ([]Memory, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	var out []Memory
	sc := bufio.NewScanner(f)
	sc.Buffer(make([]byte, 0, 64*1024), 4*1024*1024)
	for sc.Scan() {
		line := strings.TrimSpace(sc.Text())
		if line == "" {
			continue
		}
		var m Memory
		if err := json.Unmarshal([]byte(line), &m); err != nil {
			return nil, fmt.Errorf("%s: %w", path, err)
		}
		out = append(out, m)
	}
	return out, sc.Err()
}

func readQueries(path string) ([]Query, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	var out []Query
	sc := bufio.NewScanner(f)
	sc.Buffer(make([]byte, 0, 64*1024), 4*1024*1024)
	for sc.Scan() {
		line := strings.TrimSpace(sc.Text())
		if line == "" {
			continue
		}
		var q Query
		if err := json.Unmarshal([]byte(line), &q); err != nil {
			return nil, fmt.Errorf("%s: %w", path, err)
		}
		out = append(out, q)
	}
	return out, sc.Err()
}

func corpusStats(memories []Memory, queries []Query) CorpusStats {
	cs := CorpusStats{Memories: len(memories), Queries: len(queries), ByGroup: map[string]int{}}
	for _, q := range queries {
		cs.ByGroup[q.Group()]++
	}
	return cs
}

func modelStats(name string, samples []float64, dims int, loadMs float64) ModelStats {
	sorted := append([]float64(nil), samples...)
	sortFloats(sorted)
	s := ModelStats{
		Model:          name,
		LoadMs:         loadMs,
		EmbedP50Ms:     percentile(sorted, 0.50),
		EmbedP95Ms:     percentile(sorted, 0.95),
		EmbedSamplesMs: sorted,
		Dimensions:     dims,
		PeakRSSBytes:   peakRSS(),
	}
	// Extrapolation is labelled: 10,000 memories at the measured p50.
	s.Index10kSec = s.EmbedP50Ms * 10000 / 1000.0
	s.IndexKind = "extrapolated from p50 (" + fmt.Sprintf("%.2f", s.EmbedP50Ms) + " ms/memory), not measured"
	return s
}

func percentile(sorted []float64, p float64) float64 {
	if len(sorted) == 0 {
		return 0
	}
	idx := int(float64(len(sorted)-1) * p)
	if idx < 0 {
		idx = 0
	}
	if idx >= len(sorted) {
		idx = len(sorted) - 1
	}
	return sorted[idx]
}

func sortFloats(v []float64) {
	for i := 1; i < len(v); i++ {
		for j := i; j > 0 && v[j] < v[j-1]; j-- {
			v[j], v[j-1] = v[j-1], v[j]
		}
	}
}
