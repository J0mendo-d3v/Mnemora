package app

import (
	"context"
	"os"
	"path/filepath"
	"reflect"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// openSuccessionFor builds A←B with B in force, deletes B and returns A's
// memory id and the open succession case on it.
func (h *t5) openSuccessionFor(t *testing.T, key, aContent, bContent, folder string) (domain.ID, domain.ID) {
	t.Helper()
	a := h.saveSearch(t, key+"-a", aContent, folder)
	b, err := h.agentSupersede(t, supersedeNewContent(key+"-b", a.MemoryID, 1, bContent))
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	pb := h.previewFor(t, b.MemoryID)
	if _, err := h.deleteFromPreview(t, pb, key+"-delete-b", domain.ReasonOther); err != nil {
		t.Fatalf("Delete(B) = %v", err)
	}
	cases := h.openSuccessionCases(t, a.MemoryID)
	if len(cases) != 1 {
		t.Fatalf("succession cases for A = %+v, want one", cases)
	}
	return a.MemoryID, cases[0].CaseID
}

// successionResultMatchesGet checks that the resolve response reports what get
// returns for the restored memory.
func successionResultMatchesGet(t *testing.T, res ResolveResult, got GetResult) {
	t.Helper()
	if res.MemoryID != got.MemoryID || res.Version != got.Version ||
		res.DecisionConfirmation != got.DecisionConfirmation ||
		res.ProvenanceLevel != got.ProvenanceLevel || res.Authority != got.Authority {
		t.Errorf("resolve response = memory %q v%d confirmation %q provenance %q authority %q,\n want get = memory %q v%d confirmation %q provenance %q authority %q",
			res.MemoryID, res.Version, res.DecisionConfirmation, res.ProvenanceLevel, res.Authority,
			got.MemoryID, got.Version, got.DecisionConfirmation, got.ProvenanceLevel, got.Authority)
	}
}

// T143 (§14): approving a succession case restores the previous memory with a
// NEW version that keeps content, entities and evidence, valid from the
// resolve instant, selected and confirmed, active again and found by search;
// the case closes as approved with who, reason and date.
func TestT143ApproveSuccessionRestoresPrevious(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")

	// A is an unconfirmed agent decision with an entity and evidence.
	doc := filepath.Join(folder, "decision.txt")
	if err := os.WriteFile(doc, []byte("decidimos usar SQLite como motor\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	reqA := completeSave("t143-a", "Decidimos usar SQLite como motor.", folder)
	reqA.MemoryType = domain.MemoryTypeDecision
	reqA.Entities = []EntityInput{{Name: "SQLite", Kind: "technology"}}
	reqA.Evidence = []EvidenceInput{reportEvidence("informe de la decision")}
	a, err := h.agentSave(t, reqA)
	if err != nil {
		t.Fatalf("Save(A) = %v", err)
	}
	if a.PendingCaseID.IsEmpty() || a.DecisionConfirmation != domain.DecisionPending {
		t.Fatalf("A = %+v, want an unconfirmed agent decision with its case", a)
	}
	beforeA := h.get(t, a.MemoryID)

	// B replaces A (the person supersedes so the decision is confirmed
	// directly); B is in force and is then deleted, opening succession on A.
	b, err := h.trustedSupersede(t, supersedeNewContent("t143-b", a.MemoryID, 1, "Decidimos usar PostgreSQL como motor."))
	if err != nil {
		t.Fatalf("trusted Supersede(B) = %v", err)
	}
	pb := h.previewFor(t, b.MemoryID)
	if _, err := h.deleteFromPreview(t, pb, "t143-delete-b", domain.ReasonOther); err != nil {
		t.Fatalf("Delete(B) = %v", err)
	}
	cases := h.openSuccessionCases(t, a.MemoryID)
	if len(cases) != 1 {
		t.Fatalf("succession cases for A = %+v, want one", cases)
	}
	caseID := cases[0].CaseID

	beforeResolve := time.Now().UTC()
	approved, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t143-approve",
		CaseID:           caseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona restaura la anterior",
	})
	if err != nil {
		t.Fatalf("Resolve(approved succession) = %v", err)
	}
	if approved.Status != domain.CaseStatusClosed || approved.Resolution != domain.CaseResolutionApproved ||
		approved.MemoryID != a.MemoryID {
		t.Errorf("resolve result = %+v, want closed approved on A %q", approved, a.MemoryID)
	}
	closed := readCaseRow(t, h, caseID)
	if closed.Status != "closed" || closed.Resolution != string(domain.CaseResolutionApproved) {
		t.Errorf("succession case = %+v, want closed approved", closed)
	}
	if closed.ResolvedBy != string(personActor().PersonID) || closed.ResolvedAt == "" {
		t.Errorf("succession case resolver/date = %q/%q, want the person and instant", closed.ResolvedBy, closed.ResolvedAt)
	}

	// A has a NEW version keeping content, entities and evidence, valid from
	// the resolve instant, selected and confirmed.
	got := h.get(t, a.MemoryID)
	if got.Status != domain.StatusActive {
		t.Errorf("A status = %q, want active", got.Status)
	}
	if got.Version != beforeA.Version+1 {
		t.Errorf("A version = %d, want a new version %d", got.Version, beforeA.Version+1)
	}
	if got.Content != beforeA.Content {
		t.Errorf("A content = %q, want %q", got.Content, beforeA.Content)
	}
	if got.MemoryType != domain.MemoryTypeDecision {
		t.Errorf("A memory type = %q, want decision", got.MemoryType)
	}
	if !got.ValidFrom.After(beforeResolve.Add(-time.Second)) || got.ValidFrom.After(time.Now().UTC().Add(time.Second)) {
		t.Errorf("A ValidFrom = %v, want the resolve instant near %v", got.ValidFrom, beforeResolve)
	}
	if got.ValidUntil != nil {
		t.Errorf("A ValidUntil = %v, want none", got.ValidUntil)
	}
	if got.ProvenanceLevel != domain.ProvenanceSelected || got.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("A provenance/authority = %q/%q, want selected/user_confirmed", got.ProvenanceLevel, got.Authority)
	}
	if got.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("A DecisionConfirmation = %q, want confirmed", got.DecisionConfirmation)
	}
	if len(got.Entities) != 1 || got.Entities[0].Name() != "SQLite" {
		t.Errorf("A entities = %+v, want the entity kept", got.Entities)
	}
	var kept bool
	for _, ev := range got.Evidence {
		if ev.Excerpt == "informe de la decision" && ev.AddedAtVersion == got.Version {
			kept = true
		}
	}
	if !kept {
		t.Errorf("A evidence = %+v, want the evidence re-added at the new version %d", got.Evidence, got.Version)
	}
	successionResultMatchesGet(t, approved, got)

	// Found by search.
	found, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: got.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	if !containsSearchID(searchEntryIDs(found), a.MemoryID) {
		t.Errorf("search ids = %v, want A %q found", searchEntryIDs(found), a.MemoryID)
	}
}

