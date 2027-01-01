package app

import (
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// CaseEntry is one stored pending case as get and history show it: its ids,
// kind, cause_code, case load, resolution, resolver and dates. It is data only;
// the interface supplies any text (§15).
type CaseEntry struct {
	CaseID              domain.ID
	Kind                domain.CaseKind
	CauseCode           domain.CaseCause
	ProjectID           domain.ID
	MemoryID            domain.ID
	SecondMemoryID      domain.ID
	Reason              string
	ProposedFields      []string
	MissingFields       []string
	ProposedForMemoryID domain.ID
	ProposedForVersion  int
	// ReplacementMemoryID names, for an approval case that proposes a
	// replacement of a confirmed decision, the memory proposed as replacement
	// (§5, E4T3); a client displays it before approving.
	ReplacementMemoryID domain.ID
	// ReplacementVersion is the candidate version the replacement proposal was
	// made for (§5, E4T3): E4T4 requires the candidate's current version to
	// still equal it, else version_conflict.
	ReplacementVersion int
	CreatedAt          time.Time
	Status             domain.CaseStatus
	Resolution         domain.CaseResolution
	ResolutionReason   string
	ResolvedBy         domain.Actor
	ResolvedAt         *time.Time
}

func caseEntry(record port.CaseRecord) CaseEntry {
	replacementID, replacementVersion := replacementProposalTarget(record)
	return CaseEntry{
		CaseID:              record.ID,
		Kind:                record.Kind,
		CauseCode:           record.CauseCode,
		ProjectID:           record.ProjectID,
		MemoryID:            record.MemoryID,
		SecondMemoryID:      record.SecondMemoryID,
		Reason:              record.Reason,
		ProposedFields:      append([]string(nil), record.ProposedFields...),
		MissingFields:       append([]string(nil), record.MissingFields...),
		ProposedForMemoryID: record.ProposedForMemoryID,
		ProposedForVersion:  record.ProposedForVersion,
		ReplacementMemoryID: replacementID,
		ReplacementVersion:  replacementVersion,
		CreatedAt:           record.CreatedAt,
		Status:              record.Status,
		Resolution:          record.Resolution,
		ResolutionReason:    record.ResolutionReason,
		ResolvedBy:          record.ResolvedBy,
		ResolvedAt:          record.ResolvedAt,
	}
}
