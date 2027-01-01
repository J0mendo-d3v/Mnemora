package lexeval

import (
	"math"
	"sort"
	"strings"
	"unicode"
)

// BM25Index is a plain Okapi BM25 over the same text FTS5 holds, as a
// cross-check of the OR-bm25 baseline that does not depend on SQLite's bm25
// weighting or on FTS5's tokenizer beyond the same rules: lowercase, split on
// non alphanumeric, drop accents. k1=1.2 and b=0.75 are the FTS5 defaults.
type BM25Index struct {
	docs   []bm25Doc
	df     map[string]int
	idf    map[string]float64
	avgLen float64
}

type bm25Doc struct {
	id     string
	terms  map[string]int
	length int
}

const (
	bm25K1 = 1.2
	bm25B  = 0.75
)

// BuildBM25Index builds the pure-Go BM25 index over the full content.
func BuildBM25Index(memories []Memory) *BM25Index {
	idx := &BM25Index{df: map[string]int{}, idf: map[string]float64{}}
	totalLen := 0
	for _, m := range memories {
		terms := bm25Terms(m.RetrievalCue + " \n " + m.Content)
		d := bm25Doc{id: m.ID, terms: map[string]int{}, length: 0}
		for _, t := range terms {
			d.terms[t]++
			d.length++
		}
		for t := range d.terms {
			idx.df[t]++
		}
		totalLen += d.length
		idx.docs = append(idx.docs, d)
	}
	n := float64(len(idx.docs))
	if n > 0 {
		idx.avgLen = float64(totalLen) / n
	}
	for t, df := range idx.df {
		idx.idf[t] = math.Log((n - float64(df) + 0.5) / (float64(df) + 0.5))
	}
	return idx
}

// Search ranks memories by BM25 over the query terms. Only documents sharing
// at least one term are returned, in descending score with ties by id.
func (b *BM25Index) Search(query string, limit int) []string {
	qterms := bm25Terms(query)
	if len(qterms) == 0 {
		return nil
	}
	seen := map[string]bool{}
	unique := make([]string, 0, len(qterms))
	for _, t := range qterms {
		if !seen[t] {
			seen[t] = true
			unique = append(unique, t)
		}
	}
	type hit struct {
		id    string
		score float64
	}
	var hits []hit
	for _, d := range b.docs {
		var score float64
		for _, t := range unique {
			tf := d.terms[t]
			if tf == 0 {
				continue
			}
			denom := float64(tf) + bm25K1*(1-bm25B+bm25B*float64(d.length)/b.avgLen)
			score += b.idf[t] * (float64(tf) * (bm25K1 + 1)) / denom
		}
		if score > 0 {
			hits = append(hits, hit{id: d.id, score: score})
		}
	}
	sort.Slice(hits, func(i, j int) bool {
		if hits[i].score != hits[j].score {
			return hits[i].score > hits[j].score
		}
		return hits[i].id < hits[j].id
	})
	if limit > 0 && len(hits) > limit {
		hits = hits[:limit]
	}
	out := make([]string, len(hits))
	for i, h := range hits {
		out[i] = h.id
	}
	return out
}

// bm25Terms lowercases, strips diacritics (the same intent as unicode61
// remove_diacritics 2) and splits on anything that is not a letter or digit.
func bm25Terms(text string) []string {
	var out []string
	var cur strings.Builder
	flush := func() {
		if cur.Len() > 0 {
			out = append(out, cur.String())
			cur.Reset()
		}
	}
	for _, r := range strings.ToLower(text) {
		if unicode.IsLetter(r) || unicode.IsDigit(r) {
			cur.WriteRune(FoldAccent(r))
			continue
		}
		flush()
	}
	flush()
	return out
}

// FoldAccent maps the Latin-1 accented letters the corpus uses to their base
// letter. It is deliberately small: the corpus is Spanish and English.
func FoldAccent(r rune) rune {
	switch r {
	case 'á', 'à', 'ä', 'â', 'ã', 'å':
		return 'a'
	case 'é', 'è', 'ë', 'ê':
		return 'e'
	case 'í', 'ì', 'ï', 'î':
		return 'i'
	case 'ó', 'ò', 'ö', 'ô', 'õ':
		return 'o'
	case 'ú', 'ù', 'ü', 'û':
		return 'u'
	case 'ñ':
		return 'n'
	case 'ç':
		return 'c'
	}
	return r
}