// T144 (§14): rejecting a succession case closes it and leaves the previous
// memory superseded and exactly as it was.
func TestT144RejectSuccessionLeavesPreviousSuperseded(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	aID, caseID := h.openSuccessionFor(t, "t144",
		"El motor de base de datos es SQLite.", "El motor de base de datos es PostgreSQL.", folder)
	before := h.get(t, aID)

	rejected, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t144-reject",
		CaseID:           caseID,
		Resolution:       domain.CaseResolutionRejected,
		ResolutionReason: "la persona no la restaura",
	})
	if err != nil {
		t.Fatalf("Resolve(rejected succession) = %v", err)
	}
	if rejected.Status != domain.CaseStatusClosed || rejected.Resolution != domain.CaseResolutionRejected {
		t.Errorf("resolve result = %+v, want closed rejected", rejected)
	}
	after := h.get(t, aID)
	// The case closure itself is the only change: the memory keeps its row,
	// version, content, validity and confirmation byte-equal, with only the
	// open case list no longer naming the closed succession case.
	if !reflect.DeepEqual(stateOf(after), stateOf(before)) || after.Version != before.Version ||
		after.Content != before.Content || len(after.OpenCases) != 0 {
		t.Errorf("A changed by rejecting succession:\n before %+v\n after  %+v", before, after)
	}
	if after.Status != domain.StatusSuperseded {
		t.Errorf("A status = %q, want superseded", after.Status)
	}
}

