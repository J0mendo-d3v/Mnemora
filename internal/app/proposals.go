package app

import (
	"context"
	"encoding/json"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/app/secretfilter"
	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// proposalChange is one approval case an agent write proposes instead of
// applying it (§5, T51, T52, T07): the cause, the fields it would change and
// the proposed change text, which passes the secret filter before storage.
type proposalChange struct {
	Cause  domain.CaseCause
	Fields []string
	Change string
}

// isProposalCause reports whether cause is an approval proposal cause of §5.
func isProposalCause(cause domain.CaseCause) bool {
	switch cause {
	case domain.CaseCauseConfirmedDecisionChange, domain.CaseCauseGlobalScope, domain.CaseCauseVoluntaryProposal:
		return true
	}
	return false
}

// mergeProposalChanges filters every proposed change text through the secret
// filter (§7) and merges the markers into the write's markers.
func (d Dependencies) filterProposalChanges(changes []proposalChange, markers []secretfilter.Marker) ([]proposalChange, []secretfilter.Marker) {
	out := make([]proposalChange, 0, len(changes))
	for _, change := range changes {
		filtered := change
		if strings.TrimSpace(change.Change) != "" {
			result := d.filter(map[string]string{"proposed_change": change.Change})
			filtered.Change = result.Values["proposed_change"]
			markers = mergeMarkers(markers, result.Markers)
		}
		filtered.Fields = normalizeProposalFields(change.Fields)
		out = append(out, filtered)
	}
	return out, markers
}

// openProposalCases opens one approval case per proposed change on the exact
// current version, writing nothing else. A second proposal of the same cause on
// the same memory writes nothing and returns proposal_exists with the open case
// id (§5, T109). It returns the first opened case id, or an empty id when
// changes is empty.
func (d Dependencies) openProposalCases(
	ctx context.Context,
	tx port.MemoryTx,
	memoryID domain.ID,
	projectID domain.ID,
	version int,
	changes []proposalChange,
	actor domain.Actor,
	now time.Time,
	markers []secretfilter.Marker,
) (domain.ID, []secretfilter.Marker, error) {
	if len(changes) == 0 {
		return "", markers, nil
	}
	changes, markers = d.filterProposalChanges(changes, markers)
	// A second proposal of the same cause on the same memory writes nothing
	// and names the open case (T109).
	for _, change := range changes {
		existing, err := tx.FindOpenCaseByCause(ctx, projectID, change.Cause, memoryID)
		switch {
		case err == nil:
			return "", markers, domain.NewError(domain.CodeProposalExists, "proposal",
				map[string]any{"open_case_id": existing.ID})
		case domain.IsCode(err, domain.CodeNotFound):
		default:
			return "", markers, err
		}
	}
	var first domain.ID
	for _, change := range changes {
		caseID := d.IDs.NewID()
		record := port.CaseRecord{
			ID:                  caseID,
			Version:             1,
			Actor:               actor,
			CreatedAt:           now,
			Kind:                domain.CaseKindApproval,
			CauseCode:           change.Cause,
			ProjectID:           projectID,
			MemoryID:            memoryID,
			ProposedChange:      change.Change,
			ProposedFields:      change.Fields,
			ProposedForMemoryID: memoryID,
			ProposedForVersion:  version,
			Status:              domain.CaseStatusOpen,
		}
		if err := tx.InsertCase(ctx, record); err != nil {
			return "", markers, err
		}
		if first.IsEmpty() {
			first = caseID
		}
	}
	return first, markers, nil
}

// isConfirmedDecision reports whether the memory is a decision whose current
// version the user confirmed in Mnemora's own confirmation (§5).
func isConfirmedDecision(ctx context.Context, tx port.MemoryTx, current domain.MemoryVersion) (bool, error) {
	if current.MemoryType() != domain.MemoryTypeDecision {
		return false, nil
	}
	return tx.VersionConfirmed(ctx, current.MemoryID(), current.VersionNumber())
}

// protectedDecisionChange lists every versioned field of a confirmed decision
// an agent update would change (§5): content, source, retrieval_cue, relevance,
// confidence, entities, memory_type, valid_from, valid_until, epistemic_status,
// topic_key and scope_component. The proposed change is a JSON object mapping
// each proposed field name to its exact proposed value, so a content carrying
// newlines or a forged "field=value" line can never be read as another field
// (item 3). It is applied only for the fields in fields.
func protectedDecisionChange(
	current domain.MemoryVersion,
	currentEntities []domain.Entity,
	next nextVersionFields,
	nextEntities []domain.Entity,
	nextEntitiesGiven bool,
	currentCodeState, nextCodeState []CodeStateFile,
) proposalChange {
	values := map[string]any{}
	add := func(name string, value any) {
		values[name] = value
	}
	if next.content != current.Content() {
		add("content", next.content)
	}
	if next.source != current.Source() {
		add("source", next.source)
	}
	if next.retrievalCue != current.RetrievalCue() {
		add("retrieval_cue", next.retrievalCue)
	}
	if next.relevance != current.Relevance() {
		add("relevance", next.relevance)
	}
	if !sameOptionalConfidence(next.confidence, current.Confidence()) {
		if next.confidence == nil {
			add("confidence", nil)
		} else {
			add("confidence", string(*next.confidence))
		}
	}
	if nextEntitiesGiven && !sameEntityInputSet(currentEntities, nextEntities) {
		inputs := make([]proposedEntity, 0, len(nextEntities))
		for _, entity := range nextEntities {
			inputs = append(inputs, proposedEntity{Name: entity.Name(), Kind: entity.Kind()})
		}
		add("entities", inputs)
	}
	if next.memoryType != current.MemoryType() {
		add("memory_type", string(next.memoryType))
	}
	if !next.validFrom.Equal(current.ValidFrom()) {
		add("valid_from", next.validFrom.UTC().Format(time.RFC3339Nano))
	}
	if !sameOptionalTime(next.validUntil, current.ValidUntil()) {
		if next.validUntil == nil {
			add("valid_until", nil)
		} else {
			add("valid_until", next.validUntil.UTC().Format(time.RFC3339Nano))
		}
	}
	if next.epistemicStatus != current.EpistemicStatus() {
		add("epistemic_status", string(next.epistemicStatus))
	}
	if domain.NormalizeTopicKey(next.topicKey) != current.TopicKey() {
		add("topic_key", domain.NormalizeTopicKey(next.topicKey))
	}
	if next.scopeComponent != current.ScopeComponent() {
		add("scope_component", next.scopeComponent)
	}
	// §9: code_state carries the file paths of the new version; the proposal
	// stores the paths the agent named, never a fingerprint.
	if !sameCodeStateFiles(currentCodeState, nextCodeState) {
		paths := make([]string, 0, len(nextCodeState))
		for _, file := range nextCodeState {
			paths = append(paths, file.FilePath)
		}
		add("code_state", paths)
	}
	if len(values) == 0 {
		return proposalChange{}
	}
	fields := make([]string, 0, len(values))
	for name := range values {
		fields = append(fields, name)
	}
	fields = normalizeProposalFields(fields)
	payload, err := json.Marshal(values)
	if err != nil {
		return proposalChange{}
	}
	return proposalChange{
		Cause:  domain.CaseCauseConfirmedDecisionChange,
		Fields: fields,
		Change: string(payload),
	}
}

// proposedEntity is one entity of an entities proposal, encoded by name and
// kind: the complete proposed entity set of the new version.
type proposedEntity struct {
	Name string `json:"name"`
	Kind string `json:"kind"`
}

// sameEntityInputSet reports whether the entity set of the new version equals
// the entity set of the current version, by name and kind.
func sameEntityInputSet(current []domain.Entity, next []domain.Entity) bool {
	if len(current) != len(next) {
		return false
	}
	seen := map[string]int{}
	for _, entity := range current {
		seen[entity.Name()+"\x00"+entity.Kind()]++
	}
	for _, entity := range next {
		key := entity.Name() + "\x00" + entity.Kind()
		if seen[key] == 0 {
			return false
		}
		seen[key]--
	}
	return true
}

// updateProposalChanges builds the approval proposals an agent update implies
// instead of applying them: a change of scope to global (T52) and a protected
// change on a confirmed decision (T51, T127). Only an agent proposes: a person
// modifies a confirmed decision directly (S2 actor matrix), so the
// trusted-client path keeps its ordinary update path. Anything else keeps its
// ordinary update path too.
func (d Dependencies) updateProposalChanges(
	ctx context.Context,
	tx port.MemoryTx,
	req UpdateRequest,
	record port.MemoryRecord,
	current domain.MemoryVersion,
	next nextVersionFields,
	nextEntities []domain.Entity,
	currentCodeState, nextCodeState []CodeStateFile,
) ([]proposalChange, error) {
	if req.Actor.Kind != domain.ActorAgent {
		return nil, nil
	}
	var changes []proposalChange
	if req.Scope != nil && *req.Scope == domain.ScopeGlobal && record.Scope != domain.ScopeGlobal {
		changes = append(changes, proposalChange{
			Cause:  domain.CaseCauseGlobalScope,
			Fields: []string{"scope"},
			Change: "scope=global",
		})
	}
	confirmed, err := isConfirmedDecision(ctx, tx, current)
	if err != nil {
		return nil, err
	}
	if confirmed {
		currentEntities, err := tx.EntitiesOfVersion(ctx, record.ID, record.CurrentVersion)
		if err != nil {
			return nil, err
		}
		if change := protectedDecisionChange(current, currentEntities, next, nextEntities, req.Entities != nil,
			currentCodeState, nextCodeState); len(change.Fields) > 0 {
			changes = append(changes, change)
		}
	}
	if len(changes) > 0 {
		if unapplied := unappliedOrdinaryFields(req, current, next, changes); len(unapplied) > 0 {
			// A mixed request applies nothing: the case records that these
			// ordinary edits were not applied (R3-001). The plain-text
			// global_scope proposal carries a not_applied= note; the JSON
			// confirmed-decision proposal adds a top-level "not_applied" array,
			// which is not a field name and is ignored when applying.
			for i := range changes {
				switch changes[i].Cause {
				case domain.CaseCauseGlobalScope:
					note := "not_applied=" + strings.Join(unapplied, ",")
					if strings.TrimSpace(changes[i].Change) == "" {
						changes[i].Change = note
					} else {
						changes[i].Change += "\n" + note
					}
				case domain.CaseCauseConfirmedDecisionChange:
					var payload map[string]json.RawMessage
					if err := json.Unmarshal([]byte(changes[i].Change), &payload); err == nil {
						note, _ := json.Marshal(unapplied)
						payload["not_applied"] = note
						if encoded, err := json.Marshal(payload); err == nil {
							changes[i].Change = string(encoded)
						}
					}
				}
			}
		}
	}
	return changes, nil
}

// unappliedOrdinaryFields lists, in the order of §5, the fields the request
// would change that no proposal covers, plus entities and evidence when the
// request carries them.
func unappliedOrdinaryFields(
	req UpdateRequest,
	current domain.MemoryVersion,
	next nextVersionFields,
	changes []proposalChange,
) []string {
	proposed := map[string]bool{}
	for _, change := range changes {
		for _, field := range change.Fields {
			proposed[field] = true
		}
	}
	var out []string
	add := func(name string, changed bool) {
		if changed && !proposed[name] {
			out = append(out, name)
		}
	}
	add("content", next.content != current.Content())
	add("source", next.source != current.Source())
	add("memory_type", next.memoryType != current.MemoryType())
	add("retrieval_cue", next.retrievalCue != current.RetrievalCue())
	add("relevance", next.relevance != current.Relevance())
	add("epistemic_status", next.epistemicStatus != current.EpistemicStatus())
	add("confidence", !sameOptionalConfidence(next.confidence, current.Confidence()))
	add("valid_from", !next.validFrom.Equal(current.ValidFrom()))
	add("valid_until", !sameOptionalTime(next.validUntil, current.ValidUntil()))
	add("topic_key", domain.NormalizeTopicKey(next.topicKey) != current.TopicKey())
	add("scope_component", next.scopeComponent != current.ScopeComponent())
	add("entities", req.Entities != nil)
	add("evidence", len(req.Evidence) > 0)
	return out
}

// codeStateProposalPaths reads the proposed code_state file paths of a case: an
// array of plain relative paths, never a fingerprint (T197, §9).
func codeStateProposalPaths(raw json.RawMessage) ([]CodeStateInput, error) {
	var paths []string
	if err := json.Unmarshal(raw, &paths); err != nil {
		return nil, domain.NewError(domain.CodeInvalidInput, "code_state", nil)
	}
	inputs := make([]CodeStateInput, 0, len(paths))
	for _, path := range paths {
		inputs = append(inputs, CodeStateInput{FilePath: path})
	}
	return inputs, nil
}

var proposalFieldOrder = []string{
	"scope", "memory_type", "valid_from", "valid_until", "epistemic_status", "topic_key", "scope_component", "code_state",
}

// normalizeProposalFields drops repetitions and orders the proposed field
// names by the specification order, keeping unknown ones after them in
// alphabetical order, so a case listing is deterministic.
func normalizeProposalFields(fields []string) []string {
	seen := map[string]bool{}
	unique := make([]string, 0, len(fields))
	for _, field := range fields {
		if field == "" || seen[field] {
			continue
		}
		seen[field] = true
		unique = append(unique, field)
	}
	rank := map[string]int{}
	for i, name := range proposalFieldOrder {
		rank[name] = i
	}
	sort.SliceStable(unique, func(i, j int) bool {
		ri, oki := rank[unique[i]]
		rj, okj := rank[unique[j]]
		switch {
		case oki && okj:
			return ri < rj
		case oki:
			return true
		case okj:
			return false
		}
		return unique[i] < unique[j]
	})
	return unique
}

// resolveConfirmedDecisionChange closes an approval case of cause
// confirmed_decision_change (T51, T127, T109). Approving inserts nothing: no
// version, no confirmation row and no memory change; the case only closes and
// records who resolved it and why. The user re-applies the change through
// update, which keeps the decision policy in one place (the change is not
// replayed from the case load). Rejecting changes nothing either.
func (d Dependencies) resolveConfirmedDecisionChange(
	ctx context.Context,
	tx port.MemoryTx,
	record port.CaseRecord,
	req ResolveRequest,
	memory port.MemoryRecord,
	version domain.MemoryVersion,
	now time.Time,
	result ResolveResult,
	codeState codeStateWrite,
) (ResolveResult, error) {
	if req.Resolution == domain.CaseResolutionApproved {
		if req.ExpectedVersion < 1 {
			return ResolveResult{}, domain.NewError(domain.CodeInvalidInput, "expected_version", nil)
		}
		if req.ExpectedVersion != record.ProposedForVersion || req.ExpectedVersion != memory.CurrentVersion {
			return ResolveResult{}, domain.NewError(domain.CodeVersionConflict, "expected_version",
				map[string]any{"current_version": memory.CurrentVersion})
		}
		// §4, §5: approving a change on a memory that is superseded or no
		// longer in force is version_conflict, writes nothing and leaves the
		// case open.
		if !memoryInForce(memory, now) {
			return ResolveResult{}, domain.NewError(domain.CodeVersionConflict, "memory_id",
				map[string]any{"current_version": memory.CurrentVersion})
		}
		// §5: approving applies the proposal through the SAME code path a
		// person's trusted update uses (applyUpdate with trusted=true and
		// provenance selected), inside this transaction and with the resolving
		// person as actor, so both paths can never diverge (E4T1c rework).
		updateReq, err := d.proposedChangeUpdateRequest(record, memory, req.Actor)
		if err != nil {
			return ResolveResult{}, err
		}
		applied, err := d.applyUpdate(ctx, tx, updateReq, updateReq.IdempotencyKey, true, nil, nil, nil, nil, codeState)
		if err != nil {
			return ResolveResult{}, err
		}
		// The proposal case is closed once by the caller of this function; the
		// absorption of the update path only touches other causes, and the
		// version just applied was confirmed on the new version.
		result.Version = applied.Version
		result.DecisionConfirmation = applied.DecisionConfirmation
		result.ProvenanceLevel = applied.ProvenanceLevel
		result.Authority = applied.Authority
		result.ResolvedAt = now
		return result, nil
	}
	if req.ExpectedVersion != 0 &&
		(req.ExpectedVersion != record.ProposedForVersion || req.ExpectedVersion != memory.CurrentVersion) {
		return ResolveResult{}, domain.NewError(domain.CodeVersionConflict, "expected_version",
			map[string]any{"current_version": memory.CurrentVersion})
	}

	confirmed, err := tx.VersionConfirmed(ctx, memory.ID, version.VersionNumber())
	if err != nil {
		return ResolveResult{}, err
	}
	provenance, authority := decisionResponse(version, confirmed)
	result.Version = version.VersionNumber()
	result.DecisionConfirmation = memory.DecisionConfirmation
	result.ProvenanceLevel = provenance
	result.Authority = authority
	result.ResolvedAt = now
	return result, nil
}

// confirmedDecisionChangeFields are the versioned fields an
// approval/confirmed_decision_change case may propose (§5, §12). "replacement"
// and "scope" are never proposed here: another branch detects replacement
// proposals by the literal proposed field name "replacement".
var confirmedDecisionChangeFields = map[string]bool{
	"content": true, "source": true, "retrieval_cue": true, "relevance": true,
	"confidence": true, "entities": true, "memory_type": true,
	"valid_from": true, "valid_until": true, "epistemic_status": true,
	"topic_key": true, "scope_component": true, "code_state": true,
}

// decodeProposedChange decodes the JSON object of a confirmed decision change
// proposal into its field values. A case carrying the old field=value text, or
// any value that does not decode as the JSON object, is refused with
// invalid_input on proposed_change and nothing is applied (E4T1c item 3).
func decodeProposedChange(change string) (map[string]json.RawMessage, error) {
	trimmed := strings.TrimSpace(change)
	if trimmed == "" || !strings.HasPrefix(trimmed, "{") {
		return nil, domain.NewError(domain.CodeInvalidInput, "proposed_change", nil)
	}
	var decoded map[string]json.RawMessage
	if err := json.Unmarshal([]byte(trimmed), &decoded); err != nil || decoded == nil {
		return nil, domain.NewError(domain.CodeInvalidInput, "proposed_change", nil)
	}
	return decoded, nil
}

// proposedChangeUpdateRequest converts the decoded proposal into an
// UpdateRequest holding ONLY the proposed fields, to be applied through
// update's own path. The strict decode and the field allow-list stay here: an
// old-format case or an unknown field is refused before any write.
func (d Dependencies) proposedChangeUpdateRequest(
	record port.CaseRecord,
	memory port.MemoryRecord,
	actor domain.Actor,
) (UpdateRequest, error) {
	decoded, err := decodeProposedChange(record.ProposedChange)
	if err != nil {
		return UpdateRequest{}, err
	}
	if len(record.ProposedFields) == 0 {
		return UpdateRequest{}, domain.NewError(domain.CodeInvalidInput, "proposed_fields", nil)
	}
	allowed := map[string]bool{}
	for _, field := range record.ProposedFields {
		if !confirmedDecisionChangeFields[field] || allowed[field] {
			return UpdateRequest{}, domain.NewError(domain.CodeInvalidInput, "proposed_fields", nil)
		}
		allowed[field] = true
	}
	req := UpdateRequest{
		Actor:           actor,
		IdempotencyKey:  "resolve-change:" + string(record.ID),
		MemoryID:        memory.ID,
		ExpectedVersion: record.ProposedForVersion,
	}
	// Iterate in ProposedFields order so any refusal names a deterministic field.
	for _, field := range record.ProposedFields {
		raw, ok := decoded[field]
		if !ok {
			return UpdateRequest{}, domain.NewError(domain.CodeInvalidInput, "proposed_change", nil)
		}
		switch field {
		case "content":
			var value string
			if err := json.Unmarshal(raw, &value); err != nil || strings.TrimSpace(value) == "" {
				return UpdateRequest{}, domain.NewError(domain.CodeInvalidInput, "content", nil)
			}
			req.Content = &value
		case "source":
			var value string
			if err := json.Unmarshal(raw, &value); err != nil || strings.TrimSpace(value) == "" {
				return UpdateRequest{}, domain.NewError(domain.CodeInvalidInput, "source", nil)
			}
			req.Source = &value
		case "retrieval_cue":
			var value string
			if err := json.Unmarshal(raw, &value); err != nil {
				return UpdateRequest{}, domain.NewError(domain.CodeInvalidInput, "retrieval_cue", nil)
			}
			req.RetrievalCue = &value
		case "relevance":
			var value string
			if err := json.Unmarshal(raw, &value); err != nil {
				return UpdateRequest{}, domain.NewError(domain.CodeInvalidInput, "relevance", nil)
			}
			req.Relevance = &value
		case "confidence":
			var value *string
			if err := json.Unmarshal(raw, &value); err != nil {
				return UpdateRequest{}, domain.NewError(domain.CodeInvalidInput, "confidence", nil)
			}
			// update clears confidence with a pointer to the empty value; an
			// absent pointer would keep the current value.
			c := domain.Confidence("")
			if value != nil {
				c = domain.Confidence(*value)
			}
			req.Confidence = &c
		case "memory_type":
			var value string
			if err := json.Unmarshal(raw, &value); err != nil {
				return UpdateRequest{}, domain.NewError(domain.CodeInvalidInput, "memory_type", nil)
			}
			mt := domain.MemoryType(strings.TrimSpace(value))
			req.MemoryType = &mt
		case "epistemic_status":
			var value string
			if err := json.Unmarshal(raw, &value); err != nil {
				return UpdateRequest{}, domain.NewError(domain.CodeInvalidInput, "epistemic_status", nil)
			}
			es := domain.EpistemicStatus(strings.TrimSpace(value))
			req.EpistemicStatus = &es
		case "topic_key":
			var value string
			if err := json.Unmarshal(raw, &value); err != nil {
				return UpdateRequest{}, domain.NewError(domain.CodeInvalidInput, "topic_key", nil)
			}
			req.TopicKey = &value
		case "scope_component":
			var value string
			if err := json.Unmarshal(raw, &value); err != nil {
				return UpdateRequest{}, domain.NewError(domain.CodeInvalidInput, "scope_component", nil)
			}
			req.ScopeComponent = &value
		case "valid_from":
			var value string
			if err := json.Unmarshal(raw, &value); err != nil {
				return UpdateRequest{}, domain.NewError(domain.CodeInvalidInput, "valid_from", nil)
			}
			parsed, err := time.Parse(time.RFC3339Nano, value)
			if err != nil {
				return UpdateRequest{}, domain.NewError(domain.CodeInvalidInput, "valid_from", nil)
			}
			utc := parsed.UTC()
			req.ValidFrom = &utc
		case "valid_until":
			var value *string
			if err := json.Unmarshal(raw, &value); err != nil {
				return UpdateRequest{}, domain.NewError(domain.CodeInvalidInput, "valid_until", nil)
			}
			if value == nil {
				req.ValidUntil = OptionalTime{Present: true}
			} else {
				parsed, err := time.Parse(time.RFC3339Nano, *value)
				if err != nil {
					return UpdateRequest{}, domain.NewError(domain.CodeInvalidInput, "valid_until", nil)
				}
				until := parsed.UTC()
				req.ValidUntil = OptionalTime{Present: true, At: &until}
			}
		case "entities":
			var inputs []proposedEntity
			if err := json.Unmarshal(raw, &inputs); err != nil {
				return UpdateRequest{}, domain.NewError(domain.CodeInvalidInput, "entities", nil)
			}
			entities := make([]EntityInput, 0, len(inputs))
			for _, input := range inputs {
				entities = append(entities, EntityInput{Name: input.Name, Kind: input.Kind})
			}
			req.Entities = &entities
		case "code_state":
			inputs, err := codeStateProposalPaths(raw)
			if err != nil {
				return UpdateRequest{}, err
			}
			req.CodeState = inputs
		}
	}
	return req, nil
}

// pendingProposalCaseEnrich fills the data pending shows for a proposal before
// the user decides on it: for global_scope the exact global duplicate that
// already exists (T101), computed over a read-only snapshot.
func (d Dependencies) pendingProposalCaseEnrich(
	ctx context.Context,
	tx port.MemoryTx,
	entries []PendingCase,
	now time.Time,
) ([]PendingCase, error) {
	out := make([]PendingCase, 0, len(entries))
	for _, entry := range entries {
		if entry.CauseCode == domain.CaseCauseGlobalScope && !entry.MemoryID.IsEmpty() {
			duplicate, err := d.globalScopeDuplicate(ctx, tx, entry.MemoryID, now)
			if err != nil {
				return nil, err
			}
			entry.DuplicateOf = duplicate
		}
		out = append(out, entry)
	}
	return out, nil
}

// proposeUpdate answers an agent update that would change a protected field of
// a confirmed decision or move the memory to global (T51, T52, T127): it opens
// the approval cases inside the transaction, leaves the memory, its versions
// and its evidence untouched and answers the unchanged current version with
// the opened case id.
func (d Dependencies) proposeUpdate(
	ctx context.Context,
	tx port.MemoryTx,
	req UpdateRequest,
	record port.MemoryRecord,
	current domain.MemoryVersion,
	proposals []proposalChange,
	markers []secretfilter.Marker,
	now time.Time,
) (UpdateResult, error) {
	caseID, markers, err := d.openProposalCases(ctx, tx, req.MemoryID, record.ProjectID, current.VersionNumber(),
		proposals, req.Actor, now, markers)
	if err != nil {
		return UpdateResult{}, err
	}
	confirmed, err := tx.VersionConfirmed(ctx, req.MemoryID, current.VersionNumber())
	if err != nil {
		return UpdateResult{}, err
	}
	provenanceLevel, authority := decisionResponse(current, confirmed)
	records, err := tx.ListEvidence(ctx, req.MemoryID, evidenceVisibilityProject(record))
	if err != nil {
		return UpdateResult{}, err
	}
	completeness := domain.EvaluateCompletenessWithEvidence(current, hasEvidenceAtVersion(records, current.VersionNumber()))
	return UpdateResult{
		MemoryID:             req.MemoryID,
		Version:              current.VersionNumber(),
		UnchangedVersion:     true,
		Status:               record.Status,
		ProvenanceLevel:      provenanceLevel,
		Authority:            authority,
		EpistemicStatus:      current.EpistemicStatus(),
		DecisionConfirmation: record.DecisionConfirmation,
		MissingFields:        completeness.MissingFields,
		EmptyFields:          completeness.EmptyFields,
		SecretMarkers:        markers,
		PendingCaseID:        caseID,
		EvidenceNotApplied:   len(req.Evidence) > 0,
	}, nil
}

// resolveUnconfirmedDecision applies the approval or rejection of an
// unconfirmed decision case on its exact version (§5): approving confirms the
// version with an approve_decision confirmation and never rewrites the version;
// rejecting declines it and opens nothing for that version.
func (d Dependencies) resolveUnconfirmedDecision(
	ctx context.Context,
	tx port.MemoryTx,
	record port.CaseRecord,
	req ResolveRequest,
	memory port.MemoryRecord,
	version domain.MemoryVersion,
	now time.Time,
	result ResolveResult,
) (ResolveResult, error) {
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
	return result, nil
}

// resolveGlobalScope applies the approval or rejection of a global_scope case
// (§5, T100, T101, T126). Approving moves the same memory to global scope
// through promoteGlobalScope and reports an existing global duplicate;
// rejecting changes nothing.
func (d Dependencies) resolveGlobalScope(
	ctx context.Context,
	tx port.MemoryTx,
	record port.CaseRecord,
	req ResolveRequest,
	memory port.MemoryRecord,
	version domain.MemoryVersion,
	now time.Time,
	result ResolveResult,
) (ResolveResult, error) {
	switch req.Resolution {
	case domain.CaseResolutionApproved:
		if req.ExpectedVersion < 1 {
			return ResolveResult{}, domain.NewError(domain.CodeInvalidInput, "expected_version", nil)
		}
		if req.ExpectedVersion != record.ProposedForVersion || req.ExpectedVersion != memory.CurrentVersion {
			return ResolveResult{}, domain.NewError(domain.CodeVersionConflict, "expected_version",
				map[string]any{"current_version": memory.CurrentVersion})
		}
		duplicateOf, err := d.promoteGlobalScope(ctx, tx, record, memory, version, req.Actor, now)
		if err != nil {
			return ResolveResult{}, err
		}
		result.Version = version.VersionNumber()
		result.DecisionConfirmation = memory.DecisionConfirmation
		confirmed, err := tx.VersionConfirmed(ctx, memory.ID, version.VersionNumber())
		if err != nil {
			return ResolveResult{}, err
		}
		result.ProvenanceLevel = version.EffectiveProvenance(confirmed)
		result.Authority = version.Authority(confirmed)
		result.DuplicateOf = duplicateOf
	case domain.CaseResolutionRejected:
		if req.ExpectedVersion != 0 &&
			(req.ExpectedVersion != record.ProposedForVersion || req.ExpectedVersion != memory.CurrentVersion) {
			return ResolveResult{}, domain.NewError(domain.CodeVersionConflict, "expected_version",
				map[string]any{"current_version": memory.CurrentVersion})
		}
		confirmed, err := tx.VersionConfirmed(ctx, memory.ID, version.VersionNumber())
		if err != nil {
			return ResolveResult{}, err
		}
		result.Version = version.VersionNumber()
		result.DecisionConfirmation = memory.DecisionConfirmation
		result.ProvenanceLevel = version.EffectiveProvenance(confirmed)
		result.Authority = version.Authority(confirmed)
	}
	return result, nil
}

// Replacement proposal case format (§5, E4T3): an approval case that proposes
// a replacement of a confirmed decision carries proposed_fields exactly
// ["replacement"] and a proposed_change of exactly two lines,
//
//	replacement_memory_id=<candidate id>
//	replacement_version=<candidate version>
//
// The candidate id and its version at proposal time are data E4T4 reads to
// apply the replacement and to refuse a changed candidate with version_conflict.
const (
	replacementProposalField     = "replacement"
	replacementProposalMarker    = "replacement_memory_id="
	replacementVersionMarker     = "replacement_version="
	replacementProposalSeparator = "\n"
)

// encodeReplacementProposal renders the proposed_change of a replacement case
// for the candidate id and version.
func encodeReplacementProposal(candidateID domain.ID, version int) string {
	return replacementProposalMarker + string(candidateID) + replacementProposalSeparator +
		replacementVersionMarker + strconv.Itoa(version)
}

// replacementProposalTarget reports whether an approval case proposes a
// replacement of a confirmed decision (§5) and, if so, the candidate id and
// the version it was proposed for. It is strict: the proposed_fields must be
// exactly ["replacement"] and the proposed_change must parse exactly as the two
// lines above with a non-empty single-token id and a positive version, so an
// ordinary update proposal whose proposed change text happens to look like the
// marker is never taken for a replacement case.
func replacementProposalTarget(record port.CaseRecord) (domain.ID, int) {
	if record.Kind != domain.CaseKindApproval ||
		record.CauseCode != domain.CaseCauseConfirmedDecisionChange {
		return "", 0
	}
	if len(record.ProposedFields) != 1 || record.ProposedFields[0] != replacementProposalField {
		return "", 0
	}
	lines := strings.Split(record.ProposedChange, replacementProposalSeparator)
	if len(lines) != 2 {
		return "", 0
	}
	if !strings.HasPrefix(lines[0], replacementProposalMarker) ||
		!strings.HasPrefix(lines[1], replacementVersionMarker) {
		return "", 0
	}
	idText := strings.TrimPrefix(lines[0], replacementProposalMarker)
	versionText := strings.TrimPrefix(lines[1], replacementVersionMarker)
	if idText == "" || strings.ContainsAny(idText, " \t\r\n=") {
		return "", 0
	}
	version, err := strconv.Atoi(versionText)
	if err != nil || version < 1 || strconv.Itoa(version) != versionText {
		return "", 0
	}
	return domain.ID(idText), version
}

// isReplacementProposalCase reports whether an approval case proposes a
// replacement of a confirmed decision (§5): the strict target parse succeeds.
// Resolving it belongs to E4T4.
func isReplacementProposalCase(record port.CaseRecord) bool {
	id, version := replacementProposalTarget(record)
	return !id.IsEmpty() && version >= 1
}
