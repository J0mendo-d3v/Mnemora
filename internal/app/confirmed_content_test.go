package app

import (
	"context"
	"encoding/json"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// E4T1c item 1 (§5): any agent change to a versioned field of a confirmed
// decision is a proposal, never applied in place, and the memory stays fully
// unchanged (version, confirmation, provenance, content and search text). The
// reproduced bug: an agent content-only update replaced the user's confirmed
// decision in place.
func TestE4AgentContentChangeOnConfirmedDecisionOnlyProposes(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.confirmedDecision(t, "cc-content", "Decidimos usar SQLite como motor.", folder)
	before := h.get(t, saved.MemoryID)
	if before.Version != 1 || before.DecisionConfirmation != domain.DecisionConfirmed ||
		before.ProvenanceLevel != domain.ProvenanceSelected || before.Authority != domain.AuthorityUserConfirmed {
		t.Fatalf("fixture = version %d confirmation %q provenance %q authority %q, want confirmed v1 selected",
			before.Version, before.DecisionConfirmation, before.ProvenanceLevel, before.Authority)
	}
	newContent := "Decidimos usar PostgreSQL como motor."
	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "cc-content-update",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         &newContent,
	})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	if res.PendingCaseID.IsEmpty() || res.Version != 1 || !res.UnchangedVersion || len(res.ChangedFields) != 0 {
		t.Errorf("result = case %q version %d unchanged %v changed %v, want the proposal case and no change",
			res.PendingCaseID, res.Version, res.UnchangedVersion, res.ChangedFields)
	}
	after := h.get(t, saved.MemoryID)
	if after.Version != 1 || after.Content != before.Content ||
		after.DecisionConfirmation != domain.DecisionConfirmed || after.ProvenanceLevel != domain.ProvenanceSelected ||
		after.Authority != domain.AuthorityUserConfirmed || !after.ValidFrom.Equal(before.ValidFrom) ||
		!sameOptionalTime(after.ValidUntil, before.ValidUntil) || after.UpdatedAt != before.UpdatedAt {
		t.Errorf("memory changed by the agent:\n before %+v\n after  %+v", before, after)
	}
	open, ok := openCaseOfCause(t, after, domain.CaseCauseConfirmedDecisionChange)
	if !ok {
		t.Fatalf("OpenCases = %+v, want one confirmed_decision_change case", after.OpenCases)
	}
	if open.CaseID != res.PendingCaseID || len(after.OpenCases) != 1 ||
		!hasString(open.ProposedFields, "content") || open.ProposedForVersion != 1 {
		t.Errorf("open case = %+v, want one approval case on v1 proposing content", open)
	}
	// Search text is unchanged: the old content still answers, the new one
	// does not.
	oldHits, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Search(old) = %v", err)
	}
	if ids := searchEntryIDs(oldHits); len(ids) != 1 || ids[0] != saved.MemoryID {
		t.Errorf("Search(old) = %v, want the confirmed decision %q", ids, saved.MemoryID)
	}
	newHits, err := h.search(t, SearchRequest{Query: "postgresql", ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Search(new) = %v", err)
	}
	if len(newHits.Entries) != 0 {
		t.Errorf("Search(new) = %v, want none: the proposed content is not in the index", searchEntryIDs(newHits))
	}
}