// Succession works for every memory type, including a preliminary memory and a
// global one.
func TestApproveSuccessionForEveryMemoryTypeAndGlobal(t *testing.T) {
	for _, tc := range candidateTypes {
		t.Run(tc.name, func(t *testing.T) {
			h := newT5(t)
			folder := h.folder(t, "notes")
			reqA := completeSave("succ-type-a-"+tc.name, "El motor de base de datos es SQLite.", folder)
			reqA.MemoryType = tc.kind
			if tc.kind == "" {
				reqA.RetrievalCue = ""
			}
			a, err := h.agentSave(t, reqA)
			if err != nil {
				t.Fatalf("Save(A memory_type=%q) = %v", tc.kind, err)
			}
			b, err := h.trustedSupersede(t, supersedeNewContent("succ-type-b-"+tc.name, a.MemoryID, 1,
				"El motor de base de datos es PostgreSQL."))
			if err != nil {
				t.Fatalf("Supersede(B) = %v", err)
			}
			pb := h.previewFor(t, b.MemoryID)
			if _, err := h.deleteFromPreview(t, pb, "succ-type-del-"+tc.name, domain.ReasonOther); err != nil {
				t.Fatalf("Delete(B) = %v", err)
			}
			cases := h.openSuccessionCases(t, a.MemoryID)
			if len(cases) != 1 {
				t.Fatalf("succession cases = %+v, want one", cases)
			}
			approved, err := h.trustedResolve(t, ResolveRequest{
				IdempotencyKey:   "succ-type-approve-" + tc.name,
				CaseID:           cases[0].CaseID,
				Resolution:       domain.CaseResolutionApproved,
				ResolutionReason: "la persona restaura la anterior",
			})
			if err != nil {
				t.Fatalf("Resolve(approved) = %v", err)
			}
			got := h.get(t, a.MemoryID)
			if got.Status != domain.StatusActive && got.Status != domain.StatusPreliminary {
				t.Errorf("A status = %q, want active or preliminary as its completeness says", got.Status)
			}
			if tc.kind == "" && got.Status != domain.StatusPreliminary {
				t.Errorf("preliminary A status = %q, want preliminary", got.Status)
			}
			if tc.kind != "" && tc.kind != domain.MemoryTypeDecision && got.Status != domain.StatusActive {
				t.Errorf("A status = %q, want active", got.Status)
			}
			successionResultMatchesGet(t, approved, got)
		})
	}

	t.Run("global", func(t *testing.T) {
		h := newT5(t)
		a := h.saveGlobalConfirmedDecision(t, "succ-global-a", "Decidimos usar SQLite en todos los proyectos.")
		b, err := h.trustedSupersede(t, supersedeNewContent("succ-global-b", a.MemoryID, 1,
			"Decidimos usar PostgreSQL en todos los proyectos."))
		if err != nil {
			t.Fatalf("Supersede(B) = %v", err)
		}
		pb := h.previewFor(t, b.MemoryID)
		if _, err := h.deleteFromPreview(t, pb, "succ-global-del", domain.ReasonOther); err != nil {
			t.Fatalf("Delete(B) = %v", err)
		}
		cases := h.openSuccessionCases(t, a.MemoryID)
		if len(cases) != 1 {
			t.Fatalf("succession cases = %+v, want one", cases)
		}
		approved, err := h.trustedResolve(t, ResolveRequest{
			IdempotencyKey:   "succ-global-approve",
			CaseID:           cases[0].CaseID,
			Resolution:       domain.CaseResolutionApproved,
			ResolutionReason: "la persona restaura la global",
		})
		if err != nil {
			t.Fatalf("Resolve(approved global) = %v", err)
		}
		got := h.get(t, a.MemoryID)
		if got.Status != domain.StatusActive || got.Scope != domain.ScopeGlobal {
			t.Errorf("global A = %q %q, want active global", got.Status, got.Scope)
		}
		if got.DecisionConfirmation != domain.DecisionConfirmed {
			t.Errorf("global A DecisionConfirmation = %q, want confirmed", got.DecisionConfirmation)
		}
		successionResultMatchesGet(t, approved, got)
	})
}

