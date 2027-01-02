package app

import (
	"context"
	"strings"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/app/secretfilter"
	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// OptionalTime is the new value of an optional timestamp in update: Present
// false leaves it as it is, Present true with At nil clears it, Present true
// with At sets it.
type OptionalTime struct {
	Present bool
	At      *time.Time
}

// UpdateRequest is the input of update (§15). Actor kind is fixed by the entry
// point (D8) and never read from here.
//
// Every field to change is a pointer, so an absent field keeps its value and a
// pointer to the zero value clears an optional field. Content and source
// cannot be cleared. A nil Entities keeps the complete entity set of the
// version, a pointer to an empty slice clears it and any other pointer
// replaces it (D12). TopicKey is the topic key of the new version: absent
// keeps the current one, a pointer sets it (an empty value clears it), and a
// change creates a new version and answers topic_matches (§11.1). Inputs of
// later slices and changes of scope or project are refused naming the field
// (D1).
type UpdateRequest struct {
	Actor           domain.Actor
	IdempotencyKey  string
	MemoryID        domain.ID
	ExpectedVersion int

	Content         *string
	Source          *string
	MemoryType      *domain.MemoryType
	RetrievalCue    *string
	Relevance       *string
	EpistemicStatus *domain.EpistemicStatus
	ProvenanceLevel domain.ProvenanceLevel
	Confidence      *domain.Confidence
	ValidFrom       *time.Time
	ValidUntil      OptionalTime
	ScopeComponent  *string
	Entities        *[]EntityInput
	Scope           *domain.Scope
	ProjectID       domain.ID
	TopicKey        *string

	// Inputs of later slices: any value is rejected naming the field and
	// saying it is not available yet (D1).
	Authority     string
	CodeState     []CodeStateInput
	Evidence      []EvidenceInput
	Relationships []RelationshipInput
}

// UpdateResult is the answer of update (§15). UnchangedVersion is true when
// nothing really changed: no version was created and Version stays the current
// one. DuplicateOf names another currently valid memory the updated version is
// now an exact duplicate of (§11, §13): the update still creates its version
// and the duplicate is surfaced, never merged. TopicMatches is answered when
// the update changes topic_key (§11.1): the currently valid memories of the
// same project and the global ones that carry the new key.
type UpdateResult struct {
	MemoryID               domain.ID
	Version                int
	UnchangedVersion       bool
	Status                 domain.Status
	ProvenanceLevel        domain.ProvenanceLevel
	Authority              domain.Authority
	EpistemicStatus        domain.EpistemicStatus
	EpistemicStatusLowered bool
	DecisionConfirmation   domain.DecisionConfirmation
	ChangedFields          []string
	MissingFields          []string
	EmptyFields            []string
	SecretMarkers          []secretfilter.Marker
	DuplicateOf            domain.ID
	TopicMatches           []SearchResultEntry
	// PendingCaseID is the approval case opened by this write, when the memory
	// became a complete unconfirmed decision (E3T3, §5). It stays empty on
	// every other write.
	PendingCaseID domain.ID
	// EvidenceNotApplied reports that the request carried evidence that was
	// not written because the write was only a proposal (E4T1c item 3).
	EvidenceNotApplied bool
}

// update is the use case behind both entry points. It follows the same order
// as save (§7): validate, filter every free-text field, fingerprint the
// filtered request, then decide inside one write transaction over fresh reads.
func (d Dependencies) update(ctx context.Context, req UpdateRequest, trusted bool) (UpdateResult, error) {
	if err := req.Actor.Validate(); err != nil {
		return UpdateResult{}, err
	}
	if err := checkUpdateOutOfScope(req, trusted); err != nil {
		return UpdateResult{}, err
	}
	if req.MemoryID.IsEmpty() {
		return UpdateResult{}, domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	if req.ExpectedVersion < 1 {
		return UpdateResult{}, domain.NewError(domain.CodeInvalidInput, "expected_version", nil)
	}
	if strings.TrimSpace(req.IdempotencyKey) == "" {
		return UpdateResult{}, domain.NewError(domain.CodeInvalidInput, "idempotency_key", nil)
	}

	filtered, markers, err := d.filterUpdate(req)
	if err != nil {
		return UpdateResult{}, err
	}
	evidence, err := prepareEvidence(filtered.Evidence, trusted)
	if err != nil {
		return UpdateResult{}, err
	}

	// The evidence files are checked before the write transaction opens, like
	// save does, so no transaction waits on the file system. The stored memory,
	// its folder and the current version's evidence are read outside for that
	// check only; the transaction decides everything else over fresh reads.
	flags, existingFlags, err := d.evidenceChecksOutsideTx(ctx, req.MemoryID, evidence)
	if err != nil {
		return UpdateResult{}, err
	}

	// §9: the code state of the version this update may create is computed
	// before the write transaction opens, against the memory's worktree; an
	// idempotent replay answers the stored result without recomputing it.
	codeState := codeStateWrite{}
	if !d.hasStoredIdempotencyAnswer(ctx, req.IdempotencyKey) {
		// A memory that cannot be read here is decided by the transaction for
		// the other fields; an update that carries code_state cannot compute
		// it, so it surfaces the read error and writes nothing (§9).
		worktree, readErr := d.worktreePathOutsideTxErr(ctx, req.MemoryID)
		if readErr != nil {
			if filtered.CodeState != nil {
				return UpdateResult{}, readErr
			}
		} else {
			codeState, err = d.prepareCodeState(ctx, worktree, filtered.CodeState)
			if err != nil {
				return UpdateResult{}, err
			}
		}
	}

	fingerprintRequest := filtered
	fingerprintRequest.Actor = req.Actor

	return withIdempotency(ctx, d, "update", req.IdempotencyKey, fingerprintRequest,
		func(ctx context.Context, tx port.MemoryTx) (UpdateResult, error) {
			return d.applyUpdate(ctx, tx, fingerprintRequest, req.IdempotencyKey, trusted, markers, evidence, flags, existingFlags, codeState)
		})
}

// checkUpdateOutOfScope refuses every input update does not accept at this
// slice: inputs of later slices (D1), changes of scope or project, and
// authority as input (§5). Provenance is checked inside the transaction like
// in save.
func checkUpdateOutOfScope(req UpdateRequest, trusted bool) error {
	if len(req.Relationships) > 0 {
		return domain.NewError(domain.CodeInvalidInput, "relationships", map[string]any{"available": false})
	}
	if strings.TrimSpace(req.Authority) != "" {
		return domain.NewError(domain.CodeInvalidInput, "authority", nil)
	}
	if req.Scope != nil {
		scope := *req.Scope
		// §5: an agent asking global scope proposes the move in an approval
		// case and the memory stays in its project (T52). The trusted client
		// moves the memory to global directly with its own confirm_global
		// confirmation (S5); any other scope change, and an unknown scope, is
		// refused naming the field.
		agentGlobal := req.Actor.Kind == domain.ActorAgent && scope == domain.ScopeGlobal
		trustedGlobal := trusted && scope == domain.ScopeGlobal
		if !agentGlobal && !trustedGlobal {
			return domain.NewError(domain.CodeInvalidInput, "scope", map[string]any{"available": false})
		}
	}
	if !req.ProjectID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "project_id", map[string]any{"available": false})
	}
	return nil
}

