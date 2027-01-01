package lexeval

import (
	"sort"
)

// RRFK is the reciprocal rank fusion constant fixed by the plan.
const RRFK = 60

// ReciprocalRankFusion fuses two ranked id lists with reciprocal rank fusion:
// each list contributes 1/(k+rank) to every id it holds, ranks are 1-based,
// and ties are broken by memory id ascending.
func ReciprocalRankFusion(a, b []string, limit int) []string {
	if len(a) == 0 && len(b) == 0 {
		return nil
	}
	scores := map[string]float64{}
	add := func(ids []string) {
		for i, id := range ids {
			scores[id] += 1.0 / float64(RRFK+i+1)
		}
	}
	add(a)
	add(b)
	hits := make([]string, 0, len(scores))
	for id := range scores {
		hits = append(hits, id)
	}
	sort.Slice(hits, func(i, j int) bool {
		if scores[hits[i]] != scores[hits[j]] {
			return scores[hits[i]] > scores[hits[j]]
		}
		return hits[i] < hits[j]
	})
	if limit > 0 && len(hits) > limit {
		hits = hits[:limit]
	}
	return hits
}

// ChooseBestLexical picks the winner among the candidate lexical competitors
// using only the dev split: highest recall@5, then recall@10, then name.
func ChooseBestLexical(dev map[string]GroupMetrics, candidates []string) string {
	best := ""
	for _, name := range candidates {
		m := dev[name]
		if best == "" {
			best = name
			continue
		}
		b := dev[best]
		switch {
		case m.RecallAt5 != b.RecallAt5:
			if m.RecallAt5 > b.RecallAt5 {
				best = name
			}
		case m.RecallAt10 != b.RecallAt10:
			if m.RecallAt10 > b.RecallAt10 {
				best = name
			}
		case name < best:
			best = name
		}
	}
	return best
}
