package app

import (
	"context"
	"strings"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/app/secretfilter"
	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// ContradictionLabel is an open contradiction case as get and search show it
// (§5, §12): the case id, the unordered pair of memories and the reason the
// client declared. It carries no resolver and no closure; the interface
// supplies any text (§15).
type ContradictionLabel struct {
	CaseID         domain.ID
	MemoryID       domain.ID
	SecondMemoryID domain.ID
	Reason         string
}

// RelationView is one stored relation as get returns it: its id, type, the two
// memories and the reason, when the relation carries one.
type RelationView struct {
	RelationID   domain.ID
	RelationType domain.RelationType
	FromMemoryID domain.ID
	ToMemoryID   domain.ID
	Reason       string
}

// contradictionLabelOf turns a stored contradiction label into the data get
// and search return.
func contradictionLabelOf(label port.ContradictionLabel) ContradictionLabel {
	return ContradictionLabel{
		CaseID:         label.CaseID,
		MemoryID:       label.MemoryID,
		SecondMemoryID: label.SecondMemoryID,
		Reason:         label.Reason,
	}
}

// contradictionLabelsOf turns stored labels into the data get and search
// return.
func contradictionLabelsOf(labels []port.ContradictionLabel) []ContradictionLabel {
	out := make([]ContradictionLabel, 0, len(labels))
	for _, label := range labels {
		out = append(out, contradictionLabelOf(label))
	}
	return out
}

// relationViews converts stored relations into what get returns.
func relationViews(records []port.RelationRecord) []RelationView {
	out := make([]RelationView, 0, len(records))
	for _, record := range records {
		out = append(out, RelationView{
			RelationID:   record.ID,
			RelationType: record.RelationType,
			FromMemoryID: record.FromMemoryID,
			ToMemoryID:   record.ToMemoryID,
			Reason:       record.Reason,
		})
	}
	return out
}

// visibilityProject is the project a read of the memory's relations and
// contradiction labels is scoped by: a project memory is read as its project,
// a global memory as the global visibility (empty), so a project never sees
// another project's case through a global memory (§5).
func visibilityProject(record port.MemoryRecord) domain.ID {
	if record.Scope == domain.ScopeGlobal {
		return ""
	}
	return record.ProjectID
}

// filterContradictionReason applies the secret filter of §7 to a contradiction
// reason. An empty reason is invalid_input on reason when required; a reason
// that was only a secret is secret_rejected on reason and never stored
// masked-only. The rest of the text is kept and the markers reported.
func (d Dependencies) filterContradictionReason(reason string, required bool) (string, []secretfilter.Marker, error) {
	if strings.TrimSpace(reason) == "" {
		if required {
			return "", nil, domain.NewError(domain.CodeInvalidInput, "reason", nil)
		}
		return "", nil, nil
	}
	filtered := d.filter(map[string]string{"reason": reason})
	if required && !filtered.UsefulFields["reason"] {
		return "", nil, domain.NewError(domain.CodeSecretRejected, "reason", nil)
	}
	return filtered.Values["reason"], filtered.Markers, nil
}

// relationProject decides the project of a relation or contradiction case and
// checks that the pair is allowed (§3, §5): the two memories must be of the
// same project, or global, or one project memory and one global; a relation
// touching another project's memory is not_found and never reveals that it
// exists (T148). The case belongs to the project of the project-side memory
// when one is global, to the shared project when both are of a project, and to
// no project when both are global.
func relationProject(from, to port.MemoryRecord, field string) (domain.ID, error) {
	if from.Scope == domain.ScopeProject && to.Scope == domain.ScopeProject {
		if from.ProjectID != to.ProjectID {
			return "", domain.NewError(domain.CodeNotFound, field, nil)
		}
		return from.ProjectID, nil
	}
	if from.Scope == domain.ScopeProject {
		return from.ProjectID, nil
	}
	if to.Scope == domain.ScopeProject {
		return to.ProjectID, nil
	}
	return "", nil
}

// createContradiction stores one relation of the given type and, when it is
// contradicts, the open contradiction case of the unordered pair, in the same
// transaction (§3, §5). The caller already checked the pair, the reason and
// the actor; the relation is stored first so the database trigger refuses a
// second relation while the pair's case is open, and the case is opened after
// it so the same uniqueness is enforced by the schema. Both memories stay as
// they are. It returns the relation id and, for contradicts, the case id.
func (d Dependencies) createContradiction(
	ctx context.Context,
	tx port.MemoryTx,
	from, to port.MemoryRecord,
	relationType domain.RelationType,
	reason string,
	actor domain.Actor,
	now time.Time,
	notFoundField string,
) (domain.ID, domain.ID, error) {
	projectID, err := relationProject(from, to, notFoundField)
	if err != nil {
		return "", "", err
	}
	relationID := d.IDs.NewID()
	record := port.RelationRecord{
		ID:           relationID,
		Version:      1,
		Actor:        actor,
		CreatedAt:    now,
		RelationType: relationType,
		FromMemoryID: from.ID,
		ToMemoryID:   to.ID,
		Reason:       reason,
	}
	if err := tx.InsertRelation(ctx, record); err != nil {
		return "", "", err
	}
	if relationType != domain.RelationTypeContradicts {
		return relationID, "", nil
	}

	caseID := d.IDs.NewID()
	if err := tx.InsertCase(ctx, port.CaseRecord{
		ID:             caseID,
		Version:        1,
		Actor:          actor,
		CreatedAt:      now,
		Kind:           domain.CaseKindContradiction,
		CauseCode:      domain.CaseCauseContradiction,
		ProjectID:      projectID,
		MemoryID:       from.ID,
		SecondMemoryID: to.ID,
		Reason:         reason,
		Status:         domain.CaseStatusOpen,
	}); err != nil {
		return "", "", err
	}
	return relationID, caseID, nil
}

// memoryPair reads both memories of a relation and reports a missing one as
// not_found on to_memory_id whatever memory is missing, never revealing
// whether an id exists in another project (T148): a nonexistent id and a
// foreign-project id produce the same answer.
func memoryPair(ctx context.Context, tx port.MemoryTx, fromID, toID domain.ID) (port.MemoryRecord, port.MemoryRecord, error) {
	from, err := tx.CurrentMemory(ctx, fromID)
	if err != nil {
		return port.MemoryRecord{}, port.MemoryRecord{}, notFoundField(err, "to_memory_id")
	}
	to, err := tx.CurrentMemory(ctx, toID)
	if err != nil {
		return port.MemoryRecord{}, port.MemoryRecord{}, notFoundField(err, "to_memory_id")
	}
	return from, to, nil
}

// notFoundField maps a missing memory to not_found naming field, leaving any
// other error untouched.
func notFoundField(err error, field string) error {
	if domain.IsCode(err, domain.CodeNotFound) {
		return domain.NewError(domain.CodeNotFound, field, nil)
	}
	return err
}

// isConfirmedDecisionMemory reports whether a memory is a confirmed decision
// (§5): a decision whose exact current version the user confirmed, whatever
// its stored status, so a decision that was later superseded or expired still
// protects its contradiction case (T89).
func isConfirmedDecisionMemory(ctx context.Context, tx port.MemoryTx, record port.MemoryRecord) (bool, error) {
	if record.MemoryType != domain.MemoryTypeDecision {
		return false, nil
	}
	if record.DecisionConfirmation == domain.DecisionConfirmed {
		return true, nil
	}
	version, err := tx.Version(ctx, record.ID, record.CurrentVersion)
	if err != nil {
		return false, err
	}
	confirmed, err := tx.VersionConfirmed(ctx, record.ID, version.VersionNumber())
	if err != nil {
		return false, err
	}
	return domain.IsConfirmedDecision(version.MemoryType(), record.DecisionConfirmation, confirmed, version.ProvenanceLevel()), nil
}

// contradictionVisibleCases keeps the contradiction cases a read of the memory
// may show: those of the memory's own project and those that belong to no
// project. A project memory never reveals another project's contradiction case,
// and a global memory never reveals a project's case (§5, T107). Other kinds
// keep the visibility they already had.
func contradictionVisibleCases(cases []port.CaseRecord, record port.MemoryRecord) []port.CaseRecord {
	visibility := visibilityProject(record)
	out := make([]port.CaseRecord, 0, len(cases))
	for _, c := range cases {
		if c.Kind == domain.CaseKindContradiction &&
			!c.ProjectID.IsEmpty() && (visibility.IsEmpty() || c.ProjectID != visibility) {
			continue
		}
		out = append(out, c)
	}
	return out
}

// checkRelationshipsShape validates the shape of the relationships of a save
// before anything is written (§15, D-E3-7): type and target are required,
// supersedes belongs to supersede and is refused naming the field, and a
// target that names the memory being saved cannot be known yet. The reason
// rules belong to the secret filter, which runs after this check.
func checkRelationshipsShape(relationships []RelationshipInput) error {
	for _, rel := range relationships {
		relationType := domain.RelationType(strings.TrimSpace(rel.Type))
		switch relationType {
		case domain.RelationTypeRelatesTo, domain.RelationTypeContradicts:
		case domain.RelationTypeSupersedes:
			return domain.NewError(domain.CodeInvalidInput, "relation_type", map[string]any{"available": false})
		default:
			return domain.NewError(domain.CodeInvalidInput, "relation_type", nil)
		}
		if rel.ToMemoryID.IsEmpty() {
			return domain.NewError(domain.CodeInvalidInput, "to_memory_id", nil)
		}
		if relationType == domain.RelationTypeContradicts && strings.TrimSpace(rel.Reason) == "" {
			return domain.NewError(domain.CodeInvalidInput, "reason", nil)
		}
	}
	return nil
}
