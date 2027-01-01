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

// decisionResponse computes what save and update answer for a memory version
// after the write: the effective provenance level and authority of the version
// (raised to selected / user_confirmed when the user confirmed that exact
// version, §5), its stored origin level never changing. confirmed is whether a
// confirmation row of the version actions names this exact memory and
// version.
func decisionResponse(version domain.MemoryVersion, confirmed bool) (domain.ProvenanceLevel, domain.Authority) {
	return version.EffectiveProvenance(confirmed), version.Authority(confirmed)
}