// filterUpdate filters every free-text field the update carries, with the same
// rules as save: the content with nothing useful left is secret_rejected, a
// required source with nothing useful left is missing, and an optional or
// expected field that loses its meaning counts as absent. Content and source
// cannot be cleared.
func (d Dependencies) filterUpdate(req UpdateRequest) (UpdateRequest, []secretfilter.Marker, error) {
	fields := map[string]string{}
	out := req

	if req.Content != nil {
		if strings.TrimSpace(*req.Content) == "" {
			return UpdateRequest{}, nil, domain.NewError(domain.CodeInvalidInput, "content", nil)
		}
		fields["content"] = *req.Content
	}
	if req.Source != nil {
		if strings.TrimSpace(*req.Source) == "" {
			return UpdateRequest{}, nil, domain.NewError(domain.CodeInvalidInput, "source", nil)
		}
		fields["source"] = *req.Source
	}
	if req.RetrievalCue != nil {
		fields["retrieval_cue"] = *req.RetrievalCue
	}
	if req.Relevance != nil {
		fields["relevance"] = *req.Relevance
	}
	if req.ScopeComponent != nil {
		fields["scope_component"] = *req.ScopeComponent
	}
	if req.TopicKey != nil {
		fields["topic_key"] = *req.TopicKey
	}

	result := d.filter(fields)
	if req.Content != nil {
		if !result.UsefulFields["content"] {
			return UpdateRequest{}, nil, domain.NewError(domain.CodeSecretRejected, secretfilter.ContentField, nil)
		}
		value := result.Values["content"]
		out.Content = &value
	}
	if req.Source != nil {
		if !result.UsefulFields["source"] {
			return UpdateRequest{}, nil, domain.NewError(domain.CodeInvalidInput, "source", nil)
		}
		value := result.Values["source"]
		out.Source = &value
	}
	if req.RetrievalCue != nil {
		value := keepIfUseful(result, "retrieval_cue")
		out.RetrievalCue = &value
	}
	if req.Relevance != nil {
		value := keepIfUseful(result, "relevance")
		out.Relevance = &value
	}
	if req.ScopeComponent != nil {
		value := result.Values["scope_component"]
		out.ScopeComponent = &value
	}
	if req.TopicKey != nil {
		// A topic_key that normalises to empty after filtering is an explicit
		// degenerate key: invalid_input on topic_key (D-E2-8c).
		value := result.Values["topic_key"]
		if err := domain.ValidateTopicKeyFilter(value); err != nil {
			return UpdateRequest{}, nil, err
		}
		out.TopicKey = &value
	}

	markers := result.Markers
	if req.Entities != nil {
		entities := make([]EntityInput, 0, len(*req.Entities))
		for _, entity := range *req.Entities {
			parts := d.filter(map[string]string{"name": entity.Name, "kind": entity.Kind})
			markers = mergeMarkers(markers, renameMarkers(parts.Markers, "entities"))
			if !parts.UsefulFields["name"] || !parts.UsefulFields["kind"] {
				return UpdateRequest{}, nil, domain.NewError(domain.CodeInvalidInput, "entities", nil)
			}
			entities = append(entities, EntityInput{Name: parts.Values["name"], Kind: parts.Values["kind"]})
		}
		out.Entities = &entities
	}
	// Evidence excerpt, command and url text are free text too (§7): each part
	// is filtered on its own and every marker is reported under the evidence
	// field the client sent.
	if len(req.Evidence) > 0 {
		evidence, evidenceMarkers := d.filterEvidence(req.Evidence)
		markers = mergeMarkers(markers, evidenceMarkers)
		out.Evidence = evidence
	}
	return out, markers, nil
}

