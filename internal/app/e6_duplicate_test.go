package app

import (
	"reflect"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// openDuplicateCases lists the open mechanical duplicate cases of a project
// through pending, the public read of open cases.
func (h *t5) openDuplicateCases(t *testing.T, projectID domain.ID) []PendingCase {
	t.Helper()
	res, err := h.trustedPending(t, PendingRequest{ProjectID: projectID, Kind: domain.CaseKindMechanical})
	if err != nil {
		t.Fatalf("Pending(mechanical) = %v", err)
	}
	out := make([]PendingCase, 0, len(res.Cases))
	for _, c := range res.Cases {
		if c.Kind == domain.CaseKindMechanical && c.CauseCode == domain.CaseCauseDuplicate {
			out = append(out, c)
		}
	}
	return out
}

// duplicateCaseTotal counts every stored mechanical duplicate case, open and
// closed, straight from the database file.
func duplicateCaseTotal(t *testing.T, dbPath string) int {
	t.Helper()
	db := openRawDB(t, dbPath)
	var n int
	if err := db.QueryRow(`SELECT count(*) FROM pending_cases
		WHERE kind = 'mechanical' AND cause_code = 'duplicate'`).Scan(&n); err != nil {
		t.Fatalf("count duplicate cases: %v", err)
	}
	return n
}

// T101b (§13, C11, C13): approving a global_scope that duplicates a global
// memory opens one mechanical duplicate case; when the duplicate disappears the
// case closes with cause_gone by the core.
func TestE6T101bApproveGlobalScopeOpensDuplicateCaseAndClosesWhenGone(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved, err := h.agentSave(t, completeSave("e6-t101b", "El zafiro de base de datos usa SQLite.", folder))
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	existing := seedSearchMemory(t, h, "", domain.ScopeGlobal, "  el ZAFIRO de base de datos usa sqlite. ")
	existingBefore := h.get(t, existing)

	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-t101b-propose",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Scope:           ptr(domain.ScopeGlobal),
	}); err != nil {
		t.Fatalf("Update(global proposal) = %v", err)
	}
	got := h.get(t, saved.MemoryID)
	open, ok := openCaseOfCause(t, got, domain.CaseCauseGlobalScope)
	if !ok {
		t.Fatalf("OpenCases = %+v, want the global_scope case", got.OpenCases)
	}
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "e6-t101b-approve",
		CaseID:           open.CaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba sabiendo del duplicado",
		ExpectedVersion:  1,
	}); err != nil {
		t.Fatalf("Resolve(approved) = %v", err)
	}

	if total := duplicateCaseTotal(t, h.dbPath); total != 1 {
		t.Fatalf("duplicate cases = %d, want exactly one open duplicate case", total)
	}
	promoted := h.get(t, saved.MemoryID)
	dup, ok := openCaseOfCause(t, promoted, domain.CaseCauseDuplicate)
	if !ok {
		t.Fatalf("OpenCases after approval = %+v, want a duplicate case", promoted.OpenCases)
	}
	if dup.Kind != domain.CaseKindMechanical || dup.CaseID.IsEmpty() {
		t.Errorf("duplicate case = %+v, want an open mechanical case", dup)
	}
	if dup.MemoryID.IsEmpty() || dup.SecondMemoryID.IsEmpty() || dup.MemoryID == dup.SecondMemoryID {
		t.Errorf("duplicate case pair = (%q, %q), want a distinct non-empty pair", dup.MemoryID, dup.SecondMemoryID)
	}
	if !unorderedPair(dup.MemoryID, dup.SecondMemoryID, saved.MemoryID, existing) {
		t.Errorf("duplicate case pair = (%q, %q), want (%q, %q) in either order",
			dup.MemoryID, dup.SecondMemoryID, saved.MemoryID, existing)
	}
	if !dup.ProjectID.IsEmpty() {
		t.Errorf("duplicate case ProjectID = %q, want empty for two global memories", dup.ProjectID)
	}
	// The existing global duplicate is never merged or rewritten: its content,
	// versions and stored fields stay exactly as they were (§5, §11, T101).
	existingAfter := h.get(t, existing)
	existingAfter.OpenCases = existingBefore.OpenCases
	if !reflect.DeepEqual(existingAfter, existingBefore) {
		t.Errorf("existing global duplicate changed:\n before %+v\n after  %+v", existingBefore, existingAfter)
	}

	// The duplicate disappears: the other global memory is updated to a
	// different content and the open duplicate case closes with cause_gone.
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-t101b-change",
		MemoryID:        existing,
		ExpectedVersion: 1,
		Content:         ptr("El zafiro de base de datos ya no usa SQLite sino indices."),
	}); err != nil {
		t.Fatalf("Update(existing global) = %v", err)
	}
	if openNow := h.openDuplicateCases(t, saved.ProjectID); len(openNow) != 0 {
		t.Errorf("open duplicate cases after the duplicate is gone = %+v, want none", openNow)
	}
	closed, ok := closedHistoryCase(t, h.history(t, saved.MemoryID), domain.CaseCauseDuplicate)
	if !ok {
		t.Fatalf("history cases = %+v, want the closed duplicate case", h.history(t, saved.MemoryID).Cases)
	}
	if closed.CaseID != dup.CaseID {
		t.Errorf("closed duplicate case = %q, want %q", closed.CaseID, dup.CaseID)
	}
	assertMechanicalCauseGone(t, closed)

	// A rejected write leaves the store unchanged.
	before := fullStoreCounts(t, h.dbPath)
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-t101b-stale",
		MemoryID:        existing,
		ExpectedVersion: 99,
		Content:         ptr("No deberia guardarse."),
	}); err == nil {
		t.Fatal("Update(stale) = nil, want version_conflict")
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("rejected update changed the store: %v -> %v", before, after)
	}
}

