package app

import (
	"encoding/json"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// storedMemoryRow is the mutable memory row a read of get exposes, without the
// identity, timestamps or case/relation detail: the two paths must leave the
// same stored values here.
type storedMemoryRow struct {
	Version              int
	Status               domain.Status
	MemoryType           domain.MemoryType
	Scope                domain.Scope
	ScopeComponent       string
	TopicKey             string
	Content              string
	Source               string
	RetrievalCue         string
	Relevance            string
	Confidence           *domain.Confidence
	EpistemicStatus      domain.EpistemicStatus
	ProvenanceLevel      domain.ProvenanceLevel
	Authority            domain.Authority
	DecisionConfirmation domain.DecisionConfirmation
	Entities             []string
	MissingFields        []string
	OpenCases            int
}

func storedRowOf(got GetResult) storedMemoryRow {
	entities := make([]string, 0, len(got.Entities))
	for _, entity := range got.Entities {
		entities = append(entities, entity.Name()+"/"+entity.Kind())
	}
	var confidence *domain.Confidence
	if got.Confidence != nil {
		c := *got.Confidence
		confidence = &c
	}
	return storedMemoryRow{
		Version:              got.Version,
		Status:               got.Status,
		MemoryType:           got.MemoryType,
		Scope:                got.Scope,
		ScopeComponent:       got.ScopeComponent,
		TopicKey:             "",
		Content:              got.Content,
		Source:               got.Source,
		RetrievalCue:         got.RetrievalCue,
		Relevance:            got.Relevance,
		Confidence:           confidence,
		EpistemicStatus:      got.EpistemicStatus,
		ProvenanceLevel:      got.ProvenanceLevel,
		Authority:            got.Authority,
		DecisionConfirmation: got.DecisionConfirmation,
		Entities:             entities,
		MissingFields:        got.MissingFields,
		OpenCases:            len(got.OpenCases),
	}
}

// topicKeyOf reads the memory mirror's topic key through the public brief
// index, since get does not carry it.
func topicKeyOf(t *testing.T, h *t5, memoryID domain.ID, projectID domain.ID) string {
	t.Helper()
	found, err := h.search(t, SearchRequest{
		Query: "motor", ProjectID: projectID, ScopeFilter: port.ScopeFilterBoth, IncludeProposals: true,
	})
	if err != nil {
		t.Fatalf("Search(topic key) = %v", err)
	}
	for _, entry := range found.Entries {
		if entry.MemoryID == memoryID {
			return entry.TopicKey
		}
	}
	return ""
}

// E4T1c rework item 2: approving an agent's proposal leaves the same stored
// memory row and version values as the person making that same change
// directly, for every proposable field.
func TestE4ApprovedProposalMatchesDirectTrustedUpdate(t *testing.T) {
	type fieldCase struct {
		name  string
		apply func(*UpdateRequest)
	}
	until := time.Now().UTC().Add(72 * time.Hour)
	validFrom := time.Now().UTC().Add(-time.Hour)
	cases := []fieldCase{
		{"content", func(r *UpdateRequest) { r.Content = ptr("Decidimos usar PostgreSQL como motor.") }},
		{"source", func(r *UpdateRequest) { r.Source = ptr("otra fuente") }},
		{"retrieval_cue", func(r *UpdateRequest) { r.RetrievalCue = ptr("nueva pista de recuperacion") }},
		{"relevance", func(r *UpdateRequest) { r.Relevance = ptr("nueva relevancia") }},
		{"confidence", func(r *UpdateRequest) { r.Confidence = ptr(domain.ConfidenceHigh) }},
		{"scope_component", func(r *UpdateRequest) { r.ScopeComponent = ptr("api") }},
		{"memory_type_non_decision", func(r *UpdateRequest) { r.MemoryType = ptr(domain.MemoryTypeSemantic) }},
		{"topic_key", func(r *UpdateRequest) { r.TopicKey = ptr("base-de-datos/motor") }},
		{"valid_until_set", func(r *UpdateRequest) {
			r.ValidUntil = OptionalTime{Present: true, At: &until}
		}},
		{"valid_from", func(r *UpdateRequest) { r.ValidFrom = &validFrom }},
		{"epistemic_status", func(r *UpdateRequest) { r.EpistemicStatus = ptr(domain.EpistemicHypothesis) }},
		{"entities", func(r *UpdateRequest) {
			entities := []EntityInput{{Name: "Motor", Kind: "component"}}
			r.Entities = &entities
		}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			h := newT5(t)
			folder := h.folder(t, "notes")
			saved := h.confirmedDecision(t, "reuse-agent-"+tc.name, "Decidimos usar SQLite como motor.", folder)

			// Path A: the agent proposes, the person approves.
			req := UpdateRequest{IdempotencyKey: "reuse-propose-" + tc.name, MemoryID: saved.MemoryID, ExpectedVersion: 1}
			tc.apply(&req)
			if _, err := h.agentUpdate(t, req); err != nil {
				t.Fatalf("agent Update = %v", err)
			}
			proposed := h.get(t, saved.MemoryID)
			open, ok := openCaseOfCause(t, proposed, domain.CaseCauseConfirmedDecisionChange)
			if !ok {
				t.Fatalf("OpenCases = %+v, want the proposal case", proposed.OpenCases)
			}
			res, err := h.trustedResolve(t, ResolveRequest{
				IdempotencyKey:   "reuse-approve-" + tc.name,
				CaseID:           open.CaseID,
				Resolution:       domain.CaseResolutionApproved,
				ResolutionReason: "la persona aprueba",
				ExpectedVersion:  1,
			})
			if err != nil {
				t.Fatalf("Resolve approved = %v", err)
			}
			agentApproved := h.get(t, saved.MemoryID)

			// Path B: the person makes the same change directly.
			h2 := newT5(t)
			folder2 := h2.folder(t, "notes")
			saved2 := h2.confirmedDecision(t, "reuse-person-"+tc.name, "Decidimos usar SQLite como motor.", folder2)
			directReq := UpdateRequest{IdempotencyKey: "reuse-direct-" + tc.name, MemoryID: saved2.MemoryID, ExpectedVersion: 1}
			tc.apply(&directReq)
			directRes, err := h2.trustedUpdate(t, directReq)
			if err != nil {
				t.Fatalf("trusted Update = %v", err)
			}
			direct := h2.get(t, saved2.MemoryID)

			gotRow := storedRowOf(agentApproved)
			wantRow := storedRowOf(direct)
			if !reflect.DeepEqual(gotRow, wantRow) {
				t.Errorf("stored row differs:\n approved %+v\n direct   %+v", gotRow, wantRow)
			}
			gotTopic := topicKeyOf(t, h, saved.MemoryID, saved.ProjectID)
			wantTopic := topicKeyOf(t, h2, saved2.MemoryID, saved2.ProjectID)
			if gotTopic != wantTopic {
				t.Errorf("topic_key differs: approved %q direct %q", gotTopic, wantTopic)
			}
			if res.Version != directRes.Version || res.DecisionConfirmation != directRes.DecisionConfirmation ||
				res.ProvenanceLevel != directRes.ProvenanceLevel || res.Authority != directRes.Authority {
				t.Errorf("resolve result = version %d %q/%q/%q, direct update = version %d %q/%q/%q",
					res.Version, res.DecisionConfirmation, res.ProvenanceLevel, res.Authority,
					directRes.Version, directRes.DecisionConfirmation, directRes.ProvenanceLevel, directRes.Authority)
			}
			// scope_component must be mirrored on the memory row: duplicate
			// detection reads it.
			db := openRawDB(t, h.dbPath)
			var storedComponent string
			if err := db.QueryRow(`SELECT COALESCE(scope_component, '') FROM memories WHERE id = ?`,
				string(saved.MemoryID)).Scan(&storedComponent); err != nil {
				t.Fatalf("read scope_component: %v", err)
			}
			db2 := openRawDB(t, h2.dbPath)
			var directComponent string
			if err := db2.QueryRow(`SELECT COALESCE(scope_component, '') FROM memories WHERE id = ?`,
				string(saved2.MemoryID)).Scan(&directComponent); err != nil {
				t.Fatalf("read direct scope_component: %v", err)
			}
			if storedComponent != directComponent {
				t.Errorf("memories.scope_component = %q, direct = %q", storedComponent, directComponent)
			}
			// The validity values must match the direct path exactly.
			if tc.name == "valid_until_set" {
				if agentApproved.ValidUntil == nil || !agentApproved.ValidUntil.Equal(until) ||
					direct.ValidUntil == nil || !direct.ValidUntil.Equal(until) {
					t.Errorf("ValidUntil = %v / direct %v, want both %v", agentApproved.ValidUntil, direct.ValidUntil, until)
				}
			}
			if tc.name == "valid_from" && (!agentApproved.ValidFrom.Equal(validFrom) || !direct.ValidFrom.Equal(validFrom)) {
				t.Errorf("ValidFrom = %v / direct %v, want both %v", agentApproved.ValidFrom, direct.ValidFrom, validFrom)
			}
			// A non-decision result must not report decision_confirmation
			// confirmed.
			if tc.name == "memory_type_non_decision" &&
				(agentApproved.DecisionConfirmation != domain.DecisionNotApplicable ||
					res.DecisionConfirmation == domain.DecisionConfirmed) {
				t.Errorf("non-decision = confirmation %q result %q, want not_applicable", agentApproved.DecisionConfirmation, res.DecisionConfirmation)
			}
		})
	}
}