// E4T1c item 1: every versioned field of a confirmed decision is covered by
// the proposal, not only the protected ones.
func TestE4AgentAnyVersionedFieldChangeOnConfirmedDecisionProposes(t *testing.T) {
	cases := []struct {
		field string
		apply func(*UpdateRequest)
	}{
		{"content", func(r *UpdateRequest) { r.Content = ptr("Decidimos usar PostgreSQL como motor.") }},
		{"source", func(r *UpdateRequest) { r.Source = ptr("otra fuente") }},
		{"retrieval_cue", func(r *UpdateRequest) { r.RetrievalCue = ptr("nueva pista de recuperacion") }},
		{"relevance", func(r *UpdateRequest) { r.Relevance = ptr("nueva relevancia") }},
		{"confidence", func(r *UpdateRequest) { r.Confidence = ptr(domain.ConfidenceHigh) }},
		{"entities", func(r *UpdateRequest) {
			entities := []EntityInput{{Name: "Motor", Kind: "component"}}
			r.Entities = &entities
		}},
		{"memory_type", func(r *UpdateRequest) { r.MemoryType = ptr(domain.MemoryTypeSemantic) }},
		{"valid_from", func(r *UpdateRequest) {
			at := time.Now().UTC().Add(-time.Hour)
			r.ValidFrom = &at
		}},
		{"valid_until", func(r *UpdateRequest) {
			until := time.Now().UTC().Add(72 * time.Hour)
			r.ValidUntil = OptionalTime{Present: true, At: &until}
		}},
		{"epistemic_status", func(r *UpdateRequest) { r.EpistemicStatus = ptr(domain.EpistemicHypothesis) }},
		{"topic_key", func(r *UpdateRequest) { r.TopicKey = ptr("base-de-datos/motor") }},
		{"scope_component", func(r *UpdateRequest) { r.ScopeComponent = ptr("api") }},
	}
	for _, tc := range cases {
		t.Run(tc.field, func(t *testing.T) {
			h := newT5(t)
			folder := h.folder(t, "notes")
			saved := h.confirmedDecision(t, "cc-"+tc.field, "Decidimos usar SQLite como motor.", folder)
			before := h.get(t, saved.MemoryID)
			beforeCounts := fullStoreCounts(t, h.dbPath)
			req := UpdateRequest{
				IdempotencyKey:  "cc-update-" + tc.field,
				MemoryID:        saved.MemoryID,
				ExpectedVersion: 1,
			}
			tc.apply(&req)
			res, err := h.agentUpdate(t, req)
			if err != nil {
				t.Fatalf("Update = %v", err)
			}
			if res.PendingCaseID.IsEmpty() || res.Version != 1 || !res.UnchangedVersion {
				t.Errorf("result = case %q version %d unchanged %v, want the proposal only",
					res.PendingCaseID, res.Version, res.UnchangedVersion)
			}
			after := h.get(t, saved.MemoryID)
			if after.Version != 1 || after.Content != before.Content || after.Source != before.Source ||
				after.RetrievalCue != before.RetrievalCue || after.Relevance != before.Relevance ||
				!sameOptionalConfidence(after.Confidence, before.Confidence) ||
				len(after.Entities) != len(before.Entities) ||
				after.MemoryType != before.MemoryType || !after.ValidFrom.Equal(before.ValidFrom) ||
				!sameOptionalTime(after.ValidUntil, before.ValidUntil) ||
				after.EpistemicStatus != before.EpistemicStatus ||
				after.ScopeComponent != before.ScopeComponent ||
				after.DecisionConfirmation != domain.DecisionConfirmed ||
				after.ProvenanceLevel != domain.ProvenanceSelected ||
				after.Authority != domain.AuthorityUserConfirmed {
				t.Errorf("memory changed after proposal:\n before %+v\n after  %+v", before, after)
			}
			open, ok := openCaseOfCause(t, after, domain.CaseCauseConfirmedDecisionChange)
			if !ok || open.CaseID != res.PendingCaseID || !hasString(open.ProposedFields, tc.field) {
				t.Errorf("open case = %+v ok %v, want one case proposing %q", open, ok, tc.field)
			}
			// One case and no version or evidence written: only the case, its
			// idempotency row and the actor tables may have grown.
			afterCounts := fullStoreCounts(t, h.dbPath)
			if afterCounts["memory_versions"] != beforeCounts["memory_versions"] ||
				afterCounts["memories"] != beforeCounts["memories"] ||
				afterCounts["pending_cases"] != beforeCounts["pending_cases"]+1 ||
				afterCounts["user_confirmations"] != beforeCounts["user_confirmations"] {
				t.Errorf("counts before %v after %v, want only one more pending case", beforeCounts, afterCounts)
			}
		})
	}
}

