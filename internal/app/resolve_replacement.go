package app

import (
	"context"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// resolveReplacementProposal applies the approval or rejection of a replacement
// proposal (§5, E4T4). The case names the memory proposed as replacement and
// the version it was proposed for; both must still hold when approving.
//
// Approving (T95, T157, T162, T163): the proposed memory becomes the
// replacement. A new-content candidate becomes proposal_state='approved'; its
// start changes (approval instant or its explicit later valid_from), so because
// versions are immutable it gets a new version with provenance_level selected
// and the user confirmation, carrying the same content, entities and evidence.
// An existing replacement is confirmed in the same transaction without a new
// version: an unconfirmed decision through the same path resolve approved uses
// for its unconfirmed_decision case (the exact recorded version confirmed, its
// case closed once with cause_gone), a non-decision through the trusted
// confirmation of its current version (approve_memory), and an already
// confirmed memory is left as it is. The confirmed memory is closed through the
// same closeReplacedMemory helper the direct supersede uses, with the closing
// instant never before the approval instant; the absorbed unconfirmed_decision
// case is the only one closed.
//
// Rejecting (T96): the confirmed memory is untouched. A new-content candidate
// becomes proposal_state='rejected' and decision_confirmation='declined',
// never in force and kept in history; an existing replacement is unchanged.
func (d Dependencies) resolveReplacementProposal(
	ctx context.Context,
	tx port.MemoryTx,
	record port.CaseRecord,
	req ResolveRequest,
	old port.MemoryRecord,
	oldVersion domain.MemoryVersion,
	now time.Time,
	result ResolveResult,
	codeState codeStateWrite,
) (ResolveResult, error) {
	replacementID, proposedVersion := replacementProposalTarget(record)
	if replacementID.IsEmpty() || proposedVersion < 1 {
		return ResolveResult{}, domain.NewError(domain.CodeInvalidInput, "proposed_change", nil)
	}
	if req.Resolution == domain.CaseResolutionRejected {
		return d.rejectReplacementProposal(ctx, tx, record, replacementID, old, now, result)
	}
	if req.ExpectedVersion < 1 {
		return ResolveResult{}, domain.NewError(domain.CodeInvalidInput, "expected_version", nil)
	}
	if req.ExpectedVersion != record.ProposedForVersion || req.ExpectedVersion != old.CurrentVersion {
		return ResolveResult{}, domain.NewError(domain.CodeVersionConflict, "expected_version",
			map[string]any{"current_version": old.CurrentVersion})
	}
	// §4, §5: a confirmed memory that is superseded or no longer in force never
	// receives an approved replacement, even with a matching expected_version.
	if !memoryInForce(old, now) {
		return ResolveResult{}, domain.NewError(domain.CodeVersionConflict, "memory_id",
			map[string]any{"current_version": old.CurrentVersion})
	}
	// §3, D-E4-9: a replaced memory has at most one vigente supersedes
	// relation; the check lives in the transaction like in supersede.
	relations, err := tx.ListRelations(ctx, old.ID, visibilityProject(old))
	if err != nil {
		return ResolveResult{}, err
	}
	for _, rel := range relations {
		if rel.RelationType == domain.RelationTypeSupersedes && rel.ToMemoryID == old.ID {
			return ResolveResult{}, domain.NewError(domain.CodeVersionConflict, "memory_id",
				map[string]any{"current_version": old.CurrentVersion})
		}
	}

	candidate, err := tx.CurrentMemory(ctx, replacementID)
	if err != nil {
		return ResolveResult{}, domain.NewError(domain.CodeVersionConflict, "replacement_id", nil)
	}
	// §3, D-E4-1: the scope restriction is checked again at approval, exactly
	// like the direct supersede: another project is not_found and project
	// against global is invalid_input.
	switch {
	case old.Scope == domain.ScopeProject && candidate.Scope == domain.ScopeProject &&
		old.ProjectID != candidate.ProjectID:
		return ResolveResult{}, domain.NewError(domain.CodeNotFound, "replacement_id", nil)
	case (old.Scope == domain.ScopeProject) != (candidate.Scope == domain.ScopeProject):
		return ResolveResult{}, domain.NewError(domain.CodeInvalidInput, "replacement_id", nil)
	}
	// D-E4-22: the proposed memory must still be at the version the case
	// recorded, and that version must be the current one.
	if candidate.CurrentVersion != proposedVersion || candidate.ProposalState == domain.ProposalRejected {
		return ResolveResult{}, domain.NewError(domain.CodeVersionConflict, "replacement_id",
			map[string]any{"current_version": candidate.CurrentVersion})
	}
	candidateVersion, err := tx.Version(ctx, candidate.ID, proposedVersion)
	if err != nil {
		return ResolveResult{}, domain.NewError(domain.CodeVersionConflict, "replacement_id", nil)
	}
	newContent := candidate.ProposalState == domain.ProposalPendingApproval
	if newContent {
		// §4: a candidate in pending_approval is not in force yet; the recorded
		// version must be the current one, the candidate must still be pending
		// and its own valid_until must not have passed at approval (E4T4 fix 4).
		if candidate.Status == domain.StatusSuperseded || candidate.Status == domain.StatusExpired ||
			(candidateVersion.ValidUntil() != nil && !candidateVersion.ValidUntil().After(now)) {
			return ResolveResult{}, domain.NewError(domain.CodeVersionConflict, "replacement_id",
				map[string]any{"current_version": candidate.CurrentVersion})
		}
	} else if !replacementEligible(candidate, now) {
		// An existing replacement that already ended or was replaced is no
		// longer eligible, like in supersede.
		return ResolveResult{}, domain.NewError(domain.CodeVersionConflict, "replacement_id",
			map[string]any{"current_version": candidate.CurrentVersion})
	}

	replacementStart := candidateVersion.ValidFrom()
	if newContent {
		// §5, D-E4-19: new content ALWAYS goes through a new version, because
		// versions are immutable and the start changes: the later of its
		// explicit valid_from (a valid_from after its created_at was explicit)
		// and the approval instant. An explicit start that already passed
		// becomes the approval instant, never earlier.
		explicit := time.Time{}
		if candidateVersion.ValidFrom().After(candidateVersion.CreatedAt()) {
			explicit = candidateVersion.ValidFrom()
		}
		replacementStart = now
		if explicit.After(replacementStart) {
			replacementStart = explicit
		}
		if _, err := d.insertApprovedCandidateVersion(ctx, tx, candidate, candidateVersion, replacementStart,
			candidateVersion.ValidUntil(), domain.ProposalApproved, req.Actor, now, codeState); err != nil {
			return ResolveResult{}, err
		}
	} else {
		// Existing replacement: no new version is inserted. An unconfirmed
		// decision is confirmed on the exact recorded version through the same
		// path resolve approved uses for its unconfirmed_decision case; a
		// non-decision is confirmed the way a trusted duplicate save confirms
		// its version; an already confirmed memory is left as it is.
		confirmed, err := isConfirmedDecisionMemory(ctx, tx, candidate)
		if err != nil {
			return ResolveResult{}, err
		}
		if confirmed {
			// An open unconfirmed_decision case is still absorbed, as cause_gone
			// is measured by the confirmation itself.
			if err := d.absorbCaseWithReason(ctx, tx, caseProjectID(candidate), candidate.ID,
				domain.CaseCauseUnconfirmedDecision, "confirmed_by_user", now); err != nil {
				return ResolveResult{}, err
			}
		} else if candidate.MemoryType == domain.MemoryTypeDecision {
			candidateResult := result
			candidateResult.MemoryID = candidate.ID
			if _, err := d.resolveUnconfirmedDecision(ctx, tx,
				port.CaseRecord{
					ID:                  record.ID,
					ProposedForMemoryID: candidate.ID,
					ProposedForVersion:  candidateVersion.VersionNumber(),
				},
				ResolveRequest{
					Actor:           req.Actor,
					ExpectedVersion: candidateVersion.VersionNumber(),
					Resolution:      domain.CaseResolutionApproved,
				},
				candidate, candidateVersion, now, candidateResult); err != nil {
				return ResolveResult{}, err
			}
			// Close the candidate's own open unconfirmed_decision case once with
			// cause_gone; other open cases stay open.
			if err := d.absorbCaseWithReason(ctx, tx, caseProjectID(candidate), candidate.ID,
				domain.CaseCauseUnconfirmedDecision, "confirmed_by_user", now); err != nil {
				return ResolveResult{}, err
			}
		} else {
			if err := d.confirmExistingVersion(ctx, tx, candidate, req.Actor, now); err != nil {
				return ResolveResult{}, err
			}
		}
	}

	// E4T4 fix 1: on approval the closing instant is never before the approval
	// instant, for both kinds: the confirmed memory is never closed
	// retroactively. The direct supersede keeps its own rule.
	if replacementStart.Before(now) {
		replacementStart = now
	}
	relationID, until, err := d.closeReplacedMemory(ctx, tx, old, candidate.ID, replacementStart, req.Actor, now)
	if err != nil {
		return ResolveResult{}, err
	}
	// §13: the confirmed memory left force through closeReplacedMemory, which
	// curated it; the candidate's own curation ran on its new version.
	result.MemoryID = candidate.ID
	result.ReplacementID = candidate.ID
	result.ValidUntil = &until
	result.RelationID = relationID
	result.ResolvedAt = now
	// One place for every branch: report what the stored row and its current
	// version say now, never a copy read before the writes.
	stored, err := tx.CurrentMemory(ctx, candidate.ID)
	if err != nil {
		return ResolveResult{}, err
	}
	storedVersion, err := tx.Version(ctx, candidate.ID, stored.CurrentVersion)
	if err != nil {
		return ResolveResult{}, err
	}
	confirmed, err := tx.VersionConfirmed(ctx, candidate.ID, storedVersion.VersionNumber())
	if err != nil {
		return ResolveResult{}, err
	}
	result.Version = storedVersion.VersionNumber()
	result.DecisionConfirmation = stored.DecisionConfirmation
	result.ProvenanceLevel = storedVersion.EffectiveProvenance(confirmed)
	result.Authority = storedVersion.Authority(confirmed)
	return result, nil
}

// rejectReplacementProposal marks a new-content candidate rejected and declined
// and leaves an existing replacement untouched (§5, T96). The confirmed memory
// is untouched either way. The rejection is stamped with the transaction's own
// instant `now`, the same one the closed case records, never a fresh clock read.
func (d Dependencies) rejectReplacementProposal(
	ctx context.Context,
	tx port.MemoryTx,
	record port.CaseRecord,
	replacementID domain.ID,
	old port.MemoryRecord,
	now time.Time,
	result ResolveResult,
) (ResolveResult, error) {
	candidate, err := tx.CurrentMemory(ctx, replacementID)
	if err != nil {
		return ResolveResult{}, domain.NewError(domain.CodeNotFound, "replacement_id", nil)
	}
	result.MemoryID = candidate.ID
	result.ReplacementID = candidate.ID
	if candidate.ProposalState != domain.ProposalPendingApproval {
		// D-E4-14: an existing replacement is not a candidate, so rejection
		// leaves it exactly as it was, with its own confirmation and version.
		v, err := tx.Version(ctx, candidate.ID, candidate.CurrentVersion)
		if err != nil {
			return ResolveResult{}, err
		}
		confirmed, err := tx.VersionConfirmed(ctx, candidate.ID, v.VersionNumber())
		if err != nil {
			return ResolveResult{}, err
		}
		result.Version = v.VersionNumber()
		result.DecisionConfirmation = candidate.DecisionConfirmation
		result.ProvenanceLevel = v.EffectiveProvenance(confirmed)
		result.Authority = v.Authority(confirmed)
		return result, nil
	}
	if err := d.rejectCandidateRow(ctx, tx, candidate, now); err != nil {
		return ResolveResult{}, err
	}
	result.Version = candidate.CurrentVersion
	result.DecisionConfirmation = rejectedCandidateConfirmation(candidate.MemoryType)
	result.ProvenanceLevel = domain.ProvenanceDeclared
	result.Authority = domain.AuthorityAgentDeclared
	return result, nil
}

// rejectedCandidateConfirmation returns the decision_confirmation a rejected
// candidate carries: declined for a decision, and the not_applicable that
// domain.InitialDecisionConfirmation gives every other memory_type (including
// the empty type of a preliminary memory), as the schema requires.
func rejectedCandidateConfirmation(kind domain.MemoryType) domain.DecisionConfirmation {
	if kind == domain.MemoryTypeDecision {
		return domain.DecisionDeclined
	}
	return domain.InitialDecisionConfirmation(kind)
}

// rejectCandidateRow marks one pending new-content candidate rejected and
// declined at now. It is shared by rejecting a replacement proposal and by
// deleting the memory the candidate was proposed for (§14).
func (d Dependencies) rejectCandidateRow(
	ctx context.Context,
	tx port.MemoryTx,
	candidate port.MemoryRecord,
	now time.Time,
) error {
	updated := candidate
	updated.Version = candidate.Version + 1
	updated.ProposalState = domain.ProposalRejected
	updated.DecisionConfirmation = rejectedCandidateConfirmation(candidate.MemoryType)
	updated.UpdatedAt = now
	return tx.UpdateMemory(ctx, updated)
}

// insertApprovedCandidateVersion inserts a new selected version of record at
// start, keeping the content, entities and evidence of version record: the
// evidence rows of that version are re-added for the new version (E4T4 fix 3),
// so get keeps showing them and the epistemic status stays justified. It
// updates the memory row (with proposalState and validUntil as given) and
// writes its confirmation. It is shared by approving a new-content replacement
// candidate (proposalState approved) and by resolving a succession case that
// restores the previous memory (keeping its own proposal state).
func (d Dependencies) insertApprovedCandidateVersion(
	ctx context.Context,
	tx port.MemoryTx,
	candidate port.MemoryRecord,
	candidateVersion domain.MemoryVersion,
	start time.Time,
	validUntil *time.Time,
	proposalState domain.ProposalState,
	actor domain.Actor,
	now time.Time,
	codeState codeStateWrite,
) (domain.MemoryVersion, error) {
	entities, err := tx.EntitiesOfVersion(ctx, candidate.ID, candidateVersion.VersionNumber())
	if err != nil {
		return domain.MemoryVersion{}, err
	}
	created, err := domain.NewVersion(domain.VersionInput{
		ID:              d.IDs.NewID(),
		Version:         1,
		Actor:           actor,
		CreatedAt:       now,
		MemoryID:        candidate.ID,
		VersionNumber:   candidate.CurrentVersion + 1,
		Content:         candidateVersion.Content(),
		Source:          candidateVersion.Source(),
		MemoryType:      candidateVersion.MemoryType(),
		ScopeComponent:  candidateVersion.ScopeComponent(),
		TopicKey:        candidateVersion.TopicKey(),
		ProvenanceLevel: domain.ProvenanceSelected,
		EpistemicStatus: candidateVersion.EpistemicStatus(),
		RetrievalCue:    candidateVersion.RetrievalCue(),
		Relevance:       candidateVersion.Relevance(),
		Confidence:      candidateVersion.Confidence(),
		ValidFrom:       start,
		ValidUntil:      validUntil,
		Dirty:           codeState.Dirty,
		Commit:          codeState.Commit,
	})
	if err != nil {
		return domain.MemoryVersion{}, err
	}
	if err := tx.InsertVersion(ctx, created); err != nil {
		return domain.MemoryVersion{}, err
	}
	// §9: the new version keeps the files and fingerprints of the version it
	// derives from, without touching the immutable rows of that version.
	if err := d.copyCodeStateFiles(ctx, tx, candidateVersion.ID(), created.ID()); err != nil {
		return domain.MemoryVersion{}, err
	}
	for _, entity := range entities {
		if err := tx.LinkEntity(ctx, port.MemoryEntityLink{
			MemoryID:      candidate.ID,
			VersionNumber: created.VersionNumber(),
			EntityID:      entity.ID(),
		}); err != nil {
			return domain.MemoryVersion{}, err
		}
	}
	// Evidence belongs to the version it supports, and the immutable rows stay.
	// The new version carries the same content, so the evidence of the
	// candidate's recorded version is re-added for the new version: without it
	// get would show no evidence for the version in force and a verified_fact
	// would be lowered to inference (E4T4 fix 3).
	records, err := tx.ListEvidence(ctx, candidate.ID, evidenceVisibilityProject(candidate))
	if err != nil {
		return domain.MemoryVersion{}, err
	}
	readded := 0
	for _, record := range records {
		if record.AddedAtVersion != candidateVersion.VersionNumber() {
			continue
		}
		readded++
		if err := tx.InsertEvidence(ctx, port.EvidenceRecord{
			ID:             d.IDs.NewID(),
			Version:        1,
			Actor:          actor,
			CreatedAt:      now,
			MemoryID:       candidate.ID,
			AddedAtVersion: created.VersionNumber(),
			Kind:           record.Kind,
			Origin:         record.Origin,
			Command:        record.Command,
			ExitCode:       record.ExitCode,
			Commit:         record.Commit,
			CapturedAt:     record.CapturedAt,
			FilePath:       record.FilePath,
			Fingerprint:    record.Fingerprint,
			Excerpt:        record.Excerpt,
			URL:            record.URL,
			SourceName:     record.SourceName,
			SourceVersion:  record.SourceVersion,
			RetrievedAt:    record.RetrievedAt,
		}); err != nil {
			return domain.MemoryVersion{}, err
		}
	}
	completeness := domain.EvaluateCompletenessWithEvidence(created, readded > 0)
	confirmation := decisionConfirmationState(created.MemoryType(), completeness.Status, "")
	if created.MemoryType() == domain.MemoryTypeDecision && completeness.Status == domain.StatusActive {
		confirmation = domain.DecisionConfirmed
	}
	updated := candidate
	updated.Version = candidate.Version + 1
	updated.CurrentVersion = created.VersionNumber()
	updated.ProposalState = proposalState
	updated.Status = completeness.Status
	updated.ScopeComponent = created.ScopeComponent()
	updated.TopicKey = created.TopicKey()
	updated.MemoryType = created.MemoryType()
	updated.Authority = created.Authority(true)
	updated.DecisionConfirmation = confirmation
	updated.ValidFrom = created.ValidFrom()
	updated.ValidUntil = created.ValidUntil()
	updated.UpdatedAt = now
	if err := tx.UpdateMemory(ctx, updated); err != nil {
		return domain.MemoryVersion{}, err
	}
	if err := d.confirmNewVersion(ctx, tx, candidate.ID, created.VersionNumber(), created,
		candidate.Scope, actor, now); err != nil {
		return domain.MemoryVersion{}, err
	}
	// §13: approving a replacement candidate and restoring a memory both leave
	// this memory in force, so its mechanical curation runs here.
	if err := d.curateMechanical(ctx, tx, candidate.ID, now); err != nil {
		return domain.MemoryVersion{}, err
	}
	return created, nil
}