// T102 (§13, C13): an update that makes a memory equal in normalised
// content, type and component to another in-force memory of the same project
// opens the duplicate case; a duplicate save creates no case.
func TestE6T102UpdateOpeningDuplicateCase(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "e6-t102-a", "El motor de base de datos usa SQLite.", folder)
	b := h.saveSearch(t, "e6-t102-b", "El motor de base de datos usa PostgreSQL.", folder)
	if len(h.openDuplicateCases(t, a.ProjectID)) != 0 {
		t.Fatalf("open duplicate cases after two distinct saves = %+v, want none", h.openDuplicateCases(t, a.ProjectID))
	}
	if total := duplicateCaseTotal(t, h.dbPath); total != 0 {
		t.Fatalf("duplicate cases after two distinct saves = %d, want none", total)
	}

	// A duplicate save creates no duplicate case.
	dupSave, err := h.agentSave(t, completeSave("e6-t102-dup-save", "  el MOTOR de base de datos usa sqlite. ", folder))
	if err != nil {
		t.Fatalf("Save(duplicate) = %v", err)
	}
	if dupSave.DuplicateOf != a.MemoryID {
		t.Errorf("duplicate save DuplicateOf = %q, want %q", dupSave.DuplicateOf, a.MemoryID)
	}
	if total := duplicateCaseTotal(t, h.dbPath); total != 0 {
		t.Errorf("duplicate cases after a duplicate save = %d, want none", total)
	}

	// Updating B until it equals A in normalised content opens the case.
	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-t102-update",
		MemoryID:        b.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("  EL MOTOR de base de datos usa SQLite. "),
	})
	if err != nil {
		t.Fatalf("Update(B) = %v", err)
	}
	if res.DuplicateOf != a.MemoryID {
		t.Errorf("Update DuplicateOf = %q, want %q", res.DuplicateOf, a.MemoryID)
	}
	cases := h.openDuplicateCases(t, a.ProjectID)
	if len(cases) != 1 {
		t.Fatalf("open duplicate cases after update = %+v, want exactly one", cases)
	}
	if !unorderedPair(cases[0].MemoryID, cases[0].SecondMemoryID, a.MemoryID, b.MemoryID) {
		t.Errorf("duplicate case pair = (%q, %q), want (%q, %q) in either order",
			cases[0].MemoryID, cases[0].SecondMemoryID, a.MemoryID, b.MemoryID)
	}
	entry, ok := openCaseOfCause(t, h.get(t, b.MemoryID), domain.CaseCauseDuplicate)
	if !ok {
		t.Fatalf("get OpenCases = %+v, want the duplicate case", h.get(t, b.MemoryID).OpenCases)
	}
	if entry.ProjectID != a.ProjectID {
		t.Errorf("duplicate case ProjectID = %q, want %q", entry.ProjectID, a.ProjectID)
	}

	// Repeating the write with a new idempotency key and same content is an
	// unchanged version and leaves one open case, never a second one.
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-t102-update-again",
		MemoryID:        b.MemoryID,
		ExpectedVersion: 2,
		Content:         ptr("el motor de base de datos usa sqlite."),
	}); err != nil {
		t.Fatalf("Update(B again) = %v", err)
	}
	if cases := h.openDuplicateCases(t, a.ProjectID); len(cases) != 1 {
		t.Errorf("open duplicate cases after repeating the update = %+v, want exactly one", cases)
	}
	if total := duplicateCaseTotal(t, h.dbPath); total != 1 {
		t.Errorf("duplicate cases = %d, want exactly one", total)
	}

	// A rejected write leaves the store unchanged.
	before := fullStoreCounts(t, h.dbPath)
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-t102-stale",
		MemoryID:        b.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("contenido nuevo"),
	}); err == nil {
		t.Fatal("Update(stale) = nil, want version_conflict")
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("rejected update changed the store: %v -> %v", before, after)
	}
}

