package main

import (
	"reflect"
	"testing"
)

// Reciprocal rank fusion with k = 60: 1/(60+rank), 1-based, ties by id.
func TestReciprocalRankFusion(t *testing.T) {
	a := []string{"m2", "m1", "m3"}
	b := []string{"m1", "m4"}
	got := reciprocalRankFusion(a, b, 100)
	// m1: 1/62 + 1/61, m2: 1/61, m4: 1/62, m3: 1/63
	want := []string{"m1", "m2", "m4", "m3"}
	if !reflect.DeepEqual(got, want) {
		t.Errorf("reciprocalRankFusion = %v, want %v", got, want)
	}
}

// Equal scores break ties by memory id ascending, and the limit truncates.
func TestReciprocalRankFusionTieAndLimit(t *testing.T) {
	got := reciprocalRankFusion([]string{"b", "a"}, []string{"a", "b"}, 100)
	if !reflect.DeepEqual(got, []string{"a", "b"}) {
		t.Errorf("tie break = %v, want [a b]", got)
	}
	if got := reciprocalRankFusion([]string{"a", "b", "c"}, nil, 2); !reflect.DeepEqual(got, []string{"a", "b"}) {
		t.Errorf("limit = %v, want [a b]", got)
	}
	if got := reciprocalRankFusion(nil, nil, 100); got != nil {
		t.Errorf("empty fusion = %v, want nil", got)
	}
}

// Choosing the best of A and B happens in dev only, by recall@5 then
// recall@10, then by name.
func TestChooseByDev(t *testing.T) {
	metrics := map[string]GroupMetrics{
		"fts5_stem_bm25":    {Group: "overall", RecallAt5: 0.80, RecallAt10: 0.84},
		"fts5_trigram_bm25": {Group: "overall", RecallAt5: 0.80, RecallAt10: 0.88},
	}
	if got := chooseBestLexical(metrics, []string{"fts5_stem_bm25", "fts5_trigram_bm25"}); got != "fts5_trigram_bm25" {
		t.Errorf("chooseBestLexical = %q, want fts5_trigram_bm25", got)
	}
	metrics["fts5_trigram_bm25"] = GroupMetrics{Group: "overall", RecallAt5: 0.70, RecallAt10: 0.90}
	if got := chooseBestLexical(metrics, []string{"fts5_stem_bm25", "fts5_trigram_bm25"}); got != "fts5_stem_bm25" {
		t.Errorf("chooseBestLexical = %q, want fts5_stem_bm25", got)
	}
	metrics["fts5_trigram_bm25"] = GroupMetrics{Group: "overall", RecallAt5: 0.80, RecallAt10: 0.84}
	if got := chooseBestLexical(metrics, []string{"fts5_trigram_bm25", "fts5_stem_bm25"}); got != "fts5_stem_bm25" {
		t.Errorf("chooseBestLexical tie = %q, want alphabetical fts5_stem_bm25", got)
	}
}