// applyUpdate runs inside the write transaction. It refuses a stale expected
// version, computes the new version from the fresh read, and inserts it only
// when something really changed; the earlier version is never touched.
func (d Dependencies) applyUpdate(
	ctx context.Context,
	tx port.MemoryTx,
	req UpdateRequest,
	idempotencyKey string,
	trusted bool,
	markers []secretfilter.Marker,
	evidence []evidenceRow,
	evidenceFlags []bool,
	existingFlags map[domain.ID]bool,
	codeState codeStateWrite,
) (UpdateResult, error) {
	// The idempotency key is free text too (§7); checked inside the
	// transaction so a retry of a stored key answers the same as the first call.
	if len(d.Detector.Find(idempotencyKey)) > 0 {
		return UpdateResult{}, domain.NewError(domain.CodeInvalidInput, "idempotency_key", nil)
	}
	// §15, §5: selected and cited are accepted as input only through the trusted
	// client path; an agent sending either gets forbidden (T104).
	provenance, err := domain.AdmitProvenanceLevel(req.ProvenanceLevel, trusted)
	if err != nil {
		return UpdateResult{}, err
	}

	record, err := tx.CurrentMemory(ctx, req.MemoryID)
	if err != nil {
		return UpdateResult{}, err
	}
	// Coordinator reading D-E4-22 (not a user decision): a new-content candidate
	// in pending_approval is what the user is asked to approve and is not
	// editable while pending, by either entry point: version_conflict on
	// memory_id and nothing written. An existing replacement is never pending
	// (it is not modified by the proposal), so it stays editable.
	if record.ProposalState == domain.ProposalPendingApproval {
		return UpdateResult{}, domain.NewError(domain.CodeVersionConflict, "memory_id",
			map[string]any{"current_version": record.CurrentVersion})
	}
	if record.CurrentVersion != req.ExpectedVersion {
		return UpdateResult{}, domain.NewError(domain.CodeVersionConflict, "expected_version",
			map[string]any{"current_version": record.CurrentVersion})
	}
	// §4: the only exit from superseded is an approved succession case; an
	// update never resurrects a replaced memory, from either entry and
	// including an evidence-only change, also during the scheduled window
	// while the replaced memory is still in force.
	if record.Status == domain.StatusSuperseded {
		return UpdateResult{}, domain.NewError(domain.CodeVersionConflict, "memory_id",
			map[string]any{"current_version": record.CurrentVersion})
	}
	current, err := tx.Version(ctx, req.MemoryID, record.CurrentVersion)
	if err != nil {
		return UpdateResult{}, err
	}
	currentEntities, err := tx.EntitiesOfVersion(ctx, req.MemoryID, record.CurrentVersion)
	if err != nil {
		return UpdateResult{}, err
	}
	// §9, D-E6-11: an update without code_state keeps the files and
	// fingerprints of the previous version unchanged; with code_state they are
	// replaced by the freshly computed ones.
	currentRecords, err := tx.ListCodeStateFiles(ctx, current.ID())
	if err != nil {
		return UpdateResult{}, err
	}
	currentCodeState := carryOverCodeState(currentRecords)
	nextCodeState := currentCodeState
	if req.CodeState != nil {
		nextCodeState = codeState.Files
		if nextCodeState == nil {
			nextCodeState = []CodeStateFile{}
		}
	}

	now := d.now()
	next := nextVersionFields{
		content:         current.Content(),
		source:          current.Source(),
		memoryType:      current.MemoryType(),
		scopeComponent:  current.ScopeComponent(),
		topicKey:        current.TopicKey(),
		retrievalCue:    current.RetrievalCue(),
		relevance:       current.Relevance(),
		epistemicStatus: current.EpistemicStatus(),
		confidence:      current.Confidence(),
		validFrom:       current.ValidFrom(),
		validUntil:      current.ValidUntil(),
	}
	if req.Content != nil {
		next.content = *req.Content
	}
	if req.Source != nil {
		next.source = *req.Source
	}
	if req.MemoryType != nil {
		next.memoryType = domain.MemoryType(strings.TrimSpace(string(*req.MemoryType)))
		if next.memoryType != "" && !next.memoryType.Valid() {
			return UpdateResult{}, domain.NewError(domain.CodeInvalidInput, "memory_type", nil)
		}
	}
	if req.RetrievalCue != nil {
		next.retrievalCue = strings.TrimSpace(*req.RetrievalCue)
	}
	if req.Relevance != nil {
		next.relevance = strings.TrimSpace(*req.Relevance)
	}
	if req.EpistemicStatus != nil {
		next.epistemicStatus = domain.EpistemicStatus(strings.TrimSpace(string(*req.EpistemicStatus)))
		if next.epistemicStatus != "" && !next.epistemicStatus.Valid() {
			return UpdateResult{}, domain.NewError(domain.CodeInvalidInput, "epistemic_status", nil)
		}
	}
	if req.Confidence != nil {
		c := domain.Confidence(strings.TrimSpace(string(*req.Confidence)))
		if c == "" {
			next.confidence = nil
		} else {
			if !c.Valid() {
				return UpdateResult{}, domain.NewError(domain.CodeInvalidInput, "confidence", nil)
			}
			next.confidence = &c
		}
	}
	if req.ValidFrom != nil {
		next.validFrom = req.ValidFrom.UTC()
	}
	// §10: the start date of a memory that replaces another one fixes when the
	// replaced memory's validity ends; changing it would open a gap or an
	// overlap, so it is refused and nothing is written. Setting the same
	// valid_from again is accepted, and its other fields stay editable.
	if req.ValidFrom != nil && !next.validFrom.Equal(current.ValidFrom()) {
		outgoing, err := replacementStartLocked(ctx, tx, record)
		if err != nil {
			return UpdateResult{}, err
		}
		if outgoing {
			return UpdateResult{}, domain.NewError(domain.CodeInvalidInput, "valid_from", nil)
		}
	}
	if req.ValidUntil.Present {
		if req.ValidUntil.At == nil {
			next.validUntil = nil
		} else {
			until := req.ValidUntil.At.UTC()
			next.validUntil = &until
		}
	}
	if req.ScopeComponent != nil {
		next.scopeComponent = strings.TrimSpace(*req.ScopeComponent)
	}
	if req.TopicKey != nil {
		next.topicKey = domain.NormalizeTopicKey(*req.TopicKey)
	}
	// §5: a direct update of the user through TrustedClientPort that carries
	// scope='global' moves the same memory to global (S5, T08), so the memory
	// keeps a global scope for the write and for its confirmation.
	effectiveScope := record.Scope
	if trusted && req.Scope != nil && *req.Scope == domain.ScopeGlobal {
		effectiveScope = domain.ScopeGlobal
	}

	// §5: an agent update that would move the memory to global (T52) or change
	// any versioned field of a confirmed decision (T51, T127, E4T1c) writes
	// nothing: the memory stays as it is and the change is proposed in an
	// approval case on the current version.
	var proposedEntities []domain.Entity
	if req.Entities != nil {
		// The proposed entity set is built without writing: saveEntities below
		// inserts new entities, and a proposal writes nothing at all.
		for _, input := range *req.Entities {
			candidate, err := domain.NewEntity(input.Name, input.Kind, domain.ScopeProject, record.ProjectID, now)
			if err != nil {
				return UpdateResult{}, err
			}
			proposedEntities = append(proposedEntities, candidate)
		}
	}
	proposals, err := d.updateProposalChanges(ctx, tx, req, record, current, next, proposedEntities, currentCodeState, nextCodeState)
	if err != nil {
		return UpdateResult{}, err
	}
	if len(proposals) > 0 {
		return d.proposeUpdate(ctx, tx, req, record, current, proposals, markers, now)
	}

	// §6, S3: verified_fact needs verifiable evidence for the new version.
	// Evidence already stored belongs to the version it was added at, so only
	// the evidence this update carries can prove the new version; without it
	// the new version is lowered and the answer declares it.
	baseDir, err := memoryEvidenceBaseDir(ctx, tx, record)
	if err != nil {
		return UpdateResult{}, err
	}
	verifiable := anyVerifiable(evidenceFlags)
	hasEvidence := len(evidence) > 0
	loweredEpistemic, lowered := domain.LowerEpistemicStatus(next.epistemicStatus, verifiable, hasEvidence)

	// The complete entity set of the new version (D12): absent keeps the set
	// of the current version, given replaces it (reusing or creating each
	// entity by its key), cleared empties it.
	var nextEntities []domain.Entity
	switch {
	case req.Entities == nil:
		nextEntities = currentEntities
	default:
		created, err := d.saveEntities(ctx, tx, *req.Entities, record.ProjectID, now)
		if err != nil {
			return UpdateResult{}, err
		}
		nextEntities = created
	}

	buildVersion := func(epistemic domain.EpistemicStatus, level domain.ProvenanceLevel) (domain.MemoryVersion, error) {
		return domain.NewVersion(domain.VersionInput{
			ID:              d.IDs.NewID(),
			Version:         1,
			Actor:           req.Actor,
			CreatedAt:       now,
			MemoryID:        req.MemoryID,
			VersionNumber:   record.CurrentVersion + 1,
			Content:         next.content,
			Source:          next.source,
			MemoryType:      next.memoryType,
			ScopeComponent:  next.scopeComponent,
			TopicKey:        next.topicKey,
			ProvenanceLevel: level,
			EpistemicStatus: epistemic,
			RetrievalCue:    next.retrievalCue,
			Relevance:       next.relevance,
			Confidence:      next.confidence,
			ValidFrom:       next.validFrom,
			ValidUntil:      next.validUntil,
			Dirty:           codeState.Dirty,
			Commit:          codeState.Commit,
			Entities:        nextEntities,
		})
	}
	// §5, §16: the version a trusted-client update creates carries its own
	// origin level. A trusted update that states none is the user's own
	// selection, so a version it creates is stored selected and confirmed; a
	// cited update keeps its cited origin and is never confirmed by its own
	// write. An update that creates no version never changes the origin level
	// nor writes a confirmation (§3: adding evidence creates no version), so
	// the selection is applied only to the version actually created.
	newProvenance := provenance
	if trusted && newProvenance == domain.ProvenanceDeclared {
		newProvenance = domain.ProvenanceSelected
	}
	// §5, S2: an agent changing the content or meaning of a cited or selected
	// memory creates a version born declared; never inherits cited or selected
	// (T50, T124). The one exception is a change of topic_key and/or
	// scope_component alone on a memory that is not a confirmed decision: the
	// meaning does not change and the new version keeps its origin level
	// (T123, T137).
	if req.Actor.Kind == domain.ActorAgent {
		newProvenance = domain.ProvenanceDeclared
		origin := current.ProvenanceLevel()
		if (origin == domain.ProvenanceCited || origin == domain.ProvenanceSelected) &&
			keyOnlyChange(current, currentEntities, next, nextEntities, sameCodeStateFiles(currentCodeState, nextCodeState)) {
			confirmed, err := isConfirmedDecision(ctx, tx, current)
			if err != nil {
				return UpdateResult{}, err
			}
			if !confirmed {
				newProvenance = origin
			}
		}
	}
	// The candidate compared for the no-op check uses the memory's CURRENT stored
	// provenance, not the admitted input level: an evidence-only or no-op update
	// never changes the origin level, so a provenance difference introduced by
	// the input default must not turn it into a version change (§3, §6, T80,
	// R1-001). The version actually created, when there is one, carries the
	// origin level this write intends.
	candidate, err := buildVersion(next.epistemicStatus, current.ProvenanceLevel())
	if err != nil {
		return UpdateResult{}, err
	}

	// Nothing really changed: no new version and no memory update; the answer
	// reports the current version and the key is stored so a retry answers
	// the same. The duplicate condition of §11 appears only by an update that
	// changes the content, the type or the component, so an unchanged version
	// never surfaces one (§13).
	if sameVersion(current, candidate) && sameEntitySet(currentEntities, nextEntities) &&
		sameCodeStateFiles(currentCodeState, nextCodeState) {
		// Nothing changed: no version is created. §3, §6: adding or correcting
		// evidence creates no version and never changes provenance_level or
		// raises authority, so an evidence-only trusted update writes no
		// confirmation either. The one change the trusted path still applies
		// here is a move to global scope, which is not a versioned field: it
		// carries its own confirm_global (S5, T08); it absorbs an open
		// global_scope proposal (R4-001) and, when the content is confirmed by
		// the trusted path (never cited or preliminary), settles the pending
		// decision and its unconfirmed_decision case (§5, §13, R3-003).
		if trusted && effectiveScope != record.Scope {
			caseProject := caseProjectID(record)
			contentConfirmed := trustedConfirmsContent(trusted, current.ProvenanceLevel(), current.MemoryType(), record.Status)
			moved, err := d.promoteTrustedGlobal(ctx, tx, record, current, contentConfirmed, now)
			if err != nil {
				return UpdateResult{}, err
			}
			record = moved
			if err := d.confirmNewVersion(ctx, tx, req.MemoryID, current.VersionNumber(), current, effectiveScope, req.Actor, now); err != nil {
				return UpdateResult{}, err
			}
			if contentConfirmed && current.MemoryType() == domain.MemoryTypeDecision && record.Status == domain.StatusActive {
				confirmedRecord, err := d.confirmDecisionRecord(ctx, tx, record, current, now)
				if err != nil {
					return UpdateResult{}, err
				}
				if err := tx.UpdateMemory(ctx, confirmedRecord); err != nil {
					return UpdateResult{}, err
				}
				record = confirmedRecord
			}
			// The move itself answers the open global_scope proposal on this
			// memory (§5, R4-001).
			if err := d.absorbCase(ctx, tx, caseProject, req.MemoryID, domain.CaseCauseGlobalScope, now); err != nil {
				return UpdateResult{}, err
			}
		}
		confirmed, err := tx.VersionConfirmed(ctx, req.MemoryID, current.VersionNumber())
		if err != nil {
			return UpdateResult{}, err
		}
		provenanceLevel, authority := decisionResponse(current, confirmed)
		// §3, S3: evidence creates no version. It is added at the current
		// version and, if that version declares verified_fact, it is
		// re-evaluated against the verifiable evidence of the version.
		known := make(map[domain.ID]bool, len(existingFlags)+len(evidence))
		for id, verifiable := range existingFlags {
			known[id] = verifiable
		}
		if len(evidence) > 0 {
			ids, err := d.insertEvidence(ctx, tx, evidence, req.MemoryID, record.CurrentVersion, req.Actor, now)
			if err != nil {
				return UpdateResult{}, err
			}
			for i, id := range ids {
				if i < len(evidenceFlags) {
					known[id] = evidenceFlags[i]
				}
			}
		}
		records, err := tx.ListEvidence(ctx, req.MemoryID, evidenceVisibilityProject(record))
		if err != nil {
			return UpdateResult{}, err
		}
		effective, reevaluatedLowered := effectiveEpistemicStatus(current.EpistemicStatus(), records, current.VersionNumber(), baseDir, known)
		completeness := domain.EvaluateCompletenessWithEvidence(current, hasEvidenceAtVersion(records, current.VersionNumber()))
		// §13, D-E6-5: this write touched the memory, so its mechanical cases
		// are curated even when no version was created.
		if err := d.curateMechanical(ctx, tx, req.MemoryID, now); err != nil {
			return UpdateResult{}, err
		}
		return UpdateResult{
			MemoryID:               req.MemoryID,
			Version:                current.VersionNumber(),
			UnchangedVersion:       true,
			Status:                 record.Status,
			ProvenanceLevel:        provenanceLevel,
			Authority:              authority,
			EpistemicStatus:        effective,
			EpistemicStatusLowered: reevaluatedLowered,
			DecisionConfirmation:   record.DecisionConfirmation,
			ChangedFields:          nil,
			MissingFields:          completeness.MissingFields,
			EmptyFields:            completeness.EmptyFields,
			SecretMarkers:          markers,
		}, nil
	}

	// A new version is created from here on. It must satisfy §6 for itself: if it
	// requests verified_fact without verifiable evidence it is stored lowered,
	// and the answer says so. The version created carries the origin level this
	// write intends.
	storedEpistemic := next.epistemicStatus
	if lowered {
		storedEpistemic = loweredEpistemic
	}
	newVersion, err := buildVersion(storedEpistemic, newProvenance)
	if err != nil {
		return UpdateResult{}, err
	}

	// §11.1: the topic matches are the currently valid memories of the new key
	// of the same project plus the global ones, read before the write and
	// excluding this memory itself. Only a change of topic_key answers them.
	topicKeyChanged := newVersion.TopicKey() != current.TopicKey()
	var topicMatches []SearchResultEntry
	if topicKeyChanged {
		topicMatches, err = d.topicMatches(ctx, tx, record.ProjectID, newVersion.TopicKey(), now, req.MemoryID)
		if err != nil {
			return UpdateResult{}, err
		}
	}

	// §11, §13: an update that changes the content, the type or the component
	// until the version equals another currently valid memory makes the memory
	// an exact duplicate. The write is still a new version and the duplicate is
	// surfaced; the mechanical duplicate case belongs to E3.
	var duplicateOf domain.ID
	if newVersion.Content() != current.Content() ||
		newVersion.MemoryType() != current.MemoryType() ||
		newVersion.ScopeComponent() != current.ScopeComponent() {
		duplicateOf, err = d.findExactDuplicate(ctx, tx, record.ProjectID, record.Scope,
			newVersion.Content(), newVersion.MemoryType(), newVersion.ScopeComponent(), now, req.MemoryID)
		if err != nil {
			return UpdateResult{}, err
		}
	}
	completeness := domain.EvaluateCompletenessWithEvidence(newVersion, len(evidence) > 0)
	// A new version never inherits a confirmation of the previous one (§5): an
	// active decision starts pending and opens its case on this exact version,
	// even when the previous version was confirmed or declined (T147). A
	// preliminary decision stays pending and opens nothing until it is complete.
	// The trusted client's update is the only path that confirms the new
	// version: the memory is then confirmed and no case is opened for it (S2,
	// §16, T54). A cited version is never confirmed by its own write, whatever
	// its scope (T45, T141); a direct global write writes confirm_global (T08).
	contentConfirmed := trustedConfirmsContent(trusted, newProvenance,
		newVersion.MemoryType(), completeness.Status)
	scopeConfirmed := trusted && effectiveScope == domain.ScopeGlobal
	decisionConfirmation := decisionConfirmationState(newVersion.MemoryType(), completeness.Status, "")
	if contentConfirmed && newVersion.MemoryType() == domain.MemoryTypeDecision && completeness.Status == domain.StatusActive {
		decisionConfirmation = domain.DecisionConfirmed
	}

	updated := record
	updated.Version = record.Version + 1
	updated.CurrentVersion = newVersion.VersionNumber()
	updated.Status = completeness.Status
	updated.ScopeComponent = newVersion.ScopeComponent()
	updated.TopicKey = newVersion.TopicKey()
	updated.MemoryType = newVersion.MemoryType()
	updated.Authority = newVersion.Authority(contentConfirmed)
	updated.DecisionConfirmation = decisionConfirmation
	updated.ValidFrom = newVersion.ValidFrom()
	updated.ValidUntil = newVersion.ValidUntil()
	updated.UpdatedAt = now

	if err := tx.InsertVersion(ctx, newVersion); err != nil {
		return UpdateResult{}, err
	}
	// §3, §9: the code_state_files rows of the new version are written in the
	// same transaction that inserted it.
	if err := d.insertCodeStateFiles(ctx, tx, newVersion.ID(), nextCodeState); err != nil {
		return UpdateResult{}, err
	}
	for _, entity := range nextEntities {
		if err := tx.LinkEntity(ctx, port.MemoryEntityLink{
			MemoryID:      req.MemoryID,
			VersionNumber: newVersion.VersionNumber(),
			EntityID:      entity.ID(),
		}); err != nil {
			return UpdateResult{}, err
		}
	}
	if _, err := d.insertEvidence(ctx, tx, evidence, req.MemoryID, newVersion.VersionNumber(), req.Actor, now); err != nil {
		return UpdateResult{}, err
	}
	if err := tx.UpdateMemory(ctx, updated); err != nil {
		return UpdateResult{}, err
	}
	// The trusted update confirms its new version (approve_decision for a
	// decision, approve_memory otherwise, confirm_global when it moved the
	// memory to global) and, when it also asked for global scope, moves the
	// memory with the global entities of its current version (S5, T54, T08).
	if trusted {
		if effectiveScope != record.Scope {
			if _, err := d.promoteTrustedGlobal(ctx, tx, updated, newVersion, contentConfirmed, now); err != nil {
				return UpdateResult{}, err
			}
		}
		if scopeConfirmed || contentConfirmed {
			if err := d.confirmNewVersion(ctx, tx, req.MemoryID, newVersion.VersionNumber(), newVersion, effectiveScope, req.Actor, now); err != nil {
				return UpdateResult{}, err
			}
		}
		caseProject := caseProjectID(record)
		if contentConfirmed {
			// §5, §13, D-E3-12, D-E3-13: the confirmation of the current version
			// removes the cause of the open cases of this memory it answers: the
			// unconfirmed_decision case of the previous version and the
			// global_scope case an agent proposed when the move itself applies.
			// The core absorbs them with resolution='cause_gone'.
			if err := d.absorbCase(ctx, tx, caseProject, req.MemoryID,
				domain.CaseCauseUnconfirmedDecision, now); err != nil {
				return UpdateResult{}, err
			}
		}
		if effectiveScope != record.Scope {
			if err := d.absorbCase(ctx, tx, caseProject, req.MemoryID,
				domain.CaseCauseGlobalScope, now); err != nil {
				return UpdateResult{}, err
			}
		}
	}
	pendingCaseID, err := d.openDecisionCase(ctx, tx, req.MemoryID, caseProjectID(record),
		newVersion.VersionNumber(), completeness.Status, decisionConfirmation, req.Actor, now)
	if err != nil {
		return UpdateResult{}, err
	}
	// §13: the mechanical curation of the memory this write leaves in force.
	if err := d.curateMechanical(ctx, tx, req.MemoryID, now); err != nil {
		return UpdateResult{}, err
	}

	provenanceLevel, authority := decisionResponse(newVersion, contentConfirmed)
	return UpdateResult{
		MemoryID:               req.MemoryID,
		Version:                newVersion.VersionNumber(),
		UnchangedVersion:       false,
		Status:                 completeness.Status,
		ProvenanceLevel:        provenanceLevel,
		Authority:              authority,
		EpistemicStatus:        newVersion.EpistemicStatus(),
		EpistemicStatusLowered: lowered,
		DecisionConfirmation:   decisionConfirmation,
		ChangedFields:          changedFields(&current, currentEntities, newVersion, nextEntities),
		MissingFields:          completeness.MissingFields,
		EmptyFields:            completeness.EmptyFields,
		SecretMarkers:          markers,
		DuplicateOf:            duplicateOf,
		TopicMatches:           topicMatches,
		PendingCaseID:          pendingCaseID,
	}, nil
}

