package app

import (
	"context"
	"sort"
	"strings"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// DeleteTarget is one linked memory deleted together with the main one: its
// id, the version and the state mark delete_preview showed for it.
type DeleteTarget struct {
	MemoryID        domain.ID
	ExpectedVersion int
	StateMark       string
}

// DeleteRequest is the input of delete (§15): the memory to delete, the
// version and state mark delete_preview showed, the reason from the fixed list
// and the idempotency key. Also names linked memories deleted in the same
// operation: everything is checked and deleted together or nothing is (user
// decision 2027-01-01, all or nothing in one operation). Actor kind is fixed
// by the entry point (D8).
type DeleteRequest struct {
	Actor           domain.Actor
	MemoryID        domain.ID
	ExpectedVersion int
	StateMark       string
	ReasonCode      domain.ReasonCode
	IdempotencyKey  string
	Also            []DeleteTarget
}

// DeletedMemory is one of the Also memories the operation deleted: its id, the
// cases closed and candidates rejected by its deletion, and its effects.
type DeletedMemory struct {
	MemoryID             domain.ID
	ClosedCaseIDs        []domain.ID
	RejectedCandidateIDs []domain.ID
	Effects              []DeleteEffect
}

// DeleteResult is the answer of delete (§15): the deleted memory, its
// deletion instant and reason, the cases closed by the deletion, the rejected
// candidates and the physical cleanup outcome.
type DeleteResult struct {
	MemoryID             domain.ID
	DeletedAt            time.Time
	ReasonCode           domain.ReasonCode
	ClosedCaseIDs        []domain.ID
	RejectedCandidateIDs []domain.ID
	Effects              []DeleteEffect
	Also                 []DeletedMemory
	PhysicalCleanup      port.PhysicalCleanupResult
}

// delete is the use case behind both entry points (§14, §15). Only a person
// through the trusted entry point may call it: anyone else gets forbidden on
// memory_id before any other validation, the actor's included (D-E5-14).
//
// The request is validated, then fingerprinted over the memory id only (in
// delete no fingerprint of the request is stored: the same key answers the
// stored result and the same key with another memory is idempotency_conflict;
// §3, D-E5-5). The whole deletion runs in one write transaction; after it
// commits the physical cleanup runs and the stored result never depends on it.
func (d Dependencies) delete(ctx context.Context, req DeleteRequest, trusted bool) (DeleteResult, error) {
	if !trusted || req.Actor.Kind != domain.ActorPerson {
		return DeleteResult{}, domain.NewError(domain.CodeForbidden, "memory_id", nil)
	}
	if err := req.Actor.Validate(); err != nil {
		return DeleteResult{}, err
	}
	if req.MemoryID.IsEmpty() {
		return DeleteResult{}, domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	if req.ExpectedVersion < 1 {
		return DeleteResult{}, domain.NewError(domain.CodeInvalidInput, "expected_version", nil)
	}
	if strings.TrimSpace(req.StateMark) == "" {
		return DeleteResult{}, domain.NewError(domain.CodeInvalidInput, "state_mark", nil)
	}
	reason := domain.ReasonCode(strings.TrimSpace(string(req.ReasonCode)))
	if !reason.Valid() {
		return DeleteResult{}, domain.NewError(domain.CodeInvalidInput, "reason_code", nil)
	}
	if strings.TrimSpace(req.IdempotencyKey) == "" {
		return DeleteResult{}, domain.NewError(domain.CodeInvalidInput, "idempotency_key", nil)
	}
	// Every Also target must be complete, unique and different from the main
	// memory, before anything is read or written.
	seenAlso := make(map[domain.ID]bool, len(req.Also))
	for _, target := range req.Also {
		if target.MemoryID.IsEmpty() || target.MemoryID == req.MemoryID ||
			target.ExpectedVersion < 1 || strings.TrimSpace(target.StateMark) == "" {
			return DeleteResult{}, domain.NewError(domain.CodeInvalidInput, "also", nil)
		}
		if seenAlso[target.MemoryID] {
			return DeleteResult{}, domain.NewError(domain.CodeInvalidInput, "also", nil)
		}
		seenAlso[target.MemoryID] = true
	}

	// The fingerprint covers the memory id and the sorted Also ids; with no
	// Also it is exactly the memory id alone, as before.
	fingerprintRequest := struct {
		MemoryID domain.ID   `json:"memory_id"`
		Also     []domain.ID `json:"also,omitempty"`
	}{MemoryID: req.MemoryID}
	for _, target := range req.Also {
		fingerprintRequest.Also = append(fingerprintRequest.Also, target.MemoryID)
	}
	sort.Slice(fingerprintRequest.Also, func(i, j int) bool {
		return fingerprintRequest.Also[i] < fingerprintRequest.Also[j]
	})

	result, err := withIdempotency(ctx, d, "delete", req.IdempotencyKey, fingerprintRequest,
		func(ctx context.Context, tx port.MemoryTx) (DeleteResult, error) {
			return d.applyDelete(ctx, tx, req, reason)
		})
	if err != nil {
		return DeleteResult{}, err
	}
	// The physical cleanup runs after the commit, on every call including a
	// replay, and its outcome is the answer only: it is never stored.
	cleanup, cleanupErr := d.Store.PhysicalCleanup(ctx)
	if cleanupErr != nil {
		cleanup = port.PhysicalCleanupIncomplete
	}
	result.PhysicalCleanup = cleanup
	return result, nil
}

// applyDelete runs the whole deletion inside the write transaction, for the
// main memory and every Also memory together (all or nothing): it reads and
// checks the version and state mark of EVERY target before any write, checks
// that every Also memory is in the main memory's visible linked list, and then
// deletes the Also ones in the given order and the main one last through the
// same per-memory work. Each memory keeps its own record, its cases, its
// candidates and its effects. Any refusal writes nothing.
func (d Dependencies) applyDelete(
	ctx context.Context,
	tx port.MemoryTx,
	req DeleteRequest,
	reason domain.ReasonCode,
) (DeleteResult, error) {
	now := d.now()
	mainState, err := d.readDeleteState(ctx, tx, req.MemoryID, now)
	if err != nil {
		return DeleteResult{}, err
	}
	if err := checkDeleteState(mainState, req.ExpectedVersion, req.StateMark); err != nil {
		return DeleteResult{}, err
	}
	for _, target := range req.Also {
		state, err := d.readDeleteState(ctx, tx, target.MemoryID, now)
		if err != nil {
			return DeleteResult{}, err
		}
		if err := checkDeleteState(state, target.ExpectedVersion, target.StateMark); err != nil {
			return DeleteResult{}, err
		}
	}

	// Every Also memory must be in the main memory's visible linked list, as
	// delete_preview showed it.
	linked, _, err := d.deleteLinked(ctx, tx, mainState.record, mainState.relations, mainState.candidates, mainState.naming)
	if err != nil {
		return DeleteResult{}, err
	}
	linkedIDs := make(map[domain.ID]bool, len(linked))
	for _, entry := range linked {
		linkedIDs[entry.MemoryID] = true
	}
	for _, target := range req.Also {
		if !linkedIDs[target.MemoryID] {
			return DeleteResult{}, domain.NewError(domain.CodeInvalidInput, "also", nil)
		}
	}

	// The Also memories go first, in the given order, each one re-read right
	// before its own work: the checks above already compared their marks, and
	// only this transaction can have changed them since.
	alsoResults := make([]DeletedMemory, 0, len(req.Also))
	for _, target := range req.Also {
		state, err := d.readDeleteState(ctx, tx, target.MemoryID, now)
		if err != nil {
			return DeleteResult{}, err
		}
		one, err := d.deleteOneMemory(ctx, tx, state, req.Actor, reason, now)
		if err != nil {
			return DeleteResult{}, err
		}
		alsoResults = append(alsoResults, DeletedMemory{
			MemoryID:             state.record.ID,
			ClosedCaseIDs:        one.closedCaseIDs,
			RejectedCandidateIDs: one.rejectedCandidateIDs,
			Effects:              one.effects,
		})
	}

	mainState, err = d.readDeleteState(ctx, tx, req.MemoryID, now)
	if err != nil {
		return DeleteResult{}, err
	}
	mainOne, err := d.deleteOneMemory(ctx, tx, mainState, req.Actor, reason, now)
	if err != nil {
		return DeleteResult{}, err
	}
	if err := tx.MarkCleanupPending(ctx); err != nil {
		return DeleteResult{}, err
	}

	return DeleteResult{
		MemoryID:             mainState.record.ID,
		DeletedAt:            now,
		ReasonCode:           reason,
		ClosedCaseIDs:        mainOne.closedCaseIDs,
		RejectedCandidateIDs: mainOne.rejectedCandidateIDs,
		Effects:              mainOne.effects,
		Also:                 alsoResults,
		PhysicalCleanup:      port.PhysicalCleanupComplete,
	}, nil
}

// checkDeleteState compares a memory's current version and state mark with
// what the caller gave: a difference is version_conflict naming the field and
// carrying the memory id and its current version.
func checkDeleteState(state deleteReadState, expectedVersion int, stateMark string) error {
	data := map[string]any{
		"current_version": state.record.CurrentVersion,
		"memory_id":       state.record.ID,
	}
	if state.record.CurrentVersion != expectedVersion {
		return domain.NewError(domain.CodeVersionConflict, "expected_version", data)
	}
	if state.stateMark != stateMark {
		return domain.NewError(domain.CodeVersionConflict, "state_mark", data)
	}
	return nil
}

// deletedOne is what deleting one memory reported: its closed cases, its
// rejected candidates and its effects.
type deletedOne struct {
	closedCaseIDs        []domain.ID
	rejectedCandidateIDs []domain.ID
	effects              []DeleteEffect
}

// deleteOneMemory does the per-memory deletion work for one already-read state:
// it closes every open case of the memory and every naming case with
// memory_deleted, rejects pending candidates, writes the permanent deletion
// mark, redacts the idempotency keys that name the memory, blanks closed case
// text, deletes the memory rows and applies what the deletion does to the
// previous memories it had replaced.
func (d Dependencies) deleteOneMemory(
	ctx context.Context,
	tx port.MemoryTx,
	state deleteReadState,
	actor domain.Actor,
	reason domain.ReasonCode,
	now time.Time,
) (deletedOne, error) {
	effects := state.effects
	// §14: every open case of the memory is closed with memory_deleted, actor
	// the person; the naming cases of other memories too. Already closed cases
	// keep their closure and only lose their text, once blanked below.
	closedCaseIDs := make([]domain.ID, 0)
	closed := map[domain.ID]bool{}
	for _, c := range state.cases {
		if c.Status != domain.CaseStatusOpen {
			continue
		}
		if _, err := tx.CloseCase(ctx, port.CaseClosure{
			CaseID:           c.ID,
			Resolution:       domain.CaseResolutionMemoryDeleted,
			ResolutionReason: "",
			Actor:            actor,
			ResolvedAt:       now,
		}); err != nil {
			return deletedOne{}, err
		}
		closed[c.ID] = true
		closedCaseIDs = append(closedCaseIDs, c.ID)
	}
	for _, c := range state.naming {
		if closed[c.ID] {
			continue
		}
		if _, err := tx.CloseCase(ctx, port.CaseClosure{
			CaseID:           c.ID,
			Resolution:       domain.CaseResolutionMemoryDeleted,
			ResolutionReason: "",
			Actor:            actor,
			ResolvedAt:       now,
		}); err != nil {
			return deletedOne{}, err
		}
		closed[c.ID] = true
		closedCaseIDs = append(closedCaseIDs, c.ID)
	}

	// §14: a new-content candidate proposed for the deleted memory is rejected,
	// declined and kept.
	rejectedCandidateIDs := make([]domain.ID, 0)
	for _, candidate := range state.candidates {
		if candidate.ProposalState != domain.ProposalPendingApproval {
			continue
		}
		if err := d.rejectCandidateRow(ctx, tx, candidate, now); err != nil {
			return deletedOne{}, err
		}
		rejectedCandidateIDs = append(rejectedCandidateIDs, candidate.ID)
	}

	// §14: the permanent mark. Created time and creator come from version 1,
	// the last status, effective provenance and authority from the current
	// state, and the replaced/replacing ids from the supersedes relations read
	// before the relation rows are deleted.
	first, err := tx.Version(ctx, state.record.ID, 1)
	if err != nil {
		return deletedOne{}, err
	}
	confirmed, err := tx.VersionConfirmed(ctx, state.record.ID, state.version.VersionNumber())
	if err != nil {
		return deletedOne{}, err
	}
	provenanceLevel, authority := decisionResponse(state.version, confirmed)
	replaced, replacing := supersedesIDs(state.relations, state.record.ID)
	mark := port.DeletionMark{
		MemoryID:           state.record.ID,
		MemoryType:         state.record.MemoryType,
		Scope:              state.record.Scope,
		ProjectID:          state.record.ProjectID,
		OriginProjectID:    state.record.OriginProjectID,
		CreatedAt:          first.CreatedAt(),
		CreatedBy:          first.Actor(),
		LastStatus:         state.record.Status,
		ProvenanceLevel:    provenanceLevel,
		Authority:          authority,
		VersionCount:       len(state.versions),
		ValidFrom:          state.version.ValidFrom(),
		ValidUntil:         state.record.ValidUntil,
		ReplacedMemoryIDs:  replaced,
		ReplacingMemoryIDs: replacing,
		DeletedAt:          now,
		DeletedByPersonID:  actor.PersonID,
		DeletedByDeviceID:  actor.DeviceID,
		ReasonCode:         reason,
	}
	if err := tx.InsertDeletionMark(ctx, mark); err != nil {
		return deletedOne{}, err
	}

	// §14: the keys whose stored result names the memory or any of its
	// relations and cases keep only their key and operation.
	related := make([]domain.ID, 0, len(state.relations)+len(state.cases))
	for _, rel := range state.relations {
		related = append(related, rel.ID)
	}
	for _, c := range state.cases {
		related = append(related, c.ID)
	}
	for _, c := range state.naming {
		related = append(related, c.ID)
	}
	if err := tx.RedactIdempotencyFor(ctx, state.record.ID, related); err != nil {
		return deletedOne{}, err
	}
	if err := tx.BlankClosedCaseText(ctx, state.record.ID); err != nil {
		return deletedOne{}, err
	}
	if err := tx.DeleteMemory(ctx, state.record.ID); err != nil {
		return deletedOne{}, err
	}
	// §14: after the deleted memory's rows are gone, apply what its deletion
	// does to the previous memories it had replaced.
	if err := d.applyDeleteEffects(ctx, tx, effects, actor, now); err != nil {
		return deletedOne{}, err
	}
	return deletedOne{
		closedCaseIDs:        closedCaseIDs,
		rejectedCandidateIDs: rejectedCandidateIDs,
		effects:              effects,
	}, nil
}

// supersedesIDs returns the ids of the memories the deleted memory replaced
// and the ids of the memories that replaced it, read from the supersedes
// relations touching it.
func supersedesIDs(relations []port.RelationRecord, memoryID domain.ID) (replaced, replacing []domain.ID) {
	for _, rel := range relations {
		if rel.RelationType != domain.RelationTypeSupersedes {
			continue
		}
		if rel.FromMemoryID == memoryID {
			replaced = append(replaced, rel.ToMemoryID)
		}
		if rel.ToMemoryID == memoryID {
			replacing = append(replacing, rel.FromMemoryID)
		}
	}
	return replaced, replacing
}
