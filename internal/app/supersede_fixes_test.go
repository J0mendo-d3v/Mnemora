package app

import (
	"errors"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// Item 1: an agent superseding an unconfirmed memory with the content of a new
// complete decision must work against the real SQLite store: the case is
// inserted after the memory and its version exist, and the answer reports the
// open unconfirmed_decision case.
func TestE4FixSupersedeWithNewDecisionContentCreatesCaseAfterMemory(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	old, err := h.agentSave(t, completeSave("fix1-old", "El motor de base de datos es SQLite.", folder))
	if err != nil {
		t.Fatalf("Save old = %v", err)
	}
	req := supersedeNewContent("fix1-sup", old.MemoryID, 1, "Decidimos usar PostgreSQL como motor.")
	req.MemoryType = domain.MemoryTypeDecision
	res, err := h.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("Supersede with new decision = %v", err)
	}
	if res.PendingCaseID.IsEmpty() {
		t.Error("PendingCaseID is empty, want the opened unconfirmed_decision case")
	}
	gotNew := h.get(t, res.MemoryID)
	if gotNew.MemoryType != domain.MemoryTypeDecision || gotNew.DecisionConfirmation != domain.DecisionPending {
		t.Errorf("new memory = type %q confirmation %q, want decision/pending", gotNew.MemoryType, gotNew.DecisionConfirmation)
	}
	if len(gotNew.OpenCases) != 1 || gotNew.OpenCases[0].CaseID != res.PendingCaseID ||
		gotNew.OpenCases[0].CauseCode != domain.CaseCauseUnconfirmedDecision {
		t.Errorf("new OpenCases = %+v, want the unconfirmed_decision case %q", gotNew.OpenCases, res.PendingCaseID)
	}
	pending, err := h.agentPending(t, PendingRequest{ProjectID: old.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	if len(pending.Cases) != 1 || pending.Cases[0].CaseID != res.PendingCaseID ||
		pending.Cases[0].MemoryID != res.MemoryID || pending.Cases[0].ProposedForVersion != 1 {
		t.Errorf("Pending = %+v, want one case on the new memory v1", pending.Cases)
	}
	if gotOld := h.get(t, old.MemoryID); gotOld.Status != domain.StatusSuperseded || gotOld.ValidUntil == nil {
		t.Errorf("old memory = status %q valid_until %v, want superseded", gotOld.Status, gotOld.ValidUntil)
	}
}

// Item 2: an existing replacement whose valid_from is in the future (not yet
// started) is a valid replacement; the old memory ends at that valid_from.
func TestE4FixSupersedeAllowsScheduledExistingReplacement(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	old, err := h.agentSave(t, completeSave("fix2-old", "El motor de base de datos es SQLite.", folder))
	if err != nil {
		t.Fatalf("Save old = %v", err)
	}
	future := time.Now().UTC().Add(48 * time.Hour)
	replReq := completeSave("fix2-new", "El motor de base de datos es PostgreSQL.", folder)
	replReq.ValidFrom = &future
	repl, err := h.agentSave(t, replReq)
	if err != nil {
		t.Fatalf("Save future replacement = %v", err)
	}
	res, err := h.agentSupersede(t, SupersedeRequest{
		IdempotencyKey:  "fix2-sup",
		MemoryID:        old.MemoryID,
		ExpectedVersion: 1,
		ReplacementID:   repl.MemoryID,
	})
	if err != nil {
		t.Fatalf("Supersede with scheduled replacement = %v", err)
	}
	if res.Status != domain.StatusSuperseded || res.ValidUntil == nil || !res.ValidUntil.Equal(future) {
		t.Errorf("result = status %q valid_until %v, want superseded until %v", res.Status, res.ValidUntil, future)
	}
	gotOld := h.get(t, old.MemoryID)
	if gotOld.ValidUntil == nil || !gotOld.ValidUntil.Equal(future) {
		t.Errorf("old ValidUntil = %v, want the replacement valid_from %v", gotOld.ValidUntil, future)
	}
	if gotNew := h.get(t, repl.MemoryID); gotNew.Status != domain.StatusActive || gotNew.Version != 1 {
		t.Errorf("replacement = status %q version %d, want untouched active v1", gotNew.Status, gotNew.Version)
	}

	// An existing replacement that already ended (valid_until passed) is still
	// refused as version_conflict and writes nothing.
	h2 := newT5(t)
	old2, err := h2.agentSave(t, completeSave("fix2b-old", "El motor de base de datos es SQLite.", h2.folder(t, "notes")))
	if err != nil {
		t.Fatalf("Save old2 = %v", err)
	}
	now := time.Now().UTC()
	endedReq := completeSave("fix2b-new", "El motor de base de datos es PostgreSQL.", h2.folder(t, "notes"))
	from := now.Add(-2 * time.Hour)
	until := now.Add(-time.Hour)
	endedReq.ValidFrom = &from
	endedReq.ValidUntil = &until
	ended, err := h2.agentSave(t, endedReq)
	if err != nil {
		t.Fatalf("Save ended replacement = %v", err)
	}
	before := fullStoreCounts(t, h2.dbPath)
	_, err = h2.agentSupersede(t, SupersedeRequest{
		IdempotencyKey:  "fix2b-sup",
		MemoryID:        old2.MemoryID,
		ExpectedVersion: 1,
		ReplacementID:   ended.MemoryID,
	})
	requireCode(t, err, domain.CodeVersionConflict, "replacement_id")
	if after := fullStoreCounts(t, h2.dbPath); !equalCounts(after, before) {
		t.Errorf("refused supersede changed the store: %v -> %v", before, after)
	}
}

// Item 3: an agent superseding an unconfirmed GLOBAL memory with new content
// would create a new global memory without user approval; it is forbidden on
// scope and writes nothing. An agent with an already-global replacement_id
// stays allowed, and a person through the trusted entry stays allowed and
// records the same confirm_global confirmation a trusted global save records.
func TestE4FixSupersedeGlobalAuthority(t *testing.T) {
	h := newT5(t)
	// An unconfirmed global decision: trusted save with cited provenance opens
	// the unconfirmed_decision case and leaves it global.
	req := completeSave("fix3-global", "Decidimos usar SQLite como motor.", h.folder(t, "notes"))
	req.Scope = domain.ScopeGlobal
	req.MemoryType = domain.MemoryTypeDecision
	req.ProvenanceLevel = domain.ProvenanceCited
	global, err := h.trustedSave(t, req)
	if err != nil {
		t.Fatalf("trusted Save global cited = %v", err)
	}
	got := h.get(t, global.MemoryID)
	if got.Scope != domain.ScopeGlobal || got.DecisionConfirmation != domain.DecisionPending {
		t.Fatalf("fixture = scope %q confirmation %q, want global pending", got.Scope, got.DecisionConfirmation)
	}

	before := fullStoreCounts(t, h.dbPath)
	agentReq := supersedeNewContent("fix3-agent-new", global.MemoryID, 1, "Decidimos usar PostgreSQL como motor.")
	_, err = h.agentSupersede(t, agentReq)
	requireCode(t, err, domain.CodeForbidden, "scope")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("forbidden global supersede wrote: %v -> %v", before, after)
	}
	assertNoIdempotencyKey(t, h.dbPath, "fix3-agent-new")

	// An agent with an already-global replacement_id stays allowed.
	replReq := completeSave("fix3-repl", "Decidimos usar PostgreSQL como motor.", h.folder(t, "notes"))
	replReq.Scope = domain.ScopeGlobal
	replReq.MemoryType = domain.MemoryTypeDecision
	repl, err := h.trustedSave(t, replReq)
	if err != nil {
		t.Fatalf("trusted Save global replacement = %v", err)
	}
	res, err := h.agentSupersede(t, SupersedeRequest{
		IdempotencyKey:  "fix3-agent-existing",
		MemoryID:        global.MemoryID,
		ExpectedVersion: 1,
		ReplacementID:   repl.MemoryID,
	})
	if err != nil {
		t.Fatalf("agent Supersede with existing global replacement = %v", err)
	}
	if res.Status != domain.StatusSuperseded {
		t.Errorf("result Status = %q, want superseded", res.Status)
	}
	if gotOld := h.get(t, global.MemoryID); gotOld.Status != domain.StatusSuperseded || gotOld.ValidUntil == nil {
		t.Errorf("old global = status %q valid_until %v, want superseded", gotOld.Status, gotOld.ValidUntil)
	}

	// A person through the trusted entry supersedes an unconfirmed global
	// memory with new content and records confirm_global on the new version.
	h2 := newT5(t)
	req2 := completeSave("fix3b-global", "Decidimos usar SQLite como motor.", h2.folder(t, "notes"))
	req2.Scope = domain.ScopeGlobal
	req2.MemoryType = domain.MemoryTypeDecision
	req2.ProvenanceLevel = domain.ProvenanceCited
	global2, err := h2.trustedSave(t, req2)
	if err != nil {
		t.Fatalf("trusted Save global cited 2 = %v", err)
	}
	personReq := SupersedeRequest{
		IdempotencyKey:  "fix3b-person",
		MemoryID:        global2.MemoryID,
		ExpectedVersion: 1,
		Content:         "Decidimos usar PostgreSQL como motor.",
		Source:          "person",
		MemoryType:      domain.MemoryTypeDecision,
		RetrievalCue:    "cuando se pregunte por el tema",
		Relevance:       "evita repetir la investigacion",
		EpistemicStatus: domain.EpistemicObservation,
	}
	res2, err := h2.trustedSupersede(t, personReq)
	if err != nil {
		t.Fatalf("trusted Supersede global = %v", err)
	}
	gotNew := h2.get(t, res2.MemoryID)
	if gotNew.Scope != domain.ScopeGlobal || !gotNew.ProjectID.IsEmpty() {
		t.Errorf("new global memory = scope %q project %q, want global with no project", gotNew.Scope, gotNew.ProjectID)
	}
	rows := confirmationsOf(t, h2.dbPath, res2.MemoryID)
	found := false
	for _, row := range rows {
		if row.Action == port.ActionConfirmGlobal && row.MemoryVersion == 1 && row.PersonID == "person-1" {
			found = true
		}
	}
	if !found {
		t.Errorf("confirmations = %+v, want a confirm_global on the new version 1", rows)
	}
}

// Observation for E4T4, not a fix: resolve approved on an open
// unconfirmed_decision case whose memory was superseded directly. The
// superseded memory keeps its version, so resolve confirms the version and
// closes the case; the memory stays superseded but becomes confirmed.
func TestE4ObserveResolveApprovedOnSupersededUnconfirmedDecision(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveDecision(t, "obs-dec", "Decidimos usar SQLite como motor.", folder)
	if saved.PendingCaseID.IsEmpty() {
		t.Fatal("fixture has no unconfirmed_decision case")
	}
	if _, err := h.agentSupersede(t, supersedeNewContent("obs-sup", saved.MemoryID, 1,
		"Decidimos usar PostgreSQL como motor.")); err != nil {
		t.Fatalf("Supersede decision = %v", err)
	}
	before := h.get(t, saved.MemoryID)
	if before.Status != domain.StatusSuperseded {
		t.Fatalf("superseded decision status = %q, want superseded", before.Status)
	}
	res, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "obs-resolve",
		CaseID:           saved.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba",
		ExpectedVersion:  1,
	})
	if err != nil {
		t.Logf("OBSERVATION: resolve approved on superseded unconfirmed decision returned error: %v", err)
		got := h.get(t, saved.MemoryID)
		t.Logf("OBSERVATION: memory after resolve = status %q confirmation %q open cases %+v",
			got.Status, got.DecisionConfirmation, got.OpenCases)
		return
	}
	got := h.get(t, saved.MemoryID)
	t.Logf("OBSERVATION: resolve succeeded: version=%d confirmation=%q status=%q valid_until=%v authority=%q",
		got.Version, got.DecisionConfirmation, got.Status, got.ValidUntil, got.Authority)
	t.Logf("OBSERVATION: resolve result = %+v", res)
	var de *domain.Error
	_ = errors.As(err, &de)
}
