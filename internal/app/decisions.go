package app

import (
	"context"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// decisionConfirmationState returns the decision_confirmation a decision of
// the given status starts with and the confirmation its version has once the
// write lands (§5):
//
//   - a preliminary decision cannot be confirmed yet, so it is pending and
//     opens no case; completing it later opens its case (T147);
//   - an active decision that is not confirmed starts pending and opens its
//     approval case on that exact version;
//   - a declined decision is the rejection of that exact version, so a later
//     write that does not change the versioned fields never reopens a case
//     for it: only a new version opens one again (T77).
//
// A non-decision is not_applicable and opens nothing.
func decisionConfirmationState(
	kind domain.MemoryType,
	status domain.Status,
	previous domain.DecisionConfirmation,
) domain.DecisionConfirmation {
	if kind != domain.MemoryTypeDecision {
		return domain.DecisionNotApplicable
	}
	if status != domain.StatusActive {
		return domain.DecisionPending
	}
	if previous == domain.DecisionDeclined {
		return domain.DecisionDeclined
	}
	return domain.DecisionPending
}

// openDecisionCase opens the approval case of an unconfirmed active decision
// on its exact version (§5, §3). The case is opened by the actor that wrote the
// memory, points at that memory and version with proposed_for_memory_id and
// proposed_for_version, and carries no reason or proposed change: the
// proposed content is the content of the version itself (§16). At most one
// open case per cause and memory is enforced by the store's uniqueness, and a
// declined version or a non-decision opens none. It returns the id of the
// open case, or an empty id when no case applies.
func (d Dependencies) openDecisionCase(
	ctx context.Context,
	tx port.MemoryTx,
	memoryID domain.ID,
	projectID domain.ID,
	versionNumber int,
	status domain.Status,
	confirmation domain.DecisionConfirmation,
	actor domain.Actor,
	now time.Time,
) (domain.ID, error) {
	// A preliminary decision cannot be confirmed yet, so it opens no case until
	// it is completed (T147); a declined or confirmed version opens none.
	if status != domain.StatusActive || confirmation != domain.DecisionPending {
		return "", nil
	}
	// An open case is reused, never duplicated (D-E3-1), and follows the current
	// unconfirmed version: it moves to it in the same transaction (T70).
	existing, err := tx.FindOpenCaseByCause(ctx, projectID, domain.CaseCauseUnconfirmedDecision, memoryID)
	if err == nil {
		if existing.ProposedForVersion < versionNumber {
			// The single open case follows the current unconfirmed version (T70).
			_, err = tx.MoveOpenCaseVersion(ctx, existing.ID, versionNumber)
			return existing.ID, err
		}
		return existing.ID, nil
	}
	if !domain.IsCode(err, domain.CodeNotFound) {
		return "", err
	}

	caseID := d.IDs.NewID()
	record := port.CaseRecord{
		ID:                  caseID,
		Version:             1,
		Actor:               actor,
		CreatedAt:           now,
		Kind:                domain.CaseKindApproval,
		CauseCode:           domain.CaseCauseUnconfirmedDecision,
		ProjectID:           projectID,
		MemoryID:            memoryID,
		ProposedForMemoryID: memoryID,
		ProposedForVersion:  versionNumber,
		Status:              domain.CaseStatusOpen,
	}
	if err := tx.InsertCase(ctx, record); err != nil {
		return "", err
	}
	return caseID, nil
}

// caseProjectID is the project an approval case belongs to (§3, §5).
func caseProjectID(record port.MemoryRecord) domain.ID {
	if !record.ProjectID.IsEmpty() {
		return record.ProjectID
	}
	return record.OriginProjectID
}

// trustedConfirmsContent reports whether a trusted write confirms the version
// content it creates: never cited (T45, T141), never preliminary (§5).
func trustedConfirmsContent(
	trusted bool,
	provenance domain.ProvenanceLevel,
	kind domain.MemoryType,
	status domain.Status,
) bool {
	if !trusted || provenance == domain.ProvenanceCited {
		return false
	}
	if kind == domain.MemoryTypeDecision && status != domain.StatusActive {
		return false
	}
	return true
}

// confirmNewVersion writes the user confirmation of a version the trusted
// client creates (S2, §16): a global save or update carries its own
// confirm_global, and any other write through that path confirms its version
// with approve_decision when it is a decision and approve_memory otherwise.
// The confirmation names the exact memory and version and records the person
// and device that confirmed (T61b).
func (d Dependencies) confirmNewVersion(
	ctx context.Context,
	tx port.MemoryTx,
	memoryID domain.ID,
	versionNumber int,
	version domain.MemoryVersion,
	scope domain.Scope,
	actor domain.Actor,
	now time.Time,
) error {
	action := port.ActionApproveMemory
	switch {
	case scope == domain.ScopeGlobal:
		action = port.ActionConfirmGlobal
	case version.MemoryType() == domain.MemoryTypeDecision:
		action = port.ActionApproveDecision
	}
	return tx.PutConfirmation(ctx, port.ConfirmationRecord{
		ID:            d.IDs.NewID(),
		Version:       1,
		MemoryID:      memoryID,
		MemoryVersion: versionNumber,
		Action:        action,
		PersonID:      actor.PersonID,
		DeviceID:      actor.DeviceID,
		CapturedAt:    now,
		CreatedAt:     now,
	})
}

// confirmExistingVersion registers the user's confirmation on the current
// version of an existing memory when a trusted-client save turns out to be an
// exact duplicate (T58, §11): approve_decision when the memory is a decision,
// approve_memory otherwise. The version, its origin level and its authority
// are never rewritten by adding a confirmation. For a decision whose
// unconfirmed_decision approval case is still open, the case's cause is gone
// because the user confirmed that exact version: it is absorbed, closed with
// resolution='cause_gone' by the core (§5, §13), and the memory records the
// confirmed state so get and pending stop showing it as not confirmed.
func (d Dependencies) confirmExistingVersion(
	ctx context.Context,
	tx port.MemoryTx,
	existing port.MemoryRecord,
	actor domain.Actor,
	now time.Time,
) error {
	// §5: a preliminary decision cannot be confirmed until it is complete, so
	// a duplicate save of one registers no confirmation and leaves it pending.
	if existing.MemoryType == domain.MemoryTypeDecision && existing.Status != domain.StatusActive {
		return nil
	}
	action := port.ActionApproveMemory
	if existing.MemoryType == domain.MemoryTypeDecision {
		action = port.ActionApproveDecision
	}
	if err := tx.PutConfirmation(ctx, port.ConfirmationRecord{
		ID:            d.IDs.NewID(),
		Version:       1,
		MemoryID:      existing.ID,
		MemoryVersion: existing.CurrentVersion,
		Action:        action,
		PersonID:      actor.PersonID,
		DeviceID:      actor.DeviceID,
		CapturedAt:    now,
		CreatedAt:     now,
	}); err != nil {
		return err
	}
	if existing.MemoryType != domain.MemoryTypeDecision {
		return nil
	}
	version, err := tx.Version(ctx, existing.ID, existing.CurrentVersion)
	if err != nil {
		return err
	}
	updated, err := d.confirmDecisionRecord(ctx, tx, existing, version, now)
	if err != nil {
		return err
	}
	return tx.UpdateMemory(ctx, updated)
}

// confirmDecisionRecord records that the exact version of a decision is
// confirmed: the memory row becomes confirmed with the authority of the
// confirmed version and the open unconfirmed_decision case, whose cause is
// gone, is absorbed by the core (D-E3-13, §5, §13). It returns the updated
// record; the caller stores it. A non-decision is returned unchanged.
func (d Dependencies) confirmDecisionRecord(
	ctx context.Context,
	tx port.MemoryTx,
	memory port.MemoryRecord,
	version domain.MemoryVersion,
	now time.Time,
) (port.MemoryRecord, error) {
	if memory.MemoryType != domain.MemoryTypeDecision {
		return memory, nil
	}
	if err := d.absorbCase(ctx, tx, caseProjectID(memory), memory.ID, domain.CaseCauseUnconfirmedDecision, now); err != nil {
		return memory, err
	}
	updated := memory
	updated.Version = memory.Version + 1
	updated.DecisionConfirmation = domain.DecisionConfirmed
	updated.Authority = version.Authority(true)
	updated.UpdatedAt = now
	return updated, nil
}

// absorbCase closes the open approval case of the given cause of a memory when
// the user's own confirmation has made its cause disappear (§5, §13, D-E3-13).
// The core closes it with resolution='cause_gone' and the stable reason
// confirmed_by_user; an absent open case is not an error.
func (d Dependencies) absorbCase(
	ctx context.Context,
	tx port.MemoryTx,
	projectID domain.ID,
	memoryID domain.ID,
	cause domain.CaseCause,
	now time.Time,
) error {
	return d.absorbCaseWithReason(ctx, tx, projectID, memoryID, cause, "confirmed_by_user", now)
}

// absorbCaseWithReason closes the open case of the given cause of a memory
// with resolution='cause_gone' and the given recorded reason. An absent open
// case is not an error.
func (d Dependencies) absorbCaseWithReason(
	ctx context.Context,
	tx port.MemoryTx,
	projectID domain.ID,
	memoryID domain.ID,
	cause domain.CaseCause,
	reason string,
	now time.Time,
) error {
	open, err := tx.FindOpenCaseByCause(ctx, projectID, cause, memoryID)
	switch {
	case err == nil:
	case domain.IsCode(err, domain.CodeNotFound):
		return nil
	default:
		return err
	}
	_, err = tx.CloseCase(ctx, port.CaseClosure{
		CaseID:           open.ID,
		Resolution:       domain.CaseResolutionCauseGone,
		ResolutionReason: reason,
		Actor:            domain.Actor{Kind: domain.ActorMnemora, DeviceID: "mnemora"},
		ResolvedAt:       now,
	})
	return err
}

// decisionResponse computes what save and update answer for a memory version
// after the write: the effective provenance level and authority of the version
// (raised to selected / user_confirmed when the user confirmed that exact
// version, §5), its stored origin level never changing. confirmed is whether a
// confirmation row of the version actions names this exact memory and
// version.
func decisionResponse(version domain.MemoryVersion, confirmed bool) (domain.ProvenanceLevel, domain.Authority) {
	return version.EffectiveProvenance(confirmed), version.Authority(confirmed)
}