// E4T1c rework item 2: clearing valid_until through an approved proposal
// matches the direct trusted update.
func TestE4ApprovedProposalClearsValidUntilLikeDirectUpdate(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	until := time.Now().UTC().Add(72 * time.Hour)
	decReq := completeSave("clear-until", "Decidimos usar SQLite como motor.", folder)
	decReq.MemoryType = domain.MemoryTypeDecision
	decReq.ValidUntil = &until
	saved, err := h.agentSave(t, decReq)
	if err != nil {
		t.Fatalf("Save decision = %v", err)
	}
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey: "clear-until-confirm", CaseID: saved.PendingCaseID,
		Resolution: domain.CaseResolutionApproved, ResolutionReason: "la persona lo aprueba", ExpectedVersion: 1,
	}); err != nil {
		t.Fatalf("confirm decision = %v", err)
	}
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey: "clear-until-propose", MemoryID: saved.MemoryID, ExpectedVersion: 1,
		ValidUntil: OptionalTime{Present: true},
	}); err != nil {
		t.Fatalf("agent Update = %v", err)
	}
	proposed := h.get(t, saved.MemoryID)
	open, _ := openCaseOfCause(t, proposed, domain.CaseCauseConfirmedDecisionChange)
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey: "clear-until-approve", CaseID: open.CaseID,
		Resolution: domain.CaseResolutionApproved, ResolutionReason: "la persona aprueba", ExpectedVersion: 1,
	}); err != nil {
		t.Fatalf("Resolve approved = %v", err)
	}
	agentApproved := h.get(t, saved.MemoryID)

	h2 := newT5(t)
	folder2 := h2.folder(t, "notes")
	decReq2 := completeSave("clear-until2", "Decidimos usar SQLite como motor.", folder2)
	decReq2.MemoryType = domain.MemoryTypeDecision
	decReq2.ValidUntil = &until
	saved2, err := h2.agentSave(t, decReq2)
	if err != nil {
		t.Fatalf("Save decision 2 = %v", err)
	}
	if _, err := h2.trustedResolve(t, ResolveRequest{
		IdempotencyKey: "clear-until2-confirm", CaseID: saved2.PendingCaseID,
		Resolution: domain.CaseResolutionApproved, ResolutionReason: "la persona lo aprueba", ExpectedVersion: 1,
	}); err != nil {
		t.Fatalf("confirm decision 2 = %v", err)
	}
	if _, err := h2.trustedUpdate(t, UpdateRequest{
		IdempotencyKey: "clear-until2-direct", MemoryID: saved2.MemoryID, ExpectedVersion: 1,
		ValidUntil: OptionalTime{Present: true},
	}); err != nil {
		t.Fatalf("trusted Update = %v", err)
	}
	direct := h2.get(t, saved2.MemoryID)
	if !reflect.DeepEqual(storedRowOf(agentApproved), storedRowOf(direct)) {
		t.Errorf("stored row differs:\n approved %+v\n direct   %+v", storedRowOf(agentApproved), storedRowOf(direct))
	}
	if agentApproved.ValidUntil != nil {
		t.Errorf("ValidUntil = %v, want nil after the approved clear", agentApproved.ValidUntil)
	}
}