// nextVersionFields holds the versioned values an update starts from before
// the pointers of the request are applied over them.
type nextVersionFields struct {
	content         string
	source          string
	memoryType      domain.MemoryType
	scopeComponent  string
	topicKey        string
	retrievalCue    string
	relevance       string
	epistemicStatus domain.EpistemicStatus
	confidence      *domain.Confidence
	validFrom       time.Time
	validUntil      *time.Time
}

// keyOnlyChange reports whether the only versioned change the update makes is
// topic_key and/or scope_component, with the entity set untouched (§5).
func keyOnlyChange(current domain.MemoryVersion, currentEntities []domain.Entity, next nextVersionFields, nextEntities []domain.Entity, sameCodeState bool) bool {
	if !sameCodeState {
		return false
	}
	if next.content != current.Content() ||
		next.source != current.Source() ||
		next.memoryType != current.MemoryType() ||
		next.retrievalCue != current.RetrievalCue() ||
		next.relevance != current.Relevance() ||
		next.epistemicStatus != current.EpistemicStatus() ||
		!sameOptionalConfidence(next.confidence, current.Confidence()) ||
		!next.validFrom.Equal(current.ValidFrom()) ||
		!sameOptionalTime(next.validUntil, current.ValidUntil()) ||
		!sameEntitySet(currentEntities, nextEntities) {
		return false
	}
	return domain.NormalizeTopicKey(next.topicKey) != current.TopicKey() ||
		next.scopeComponent != current.ScopeComponent()
}

