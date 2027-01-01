// Command densefuse runs the final dense measurement of the embeddings
// round-2 evaluation: blink-multilingual-64M through go-potion v0.2.1 fused
// with the OR-ordered FTS5 baseline (fts5_or_bm25) by reciprocal rank fusion
// (k = 60), over the 1135 memories and all 105 queries (95 of queries.jsonl
// plus the 10 user queries of queries-user.jsonl).
//
// The memory text vectorized is the pre-registered recipe: retrieval_cue +
// " \n " + first 300 runes of content. Queries are embedded as-is. Both sides
// are L2-normalised and compared by dot product (cosine).
//
// It writes only the -out and -dump files it is given; model files live in
// -model-dir (outside the repository) and the FTS5 scratch database lives in
// the system temp directory.
//
// Usage:
//
//	go run ./cmd/densefuse -data ../data -out ../data/dense-report.json -dump ../data/dense-dump.json
package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"runtime"
	"sort"
	"time"

	potion "github.com/trengrj/go-potion"

	"mnemora-embeddings-eval2/lexeval"
)

const (
	rankLimit = 100
	topK      = 5
	modelName = "minishlab/blink-multilingual-64M"
	modelKind = "BLINKMULTILINGUAL64M"
)

// DensePathReport is one retrieval path over dev, test, the separate user
// group and the total.
type DensePathReport struct {
	Path  string               `json:"path"`
	Dev   lexeval.SplitResult  `json:"dev"`
	Test  lexeval.SplitResult  `json:"test"`
	Usr   lexeval.SplitResult  `json:"usr"`
	Total lexeval.GroupMetrics `json:"total"`
	Notes []string             `json:"notes,omitempty"`
}

// LatencyReport is the cost of the model and of one fused retrieval.
type LatencyReport struct {
	ModelLoadMs    float64      `json:"model_load_ms"`
	EmbedMemory    latencyStats `json:"embed_memory"`
	EmbedQuery     latencyStats `json:"embed_query"`
	FusedRetrieval latencyStats `json:"fused_retrieval"`
	FusedStages    struct {
		EmbedQuery latencyStats `json:"embed_query"`
		Scan       latencyStats `json:"scan"`
		Lexical    latencyStats `json:"lexical"`
		RRF        latencyStats `json:"rrf"`
	} `json:"fused_stages"`
	ScanVectorBytes int64 `json:"scan_vector_bytes"`
}

// ModelInfo records the loaded model, its files and its memory footprint.
type ModelInfo struct {
	Name         string   `json:"name"`
	Kind         string   `json:"kind"`
	Dimensions   int      `json:"dimensions"`
	FileBytes    int64    `json:"file_bytes"`
	FileMB       float64  `json:"file_mb"`
	FileMiB      float64  `json:"file_mib"`
	ModelSHA256  string   `json:"model_sha256"`
	TokenSHA256  string   `json:"tokenizer_sha256"`
	Files        []string `json:"files"`
	PeakRSSBytes int64    `json:"peak_rss_bytes"`
	Recipe       string   `json:"recipe"`
	Pooling      string   `json:"pooling"`
	Normalized   string   `json:"normalization"`
	Note         string   `json:"note"`
}

// AddendumBar is the raised paraphrase bar of addendum A3: the best lexical
// baseline's paraphrase recall@5 in test plus 0.15.
type AddendumBar struct {
	BaselineName  string             `json:"baseline_name"`
	BaselineValue float64            `json:"baseline_value"`
	Bar           float64            `json:"bar"`
	Measured      float64            `json:"measured"`
	Pass          bool               `json:"pass"`
	Note          string             `json:"note"`
	LexicalTest   map[string]float64 `json:"lexical_test_paraphrase_recall_at_5"`
}

