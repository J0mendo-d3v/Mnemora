package main

import (
	"math"
	"sort"
)

// VectorSet is a flat matrix of L2-normalised embeddings, one row per memory
// id, scanned by brute-force cosine (dot product) at this corpus size. The
// scanbench bank measured a 1000x256 f32 scan at p50 0.33 ms / p95 0.57 ms.
type VectorSet struct {
	ids  []string
	dim  int
	flat []float32
}

// NewVectorSet builds a VectorSet from per-memory vectors.
func NewVectorSet(ids []string, vectors [][]float32) *VectorSet {
	dim := 0
	if len(vectors) > 0 {
		dim = len(vectors[0])
	}
	flat := make([]float32, 0, len(vectors)*dim)
	for _, v := range vectors {
		flat = append(flat, v...)
	}
	return &VectorSet{ids: ids, dim: dim, flat: flat}
}

// Dim is the embedding width.
func (v *VectorSet) Dim() int { return v.dim }

// Len is the number of indexed memories.
func (v *VectorSet) Len() int { return len(v.ids) }

// Scored is one ranked memory with its cosine score.
type Scored struct {
	ID    string  `json:"id"`
	Score float64 `json:"score"`
}

// TopK returns the k highest cosine scores against a normalised query vector.
// Scores are dot products (both sides are L2-normalised); ties break by
// memory id ascending, like every other ranking in the harness.
func (v *VectorSet) TopK(query []float32, k int) []Scored {
	if len(v.ids) == 0 || k <= 0 {
		return nil
	}
	all := make([]Scored, len(v.ids))
	for i, id := range v.ids {
		base := i * v.dim
		var sum float64
		for j := 0; j < v.dim; j++ {
			sum += float64(query[j]) * float64(v.flat[base+j])
		}
		all[i] = Scored{ID: id, Score: sum}
	}
	sort.Slice(all, func(i, j int) bool {
		if all[i].Score != all[j].Score {
			return all[i].Score > all[j].Score
		}
		return all[i].ID < all[j].ID
	})
	if len(all) > k {
		all = all[:k]
	}
	return all
}

// TopIDs is TopK reduced to the ranked ids.
func (v *VectorSet) TopIDs(query []float32, k int) []string {
	scored := v.TopK(query, k)
	ids := make([]string, len(scored))
	for i, s := range scored {
		ids[i] = s.ID
	}
	return ids
}

// normalize returns the L2-normalised copy of v, or v itself when its norm is
// zero (an all-unknown-token text, for example).
func normalize(v []float32) []float32 {
	var sum float64
	for _, x := range v {
		sum += float64(x) * float64(x)
	}
	if sum == 0 {
		return v
	}
	norm := float32(1.0 / math.Sqrt(sum))
	out := make([]float32, len(v))
	for i, x := range v {
		out[i] = x * norm
	}
	return out
}

// percentile returns the value at p of an already sorted slice, using the
// same index rule as the round-1 harness (int((n-1)*p)).
func percentile(sorted []float64, p float64) float64 {
	if len(sorted) == 0 {
		return 0
	}
	idx := int(float64(len(sorted)-1) * p)
	if idx < 0 {
		idx = 0
	}
	if idx >= len(sorted) {
		idx = len(sorted) - 1
	}
	return sorted[idx]
}

// latencyStats summarises a sample of durations in milliseconds.
type latencyStats struct {
	Samples int     `json:"samples"`
	P50Ms   float64 `json:"p50_ms"`
	P95Ms   float64 `json:"p95_ms"`
	MaxMs   float64 `json:"max_ms"`
}

func summarize(samples []float64) latencyStats {
	sorted := append([]float64(nil), samples...)
	sort.Float64s(sorted)
	return latencyStats{
		Samples: len(sorted),
		P50Ms:   percentile(sorted, 0.50),
		P95Ms:   percentile(sorted, 0.95),
		MaxMs:   sorted[len(sorted)-1],
	}
}
