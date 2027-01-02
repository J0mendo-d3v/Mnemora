package app

import (
	"context"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// GetRequest is the input of get (§15). Actor kind is fixed by the entry point
// (D8). IncludeDeleted, with ProjectID, reads the deletion record of a deleted
// memory (§14): the record is visible only from its own project, or from any
// project when the memory was global, and an empty ProjectID is invalid_input
// before any lookup.
type GetRequest struct {
	Actor          domain.Actor
	MemoryID       domain.ID
	IncludeDeleted bool
	ProjectID      domain.ID
}

// GetResult is the current state of a memory with its current version. The
// origin project is provenance: it is reported, never used to reach a memory
// of another project.
type GetResult struct {
	MemoryID             domain.ID
	ProjectID            domain.ID
	OriginProjectID      domain.ID
	Locations            []port.ProjectLocationRecord
	WorktreePath         string
	Scope                domain.Scope
	ScopeComponent       string
	Version              int
	VersionID            domain.ID
	Status               domain.Status
	MemoryType           domain.MemoryType
	Content              string
	Source               string
	RetrievalCue         string
	Relevance            string
	Confidence           *domain.Confidence
	EpistemicStatus      domain.EpistemicStatus
	TopicKey             string
	ProvenanceLevel      domain.ProvenanceLevel
	Authority            domain.Authority
	DecisionConfirmation domain.DecisionConfirmation
	ValidFrom            time.Time
	ValidUntil           *time.Time
	CreatedAt            time.Time
	UpdatedAt            time.Time
	Entities             []domain.Entity
	Evidence             []EvidenceView
	MissingFields        []string
	// OpenCases are the open cases of the memory as data; NotConfirmed carries
	// the label no confirmada when a decision is pending or declined (§12,
	// §15).
	OpenCases    []CaseEntry
	NotConfirmed bool
	// PendingProposal marks a memory that has an open approval proposal
	// (§12, §15, §5).
	PendingProposal bool
	// ProposalState, ProposalForMemoryID and ProposalForVersion describe a
	// replacement proposal (§5, §15): the candidate carries them pointing at
	// the memory and version it proposes to replace.
	ProposalState       domain.ProposalState
	ProposalForMemoryID domain.ID
	ProposalForVersion  int
	// Contradictions are the open contradiction cases of the memory as visible
	// from its project, and Relations the relations touching it, so a project
	// never sees another project's case or relation (§5, E3T7).
	Contradictions []ContradictionLabel
	Relations      []RelationView
	// Deleted is the deletion record when get was asked with include_deleted
	// for a deleted memory (§14). It is nil for a living memory and carries no
	// content or version data.
	Deleted *DeletionRecord
	// CodeState is the file-level code state result of §9: match, changed or
	// unchecked per relevant file, checked by fingerprint without running Git.
	CodeState CodeStateView
}

// HistoryRequest is the input of history (§15). ProjectID is optional: it
// scopes reading the deletion record of a deleted memory, which is visible
// only from its own project or from any project when the memory was global
// (§14).
type HistoryRequest struct {
	Actor     domain.Actor
	MemoryID  domain.ID
	ProjectID domain.ID
}

// VersionEntry is one immutable version as history shows it: its number, date,
// actor, origin provenance level, snapshot fields and the fields that changed
// with respect to the previous version. AgentID is informed by the client and
// is marked as not verified.
type VersionEntry struct {
	Number            int
	VersionID         domain.ID
	Date              time.Time
	ActorKind         domain.ActorKind
	PersonID          domain.ID
	AgentID           domain.ID
	DeviceID          domain.ID
	AgentIDUnverified bool
	// ProvenanceLevel is the stored origin level of the version; Confirmed
	// reports whether the user confirmed that exact version, so history shows
	// both the origin and the confirmation (§5).
	ProvenanceLevel domain.ProvenanceLevel
	Confirmed       bool
	ChangedFields   []string
	// Entities is the complete entity set of this version (D12).
	Entities        []domain.Entity
	Content         string
	Source          string
	MemoryType      domain.MemoryType
	RetrievalCue    string
	Relevance       string
	EpistemicStatus domain.EpistemicStatus
	Confidence      *domain.Confidence
	ValidFrom       time.Time
	ValidUntil      *time.Time
	ScopeComponent  string
	TopicKey        string
}

// HistoryResult is every version of a memory in ascending order, together
// with every case of the memory and its closure (§15).
type HistoryResult struct {
	MemoryID domain.ID
	Versions []VersionEntry
	Cases    []CaseEntry
	// Deleted is the deletion record when the memory was deleted (§14).
	Deleted *DeletionRecord
	// DeletedReplacements lists the replacements of this living memory that
	// were deleted, as neutral entries with their id and deletion date (§14).
	DeletedReplacements []DeletedReplacement
}

// get reads the current memory and its current version inside a read-only
// transaction: it never writes.
func (d Dependencies) get(ctx context.Context, req GetRequest) (GetResult, error) {
	if err := req.Actor.Validate(); err != nil {
		return GetResult{}, err
	}
	// §14: include_deleted needs project_id, checked before any lookup so the
	// answer reveals nothing about whether the memory exists.
	if req.IncludeDeleted && req.ProjectID.IsEmpty() {
		return GetResult{}, domain.NewError(domain.CodeInvalidInput, "project_id", nil)
	}
	if req.MemoryID.IsEmpty() {
		return GetResult{}, domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}

	var out GetResult
	var codeStateBase string
	var codeStateFiles []port.CodeStateFileRecord
	var codeStateCommit string
	var codeStateDirty *bool
	err := d.Store.WithinReadTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		record, err := tx.CurrentMemory(ctx, req.MemoryID)
		if err != nil {
			if req.IncludeDeleted && domain.IsCode(err, domain.CodeNotFound) {
				mark, markErr := tx.FindDeletionMark(ctx, req.MemoryID)
				if markErr != nil {
					if domain.IsCode(markErr, domain.CodeNotFound) {
						return domain.NewError(domain.CodeNotFound, "memory_id", nil)
					}
					return markErr
				}
				visible, visErr := deletionRecordVisible(mark, req.ProjectID)
				if visErr != nil {
					return visErr
				}
				out = GetResult{MemoryID: mark.MemoryID, Deleted: &visible}
				return nil
			}
			return err
		}
		version, err := tx.CurrentVersion(ctx, req.MemoryID)
		if err != nil {
			return err
		}
		entities, err := tx.EntitiesOfVersion(ctx, req.MemoryID, version.VersionNumber())
		if err != nil {
			return err
		}
		if record.Scope == domain.ScopeGlobal {
			// D-E3-2: after a global_scope approval the project links of the
			// version stay as history and are not shown outside their project;
			// a global memory reports its global entities.
			visible := make([]domain.Entity, 0, len(entities))
			for _, entity := range entities {
				if entity.Scope() == domain.ScopeGlobal {
					visible = append(visible, entity)
				}
			}
			entities = visible
		}
		locations, err := d.visibleLocations(ctx, tx, record)
		if err != nil {
			return err
		}
		confirmed, err := tx.VersionConfirmed(ctx, req.MemoryID, version.VersionNumber())
		if err != nil {
			return err
		}
		cases, err := tx.CasesOfMemory(ctx, req.MemoryID)
		if err != nil {
			return err
		}
		visibleCases := contradictionVisibleCases(cases, record)
		openCases := make([]CaseEntry, 0)
		pendingProposal := false
		for _, c := range visibleCases {
			if c.Status != domain.CaseStatusOpen {
				continue
			}
			if c.Kind == domain.CaseKindApproval && isProposalCause(c.CauseCode) {
				pendingProposal = true
			}
			openCases = append(openCases, caseEntry(c))
		}
		// §5, T64: the candidate of a pending replacement is itself a not yet
		// approved proposal, even though the approval case names the memory
		// it proposes to replace.
		if record.ProposalState == domain.ProposalPendingApproval {
			pendingProposal = true
		}
		labels, err := tx.OpenContradictionLabels(ctx, visibilityProject(record), []domain.ID{req.MemoryID})
		if err != nil {
			return err
		}
		relations, err := tx.ListRelations(ctx, req.MemoryID, visibilityProject(record))
		if err != nil {
			return err
		}
		provenanceLevel, authority := decisionResponse(version, confirmed)
		evidence, err := tx.ListEvidence(ctx, req.MemoryID, evidenceVisibilityProject(record))
		if err != nil {
			return err
		}
		baseDir, err := memoryEvidenceBaseDir(ctx, tx, record)
		if err != nil {
			return err
		}
		// §9: the code state files and the informative commit and dirty flag of
		// the version are read inside the read transaction; the files are
		// checked by fingerprint after it closes, outside any transaction.
		codeStateFiles, err = tx.ListCodeStateFiles(ctx, version.ID())
		if err != nil {
			return err
		}
		codeStateBase = baseDir
		codeStateCommit = version.Commit()
		codeStateDirty = version.Dirty()
		epistemic, _ := effectiveEpistemicStatus(version.EpistemicStatus(), evidence, version.VersionNumber(), baseDir, nil)
		completeness := domain.EvaluateCompletenessWithEvidence(version, hasEvidenceAtVersion(evidence, version.VersionNumber()))
		out = GetResult{
			MemoryID:             record.ID,
			ProjectID:            record.ProjectID,
			OriginProjectID:      record.OriginProjectID,
			Locations:            locations,
			WorktreePath:         record.WorktreePath,
			Scope:                record.Scope,
			ScopeComponent:       version.ScopeComponent(),
			Version:              version.VersionNumber(),
			VersionID:            version.ID(),
			Status:               record.Status,
			MemoryType:           version.MemoryType(),
			Content:              version.Content(),
			Source:               version.Source(),
			RetrievalCue:         version.RetrievalCue(),
			Relevance:            version.Relevance(),
			Confidence:           version.Confidence(),
			EpistemicStatus:      epistemic,
			TopicKey:             version.TopicKey(),
			ProvenanceLevel:      provenanceLevel,
			Authority:            authority,
			DecisionConfirmation: record.DecisionConfirmation,
			ValidFrom:            version.ValidFrom(),
			// §10: supersede closes validity on the memory row without rewriting
			// an immutable version, so get reports the memory's valid_until.
			ValidUntil:          record.ValidUntil,
			CreatedAt:           version.CreatedAt(),
			UpdatedAt:           record.UpdatedAt,
			Entities:            entities,
			Evidence:            evidenceViews(evidence),
			MissingFields:       completeness.MissingFields,
			OpenCases:           openCases,
			Contradictions:      contradictionLabelsOf(labels),
			Relations:           relationViews(relations),
			NotConfirmed:        record.DecisionConfirmation == domain.DecisionPending || record.DecisionConfirmation == domain.DecisionDeclined,
			PendingProposal:     pendingProposal,
			ProposalState:       record.ProposalState,
			ProposalForMemoryID: record.ProposalForMemoryID,
			ProposalForVersion:  record.ProposalForVersion,
		}
		return nil
	})
	if err != nil {
		return GetResult{}, err
	}
	// §9: the fingerprint check runs outside the store transaction and never
	// runs Git or returns file content.
	if out.MemoryID != "" {
		out.CodeState = checkCodeState(codeStateBase, codeStateFiles, codeStateCommit, codeStateDirty)
	}
	return out, nil
}