// E4T1c item 1 (§6): an evidence-only change on a confirmed decision stays
// allowed: it creates no version, writes no confirmation and changes no
// versioned field.
func TestE4AgentEvidenceOnlyChangeOnConfirmedDecisionIsAllowed(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.confirmedDecision(t, "cc-evidence", "Decidimos usar SQLite como motor.", folder)
	before := h.get(t, saved.MemoryID)
	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "cc-evidence-update",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Evidence:        []EvidenceInput{reportEvidence("informe de soporte de la decision")},
	})
	if err != nil {
		t.Fatalf("Update(evidence only) = %v", err)
	}
	if !res.PendingCaseID.IsEmpty() {
		t.Errorf("PendingCaseID = %q, want none for an evidence-only change", res.PendingCaseID)
	}
	if res.Version != 1 || !res.UnchangedVersion {
		t.Errorf("result = version %d unchanged %v, want the unchanged confirmed version 1", res.Version, res.UnchangedVersion)
	}
	after := h.get(t, saved.MemoryID)
	if after.Version != 1 || after.Content != before.Content || len(after.Evidence) != len(before.Evidence)+1 ||
		after.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("memory after evidence-only update = version %d evidence %d confirmation %q, want 1/%d/confirmed",
			after.Version, len(after.Evidence), after.DecisionConfirmation, len(before.Evidence)+1)
	}
	if len(after.OpenCases) != 0 {
		t.Errorf("OpenCases = %+v, want none", after.OpenCases)
	}
}

// E4T1c item 2 (§5): approving a confirmed_decision_change inserts ONE new
// version with exactly the proposed values, provenance_level selected and the
// user confirmation of that version; the case closes approved under the
// expected_version check. Rejection changes nothing.
func TestE4AgentContentProposalApprovedInsertsSelectedVersion(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.confirmedDecision(t, "cc-approve", "Decidimos usar SQLite como motor.", folder)
	newContent := "Decidimos usar PostgreSQL como motor."
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "cc-approve-propose",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         &newContent,
		RetrievalCue:    ptr("cuando se elija motor"),
		Confidence:      ptr(domain.ConfidenceHigh),
	}); err != nil {
		t.Fatalf("proposal Update = %v", err)
	}
	proposed := h.get(t, saved.MemoryID)
	open, ok := openCaseOfCause(t, proposed, domain.CaseCauseConfirmedDecisionChange)
	if !ok {
		t.Fatalf("OpenCases = %+v, want the proposal case", proposed.OpenCases)
	}

	// A stale expected_version is version_conflict and writes nothing while
	// the case stays open.
	before := fullStoreCounts(t, h.dbPath)
	_, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "cc-approve-stale",
		CaseID:           open.CaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba",
		ExpectedVersion:  2,
	})
	requireCode(t, err, domain.CodeVersionConflict, "expected_version")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("refused approval changed the store: %v -> %v", before, after)
	}

	res, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "cc-approve-ok",
		CaseID:           open.CaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba el cambio",
		ExpectedVersion:  1,
	})
	if err != nil {
		t.Fatalf("Resolve approved = %v", err)
	}
	if res.Status != domain.CaseStatusClosed || res.Resolution != domain.CaseResolutionApproved ||
		res.Version != 2 || res.DecisionConfirmation != domain.DecisionConfirmed ||
		res.ProvenanceLevel != domain.ProvenanceSelected || res.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("resolve result = %+v, want closed approved on v2 confirmed/selected/user_confirmed", res)
	}
	after := h.get(t, saved.MemoryID)
	if after.Version != 2 || after.Content != newContent || after.RetrievalCue != "cuando se elija motor" ||
		after.Confidence == nil || *after.Confidence != domain.ConfidenceHigh ||
		after.DecisionConfirmation != domain.DecisionConfirmed ||
		after.ProvenanceLevel != domain.ProvenanceSelected || after.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("memory after approval = %+v, want v2 with the proposed values confirmed and selected", after)
	}
	hist := h.history(t, saved.MemoryID)
	if len(hist.Versions) != 2 {
		t.Fatalf("history versions = %d, want 2 (v1 kept, v2 inserted)", len(hist.Versions))
	}
	if hist.Versions[0].Content != "Decidimos usar SQLite como motor." ||
		hist.Versions[0].ProvenanceLevel != domain.ProvenanceDeclared || !hist.Versions[0].Confirmed {
		t.Errorf("v1 = %+v, want the old content kept with its origin level and confirmation", hist.Versions[0])
	}
	if hist.Versions[1].Content != newContent || hist.Versions[1].ProvenanceLevel != domain.ProvenanceSelected ||
		!hist.Versions[1].Confirmed {
		t.Errorf("v2 = %+v, want the proposed content with selected origin and confirmation", hist.Versions[1])
	}
	// The new content is searchable and the old one is not.
	newHits, err := h.search(t, SearchRequest{Query: "postgresql", ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Search(new) = %v", err)
	}
	if ids := searchEntryIDs(newHits); len(ids) != 1 || ids[0] != saved.MemoryID {
		t.Errorf("Search(new) = %v, want the approved memory %q", ids, saved.MemoryID)
	}
	oldHits, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Search(old) = %v", err)
	}
	if len(oldHits.Entries) != 0 {
		t.Errorf("Search(old) = %v, want none after the approved change", searchEntryIDs(oldHits))
	}
	if len(after.OpenCases) != 0 {
		t.Errorf("OpenCases = %+v, want none after approval", after.OpenCases)
	}
}

