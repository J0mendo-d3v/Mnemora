package lexeval

import "testing"

// Quality counts a hit in the top 5, top 10 and MRR@10 exactly as the plan
// defines: recall@5, recall@10 and 1/rank of the first expected id.
func TestQualityMetrics(t *testing.T) {
	queries := []Query{
		{ID: "q1", Kind: "paraphrase", Lang: "es", Split: "test", Expected: []string{"m3"}},
		{ID: "q2", Kind: "paraphrase", Lang: "es", Split: "test", Expected: []string{"m1"}},
		{ID: "q3", Kind: "identifier_exact", Lang: "code", Split: "test", Expected: []string{"m9"}},
		{ID: "q4", Kind: "mixed_identifier", Lang: "mixed", Split: "test", Expected: []string{"m7"}},
		{ID: "q5", Kind: "no_answer", Lang: "es", Split: "test", Expected: nil},
	}
	ranked := map[string][]string{
		"q1": {"m1", "m2", "m3"},                   // rank 3 -> r5=1, r10=1, mrr=1/3
		"q2": {"m0", "m0", "m0", "m0", "m0", "m1"}, // rank 6 -> r5=0, r10=1, mrr=1/6
		"q3": {"m1", "m2"},                         // miss
		"q4": {"m7", "m1"},                         // rank 1 -> r5=1, r10=1, mrr=1
		"q5": {"m1"},
	}
	res := Quality("test", queries, ranked)
	if res.Overall.Queries != 4 {
		t.Fatalf("overall queries = %d, want 4", res.Overall.Queries)
	}
	wantR5 := 2.0 / 4.0
	wantR10 := 3.0 / 4.0
	wantMRR := (1.0/3.0 + 1.0/6.0 + 0 + 1.0) / 4.0
	if res.Overall.RecallAt5 != wantR5 || res.Overall.RecallAt10 != wantR10 {
		t.Errorf("overall r5/r10 = %.4f/%.4f, want %.4f/%.4f", res.Overall.RecallAt5, res.Overall.RecallAt10, wantR5, wantR10)
	}
	if diff := res.Overall.MRRAt10 - wantMRR; diff > 1e-12 || diff < -1e-12 {
		t.Errorf("overall mrr = %.6f, want %.6f", res.Overall.MRRAt10, wantMRR)
	}
	if res.Paraphr.Queries != 2 || res.Paraphr.RecallAt5 != 0.5 || res.Paraphr.RecallAt10 != 1.0 {
		t.Errorf("paraphrase = %+v", res.Paraphr)
	}
	if res.ByKind["paraphrase"].Queries != 2 {
		t.Errorf("by_kind paraphrase = %+v", res.ByKind["paraphrase"])
	}
}

// A query of the usr group is reported under its own group, never under a
// language bucket.
func TestUsrGroupIsSeparate(t *testing.T) {
	queries := []Query{
		{ID: "u1", Kind: "paraphrase", Lang: "es", Split: "usr", GroupID: "usr", Expected: []string{"m1"}},
	}
	res := Quality("usr", queries, map[string][]string{"u1": {"m1"}})
	if len(res.Groups) != 1 || res.Groups[0].Group != "usr" {
		t.Errorf("usr groups = %+v, want one usr row", res.Groups)
	}
	if res.Overall.Queries != 1 || res.Overall.RecallAt5 != 1 {
		t.Errorf("usr overall = %+v", res.Overall)
	}
}

// Verdict thresholds of the pre-registered criteria (plan section 5): a loss
// of at most 0.05 is a pass, anything above it is a fail.
func TestVerdictThresholds(t *testing.T) {
	if v := LossVerdict(0.938, 0.888); v.Pass != true {
		t.Errorf("loss exactly 0.05 should pass: %+v", v)
	}
	if v := LossVerdict(0.938, 0.887); v.Pass != false {
		t.Errorf("loss above 0.05 should fail: %+v", v)
	}
	if v := GainVerdict(0.533, 0.683, 0.15); v.Pass != true {
		t.Errorf("gain exactly 0.15 should pass: %+v", v)
	}
	if v := GainVerdict(0.533, 0.682, 0.15); v.Pass != false {
		t.Errorf("gain below 0.15 should fail: %+v", v)
	}
}