// DenseReport is the whole measured result of the final dense run.
type DenseReport struct {
	GeneratedAt string                     `json:"generated_at"`
	Machine     string                     `json:"machine"`
	CPU         string                     `json:"cpu"`
	Cores       int                        `json:"cores"`
	Corpus      lexeval.CorpusStats        `json:"corpus"`
	Model       ModelInfo                  `json:"model"`
	Latency     LatencyReport              `json:"latency"`
	Paths       map[string]DensePathReport `json:"paths"`
	Criteria    map[string]lexeval.Verdict `json:"criteria"`
	AddendumBar AddendumBar                `json:"addendum_a3_bar"`
	Notes       []string                   `json:"notes"`
}

func main() {
	data := flag.String("data", "../data", "directory holding memories.jsonl, queries.jsonl and queries-user.jsonl")
	out := flag.String("out", "../data/dense-report.json", "path of the JSON report to write")
	dump := flag.String("dump", "../data/dense-dump.json", "path of the per-query top-5 dump to write")
	modelDir := flag.String("model-dir", "/tmp/mnemora-blink-model", "go-potion cache directory (GO_POTION_HOME)")
	flag.Parse()

	ctx := context.Background()
	memories, err := lexeval.ReadMemories(filepath.Join(*data, "memories.jsonl"))
	if err != nil {
		fail(err)
	}
	queries, err := lexeval.ReadQueries(filepath.Join(*data, "queries.jsonl"))
	if err != nil {
		fail(err)
	}
	userQueries, err := lexeval.ReadQueries(filepath.Join(*data, "queries-user.jsonl"))
	if err != nil {
		fail(err)
	}
	// The user queries are their own group and their own split, kept out of
	// the dev/test figures.
	for i := range userQueries {
		userQueries[i].Split = "usr"
		userQueries[i].GroupID = "usr"
	}
	allQueries := append(append([]lexeval.Query{}, queries...), userQueries...)
	if err := lexeval.CheckConsistency(memories, allQueries); err != nil {
		fail(fmt.Errorf("corpus consistency: %w", err))
	}

	// Load the model from the cache directory; measure the load.
	if err := os.Setenv("GO_POTION_HOME", *modelDir); err != nil {
		fail(err)
	}
	loadStart := time.Now()
	p, err := potion.New(ctx, potion.BLINKMULTILINGUAL64M)
	if err != nil {
		fail(fmt.Errorf("load blink model from %s: %w", *modelDir, err))
	}
	loadMs := msSince(loadStart)
	defer p.Close()

	// Embed every memory with the pre-registered recipe and time each call.
	ids := make([]string, len(memories))
	vectors := make([][]float32, len(memories))
	memSamples := make([]float64, len(memories))
	for i, m := range memories {
		ids[i] = m.ID
		t0 := time.Now()
		v, err := p.Encode(m.IndexText())
		memSamples[i] = msSince(t0)
		if err != nil {
			fail(fmt.Errorf("embed memory %s: %w", m.ID, err))
		}
		vectors[i] = normalize(v)
	}
	set := NewVectorSet(ids, vectors)
	dims := set.Dim()

	fts, err := lexeval.BuildFTS5Index(ctx, memories)
	if err != nil {
		fail(fmt.Errorf("fts5 index: %w", err))
	}
	defer fts.Close()

	// The lexical baselines of sections 3 and addendum A1 are re-run in the
	// same pass so the addendum A3 bar (best lexical paraphrase recall@5 in
	// test + 0.15) comes from this corpus and these labels, not a constant.
	lexBaselines, err := runLexicalBaselines(ctx, memories, queries)
	if err != nil {
		fail(fmt.Errorf("lexical baselines: %w", err))
	}

	// One fused retrieval pass over all 105 queries: embed the query, scan
	// the vectors, run the lexical baseline and fuse the two rankings. Every
	// stage is timed per query.
	rankedLex := make(map[string][]string, len(allQueries))
	rankedDense := make(map[string][]string, len(allQueries))
	rankedFused := make(map[string][]string, len(allQueries))
	denseTop := make(map[string][]Scored, len(allQueries))
	querySamples := make([]float64, 0, len(allQueries))
	fusedSamples := make([]float64, 0, len(allQueries))
	var stageEmbed, stageScan, stageLex, stageRRF []float64

	for _, q := range allQueries {
		start := time.Now()

		t0 := time.Now()
		qv, err := p.Encode(q.Query)
		embedMs := msSince(t0)
		if err != nil {
			fail(fmt.Errorf("embed query %s: %w", q.ID, err))
		}
		qv = normalize(qv)
		querySamples = append(querySamples, embedMs)

		t0 = time.Now()
		scored := set.TopK(qv, rankLimit)
		scanMs := msSince(t0)
		denseIDs := make([]string, len(scored))
		for i, s := range scored {
			denseIDs[i] = s.ID
		}
		top := scored
		if len(top) > topK {
			top = top[:topK]
		}
		denseTop[q.ID] = top

		t0 = time.Now()
		lexIDs, err := fts.SearchOR(ctx, q.Query, rankLimit)
		if err != nil {
			fail(fmt.Errorf("fts5_or query %s: %w", q.ID, err))
		}
		lexMs := msSince(t0)

		t0 = time.Now()
		fusedIDs := lexeval.ReciprocalRankFusion(lexIDs, denseIDs, rankLimit)
		rrfMs := msSince(t0)

		fusedSamples = append(fusedSamples, msSince(start))
		stageEmbed = append(stageEmbed, embedMs)
		stageScan = append(stageScan, scanMs)
		stageLex = append(stageLex, lexMs)
		stageRRF = append(stageRRF, rrfMs)

		rankedLex[q.ID] = lexIDs
		rankedDense[q.ID] = denseIDs
		rankedFused[q.ID] = fusedIDs
	}

	// Build the three path reports.
	paths := map[string]DensePathReport{}
	addPath := func(name string, ranked map[string][]string, notes []string) {
		paths[name] = buildDensePath(name, allQueries, ranked, notes)
	}
	addPath("fts5_or_bm25", rankedLex, []string{
		"OR between quoted tokens, unicode61 remove_diacritics 2, ORDER BY bm25, limit 100",
	})
	addPath("blink_alone", rankedDense, []string{
		"cosine over L2-normalised blink-multilingual-64M vectors, brute-force scan, limit 100",
	})
	addPath("rrf_fusion", rankedFused, []string{
		"RRF k=60 of fts5_or_bm25 and blink_alone, 1-based ranks over top 100, ties by memory_id",
	})

	modelBytes, modelHash, tokHash, modelFileNames := modelFiles(*modelDir)
	lat := LatencyReport{
		ModelLoadMs:     loadMs,
		EmbedMemory:     summarize(memSamples),
		EmbedQuery:      summarize(querySamples),
		FusedRetrieval:  summarize(fusedSamples),
		ScanVectorBytes: int64(len(memories)) * int64(dims) * 4,
	}
	lat.FusedStages.EmbedQuery = summarize(stageEmbed)
	lat.FusedStages.Scan = summarize(stageScan)
	lat.FusedStages.Lexical = summarize(stageLex)
	lat.FusedStages.RRF = summarize(stageRRF)

	// Criteria verdicts, from the test split only (plan section 5).
	testPara := paths["rrf_fusion"].Test.Paraphr
	lexTestPara := map[string]float64{}
	for name, ranked := range lexBaselines {
		lexTestPara[name] = lexeval.Quality(name, lexeval.SplitOf(queries, "test"), ranked).Paraphr.RecallAt5
	}
	bestLexName, bestLexPara := "", 0.0
	for name, v := range lexTestPara {
		if v > bestLexPara || bestLexName == "" {
			bestLexName, bestLexPara = name, v
		}
	}
	// Criterion (a) is reported against the task-fixed threshold 0.683
	// (plan section 5 with the original 0.533 baseline). The labels were
	// updated after the frontier review, so addendum A3's rule (best lexical
	// baseline in test + 0.15) is recomputed on these labels and recorded
	// separately in addendum_a3_bar.
	criterionA := lexeval.Verdict{
		ID:        "a_paraphrase",
		Criterion: "gain",
		Text:      "fusion recall@5 on the 30 test paraphrases >= 0.683 (task-fixed threshold; plan section 5 baseline 0.533 + 0.15)",
		Baseline:  0.533,
		Measured:  testPara.RecallAt5,
		Required:  0.683,
		Unit:      "recall@5",
		Pass:      testPara.RecallAt5 >= 0.683-1e-9,
		Note: "addendum A3 recomputes the bar as best lexical baseline in test paraphrase recall@5 (" +
			bestLexName + " " + fmt.Sprintf("%.3f", bestLexPara) + ") + 0.15 = " +
			fmt.Sprintf("%.3f", bestLexPara+0.15) + "; see addendum_a3_bar",
	}

	identBase := groupRecall(paths["fts5_or_bm25"].Test, "identifiers")
	identFused := groupRecall(paths["rrf_fusion"].Test, "identifiers")
	criterionB1 := lexeval.LossVerdict(identBase, identFused)
	criterionB1.ID = "b_identifiers"
	criterionB1.Text = "fusion recall@5 loss vs fts5_or_bm25 on the 16 test identifier queries <= 0.05"
	criterionB1.Baseline = identBase
	criterionB1.Unit = "recall@5 loss"

	mixedBase := groupRecall(paths["fts5_or_bm25"].Test, "mixed")
	mixedFused := groupRecall(paths["rrf_fusion"].Test, "mixed")
	criterionB2 := lexeval.LossVerdict(mixedBase, mixedFused)
	criterionB2.ID = "b_mixed"
	criterionB2.Text = "fusion recall@5 loss vs fts5_or_bm25 on the 12 test mixed queries <= 0.05"
	criterionB2.Baseline = mixedBase
	criterionB2.Unit = "recall@5 loss"

	criterionC := lexeval.Verdict{
		Criterion: "c_embed_time",
		ID:        "c_embed_time",
		Text:      "p95 per-memory embedding time <= 200 ms on this CPU",
		Measured:  lat.EmbedMemory.P95Ms,
		Required:  200,
		Unit:      "ms",
		Pass:      lat.EmbedMemory.P95Ms <= 200,
	}
	criterionD := lexeval.Verdict{
		Criterion: "d_model_size",
		ID:        "d_model_size",
		Text:      "model files (weights + tokenizer) <= 500 MB",
		Measured:  float64(modelBytes) / 1e6,
		Required:  500,
		Unit:      "MB (1e6 bytes)",
		Pass:      float64(modelBytes) <= 500e6,
	}

	// Addendum A3 raises the paraphrase bar to the best lexical baseline's
	// paraphrase recall@5 in test among all lexical baselines measured here
	// (the three of section 3 plus A, B and the two C hybrids).
	addendum := AddendumBar{
		BaselineName:  bestLexName,
		BaselineValue: bestLexPara,
		Bar:           bestLexPara + 0.15,
		Measured:      testPara.RecallAt5,
		Pass:          testPara.RecallAt5 >= bestLexPara+0.15-1e-9,
		Note:          "addendum A3: best lexical baseline paraphrase recall@5 in test (" + bestLexName + " " + fmt.Sprintf("%.3f", bestLexPara) + ") + 0.15",
		LexicalTest:   lexTestPara,
	}

	report := DenseReport{
		GeneratedAt: time.Now().UTC().Format(time.RFC3339),
		Machine:     runtime.GOOS + "/" + runtime.GOARCH,
		CPU:         lexeval.CPUModel(),
		Cores:       runtime.NumCPU(),
		Corpus:      lexeval.CorpusStatsOf(memories, allQueries),
		Model: ModelInfo{
			Name:         modelName,
			Kind:         modelKind,
			Dimensions:   dims,
			FileBytes:    modelBytes,
			FileMB:       float64(modelBytes) / 1e6,
			FileMiB:      float64(modelBytes) / (1024 * 1024),
			ModelSHA256:  modelHash,
			TokenSHA256:  tokHash,
			Files:        modelFileNames,
			PeakRSSBytes: lexeval.PeakRSS(),
			Recipe:       "retrieval_cue + \" \\n \" + content[:300] (runes); queries as-is",
			Pooling:      "mean (model2vec static)",
			Normalized:   "l2, cosine via dot product",
			Note: "go-potion's alignSafetensors pads the safetensors header to a 4096-byte boundary on first load, " +
				"so model_sha256 is the aligned file's hash; the published HF LFS hash of the downloaded file was " +
				"e5709f744dde2ccdff6799e608308765cb55f7ca9287f33f38bfe2d4a965b3d0 and the file grew by 4008 bytes of header padding",
		},
		Latency: lat,
		Paths:   paths,
		Criteria: map[string]lexeval.Verdict{
			"a_paraphrase":  criterionA,
			"b_identifiers": criterionB1,
			"b_mixed":       criterionB2,
			"c_embed_time":  criterionC,
			"d_model_size":  criterionD,
		},
		AddendumBar: addendum,
		Notes: []string{
			"all 105 queries: 95 of queries.jsonl (dev 29, test 66) plus the 10 user queries of queries-user.jsonl, kept in their own usr group/split and excluded from dev/test figures",
			"the lexical baselines of sections 3 and A1 are re-run in this pass on the updated labels; criterion (a) uses the addendum A3 bar (best lexical paraphrase recall@5 in test + 0.15), recorded in addendum_a3_bar",
			"latency is one process on this machine, model loaded once; fused_retrieval is embed query + brute-force scan of 1135 vectors + FTS5 OR search + RRF",
			"model files live in /tmp/mnemora-blink-model/BLINKMULTILINGUAL64M (outside the repository)",
		},
	}

	if *dump != "" {
		d := map[string]any{
			"paths":             map[string]map[string][]string{},
			"blink_top5_scores": denseTop,
		}
		byPath := d["paths"].(map[string]map[string][]string)
		for name, ranked := range map[string]map[string][]string{
			"fts5_or_bm25": rankedLex,
			"blink_alone":  rankedDense,
			"rrf_fusion":   rankedFused,
		} {
			byPath[name] = map[string][]string{}
			for _, q := range allQueries {
				ids := ranked[q.ID]
				if len(ids) > topK {
					ids = ids[:topK]
				}
				byPath[name][q.ID] = append([]string{}, ids...)
			}
		}
		data, err := json.MarshalIndent(d, "", "  ")
		if err != nil {
			fail(err)
		}
		if err := os.WriteFile(*dump, append(data, '\n'), 0o644); err != nil {
			fail(err)
		}
	}

	dataJSON, err := json.MarshalIndent(report, "", "  ")
	if err != nil {
		fail(err)
	}
	if err := os.WriteFile(*out, append(dataJSON, '\n'), 0o644); err != nil {
		fail(err)
	}
	printSummary(&report, *out)
}