// E4T1c rework item 2: the same holds on a GLOBAL confirmed decision.
func TestE4ApprovedProposalMatchesDirectUpdateOnGlobalDecision(t *testing.T) {
	h := newT5(t)
	saved := h.saveGlobalConfirmedDecision(t, "global-agent", "Decidimos usar SQLite como motor global.")
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey: "global-propose", MemoryID: saved.MemoryID, ExpectedVersion: 1,
		Content: ptr("Decidimos usar PostgreSQL como motor global."), ScopeComponent: ptr("api"),
	}); err != nil {
		t.Fatalf("agent Update = %v", err)
	}
	proposed := h.get(t, saved.MemoryID)
	open, ok := openCaseOfCause(t, proposed, domain.CaseCauseConfirmedDecisionChange)
	if !ok {
		t.Fatalf("OpenCases = %+v, want the proposal case", proposed.OpenCases)
	}
	res, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey: "global-approve", CaseID: open.CaseID,
		Resolution: domain.CaseResolutionApproved, ResolutionReason: "la persona aprueba", ExpectedVersion: 1,
	})
	if err != nil {
		t.Fatalf("Resolve approved = %v", err)
	}
	agentApproved := h.get(t, saved.MemoryID)

	h2 := newT5(t)
	saved2 := h2.saveGlobalConfirmedDecision(t, "global-person", "Decidimos usar SQLite como motor global.")
	directRes, err := h2.trustedUpdate(t, UpdateRequest{
		IdempotencyKey: "global-direct", MemoryID: saved2.MemoryID, ExpectedVersion: 1,
		Content: ptr("Decidimos usar PostgreSQL como motor global."), ScopeComponent: ptr("api"),
	})
	if err != nil {
		t.Fatalf("trusted Update = %v", err)
	}
	direct := h2.get(t, saved2.MemoryID)
	if !reflect.DeepEqual(storedRowOf(agentApproved), storedRowOf(direct)) {
		t.Errorf("global stored row differs:\n approved %+v\n direct   %+v", storedRowOf(agentApproved), storedRowOf(direct))
	}
	if res.DecisionConfirmation != directRes.DecisionConfirmation || res.ProvenanceLevel != directRes.ProvenanceLevel ||
		res.Authority != directRes.Authority {
		t.Errorf("resolve result = %q/%q/%q, direct = %q/%q/%q", res.DecisionConfirmation, res.ProvenanceLevel,
			res.Authority, directRes.DecisionConfirmation, directRes.ProvenanceLevel, directRes.Authority)
	}
}

