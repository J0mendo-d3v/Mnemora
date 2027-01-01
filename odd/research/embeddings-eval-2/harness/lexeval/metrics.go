package lexeval

import (
	"fmt"
	"sort"
)

// GroupMetrics is the quality of one retrieval path on one group of one split.
type GroupMetrics struct {
	Group      string  `json:"group"`
	Queries    int     `json:"queries"`
	RecallAt5  float64 `json:"recall_at_5"`
	RecallAt10 float64 `json:"recall_at_10"`
	MRRAt10    float64 `json:"mrr_at_10"`
}

// SplitResult is one retrieval path on one split (dev or test).
type SplitResult struct {
	Split     string                  `json:"split"`
	Groups    []GroupMetrics          `json:"groups"`
	ByKind    map[string]GroupMetrics `json:"by_kind"`
	Overall   GroupMetrics            `json:"overall"`
	Paraphr   GroupMetrics            `json:"paraphrase"`
	NoAnswer  []NoAnswerRow           `json:"no_answer"`
	Top5First []string                `json:"-"`
}

// NoAnswerRow records what a lexical path returned for a query that has no
// answer in the corpus.
type NoAnswerRow struct {
	QueryID    string   `json:"query_id"`
	Split      string   `json:"split"`
	Returned   int      `json:"returned"`
	TopIDs     []string `json:"top_ids"`
	AnyMatched bool     `json:"any_matched"`
}

// PathReport is one retrieval path over both splits.
type PathReport struct {
	Path  string       `json:"path"`
	Dev   SplitResult  `json:"dev"`
	Test  SplitResult  `json:"test"`
	Total GroupMetrics `json:"total"`
	Notes []string     `json:"notes,omitempty"`
}

// Report is the whole measured result of the lexical baselines.
type Report struct {
	GeneratedAt string                `json:"generated_at"`
	Machine     string                `json:"machine"`
	CPU         string                `json:"cpu"`
	Cores       int                   `json:"cores"`
	Corpus      CorpusStats           `json:"corpus"`
	Paths       map[string]PathReport `json:"paths"`
	// LexicalHybrid is the pair chosen on dev between the stemmed and the
	// trigram competitor; it names the path that is "the lexical hybrid".
	LexicalHybrid string `json:"lexical_hybrid,omitempty"`
}

// Quality computes recall@5, recall@10 and MRR@10 for a set of queries over a
// ranking. A query counts as a hit when any of its expected ids appears in
// the first k positions; MRR@10 uses the first expected id found in the top 10.
func Quality(name string, queries []Query, ranked map[string][]string) SplitResult {
	type acc struct {
		n   int
		r5  int
		r10 int
		mrr float64
	}
	groups := map[string]*acc{}
	kinds := map[string]*acc{}
	overall := &acc{}
	paraphr := &acc{}
	for _, q := range queries {
		if len(q.Expected) == 0 {
			continue
		}
		ids := ranked[q.ID]
		pos := 0
		for i, id := range ids {
			if Contains(q.Expected, id) {
				pos = i + 1
				break
			}
		}
		r5, r10, mrr := 0, 0, 0.0
		if pos > 0 && pos <= 5 {
			r5 = 1
		}
		if pos > 0 && pos <= 10 {
			r10 = 1
			mrr = 1.0 / float64(pos)
		}
		g := q.Group()
		if groups[g] == nil {
			groups[g] = &acc{}
		}
		for _, a := range []*acc{groups[g], overall} {
			a.n++
			a.r5 += r5
			a.r10 += r10
			a.mrr += mrr
		}
		kind := kinds[q.Kind]
		if kind == nil {
			kind = &acc{}
			kinds[q.Kind] = kind
		}
		kind.n++
		kind.r5 += r5
		kind.r10 += r10
		kind.mrr += mrr
		if q.Kind == "paraphrase" {
			paraphr.n++
			paraphr.r5 += r5
			paraphr.r10 += r10
			paraphr.mrr += mrr
		}
	}
	res := SplitResult{}
	for _, g := range []string{"spanish", "english", "identifiers", "mixed", "usr"} {
		if a := groups[g]; a != nil && a.n > 0 {
			res.Groups = append(res.Groups, GroupMetricsOf(g, a.n, a.r5, a.r10, a.mrr))
		}
	}
	res.ByKind = map[string]GroupMetrics{}
	for k, a := range kinds {
		res.ByKind[k] = GroupMetricsOf(k, a.n, a.r5, a.r10, a.mrr)
	}
	res.Overall = GroupMetricsOf("overall", overall.n, overall.r5, overall.r10, overall.mrr)
	res.Paraphr = GroupMetricsOf("paraphrase", paraphr.n, paraphr.r5, paraphr.r10, paraphr.mrr)
	return res
}

// GroupMetricsOf builds one metrics row from accumulated counts.
func GroupMetricsOf(name string, n, r5, r10 int, mrr float64) GroupMetrics {
	if n == 0 {
		return GroupMetrics{Group: name}
	}
	return GroupMetrics{
		Group:      name,
		Queries:    n,
		RecallAt5:  float64(r5) / float64(n),
		RecallAt10: float64(r10) / float64(n),
		MRRAt10:    mrr / float64(n),
	}
}

// SplitOf filters queries by split; an empty split returns all.
func SplitOf(queries []Query, split string) []Query {
	var out []Query
	for _, q := range queries {
		if split == "" || q.Split == split {
			out = append(out, q)
		}
	}
	return out
}

// NoAnswerRows reports how many memories each no-answer query matched.
func NoAnswerRows(queries []Query, ranked map[string][]string) []NoAnswerRow {
	var rows []NoAnswerRow
	for _, q := range queries {
		if q.Kind != "no_answer" {
			continue
		}
		ids := ranked[q.ID]
		top := ids
		if len(top) > 5 {
			top = top[:5]
		}
		rows = append(rows, NoAnswerRow{
			QueryID:    q.ID,
			Split:      q.Split,
			Returned:   len(ids),
			TopIDs:     append([]string{}, top...),
			AnyMatched: len(ids) > 0,
		})
	}
	return rows
}

// EvaluateRanked builds the path report from rankings already computed per
// query id.
func EvaluateRanked(name string, queries []Query, ranked map[string][]string) PathReport {
	rep := PathReport{Path: name}
	rep.Dev = Quality(name, SplitOf(queries, "dev"), ranked)
	rep.Dev.Split = "dev"
	rep.Dev.NoAnswer = NoAnswerRows(SplitOf(queries, "dev"), ranked)
	rep.Test = Quality(name, SplitOf(queries, "test"), ranked)
	rep.Test.Split = "test"
	rep.Test.NoAnswer = NoAnswerRows(SplitOf(queries, "test"), ranked)
	rep.Total = Quality(name, queries, ranked).Overall
	return rep
}

// Contains reports whether list holds v.
func Contains(list []string, v string) bool {
	for _, s := range list {
		if s == v {
			return true
		}
	}
	return false
}

// FmtMetrics renders one SplitResult as a compact text table row set.
func FmtMetrics(sr SplitResult) string {
	lines := ""
	for _, g := range append(sr.Groups, sr.Overall, sr.Paraphr) {
		lines += fmt.Sprintf("  %-12s n=%3d recall@5=%.3f recall@10=%.3f mrr@10=%.3f\n",
			g.Group, g.Queries, g.RecallAt5, g.RecallAt10, g.MRRAt10)
	}
	return lines
}

// SortedKeys returns the map keys in order, for deterministic output.
func SortedKeys(m map[string]PathReport) []string {
	keys := make([]string, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	return keys
}