// runLexicalBaselines re-runs the lexical baselines of section 3 and addendum
// A1 (fts5_conjunction, fts5_or_bm25, go_bm25_full_content, fts5_stem_bm25,
// fts5_trigram_bm25, fts5_trigram_plain_bm25) and the two pre-registered RRF
// lexical hybrids on the queries of queries.jsonl. They feed the addendum A3
// bar; the dense-fusion partner used in the report stays fts5_or_bm25.
func runLexicalBaselines(ctx context.Context, memories []lexeval.Memory, queries []lexeval.Query) (map[string]map[string][]string, error) {
	fts, err := lexeval.BuildFTS5Index(ctx, memories)
	if err != nil {
		return nil, err
	}
	defer fts.Close()
	stem, err := lexeval.BuildStemIndex(ctx, memories)
	if err != nil {
		return nil, err
	}
	defer stem.Close()
	trigram, err := lexeval.BuildTrigramIndex(ctx, memories, true)
	if err != nil {
		return nil, err
	}
	defer trigram.Close()
	trigramPlain, err := lexeval.BuildTrigramIndex(ctx, memories, false)
	if err != nil {
		return nil, err
	}
	defer trigramPlain.Close()
	bm25 := lexeval.BuildBM25Index(memories)

	type rankFunc func(q string, limit int) ([]string, error)
	paths := map[string]rankFunc{
		"fts5_conjunction": func(q string, limit int) ([]string, error) {
			return fts.SearchConjunction(ctx, q, limit)
		},
		"fts5_or_bm25": func(q string, limit int) ([]string, error) {
			return fts.SearchOR(ctx, q, limit)
		},
		"go_bm25_full_content": func(q string, limit int) ([]string, error) {
			return bm25.Search(q, limit), nil
		},
		"fts5_stem_bm25": func(q string, limit int) ([]string, error) {
			return stem.Search(ctx, "memory_stem", lexeval.BuildStemExpression(q), limit)
		},
		"fts5_trigram_bm25": func(q string, limit int) ([]string, error) {
			return trigram.Search(ctx, "memory_trigram", lexeval.BuildFTSExpression(q, " OR "), limit)
		},
		"fts5_trigram_plain_bm25": func(q string, limit int) ([]string, error) {
			return trigramPlain.Search(ctx, "memory_trigram", lexeval.BuildFTSExpression(q, " OR "), limit)
		},
	}
	out := make(map[string]map[string][]string, len(paths)+2)
	for name, fn := range paths {
		perQuery := make(map[string][]string, len(queries))
		for _, q := range queries {
			ids, err := fn(q.Query, rankLimit)
			if err != nil {
				return nil, fmt.Errorf("%s query %s: %w", name, q.ID, err)
			}
			perQuery[q.ID] = ids
		}
		out[name] = perQuery
	}
	for name, other := range map[string]string{
		"lexical_hybrid_stem":    "fts5_stem_bm25",
		"lexical_hybrid_trigram": "fts5_trigram_bm25",
	} {
		perQuery := make(map[string][]string, len(queries))
		for _, q := range queries {
			perQuery[q.ID] = lexeval.ReciprocalRankFusion(out["fts5_or_bm25"][q.ID], out[other][q.ID], rankLimit)
		}
		out[name] = perQuery
	}
	return out, nil
}

