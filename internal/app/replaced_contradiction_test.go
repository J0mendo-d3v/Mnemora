package app

import (
	"context"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// T91 (§5): replacing one of the two memories of an open contradiction does
// not close the case by itself. Only resolve closes it, with the reason, who
// resolved it and the date, and the closure is visible in history of both
// memories.
func TestT91ReplacementDoesNotCloseContradictionAndResolveReplacedRecordsWho(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	first := h.saveSearch(t, "t91-first", "El motor de base de datos es SQLite.", folder)
	second := h.saveSearch(t, "t91-second", "El motor de base de datos no es SQLite.", folder)
	linked, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t91-link",
		FromMemoryID:   first.MemoryID,
		ToMemoryID:     second.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "una dice que si y la otra que no",
	})
	if err != nil {
		t.Fatalf("Link = %v", err)
	}

	// The first memory is replaced by a new one of the same project.
	sup, err := h.trustedSupersede(t, supersedeNewContent("t91-supersede",
		first.MemoryID, 1, "El motor de base de datos es PostgreSQL."))
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	if sup.MemoryID.IsEmpty() {
		t.Fatal("Supersede returned no replacement memory id")
	}

	// The replacement alone closes nothing: the contradiction stays open and
	// both memories keep showing it.
	pending := pendingContradictions(t, h, first.ProjectID)
	if len(pending) != 1 || pending[0].CaseID != linked.CaseID {
		t.Fatalf("Pending after replacement = %+v, want the contradiction case %q still open", pending, linked.CaseID)
	}
	for _, id := range []domain.ID{first.MemoryID, second.MemoryID} {
		got := h.get(t, id)
		if len(got.Contradictions) != 1 || got.Contradictions[0].CaseID != linked.CaseID {
			t.Errorf("get(%q) Contradictions = %+v, want the case still open", id, got.Contradictions)
		}
		hist := h.history(t, id)
		found := false
		for _, c := range hist.Cases {
			if c.CaseID == linked.CaseID {
				found = true
				if c.Status != domain.CaseStatusOpen || c.Resolution != "" {
					t.Errorf("history(%q) case = %+v, want still open after replacement", id, c)
				}
			}
		}
		if !found {
			t.Errorf("history(%q) Cases = %+v, want the contradiction case", id, hist.Cases)
		}
	}

	// The user resolves it as replaced with a reason: the closure records who,
	// why and when, and history of both memories shows it.
	reason := "la memoria nueva reemplaza a la primera"
	res, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t91-resolve",
		CaseID:           linked.CaseID,
		Resolution:       domain.CaseResolutionReplaced,
		ResolutionReason: reason,
	})
	if err != nil {
		t.Fatalf("Resolve(replaced) = %v", err)
	}
	if res.Status != domain.CaseStatusClosed || res.Resolution != domain.CaseResolutionReplaced ||
		res.ResolutionReason != reason || res.ResolvedBy != personActor() || res.ResolvedAt.IsZero() {
		t.Errorf("Resolve result = %+v, want closed/replaced with reason, person and date", res)
	}
	for _, id := range []domain.ID{first.MemoryID, second.MemoryID} {
		hist := h.history(t, id)
		var closed *CaseEntry
		for i := range hist.Cases {
			if hist.Cases[i].CaseID == linked.CaseID {
				closed = &hist.Cases[i]
			}
		}
		if closed == nil {
			t.Fatalf("history(%q) Cases = %+v, want the closed contradiction case", id, hist.Cases)
		}
		if closed.Status != domain.CaseStatusClosed || closed.Resolution != domain.CaseResolutionReplaced ||
			closed.ResolutionReason != reason || closed.ResolvedBy != personActor() ||
			closed.ResolvedAt == nil || closed.ResolvedAt.IsZero() {
			t.Errorf("history(%q) closed case = %+v, want who, reason and date recorded", id, *closed)
		}
	}
	if got := pendingContradictions(t, h, first.ProjectID); len(got) != 0 {
		t.Errorf("Pending after resolve = %+v, want no open contradiction", got)
	}
}