func unorderedPair(a, b, first, second domain.ID) bool {
	return (a == first && b == second) || (a == second && b == first)
}

// T187 (§13, §15, D-E6-2): an open duplicate case between two global memories
// is listed by pending in any project, without revealing the source project.
func TestE6T187GlobalDuplicateCaseListedInEveryProject(t *testing.T) {
	h := newT5(t)
	own := h.folder(t, "own")
	other := h.folder(t, "other")
	first := h.saveSearch(t, "e6-t187-a", "El zafiro global usa SQLite como motor.", own)
	second := h.saveSearch(t, "e6-t187-b", "El zafiro global usa SQLite como motor.", other)
	if first.ProjectID == second.ProjectID {
		t.Fatalf("the two memories landed in the same project %q", first.ProjectID)
	}
	// Promote both memories to global scope through their global_scope cases:
	// approving the second one duplicates the first one, both now global.
	for _, saved := range []SaveResult{first, second} {
		if _, err := h.agentUpdate(t, UpdateRequest{
			IdempotencyKey:  string(saved.MemoryID) + "-propose-global",
			MemoryID:        saved.MemoryID,
			ExpectedVersion: 1,
			Scope:           ptr(domain.ScopeGlobal),
		}); err != nil {
			t.Fatalf("Update(global proposal) = %v", err)
		}
		open, ok := openCaseOfCause(t, h.get(t, saved.MemoryID), domain.CaseCauseGlobalScope)
		if !ok {
			t.Fatalf("memory %q has no global_scope case", saved.MemoryID)
		}
		if _, err := h.trustedResolve(t, ResolveRequest{
			IdempotencyKey:   string(saved.MemoryID) + "-approve-global",
			CaseID:           open.CaseID,
			Resolution:       domain.CaseResolutionApproved,
			ResolutionReason: "la persona aprueba el ambito global",
			ExpectedVersion:  1,
		}); err != nil {
			t.Fatalf("Resolve(global_scope) = %v", err)
		}
	}
	if total := duplicateCaseTotal(t, h.dbPath); total != 1 {
		t.Fatalf("duplicate cases = %d, want exactly one between the two global memories", total)
	}
	db := openRawDB(t, h.dbPath)
	var projectID *string
	if err := db.QueryRow(`SELECT project_id FROM pending_cases
		WHERE kind = 'mechanical' AND cause_code = 'duplicate' AND status = 'open'`).Scan(&projectID); err != nil {
		t.Fatalf("read duplicate case project: %v", err)
	}
	if projectID != nil {
		t.Errorf("global duplicate case project_id = %q, want none", *projectID)
	}

	// pending lists the global duplicate case in any project, for agent and
	// person, and never reveals a source project.
	for _, tc := range []struct {
		name string
		run  func(projectID domain.ID) (PendingResult, error)
	}{
		{"agent in first project", func(projectID domain.ID) (PendingResult, error) {
			return h.agentPending(t, PendingRequest{ProjectID: projectID, Kind: domain.CaseKindMechanical})
		}},
		{"agent in second project", func(projectID domain.ID) (PendingResult, error) {
			return h.agentPending(t, PendingRequest{ProjectID: projectID, Kind: domain.CaseKindMechanical})
		}},
		{"person in first project", func(projectID domain.ID) (PendingResult, error) {
			return h.trustedPending(t, PendingRequest{ProjectID: projectID, Kind: domain.CaseKindMechanical})
		}},
		{"person without project", func(domain.ID) (PendingResult, error) {
			return h.trustedPending(t, PendingRequest{Kind: domain.CaseKindMechanical})
		}},
	} {
		projectID := first.ProjectID
		if tc.name == "agent in second project" || tc.name == "person in second project" {
			projectID = second.ProjectID
		}
		res, err := tc.run(projectID)
		if err != nil {
			t.Fatalf("%s: Pending = %v", tc.name, err)
		}
		var found []PendingCase
		for _, c := range res.Cases {
			if c.Kind == domain.CaseKindMechanical && c.CauseCode == domain.CaseCauseDuplicate {
				found = append(found, c)
			}
		}
		if len(found) != 1 {
			t.Fatalf("%s: pending duplicate cases = %+v, want exactly one", tc.name, found)
		}
		if !unorderedPair(found[0].MemoryID, found[0].SecondMemoryID, first.MemoryID, second.MemoryID) {
			t.Errorf("%s: duplicate case pair = (%q, %q), want the two global memories in either order",
				tc.name, found[0].MemoryID, found[0].SecondMemoryID)
		}
	}
	// pending never writes.
	before := fullStoreCounts(t, h.dbPath)
	if _, err := h.agentPending(t, PendingRequest{ProjectID: second.ProjectID}); err != nil {
		t.Fatalf("Pending = %v", err)
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("pending wrote to the store: %v -> %v", before, after)
	}
}