// A confirmed decision A whose replacement was deleted is restored confirmed
// and active.
func TestApproveSuccessionRestoresConfirmedDecision(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.confirmedDecision(t, "succ-conf", "Decidimos usar SQLite como motor.", folder)
	b, err := h.trustedSupersede(t, supersedeNewContent("succ-conf-b", a.MemoryID, 1,
		"Decidimos usar PostgreSQL como motor."))
	if err != nil {
		t.Fatalf("Supersede(B) = %v", err)
	}
	pb := h.previewFor(t, b.MemoryID)
	if _, err := h.deleteFromPreview(t, pb, "succ-conf-del", domain.ReasonOther); err != nil {
		t.Fatalf("Delete(B) = %v", err)
	}
	cases := h.openSuccessionCases(t, a.MemoryID)
	if len(cases) != 1 {
		t.Fatalf("succession cases = %+v, want one", cases)
	}
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "succ-conf-approve",
		CaseID:           cases[0].CaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona restaura la confirmada",
	}); err != nil {
		t.Fatalf("Resolve = %v", err)
	}
	got := h.get(t, a.MemoryID)
	if got.Status != domain.StatusActive || got.DecisionConfirmation != domain.DecisionConfirmed ||
		got.ProvenanceLevel != domain.ProvenanceSelected || got.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("confirmed A restored = %+v", got)
	}
}

// A previous memory whose own valid_until already passed is restored without an
// end date.
func TestApproveSuccessionRestoredWithoutEndWhenOriginalEndPassed(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	now := time.Now().UTC()
	from := now.Add(-48 * time.Hour)
	until := now.Add(-1 * time.Hour)
	reqA := completeSave("succ-exp-a", "El motor de base de datos es SQLite.", folder)
	reqA.ValidFrom = &from
	reqA.ValidUntil = &until
	a, err := h.agentSave(t, reqA)
	if err != nil {
		t.Fatalf("Save(A) = %v", err)
	}
	// A starts two hours ago and ends in one hour; its replacement B is in
	// force now and is then deleted, opening succession on A.
	startNow := now.Add(-2 * time.Hour)
	shortEnd := now.Add(time.Hour)
	reqA2 := completeSave("succ-exp-a2", "El motor de base de datos es SQLite.", folder)
	reqA2.ValidFrom = &startNow
	reqA2.ValidUntil = &shortEnd
	a, err = h.agentSave(t, reqA2)
	if err != nil {
		t.Fatalf("Save(A2) = %v", err)
	}
	b, err := h.trustedSupersede(t, supersedeNewContent("succ-exp-b", a.MemoryID, 1,
		"El motor de base de datos es PostgreSQL."))
	if err != nil {
		t.Fatalf("Supersede(B) = %v", err)
	}
	pb := h.previewFor(t, b.MemoryID)
	if _, err := h.deleteFromPreview(t, pb, "succ-exp-del", domain.ReasonOther); err != nil {
		t.Fatalf("Delete(B) = %v", err)
	}
	cases := h.openSuccessionCases(t, a.MemoryID)
	if len(cases) != 1 {
		t.Fatalf("succession cases = %+v, want one", cases)
	}
	// Resolve after A's own end V has passed: the restored version starts now
	// and gets no end date.
	laterDeps := h.deps
	laterDeps.Clock = &fixedSearchClock{now: shortEnd.Add(time.Hour)}
	later := NewTrustedClientEntry(laterDeps)
	approved, err := later.Resolve(context.Background(), ResolveRequest{
		Actor:            personActor(),
		IdempotencyKey:   "succ-exp-approve",
		CaseID:           cases[0].CaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona restaura la anterior",
	})
	if err != nil {
		t.Fatalf("Resolve = %v", err)
	}
	if approved.Version != 2 {
		t.Errorf("restored A version = %d, want 2", approved.Version)
	}
	got := h.get(t, a.MemoryID)
	if got.ValidUntil != nil {
		t.Errorf("restored A ValidUntil = %v, want none when its original end already passed", got.ValidUntil)
	}
	if got.Status != domain.StatusActive {
		t.Errorf("restored A status = %q, want active", got.Status)
	}
}