// T110 (§5): an agent cannot resolve a contradiction in which a confirmed
// decision took part, even after that decision was replaced by a new memory.
// The case stays open and nothing is written; the person can still resolve it.
func TestT110AgentForbiddenForContradictionWithReplacedConfirmedDecision(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	decision := h.confirmedDecision(t, "t110", "Decidimos usar SQLite como motor.", folder)
	other := h.saveSearch(t, "t110-other", "El motor de base de datos no es SQLite.", folder)
	linked, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t110-link",
		FromMemoryID:   decision.MemoryID,
		ToMemoryID:     other.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "la decision y la otra memoria se contradicen",
	})
	if err != nil {
		t.Fatalf("Link = %v", err)
	}

	// The person replaces the confirmed decision with new content, so the
	// decision that took part in the contradiction is now superseded.
	sup, err := h.trustedSupersede(t, supersedeNewContent("t110-supersede",
		decision.MemoryID, 1, "Decidimos usar PostgreSQL como motor."))
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	replaced := h.get(t, decision.MemoryID)
	if replaced.Status != domain.StatusSuperseded || replaced.ValidUntil == nil {
		t.Fatalf("replaced decision = status %q valid_until %v, want superseded", replaced.Status, replaced.ValidUntil)
	}

	before := fullStoreCounts(t, h.dbPath)
	for _, resolution := range []domain.CaseResolution{
		domain.CaseResolutionDissolved, domain.CaseResolutionReplaced, domain.CaseResolutionCorrected,
	} {
		_, err := h.agentResolve(t, ResolveRequest{
			IdempotencyKey:   "t110-agent-" + string(resolution),
			CaseID:           linked.CaseID,
			Resolution:       resolution,
			ResolutionReason: "el agente intenta cerrarlo tras el reemplazo",
		})
		requireCode(t, err, domain.CodeForbidden, "case_id")
		if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
			t.Errorf("forbidden resolve %q changed the store: %v -> %v", resolution, before, after)
		}
	}
	pending := pendingContradictions(t, h, decision.ProjectID)
	if len(pending) != 1 || pending[0].CaseID != linked.CaseID {
		t.Errorf("Pending after forbidden attempts = %+v, want the case still open", pending)
	}
	// The replacement itself did not close the case either.
	for _, id := range []domain.ID{decision.MemoryID, other.MemoryID} {
		if got := h.get(t, id); len(got.Contradictions) != 1 || got.Contradictions[0].CaseID != linked.CaseID {
			t.Errorf("get(%q) Contradictions = %+v, want the case still open", id, got.Contradictions)
		}
	}

	// The person can resolve it and the closure names the person, the reason
	// and the date.
	res, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t110-person",
		CaseID:           linked.CaseID,
		Resolution:       domain.CaseResolutionReplaced,
		ResolutionReason: "la memoria nueva reemplaza a la decision",
	})
	if err != nil {
		t.Fatalf("person Resolve = %v", err)
	}
	if res.Resolution != domain.CaseResolutionReplaced || res.ResolvedBy != personActor() || res.ResolvedAt.IsZero() {
		t.Errorf("person Resolve result = %+v, want replaced by the person with a date", res)
	}
	if sup.MemoryID.IsEmpty() {
		t.Error("the replacement memory id is empty")
	}
}

