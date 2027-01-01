// Command harness runs the fair lexical baselines of round 2 and the lexical
// competitors of addendum 1 (2026-12-30) over the corpus in ../data: Mnemora's
// FTS5 conjunction query, the same FTS5 table queried with OR between quoted
// tokens ranked by bm25, a plain Go Okapi BM25 over the same text, FTS5 with
// Spanish/English stemming and OR ranked by bm25, FTS5 with the trigram
// tokenizer and OR ranked by bm25, and the reciprocal-rank fusion of the OR
// baseline with the best of the two.
//
// It reads JSONL files and writes a JSON report; it never writes inside the
// repository. Scratch SQLite files live in the system temp directory.
//
// Usage:
//
//	go run . -data ../data -out ../data/lexical-report.json -dump ../data/lexical-dump.json
package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"time"
)

const rankLimit = 100

func main() {
	data := flag.String("data", "", "directory holding memories.jsonl and queries.jsonl")
	out := flag.String("out", "", "path of the JSON report to write")
	dump := flag.String("dump", "", "optional path to write the per-query top-5 of every path")
	flag.Parse()
	if *data == "" || *out == "" {
		fmt.Fprintln(os.Stderr, "harness: -data and -out are required")
		os.Exit(2)
	}
	ctx := context.Background()
	memories, err := readMemories(filepath.Join(*data, "memories.jsonl"))
	if err != nil {
		fail(err)
	}
	queries, err := readQueries(filepath.Join(*data, "queries.jsonl"))
	if err != nil {
		fail(err)
	}
	if err := checkConsistency(memories, queries); err != nil {
		fail(fmt.Errorf("corpus consistency: %w", err))
	}

	fts, err := buildFTS5Index(ctx, memories)
	if err != nil {
		fail(fmt.Errorf("fts5 index: %w", err))
	}
	defer fts.Close()
	idx := buildBM25Index(memories)

	stem, err := buildStemIndex(ctx, memories)
	if err != nil {
		fail(fmt.Errorf("stemmed fts5 index: %w", err))
	}
	defer stem.Close()
	trigram, err := buildTrigramIndex(ctx, memories, true)
	if err != nil {
		fail(fmt.Errorf("trigram fts5 index: %w", err))
	}
	defer trigram.Close()
	trigramPlain, err := buildTrigramIndex(ctx, memories, false)
	if err != nil {
		fail(fmt.Errorf("plain trigram fts5 index: %w", err))
	}
	defer trigramPlain.Close()

	// rank returns the ranked ids of one path for one query, up to limit.
	type rankFunc func(q string, limit int) ([]string, error)
	ranks := map[string]rankFunc{
		"fts5_conjunction": func(q string, limit int) ([]string, error) {
			return fts.SearchConjunction(ctx, q, limit)
		},
		"fts5_or_bm25": func(q string, limit int) ([]string, error) {
			return fts.SearchOR(ctx, q, limit)
		},
		"go_bm25_full_content": func(q string, limit int) ([]string, error) {
			return idx.Search(q, limit), nil
		},
		"fts5_stem_bm25": func(q string, limit int) ([]string, error) {
			return stem.Search(ctx, "memory_stem", buildStemExpression(q), limit)
		},
		"fts5_trigram_bm25": func(q string, limit int) ([]string, error) {
			return trigram.Search(ctx, "memory_trigram", buildFTSExpression(q, " OR "), limit)
		},
		"fts5_trigram_plain_bm25": func(q string, limit int) ([]string, error) {
			return trigramPlain.Search(ctx, "memory_trigram", buildFTSExpression(q, " OR "), limit)
		},
	}

	// Ranking of every query on every independent path first, so the fused
	// paths can reuse them.
	ranked := make(map[string]map[string][]string, len(ranks))
	for name, fn := range ranks {
		perQuery := make(map[string][]string, len(queries))
		for _, q := range queries {
			ids, err := fn(q.Query, rankLimit)
			if err != nil {
				fail(fmt.Errorf("%s query %s %q: %w", name, q.ID, q.Query, err))
			}
			perQuery[q.ID] = ids
		}
		ranked[name] = perQuery
	}

	// Lexical hybrid: RRF (k = 60) of the OR baseline with a lexical
	// competitor. Both pre-registered pairs are reported; the designated
	// "lexical hybrid" is the pair whose competitor wins in dev.
	fuse := func(other string) map[string][]string {
		perQuery := make(map[string][]string, len(queries))
		for _, q := range queries {
			perQuery[q.ID] = reciprocalRankFusion(ranked["fts5_or_bm25"][q.ID], ranked[other][q.ID], rankLimit)
		}
		return perQuery
	}
	ranked["lexical_hybrid_stem"] = fuse("fts5_stem_bm25")
	ranked["lexical_hybrid_trigram"] = fuse("fts5_trigram_bm25")

	report := Report{
		GeneratedAt: time.Now().UTC().Format(time.RFC3339),
		Machine:     runtime.GOOS + "/" + runtime.GOARCH,
		CPU:         cpuModel(),
		Cores:       runtime.NumCPU(),
		Corpus:      corpusStats(memories, queries),
		Paths:       map[string]PathReport{},
	}
	notes := map[string][]string{
		"fts5_stem_bm25": {
			"OR between quoted tokens, unicode61 remove_diacritics 2 tokenchars '_', ORDER BY bm25",
			"document and query stemmed with github.com/kljensen/snowball v0.10.0 (MIT): memory language es/en, mixed and queries both stemmers, code tokens kept whole",
		},
		"fts5_trigram_bm25": {
			"OR between quoted tokens, tokenize 'trigram remove_diacritics 1', ORDER BY bm25, no stemmer",
		},
		"fts5_trigram_plain_bm25": {
			"OR between quoted tokens, tokenize 'trigram' (diacritics kept), ORDER BY bm25, no stemmer",
		},
		"lexical_hybrid_stem": {
			"RRF k=60 of fts5_or_bm25 and fts5_stem_bm25, 1-based ranks over top 100, ties by memory_id",
		},
		"lexical_hybrid_trigram": {
			"RRF k=60 of fts5_or_bm25 and fts5_trigram_bm25, 1-based ranks over top 100, ties by memory_id",
		},
	}
	for name, perQuery := range ranked {
		rep := evaluateRanked(name, queries, perQuery)
		rep.Notes = notes[name]
		report.Paths[name] = rep
	}

	// The designated lexical hybrid is chosen on dev only: best of the two
	// stemmed/trigram competitors by dev recall@5, then recall@10, then name.
	devOverall := map[string]GroupMetrics{
		"fts5_stem_bm25":    report.Paths["fts5_stem_bm25"].Dev.Overall,
		"fts5_trigram_bm25": report.Paths["fts5_trigram_bm25"].Dev.Overall,
	}
	best := chooseBestLexical(devOverall, []string{"fts5_stem_bm25", "fts5_trigram_bm25"})
	designated := "lexical_hybrid_stem"
	if best == "fts5_trigram_bm25" {
		designated = "lexical_hybrid_trigram"
	}
	report.LexicalHybrid = designated

	if *dump != "" {
		perQuery := map[string]map[string][]string{}
		for name, idsByQuery := range ranked {
			perQuery[name] = map[string][]string{}
			for _, q := range queries {
				ids := idsByQuery[q.ID]
				if len(ids) > 5 {
					ids = ids[:5]
				}
				perQuery[name][q.ID] = append([]string{}, ids...)
			}
		}
		d, err := json.MarshalIndent(perQuery, "", "  ")
		if err != nil {
			fail(err)
		}
		if err := os.WriteFile(*dump, append(d, '\n'), 0o644); err != nil {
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

	fmt.Printf("wrote %s\n", *out)
	fmt.Printf("corpus: %d memories (%d derived, %d written), %d queries (dev=%d test=%d)\n",
		report.Corpus.Memories, report.Corpus.Derived, report.Corpus.Written,
		report.Corpus.Queries, report.Corpus.BySplit["dev"], report.Corpus.BySplit["test"])
	fmt.Printf("lexical hybrid designated on dev: %s (best of A/B: %s)\n", designated, best)
	for _, name := range sortedKeys(report.Paths) {
		p := report.Paths[name]
		fmt.Printf("\n== %s\n-- dev\n%s-- test\n%s-- total\n  %-12s n=%3d recall@5=%.3f recall@10=%.3f mrr@10=%.3f\n",
			name, fmtMetrics(p.Dev), fmtMetrics(p.Test),
			p.Total.Group, p.Total.Queries, p.Total.RecallAt5, p.Total.RecallAt10, p.Total.MRRAt10)
		for _, row := range append(p.Dev.NoAnswer, p.Test.NoAnswer...) {
			fmt.Printf("  no_answer %s (%s): returned=%d top=%v\n", row.QueryID, row.Split, row.Returned, row.TopIDs)
		}
	}
}

func fail(err error) {
	fmt.Fprintf(os.Stderr, "harness: %v\n", err)
	os.Exit(1)
}