// A verified_fact whose file evidence no longer verifies is restored and shown
// lowered as get does today.
func TestApproveSuccessionVerifiedFactLoweredWhenEvidenceNoLongerVerifies(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	doc := filepath.Join(folder, "fact.txt")
	if err := os.WriteFile(doc, []byte("el motor usa sqlite\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	reqA := completeSave("succ-vf-a", "El motor usa SQLite.", folder)
	reqA.EpistemicStatus = domain.EpistemicVerifiedFact
	reqA.Evidence = []EvidenceInput{fileExcerptEvidence("fact.txt", "abc123",
		"el motor usa sqlite", evidenceFingerprint(t, doc))}
	a, err := h.trustedSave(t, reqA)
	if err != nil {
		t.Fatalf("trusted Save(A) = %v", err)
	}
	if got := h.get(t, a.MemoryID); got.EpistemicStatus != domain.EpistemicVerifiedFact {
		t.Fatalf("A epistemic before = %q, want verified_fact", got.EpistemicStatus)
	}
	b, err := h.trustedSupersede(t, supersedeNewContent("succ-vf-b", a.MemoryID, 1,
		"El motor usa PostgreSQL."))
	if err != nil {
		t.Fatalf("Supersede(B) = %v", err)
	}
	pb := h.previewFor(t, b.MemoryID)
	if _, err := h.deleteFromPreview(t, pb, "succ-vf-del", domain.ReasonOther); err != nil {
		t.Fatalf("Delete(B) = %v", err)
	}
	// The evidence file changes after the memory was written, so it no longer
	// verifies when A is restored.
	if err := os.WriteFile(doc, []byte("otra cosa distinta\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	cases := h.openSuccessionCases(t, a.MemoryID)
	if len(cases) != 1 {
		t.Fatalf("succession cases = %+v, want one", cases)
	}
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "succ-vf-approve",
		CaseID:           cases[0].CaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona restaura la anterior",
	}); err != nil {
		t.Fatalf("Resolve = %v", err)
	}
	got := h.get(t, a.MemoryID)
	if got.EpistemicStatus != domain.EpistemicObservation {
		t.Errorf("restored A epistemic = %q, want observation when its evidence no longer verifies", got.EpistemicStatus)
	}
	var shown bool
	for _, ev := range got.Evidence {
		if ev.Excerpt == "el motor usa sqlite" && ev.AddedAtVersion == got.Version {
			shown = true
		}
	}
	if !shown {
		t.Errorf("restored A evidence = %+v, want the original evidence still shown by get at the new version", got.Evidence)
	}
}

// Only a person through the trusted entry resolves a succession case: an agent
// gets forbidden and nothing changes.
func TestResolveSuccessionAgentForbidden(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	aID, caseID := h.openSuccessionFor(t, "succ-agent",
		"El motor de base de datos es SQLite.", "El motor de base de datos es PostgreSQL.", folder)
	before := h.get(t, aID)

	_, err := h.agentResolve(t, ResolveRequest{
		IdempotencyKey:   "succ-agent-approve",
		CaseID:           caseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "el agente intenta restaurar",
	})
	requireCode(t, err, domain.CodeForbidden, "case_id")
	if after := h.get(t, aID); !reflect.DeepEqual(after, before) {
		t.Errorf("A changed by a forbidden agent resolve:\n before %+v\n after  %+v", before, after)
	}
}

// A wrong expected_version is version_conflict and the case stays open.
func TestResolveSuccessionWrongExpectedVersionConflicts(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	aID, caseID := h.openSuccessionFor(t, "succ-ver",
		"El motor de base de datos es SQLite.", "El motor de base de datos es PostgreSQL.", folder)
	got := h.get(t, aID)

	_, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "succ-ver-approve",
		CaseID:           caseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona restaura la anterior",
		ExpectedVersion:  got.Version + 5,
	})
	requireCode(t, err, domain.CodeVersionConflict, "expected_version")
	if row := readCaseRow(t, h, caseID); row.Status != "open" {
		t.Errorf("succession case after conflict = %+v, want open", row)
	}
}

