package app

import (
	"context"
	"fmt"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// denseTraverseBudget is the explicit, conservative time bound of a traversal
// over the dense fixture of TestTTRDenseGraphTraversalIsBoundedAndCapped. The
// walk is bounded by the reachable memories times the depth cap, so a clique
// of 120 memories finishes in a few hundred milliseconds; the 5s bound leaves
// ample margin for a slow or loaded machine while the path explosion of the
// simple-path walk (tens of seconds over the same fixture) cannot pass.
const denseTraverseBudget = 5 * time.Second

// seedDenseClique stores n active memories of one project and connects every
// unordered pair with a relates_to relation, so every memory is a hub whose
// neighbours have the same degree as itself. The relations are inserted in one
// transaction through the real InsertRelation path.
func seedDenseClique(t *testing.T, h *t5, n int) []domain.ID {
	t.Helper()
	projectID := seedProjectForSearch(t, h, "dense-project")
	ids := make([]domain.ID, 0, n)
	for i := 0; i < n; i++ {
		ids = append(ids, seedSearchMemory(t, h, projectID, domain.ScopeProject,
			fmt.Sprintf("Nodo denso numero %d del grafo de conocimiento.", i)))
	}
	now := h.deps.Clock.Now().UTC()
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		seq := 0
		for i := 0; i < n; i++ {
			for j := i + 1; j < n; j++ {
				seq++
				if err := tx.InsertRelation(ctx, port.RelationRecord{
					ID:           domain.ID(fmt.Sprintf("dense-rel-%04d", seq)),
					Version:      1,
					Actor:        agentActor(),
					CreatedAt:    now.Add(time.Duration(seq) * time.Millisecond),
					RelationType: domain.RelationTypeRelatesTo,
					FromMemoryID: ids[i],
					ToMemoryID:   ids[j],
				}); err != nil {
					return err
				}
			}
		}
		return nil
	}); err != nil {
		t.Fatalf("seed dense relations: %v", err)
	}
	return ids
}

// TestTTRDenseGraphTraversalIsBoundedAndCapped walks a dense clique from a hub
// at the maximum depth. Every node of a dense graph is reachable at depth one,
// while a walk that enumerates simple paths re-expands the whole clique at each
// further hop; the answer must stay bounded in cost and neither the returned
// nodes nor the returned edges may exceed the row limit.
func TestTTRDenseGraphTraversalIsBoundedAndCapped(t *testing.T) {
	h := newT5(t)
	const (
		nodes = 120
		limit = 100
	)
	ids := seedDenseClique(t, h, nodes)

	start := time.Now()
	res, err := h.agentTraverse(t, TraverseRequest{
		MemoryID:  ids[0],
		Depth:     3,
		Direction: "both",
		Limit:     limit,
	})
	elapsed := time.Since(start)
	if err != nil {
		t.Fatalf("Traverse dense graph = %v", err)
	}
	t.Logf("dense traverse: %d entries, %d edges in %s", len(res.Entries), len(res.Edges), elapsed)

	if elapsed > denseTraverseBudget {
		t.Errorf("Traverse dense graph took %s, want at most %s", elapsed, denseTraverseBudget)
	}
	if len(res.Entries) > limit {
		t.Errorf("entries = %d, want at most the row limit %d", len(res.Entries), limit)
	}
	if len(res.Edges) > limit {
		t.Errorf("edges = %d, want at most the row limit %d", len(res.Edges), limit)
	}
	seen := make(map[domain.ID]bool, len(res.Entries))
	for _, entry := range res.Entries {
		if entry.MemoryID == ids[0] {
			t.Errorf("entries include the starting memory %s", ids[0])
		}
		if seen[entry.MemoryID] {
			t.Errorf("entries repeat memory %s", entry.MemoryID)
		}
		seen[entry.MemoryID] = true
	}
	if !res.Truncated {
		t.Error("Truncated = false, want true: the dense graph exceeds the row limit")
	}
}
