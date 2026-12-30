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
	CodeState     string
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
}

// update is the use case behind both entry points. It follows the same order
// as save (§7): validate, filter every free-text field, fingerprint the
// filtered request, then decide inside one write transaction over fresh reads.
func (d Dependencies) update(ctx context.Context, req UpdateRequest, trusted bool) (UpdateResult, error) {
	if err := req.Actor.Validate(); err != nil {
		return UpdateResult{}, err
	}
	if err := checkUpdateOutOfScope(req); err != nil {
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

	fingerprintRequest := filtered
	fingerprintRequest.Actor = req.Actor

	return withIdempotency(ctx, d, "update", req.IdempotencyKey, fingerprintRequest,
		func(ctx context.Context, tx port.MemoryTx) (UpdateResult, error) {
			return d.applyUpdate(ctx, tx, fingerprintRequest, req.IdempotencyKey, markers, evidence, flags, existingFlags)
		})
}

// checkUpdateOutOfScope refuses every input update does not accept in E1:
// inputs of later slices (D1), changes of scope or project, and authority as
// input (§5). Provenance is checked inside the transaction like in save.
func checkUpdateOutOfScope(req UpdateRequest) error {
	if err := domain.AdmitAbsent("code_state", req.CodeState); err != nil {
		return err
	}
	if len(req.Relationships) > 0 {
		return domain.NewError(domain.CodeInvalidInput, "relationships", map[string]any{"available": false})
	}
	if strings.TrimSpace(req.Authority) != "" {
		return domain.NewError(domain.CodeInvalidInput, "authority", nil)
	}
	if req.Scope != nil {
		scope := *req.Scope
		// §5: an agent asking global scope proposes the move in an approval
		// case and the memory stays in its project (T52). Changing to project
		// or an unknown scope, and the trusted client's direct global update
		// until its own path exists (E3T5), stay refused naming the field.
		agentGlobal := req.Actor.Kind == domain.ActorAgent && scope == domain.ScopeGlobal
		if !agentGlobal {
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
	markers []secretfilter.Marker,
	evidence []evidenceRow,
	evidenceFlags []bool,
	existingFlags map[domain.ID]bool,
) (UpdateResult, error) {
	// The idempotency key is free text too (§7); checked inside the
	// transaction so a retry of a stored key answers the same as the first call.
	if len(d.Detector.Find(idempotencyKey)) > 0 {
		return UpdateResult{}, domain.NewError(domain.CodeInvalidInput, "idempotency_key", nil)
	}
	// §15, D4, S14: selected and cited are refused for every caller in E1.
	provenance, err := domain.AdmitProvenanceLevel(req.ProvenanceLevel)
	if err != nil {
		return UpdateResult{}, err
	}

	record, err := tx.CurrentMemory(ctx, req.MemoryID)
	if err != nil {
		return UpdateResult{}, err
	}
	if record.CurrentVersion != req.ExpectedVersion {
		return UpdateResult{}, domain.NewError(domain.CodeVersionConflict, "expected_version",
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

	// §5: an agent update that would move the memory to global (T52) or change
	// a protected field of a confirmed decision (T51, T127) writes nothing:
	// the memory stays as it is and the change is proposed in an approval case
	// on the current version.
	proposals, err := d.updateProposalChanges(ctx, tx, req, record, current, next)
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

	buildVersion := func(epistemic domain.EpistemicStatus) (domain.MemoryVersion, error) {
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
			ProvenanceLevel: provenance,
			EpistemicStatus: epistemic,
			RetrievalCue:    next.retrievalCue,
			Relevance:       next.relevance,
			Confidence:      next.confidence,
			ValidFrom:       next.validFrom,
			ValidUntil:      next.validUntil,
			Entities:        nextEntities,
		})
	}
	newVersion, err := buildVersion(next.epistemicStatus)
	if err != nil {
		return UpdateResult{}, err
	}

	// Nothing really changed: no new version and no memory update; the answer
	// reports the current version and the key is stored so a retry answers
	// the same. The duplicate condition of §11 appears only by an update that
	// changes the content, the type or the component, so an unchanged version
	// never surfaces one (§13).
	if sameVersion(current, newVersion) && sameEntitySet(currentEntities, nextEntities) {
		// Nothing changed: the confirmation of the exact version is carried
		// forward untouched, so a confirmed decision stays confirmed and a
		// declined one stays declined and never reopens a case for that version
		// (T77).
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

	// A new version must satisfy §6 for itself: if it requests verified_fact
	// without verifiable evidence it is stored lowered, and the answer says so.
	if lowered {
		newVersion, err = buildVersion(loweredEpistemic)
		if err != nil {
			return UpdateResult{}, err
		}
	}
	completeness := domain.EvaluateCompletenessWithEvidence(newVersion, len(evidence) > 0)
	// A new version never inherits a confirmation of the previous one (§5): an
	// active decision starts pending and opens its case on this exact version,
	// even when the previous version was confirmed or declined (T147). A
	// preliminary decision stays pending and opens nothing until it is complete.
	decisionConfirmation := decisionConfirmationState(newVersion.MemoryType(), completeness.Status, "")

	updated := record
	updated.Version = record.Version + 1
	updated.CurrentVersion = newVersion.VersionNumber()
	updated.Status = completeness.Status
	updated.ScopeComponent = newVersion.ScopeComponent()
	updated.TopicKey = newVersion.TopicKey()
	updated.MemoryType = newVersion.MemoryType()
	updated.Authority = newVersion.Authority(false)
	updated.DecisionConfirmation = decisionConfirmation
	updated.ValidFrom = newVersion.ValidFrom()
	updated.ValidUntil = newVersion.ValidUntil()
	updated.UpdatedAt = now

	if err := tx.InsertVersion(ctx, newVersion); err != nil {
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
	pendingCaseID, err := d.openDecisionCase(ctx, tx, req.MemoryID, record.ProjectID,
		newVersion.VersionNumber(), completeness.Status, decisionConfirmation, req.Actor, now)
	if err != nil {
		return UpdateResult{}, err
	}

	provenanceLevel, authority := decisionResponse(newVersion, false)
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