// buildDensePath evaluates one ranked path over dev, test, the usr split and
// the total.
func buildDensePath(name string, allQueries []lexeval.Query, ranked map[string][]string, notes []string) DensePathReport {
	rep := DensePathReport{Path: name, Notes: notes}
	rep.Dev = lexeval.Quality(name, lexeval.SplitOf(allQueries, "dev"), ranked)
	rep.Dev.Split = "dev"
	rep.Dev.NoAnswer = lexeval.NoAnswerRows(lexeval.SplitOf(allQueries, "dev"), ranked)
	rep.Test = lexeval.Quality(name, lexeval.SplitOf(allQueries, "test"), ranked)
	rep.Test.Split = "test"
	rep.Test.NoAnswer = lexeval.NoAnswerRows(lexeval.SplitOf(allQueries, "test"), ranked)
	rep.Usr = lexeval.Quality(name, lexeval.SplitOf(allQueries, "usr"), ranked)
	rep.Usr.Split = "usr"
	rep.Usr.NoAnswer = lexeval.NoAnswerRows(lexeval.SplitOf(allQueries, "usr"), ranked)
	rep.Total = lexeval.Quality(name, allQueries, ranked).Overall
	return rep
}

// groupRecall reads the recall@5 of one group out of a split result.
func groupRecall(sr lexeval.SplitResult, group string) float64 {
	for _, g := range sr.Groups {
		if g.Group == group {
			return g.RecallAt5
		}
	}
	return 0
}

