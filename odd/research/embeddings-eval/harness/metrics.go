package main

import (
	"context"
	"fmt"
	"sort"
	"strings"
)

// rrfK is the reciprocal rank fusion constant: the usual 60 makes the first
// few ranks dominate without letting one path erase the other.
const rrfK = 60

// evaluateFTS5 runs the baseline over every query and computes recall@5 and
// MRR@10 per group and overall, plus the no-answer top ranks.
func evaluateFTS5(fts *fts5Index, queries []Query) PathResult {
	ranked := make(map[string][]string, len(queries))
	for _, q := range queries {
		ids, err := fts.search(context.Background(), q.Query, 100)
		if err != nil {
			fail(fmt.Errorf("fts5 query %s: %w", q.ID, err))
		}
		ranked[q.ID] = ids
	}
	res := quality("fts5", queries, ranked)
	res.NoAnswer = []NoAnswerScore{}
	for _, q := range queries {
		if q.Kind != "no_answer" {
			continue
		}
		top := ""
		if ids := ranked[q.ID]; len(ids) > 0 {
			top = ids[0]
		}
		// FTS5 has no comparable score here; its ranking is boolean per
		// query, so the top rank is 1 when it matched and 0 when it did not.
		score := 0.0
		if top != "" {
			score = 1.0
		}
		res.NoAnswer = append(res.NoAnswer, NoAnswerScore{QueryID: q.ID, TopID: top, TopRank: score})
	}
	return res
}

// evaluateVector embeds each query and returns the model alone, the model
// fused with FTS5 by RRF, and the no-answer separation note.
func evaluateVector(embedder Embedder, memories []Memory, vectors [][]float32, queries []Query, fts *fts5Index) (PathResult, PathResult, string, []QueryRanking) {
	ftsRanked := make(map[string][]string, len(queries))
	for _, q := range queries {
		ids, err := fts.search(context.Background(), q.Query, 100)
		if err != nil {
			fail(fmt.Errorf("fts5 query %s: %w", q.ID, err))
		}
		ftsRanked[q.ID] = ids
	}

	aloneRanked := make(map[string][]string, len(queries))
	topScores := make(map[string]float64, len(queries))
	answeredTop := make([]float64, 0, len(queries))
	noAnswerTop := make([]NoAnswerScore, 0, 3)
	for _, q := range queries {
		qv, err := embedder.Embed(q.Query, true)
		if err != nil {
			fail(fmt.Errorf("embed query %s: %w", q.ID, err))
		}
		scores := make([]scored, len(memories))
		for i := range memories {
			scores[i] = scored{ID: memories[i].ID, Score: dot(qv, vectors[i])}
		}
		sort.Slice(scores, func(i, j int) bool {
			if scores[i].Score != scores[j].Score {
				return scores[i].Score > scores[j].Score
			}
			return scores[i].ID < scores[j].ID
		})
		ids := make([]string, len(scores))
		for i, s := range scores {
			ids[i] = s.ID
		}
		aloneRanked[q.ID] = ids
		if len(scores) > 0 {
			topScores[q.ID] = scores[0].Score
			if q.Kind == "no_answer" {
				noAnswerTop = append(noAnswerTop, NoAnswerScore{QueryID: q.ID, TopID: scores[0].ID, TopRank: scores[0].Score})
			} else {
				answeredTop = append(answeredTop, scores[0].Score)
			}
		}
	}

	alone := quality("model_alone", queries, aloneRanked)
	alone.NoAnswer = noAnswerTop

	// Fuse every query with RRF using the FTS5 ranking and the model ranking.
	fusedRanked := make(map[string][]string, len(queries))
	perQuery := make([]QueryRanking, 0, len(queries))
	for _, q := range queries {
		fused := rrf(ftsRanked[q.ID], aloneRanked[q.ID])
		fusedRanked[q.ID] = fused
		perQuery = append(perQuery, QueryRanking{
			ID: q.ID, Kind: q.Kind, Group: q.Group(), Query: q.Query, Expected: q.Expected,
			FTSTop:   topN(ftsRanked[q.ID], 5),
			AloneTop: topN(aloneRanked[q.ID], 5),
			FusedTop: topN(fused, 5),
		})
	}
	fused := quality("fused_rrf", queries, fusedRanked)

	return alone, fused, separationNote(answeredTop, noAnswerTop), perQuery
}

