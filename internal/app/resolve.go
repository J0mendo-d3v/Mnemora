package app

import (
	"context"
	"strings"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/app/secretfilter"
	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// ResolveRequest is the input of resolve (§15). CaseID, Resolution,
// ResolutionReason and IdempotencyKey are mandatory; ExpectedVersion is
// mandatory for an approved approval case and must name both the version the
// case proposes for and the memory's current version. Actor kind is fixed by
// the entry point (D8) and never read from here.
type ResolveRequest struct {
	Actor            domain.Actor
	IdempotencyKey   string
	CaseID           domain.ID
	Resolution       domain.CaseResolution
	ResolutionReason string
	ExpectedVersion  int
}

// ResolveResult is the answer of resolve: the closed case with its reason, who
// resolved it and when, and the changes applied to the memory. For an approval
// of an unconfirmed decision, ProvenanceLevel and Authority are the effective
// values of the confirmed version (selected / user_confirmed) while the
// version's stored origin level never changes (§5).
type ResolveResult struct {
	CaseID               domain.ID
	Status               domain.CaseStatus
	Resolution           domain.CaseResolution
	ResolutionReason     string
	ResolvedBy           domain.Actor
	ResolvedAt           time.Time
	MemoryID             domain.ID
	SecondMemoryID       domain.ID
	Version              int
	DecisionConfirmation domain.DecisionConfirmation
	ProvenanceLevel      domain.ProvenanceLevel
	Authority            domain.Authority
	SecretMarkers        []secretfilter.Marker
}

// resolve is the use case behind both entry points. It validates the input,
// filters the resolution reason, fingerprints the filtered request and runs
// the closure inside one write transaction keyed by the idempotency key, so a
// rejected resolve stores no key and every effect commits together (§15).
func (d Dependencies) resolve(ctx context.Context, req ResolveRequest) (ResolveResult, error) {
	if err := req.Actor.Validate(); err != nil {
		return ResolveResult{}, err
	}
	if req.CaseID.IsEmpty() {
		return ResolveResult{}, domain.NewError(domain.CodeInvalidInput, "case_id", nil)
	}
	if strings.TrimSpace(req.IdempotencyKey) == "" {
		return ResolveResult{}, domain.NewError(domain.CodeInvalidInput, "idempotency_key", nil)
	}
	resolution := domain.CaseResolution(strings.TrimSpace(string(req.Resolution)))
	if resolution == "" {
		return ResolveResult{}, domain.NewError(domain.CodeInvalidInput, "resolution", nil)
	}
	if !resolution.Valid() {
		return ResolveResult{}, domain.NewError(domain.CodeInvalidInput, "resolution", nil)
	}

	filtered := req
	filtered.Resolution = resolution
	reason, markers, err := d.filterResolutionReason(req.ResolutionReason)
	if err != nil {
		return ResolveResult{}, err
	}
	filtered.ResolutionReason = reason

	fingerprintRequest := filtered
	fingerprintRequest.Actor = req.Actor

	result, err := withIdempotency(ctx, d, "resolve", req.IdempotencyKey, fingerprintRequest,
		func(ctx context.Context, tx port.MemoryTx) (ResolveResult, error) {
			return d.applyResolve(ctx, tx, fingerprintRequest, markers)
		})
	if err != nil {
		return ResolveResult{}, err
	}
	return result, nil
}

// filterResolutionReason applies the secret filter of §7 to the reason and
// requires it to keep something useful after filtering: an absent reason is
// invalid_input on resolution_reason, and a reason that was only a secret is
// secret_rejected on the same field and never stored masked-only.
func (d Dependencies) filterResolutionReason(reason string) (string, []secretfilter.Marker, error) {
	if strings.TrimSpace(reason) == "" {
		return "", nil, domain.NewError(domain.CodeInvalidInput, "resolution_reason", nil)
	}
	filtered := d.filter(map[string]string{"resolution_reason": reason})
	if !filtered.UsefulFields["resolution_reason"] {
		return "", nil, domain.NewError(domain.CodeSecretRejected, "resolution_reason", nil)
	}
	return filtered.Values["resolution_reason"], filtered.Markers, nil
}

// applyResolve closes one case inside the write transaction. It enforces the
// actor matrix of §5 (only a person closes an approval case), answers
// invalid_input naming the case attribute that is not available yet for every
// kind or cause later slices add, and applies the resolution of the only kind
// this slice resolves: an approval case with cause unconfirmed_decision.
func (d Dependencies) applyResolve(
	ctx context.Context,
	tx port.MemoryTx,
	req ResolveRequest,
	markers []secretfilter.Marker,
) (ResolveResult, error) {
	record, err := tx.GetCase(ctx, req.CaseID, "")
	if err != nil {
		return ResolveResult{}, err
	}
	if record.Status != domain.CaseStatusOpen {
		return ResolveResult{}, domain.NewError(domain.CodeInvalidInput, "status", nil)
	}
	// §5 actor matrix: only the user resolves approval and succession, an agent
	// only a contradiction between memories that are not confirmed, and nobody
	// resolves a mechanical case (it closes itself when its cause is gone). The
	// entry point already fixed the actor kind, so no request data can grant
	// an agent the person's authority (T49).
	if record.Kind == domain.CaseKindContradiction {
		return d.applyResolveContradiction(ctx, tx, record, req, markers)
	}
	if req.Actor.Kind == domain.ActorAgent {
		return ResolveResult{}, domain.NewError(domain.CodeForbidden, "case_id", nil)
	}
	if record.Kind != domain.CaseKindApproval {
		// Only approval and contradiction cases are resolvable in this slice
		// (D1): every other kind answers invalid_input naming the kind and
		// saying it is not available yet.
		return ResolveResult{}, domain.NewError(domain.CodeInvalidInput, "kind", map[string]any{"available": false})
	}
	if !domain.ActorMayResolveCase(record.Kind, req.Actor.Kind) {
		return ResolveResult{}, domain.NewError(domain.CodeForbidden, "case_id", nil)
	}
	// Only approval cases caused by an unconfirmed decision are resolvable in
	// this slice; every other cause answers invalid_input naming the field and
	// saying it is not available yet (D1).
	if record.CauseCode != domain.CaseCauseUnconfirmedDecision {
		return ResolveResult{}, domain.NewError(domain.CodeInvalidInput, "cause_code", map[string]any{"available": false})
	}
	switch req.Resolution {
	case domain.CaseResolutionApproved, domain.CaseResolutionRejected:
	default:
		return ResolveResult{}, domain.NewError(domain.CodeInvalidInput, "resolution", nil)
	}

	now := d.now()
	result := ResolveResult{
		CaseID:           record.ID,
		Status:           domain.CaseStatusClosed,
		Resolution:       req.Resolution,
		ResolutionReason: req.ResolutionReason,
		ResolvedBy:       req.Actor,
		ResolvedAt:       now,
		MemoryID:         record.ProposedForMemoryID,
		SecretMarkers:    markers,
	}
	if result.MemoryID.IsEmpty() {
		result.MemoryID = record.MemoryID
	}

	memory, err := tx.CurrentMemory(ctx, result.MemoryID)
	if err != nil {
		return ResolveResult{}, err
	}
	version, err := tx.Version(ctx, result.MemoryID, memory.CurrentVersion)
	if err != nil {
		return ResolveResult{}, err
	}
	result.Version = version.VersionNumber()

	switch req.Resolution {
	case domain.CaseResolutionApproved:
		// §15: an approval requires expected_version and it must match both the
		// version the case proposed for and the memory's current version; a
		// stale version is version_conflict and the case stays open (§5,
		// T136).
		if req.ExpectedVersion < 1 {
			return ResolveResult{}, domain.NewError(domain.CodeInvalidInput, "expected_version", nil)
		}
		if req.ExpectedVersion != record.ProposedForVersion || req.ExpectedVersion != memory.CurrentVersion {
			return ResolveResult{}, domain.NewError(domain.CodeVersionConflict, "expected_version",
				map[string]any{"current_version": memory.CurrentVersion})
		}
		// §5: approving never rewrites the version. The confirmation row names
		// the exact memory and version, the memory row records the confirmed
		// decision and the effective authority, and the stored origin level of
		// the version stays as it was.
		if err := tx.PutConfirmation(ctx, port.ConfirmationRecord{
			ID:            d.IDs.NewID(),
			Version:       1,
			MemoryID:      result.MemoryID,
			MemoryVersion: version.VersionNumber(),
			CaseID:        record.ID,
			Action:        port.ActionApproveDecision,
			PersonID:      req.Actor.PersonID,
			DeviceID:      req.Actor.DeviceID,
			CapturedAt:    now,
			CreatedAt:     now,
		}); err != nil {
			return ResolveResult{}, err
		}
		updated := memory
		updated.Version = memory.Version + 1
		updated.DecisionConfirmation = domain.DecisionConfirmed
		updated.Authority = version.Authority(true)
		updated.UpdatedAt = now
		if err := tx.UpdateMemory(ctx, updated); err != nil {
			return ResolveResult{}, err
		}
		result.DecisionConfirmation = domain.DecisionConfirmed
		result.ProvenanceLevel = version.EffectiveProvenance(true)
		result.Authority = version.Authority(true)
	case domain.CaseResolutionRejected:
		// §15: when the caller states the version it saw it must still be the
		// current one and the one the case proposes for, or the resolve is
		// version_conflict and closes nothing.
		if req.ExpectedVersion != 0 &&
			(req.ExpectedVersion != record.ProposedForVersion || req.ExpectedVersion != memory.CurrentVersion) {
			return ResolveResult{}, domain.NewError(domain.CodeVersionConflict, "expected_version",
				map[string]any{"current_version": memory.CurrentVersion})
		}
		// §5: a rejected decision stays unconfirmed and is never asked about
		// again for that exact version; its authority follows the stored origin
		// level, and no new case is opened here.
		updated := memory
		updated.Version = memory.Version + 1
		updated.DecisionConfirmation = domain.DecisionDeclined
		updated.Authority = version.Authority(false)
		updated.UpdatedAt = now
		if err := tx.UpdateMemory(ctx, updated); err != nil {
			return ResolveResult{}, err
		}
		result.DecisionConfirmation = domain.DecisionDeclined
		result.ProvenanceLevel = version.EffectiveProvenance(false)
		result.Authority = version.Authority(false)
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
	result.ResolvedAt = now
	result.Resolution = closed.Resolution
	result.ResolutionReason = closed.ResolutionReason
	result.ResolvedBy = closed.ResolvedBy
	return result, nil
}

// applyResolveContradiction closes a contradiction case (§5). A person may
// always resolve it; an agent only when neither memory is a confirmed decision,
// whatever the decision's stored status now is, so a decision that was
// superseded or expired still protects its case (T89). The resolution records
// the outcome with the non-empty secret-filtered reason in the same
// transaction as the closure: dissolved, replaced and corrected only record
// that outcome here (D-E3-7); the supersede or update that would carry it out
// belongs to a later slice, and writing to the memories never closes the case
// on its own. memory_deleted is reserved to the core (§14). The memories
// themselves are never modified.
func (d Dependencies) applyResolveContradiction(
	ctx context.Context,
	tx port.MemoryTx,
	record port.CaseRecord,
	req ResolveRequest,
	markers []secretfilter.Marker,
) (ResolveResult, error) {
	if !domain.ActorMayResolveCase(record.Kind, req.Actor.Kind) {
		return ResolveResult{}, domain.NewError(domain.CodeForbidden, "case_id", nil)
	}
	// The contradiction itself must be consistent: memory_id and
	// second_memory_id are required and distinct, which CaseRecord validated.
	first, err := tx.CurrentMemory(ctx, record.MemoryID)
	if err != nil {
		return ResolveResult{}, notFoundField(err, "memory_id")
	}
	second, err := tx.CurrentMemory(ctx, record.SecondMemoryID)
	if err != nil {
		return ResolveResult{}, notFoundField(err, "second_memory_id")
	}
	if req.Actor.Kind == domain.ActorAgent {
		for _, memory := range []port.MemoryRecord{first, second} {
			confirmed, err := isConfirmedDecisionMemory(ctx, tx, memory)
			if err != nil {
				return ResolveResult{}, err
			}
			if confirmed {
				return ResolveResult{}, domain.NewError(domain.CodeForbidden, "case_id", nil)
			}
		}
	}
	switch req.Resolution {
	case domain.CaseResolutionDissolved, domain.CaseResolutionReplaced, domain.CaseResolutionCorrected:
	default:
		return ResolveResult{}, domain.NewError(domain.CodeInvalidInput, "resolution", nil)
	}

	now := d.now()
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
	return ResolveResult{
		CaseID:           closed.ID,
		Status:           closed.Status,
		Resolution:       closed.Resolution,
		ResolutionReason: closed.ResolutionReason,
		ResolvedBy:       closed.ResolvedBy,
		ResolvedAt:       now,
		MemoryID:         record.MemoryID,
		SecondMemoryID:   record.SecondMemoryID,
		SecretMarkers:    markers,
	}, nil
}
