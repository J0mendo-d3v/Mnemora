package app

import (
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// DeletionRecord is the permanent deletion mark as get with include_deleted and
// history of a deleted memory show it (§3, §14): every field of the mark and
// never content, retrieval cue, evidence text, entity names, topic_key or
// fingerprints.
type DeletionRecord struct {
	MemoryID           domain.ID
	MemoryType         domain.MemoryType
	Scope              domain.Scope
	ProjectID          domain.ID
	OriginProjectID    domain.ID
	CreatedAt          time.Time
	CreatedBy          domain.Actor
	LastStatus         domain.Status
	ProvenanceLevel    domain.ProvenanceLevel
	Authority          domain.Authority
	VersionCount       int
	ValidFrom          time.Time
	ValidUntil         *time.Time
	ReplacedMemoryIDs  []domain.ID
	ReplacingMemoryIDs []domain.ID
	DeletedAt          time.Time
	DeletedByPersonID  domain.ID
	DeletedByDeviceID  domain.ID
	ReasonCode         domain.ReasonCode
}

// DeletedReplacement is the neutral entry history of a living memory shows for
// a replacement of it that was deleted (§14): only its id and deletion date.
type DeletedReplacement struct {
	MemoryID  domain.ID
	DeletedAt time.Time
}

// deletionRecordVisible turns a stored mark into the record a caller of
// projectID may read (§14): a project memory's mark only from its own project,
// a global one from any project (including an empty project for history). The
// origin project and the replaced/replacing ids are hidden unless projectID is
// the mark's project or origin project. Anything not visible is not_found on
// memory_id, the same answer an unknown id gives.
func deletionRecordVisible(mark port.DeletionMark, projectID domain.ID) (DeletionRecord, error) {
	visible := false
	switch mark.Scope {
	case domain.ScopeGlobal:
		visible = true
	case domain.ScopeProject:
		visible = !projectID.IsEmpty() && projectID == mark.ProjectID
	}
	if !visible {
		return DeletionRecord{}, domain.NewError(domain.CodeNotFound, "memory_id", nil)
	}
	record := DeletionRecord{
		MemoryID:          mark.MemoryID,
		MemoryType:        mark.MemoryType,
		Scope:             mark.Scope,
		ProjectID:         mark.ProjectID,
		CreatedAt:         mark.CreatedAt,
		CreatedBy:         mark.CreatedBy,
		LastStatus:        mark.LastStatus,
		ProvenanceLevel:   mark.ProvenanceLevel,
		Authority:         mark.Authority,
		VersionCount:      mark.VersionCount,
		ValidFrom:         mark.ValidFrom,
		ValidUntil:        mark.ValidUntil,
		DeletedAt:         mark.DeletedAt,
		DeletedByPersonID: mark.DeletedByPersonID,
		DeletedByDeviceID: mark.DeletedByDeviceID,
		ReasonCode:        mark.ReasonCode,
	}
	// §14: the origin project and the replacement ids are shown only from the
	// mark's project or origin project.
	if (!projectID.IsEmpty() && projectID == mark.ProjectID) ||
		(!mark.OriginProjectID.IsEmpty() && projectID == mark.OriginProjectID) {
		record.OriginProjectID = mark.OriginProjectID
		record.ReplacedMemoryIDs = append([]domain.ID(nil), mark.ReplacedMemoryIDs...)
		record.ReplacingMemoryIDs = append([]domain.ID(nil), mark.ReplacingMemoryIDs...)
	}
	return record, nil
}