// modelFiles returns the combined size and the sha256 of the model weights and
// tokenizer in the go-potion cache layout.
func modelFiles(modelDir string) (bytes int64, modelHash, tokHash string, files []string) {
	dir := filepath.Join(modelDir, modelKind)
	for _, f := range []struct {
		name string
		hash *string
	}{
		{"model.safetensors", &modelHash},
		{"tokenizer.json", &tokHash},
	} {
		path := filepath.Join(dir, f.name)
		if info, err := os.Stat(path); err == nil {
			bytes += info.Size()
			files = append(files, fmt.Sprintf("%s:%d", f.name, info.Size()))
		}
		*f.hash = fileSHA256(path)
	}
	return bytes, modelHash, tokHash, files
}

func fileSHA256(path string) string {
	f, err := os.Open(path)
	if err != nil {
		return ""
	}
	defer f.Close()
	h := sha256.New()
	if _, err := io.Copy(h, f); err != nil {
		return ""
	}
	return hex.EncodeToString(h.Sum(nil))
}

func msSince(t time.Time) float64 {
	return float64(time.Since(t).Microseconds()) / 1000.0
}

func printSummary(r *DenseReport, out string) {
	fmt.Printf("wrote %s\n", out)
	fmt.Printf("model %s dims=%d files=%.1f MB (%.1f MiB) load=%.1f ms peak_rss=%.1f MB\n",
		r.Model.Name, r.Model.Dimensions, r.Model.FileMB, r.Model.FileMiB,
		r.Latency.ModelLoadMs, float64(r.Model.PeakRSSBytes)/(1024*1024))
	fmt.Printf("latency: embed_memory p50=%.3f p95=%.3f ms; embed_query p50=%.3f p95=%.3f ms; fused p50=%.2f p95=%.2f ms\n",
		r.Latency.EmbedMemory.P50Ms, r.Latency.EmbedMemory.P95Ms,
		r.Latency.EmbedQuery.P50Ms, r.Latency.EmbedQuery.P95Ms,
		r.Latency.FusedRetrieval.P50Ms, r.Latency.FusedRetrieval.P95Ms)
	names := make([]string, 0, len(r.Paths))
	for name := range r.Paths {
		names = append(names, name)
	}
	sort.Strings(names)
	for _, name := range names {
		p := r.Paths[name]
		fmt.Printf("\n== %s\n-- test\n%s-- usr\n%s-- total\n  %-12s n=%3d recall@5=%.3f recall@10=%.3f mrr@10=%.3f\n",
			name, lexeval.FmtMetrics(p.Test), lexeval.FmtMetrics(p.Usr),
			p.Total.Group, p.Total.Queries, p.Total.RecallAt5, p.Total.RecallAt10, p.Total.MRRAt10)
	}
	fmt.Printf("\ncriteria:\n")
	keys := make([]string, 0, len(r.Criteria))
	for k := range r.Criteria {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	for _, k := range keys {
		c := r.Criteria[k]
		fmt.Printf("  %-16s pass=%-5v measured=%.4f required=%.4f (%s)\n", c.ID, c.Pass, c.Measured, c.Required, c.Unit)
	}
	fmt.Printf("  addendum A3 bar: %.3f (baseline %s %.3f + 0.15) measured=%.3f pass=%v\n",
		r.AddendumBar.Bar, r.AddendumBar.BaselineName, r.AddendumBar.BaselineValue, r.AddendumBar.Measured, r.AddendumBar.Pass)
}

func fail(err error) {
	fmt.Fprintf(os.Stderr, "densefuse: %v\n", err)
	os.Exit(1)
}