// T189 (§13, C13): duplicate detection runs at the end of supersede, of an
// approval and of a restoration: one open case per unordered pair
// (memory_id, second_memory_id), and repeating the write does not duplicate it.
func TestE6T189DuplicateAtEndOfSupersedeApprovalAndRestoration(t *testing.T) {
	t.Run("supersede", func(t *testing.T) {
		h := newT5(t)
		folder := h.folder(t, "notes")
		a := h.saveSearch(t, "e6-t189-sup-a", "El motor de base de datos usa SQLite.", folder)
		b := h.saveSearch(t, "e6-t189-sup-b", "El motor de base de datos usa PostgreSQL.", folder)
		sup, err := h.agentSupersede(t, supersedeNewContent("e6-t189-sup", b.MemoryID, 1,
			"El motor de base de datos usa SQLite."))
		if err != nil {
			t.Fatalf("Supersede = %v", err)
		}
		cases := h.openDuplicateCases(t, a.ProjectID)
		if len(cases) != 1 {
			t.Fatalf("open duplicate cases after supersede = %+v, want exactly one", cases)
		}
		if !unorderedPair(cases[0].MemoryID, cases[0].SecondMemoryID, a.MemoryID, sup.MemoryID) {
			t.Errorf("duplicate case pair = (%q, %q), want (%q, %q) in either order",
				cases[0].MemoryID, cases[0].SecondMemoryID, a.MemoryID, sup.MemoryID)
		}
		// Repeating the same write returns the original result and never adds
		// a second case.
		if _, err := h.agentSupersede(t, supersedeNewContent("e6-t189-sup", b.MemoryID, 1,
			"El motor de base de datos usa SQLite.")); err != nil {
			t.Fatalf("Supersede replay = %v", err)
		}
		if total := duplicateCaseTotal(t, h.dbPath); total != 1 {
			t.Errorf("duplicate cases after replaying the supersede = %d, want exactly one", total)
		}
		// An update on the new memory that keeps the same content keeps the one
		// open case and never adds another.
		if _, err := h.agentUpdate(t, UpdateRequest{
			IdempotencyKey:  "e6-t189-sup-touch",
			MemoryID:        sup.MemoryID,
			ExpectedVersion: 1,
			Relevance:       ptr("otra relevancia"),
		}); err != nil {
			t.Fatalf("Update(new memory) = %v", err)
		}
		if total := duplicateCaseTotal(t, h.dbPath); total != 1 {
			t.Errorf("duplicate cases after touching the new memory = %d, want exactly one", total)
		}
	})

	t.Run("approval of a replacement proposal", func(t *testing.T) {
		h := newT5(t)
		folder := h.folder(t, "notes")
		decision := h.confirmedDecision(t, "e6-t189-app", "Decidimos usar SQLite como motor.", folder)
		existing := h.saveSearch(t, "e6-t189-app-b", "El motor de base de datos usa PostgreSQL.", folder)
		proposal, err := h.agentSupersede(t, supersedeNewContent("e6-t189-app-prop",
			decision.MemoryID, 1, "El motor de base de datos usa PostgreSQL."))
		if err != nil {
			t.Fatalf("Supersede proposal = %v", err)
		}
		if proposal.PendingCaseID.IsEmpty() {
			t.Fatal("replacement proposal opened no approval case")
		}
		if total := duplicateCaseTotal(t, h.dbPath); total != 0 {
			t.Fatalf("duplicate cases while the candidate is pending = %d, want none", total)
		}
		resolveReq := ResolveRequest{
			IdempotencyKey:   "e6-t189-app-approve",
			CaseID:           proposal.PendingCaseID,
			Resolution:       domain.CaseResolutionApproved,
			ResolutionReason: "la persona aprueba el reemplazo",
			ExpectedVersion:  1,
		}
		if _, err := h.trustedResolve(t, resolveReq); err != nil {
			t.Fatalf("Resolve replacement approved = %v", err)
		}
		cases := h.openDuplicateCases(t, decision.ProjectID)
		if len(cases) != 1 {
			t.Fatalf("open duplicate cases after approval = %+v, want exactly one", cases)
		}
		if !unorderedPair(cases[0].MemoryID, cases[0].SecondMemoryID, existing.MemoryID, proposal.MemoryID) {
			t.Errorf("duplicate case pair = (%q, %q), want (%q, %q) in either order",
				cases[0].MemoryID, cases[0].SecondMemoryID, existing.MemoryID, proposal.MemoryID)
		}
		// Repeating the resolution returns the original result and never adds a
		// second case.
		if _, err := h.trustedResolve(t, resolveReq); err != nil {
			t.Fatalf("Resolve replay = %v", err)
		}
		if total := duplicateCaseTotal(t, h.dbPath); total != 1 {
			t.Errorf("duplicate cases after replaying the resolution = %d, want exactly one", total)
		}
	})

	t.Run("restoration of a succession", func(t *testing.T) {
		h := newT5(t)
		folder := h.folder(t, "notes")
		a := h.saveSearch(t, "e6-t189-res-a", "El motor de base de datos usa SQLite.", folder)
		b, err := h.agentSupersede(t, supersedeNewContent("e6-t189-res-b", a.MemoryID, 1,
			"El motor de base de datos usa PostgreSQL."))
		if err != nil {
			t.Fatalf("Supersede(A) = %v", err)
		}
		twin := h.saveSearch(t, "e6-t189-res-twin", "El motor de base de datos usa SQLite.", folder)
		preview := h.previewFor(t, b.MemoryID)
		if _, err := h.deleteFromPreview(t, preview, "e6-t189-res-delete-b", domain.ReasonOther); err != nil {
			t.Fatalf("Delete(B) = %v", err)
		}
		succession := h.openSuccessionCases(t, a.MemoryID)
		if len(succession) != 1 {
			t.Fatalf("succession cases = %+v, want one", succession)
		}
		if total := duplicateCaseTotal(t, h.dbPath); total != 0 {
			t.Fatalf("duplicate cases before the restoration = %d, want none", total)
		}
		resolveReq := ResolveRequest{
			IdempotencyKey:   "e6-t189-res-approve",
			CaseID:           succession[0].CaseID,
			Resolution:       domain.CaseResolutionApproved,
			ResolutionReason: "la persona restaura la anterior",
		}
		if _, err := h.trustedResolve(t, resolveReq); err != nil {
			t.Fatalf("Resolve succession approved = %v", err)
		}
		cases := h.openDuplicateCases(t, a.ProjectID)
		if len(cases) != 1 {
			t.Fatalf("open duplicate cases after restoration = %+v, want exactly one", cases)
		}
		if !unorderedPair(cases[0].MemoryID, cases[0].SecondMemoryID, a.MemoryID, twin.MemoryID) {
			t.Errorf("duplicate case pair = (%q, %q), want (%q, %q) in either order",
				cases[0].MemoryID, cases[0].SecondMemoryID, a.MemoryID, twin.MemoryID)
		}
		if _, err := h.trustedResolve(t, resolveReq); err != nil {
			t.Fatalf("Resolve replay = %v", err)
		}
		if total := duplicateCaseTotal(t, h.dbPath); total != 1 {
			t.Errorf("duplicate cases after replaying the restoration = %d, want exactly one", total)
		}
	})
}

