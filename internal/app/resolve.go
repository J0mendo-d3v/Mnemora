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
	// DuplicateOf names, for an approved global_scope case, the existing
	// exact global duplicate the approval leaves untouched (§5, §11, T101).
	DuplicateOf domain.ID
	// For a replacement proposal (§5, E4T4) the response reports the same
	// facts as a direct supersede: ReplacementID is the memory proposed as
	// replacement (the new-content candidate or the existing replacement_id)
	// on both approval and rejection, ValidUntil is the closing instant fixed
	// on the replaced memory and RelationID the supersedes relation id (only on
	// approval). MemoryID names the memory the resolution is about: for a
	// replacement case it is the proposed replacement memory, the same as
	// ReplacementID.
	ReplacementID domain.ID
	ValidUntil    *time.Time
	RelationID    domain.ID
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

	// §9: an approval that inserts a version records the commit and dirty flag
	// of the memory's worktree, computed before the write transaction opens so
	// no transaction waits on Git. A rejection inserts nothing, so it reads no
	// proposed file and runs no Git command. An idempotent replay answers the
	// stored result without recomputing either.
	codeState := codeStateWrite{}
	if resolution == domain.CaseResolutionApproved && !d.hasStoredIdempotencyAnswer(ctx, req.IdempotencyKey) {
		codeState, err = d.resolveCodeState(ctx, req.CaseID)
		if err != nil {
			return ResolveResult{}, err
		}
	}

	fingerprintRequest := filtered
	fingerprintRequest.Actor = req.Actor

	result, err := withIdempotency(ctx, d, "resolve", req.IdempotencyKey, fingerprintRequest,
		func(ctx context.Context, tx port.MemoryTx) (ResolveResult, error) {
			return d.applyResolve(ctx, tx, fingerprintRequest, markers, codeState)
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
	codeState codeStateWrite,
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
	if record.Kind == domain.CaseKindSuccession {
		return d.applyResolveSuccession(ctx, tx, record, req, markers, codeState)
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
	// Causes of later slices answer invalid_input naming the field and saying
	// it is not available yet (D1); the three causes of this slice dispatch to
	// their own path.
	switch record.CauseCode {
	case domain.CaseCauseUnconfirmedDecision, domain.CaseCauseConfirmedDecisionChange, domain.CaseCauseGlobalScope:
	default:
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

	// E4T4: a replacement proposal is an approval case of cause
	// confirmed_decision_change whose proposed_fields are exactly
	// ["replacement"] (§5). Approving applies the replacement; rejecting leaves
	// the confirmed memory intact.
	if isReplacementProposalCase(record) {
		result, err = d.resolveReplacementProposal(ctx, tx, record, req, memory, version, now, result, codeState)
		if err != nil {
			return ResolveResult{}, err
		}
	} else {
		switch record.CauseCode {
		case domain.CaseCauseConfirmedDecisionChange:
			// §5: approving a proposed change applies exactly the proposed
			// values as a new selected version under the expected_version check.
			result, err = d.resolveConfirmedDecisionChange(ctx, tx, record, req, memory, version, now, result, codeState)
			if err != nil {
				return ResolveResult{}, err
			}
		case domain.CaseCauseGlobalScope:
			result, err = d.resolveGlobalScope(ctx, tx, record, req, memory, version, now, result)
			if err != nil {
				return ResolveResult{}, err
			}
		case domain.CaseCauseUnconfirmedDecision:
			result, err = d.resolveUnconfirmedDecision(ctx, tx, record, req, memory, version, now, result)
			if err != nil {
				return ResolveResult{}, err
			}
		}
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
	// §13: this write touched the memories the case names, so their mechanical
	// cases are curated in the same transaction (idempotent with the curation
	// the applied replacement or restoration already ran).
	for _, memoryID := range []domain.ID{result.MemoryID, record.MemoryID} {
		if err := d.curateMechanical(ctx, tx, memoryID, now); err != nil {
			return ResolveResult{}, err
		}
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

// resolveCodeState computes the informative commit and dirty flag of the
// memory whose approval or restoration may insert a version (§9), outside the
// write transaction. A case or memory that cannot be read here is decided by
// the transaction, so absence returns the empty state.
func (d Dependencies) resolveCodeState(ctx context.Context, caseID domain.ID) (codeStateWrite, error) {
	if caseID.IsEmpty() {
		return codeStateWrite{}, nil
	}
	var memoryID domain.ID
	var inputs []CodeStateInput
	hasInputs := false
	err := d.Store.WithinReadTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		record, err := tx.GetCase(ctx, caseID, "")
		if err != nil {
			return nil
		}
		switch {
		case record.Kind == domain.CaseKindSuccession:
			memoryID = record.MemoryID
		case isReplacementProposalCase(record):
			// The new version is inserted on the proposed replacement.
			replacementID, _ := replacementProposalTarget(record)
			memoryID = replacementID
		case record.Kind == domain.CaseKindApproval && record.CauseCode == domain.CaseCauseConfirmedDecisionChange:
			memoryID = record.MemoryID
			// A proposal that carries code_state names the paths of the new
			// version: their fingerprints are computed here, outside the
			// transaction, from the proposal paths and never from a client
			// fingerprint (§9, T197).
			for _, field := range record.ProposedFields {
				if field != "code_state" {
					continue
				}
				decoded, decodeErr := decodeProposedChange(record.ProposedChange)
				if decodeErr != nil {
					return nil
				}
				raw, ok := decoded["code_state"]
				if !ok {
					return nil
				}
				paths, pathsErr := codeStateProposalPaths(raw)
				if pathsErr != nil {
					return nil
				}
				inputs = paths
				hasInputs = true
			}
		}
		return nil
	})
	if err != nil || memoryID.IsEmpty() {
		return codeStateWrite{}, nil
	}
	worktree, ok := d.worktreePathOutsideTx(ctx, memoryID)
	if !ok {
		return codeStateWrite{}, nil
	}
	if !hasInputs {
		inputs = nil
	}
	return d.prepareCodeState(ctx, worktree, inputs)
}
