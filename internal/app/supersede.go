package app

import (
	"context"
	"strings"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/app/secretfilter"
	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// SupersedeRequest is the input of supersede (§15). It replaces MemoryID with
// either an existing memory (ReplacementID) or the content of a new memory.
// Actor kind is fixed by the entry point (D8) and never read from here.
// ProposeOnly belongs to a later slice and is refused (D-E4-5).
type SupersedeRequest struct {
	Actor           domain.Actor
	IdempotencyKey  string
	MemoryID        domain.ID
	ExpectedVersion int

	ReplacementID domain.ID

	Content         string
	Source          string
	MemoryType      domain.MemoryType
	RetrievalCue    string
	Relevance       string
	EpistemicStatus domain.EpistemicStatus
	ProvenanceLevel domain.ProvenanceLevel
	Confidence      *domain.Confidence
	ValidFrom       *time.Time
	ValidUntil      *time.Time
	ScopeComponent  string
	TopicKey        string
	Entities        []EntityInput
	Evidence        []EvidenceInput

	// Inputs of later slices: any value is rejected naming the field (D1).
	ProposeOnly   bool
	Authority     string
	CodeState     []CodeStateInput
	Relationships []RelationshipInput
}

// SupersedeResult is the answer of supersede (§15): the status of the replaced
// memory, the closing instant fixed on it, the supersedes relation id and the
// candidate memory id.
type SupersedeResult struct {
	MemoryID      domain.ID
	Status        domain.Status
	ValidUntil    *time.Time
	RelationID    domain.ID
	PendingCaseID domain.ID
	ProposalState domain.ProposalState
	SecretMarkers []secretfilter.Marker
}

// supersede is the use case behind both entry points. It validates the input,
// filters the new content, fingerprints the filtered request and runs the
// whole replacement inside one write transaction keyed by the idempotency key,
// so any refusal leaves the store, counters and key untouched.
func (d Dependencies) supersede(ctx context.Context, req SupersedeRequest, trusted bool) (SupersedeResult, error) {
	if err := req.Actor.Validate(); err != nil {
		return SupersedeResult{}, err
	}
	if err := checkSupersedeOutOfScope(req); err != nil {
		return SupersedeResult{}, err
	}
	if req.MemoryID.IsEmpty() {
		return SupersedeResult{}, domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	if req.ExpectedVersion < 1 {
		return SupersedeResult{}, domain.NewError(domain.CodeInvalidInput, "expected_version", nil)
	}
	if strings.TrimSpace(req.IdempotencyKey) == "" {
		return SupersedeResult{}, domain.NewError(domain.CodeInvalidInput, "idempotency_key", nil)
	}
	hasReplacement := !req.ReplacementID.IsEmpty()
	hasContent := strings.TrimSpace(req.Content) != ""
	if hasReplacement && hasContent {
		return SupersedeResult{}, domain.NewError(domain.CodeInvalidInput, "replacement_id", nil)
	}
	if !hasReplacement && !hasContent {
		return SupersedeResult{}, domain.NewError(domain.CodeInvalidInput, "content", nil)
	}
	if hasReplacement && req.ReplacementID == req.MemoryID {
		return SupersedeResult{}, domain.NewError(domain.CodeInvalidInput, "replacement_id", nil)
	}

	filtered, markers, err := d.filterSupersede(req)
	if err != nil {
		return SupersedeResult{}, err
	}
	evidence, err := prepareEvidence(filtered.Evidence, trusted)
	if err != nil {
		return SupersedeResult{}, err
	}
	// The existing-evidence flags are not needed: supersede creates a new
	// memory whose only evidence is the new rows, never the old memory's.
	flags, _, err := d.evidenceChecksOutsideTx(ctx, req.MemoryID, evidence)
	if err != nil {
		return SupersedeResult{}, err
	}

	// §9: the code state a supersede records on the replacement version is
	// computed before the write transaction opens, against the worktree the
	// new memory inherits from the replaced one; an idempotent replay answers
	// the stored result without recomputing it.
	codeState := codeStateWrite{}
	if !d.hasStoredIdempotencyAnswer(ctx, req.IdempotencyKey) {
		// A memory that cannot be read here is decided by the transaction for
		// the other fields; a supersede that carries code_state cannot compute
		// it, so it surfaces the read error and writes nothing (§9).
		worktree, readErr := d.worktreePathOutsideTxErr(ctx, req.MemoryID)
		if readErr != nil {
			if filtered.CodeState != nil {
				return SupersedeResult{}, readErr
			}
		} else {
			codeState, err = d.prepareCodeState(ctx, worktree, filtered.CodeState)
			if err != nil {
				return SupersedeResult{}, err
			}
		}
	}

	fingerprintRequest := filtered
	fingerprintRequest.Actor = req.Actor

	return withIdempotency(ctx, d, "supersede", req.IdempotencyKey, fingerprintRequest,
		func(ctx context.Context, tx port.MemoryTx) (SupersedeResult, error) {
			return d.applySupersede(ctx, tx, fingerprintRequest, req.IdempotencyKey, trusted, markers, evidence, flags, codeState)
		})
}

// checkSupersedeOutOfScope refuses the inputs of later slices (D1, D-E4-5).
func checkSupersedeOutOfScope(req SupersedeRequest) error {
	if req.ProposeOnly {
		return domain.NewError(domain.CodeInvalidInput, "propose_only", map[string]any{"available": false})
	}
	if len(req.Relationships) > 0 {
		return domain.NewError(domain.CodeInvalidInput, "relationships", map[string]any{"available": false})
	}
	if strings.TrimSpace(req.Authority) != "" {
		return domain.NewError(domain.CodeInvalidInput, "authority", nil)
	}
	return nil
}

// filterSupersede filters the new content with the save rules when the
// replacement carries content; an existing replacement has no free text.
func (d Dependencies) filterSupersede(req SupersedeRequest) (SupersedeRequest, []secretfilter.Marker, error) {
	if !req.ReplacementID.IsEmpty() {
		return req, nil, nil
	}
	save := SaveRequest{
		Content:        req.Content,
		Source:         req.Source,
		RetrievalCue:   req.RetrievalCue,
		Relevance:      req.Relevance,
		ScopeComponent: req.ScopeComponent,
		TopicKey:       req.TopicKey,
		Entities:       req.Entities,
		Evidence:       req.Evidence,
		CodeState:      req.CodeState,
	}
	filtered, markers, err := d.filterSave(save)
	if err != nil {
		return SupersedeRequest{}, nil, err
	}
	out := req
	out.Content = filtered.Content
	out.Source = filtered.Source
	out.RetrievalCue = filtered.RetrievalCue
	out.Relevance = filtered.Relevance
	out.ScopeComponent = filtered.ScopeComponent
	out.TopicKey = filtered.TopicKey
	out.Entities = filtered.Entities
	out.Evidence = filtered.Evidence
	out.CodeState = filtered.CodeState
	return out, markers, nil
}

// memoryInForce reports whether a memory is vigente at now (§10): its status is
// not superseded or expired, it is not a pending or rejected proposal, and its
// validity interval contains now.
func memoryInForce(record port.MemoryRecord, now time.Time) bool {
	if !replacementEligible(record, now) {
		return false
	}
	return !record.ValidFrom.After(now)
}

// replacementEligible reports whether a memory may be replaced at now: it is
// not superseded or expired, it is not a pending or rejected proposal and its
// validity has not already ended. A future valid_from is admitted (D-E4-3): a
// scheduled replacement ends the old memory at its valid_from.
func replacementEligible(record port.MemoryRecord, now time.Time) bool {
	if record.ProposalState == domain.ProposalPendingApproval || record.ProposalState == domain.ProposalRejected {
		return false
	}
	if record.Status == domain.StatusSuperseded || record.Status == domain.StatusExpired {
		return false
	}
	if record.ValidUntil != nil && !record.ValidUntil.After(now) {
		return false
	}
	return true
}

// applySupersede runs the whole replacement inside the write transaction: it
// checks the target, resolves or creates the replacement, closes the old
// memory's validity, stores the supersedes relation and writes nothing on any
// refusal.
func (d Dependencies) applySupersede(
	ctx context.Context,
	tx port.MemoryTx,
	req SupersedeRequest,
	idempotencyKey string,
	trusted bool,
	markers []secretfilter.Marker,
	evidence []evidenceRow,
	evidenceFlags []bool,
	codeState codeStateWrite,
) (SupersedeResult, error) {
	if len(d.Detector.Find(idempotencyKey)) > 0 {
		return SupersedeResult{}, domain.NewError(domain.CodeInvalidInput, "idempotency_key", nil)
	}
	provenance, err := domain.AdmitProvenanceLevel(req.ProvenanceLevel, trusted)
	if err != nil {
		return SupersedeResult{}, err
	}
	if trusted && provenance == domain.ProvenanceDeclared {
		provenance = domain.ProvenanceSelected
	}
	now := d.now()

	old, err := tx.CurrentMemory(ctx, req.MemoryID)
	if err != nil {
		return SupersedeResult{}, notFoundField(err, "memory_id")
	}
	if old.CurrentVersion != req.ExpectedVersion {
		return SupersedeResult{}, domain.NewError(domain.CodeVersionConflict, "expected_version",
			map[string]any{"current_version": old.CurrentVersion})
	}
	oldVersion, err := tx.Version(ctx, old.ID, old.CurrentVersion)
	if err != nil {
		return SupersedeResult{}, err
	}
	// D-E4-8: a memory that is no longer vigente is never replaced nor extended.
	if !memoryInForce(old, now) {
		return SupersedeResult{}, domain.NewError(domain.CodeVersionConflict, "memory_id",
			map[string]any{"current_version": old.CurrentVersion})
	}
	confirmed, err := isConfirmedDecisionMemory(ctx, tx, old)
	if err != nil {
		return SupersedeResult{}, err
	}
	if confirmed && req.Actor.Kind == domain.ActorAgent {
		// §5: an agent on a confirmed decision only proposes: the direct
		// replacement is refused and the proposal path creates the candidate
		// and its single approval case instead.
		if req.ReplacementID.IsEmpty() && old.Scope == domain.ScopeGlobal {
			// D-E4-12: an agent never creates global content; a new global
			// candidate would do so, so it stays forbidden on scope.
			return SupersedeResult{}, domain.NewError(domain.CodeForbidden, "scope", nil)
		}
		return d.applySupersedeProposal(ctx, tx, req, old, oldVersion, markers, evidence, evidenceFlags, codeState, now)
	}
	// §3: a replaced memory has at most one vigente supersedes relation.
	relations, err := tx.ListRelations(ctx, old.ID, visibilityProject(old))
	if err != nil {
		return SupersedeResult{}, err
	}
	for _, rel := range relations {
		if rel.RelationType == domain.RelationTypeSupersedes && rel.ToMemoryID == old.ID {
			return SupersedeResult{}, domain.NewError(domain.CodeVersionConflict, "memory_id",
				map[string]any{"current_version": old.CurrentVersion})
		}
	}

	useExisting := !req.ReplacementID.IsEmpty()
	// §5: an agent cannot create a global memory by itself. A new global
	// replacement needs the user's confirmation, so an agent is refused on
	// scope and writes nothing; an existing global replacement is allowed.
	if !useExisting && old.Scope == domain.ScopeGlobal && req.Actor.Kind == domain.ActorAgent {
		return SupersedeResult{}, domain.NewError(domain.CodeForbidden, "scope", nil)
	}
	var (
		newID        domain.ID
		newValidFrom time.Time
	)
	if useExisting {
		replacement, err := tx.CurrentMemory(ctx, req.ReplacementID)
		if err != nil {
			return SupersedeResult{}, notFoundField(err, "replacement_id")
		}
		// §3, D-E4-1: the scope restriction is checked at creation: same
		// project or both global; another project is not_found exactly like a
		// nonexistent id, and project against global is invalid_input.
		switch {
		case old.Scope == domain.ScopeProject && replacement.Scope == domain.ScopeProject &&
			old.ProjectID != replacement.ProjectID:
			return SupersedeResult{}, domain.NewError(domain.CodeNotFound, "replacement_id", nil)
		case (old.Scope == domain.ScopeProject) != (replacement.Scope == domain.ScopeProject):
			return SupersedeResult{}, domain.NewError(domain.CodeInvalidInput, "replacement_id", nil)
		}
		if !replacementEligible(replacement, now) {
			return SupersedeResult{}, domain.NewError(domain.CodeVersionConflict, "replacement_id",
				map[string]any{"current_version": replacement.CurrentVersion})
		}
		replacementVersion, err := tx.Version(ctx, replacement.ID, replacement.CurrentVersion)
		if err != nil {
			return SupersedeResult{}, err
		}
		newID = replacement.ID
		newValidFrom = replacementVersion.ValidFrom()
	} else {
		newValidFrom = now
		if req.ValidFrom != nil {
			newValidFrom = req.ValidFrom.UTC()
		}
	}

	var pendingCaseID domain.ID
	if !useExisting {
		newID = d.IDs.NewID()
		created, version, entities, err := d.prepareReplacementMemory(ctx, tx, req, old, oldVersion, newID,
			newValidFrom, provenance, trusted, evidence, evidenceFlags, codeState, now)
		if err != nil {
			return SupersedeResult{}, err
		}
		if err := tx.PutMemory(ctx, created); err != nil {
			return SupersedeResult{}, err
		}
		if err := tx.InsertVersion(ctx, version); err != nil {
			return SupersedeResult{}, err
		}
		// §3, §9: the code_state_files rows of the new version are written in
		// the same transaction that inserted it.
		if err := d.insertCodeStateFiles(ctx, tx, version.ID(), codeState.Files); err != nil {
			return SupersedeResult{}, err
		}
		if err := d.storeReplacementExtras(ctx, tx, req, created, version, entities, provenance, trusted, evidence, now); err != nil {
			return SupersedeResult{}, err
		}
		// The case is opened only after the memory and its version exist, so
		// the store's foreign keys hold.
		caseID, err := d.openDecisionCase(ctx, tx, created.ID, caseProjectID(created), version.VersionNumber(),
			created.Status, created.DecisionConfirmation, req.Actor, now)
		if err != nil {
			return SupersedeResult{}, err
		}
		pendingCaseID = caseID
	}

	relationID, until, err := d.closeReplacedMemory(ctx, tx, old, newID, newValidFrom, req.Actor, now)
	if err != nil {
		return SupersedeResult{}, err
	}
	// §13: a new replacement memory is in force from its start in this write,
	// so its mechanical curation runs here; the replaced memory was curated by
	// closeReplacedMemory when it left force.
	if !useExisting {
		if err := d.curateMechanical(ctx, tx, newID, now); err != nil {
			return SupersedeResult{}, err
		}
	}

	return SupersedeResult{
		MemoryID:      newID,
		Status:        domain.StatusSuperseded,
		ValidUntil:    &until,
		RelationID:    relationID,
		PendingCaseID: pendingCaseID,
		ProposalState: domain.ProposalNone,
		SecretMarkers: markers,
	}, nil
}

// applySupersedeProposal runs the replacement proposal of an agent over a
// confirmed decision inside the write transaction (§5, T93, T94, T109b): it
// writes nothing when an approval case of the same cause is already open on
// the confirmed memory (proposal_exists with open_case_id); otherwise it
// creates the candidate memory in pending_approval (or leaves an existing
// replacement_id untouched) and opens exactly ONE approval case of cause
// confirmed_decision_change on the confirmed memory and its version, recording
// the candidate id and the candidate version as data. The confirmed memory
// stays untouched: no version, no status, no validity and no supersedes
// relation changes here, and an existing replacement is not modified and none
// of its cases is closed (absorption happens at approval, E4T4).
func (d Dependencies) applySupersedeProposal(
	ctx context.Context,
	tx port.MemoryTx,
	req SupersedeRequest,
	old port.MemoryRecord,
	oldVersion domain.MemoryVersion,
	markers []secretfilter.Marker,
	evidence []evidenceRow,
	evidenceFlags []bool,
	codeState codeStateWrite,
	now time.Time,
) (SupersedeResult, error) {
	// §5: a second proposal of the same cause on the same memory writes
	// nothing and returns proposal_exists with the open case id.
	existing, err := tx.FindOpenCaseByCause(ctx, old.ProjectID, domain.CaseCauseConfirmedDecisionChange, old.ID)
	switch {
	case err == nil:
		return SupersedeResult{}, domain.NewError(domain.CodeProposalExists, "proposal",
			map[string]any{"open_case_id": existing.ID})
	case domain.IsCode(err, domain.CodeNotFound):
	default:
		return SupersedeResult{}, err
	}

	useExisting := !req.ReplacementID.IsEmpty()
	var (
		candidateID domain.ID
		replacement port.MemoryRecord
	)
	if useExisting {
		replacement, err = tx.CurrentMemory(ctx, req.ReplacementID)
		if err != nil {
			return SupersedeResult{}, notFoundField(err, "replacement_id")
		}
		// §3, D-E4-1: the scope restriction is checked when the relation is
		// created (at approval); another project is not_found exactly like a
		// nonexistent id and project against global is invalid_input.
		switch {
		case old.Scope == domain.ScopeProject && replacement.Scope == domain.ScopeProject &&
			old.ProjectID != replacement.ProjectID:
			return SupersedeResult{}, domain.NewError(domain.CodeNotFound, "replacement_id", nil)
		case (old.Scope == domain.ScopeProject) != (replacement.Scope == domain.ScopeProject):
			return SupersedeResult{}, domain.NewError(domain.CodeInvalidInput, "replacement_id", nil)
		}
		if !replacementEligible(replacement, now) {
			return SupersedeResult{}, domain.NewError(domain.CodeVersionConflict, "replacement_id",
				map[string]any{"current_version": replacement.CurrentVersion})
		}
		// §5, user decision (2027-01-01): the proposal lives apart, in the
		// pending case; the existing replacement row is never touched.
		candidateID = replacement.ID
	} else {
		candidateID = d.IDs.NewID()
		newValidFrom := now
		if req.ValidFrom != nil {
			newValidFrom = req.ValidFrom.UTC()
		}
		provenance, err := domain.AdmitProvenanceLevel(req.ProvenanceLevel, false)
		if err != nil {
			return SupersedeResult{}, err
		}
		created, version, entities, err := d.prepareReplacementMemory(ctx, tx, req, old, oldVersion, candidateID,
			newValidFrom, provenance, false, evidence, evidenceFlags, codeState, now)
		if err != nil {
			return SupersedeResult{}, err
		}
		// §5: the candidate is pending_approval pointing at the confirmed
		// memory and the exact confirmed version it proposes to replace.
		created.ProposalState = domain.ProposalPendingApproval
		created.ProposalForMemoryID = old.ID
		created.ProposalForVersion = oldVersion.VersionNumber()
		if err := tx.PutMemory(ctx, created); err != nil {
			return SupersedeResult{}, err
		}
		if err := tx.InsertVersion(ctx, version); err != nil {
			return SupersedeResult{}, err
		}
		// §3, §9: the candidate version records the code state of the write.
		if err := d.insertCodeStateFiles(ctx, tx, version.ID(), codeState.Files); err != nil {
			return SupersedeResult{}, err
		}
		if err := d.storeReplacementExtras(ctx, tx, req, created, version, entities, provenance, false, evidence, now); err != nil {
			return SupersedeResult{}, err
		}
		// §5: no unconfirmed_decision case is opened for the candidate.
	}

	// §5: the candidate version this proposal is made for: the existing
	// replacement's current version, or the new candidate's first version.
	candidateVersion := replacement.CurrentVersion
	if !useExisting {
		candidateVersion = 1
	}
	// §5: exactly ONE approval case of cause confirmed_decision_change on the
	// confirmed memory, the replacement; it records the candidate id and the
	// candidate version it was proposed for as data.
	caseID, markers, err := d.openProposalCases(ctx, tx, old.ID, old.ProjectID, oldVersion.VersionNumber(),
		[]proposalChange{{
			Cause:  domain.CaseCauseConfirmedDecisionChange,
			Fields: []string{replacementProposalField},
			Change: encodeReplacementProposal(candidateID, candidateVersion),
		}}, req.Actor, now, markers)
	if err != nil {
		return SupersedeResult{}, err
	}

	return SupersedeResult{
		MemoryID:      candidateID,
		Status:        old.Status,
		ValidUntil:    old.ValidUntil,
		PendingCaseID: caseID,
		ProposalState: domain.ProposalPendingApproval,
		SecretMarkers: markers,
	}, nil
}

// prepareReplacementMemory builds the new memory row and its first version
// from the request content, with the same rules as save: scope and project
// inherited from the replaced memory, completeness, provenance, confirmation
// on the trusted path and the decision case of an unconfirmed decision.
func (d Dependencies) prepareReplacementMemory(
	ctx context.Context,
	tx port.MemoryTx,
	req SupersedeRequest,
	old port.MemoryRecord,
	oldVersion domain.MemoryVersion,
	newID domain.ID,
	validFrom time.Time,
	provenance domain.ProvenanceLevel,
	trusted bool,
	evidence []evidenceRow,
	evidenceFlags []bool,
	codeState codeStateWrite,
	now time.Time,
) (port.MemoryRecord, domain.MemoryVersion, []domain.Entity, error) {
	memoryType := domain.MemoryType(strings.TrimSpace(string(req.MemoryType)))
	epistemic, _ := domain.LowerEpistemicStatus(
		domain.EpistemicStatus(strings.TrimSpace(string(req.EpistemicStatus))),
		anyVerifiable(evidenceFlags), len(evidence) > 0)

	entities, err := d.replacementEntities(ctx, tx, req.Entities, old, now)
	if err != nil {
		return port.MemoryRecord{}, domain.MemoryVersion{}, nil, err
	}

	var validUntil *time.Time
	if req.ValidUntil != nil {
		until := req.ValidUntil.UTC()
		validUntil = &until
	}
	version, err := domain.NewVersion(domain.VersionInput{
		ID:              d.IDs.NewID(),
		Version:         1,
		Actor:           req.Actor,
		CreatedAt:       now,
		MemoryID:        newID,
		VersionNumber:   1,
		Content:         req.Content,
		Source:          req.Source,
		MemoryType:      memoryType,
		ScopeComponent:  req.ScopeComponent,
		TopicKey:        req.TopicKey,
		ProvenanceLevel: provenance,
		EpistemicStatus: epistemic,
		RetrievalCue:    req.RetrievalCue,
		Relevance:       req.Relevance,
		Confidence:      req.Confidence,
		ValidFrom:       validFrom,
		ValidUntil:      validUntil,
		Dirty:           codeState.Dirty,
		Commit:          codeState.Commit,
		Entities:        entities,
	})
	if err != nil {
		return port.MemoryRecord{}, domain.MemoryVersion{}, nil, err
	}
	completeness := domain.EvaluateCompletenessWithEvidence(version, len(evidence) > 0)
	contentConfirmed := trustedConfirmsContent(trusted, provenance, version.MemoryType(), completeness.Status)
	decisionConfirmation := decisionConfirmationState(version.MemoryType(), completeness.Status, "")
	if contentConfirmed && version.MemoryType() == domain.MemoryTypeDecision && completeness.Status == domain.StatusActive {
		decisionConfirmation = domain.DecisionConfirmed
	}
	record := port.MemoryRecord{
		ID:                   newID,
		Version:              1,
		ProjectID:            old.ProjectID,
		OriginProjectID:      old.OriginProjectID,
		Scope:                old.Scope,
		ScopeComponent:       version.ScopeComponent(),
		WorktreePath:         old.WorktreePath,
		MemoryType:           version.MemoryType(),
		Status:               completeness.Status,
		CurrentVersion:       1,
		TopicKey:             version.TopicKey(),
		Authority:            version.Authority(contentConfirmed),
		DecisionConfirmation: decisionConfirmation,
		ValidFrom:            version.ValidFrom(),
		ValidUntil:           version.ValidUntil(),
		UpdatedAt:            now,
	}
	if old.Scope == domain.ScopeGlobal {
		if record.OriginProjectID.IsEmpty() {
			record.OriginProjectID = old.OriginProjectID
		}
		record.ProjectID = ""
	}
	return record, version, entities, nil
}

// storeReplacementExtras writes the entity links, the confirmation of the
// trusted path and the evidence of the new memory's first version.
func (d Dependencies) storeReplacementExtras(
	ctx context.Context,
	tx port.MemoryTx,
	req SupersedeRequest,
	created port.MemoryRecord,
	version domain.MemoryVersion,
	entities []domain.Entity,
	provenance domain.ProvenanceLevel,
	trusted bool,
	evidence []evidenceRow,
	now time.Time,
) error {
	for _, entity := range entities {
		if err := tx.LinkEntity(ctx, port.MemoryEntityLink{
			MemoryID:      created.ID,
			VersionNumber: version.VersionNumber(),
			EntityID:      entity.ID(),
		}); err != nil {
			return err
		}
	}
	contentConfirmed := trustedConfirmsContent(trusted, provenance, version.MemoryType(), created.Status)
	scopeConfirmed := trusted && created.Scope == domain.ScopeGlobal
	if contentConfirmed || scopeConfirmed {
		if err := d.confirmNewVersion(ctx, tx, created.ID, version.VersionNumber(), version,
			created.Scope, req.Actor, now); err != nil {
			return err
		}
	}
	if _, err := d.insertEvidence(ctx, tx, evidence, created.ID, version.VersionNumber(), req.Actor, now); err != nil {
		return err
	}
	return nil
}

// replacementEntities finds or creates the entities of the new memory: project
// entities of the replaced memory's project, or global entities when the
// replaced memory is global.
func (d Dependencies) replacementEntities(
	ctx context.Context,
	tx port.MemoryTx,
	inputs []EntityInput,
	old port.MemoryRecord,
	now time.Time,
) ([]domain.Entity, error) {
	if len(inputs) == 0 {
		return nil, nil
	}
	if old.Scope == domain.ScopeProject {
		return d.saveEntities(ctx, tx, inputs, old.ProjectID, now)
	}
	seen := map[port.EntityKey]bool{}
	out := make([]domain.Entity, 0, len(inputs))
	for _, input := range inputs {
		candidate, err := domain.NewEntity(input.Name, input.Kind, domain.ScopeGlobal, "", now)
		if err != nil {
			return nil, err
		}
		key := port.EntityKey{
			Scope:          domain.ScopeGlobal,
			Kind:           candidate.Kind(),
			NormalizedName: candidate.NormalizedName(),
		}
		if seen[key] {
			continue
		}
		seen[key] = true
		existing, err := tx.FindEntity(ctx, key)
		switch {
		case err == nil:
			out = append(out, existing)
			continue
		case domain.IsCode(err, domain.CodeNotFound):
		default:
			return nil, err
		}
		created, err := tx.InsertEntity(ctx, candidate.WithID(d.IDs.NewID()))
		if err != nil {
			return nil, err
		}
		out = append(out, created)
	}
	return out, nil
}

// closeReplacedMemory fixes the closing valid_until of the replaced memory as
// §10 and D-E4-2 set it (the replacement's valid_from when it starts later
// than the old one; the replacement instant when it started before or at the
// same time; an existing valid_until is never extended, so the old memory's own
// earlier end V is kept), stores the supersedes relation from the replacement
// to it and absorbs its open unconfirmed_decision case with cause_gone (D-E4-17
// and §13: its other open cases stay open). It is shared by the direct
// supersede and the approval of a replacement proposal (E4T4).
func (d Dependencies) closeReplacedMemory(
	ctx context.Context,
	tx port.MemoryTx,
	old port.MemoryRecord,
	replacementID domain.ID,
	newValidFrom time.Time,
	actor domain.Actor,
	now time.Time,
) (domain.ID, time.Time, error) {
	closing := newValidFrom
	if !newValidFrom.After(old.ValidFrom) {
		closing = now
	}
	if old.ValidUntil != nil && closing.After(*old.ValidUntil) {
		closing = *old.ValidUntil
	}
	if !closing.After(old.ValidFrom) {
		return "", time.Time{}, domain.NewError(domain.CodeInvalidInput, "valid_until", nil)
	}
	// §3: the supersedes relation goes from the new memory to the replaced one.
	relationID := d.IDs.NewID()
	if err := tx.InsertRelation(ctx, port.RelationRecord{
		ID:           relationID,
		Version:      1,
		Actor:        actor,
		CreatedAt:    now,
		RelationType: domain.RelationTypeSupersedes,
		FromMemoryID: replacementID,
		ToMemoryID:   old.ID,
	}); err != nil {
		return "", time.Time{}, err
	}
	// §10: the replaced memory becomes superseded and its validity is closed.
	until := closing
	updated := old
	updated.Version = old.Version + 1
	updated.Status = domain.StatusSuperseded
	updated.ValidUntil = &until
	updated.UpdatedAt = now
	if err := tx.UpdateMemory(ctx, updated); err != nil {
		return "", time.Time{}, err
	}
	// §5, §13: replacing a memory whose decision was still pending closes its
	// open unconfirmed_decision case with cause_gone and a recorded reason;
	// its other open cases stay open.
	if err := d.absorbCaseWithReason(ctx, tx, caseProjectID(old), old.ID,
		domain.CaseCauseUnconfirmedDecision, "superseded", now); err != nil {
		return "", time.Time{}, err
	}
	// §13, D-E6-5: the replaced memory stopped being in force, so its open
	// mechanical incomplete_memory and duplicate cases close with cause_gone.
	if err := d.curateMechanical(ctx, tx, old.ID, now); err != nil {
		return "", time.Time{}, err
	}
	return relationID, until, nil
}