// E4T1c item 2: rejecting a confirmed_decision_change changes nothing.
func TestE4AgentContentProposalRejectedChangesNothing(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.confirmedDecision(t, "cc-reject", "Decidimos usar SQLite como motor.", folder)
	newContent := "Decidimos usar PostgreSQL como motor."
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "cc-reject-propose",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         &newContent,
	}); err != nil {
		t.Fatalf("proposal Update = %v", err)
	}
	proposed := h.get(t, saved.MemoryID)
	open, _ := openCaseOfCause(t, proposed, domain.CaseCauseConfirmedDecisionChange)
	before := fullStoreCounts(t, h.dbPath)
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "cc-reject-ok",
		CaseID:           open.CaseID,
		Resolution:       domain.CaseResolutionRejected,
		ResolutionReason: "la persona rechaza el cambio",
	}); err != nil {
		t.Fatalf("Resolve rejected = %v", err)
	}
	after := h.get(t, saved.MemoryID)
	if after.Version != 1 || after.Content != proposed.Content ||
		after.DecisionConfirmation != domain.DecisionConfirmed || len(after.OpenCases) != 0 {
		t.Errorf("memory after rejection = %+v, want unchanged with the case closed", after)
	}
	db := openRawDB(t, h.dbPath)
	if n := countRows(t, db, "memory_versions"); n != 1 {
		t.Errorf("memory_versions = %d, want 1: rejection inserts no version", n)
	}
	counts := fullStoreCounts(t, h.dbPath)
	if counts["pending_cases"] != before["pending_cases"]+1+0 && counts["pending_cases"] != before["pending_cases"] {
		// The rejection stores one idempotency key and closes the case; the case
		// count itself is unchanged.
		t.Errorf("pending_cases = %d, want unchanged %d", counts["pending_cases"], before["pending_cases"])
	}
}