// T190 (§13, C13): no duplicate case is opened between a memory and its own
// scheduled replacement with the same content, nor for a candidate that is
// not in force.
func TestE6T190NoDuplicateCaseForScheduledReplacementOrCandidateOutOfForce(t *testing.T) {
	t.Run("scheduled replacement with the same content", func(t *testing.T) {
		h := newT5(t)
		folder := h.folder(t, "notes")
		a := h.saveSearch(t, "e6-t190-a", "El motor de base de datos usa SQLite.", folder)
		future := time.Now().UTC().Add(48 * time.Hour)
		req := supersedeNewContent("e6-t190-scheduled", a.MemoryID, 1,
			"El motor de base de datos usa SQLite.")
		req.ValidFrom = &future
		replacement, err := h.agentSupersede(t, req)
		if err != nil {
			t.Fatalf("Supersede(scheduled) = %v", err)
		}
		if replacement.MemoryID.IsEmpty() {
			t.Fatal("scheduled replacement has no memory id")
		}
		if total := duplicateCaseTotal(t, h.dbPath); total != 0 {
			t.Errorf("duplicate cases between a memory and its scheduled replacement = %d, want none", total)
		}
		if cases := h.openDuplicateCases(t, a.ProjectID); len(cases) != 0 {
			t.Errorf("open duplicate cases = %+v, want none", cases)
		}
	})

	t.Run("pending replacement candidate with the same content as another memory", func(t *testing.T) {
		h := newT5(t)
		folder := h.folder(t, "notes")
		decision := h.confirmedDecision(t, "e6-t190-dec", "Decidimos usar SQLite como motor.", folder)
		existing := h.saveSearch(t, "e6-t190-b", "El motor de base de datos usa PostgreSQL.", folder)
		proposal, err := h.agentSupersede(t, supersedeNewContent("e6-t190-prop",
			decision.MemoryID, 1, "El motor de base de datos usa PostgreSQL."))
		if err != nil {
			t.Fatalf("Supersede proposal = %v", err)
		}
		if proposal.PendingCaseID.IsEmpty() {
			t.Fatal("replacement proposal opened no approval case")
		}
		if total := duplicateCaseTotal(t, h.dbPath); total != 0 {
			t.Errorf("duplicate cases for a pending_approval candidate = %d, want none", total)
		}
		// Rejecting the candidate leaves it out of force: still no case.
		if _, err := h.trustedResolve(t, ResolveRequest{
			IdempotencyKey:   "e6-t190-reject",
			CaseID:           proposal.PendingCaseID,
			Resolution:       domain.CaseResolutionRejected,
			ResolutionReason: "la persona lo rechaza",
			ExpectedVersion:  1,
		}); err != nil {
			t.Fatalf("Resolve rejected = %v", err)
		}
		if total := duplicateCaseTotal(t, h.dbPath); total != 0 {
			t.Errorf("duplicate cases for a rejected candidate = %d, want none", total)
		}
		_ = existing
	})
}

