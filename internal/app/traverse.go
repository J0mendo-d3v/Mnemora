package app

import (
	"context"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// TraverseRequest is the input of traverse (§15): a read-only walk of the
// knowledge graph starting at MemoryID, up to Depth hops (default 1, cap 3)
// in Direction out, in or both (default both), answering at most Limit rows
// (default and cap 100). Actor kind is fixed by the entry point (D8) and never
// read from here.
type TraverseRequest struct {
	Actor     domain.Actor
	MemoryID  domain.ID
	Depth     int
	Direction string
	Limit     int
}

// TraverseEntry is one memory reached by the walk: its identity, the hop that
// reached it and the fields of its current version. Content has passed the
// secret filter of §7 before it leaves the core (§15).
type TraverseEntry struct {
	MemoryID     domain.ID
	Depth        int
	Status       domain.Status
	MemoryType   domain.MemoryType
	Scope        domain.Scope
	ProjectID    domain.ID
	RetrievalCue string
	Content      string
}

// TraverseEdge is one relation the walk followed: the stored relation and,
// when it reaches a memory the traversal leaves out (preliminary, superseded,
// expired or a replacement candidate under proposal), the status that excluded
// that memory.
type TraverseEdge struct {
	RelationID   domain.ID
	RelationType domain.RelationType
	FromMemoryID domain.ID
	ToMemoryID   domain.ID
	Reason       string
	Excluded     domain.Status
}

// TraverseResult is the answer of traverse: the reached memories in
// breadth-first order, the relation edges followed (marked with the status
// that excluded a non-traversable stop) and whether the row limit cut the
// nodes or the edges short.
type TraverseResult struct {
	Entries   []TraverseEntry
	Edges     []TraverseEdge
	Truncated bool
}

// traverse is the use case behind both entry points. It validates the
// parameters against the domain bounds before reading anything and then runs
// one read-only transaction: it writes no row, stores no idempotency key,
// creates no case and changes no version.
func (d Dependencies) traverse(ctx context.Context, req TraverseRequest) (TraverseResult, error) {
	if err := req.Actor.Validate(); err != nil {
		return TraverseResult{}, err
	}
	if req.MemoryID.IsEmpty() {
		return TraverseResult{}, domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	depth, err := domain.TraverseDepth(req.Depth)
	if err != nil {
		return TraverseResult{}, err
	}
	limit, err := domain.TraverseLimit(req.Limit)
	if err != nil {
		return TraverseResult{}, err
	}
	direction, err := domain.ParseTraverseDirection(req.Direction)
	if err != nil {
		return TraverseResult{}, err
	}

	var walked port.TraverseResult
	err = d.Store.WithinReadTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		walked, err = tx.TraverseRelations(ctx, port.TraverseQuery{
			MemoryID:  req.MemoryID,
			Depth:     depth,
			Direction: direction,
			At:        d.now(),
			Limit:     limit,
		})
		return err
	})
	if err != nil {
		return TraverseResult{}, err
	}

	out := TraverseResult{
		Entries:   make([]TraverseEntry, 0, len(walked.Nodes)),
		Edges:     make([]TraverseEdge, 0, len(walked.Edges)),
		Truncated: walked.Truncated,
	}
	// §15: the content the traversal returns passes the secret filter of §7,
	// whatever the memory held when it was stored.
	for _, node := range walked.Nodes {
		filtered := d.filter(map[string]string{"content": node.Content, "retrieval_cue": node.RetrievalCue})
		out.Entries = append(out.Entries, TraverseEntry{
			MemoryID:     node.MemoryID,
			Depth:        node.Depth,
			Status:       node.Status,
			MemoryType:   node.MemoryType,
			Scope:        node.Scope,
			ProjectID:    node.ProjectID,
			RetrievalCue: filtered.Values["retrieval_cue"],
			Content:      filtered.Values["content"],
		})
	}
	for _, edge := range walked.Edges {
		out.Edges = append(out.Edges, TraverseEdge{
			RelationID:   edge.RelationID,
			RelationType: edge.RelationType,
			FromMemoryID: edge.FromMemoryID,
			ToMemoryID:   edge.ToMemoryID,
			Reason:       d.filterReason(edge.Reason),
			Excluded:     edge.Excluded,
		})
	}
	return out, nil
}

// filterReason runs the secret filter of §7 over a contradiction reason of a
// traversed edge, so a reason stored before the filter never reaches the
// caller raw.
func (d Dependencies) filterReason(reason string) string {
	if reason == "" {
		return ""
	}
	return d.filter(map[string]string{"reason": reason}).Values["reason"]
}
