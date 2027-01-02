package app

import (
	"context"
	"strings"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/app/secretfilter"
	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// EntityInput is one entity named by a write. Name and kind are free text and
// pass the secret filter before anything uses them.
type EntityInput struct {
	Name string
	Kind string
}

// RelationshipInput is one relationship a save asks for (§15). Type is
// relates_to or contradicts; contradicts requires a non-empty reason, which
// passes the secret filter. Relationships of later slices (supersedes) are
// refused naming the field (D-E3-7).
type RelationshipInput struct {
	Type       string
	ToMemoryID domain.ID
	Reason     string
}

// SaveRequest is the input of save (§15). Actor kind is fixed by the entry
// point (D8) and never read from here. The project comes either from
// ProjectID or from Path: a linked folder resolves to its project and a new
// folder creates its project in the same transaction (decision D12).
type SaveRequest struct {
	Actor           domain.Actor
	IdempotencyKey  string
	Content         string
	Source          string
	Scope           domain.Scope
	ProjectID       domain.ID
	Path            string
	MemoryType      domain.MemoryType
	RetrievalCue    string
	Relevance       string
	EpistemicStatus domain.EpistemicStatus
	ProvenanceLevel domain.ProvenanceLevel
	Confidence      *domain.Confidence
	ValidFrom       *time.Time
	ValidUntil      *time.Time
	ScopeComponent  string
	Entities        []EntityInput
	// TopicKey is an optional shared topic (§11.1): it is normalised, filtered
	// and validated, and its absence is fine.
	TopicKey string
	// Inputs of later slices: any non-empty value is rejected naming the
	// field and saying it is not available yet (D1).
	Authority     string
	CodeState     []CodeStateInput
	Evidence      []EvidenceInput
	Relationships []RelationshipInput
}

// SaveResult is the answer of save (§15). DuplicateOf names the existing
// memory when the content is an exact duplicate (§11): no memory is created
// then, MemoryID stays empty and nothing of the existing memory is modified or
// revealed beyond its id. Candidates and TopicMatches are the brief index of
// §12 for the similar memories and the memories sharing the topic key. The
// E3 output pending_case_id is absent, not returned empty.
type SaveResult struct {
	MemoryID               domain.ID
	Version                int
	Status                 domain.Status
	ProvenanceLevel        domain.ProvenanceLevel
	Authority              domain.Authority
	EpistemicStatus        domain.EpistemicStatus
	EpistemicStatusLowered bool
	DecisionConfirmation   domain.DecisionConfirmation
	MissingFields          []string
	EmptyFields            []string
	SecretMarkers          []secretfilter.Marker
	ProjectID              domain.ID
	ProjectCreated         bool
	DuplicateOf            domain.ID
	Candidates             []SearchResultEntry
	TopicMatches           []SearchResultEntry
	// PendingCaseID is the approval case opened by this write, when the
	// memory is a complete unconfirmed decision (E3T3, §5). It stays empty on
	// every other write.
	PendingCaseID domain.ID
}

// save is the use case behind both entry points.
//
// Order matters (§7): the whole request is validated, every free-text field is
// filtered, and only the filtered request is fingerprinted and stored. Git is
// asked about the folder before the write transaction opens; the transaction
// then decides over fresh reads and rolls back everything, the idempotency key
// included, on any error.
func (d Dependencies) save(ctx context.Context, req SaveRequest, trusted bool) (SaveResult, error) {
	if err := req.Actor.Validate(); err != nil {
		return SaveResult{}, err
	}
	if err := checkSaveLaterInputs(req); err != nil {
		return SaveResult{}, err
	}
	if strings.TrimSpace(req.IdempotencyKey) == "" {
		return SaveResult{}, domain.NewError(domain.CodeInvalidInput, "idempotency_key", nil)
	}

	filtered, markers, err := d.filterSave(req)
	if err != nil {
		return SaveResult{}, err
	}
	// §5, D-E3-4: a cited memory carries its original message or choice as
	// proof, stored as a report from the trusted client when the request does
	// not already bring one (T45, T141).
	evidenceInput := filtered.Evidence
	if trusted && filtered.ProvenanceLevel == domain.ProvenanceCited && !hasReportEvidence(evidenceInput) {
		evidenceInput = append(append([]EvidenceInput(nil), evidenceInput...), citedProofEvidence(filtered.Content))
	}
	evidence, err := prepareEvidence(evidenceInput, trusted)
	if err != nil {
		return SaveResult{}, err
	}

	// Resolve the folder before the transaction so Git is never called while
	// a write transaction is open (D12). A folder whose path is identity and
	// carries a secret is refused here (D13), before the key is touched.
	var resolved ResolvedPath
	var resolvedReady bool
	var pathGone error
	if strings.TrimSpace(req.Path) != "" {
		resolved, err = d.inspect(ctx, req.Path)
		switch {
		case err == nil:
			filtered.Path = resolved.Path
			resolvedReady = true
		case domain.IsCode(err, domain.CodeNotFound):
			// A known folder that no longer exists keeps resolving to its
			// project, as status does (§8): the transaction decides over the
			// stored locations before reporting not_found.
			pathGone = err
		default:
			return SaveResult{}, err
		}
	}

	// The files an evidence file_excerpt names are checked before the write
	// transaction opens, so no transaction waits on the file system and no
	// refusal of the check escapes as an error: a file that cannot be checked
	// makes its evidence not verifiable.
	base := saveEvidenceBase(resolved)
	flags := verifiableFlags(evidence, base)

	// §9: the code state a save records is computed before the write
	// transaction opens, against the folder the memory will carry (the same
	// base the evidence check uses: the worktree when the folder has Git, the
	// resolved folder otherwise, so a folder without Git still records
	// fingerprints). An idempotent replay answers the stored result without
	// recomputing it.
	codeState := codeStateWrite{}
	if !d.hasStoredIdempotencyAnswer(ctx, req.IdempotencyKey) {
		codeState, err = d.prepareCodeState(ctx, base, filtered.CodeState)
		if err != nil {
			return SaveResult{}, err
		}
	}

	fingerprintRequest := filtered
	fingerprintRequest.Actor = req.Actor

	result, err := withIdempotency(ctx, d, "save", req.IdempotencyKey, fingerprintRequest,
		func(ctx context.Context, tx port.MemoryTx) (SaveResult, error) {
			return d.applySave(ctx, tx, fingerprintRequest, req.IdempotencyKey, trusted, resolved, resolvedReady, pathGone, markers, evidence, flags, base, codeState)
		})
	if err != nil {
		return SaveResult{}, err
	}
	return result, nil
}

// checkSaveLaterInputs refuses every input of a later slice, naming the field
// and saying it is not available yet (D1).
func checkSaveLaterInputs(req SaveRequest) error {
	if err := checkRelationshipsShape(req.Relationships); err != nil {
		return err
	}
	// authority is computed (§5): sending it is always invalid input.
	if strings.TrimSpace(req.Authority) != "" {
		return domain.NewError(domain.CodeInvalidInput, "authority", nil)
	}
	// Both scopes are admitted here: the trusted client saves globally with its
	// own confirmation (T08) and the agent's global save becomes a proposal in
	// its project inside the transaction (T07); any other value is invalid.
	scope := domain.Scope(strings.TrimSpace(string(req.Scope)))
	if scope != domain.ScopeProject && scope != domain.ScopeGlobal {
		return domain.NewError(domain.CodeInvalidInput, "scope", nil)
	}
	return nil
}

// filterSave filters every free-text field of the request before anything else
// uses it, and applies the "nothing useful left" rule (§7, S8): a content with
// nothing useful left is secret_rejected, a required source with nothing
// useful left is missing, and an expected or optional field that loses its
// meaning counts as absent.
func (d Dependencies) filterSave(req SaveRequest) (SaveRequest, []secretfilter.Marker, error) {
	if strings.TrimSpace(req.Content) == "" {
		return SaveRequest{}, nil, domain.NewError(domain.CodeInvalidInput, "content", nil)
	}
	if strings.TrimSpace(req.Source) == "" {
		return SaveRequest{}, nil, domain.NewError(domain.CodeInvalidInput, "source", nil)
	}

	fields := map[string]string{
		"content":         req.Content,
		"source":          req.Source,
		"retrieval_cue":   req.RetrievalCue,
		"relevance":       req.Relevance,
		"scope_component": req.ScopeComponent,
		"topic_key":       req.TopicKey,
	}
	result := d.filter(fields)
	if !result.Useful {
		return SaveRequest{}, nil, domain.NewError(domain.CodeSecretRejected, secretfilter.ContentField, nil)
	}
	if !result.UsefulFields["source"] {
		return SaveRequest{}, nil, domain.NewError(domain.CodeInvalidInput, "source", nil)
	}

	markers := result.Markers
	out := req
	out.Content = result.Values["content"]
	out.Source = result.Values["source"]
	out.RetrievalCue = keepIfUseful(result, "retrieval_cue")
	out.Relevance = keepIfUseful(result, "relevance")
	out.ScopeComponent = result.Values["scope_component"]
	if value, ok := result.Values["path"]; ok {
		out.Path = value
	}
	out.TopicKey = result.Values["topic_key"]
	// A topic_key that normalises to empty (an explicit degenerate key such as
	// "-" or "///") is invalid_input on topic_key, not a silent empty key
	// (D-E2-8c).
	if err := domain.ValidateTopicKeyFilter(out.TopicKey); err != nil {
		return SaveRequest{}, nil, err
	}

	// §3, §5: a relationship reason is free text too. Each reason is filtered
	// on its own and its markers are reported under the input field.
	if len(req.Relationships) > 0 {
		relationships := make([]RelationshipInput, 0, len(req.Relationships))
		for _, rel := range req.Relationships {
			// The type is trimmed exactly like link trims it, so a padded
			// contradicts requires and filters the reason the same way.
			relationType := domain.RelationType(strings.TrimSpace(rel.Type))
			required := relationType == domain.RelationTypeContradicts
			reason, reasonMarkers, err := d.filterContradictionReason(rel.Reason, required)
			if err != nil {
				return SaveRequest{}, nil, err
			}
			markers = mergeMarkers(markers, renameMarkers(reasonMarkers, "relationships"))
			next := rel
			next.Type = string(relationType)
			next.Reason = reason
			relationships = append(relationships, next)
		}
		out.Relationships = relationships
	}

	// Entity names and kinds are free text too (§7). Each part is filtered on
	// its own and every marker is reported under the field the client sent.
	out.Entities = make([]EntityInput, 0, len(req.Entities))
	for _, entity := range req.Entities {
		parts := d.filter(map[string]string{"name": entity.Name, "kind": entity.Kind})
		markers = mergeMarkers(markers, renameMarkers(parts.Markers, "entities"))
		if !parts.UsefulFields["name"] || !parts.UsefulFields["kind"] {
			// An entity that loses its meaning cannot be stored: it is invalid
			// input on the field it came from.
			return SaveRequest{}, nil, domain.NewError(domain.CodeInvalidInput, "entities", nil)
		}
		out.Entities = append(out.Entities, EntityInput{
			Name: parts.Values["name"],
			Kind: parts.Values["kind"],
		})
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

// renameMarkers reports every marker under one field name, so markers of the
// parts of an entity carry the input field the client sent.
func renameMarkers(markers []secretfilter.Marker, field string) []secretfilter.Marker {
	out := make([]secretfilter.Marker, 0, len(markers))
	for _, m := range markers {
		out = append(out, secretfilter.Marker{Field: field, Kind: m.Kind})
	}
	return out
}

// keepIfUseful returns the filtered text of an expected field, or empty when
// after filtering nothing useful is left: an expected field that lost its
// meaning counts as missing, so the memory becomes preliminary (S6, S8).
func keepIfUseful(result secretfilter.Result, field string) string {
	if !result.UsefulFields[field] {
		return ""
	}
	return result.Values[field]
}

// applySave runs inside the write transaction: it resolves the project (adding
// a location when a linked folder gained a remote hint, creating the project
// and its first location for a new folder) and stores the memory with its
// first immutable version and its entities.
func (d Dependencies) applySave(
	ctx context.Context,
	tx port.MemoryTx,
	req SaveRequest,
	idempotencyKey string,
	trusted bool,
	resolved ResolvedPath,
	resolvedReady bool,
	pathGone error,
	markers []secretfilter.Marker,
	evidence []evidenceRow,
	evidenceFlags []bool,
	evidenceBase string,
	codeState codeStateWrite,
) (SaveResult, error) {
	// The idempotency key is free text too (§7): a secret in it makes the
	// request invalid_input and the key is not stored. It is checked inside
	// the transaction so a retry of a stored key answers the same as the first
	// call instead of being refused for a key that was already accepted.
	if len(d.Detector.Find(idempotencyKey)) > 0 {
		return SaveResult{}, domain.NewError(domain.CodeInvalidInput, "idempotency_key", nil)
	}
	now := d.now()
	// §15, §5: selected and cited are accepted as input only through the trusted
	// client path; an agent sending either gets forbidden (T10). It is checked
	// inside the transaction so a retry of a stored key answers the same, and
	// nothing is written on refusal. A trusted save without a stated level is
	// the user's own selection, so its version carries origin selected; a cited
	// save keeps cited as its origin.
	provenance, err := domain.AdmitProvenanceLevel(req.ProvenanceLevel, trusted)
	if err != nil {
		return SaveResult{}, err
	}
	if trusted && provenance == domain.ProvenanceDeclared {
		provenance = domain.ProvenanceSelected
	}
	projectID, projectCreated, locationMarkers, err := d.resolveSaveProject(ctx, tx, req, resolved, resolvedReady, pathGone, now)
	if err != nil {
		return SaveResult{}, err
	}
	markers = mergeMarkers(markers, locationMarkers)

	worktreePath := resolved.Worktree
	if !resolvedReady {
		worktreePath = ""
	}

	// §5: an agent asking global scope creates the memory in its project and
	// proposes the move in an approval case (T07).
	var proposed []proposalChange
	effectiveScope := req.Scope
	if req.Actor.Kind == domain.ActorAgent && req.Scope == domain.ScopeGlobal {
		effectiveScope = domain.ScopeProject
		proposed = append(proposed, proposalChange{
			Cause:  domain.CaseCauseGlobalScope,
			Fields: []string{"scope"},
			Change: "scope=global",
		})
	}

	// §6, S3: verified_fact needs verifiable evidence for this version. A
	// command_result from the trusted client, or a file_excerpt that matches
	// its file, proves it; without verifiable evidence it is lowered to
	// observation when some evidence exists and to inference when none does,
	// and the answer declares the lowering.
	verifiable := anyVerifiable(evidenceFlags)
	hasEvidence := len(evidence) > 0
	epistemic, lowered := domain.LowerEpistemicStatus(
		domain.EpistemicStatus(strings.TrimSpace(string(req.EpistemicStatus))), verifiable, hasEvidence)

	memoryType := domain.MemoryType(strings.TrimSpace(string(req.MemoryType)))

	// §11, S1: an exact duplicate of a currently valid memory of the same
	// project or of the global ones creates no memory and writes nothing but
	// the idempotency key of this answer. The check runs before any write so a
	// duplicate leaves no entity, project row or memory behind; the answer
	// describes the refusal only, so no field of a memory that was not created
	// is reported.
	if duplicateOf, err := d.findExactDuplicate(ctx, tx, projectID, effectiveScope, req.Content, memoryType, req.ScopeComponent, now, ""); err != nil {
		return SaveResult{}, err
	} else if !duplicateOf.IsEmpty() {
		// §11, S4, D-E3-5: the evidence of the duplicate save is added to the
		// existing memory at its current version. No memory and no version are
		// created, and provenance_level and authority do not change.
		existing, err := tx.CurrentMemory(ctx, duplicateOf)
		if err != nil {
			return SaveResult{}, err
		}
		if len(evidence) > 0 {
			if _, err := d.insertEvidence(ctx, tx, evidence, duplicateOf, existing.CurrentVersion, req.Actor, now); err != nil {
				return SaveResult{}, err
			}
		}
		// §11, S4, T58: a trusted-client save of an exact duplicate registers the
		// user's confirmation on the existing memory and its current version:
		// approve_decision when it is a decision, approve_memory otherwise.
		if trusted {
			if err := d.confirmExistingVersion(ctx, tx, existing, req.Actor, now); err != nil {
				return SaveResult{}, err
			}
		}
		// §13, D-E6-5: this write touched the existing memory, so its mechanical
		// cases are curated now.
		if err := d.curateMechanical(ctx, tx, duplicateOf, now); err != nil {
			return SaveResult{}, err
		}
		// The answer describes the refusal only: the existing memory is never
		// revealed beyond its id, and no field of a memory that was not
		// created is reported.
		return SaveResult{
			ProjectID:      projectID,
			ProjectCreated: projectCreated,
			SecretMarkers:  markers,
			DuplicateOf:    duplicateOf,
		}, nil
	}

	// Entities are resolved before the version is built so it carries its
	// complete entity set and an entity that cannot be created leaves no
	// memory behind.
	entities, err := d.saveEntities(ctx, tx, req.Entities, projectID, now)
	if err != nil {
		return SaveResult{}, err
	}

	memoryID := d.IDs.NewID()
	versionID := d.IDs.NewID()
	validFrom := now
	if req.ValidFrom != nil {
		validFrom = req.ValidFrom.UTC()
	}
	var validUntil *time.Time
	if req.ValidUntil != nil {
		until := req.ValidUntil.UTC()
		validUntil = &until
	}
	version, err := domain.NewVersion(domain.VersionInput{
		ID:              versionID,
		Version:         1,
		Actor:           req.Actor,
		CreatedAt:       now,
		MemoryID:        memoryID,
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
		return SaveResult{}, err
	}
	completeness := domain.EvaluateCompletenessWithEvidence(version, len(evidence) > 0)

	// §5, §15, §16: a save through the trusted client carries the user's
	// confirmation of the version it creates. A complete decision is therefore
	// born confirmed (S2: a decision opens its approval case only when it is not
	// confirmed at save), and a global save carries its own confirm_global
	// (T08) instead of an approval case, even when the memory is cited. A cited
	// memory is never confirmed by its own save: it is a citation with proof
	// and stays pending until the user approves it through Mnemora's own path
	// (T45, T141). A preliminary decision cannot be confirmed until complete (§5).
	contentConfirmed := trustedConfirmsContent(trusted, provenance,
		version.MemoryType(), completeness.Status)
	scopeConfirmed := trusted && effectiveScope == domain.ScopeGlobal
	decisionConfirmation := decisionConfirmationState(version.MemoryType(), completeness.Status, "")
	if contentConfirmed && version.MemoryType() == domain.MemoryTypeDecision && completeness.Status == domain.StatusActive {
		decisionConfirmation = domain.DecisionConfirmed
	}
	record := port.MemoryRecord{
		ID:                   memoryID,
		Version:              1,
		ProjectID:            projectID,
		Scope:                effectiveScope,
		ScopeComponent:       version.ScopeComponent(),
		WorktreePath:         worktreePath,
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
	// §5, §3: a global memory has project_id null and keeps the source project
	// as origin_project_id, which is provenance and never a door to another
	// project.
	if effectiveScope == domain.ScopeGlobal {
		record.OriginProjectID = projectID
		record.ProjectID = ""
	}
	if err := tx.PutMemory(ctx, record); err != nil {
		return SaveResult{}, err
	}
	if err := tx.InsertVersion(ctx, version); err != nil {
		return SaveResult{}, err
	}
	// §3, §9: the code_state_files rows of the version are written in the same
	// transaction that inserted it.
	if err := d.insertCodeStateFiles(ctx, tx, version.ID(), codeState.Files); err != nil {
		return SaveResult{}, err
	}
	if scopeConfirmed || contentConfirmed {
		if err := d.confirmNewVersion(ctx, tx, memoryID, 1, version, effectiveScope, req.Actor, now); err != nil {
			return SaveResult{}, err
		}
	}
	for _, entity := range entities {
		if err := tx.LinkEntity(ctx, port.MemoryEntityLink{
			MemoryID:      memoryID,
			VersionNumber: 1,
			EntityID:      entity.ID(),
		}); err != nil {
			return SaveResult{}, err
		}
	}
	pendingCaseID, err := d.openDecisionCase(ctx, tx, memoryID, projectID, version.VersionNumber(),
		completeness.Status, decisionConfirmation, req.Actor, now)
	if err != nil {
		return SaveResult{}, err
	}
	// §5: the relationships of the save are stored in the same transaction,
	// after the memory and its version exist. A contradicts opens its
	// contradiction case; a relates_to is stored without a case. A failure
	// rolls the whole save back, the memory included.
	if len(req.Relationships) > 0 {
		saved, err := tx.CurrentMemory(ctx, memoryID)
		if err != nil {
			return SaveResult{}, err
		}
		for _, rel := range req.Relationships {
			target, err := tx.CurrentMemory(ctx, rel.ToMemoryID)
			if err != nil {
				return SaveResult{}, notFoundField(err, "relationships")
			}
			if _, _, err := d.createContradiction(ctx, tx, saved, target,
				domain.RelationType(rel.Type), rel.Reason, req.Actor, now, "relationships"); err != nil {
				return SaveResult{}, err
			}
		}
	}
	if _, err := d.insertEvidence(ctx, tx, evidence, memoryID, 1, req.Actor, now); err != nil {
		return SaveResult{}, err
	}
	// §5: the proposals this save implies are opened on the same transaction,
	// the exact version and the actor that wrote the memory.
	proposalCaseID, markers, err := d.openProposalCases(ctx, tx, memoryID, projectID, 1, proposed, req.Actor, now, markers)
	if err != nil {
		return SaveResult{}, err
	}
	if pendingCaseID.IsEmpty() {
		pendingCaseID = proposalCaseID
	}

	// §11.1: the topic matches and the similar candidates of the saved memory
	// are read after the write, inside the same transaction, and never carry
	// the saved memory itself.
	topicMatches, err := d.topicMatches(ctx, tx, projectID, version.TopicKey(), now, memoryID)
	if err != nil {
		return SaveResult{}, err
	}
	candidates, err := d.similarCandidates(ctx, tx, projectID, effectiveScope, version.Content(), now, memoryID)
	if err != nil {
		return SaveResult{}, err
	}

	// §13: the mechanical curation of the memory the write leaves in force runs
	// at the end of the same transaction (T12c, T70b).
	if err := d.curateMechanical(ctx, tx, memoryID, now); err != nil {
		return SaveResult{}, err
	}

	provenanceLevel, authority := decisionResponse(version, contentConfirmed)
	return SaveResult{
		MemoryID:               memoryID,
		Version:                1,
		Status:                 completeness.Status,
		ProvenanceLevel:        provenanceLevel,
		Authority:              authority,
		EpistemicStatus:        version.EpistemicStatus(),
		EpistemicStatusLowered: lowered,
		DecisionConfirmation:   record.DecisionConfirmation,
		MissingFields:          completeness.MissingFields,
		EmptyFields:            completeness.EmptyFields,
		SecretMarkers:          markers,
		ProjectID:              projectID,
		ProjectCreated:         projectCreated,
		Candidates:             candidates,
		TopicMatches:           topicMatches,
		PendingCaseID:          pendingCaseID,
	}, nil
}

// findExactDuplicate asks the store for a currently valid memory that is an
// exact duplicate of the given version fields (§11). It never crosses to
// another project: the query of a project sees that project's memories and
// the global ones. It returns an empty id when there is none. exclude, when
// set, keeps the memory being updated out of the answer: its current version
// is still valid until the write lands.
func (d Dependencies) findExactDuplicate(
	ctx context.Context,
	tx port.MemoryTx,
	projectID domain.ID,
	scope domain.Scope,
	content string,
	memoryType domain.MemoryType,
	scopeComponent string,
	at time.Time,
	exclude domain.ID,
) (domain.ID, error) {
	query := port.DuplicateQuery{
		Content:         content,
		MemoryType:      memoryType,
		Scope:           scope,
		ScopeComponent:  scopeComponent,
		At:              at,
		ExcludeMemoryID: exclude,
	}
	if scope == domain.ScopeProject {
		query.ProjectID = projectID
	}
	id, ok, err := tx.ExactDuplicate(ctx, query)
	if err != nil || !ok {
		return "", err
	}
	return id, nil
}

// topicMatches returns the currently valid memories that share the normalised
// topic key of the query: the same project plus the global ones, never another
// project and never the memory itself (§11.1). An empty key matches nothing
// and runs no query.
func (d Dependencies) topicMatches(
	ctx context.Context,
	tx port.MemoryTx,
	projectID domain.ID,
	topicKey string,
	at time.Time,
	self domain.ID,
) ([]SearchResultEntry, error) {
	if strings.TrimSpace(topicKey) == "" {
		return nil, nil
	}
	entries, err := tx.TopicMatches(ctx, port.TopicQuery{ProjectID: projectID, TopicKey: topicKey, At: at})
	if err != nil {
		return nil, err
	}
	return briefEntries(entries, self), nil
}

// similarCandidates returns the currently valid memories similar to content by
// the text lookup: the same project plus the global ones, never another
// project and never the memory itself (§11, S6). It only reads: a similar
// memory is never merged.
func (d Dependencies) similarCandidates(
	ctx context.Context,
	tx port.MemoryTx,
	projectID domain.ID,
	scope domain.Scope,
	content string,
	at time.Time,
	self domain.ID,
) ([]SearchResultEntry, error) {
	query := port.TextQuery{Text: content, ScopeFilter: port.ScopeFilterBoth, At: at}
	if scope == domain.ScopeGlobal {
		query.ScopeFilter = port.ScopeFilterGlobal
	} else {
		query.ProjectID = projectID
	}
	entries, err := tx.SimilarCandidates(ctx, query)
	if err != nil {
		return nil, err
	}
	return briefEntries(entries, self), nil
}

// briefEntries turns stored brief entries into the brief index of §12,
// dropping the memory a write is about.
func briefEntries(entries []port.BriefEntry, exclude domain.ID) []SearchResultEntry {
	out := make([]SearchResultEntry, 0, len(entries))
	for _, entry := range entries {
		if !exclude.IsEmpty() && entry.MemoryID == exclude {
			continue
		}
		out = append(out, searchResultEntry(entry))
	}
	return out
}

// resolveSaveProject decides the project of the save inside the transaction
// (D12): with a path it resolves like status does, and only a linked folder
// resolves; a possible match returns a typed error carrying the candidates and
// the match token so a person decides, and writes nothing.
func (d Dependencies) resolveSaveProject(
	ctx context.Context,
	tx port.MemoryTx,
	req SaveRequest,
	resolved ResolvedPath,
	resolvedReady bool,
	pathGone error,
	now time.Time,
) (domain.ID, bool, []secretfilter.Marker, error) {
	hasProject := !req.ProjectID.IsEmpty()
	hasPath := resolvedReady || pathGone != nil

	if req.Scope == domain.ScopeGlobal && !hasPath {
		// §8.1, §5: a global memory has no project; its origin project is kept
		// only as provenance (T08). A path is still resolved below when given.
		if hasProject {
			if _, err := tx.ProjectByID(ctx, req.ProjectID); err != nil {
				return "", false, nil, err
			}
		}
		return req.ProjectID, false, nil, nil
	}

	if !hasProject && !hasPath {
		// §15 names project_id as required for a project memory: absent both
		// project and folder is a missing project, not a missing path.
		return "", false, nil, domain.NewError(domain.CodeInvalidInput, "project_id", nil)
	}

	if pathGone != nil {
		// The folder is gone but may be a known location; only the stored
		// rows can answer, and nothing is created for a path nobody knows.
		linked, result, err := d.knownLocation(ctx, tx, req.Path)
		if err != nil {
			return "", false, nil, err
		}
		if !linked {
			return "", false, nil, pathGone
		}
		if hasProject && result.ProjectID != req.ProjectID {
			return "", false, nil, domain.NewError(domain.CodeInvalidInput, "path", nil)
		}
		return result.ProjectID, false, nil, nil
	}

	if !hasPath {
		if _, err := tx.ProjectByID(ctx, req.ProjectID); err != nil {
			return "", false, nil, err
		}
		return req.ProjectID, false, nil, nil
	}

	state, candidates, err := d.classify(ctx, tx, resolved)
	if err != nil {
		return "", false, nil, err
	}

	switch state {
	case ProjectStateLinked:
		location := candidates[0].Location
		if hasProject && location.ProjectID != req.ProjectID {
			// Both given and in disagreement: invalid input, nothing written.
			return "", false, nil, domain.NewError(domain.CodeInvalidInput, "path", nil)
		}
		// A known folder whose stored remote hint is empty and now has one
		// gains a location row with the new hint in the same transaction,
		// without asking (decision D12).
		markers, err := d.maybeAppendRemoteHint(ctx, tx, location, resolved, now)
		if err != nil {
			return "", false, nil, err
		}
		return location.ProjectID, false, markers, nil

	case ProjectStateNew:
		if hasProject {
			// A stated project and a folder nobody linked are in disagreement:
			// the person links a folder explicitly through status.
			return "", false, nil, domain.NewError(domain.CodeInvalidInput, "path", nil)
		}
		project, _, err := createProjectForResolved(ctx, tx, resolved, now, d.IDs)
		if err != nil {
			return "", false, nil, err
		}
		return project.ID, true, nil, nil

	default: // ProjectStatePossibleMatch
		token, tokenErr := d.matchToken(resolved, state, candidates)
		if tokenErr != nil {
			return "", false, nil, tokenErr
		}
		return "", false, nil, domain.NewError(domain.CodeInvalidInput, "path", map[string]any{
			"state":       ProjectStatePossibleMatch,
			"candidates":  candidates,
			"match_token": token,
		})
	}
}

// maybeAppendRemoteHint adds a location row when the latest row of the folder
// had no remote hint and the repository now has one. The old row is never
// rewritten (D9).
func (d Dependencies) maybeAppendRemoteHint(
	ctx context.Context,
	tx port.MemoryTx,
	stored port.ProjectLocationRecord,
	resolved ResolvedPath,
	now time.Time,
) ([]secretfilter.Marker, error) {
	if stored.Kind != port.ProjectKindGit || resolved.CommonDir == "" {
		return nil, nil
	}
	if stored.RemoteHint != "" || resolved.RemoteHint == "" {
		return nil, nil
	}
	_, err := tx.AddProjectLocation(ctx, port.ProjectLocationRecord{
		ID:           d.IDs.NewID(),
		Version:      1,
		ProjectID:    stored.ProjectID,
		Kind:         resolved.Kind(),
		Path:         resolved.Path,
		GitCommonDir: resolved.CommonDir,
		RemoteHint:   resolved.RemoteHint,
		CreatedAt:    now,
	})
	if err != nil {
		return nil, err
	}
	return nil, nil
}

// saveEntities finds or creates the entities of the request, counting repeated
// names once and reusing an existing entity by its uniqueness key (D7).
func (d Dependencies) saveEntities(
	ctx context.Context,
	tx port.MemoryTx,
	inputs []EntityInput,
	projectID domain.ID,
	now time.Time,
) ([]domain.Entity, error) {
	if len(inputs) == 0 {
		return nil, nil
	}
	seen := map[port.EntityKey]bool{}
	out := make([]domain.Entity, 0, len(inputs))
	for _, input := range inputs {
		candidate, err := domain.NewEntity(input.Name, input.Kind, domain.ScopeProject, projectID, now)
		if err != nil {
			return nil, err
		}
		key := port.EntityKey{
			ProjectID:      projectID,
			Scope:          candidate.Scope(),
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