// PRESERVE (§15, D-E6-1): the project filter of pending still lists only the
// cases of that project, never another project's case, and an unknown project
// is still not_found; the global duplicate rule only adds the project-less
// duplicate case of two global memories.
func TestE6T187PendingProjectFilterStillIsolatesProjects(t *testing.T) {
	h := newT5(t)
	own := h.folder(t, "own")
	other := h.folder(t, "other")
	first := h.saveDecision(t, "e6-t187p-1", "Decidimos usar SQLite como motor.", own)
	second := h.saveDecision(t, "e6-t187p-2", "Decidimos usar Go para el nucleo.", other)
	if first.ProjectID == second.ProjectID {
		t.Fatalf("both decisions landed in the same project %q", first.ProjectID)
	}

	one, err := h.agentPending(t, PendingRequest{ProjectID: first.ProjectID})
	if err != nil {
		t.Fatalf("Pending(first) = %v", err)
	}
	if len(one.Cases) != 1 || one.Cases[0].CaseID != first.PendingCaseID {
		t.Errorf("Pending(first) = %+v, want only the first project's approval case", one.Cases)
	}
	two, err := h.agentPending(t, PendingRequest{ProjectID: second.ProjectID})
	if err != nil {
		t.Fatalf("Pending(second) = %v", err)
	}
	if len(two.Cases) != 1 || two.Cases[0].CaseID != second.PendingCaseID {
		t.Errorf("Pending(second) = %+v, want only the second project's approval case", two.Cases)
	}
	_, err = h.agentPending(t, PendingRequest{ProjectID: "no-such-project"})
	requireCode(t, err, domain.CodeNotFound, "project_id")
}
