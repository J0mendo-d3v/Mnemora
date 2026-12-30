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
	CreatedAt           time.Time
	Status              domain.CaseStatus
	Resolution          domain.CaseResolution
	ResolutionReason    string
	ResolvedBy          domain.Actor
	ResolvedAt          *time.Time
}

func caseEntry(record port.CaseRecord) CaseEntry {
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
		CreatedAt:           record.CreatedAt,
		Status:              record.Status,
		Resolution:          record.Resolution,
		ResolutionReason:    record.ResolutionReason,
		ResolvedBy:          record.ResolvedBy,
		ResolvedAt:          record.ResolvedAt,
	}
}
