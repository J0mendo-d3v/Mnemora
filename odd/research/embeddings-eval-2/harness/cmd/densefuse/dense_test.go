package main

import (
	"reflect"
	"testing"

	"mnemora-embeddings-eval2/lexeval"
)

// TopK returns the k highest cosine scores in descending order and breaks
// ties by memory id ascending.
func TestTopKOrderAndTieBreak(t *testing.T) {
	ids := []string{"m3", "m1", "m2", "m4"}
	vectors := [][]float32{
		{1, 0}, // m3: score 0.0 against [0,1]
		{0, 1}, // m1: 1.0
		{0, 1}, // m2: 1.0 (tie with m1)
		{1, 0}, // m4: 0.0 (tie with m3)
	}
	set := NewVectorSet(ids, vectors)
	got := set.TopK([]float32{0, 1}, 3)
	want := []Scored{{ID: "m1", Score: 1}, {ID: "m2", Score: 1}, {ID: "m3", Score: 0}}
	if !reflect.DeepEqual(got, want) {
		t.Errorf("TopK = %+v, want %+v", got, want)
	}
	if got := set.TopIDs([]float32{0, 1}, 2); !reflect.DeepEqual(got, []string{"m1", "m2"}) {
		t.Errorf("TopIDs = %v, want [m1 m2]", got)
	}
}

// normalize returns a unit vector and leaves a zero vector untouched.
func TestNormalize(t *testing.T) {
	got := normalize([]float32{3, 4})
	if got[0] < 0.599 || got[0] > 0.601 || got[1] < 0.799 || got[1] > 0.801 {
		t.Errorf("normalize(3,4) = %v, want ~[0.6 0.8]", got)
	}
	if zero := normalize([]float32{0, 0}); zero[0] != 0 || zero[1] != 0 {
		t.Errorf("normalize(zero) = %v, want [0 0]", zero)
	}
}

// The latency summary uses the round-1 percentile rule int((n-1)*p).
func TestSummarizePercentiles(t *testing.T) {
	samples := []float64{5, 1, 4, 2, 3, 6, 7, 8, 9, 10}
	got := summarize(samples)
	if got.Samples != 10 || got.MaxMs != 10 {
		t.Fatalf("summary = %+v", got)
	}
	// sorted = 1..10; idx(0.50)=4 -> 5, idx(0.95)=8 -> 9
	if got.P50Ms != 5 || got.P95Ms != 9 {
		t.Errorf("p50/p95 = %.1f/%.1f, want 5/9", got.P50Ms, got.P95Ms)
	}
}

// buildDensePath separates the usr split from dev and test, and reports the
// no-answer rows of each split.
func TestBuildDensePathSeparatesUsr(t *testing.T) {
	all := []lexeval.Query{
		{ID: "d1", Kind: "paraphrase", Lang: "es", Split: "dev", Expected: []string{"m1"}},
		{ID: "t1", Kind: "paraphrase", Lang: "es", Split: "test", Expected: []string{"m9"}},
		{ID: "t2", Kind: "no_answer", Lang: "es", Split: "test", Expected: nil},
		{ID: "u1", Kind: "paraphrase", Lang: "es", Split: "usr", GroupID: "usr", Expected: []string{"m1"}},
	}
	ranked := map[string][]string{
		"d1": {"m1"},
		"t1": {"m2", "m1"},
		"t2": {"m3"},
		"u1": {"m4"},
	}
	rep := buildDensePath("p", all, ranked, nil)
	if rep.Dev.Overall.Queries != 1 || rep.Dev.Overall.RecallAt5 != 1 {
		t.Errorf("dev = %+v", rep.Dev.Overall)
	}
	if rep.Test.Overall.Queries != 1 || rep.Test.Overall.RecallAt5 != 0 {
		t.Errorf("test = %+v", rep.Test.Overall)
	}
	if len(rep.Test.NoAnswer) != 1 || rep.Test.NoAnswer[0].QueryID != "t2" {
		t.Errorf("test no_answer = %+v", rep.Test.NoAnswer)
	}
	if rep.Usr.Overall.Queries != 1 || rep.Usr.Overall.RecallAt5 != 0 {
		t.Errorf("usr = %+v", rep.Usr.Overall)
	}
	if rep.Total.Queries != 3 || rep.Total.RecallAt5 != 1.0/3.0 {
		t.Errorf("total = %+v", rep.Total)
	}
}