// E4T1c item 3: proposed_change is an unambiguous JSON object of the proposed
// field values, applied only for the fields listed in proposed_fields. A
// content holding newlines and a forged field line ("x\nmemory_type=...") is
// applied literally as content and never forges another field.
func TestE4ProposedChangeEncodingIsUnambiguousAndAppliedStrictly(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.confirmedDecision(t, "cc-encode", "Decidimos usar SQLite como motor.", folder)
	forged := "Decidimos usar MariaDB.\nmemory_type=semantic\ntopic_key=forjado/clave"
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "cc-encode-propose",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         &forged,
	}); err != nil {
		t.Fatalf("proposal Update = %v", err)
	}
	pending, err := h.trustedPending(t, PendingRequest{ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	entry, ok := pendingCaseOfCause(t, pending, domain.CaseCauseConfirmedDecisionChange)
	if !ok {
		t.Fatalf("Pending = %+v, want the proposal case", pending.Cases)
	}
	var decoded map[string]json.RawMessage
	if err := json.Unmarshal([]byte(entry.ProposedChange), &decoded); err != nil {
		t.Fatalf("ProposedChange is not a JSON object (%v): %q", err, entry.ProposedChange)
	}
	if len(entry.ProposedFields) != 1 || entry.ProposedFields[0] != "content" {
		t.Errorf("ProposedFields = %v, want only [content]", entry.ProposedFields)
	}
	var proposedContent string
	if err := json.Unmarshal(decoded["content"], &proposedContent); err != nil || proposedContent != forged {
		t.Errorf("decoded content = %q (err %v), want the exact content %q", proposedContent, err, forged)
	}
	if _, exists := decoded["memory_type"]; exists {
		t.Errorf("decoded change carries memory_type: %q", entry.ProposedChange)
	}

	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "cc-encode-approve",
		CaseID:           entry.CaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba",
		ExpectedVersion:  1,
	}); err != nil {
		t.Fatalf("Resolve approved = %v", err)
	}
	after := h.get(t, saved.MemoryID)
	if after.Content != forged {
		t.Errorf("Content = %q, want the exact proposed content %q", after.Content, forged)
	}
	if after.MemoryType != domain.MemoryTypeDecision {
		t.Errorf("forged fields were applied: memory_type %q", after.MemoryType)
	}
}

// E4T1c item 3: an open case carrying the old field=value text is refused
// safely on approval: version_conflict-free invalid_input, the case stays
// open, nothing is written.
func TestE4LegacyProposedChangeFormatIsRefusedSafely(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.confirmedDecision(t, "cc-legacy", "Decidimos usar SQLite como motor.", folder)
	// Seed a case with the old format directly through the store, standing in
	// for a case opened before the encoding change.
	legacyID := h.deps.IDs.NewID()
	now := time.Now().UTC()
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, port.CaseRecord{
			ID:                  legacyID,
			Version:             1,
			Actor:               agentActor(),
			CreatedAt:           now,
			Kind:                domain.CaseKindApproval,
			CauseCode:           domain.CaseCauseConfirmedDecisionChange,
			ProjectID:           saved.ProjectID,
			MemoryID:            saved.MemoryID,
			ProposedChange:      "memory_type=semantic",
			ProposedFields:      []string{"memory_type"},
			ProposedForMemoryID: saved.MemoryID,
			ProposedForVersion:  1,
			Status:              domain.CaseStatusOpen,
		})
	}); err != nil {
		t.Fatalf("seed legacy case: %v", err)
	}
	before := fullStoreCounts(t, h.dbPath)
	_, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "cc-legacy-approve",
		CaseID:           legacyID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba",
		ExpectedVersion:  1,
	})
	requireCode(t, err, domain.CodeInvalidInput, "proposed_change")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("refused legacy approval changed the store: %v -> %v", before, after)
	}
	if got := h.get(t, saved.MemoryID); got.Version != 1 || got.MemoryType != domain.MemoryTypeDecision {
		t.Errorf("memory changed by refused legacy approval: version %d type %q", got.Version, got.MemoryType)
	}
}

