package app

import (
	"context"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// seedProposalCandidate stores a memory of projectID that is a replacement
// candidate under a proposal: status is the lifecycle status of the candidate
// and state its proposal_state, pointing at target (an existing memory of the
// same project). It stands in for the candidate that E4's supersede will
// create, since save cannot create one today.
func seedProposalCandidate(t *testing.T, h *t5, projectID, target domain.ID, status domain.Status, state domain.ProposalState) domain.ID {
	t.Helper()
	id := h.deps.IDs.NewID()
	now := h.deps.Clock.Now().UTC()
	version, err := domain.NewVersion(domain.VersionInput{
		ID:              h.deps.IDs.NewID(),
		Version:         1,
		Actor:           agentActor(),
		CreatedAt:       now,
		MemoryID:        id,
		VersionNumber:   1,
		Content:         "Candidata de reemplazo propuesta del motor de base de datos.",
		Source:          "agent",
		MemoryType:      domain.MemoryTypeSemantic,
		ProvenanceLevel: domain.ProvenanceDeclared,
		EpistemicStatus: domain.EpistemicObservation,
		RetrievalCue:    "cuando se pregunte por el tema",
		Relevance:       "evita repetir la investigacion",
		ValidFrom:       now,
	})
	if err != nil {
		t.Fatalf("NewVersion(candidate): %v", err)
	}
	record := port.MemoryRecord{
		ID:                   id,
		Version:              1,
		ProjectID:            projectID,
		Scope:                domain.ScopeProject,
		MemoryType:           domain.MemoryTypeSemantic,
		Status:               status,
		CurrentVersion:       1,
		Authority:            domain.AuthorityAgentDeclared,
		DecisionConfirmation: domain.DecisionNotApplicable,
		ProposalState:        state,
		ProposalForMemoryID:  target,
		ProposalForVersion:   1,
		ValidFrom:            now,
		UpdatedAt:            now,
	}
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.PutMemory(ctx, record); err != nil {
			return err
		}
		return tx.InsertVersion(ctx, version)
	}); err != nil {
		t.Fatalf("seed proposal candidate: %v", err)
	}
	return id
}

// T-TR-8: the row limit bounds both the reached memories and the relation
// edges. A walk whose reachable memories fit under the limit but whose edges
// overflow it returns at most Limit edges and reports Truncated=true, so the
// caller never receives a silently incomplete graph.
func TestTTR8TraverseReportsTruncationWhenOnlyEdgesOverflowTheLimit(t *testing.T) {
	h := newT5(t)
	const (
		nodes = 20
		limit = 100
	)
	ids := seedDenseClique(t, h, nodes)
	// 19 reachable memories fit under the 100-row limit; the clique has 190
	// relations, so only the edge cap cuts.
	res, err := h.agentTraverse(t, TraverseRequest{
		MemoryID:  ids[0],
		Depth:     3,
		Direction: "both",
		Limit:     limit,
	})
	if err != nil {
		t.Fatalf("Traverse = %v", err)
	}
	if len(res.Entries) != nodes-1 {
		t.Errorf("entries = %d, want %d (below the row limit)", len(res.Entries), nodes-1)
	}
	if len(res.Edges) != limit {
		t.Errorf("edges = %d, want the row limit %d", len(res.Edges), limit)
	}
	if !res.Truncated {
		t.Error("Truncated = false, want true: the edge cap cut the graph")
	}

	// A walk that fits both caps reports no truncation.
	small := newT5(t)
	smallIDs := seedDenseClique(t, small, 5)
	fit, err := small.agentTraverse(t, TraverseRequest{
		MemoryID:  smallIDs[0],
		Depth:     1,
		Direction: "out",
		Limit:     limit,
	})
	if err != nil {
		t.Fatalf("Traverse small = %v", err)
	}
	if fit.Truncated {
		t.Errorf("Truncated = true, want false: %d entries and %d edges fit the limit", len(fit.Entries), len(fit.Edges))
	}
}

// T-TR-6: a memory that is not traversable is returned as an excluded stop —
// its edge is present and marked, and its relations are never followed. A
// replacement candidate under proposal (pending_approval or rejected) is not
// vigente (§3, §5): it is such a stop, exactly like a preliminary, superseded
// or expired memory, and it must not be silently omitted from the edges.
func TestTTR6TraverseMarksEdgesToProposalCandidatesAsExcludedStops(t *testing.T) {
	for _, tc := range []struct {
		name     string
		status   domain.Status
		state    domain.ProposalState
		excluded domain.Status
	}{
		{name: "pending active candidate", status: domain.StatusActive, state: domain.ProposalPendingApproval, excluded: domain.StatusActive},
		{name: "pending preliminary candidate", status: domain.StatusPreliminary, state: domain.ProposalPendingApproval, excluded: domain.StatusPreliminary},
		{name: "rejected active candidate", status: domain.StatusActive, state: domain.ProposalRejected, excluded: domain.StatusActive},
	} {
		t.Run(tc.name, func(t *testing.T) {
			h := newT5(t)
			folder := h.folder(t, "notes")
			start := h.saveSearch(t, "ttr6c-start", "El motor de base de datos es SQLite.", folder)
			behind := h.saveSearch(t, "ttr6c-behind", "El motor usa WAL en disco.", folder)
			candidate := seedProposalCandidate(t, h, start.ProjectID, start.MemoryID, tc.status, tc.state)
			if _, err := h.agentLink(t, LinkRequest{
				IdempotencyKey: "ttr6c-start-candidate", FromMemoryID: start.MemoryID, ToMemoryID: candidate,
				RelationType: domain.RelationTypeRelatesTo,
			}); err != nil {
				t.Fatalf("Link start-candidate = %v", err)
			}
			if _, err := h.agentLink(t, LinkRequest{
				IdempotencyKey: "ttr6c-candidate-behind", FromMemoryID: candidate, ToMemoryID: behind.MemoryID,
				RelationType: domain.RelationTypeRelatesTo,
			}); err != nil {
				t.Fatalf("Link candidate-behind = %v", err)
			}

			res, err := h.agentTraverse(t, TraverseRequest{MemoryID: start.MemoryID, Depth: 2, Direction: "out"})
			if err != nil {
				t.Fatalf("Traverse = %v", err)
			}
			got := traverseIDs(res)
			if containsSearchID(got, candidate) {
				t.Fatalf("entries = %v, the candidate %s must be excluded", got, candidate)
			}
			if containsSearchID(got, behind.MemoryID) {
				t.Errorf("entries = %v, the walk must stop at the candidate and not follow its relations", got)
			}
			if len(got) != 0 {
				t.Errorf("entries = %v, want none", got)
			}
			edge := traverseEdge(t, res, domain.RelationTypeRelatesTo, start.MemoryID, candidate)
			if edge.Excluded != tc.excluded {
				t.Errorf("edge Excluded = %q, want %q", edge.Excluded, tc.excluded)
			}
			if hasTraverseEdge(res.Edges, domain.RelationTypeRelatesTo, candidate, behind.MemoryID) {
				t.Errorf("edges = %+v, must not include an edge leaving the excluded candidate", res.Edges)
			}
			if len(res.Edges) != 1 {
				t.Errorf("edges = %+v, want only the edge to the excluded candidate", res.Edges)
			}
		})
	}
}