// visibleLocations returns the location data of the memory's own project: the
// locations the caller may see. The origin project of a global memory is
// provenance to report, not a door to locations of another project (§3).
func (d Dependencies) visibleLocations(ctx context.Context, tx port.MemoryTx, record port.MemoryRecord) ([]port.ProjectLocationRecord, error) {
	if record.ProjectID.IsEmpty() {
		return nil, nil
	}
	return tx.ProjectLocations(ctx, record.ProjectID)
}

// history reads every version of the memory in ascending order with the
// fields that changed against the previous one. It never writes.
func (d Dependencies) history(ctx context.Context, req HistoryRequest) (HistoryResult, error) {
	if err := req.Actor.Validate(); err != nil {
		return HistoryResult{}, err
	}
	if req.MemoryID.IsEmpty() {
		return HistoryResult{}, domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}

	var out HistoryResult
	err := d.Store.WithinReadTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		record, err := tx.CurrentMemory(ctx, req.MemoryID)
		if err != nil {
			if domain.IsCode(err, domain.CodeNotFound) {
				mark, markErr := tx.FindDeletionMark(ctx, req.MemoryID)
				if markErr != nil {
					if domain.IsCode(markErr, domain.CodeNotFound) {
						return domain.NewError(domain.CodeNotFound, "memory_id", nil)
					}
					return markErr
				}
				visible, visErr := deletionRecordVisible(mark, req.ProjectID)
				if visErr != nil {
					return visErr
				}
				cases, casesErr := tx.CasesOfMemory(ctx, req.MemoryID)
				if casesErr != nil {
					return casesErr
				}
				// §14: a deleted memory shows only the cases meaningful to the
				// reading project: those belonging to no project or to
				// req.ProjectID, so a global memory never reveals another
				// project's case through its history.
				visibleCases := make([]CaseEntry, 0, len(cases))
				for _, c := range cases {
					if !c.ProjectID.IsEmpty() && c.ProjectID != req.ProjectID {
						continue
					}
					visibleCases = append(visibleCases, caseEntry(c))
				}
				out = HistoryResult{
					MemoryID: req.MemoryID,
					Versions: make([]VersionEntry, 0),
					Cases:    visibleCases,
					Deleted:  &visible,
				}
				return nil
			}
			return err
		}
		versions, err := tx.Versions(ctx, req.MemoryID)
		if err != nil {
			return err
		}
		cases, err := tx.CasesOfMemory(ctx, req.MemoryID)
		if err != nil {
			return err
		}
		// §5: the history of a memory shows its cases as visible from the
		// memory itself, so a global memory never reveals another project's
		// contradiction case.
		cases = contradictionVisibleCases(cases, record)
		// §14: the neutral entries of the replacements of this living memory
		// that were deleted.
		marks, err := tx.MarksThatReplaced(ctx, req.MemoryID)
		if err != nil {
			return err
		}
		deletedReplacements := make([]DeletedReplacement, 0, len(marks))
		for _, mark := range marks {
			deletedReplacements = append(deletedReplacements, DeletedReplacement{
				MemoryID:  mark.MemoryID,
				DeletedAt: mark.DeletedAt,
			})
		}
		out = HistoryResult{
			MemoryID:            req.MemoryID,
			Versions:            make([]VersionEntry, 0, len(versions)),
			Cases:               make([]CaseEntry, 0, len(cases)),
			DeletedReplacements: deletedReplacements,
		}
		for _, c := range cases {
			out.Cases = append(out.Cases, caseEntry(c))
		}
		var previous *domain.MemoryVersion
		var previousEntities []domain.Entity
		for i := range versions {
			version := versions[i]
			entities, err := tx.EntitiesOfVersion(ctx, req.MemoryID, version.VersionNumber())
			if err != nil {
				return err
			}
			confirmed, err := tx.VersionConfirmed(ctx, req.MemoryID, version.VersionNumber())
			if err != nil {
				return err
			}
			entry := historyEntry(version, entities, previous, previousEntities)
			entry.Confirmed = confirmed
			out.Versions = append(out.Versions, entry)
			copyOf := version
			previous = &copyOf
			previousEntities = entities
		}
		return nil
	})
	if err != nil {
		return HistoryResult{}, err
	}
	return out, nil
}