// E4T1c item 4: approving on a memory that is superseded or no longer in
// force is version_conflict, nothing is written and the case stays open.
func TestE4ApproveChangeOnSupersededOrExpiredMemoryConflicts(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.confirmedDecision(t, "cc-sup", "Decidimos usar SQLite como motor.", folder)
	newContent := "Decidimos usar PostgreSQL como motor."
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "cc-sup-propose",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         &newContent,
	}); err != nil {
		t.Fatalf("proposal Update = %v", err)
	}
	proposed := h.get(t, saved.MemoryID)
	open, ok := openCaseOfCause(t, proposed, domain.CaseCauseConfirmedDecisionChange)
	if !ok {
		t.Fatalf("OpenCases = %+v, want the proposal case", proposed.OpenCases)
	}
	// The person replaces the confirmed decision directly with a new memory.
	if _, err := h.trustedSupersede(t, supersedeNewContent("cc-sup-replace", saved.MemoryID, 1,
		"Decidimos usar MariaDB como motor.")); err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	before := fullStoreCounts(t, h.dbPath)
	_, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "cc-sup-approve",
		CaseID:           open.CaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba",
		ExpectedVersion:  1,
	})
	requireCode(t, err, domain.CodeVersionConflict, "memory_id")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("refused approval changed the store: %v -> %v", before, after)
	}
	got := h.get(t, saved.MemoryID)
	if got.Version != 1 || got.Content != "Decidimos usar SQLite como motor." {
		t.Errorf("superseded memory changed by refused approval: %+v", got)
	}
	var stillOpen bool
	for _, c := range got.OpenCases {
		if c.CaseID == open.CaseID && c.Status == domain.CaseStatusOpen {
			stillOpen = true
		}
	}
	if !stillOpen {
		t.Errorf("OpenCases = %+v, want case %q still open", got.OpenCases, open.CaseID)
	}

	// An expired (no longer in force) confirmed decision also conflicts.
	h2 := newT5(t)
	folder2 := h2.folder(t, "notes")
	until := time.Now().UTC().Add(2 * time.Hour)
	decReq := completeSave("cc-exp", "Decidimos usar SQLite como motor.", folder2)
	decReq.MemoryType = domain.MemoryTypeDecision
	decReq.ValidUntil = &until
	pendingSaved, err := h2.agentSave(t, decReq)
	if err != nil {
		t.Fatalf("Save decision = %v", err)
	}
	if _, err := h2.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "cc-exp-confirm",
		CaseID:           pendingSaved.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona lo aprueba",
		ExpectedVersion:  1,
	}); err != nil {
		t.Fatalf("confirm decision = %v", err)
	}
	if _, err := h2.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "cc-exp-propose",
		MemoryID:        pendingSaved.MemoryID,
		ExpectedVersion: 1,
		Content:         &newContent,
	}); err != nil {
		t.Fatalf("proposal Update(expiring) = %v", err)
	}
	expiring := h2.get(t, pendingSaved.MemoryID)
	expOpen, _ := openCaseOfCause(t, expiring, domain.CaseCauseConfirmedDecisionChange)
	laterDeps := h2.deps
	laterDeps.Clock = &fixedSearchClock{now: until.Add(time.Hour)}
	laterEntry := NewTrustedClientEntry(laterDeps)
	_, err = laterEntry.Resolve(context.Background(), ResolveRequest{
		Actor:            personActor(),
		IdempotencyKey:   "cc-exp-approve",
		CaseID:           expOpen.CaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba",
		ExpectedVersion:  1,
	})
	requireCode(t, err, domain.CodeVersionConflict, "memory_id")
	if got := h2.get(t, pendingSaved.MemoryID); got.Version != 1 || got.Content != expiring.Content {
		t.Errorf("expired memory changed by refused approval: %+v", got)
	}
}

// E4T1c item 5: no update field is named "replacement", so the replacement
// proposal detection of proposed_fields == ["replacement"] never collides with
// an update proposal.
func TestE4NoUpdateProposalFieldIsNamedReplacement(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.confirmedDecision(t, "cc-replacement-name", "Decidimos usar SQLite como motor.", folder)
	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "cc-replacement-name-update",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("Decidimos usar PostgreSQL como motor."),
	})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	after := h.get(t, saved.MemoryID)
	open, ok := openCaseOfCause(t, after, domain.CaseCauseConfirmedDecisionChange)
	if !ok || open.CaseID != res.PendingCaseID {
		t.Fatalf("OpenCases = %+v, want the proposal case", after.OpenCases)
	}
	if hasString(open.ProposedFields, "replacement") {
		t.Errorf("ProposedFields = %v, must never name replacement", open.ProposedFields)
	}
}