// A previous memory that was replaced meanwhile by another living memory cannot
// be restored: version_conflict on memory_id and the case stays open.
func TestResolveSuccessionWhenPreviousReplacedMeanwhileConflicts(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	aID, caseID := h.openSuccessionFor(t, "succ-meanwhile",
		"El motor de base de datos es SQLite.", "El motor de base de datos es PostgreSQL.", folder)

	// A new living memory supersedes A while the succession case is open.
	// A is superseded, so build the state directly: a new memory with a
	// supersedes relation to A.
	reqC := completeSave("succ-meanwhile-c", "El motor de base de datos es MySQL.", folder)
	c, err := h.agentSave(t, reqC)
	if err != nil {
		t.Fatalf("Save(C) = %v", err)
	}
	if _, err := h.trustedSupersede(t, SupersedeRequest{
		IdempotencyKey:  "succ-meanwhile-replace",
		MemoryID:        aID,
		ExpectedVersion: 1,
		ReplacementID:   c.MemoryID,
	}); err != nil {
		// A is superseded so supersede may refuse it; seed the incoming
		// relation directly through the store to model a living replacement.
		if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			return tx.InsertRelation(ctx, port.RelationRecord{
				ID: h.deps.IDs.NewID(), Version: 1, Actor: agentActor(), CreatedAt: time.Now().UTC(),
				RelationType: domain.RelationTypeSupersedes,
				FromMemoryID: c.MemoryID, ToMemoryID: aID,
			})
		}); err != nil {
			t.Fatalf("seed supersedes relation: %v", err)
		}
	}
	before := h.get(t, aID)

	_, err = h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "succ-meanwhile-approve",
		CaseID:           caseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona restaura la anterior",
	})
	requireCode(t, err, domain.CodeVersionConflict, "memory_id")
	if row := readCaseRow(t, h, caseID); row.Status != "open" {
		t.Errorf("succession case after conflict = %+v, want open", row)
	}
	if after := h.get(t, aID); !reflect.DeepEqual(after, before) {
		t.Errorf("A changed by a conflicting succession resolve:\n before %+v\n after  %+v", before, after)
	}
}

// The same key and request answers the same result; the second call writes
// nothing new.
func TestResolveSuccessionIdempotentReplay(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	aID, caseID := h.openSuccessionFor(t, "succ-replay",
		"El motor de base de datos es SQLite.", "El motor de base de datos es PostgreSQL.", folder)
	req := ResolveRequest{
		IdempotencyKey:   "succ-replay-approve",
		CaseID:           caseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona restaura la anterior",
	}
	first, err := h.trustedResolve(t, req)
	if err != nil {
		t.Fatalf("first Resolve = %v", err)
	}
	afterFirst := h.get(t, aID)
	second, err := h.trustedResolve(t, req)
	if err != nil {
		t.Fatalf("replay Resolve = %v", err)
	}
	if !reflect.DeepEqual(second, first) {
		t.Errorf("replay result = %+v, want %+v", second, first)
	}
	if after := h.get(t, aID); !reflect.DeepEqual(after, afterFirst) {
		t.Errorf("replay changed A:\n before %+v\n after  %+v", afterFirst, after)
	}
}

