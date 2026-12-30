// Command harness runs the fair lexical baselines of round 2 over the corpus
// in ../data: Mnemora's FTS5 conjunction query, the same FTS5 table queried
// with OR between quoted tokens ranked by bm25, and a plain Go Okapi BM25 over
// the same text (with the whole content, not only its first 300 characters).
//
// It reads JSONL files and writes a JSON report; it never writes inside the
// repository. Scratch SQLite files live in the system temp directory.
//
// Usage:
//
//	go run . -data ../data -out ../data/baseline-report.json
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
	defer fts.close()
	idx := buildBM25Index(memories)

	report := Report{
		GeneratedAt: time.Now().UTC().Format(time.RFC3339),
		Machine:     runtime.GOOS + "/" + runtime.GOARCH,
		CPU:         cpuModel(),
		Cores:       runtime.NumCPU(),
		Corpus:      corpusStats(memories, queries),
		Paths:       map[string]PathReport{},
	}

	report.Paths["fts5_conjunction"] = evaluatePath("fts5_conjunction",
		queries,
		func(q string, limit int) []string {
			ids, err := fts.searchConjunction(ctx, q, limit)
			if err != nil {
				fail(fmt.Errorf("fts5 conjunction query %q: %w", q, err))
			}
			return ids
		}, rankLimit)

	report.Paths["fts5_or_bm25"] = evaluatePath("fts5_or_bm25",
		queries,
		func(q string, limit int) []string {
			ids, err := fts.searchOR(ctx, q, limit)
			if err != nil {
				fail(fmt.Errorf("fts5 OR query %q: %w", q, err))
			}
			return ids
		}, rankLimit)

	report.Paths["go_bm25_full_content"] = evaluatePath("go_bm25_full_content",
		queries,
		func(q string, limit int) []string { return idx.search(q, limit) }, rankLimit)

	if *dump != "" {
		perQuery := map[string]map[string][]string{}
		for name, rep := range report.Paths {
			perQuery[name] = map[string][]string{}
			_ = rep
		}
		for _, q := range queries {
			for name, fn := range map[string]func() []string{
				"fts5_conjunction": func() []string {
					ids, _ := fts.searchConjunction(ctx, q.Query, rankLimit)
					return ids
				},
				"fts5_or_bm25": func() []string {
					ids, _ := fts.searchOR(ctx, q.Query, rankLimit)
					return ids
				},
				"go_bm25_full_content": func() []string { return idx.search(q.Query, rankLimit) },
			} {
				ids := fn()
				if len(ids) > 5 {
					ids = ids[:5]
				}
				perQuery[name][q.ID] = ids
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
