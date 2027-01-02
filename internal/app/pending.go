package app

import (
	"context"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// PendingRequest is the input of pending (§15). ProjectID and Kind are optional
// filters: with no project_id the list holds the open cases of every project,
// and with no kind every kind. Actor kind is fixed by the entry point (D8).
type PendingRequest struct {
	Actor     domain.Actor
	ProjectID domain.ID
	Kind      domain.CaseKind
}

// PendingCase is one open case as pending lists it (§15, §16): the case id,
// kind, cause_code, memory_id, second_memory_id, reason, proposed_fields,
// missing_fields, proposed_for_memory_id, proposed_for_version, the proposal
// text and the date it was opened. It carries nothing beyond what S5 lists:
// no resolver, no closure and no secret.
type PendingCase struct {
	CaseID              domain.ID
	Kind                domain.CaseKind
	CauseCode           domain.CaseCause
	MemoryID            domain.ID
	SecondMemoryID      domain.ID
	Reason              string
	ProposedChange      string
	ProposedFields      []string
	MissingFields       []string
	ProposedForMemoryID domain.ID
	ProposedForVersion  int
	// ReplacementMemoryID names, for an approval case that proposes a
	// replacement of a confirmed decision, the memory proposed as replacement
	// (§5, E4T3).
	ReplacementMemoryID domain.ID
	// ReplacementVersion is the candidate version the replacement proposal was
	// made for (§5, E4T3).
	ReplacementVersion int
	CreatedAt          time.Time
	// NotConfirmed carries the label no confirmada for an open approval case
	// caused by an unconfirmed decision (§5); it is data, never prose (§15).
	NotConfirmed bool
	// DuplicateOf names, for an open global_scope proposal, the exact global
	// duplicate the user sees before approving (§5, §11, T101).
	DuplicateOf domain.ID
}

// PendingResult is the answer of pending: the open cases ordered by creation
// time and id.
type PendingResult struct {
	Cases []PendingCase
}

// pending is the use case behind both entry points. It never writes and runs
// in a read-only transaction. An unknown kind is invalid_input naming the
// field, and an unknown project is not_found: pending never answers an empty
// list for a project nobody knows. Without project_id only a person lists the
// open cases of every project; an agent receives invalid_input on project_id
// (§15, §16, D-E6-1).
func (d Dependencies) pending(ctx context.Context, req PendingRequest) (PendingResult, error) {
	if err := req.Actor.Validate(); err != nil {
		return PendingResult{}, err
	}
	if req.ProjectID.IsEmpty() && req.Actor.Kind != domain.ActorPerson {
		return PendingResult{}, domain.NewError(domain.CodeInvalidInput, "project_id", nil)
	}
	if req.Kind != "" && !req.Kind.Valid() {
		return PendingResult{}, domain.NewError(domain.CodeInvalidInput, "kind", nil)
	}

	var out PendingResult
	err := d.Store.WithinReadTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		if !req.ProjectID.IsEmpty() {
			if _, err := tx.ProjectByID(ctx, req.ProjectID); err != nil {
				return err
			}
		}
		records, err := tx.ListOpenCases(ctx, req.ProjectID, req.Kind)
		if err != nil {
			return err
		}
		out.Cases = make([]PendingCase, 0, len(records))
		for _, record := range records {
			out.Cases = append(out.Cases, pendingCase(record))
		}
		// A global_scope proposal shows the user the exact global duplicate it
		// would meet before deciding (T101); the enrichment only reads.
		out.Cases, err = d.pendingProposalCaseEnrich(ctx, tx, out.Cases, d.now())
		return err
	})
	if err != nil {
		return PendingResult{}, err
	}
	return out, nil
}

// pendingCase turns a stored case into the entry pending returns. Every field
// of §15 is copied as data; no interface phrase is produced (§15).
func pendingCase(record port.CaseRecord) PendingCase {
	replacementID, replacementVersion := replacementProposalTarget(record)
	return PendingCase{
		CaseID:              record.ID,
		Kind:                record.Kind,
		CauseCode:           record.CauseCode,
		MemoryID:            record.MemoryID,
		SecondMemoryID:      record.SecondMemoryID,
		Reason:              record.Reason,
		ProposedChange:      record.ProposedChange,
		ProposedFields:      append([]string(nil), record.ProposedFields...),
		MissingFields:       append([]string(nil), record.MissingFields...),
		ProposedForMemoryID: record.ProposedForMemoryID,
		ProposedForVersion:  record.ProposedForVersion,
		ReplacementMemoryID: replacementID,
		ReplacementVersion:  replacementVersion,
		CreatedAt:           record.CreatedAt,
		NotConfirmed:        record.CauseCode == domain.CaseCauseUnconfirmedDecision,
	}
}
