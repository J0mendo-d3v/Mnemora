package app

import (
	"context"
	"strings"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// SearchDefaultLimit and SearchMaxLimit are the limit contract of search: an
// absent limit (zero) means the default of 20 entries, and a limit above 100
// is invalid_input so a client never gets a silently truncated answer. A
// negative limit is invalid_input too.
const (
	SearchDefaultLimit = 20
	SearchMaxLimit     = 100
)

// SearchRequest is the input of search (§15, §12). Actor kind is fixed by the
// entry point (D8) and never read from here. Query and ProjectID are
// mandatory; ScopeFilter defaults to both; StatusFilter, TopicKey, Limit and
// IncludeProposals are optional. AsOf, when set, computes validity at that
// instant and lists replaced memories still valid then (§10, §12).
type SearchRequest struct {
	Actor            domain.Actor
	Query            string
	ProjectID        domain.ID
	ScopeFilter      port.ScopeFilter
	StatusFilter     []domain.Status
	AsOf             *time.Time
	TopicKey         string
	Limit            int
	IncludeProposals bool
}

// SearchResultEntry is one entry of the brief index of §12: the fields a
// search returns for a memory. The detail arrives with get. Preliminary,
// NotConfirmed, PendingProposal and Contradiction are data flags: the kernel
// returns codes and data, never interface phrases (§15).
type SearchResultEntry struct {
	MemoryID             domain.ID
	RetrievalCue         string
	MemoryType           domain.MemoryType
	TopicKey             string
	Status               domain.Status
	ProvenanceLevel      domain.ProvenanceLevel
	ValidFrom            time.Time
	ValidUntil           *time.Time
	DecisionConfirmation domain.DecisionConfirmation
	ProposalState        domain.ProposalState
	ProposalForMemoryID  domain.ID
	Preliminary          bool
	NotConfirmed         bool
	// PendingProposal marks a memory that has an open approval proposal
	// (§12, §5).
	PendingProposal bool
	// ReplacementLabel is the data label of §12: "superseded" for a replaced
	// memory returned under as_of inside its validity, and
	// "scheduled_replacement" while its replacement starts in the future.
	ReplacementLabel domain.ReplacementLabel
	// Contradictions are the open contradiction cases of the memory visible
	// from the search project, with the pair and the reason (§5, §12).
	Contradictions []ContradictionLabel
}

// SearchResult is the answer of search: the brief index in relevance order.
// It never carries content, source, entities or evidence; those belong to get.
type SearchResult struct {
	Entries []SearchResultEntry
}

// search is the use case behind both entry points. It never writes: every
// read runs in a read-only transaction and validity is computed at the query
// instant (§10, §12).
func (d Dependencies) search(ctx context.Context, req SearchRequest) (SearchResult, error) {
	if err := req.Actor.Validate(); err != nil {
		return SearchResult{}, err
	}
	if err := checkSearchInputs(req); err != nil {
		return SearchResult{}, err
	}

	limit := req.Limit
	if limit == 0 {
		limit = SearchDefaultLimit
	}
	query := port.TextQuery{
		Text:             req.Query,
		ProjectID:        req.ProjectID,
		ScopeFilter:      req.ScopeFilter,
		StatusFilter:     req.StatusFilter,
		TopicKey:         req.TopicKey,
		At:               d.now(),
		AsOf:             req.AsOf,
		IncludeProposals: req.IncludeProposals,
		Limit:            limit,
	}

	var entries []port.BriefEntry
	var labels []port.ContradictionLabel
	err := d.Store.WithinReadTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		// An unknown project is not_found before the query runs: search never
		// answers an empty list for a project nobody knows.
		if _, err := tx.ProjectByID(ctx, req.ProjectID); err != nil {
			return err
		}
		var err error
		entries, err = tx.SearchText(ctx, query)
		if err != nil {
			return err
		}
		// §5, §12: the open contradiction cases of the entries, as visible from
		// the searching project: another project's case is never read, and a
		// case never leaks through a global memory.
		ids := make([]domain.ID, 0, len(entries))
		for _, entry := range entries {
			ids = append(ids, entry.MemoryID)
		}
		labels, err = tx.OpenContradictionLabels(ctx, req.ProjectID, ids)
		return err
	})
	if err != nil {
		return SearchResult{}, err
	}

	byMemory := make(map[domain.ID][]ContradictionLabel)
	for _, label := range labels {
		view := contradictionLabelOf(label)
		for _, id := range []domain.ID{label.MemoryID, label.SecondMemoryID} {
			byMemory[id] = append(byMemory[id], view)
		}
	}
	out := SearchResult{Entries: make([]SearchResultEntry, 0, len(entries))}
	for _, entry := range entries {
		item := searchResultEntry(entry)
		if found := byMemory[entry.MemoryID]; len(found) > 0 {
			item.Contradictions = found
		}
		out.Entries = append(out.Entries, item)
	}
	return out, nil
}

// checkSearchInputs validates the contract of §15 before the store is read:
// mandatory query and project_id, scope_filter and status_filter validated,
// a degenerate topic_key refused (D-E2-8c), and the limit bounds applied.
func checkSearchInputs(req SearchRequest) error {
	if strings.TrimSpace(req.Query) == "" {
		return domain.NewError(domain.CodeInvalidInput, "query", nil)
	}
	if req.ProjectID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "project_id", nil)
	}
	if req.ScopeFilter != "" && !req.ScopeFilter.Valid() {
		return domain.NewError(domain.CodeInvalidInput, "scope_filter", nil)
	}
	for _, status := range req.StatusFilter {
		if !status.Valid() {
			return domain.NewError(domain.CodeInvalidInput, "status_filter", nil)
		}
	}
	if err := domain.ValidateTopicKeyFilter(req.TopicKey); err != nil {
		return err
	}
	if req.Limit < 0 || req.Limit > SearchMaxLimit {
		return domain.NewError(domain.CodeInvalidInput, "limit", nil)
	}
	return nil
}

// searchResultEntry turns a stored brief entry into the index of §12 and sets
// the data flags of the memory: preliminary when its status is preliminary,
// and not_confirmed when a decision's confirmation is pending or declined.
func searchResultEntry(entry port.BriefEntry) SearchResultEntry {
	return SearchResultEntry{
		MemoryID:             entry.MemoryID,
		RetrievalCue:         entry.RetrievalCue,
		MemoryType:           entry.MemoryType,
		TopicKey:             entry.TopicKey,
		Status:               entry.Status,
		ProvenanceLevel:      entry.ProvenanceLevel,
		ValidFrom:            entry.ValidFrom,
		ValidUntil:           entry.ValidUntil,
		DecisionConfirmation: entry.DecisionConfirmation,
		ProposalState:        entry.ProposalState,
		ProposalForMemoryID:  entry.ProposalForMemoryID,
		Preliminary:          entry.Status == domain.StatusPreliminary,
		NotConfirmed:         entry.DecisionConfirmation == domain.DecisionPending || entry.DecisionConfirmation == domain.DecisionDeclined,
		PendingProposal:      entry.PendingProposal,
		ReplacementLabel:     entry.ReplacementLabel,
	}
}