// T105 (§14): no process operation deletes a memory or a version. Expiry,
// replacement, a rejected proposal and agent operations leave the count of
// memories and versions never lower and history stays readable.
func TestT105NoProcessOperationDeletesMemoryOrVersion(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	db := openRawDB(t, h.dbPath)
	countMemories := func() int {
		t.Helper()
		return countRows(t, db, "memories")
	}
	countVersions := func() int {
		t.Helper()
		return countRows(t, db, "memory_versions")
	}
	checkNeverDecreases := func(step string, memories, versions int) (int, int) {
		t.Helper()
		nowMemories := countMemories()
		nowVersions := countVersions()
		if nowMemories < memories {
			t.Errorf("step %q lowered memories: %d -> %d", step, memories, nowMemories)
		}
		if nowVersions < versions {
			t.Errorf("step %q lowered memory_versions: %d -> %d", step, versions, nowVersions)
		}
		return nowMemories, nowVersions
	}

	// A memory with a known expiry date and a confirmed decision.
	until := time.Now().UTC().Add(2 * time.Hour)
	expiringReq := completeSave("t105-expiring", "El motor de base de datos es SQLite.", folder)
	expiringReq.ValidUntil = &until
	expiring, err := h.agentSave(t, expiringReq)
	if err != nil {
		t.Fatalf("Save(expiring) = %v", err)
	}
	decision := h.confirmedDecision(t, "t105-decision", "Decidimos usar SQLite como motor.", folder)
	memories, versions := checkNeverDecreases("seed", 0, 0)
	recorded := map[domain.ID]int{expiring.MemoryID: 1, decision.MemoryID: 1}

	// (a) Expiry: past the valid_until the default search no longer returns
	// the memory, but nothing is deleted and its history is intact.
	laterDeps := h.deps
	laterDeps.Clock = &fixedSearchClock{now: until.Add(time.Hour)}
	laterEntry := NewTrustedClientEntry(laterDeps)
	found, err := laterEntry.Search(context.Background(), SearchRequest{
		Actor: personActor(), Query: "motor", ProjectID: expiring.ProjectID,
	})
	if err != nil {
		t.Fatalf("Search after expiry = %v", err)
	}
	if containsSearchID(searchEntryIDs(found), expiring.MemoryID) {
		t.Errorf("search after expiry returned the expired memory; ids = %v", searchEntryIDs(found))
	}
	memories, versions = checkNeverDecreases("expiry", memories, versions)
	if hist := h.history(t, expiring.MemoryID); len(hist.Versions) != 1 {
		t.Errorf("history after expiry = %d versions, want 1", len(hist.Versions))
	}

	// (b) Replacement of the confirmed decision by the person.
	sup, err := h.trustedSupersede(t, supersedeNewContent("t105-replace",
		decision.MemoryID, 1, "Decidimos usar PostgreSQL como motor."))
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	recorded[sup.MemoryID] = 1
	memories, versions = checkNeverDecreases("replacement", memories, versions)
	for id, want := range recorded {
		hist := h.history(t, id)
		if len(hist.Versions) < want {
			t.Errorf("history(%q) = %d versions after replacement, want at least %d", id, len(hist.Versions), want)
		}
	}

	// (c) A rejected replacement proposal on the confirmed decision.
	other := h.confirmedDecision(t, "t105-decision-2", "Decidimos usar MariaDB como motor.", folder)
	recorded[other.MemoryID] = 1
	proposalReq := supersedeNewContent("t105-propose",
		other.MemoryID, 1, "Decidimos usar Oracle como motor.")
	proposalReq.MemoryType = domain.MemoryTypeDecision
	proposal, err := h.agentSupersede(t, proposalReq)
	if err != nil {
		t.Fatalf("propose replacement = %v", err)
	}
	recorded[proposal.MemoryID] = 1
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t105-reject",
		CaseID:           proposal.PendingCaseID,
		Resolution:       domain.CaseResolutionRejected,
		ResolutionReason: "la persona lo rechaza",
	}); err != nil {
		t.Fatalf("reject proposal = %v", err)
	}
	memories, versions = checkNeverDecreases("rejected proposal", memories, versions)
	if got := h.get(t, proposal.MemoryID); got.ProposalState != domain.ProposalRejected {
		t.Errorf("rejected candidate proposal_state = %q, want rejected", got.ProposalState)
	}

	// (d) Agent operations around the memories.
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t105-agent-update",
		MemoryID:        expiring.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("El motor de base de datos es SQLite en WAL."),
	}); err != nil {
		t.Fatalf("agent Update = %v", err)
	}
	recorded[expiring.MemoryID] = 2
	if _, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t105-link",
		FromMemoryID:   expiring.MemoryID,
		ToMemoryID:     other.MemoryID,
		RelationType:   domain.RelationTypeRelatesTo,
	}); err != nil {
		t.Fatalf("agent Link = %v", err)
	}
	if _, err := h.agentSupersede(t, supersedeNewContent("t105-agent-replace",
		expiring.MemoryID, 2, "El motor de base de datos es PostgreSQL.")); err != nil {
		t.Fatalf("agent Supersede = %v", err)
	}
	memories, versions = checkNeverDecreases("agent operations", memories, versions)

	// Every memory and every version that existed is still there, and every
	// history stays readable.
	for id, want := range recorded {
		if _, err := h.getAs(t, id, false); err != nil {
			t.Errorf("get(%q) after process operations = %v, want the memory still present", id, err)
		}
		hist := h.history(t, id)
		if len(hist.Versions) < want {
			t.Errorf("history(%q) = %d versions, want at least %d", id, len(hist.Versions), want)
		}
	}
	if got := countMemories(); got < len(recorded) {
		t.Errorf("memories = %d, want at least the %d recorded ids", got, len(recorded))
	}
}