// QueryRanking is the per-query evidence behind the aggregate metrics.
type QueryRanking struct {
	ID       string   `json:"id"`
	Kind     string   `json:"kind"`
	Group    string   `json:"group"`
	Query    string   `json:"query"`
	Expected []string `json:"expected"`
	FTSTop   []string `json:"fts5_top5"`
	AloneTop []string `json:"model_alone_top5"`
	FusedTop []string `json:"fused_top5"`
}

func topN(ids []string, n int) []string {
	if len(ids) < n {
		n = len(ids)
	}
	return ids[:n]
}

type scored struct {
	ID    string
	Score float64
}

// rrf merges two ranked id lists with reciprocal rank fusion and returns the
// merged order, highest score first, deterministic on ties.
func rrf(a, b []string) []string {
	acc := map[string]float64{}
	order := []string{}
	add := func(ids []string) {
		for i, id := range ids {
			if _, seen := acc[id]; !seen {
				order = append(order, id)
			}
			acc[id] += 1.0 / float64(rrfK+i+1)
		}
	}
	add(a)
	add(b)
	sort.SliceStable(order, func(i, j int) bool {
		if acc[order[i]] != acc[order[j]] {
			return acc[order[i]] > acc[order[j]]
		}
		return order[i] < order[j]
	})
	return order
}

func dot(a, b []float32) float64 {
	n := len(a)
	if len(b) < n {
		n = len(b)
	}
	var s float64
	for i := 0; i < n; i++ {
		s += float64(a[i]) * float64(b[i])
	}
	return s
}

// quality computes recall@5 and MRR@10 per group and overall.
func quality(name string, queries []Query, ranked map[string][]string) PathResult {
	type acc struct {
		n      int
		recall int
		mrr    float64
	}
	groups := map[string]*acc{}
	overall := &acc{}
	for _, q := range queries {
		if len(q.Expected) == 0 {
			continue
		}
		g := q.Group()
		if groups[g] == nil {
			groups[g] = &acc{}
		}
		ids := ranked[q.ID]
		hit := false
		first := 0
		for i, id := range ids {
			if contains(q.Expected, id) {
				if !hit {
					first = i + 1
					hit = true
				}
				if i < 5 {
					break
				}
			}
		}
		recall := 0
		if first > 0 && first <= 5 {
			recall = 1
		}
		mrr := 0.0
		if first > 0 && first <= 10 {
			mrr = 1.0 / float64(first)
		}
		for _, a := range []*acc{groups[g], overall} {
			a.n++
			a.recall += recall
			a.mrr += mrr
		}
	}
	res := PathResult{Path: name}
	for _, g := range []string{"spanish", "english", "identifiers"} {
		if a := groups[g]; a != nil && a.n > 0 {
			res.Groups = append(res.Groups, GroupMetrics{
				Group: g, Queries: a.n,
				RecallAt5: float64(a.recall) / float64(a.n),
				MRRAt10:   a.mrr / float64(a.n),
			})
		}
	}
	res.Overall = []GroupMetrics{{
		Group: "overall", Queries: overall.n,
		RecallAt5: float64(overall.recall) / float64(overall.n),
		MRRAt10:   overall.mrr / float64(overall.n),
	}}
	return res
}

func contains(list []string, v string) bool {
	for _, s := range list {
		if s == v {
			return true
		}
	}
	return false
}

// separationNote reports whether a single threshold separates the no-answer
// queries from every answered query's top score.
func separationNote(answered []float64, noAnswer []NoAnswerScore) string {
	if len(noAnswer) == 0 {
		return "no no-answer queries in the corpus"
	}
	maxNo := -1.0
	noText := make([]string, 0, len(noAnswer))
	for _, n := range noAnswer {
		if n.TopRank > maxNo {
			maxNo = n.TopRank
		}
		noText = append(noText, fmt.Sprintf("%s=%.4f(%s)", n.QueryID, n.TopRank, n.TopID))
	}
	minAnswered := 1.0
	if len(answered) > 0 {
		minAnswered = answered[0]
		for _, s := range answered {
			if s < minAnswered {
				minAnswered = s
			}
		}
	}
	verdict := "no single cosine threshold separates the no-answer queries from all answered ones"
	if maxNo < minAnswered {
		verdict = fmt.Sprintf("a threshold between %.4f and %.4f separates the no-answer queries from all answered ones", maxNo, minAnswered)
	}
	return "no-answer top scores: " + strings.Join(noText, ", ") +
		fmt.Sprintf("; lowest answered top score: %.4f; %s", minAnswered, verdict)
}
