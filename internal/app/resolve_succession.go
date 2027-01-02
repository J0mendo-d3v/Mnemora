package app

import (
	"context"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/app/secretfilter"
	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// applyResolveSuccession resolves one succession case (§14): the person
// approves restoring the previous memory whose applied replacement was
// deleted, or rejects leaving it superseded.
//
// Approving inserts a NEW version of the previous memory from the last one,
// valid from now, keeping its content, entities and evidence, with provenance
// selected and the user's confirmation; the memory becomes active again and,
// if it is a decision, confirmed by this response. A previous memory that was
// replaced meanwhile by another living memory cannot be restored: that is
// version_conflict on memory_id, the case stays open and nothing is written.
// Rejecting only closes the case: the memory stays superseded and untouched.
func (d Dependencies) applyResolveSuccession(
	ctx context.Context,
	tx port.MemoryTx,
	record port.CaseRecord,
	req ResolveRequest,
	markers []secretfilter.Marker,
	codeState codeStateWrite,
) (ResolveResult, error) {
	if !domain.ActorMayResolveCase(record.Kind, req.Actor.Kind) {
		return ResolveResult{}, domain.NewError(domain.CodeForbidden, "case_id", nil)
	}
	if record.CauseCode != domain.CaseCauseDeletionSuccession {
		return ResolveResult{}, domain.NewError(domain.CodeInvalidInput, "cause_code", map[string]any{"available": false})
	}
	switch req.Resolution {
	case domain.CaseResolutionApproved, domain.CaseResolutionRejected:
	default:
		return ResolveResult{}, domain.NewError(domain.CodeInvalidInput, "resolution", nil)
	}

	now := d.now()
	memory, err := tx.CurrentMemory(ctx, record.MemoryID)
	if err != nil {
		return ResolveResult{}, notFoundField(err, "memory_id")
	}
	resolution := ResolveResult{
		CaseID:           record.ID,
		Status:           domain.CaseStatusClosed,
		Resolution:       req.Resolution,
		ResolutionReason: req.ResolutionReason,
		ResolvedBy:       req.Actor,
		ResolvedAt:       now,
		MemoryID:         memory.ID,
		SecretMarkers:    markers,
	}

	// §15: expected_version is optional; when given it must be the memory's
	// current version.
	if req.ExpectedVersion != 0 && req.ExpectedVersion != memory.CurrentVersion {
		return ResolveResult{}, domain.NewError(domain.CodeVersionConflict, "expected_version",
			map[string]any{"current_version": memory.CurrentVersion})
	}
	version, err := tx.Version(ctx, memory.ID, memory.CurrentVersion)
	if err != nil {
		return ResolveResult{}, err
	}

	if req.Resolution == domain.CaseResolutionApproved {
		// §14: only a memory that is still superseded and has no incoming
		// supersedes relation from another living memory can be restored.
		if memory.Status != domain.StatusSuperseded {
			return ResolveResult{}, domain.NewError(domain.CodeVersionConflict, "memory_id",
				map[string]any{"current_version": memory.CurrentVersion})
		}
		relations, err := tx.AllRelationsOf(ctx, memory.ID)
		if err != nil {
			return ResolveResult{}, err
		}
		for _, rel := range relations {
			if rel.RelationType != domain.RelationTypeSupersedes || rel.ToMemoryID != memory.ID {
				continue
			}
			alive, err := memorySurvives(ctx, tx, rel.FromMemoryID)
			if err != nil {
				return ResolveResult{}, err
			}
			if alive {
				return ResolveResult{}, domain.NewError(domain.CodeVersionConflict, "memory_id",
					map[string]any{"current_version": memory.CurrentVersion})
			}
		}
		// §14: the restored version starts now and keeps its old valid_until
		// only when that end is still in the future.
		var validUntil *time.Time
		if version.ValidUntil() != nil && version.ValidUntil().After(now) {
			until := *version.ValidUntil()
			validUntil = &until
		}
		if _, err := d.insertApprovedCandidateVersion(ctx, tx, memory, version, now,
			validUntil, memory.ProposalState, req.Actor, now, codeState); err != nil {
			return ResolveResult{}, err
		}
		stored, err := tx.CurrentMemory(ctx, memory.ID)
		if err != nil {
			return ResolveResult{}, err
		}
		storedVersion, err := tx.Version(ctx, memory.ID, stored.CurrentVersion)
		if err != nil {
			return ResolveResult{}, err
		}
		confirmed, err := tx.VersionConfirmed(ctx, memory.ID, storedVersion.VersionNumber())
		if err != nil {
			return ResolveResult{}, err
		}
		resolution.Version = storedVersion.VersionNumber()
		resolution.DecisionConfirmation = stored.DecisionConfirmation
		resolution.ProvenanceLevel = storedVersion.EffectiveProvenance(confirmed)
		resolution.Authority = storedVersion.Authority(confirmed)
	} else {
		// Rejecting changes nothing of the memory.
		confirmed, err := tx.VersionConfirmed(ctx, memory.ID, version.VersionNumber())
		if err != nil {
			return ResolveResult{}, err
		}
		resolution.Version = version.VersionNumber()
		resolution.DecisionConfirmation = memory.DecisionConfirmation
		resolution.ProvenanceLevel = version.EffectiveProvenance(confirmed)
		resolution.Authority = version.Authority(confirmed)
	}

	closed, err := tx.CloseCase(ctx, port.CaseClosure{
		CaseID:           record.ID,
		Resolution:       req.Resolution,
		ResolutionReason: req.ResolutionReason,
		Actor:            req.Actor,
		ResolvedAt:       now,
	})
	if err != nil {
		return ResolveResult{}, err
	}
	resolution.ResolvedAt = now
	resolution.Resolution = closed.Resolution
	resolution.ResolutionReason = closed.ResolutionReason
	resolution.ResolvedBy = closed.ResolvedBy
	return resolution, nil
}