func historyEntry(v domain.MemoryVersion, entities []domain.Entity, previous *domain.MemoryVersion, previousEntities []domain.Entity) VersionEntry {
	actor := v.Actor()
	return VersionEntry{
		Number:            v.VersionNumber(),
		VersionID:         v.ID(),
		Date:              v.CreatedAt(),
		ActorKind:         actor.Kind,
		PersonID:          actor.PersonID,
		AgentID:           actor.AgentID,
		DeviceID:          actor.DeviceID,
		AgentIDUnverified: actor.Kind == domain.ActorAgent,
		ProvenanceLevel:   v.ProvenanceLevel(),
		ChangedFields:     changedFields(previous, previousEntities, v, entities),
		Entities:          entities,
		Content:           v.Content(),
		Source:            v.Source(),
		MemoryType:        v.MemoryType(),
		RetrievalCue:      v.RetrievalCue(),
		Relevance:         v.Relevance(),
		EpistemicStatus:   v.EpistemicStatus(),
		Confidence:        v.Confidence(),
		ValidFrom:         v.ValidFrom(),
		ValidUntil:        v.ValidUntil(),
		ScopeComponent:    v.ScopeComponent(),
		TopicKey:          v.TopicKey(),
	}
}

// changedFields lists, in the order of §5, the versioned fields whose value
// differs from the previous version, plus confidence and the complete entity
// set of the version (D12). Every change of a memory leaves a visible trace: a
// field that changed is named here. A first version lists nothing changed
// because there is nothing before it.
func changedFields(previous *domain.MemoryVersion, previousEntities []domain.Entity, current domain.MemoryVersion, currentEntities []domain.Entity) []string {
	if previous == nil {
		return nil
	}
	var out []string
	if previous.Content() != current.Content() {
		out = append(out, "content")
	}
	if previous.RetrievalCue() != current.RetrievalCue() {
		out = append(out, "retrieval_cue")
	}
	if previous.Relevance() != current.Relevance() {
		out = append(out, "relevance")
	}
	if previous.MemoryType() != current.MemoryType() {
		out = append(out, "memory_type")
	}
	if previous.Source() != current.Source() {
		out = append(out, "source")
	}
	if previous.EpistemicStatus() != current.EpistemicStatus() {
		out = append(out, "epistemic_status")
	}
	if !sameOptionalConfidence(previous.Confidence(), current.Confidence()) {
		out = append(out, "confidence")
	}
	if previous.ProvenanceLevel() != current.ProvenanceLevel() {
		out = append(out, "provenance_level")
	}
	if !previous.ValidFrom().Equal(current.ValidFrom()) {
		out = append(out, "valid_from")
	}
	if !sameOptionalTime(previous.ValidUntil(), current.ValidUntil()) {
		out = append(out, "valid_until")
	}
	if previous.TopicKey() != current.TopicKey() {
		out = append(out, "topic_key")
	}
	if previous.ScopeComponent() != current.ScopeComponent() {
		out = append(out, "scope_component")
	}
	if !sameEntitySet(previousEntities, currentEntities) {
		out = append(out, "entities")
	}
	return out
}

func sameOptionalTime(a, b *time.Time) bool {
	if (a == nil) != (b == nil) {
		return false
	}
	if a == nil {
		return true
	}
	return a.Equal(*b)
}