// Two concurrent approvals of the same succession case: one wins, the other is
// refused, and A receives exactly one new version.
func TestResolveSuccessionConcurrentApprovalsOneWins(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	aID, caseID := h.openSuccessionFor(t, "succ-race",
		"El motor de base de datos es SQLite.", "El motor de base de datos es PostgreSQL.", folder)
	type outcome struct {
		res ResolveResult
		err error
	}
	results := make(chan outcome, 2)
	start := make(chan struct{})
	for _, key := range []string{"succ-race-resolve-a", "succ-race-resolve-b"} {
		key := key
		go func() {
			<-start
			res, err := h.trusted.Resolve(context.Background(), ResolveRequest{
				Actor:            personActor(),
				IdempotencyKey:   key,
				CaseID:           caseID,
				Resolution:       domain.CaseResolutionApproved,
				ResolutionReason: "la persona restaura la anterior",
			})
			results <- outcome{res: res, err: err}
		}()
	}
	close(start)
	var wins, losses int
	for i := 0; i < 2; i++ {
		o := <-results
		switch {
		case o.err == nil:
			wins++
		case domain.IsCode(o.err, domain.CodeVersionConflict) || domain.IsCode(o.err, domain.CodeInvalidInput):
			losses++
		default:
			t.Errorf("concurrent succession approval error = %v, want nil or a refusal", o.err)
		}
	}
	if wins != 1 || losses != 1 {
		t.Fatalf("wins = %d losses = %d, want exactly one winner and one refusal", wins, losses)
	}
	if got := h.get(t, aID); got.Version != 2 {
		t.Errorf("A version = %d, want exactly one new version (2)", got.Version)
	}
}

// After being restored, A can be superseded and deleted again, and as_of today
// returns it.
func TestRestoredSuccessionMemoryCanBeReplacedDeletedAndFoundByAsOf(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	aID, caseID := h.openSuccessionFor(t, "succ-again",
		"El motor de base de datos es SQLite.", "El motor de base de datos es PostgreSQL.", folder)
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "succ-again-approve",
		CaseID:           caseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona restaura la anterior",
	}); err != nil {
		t.Fatalf("Resolve = %v", err)
	}
	restored := h.get(t, aID)

	// as_of today returns it.
	today := time.Now().UTC()
	asOf, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: restored.ProjectID, AsOf: &today})
	if err != nil {
		t.Fatalf("Search(as_of today) = %v", err)
	}
	if !containsSearchID(searchEntryIDs(asOf), aID) {
		t.Errorf("as_of today ids = %v, want A %q", searchEntryIDs(asOf), aID)
	}

	// Known limit (§14): as_of for a date before the restoration does not
	// return A, while history shows its original dates. The restored version
	// started at the resolve instant, so an earlier as_of sees it not yet
	// valid; the immutable earlier version keeps its original dates in history.
	beforeRestore := restored.ValidFrom.Add(-time.Hour)
	early, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: restored.ProjectID, AsOf: &beforeRestore})
	if err != nil {
		t.Fatalf("Search(as_of before restoration) = %v", err)
	}
	if containsSearchID(searchEntryIDs(early), aID) {
		t.Errorf("as_of before restoration ids = %v, want A %q absent (known limit)", searchEntryIDs(early), aID)
	}
	hist := h.history(t, aID)
	if len(hist.Versions) != 2 {
		t.Fatalf("history versions = %d, want 2", len(hist.Versions))
	}
	if hist.Versions[0].ValidFrom.IsZero() || hist.Versions[0].ValidFrom.Equal(restored.ValidFrom) {
		t.Errorf("history original valid_from = %v, want its original date", hist.Versions[0].ValidFrom)
	}

	// A can be superseded again, and the new replacement deleted again opening
	// a fresh succession case.
	c, err := h.agentSupersede(t, supersedeNewContent("succ-again-c", aID, restored.Version,
		"El motor de base de datos es MySQL."))
	if err != nil {
		t.Fatalf("Supersede(restored A) = %v", err)
	}
	pc := h.previewFor(t, c.MemoryID)
	if _, err := h.deleteFromPreview(t, pc, "succ-again-del", domain.ReasonOther); err != nil {
		t.Fatalf("Delete(C) = %v", err)
	}
	if cases := h.openSuccessionCases(t, aID); len(cases) != 1 {
		t.Errorf("succession cases after replacing and deleting again = %+v, want one", cases)
	}
	// And A can be deleted itself.
	pa := h.previewFor(t, aID)
	if _, err := h.deleteFromPreview(t, pa, "succ-again-del-a", domain.ReasonOther); err != nil {
		t.Fatalf("Delete(A) = %v", err)
	}
	if _, err := h.getAs(t, aID, false); !domain.IsCode(err, domain.CodeNotFound) {
		t.Errorf("get of deleted A err = %v, want not_found", err)
	}
}