// E4T1c rework item 3: a mixed agent request with a protected field plus
// evidence on a confirmed decision writes nothing, and the response or the
// case says the evidence was not applied.
func TestE4MixedAgentProposalReportsUnappliedEvidence(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.confirmedDecision(t, "mixed-evidence", "Decidimos usar SQLite como motor.", folder)
	before := h.get(t, saved.MemoryID)
	beforeCounts := fullStoreCounts(t, h.dbPath)
	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "mixed-evidence-update",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("Decidimos usar PostgreSQL como motor."),
		Evidence:        []EvidenceInput{reportEvidence("informe de soporte del cambio")},
	})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	after := h.get(t, saved.MemoryID)
	if after.Version != 1 || after.Content != before.Content || len(after.Evidence) != len(before.Evidence) {
		t.Errorf("memory changed by the mixed proposal: version %d content %q evidence %d",
			after.Version, after.Content, len(after.Evidence))
	}
	afterCounts := fullStoreCounts(t, h.dbPath)
	if afterCounts["evidence"] != beforeCounts["evidence"] || afterCounts["memory_versions"] != beforeCounts["memory_versions"] {
		t.Errorf("counts before %v after %v, want no evidence and no version written", beforeCounts, afterCounts)
	}
	// The case must say the evidence was not applied: either the proposed
	// fields name it as not applied, or the response reports it.
	pending, err := h.trustedPending(t, PendingRequest{ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	entry, ok := pendingCaseOfCause(t, pending, domain.CaseCauseConfirmedDecisionChange)
	if !ok {
		t.Fatalf("Pending = %+v, want the proposal case", pending.Cases)
	}
	if !strings.Contains(entry.ProposedChange, "not_applied") && len(res.SecretMarkers) == 0 &&
		!strings.Contains(strings.Join(entry.ProposedFields, ","), "evidence") &&
		!res.EvidenceNotApplied {
		t.Errorf("neither the case (%q, fields %v) nor the response reports the unapplied evidence",
			entry.ProposedChange, entry.ProposedFields)
	}
	if !strings.Contains(entry.ProposedChange, "evidence") && !res.EvidenceNotApplied {
		t.Errorf("case proposed_change = %q, response EvidenceNotApplied = %v, want the unapplied evidence reported",
			entry.ProposedChange, res.EvidenceNotApplied)
	}
}

// E4T1c rework item 4: a proposed content holding a fake secret built at run
// time is stored masked, its JSON stays valid and approval applies the masked
// text.
func TestE4ProposedSecretStaysValidJSONAndAppliesMasked(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.confirmedDecision(t, "secret-json", "Decidimos usar SQLite como motor.", folder)
	secret := fakeSecrets()[port.SecretPassword]
	content := "Decidimos usar SQLite con password = " + secret + " como motor."
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "secret-json-propose",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         &content,
	}); err != nil {
		t.Fatalf("agent Update = %v", err)
	}
	pending, err := h.trustedPending(t, PendingRequest{ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	entry, ok := pendingCaseOfCause(t, pending, domain.CaseCauseConfirmedDecisionChange)
	if !ok {
		t.Fatalf("Pending = %+v, want the proposal case", pending.Cases)
	}
	if strings.Contains(entry.ProposedChange, secret) {
		t.Errorf("proposed_change carries the secret value: %q", entry.ProposedChange)
	}
	var decoded map[string]string
	if err := json.Unmarshal([]byte(entry.ProposedChange), &decoded); err != nil {
		t.Fatalf("proposed_change is not valid JSON after filtering (%v): %q", err, entry.ProposedChange)
	}
	if !strings.Contains(decoded["content"], "[secret:password]") {
		t.Errorf("decoded content = %q, want the typed secret marker", decoded["content"])
	}
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey: "secret-json-approve", CaseID: entry.CaseID,
		Resolution: domain.CaseResolutionApproved, ResolutionReason: "la persona aprueba", ExpectedVersion: 1,
	}); err != nil {
		t.Fatalf("Resolve approved = %v", err)
	}
	after := h.get(t, saved.MemoryID)
	if after.Version != 2 || !strings.Contains(after.Content, "[secret:password]") || strings.Contains(after.Content, secret) {
		t.Errorf("approved content = %q, want the masked text applied", after.Content)
	}
	assertSecretAbsentFromStore(t, h.dbPath, secret)
}

// saveGlobalConfirmedDecision stores a global decision through the trusted
// client and confirms its version, so it is a global confirmed decision.
func (h *t5) saveGlobalConfirmedDecision(t *testing.T, key, content string) SaveResult {
	t.Helper()
	req := completeSave(key, content, "")
	req.Scope = domain.ScopeGlobal
	req.Path = ""
	req.MemoryType = domain.MemoryTypeDecision
	saved, err := h.trustedSave(t, req)
	if err != nil {
		t.Fatalf("trusted Save(global decision) = %v", err)
	}
	if saved.DecisionConfirmation != domain.DecisionConfirmed {
		t.Fatalf("global decision confirmation = %q, want confirmed", saved.DecisionConfirmation)
	}
	return saved
}