// sameVersion reports whether every versioned field of the two versions is
// equal, so a new immutable version would say nothing new.
func sameVersion(previous, current domain.MemoryVersion) bool {
	return previous.Content() == current.Content() &&
		previous.RetrievalCue() == current.RetrievalCue() &&
		previous.Relevance() == current.Relevance() &&
		previous.MemoryType() == current.MemoryType() &&
		previous.Source() == current.Source() &&
		previous.EpistemicStatus() == current.EpistemicStatus() &&
		previous.ScopeComponent() == current.ScopeComponent() &&
		previous.TopicKey() == current.TopicKey() &&
		previous.ProvenanceLevel() == current.ProvenanceLevel() &&
		previous.ValidFrom().Equal(current.ValidFrom()) &&
		sameOptionalTime(previous.ValidUntil(), current.ValidUntil()) &&
		sameOptionalConfidence(previous.Confidence(), current.Confidence())
}

func sameOptionalConfidence(a, b *domain.Confidence) bool {
	if a == nil || b == nil {
		return a == nil && b == nil
	}
	return *a == *b
}

// sameEntitySet reports whether the two complete entity sets hold the same
// entities, whatever their order.
func sameEntitySet(a, b []domain.Entity) bool {
	if len(a) != len(b) {
		return false
	}
	ids := make(map[domain.ID]bool, len(a))
	for _, e := range a {
		ids[e.ID()] = true
	}
	for _, e := range b {
		if !ids[e.ID()] {
			return false
		}
	}
	return true
}

// replacementStartLocked reports whether the memory has an outgoing supersedes
// relation, so it is the replacement of another memory and its start date is
// bound to the closing instant fixed on that memory (§10).
func replacementStartLocked(ctx context.Context, tx port.MemoryTx, record port.MemoryRecord) (bool, error) {
	relations, err := tx.ListRelations(ctx, record.ID, visibilityProject(record))
	if err != nil {
		return false, err
	}
	for _, rel := range relations {
		if rel.RelationType == domain.RelationTypeSupersedes && rel.FromMemoryID == record.ID {
			return true, nil
		}
	}
	return false, nil
}
