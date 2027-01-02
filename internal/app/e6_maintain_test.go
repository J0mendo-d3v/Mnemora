package app

import (
	"context"
	"reflect"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// T12c (§13, C13): a preliminary memory opens a mechanical incomplete_memory
// case listing its missing expected fields, and completing the memory closes
// it with cause_gone by the core itself.
func TestE6T12cIncompleteMemoryCaseOpensAndClosesWithCompletion(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("e6-t12c", "El motor de base de datos es SQLite.", folder)
	req.RetrievalCue = ""
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save(preliminary) = %v", err)
	}
	if saved.Status != domain.StatusPreliminary {
		t.Fatalf("saved Status = %q, want preliminary", saved.Status)
	}

	pending, err := h.agentPending(t, PendingRequest{ProjectID: saved.ProjectID, Kind: domain.CaseKindMechanical})
	if err != nil {
		t.Fatalf("Pending(mechanical) = %v", err)
	}
	if len(pending.Cases) != 1 {
		t.Fatalf("open mechanical cases = %+v, want exactly one incomplete_memory case", pending.Cases)
	}
	open := pending.Cases[0]
	if open.Kind != domain.CaseKindMechanical || open.CauseCode != domain.CaseCauseIncompleteMemory ||
		open.MemoryID != saved.MemoryID {
		t.Errorf("open case = %+v, want mechanical incomplete_memory on %q", open, saved.MemoryID)
	}
	if !reflect.DeepEqual(open.MissingFields, []string{"retrieval_cue"}) {
		t.Errorf("open case MissingFields = %#v, want [retrieval_cue]", open.MissingFields)
	}
	db := openRawDB(t, h.dbPath)
	var actorKind, deviceID string
	if err := db.QueryRow(`SELECT actor_kind, device_id FROM pending_cases WHERE id = ?`,
		string(open.CaseID)).Scan(&actorKind, &deviceID); err != nil {
		t.Fatalf("read stored mechanical case: %v", err)
	}
	if actorKind != string(domain.ActorMnemora) || deviceID != "mnemora" {
		t.Errorf("stored case actor = %q/%q, want mnemora/mnemora", actorKind, deviceID)
	}

	// Completing the expected field closes the case with cause_gone.
	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-t12c-complete",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		RetrievalCue:    ptr("cuando se pregunte por el motor"),
	})
	if err != nil {
		t.Fatalf("Update(complete) = %v", err)
	}
	if res.Status != domain.StatusActive {
		t.Fatalf("updated Status = %q, want active", res.Status)
	}
	pending, err = h.agentPending(t, PendingRequest{ProjectID: saved.ProjectID, Kind: domain.CaseKindMechanical})
	if err != nil {
		t.Fatalf("Pending after completion = %v", err)
	}
	if len(pending.Cases) != 0 {
		t.Errorf("open mechanical cases after completion = %+v, want none", pending.Cases)
	}
	hist := h.history(t, saved.MemoryID)
	closed, ok := closedHistoryCase(t, hist, domain.CaseCauseIncompleteMemory)
	if !ok {
		t.Fatalf("history cases = %+v, want the closed incomplete_memory case", hist.Cases)
	}
	if closed.CaseID != open.CaseID || closed.Resolution != domain.CaseResolutionCauseGone {
		t.Errorf("closed case = %+v, want case %q closed with cause_gone", closed, open.CaseID)
	}
	if closed.ResolutionReason != "completed" {
		t.Errorf("closed case ResolutionReason = %q, want completed", closed.ResolutionReason)
	}
	if closed.ResolvedBy.Kind != domain.ActorMnemora || closed.ResolvedBy.DeviceID != "mnemora" {
		t.Errorf("closed case ResolvedBy = %+v, want mnemora/mnemora", closed.ResolvedBy)
	}
	if closed.ResolvedAt == nil || closed.ResolvedAt.IsZero() {
		t.Error("closed case ResolvedAt is missing")
	}
	if total, openCount := caseCounts(t, h.dbPath); total != 1 || openCount != 0 {
		t.Errorf("pending_cases = %d total / %d open, want 1 closed and none open", total, openCount)
	}
}

// T70b (§13, C13): a preliminary memory with missing expected fields opens one
// incomplete_memory case that lists them; a later write that leaves the memory
// preliminary keeps the single open case and its current missing fields, and
// completing the memory closes it with cause_gone.
func TestE6T70bPreliminaryMemoryCaseListsMissingFieldsAndCloses(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("e6-t70b", "El motor de base de datos es SQLite.", folder)
	req.MemoryType = ""
	req.RetrievalCue = ""
	req.EpistemicStatus = ""
	req.Relevance = ""
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save(preliminary) = %v", err)
	}
	if saved.Status != domain.StatusPreliminary {
		t.Fatalf("saved Status = %q, want preliminary", saved.Status)
	}
	wantMissing := []string{"memory_type", "retrieval_cue", "epistemic_status", "relevance"}

	cases := h.mechanicalIncompleteCases(t, saved.ProjectID)
	if len(cases) != 1 {
		t.Fatalf("open incomplete_memory cases = %+v, want one", cases)
	}
	first := cases[0]
	if first.MemoryID != saved.MemoryID || first.Kind != domain.CaseKindMechanical {
		t.Errorf("case = %+v, want mechanical incomplete_memory on %q", first, saved.MemoryID)
	}
	if !reflect.DeepEqual(first.MissingFields, wantMissing) {
		t.Errorf("case MissingFields = %#v, want %#v", first.MissingFields, wantMissing)
	}

	// A write that still leaves the memory preliminary keeps one open case and
	// refreshes the missing fields it lists.
	partial, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-t70b-partial",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Relevance:       ptr("evita repetir la investigacion"),
	})
	if err != nil {
		t.Fatalf("Update(partial) = %v", err)
	}
	if partial.Status != domain.StatusPreliminary {
		t.Fatalf("partial Status = %q, want preliminary", partial.Status)
	}
	cases = h.mechanicalIncompleteCases(t, saved.ProjectID)
	if len(cases) != 1 {
		t.Fatalf("open incomplete_memory cases after partial update = %+v, want one", cases)
	}
	if cases[0].CaseID != first.CaseID || cases[0].Kind != domain.CaseKindMechanical {
		t.Errorf("case after partial update = %+v, want the same open case %q", cases[0], first.CaseID)
	}
	if total, open := caseCounts(t, h.dbPath); total != 1 || open != 1 {
		t.Errorf("pending_cases = %d total / %d open, want one still open", total, open)
	}

	// Completing the remaining fields closes the case once with cause_gone.
	completed, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-t70b-complete",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 2,
		MemoryType:      ptr(domain.MemoryTypeSemantic),
		RetrievalCue:    ptr("cuando se pregunte por el motor"),
		EpistemicStatus: ptr(domain.EpistemicObservation),
	})
	if err != nil {
		t.Fatalf("Update(complete) = %v", err)
	}
	if completed.Status != domain.StatusActive {
		t.Fatalf("completed Status = %q, want active", completed.Status)
	}
	if cases := h.mechanicalIncompleteCases(t, saved.ProjectID); len(cases) != 0 {
		t.Errorf("open incomplete_memory cases after completion = %+v, want none", cases)
	}
	hist := h.history(t, saved.MemoryID)
	closed, ok := closedHistoryCase(t, hist, domain.CaseCauseIncompleteMemory)
	if !ok {
		t.Fatalf("history cases = %+v, want the closed incomplete_memory case", hist.Cases)
	}
	if closed.CaseID != first.CaseID || closed.Resolution != domain.CaseResolutionCauseGone {
		t.Errorf("closed case = %+v, want case %q closed with cause_gone", closed, first.CaseID)
	}
	if closed.ResolvedBy.Kind != domain.ActorMnemora || closed.ResolvedBy.DeviceID != "mnemora" {
		t.Errorf("closed case ResolvedBy = %+v, want the core actor mnemora", closed.ResolvedBy)
	}
	if total, open := caseCounts(t, h.dbPath); total != 1 || open != 0 {
		t.Errorf("pending_cases = %d total / %d open, want 1 closed and none open", total, open)
	}
}

// T191 (§13, D-E6-5): the mechanical cases incomplete_memory and duplicate of a
// memory that stops being in force by replacement close with cause_gone in the
// same write; expiry by time alone writes nothing; pending never writes.
func TestE6T191CasesCloseWhenMemoryLeavesForceByReplacement(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("e6-t191-a", "El motor de base de datos es SQLite.", folder)
	req.RetrievalCue = ""
	a, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save(A preliminary) = %v", err)
	}
	if a.Status != domain.StatusPreliminary {
		t.Fatalf("A Status = %q, want preliminary", a.Status)
	}
	b := h.saveSearch(t, "e6-t191-b", "El motor de base de datos usa indices.", folder)
	if len(h.mechanicalIncompleteCases(t, a.ProjectID)) != 1 {
		t.Fatalf("A has no open incomplete_memory case")
	}
	duplicateCaseID := h.seedDuplicateCase(t, a.ProjectID, a.MemoryID, b.MemoryID)

	// Replacing A takes it out of force: both of its open mechanical cases
	// close with cause_gone in the same write.
	if _, err := h.agentSupersede(t, supersedeNewContent("e6-t191-supersede",
		a.MemoryID, 1, "El motor de base de datos usa PostgreSQL.")); err != nil {
		t.Fatalf("Supersede(A) = %v", err)
	}
	if cases := h.mechanicalIncompleteCases(t, a.ProjectID); len(cases) != 0 {
		t.Errorf("open incomplete_memory cases after replacement = %+v, want none", cases)
	}
	pending, err := h.agentPending(t, PendingRequest{ProjectID: a.ProjectID, Kind: domain.CaseKindMechanical})
	if err != nil {
		t.Fatalf("Pending(mechanical) = %v", err)
	}
	if len(pending.Cases) != 0 {
		t.Errorf("open mechanical cases after replacement = %+v, want none", pending.Cases)
	}
	hist := h.history(t, a.MemoryID)
	incomplete, ok := closedHistoryCase(t, hist, domain.CaseCauseIncompleteMemory)
	if !ok {
		t.Fatalf("A history cases = %+v, want the closed incomplete_memory case", hist.Cases)
	}
	assertMechanicalCauseGone(t, incomplete)
	closedDuplicate, ok := closedHistoryCase(t, hist, domain.CaseCauseDuplicate)
	if !ok {
		t.Fatalf("A history cases = %+v, want the closed duplicate case", hist.Cases)
	}
	if closedDuplicate.CaseID != duplicateCaseID {
		t.Errorf("closed duplicate case = %q, want %q", closedDuplicate.CaseID, duplicateCaseID)
	}
	assertMechanicalCauseGone(t, closedDuplicate)
	if total, open := caseCounts(t, h.dbPath); total != 2 || open != 0 {
		t.Errorf("pending_cases = %d total / %d open, want 1 closed and none open", total, open)
	}

	// A rejected write leaves the stored data unchanged: the stale supersede
	// is version_conflict and writes nothing.
	beforeCounts := fullStoreCounts(t, h.dbPath)
	if _, err := h.agentSupersede(t, supersedeNewContent("e6-t191-stale",
		a.MemoryID, 1, "El motor de base de datos usa MongoDB.")); err == nil {
		t.Fatal("Supersede(stale version) = nil, want version_conflict")
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, beforeCounts) {
		t.Errorf("a rejected supersede changed the store: %v -> %v", beforeCounts, after)
	}
}

// T191 (§13, D-E6-5): a memory that expires keeps the duplicate case open while
// nothing writes; the next write that touches either memory of the pair closes
// it with cause_gone.
func TestE6T191DuplicateCaseClosesWhenEitherMemoryStopsBeingInForce(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	until := time.Now().UTC().Add(time.Hour)
	req := completeSave("e6-t191-pair-a", "El motor de base de datos es SQLite.", folder)
	req.ValidUntil = &until
	a, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save(A) = %v", err)
	}
	b := h.saveSearch(t, "e6-t191-pair-b", "El motor de base de datos usa indices.", folder)
	if b.MemoryID.IsEmpty() {
		t.Fatal("B was not saved")
	}
	caseID := h.seedDuplicateCase(t, a.ProjectID, a.MemoryID, b.MemoryID)

	beforeRows := pendingCaseSnapshot(t, h.dbPath)
	later := until.Add(time.Hour)
	deps := h.deps
	deps.Clock = &fixedSearchClock{now: later}
	if _, err := NewAgentEntry(deps).Pending(context.Background(), PendingRequest{
		Actor: agentActor(), ProjectID: a.ProjectID,
	}); err != nil {
		t.Fatalf("Pending = %v", err)
	}
	if after := pendingCaseSnapshot(t, h.dbPath); !sameRows(after, beforeRows) {
		t.Errorf("pending or expiry changed pending_cases:\n before %v\n after  %v", beforeRows, after)
	}

	// The next write that touches the expired memory closes its duplicate case.
	if _, err := NewAgentEntry(deps).Update(context.Background(), UpdateRequest{
		Actor:           agentActor(),
		IdempotencyKey:  "e6-t191-pair-touch-a",
		MemoryID:        a.MemoryID,
		ExpectedVersion: 1,
		Relevance:       ptr("otra relevancia"),
	}); err != nil {
		t.Fatalf("Update(A) = %v", err)
	}
	pending, err := h.agentPending(t, PendingRequest{ProjectID: a.ProjectID, Kind: domain.CaseKindMechanical})
	if err != nil {
		t.Fatalf("Pending(mechanical) = %v", err)
	}
	if len(pending.Cases) != 0 {
		t.Errorf("open mechanical cases = %+v, want none", pending.Cases)
	}
	hist := h.history(t, a.MemoryID)
	closed, ok := closedHistoryCase(t, hist, domain.CaseCauseDuplicate)
	if !ok {
		t.Fatalf("A history cases = %+v, want the closed duplicate case", hist.Cases)
	}
	if closed.CaseID != caseID {
		t.Errorf("closed duplicate case = %q, want %q", closed.CaseID, caseID)
	}
	assertMechanicalCauseGone(t, closed)
}

func TestE6T70bCompletingWithTrustedUpdateClosesCase(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("e6-t70b-trusted", "El motor de base de datos es SQLite.", folder)
	req.RetrievalCue = ""
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save(preliminary) = %v", err)
	}
	cases := h.mechanicalIncompleteCases(t, saved.ProjectID)
	if len(cases) != 1 {
		t.Fatalf("open incomplete_memory cases = %+v, want one", cases)
	}
	res, err := h.trustedUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-t70b-trusted-complete",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		RetrievalCue:    ptr("cuando se pregunte por el motor"),
	})
	if err != nil {
		t.Fatalf("trusted Update = %v", err)
	}
	if res.Status != domain.StatusActive {
		t.Fatalf("Status = %q, want active", res.Status)
	}
	if cases := h.mechanicalIncompleteCases(t, saved.ProjectID); len(cases) != 0 {
		t.Errorf("open incomplete_memory cases = %+v, want none", cases)
	}
	closed, ok := closedHistoryCase(t, h.history(t, saved.MemoryID), domain.CaseCauseIncompleteMemory)
	if !ok {
		t.Fatalf("history cases = %+v, want the closed incomplete_memory case", h.history(t, saved.MemoryID).Cases)
	}
	if closed.CaseID != cases[0].CaseID {
		t.Errorf("closed case = %q, want %q", closed.CaseID, cases[0].CaseID)
	}
	assertMechanicalCauseGone(t, closed)
}

// T191 (§13, D-E6-5): an unconfirmed decision that stops being in force by
// replacement closes its open incomplete_memory case with cause_gone while its
// open unconfirmed_decision (criterion) case stays open, as §5 requires.
func TestE6T191ReplacementClosesMechanicalCaseAndKeepsApprovalCaseOpen(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("e6-t191-decision", "Decidimos usar SQLite como motor.", folder)
	req.MemoryType = domain.MemoryTypeDecision
	req.Relevance = ""
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save(preliminary decision) = %v", err)
	}
	if len(h.mechanicalIncompleteCases(t, saved.ProjectID)) != 1 {
		t.Fatalf("preliminary decision has no open incomplete_memory case")
	}
	// A criterion case of the same memory: a contradiction with another memory.
	other := h.saveSearch(t, "e6-t191-decision-other", "El motor de base de datos no es SQLite.", folder)
	link, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "e6-t191-decision-link",
		FromMemoryID:   saved.MemoryID,
		ToMemoryID:     other.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "una dice que si y la otra que no",
	})
	if err != nil {
		t.Fatalf("Link(contradicts) = %v", err)
	}
	if _, err := h.agentSupersede(t, supersedeNewContent("e6-t191-decision-supersede",
		saved.MemoryID, 1, "Decidimos usar PostgreSQL como motor.")); err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	got := h.get(t, saved.MemoryID)
	if len(got.OpenCases) != 1 || got.OpenCases[0].CaseID != link.CaseID {
		t.Errorf("open cases after replacement = %+v, want only the contradiction case %q still open",
			got.OpenCases, link.CaseID)
	}
	if total, open := caseCounts(t, h.dbPath); total != 2 || open != 1 {
		t.Errorf("pending_cases = %d total / %d open, want the closed incomplete_memory case and the open contradiction case", total, open)
	}
	closed, ok := closedHistoryCase(t, h.history(t, saved.MemoryID), domain.CaseCauseIncompleteMemory)
	if !ok {
		t.Fatalf("history cases = %+v, want the closed incomplete_memory case", h.history(t, saved.MemoryID).Cases)
	}
	assertMechanicalCauseGone(t, closed)
}

// T191 (§13, D-E6-5): a memory that expires by time alone keeps its open
// mechanical cases untouched, because expiry writes nothing; the next write
// that touches the memory closes them with cause_gone. pending never writes.
func TestE6T191ExpiryByTimeAloneWritesNothingAndNextWriteCloses(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	until := time.Now().UTC().Add(time.Hour)
	req := completeSave("e6-t191-exp", "El motor de base de datos es SQLite en memoria.", folder)
	req.RetrievalCue = ""
	req.ValidUntil = &until
	a, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save(A preliminary) = %v", err)
	}
	if a.Status != domain.StatusPreliminary {
		t.Fatalf("A Status = %q, want preliminary", a.Status)
	}
	b := h.saveSearch(t, "e6-t191-exp-b", "El motor de base de datos usa indices.", folder)
	h.seedDuplicateCase(t, a.ProjectID, a.MemoryID, b.MemoryID)
	beforeRows := pendingCaseSnapshot(t, h.dbPath)
	beforeCounts := tableCounts(t, h.dbPath)
	if len(beforeRows) != 2 {
		t.Fatalf("pending_cases rows before expiry = %v, want the two open mechanical cases", beforeRows)
	}

	// Move the clock past valid_until. Reading never writes: the cases stay
	// open and the store is unchanged.
	later := until.Add(time.Hour)
	deps := h.deps
	deps.Clock = &fixedSearchClock{now: later}
	agent := NewAgentEntry(deps)
	if _, err := agent.Get(context.Background(), GetRequest{Actor: agentActor(), MemoryID: a.MemoryID}); err != nil {
		t.Fatalf("Get(expired) = %v", err)
	}
	if _, err := agent.Pending(context.Background(), PendingRequest{Actor: agentActor(), ProjectID: a.ProjectID}); err != nil {
		t.Fatalf("Pending(expired) = %v", err)
	}
	if _, err := agent.Search(context.Background(), SearchRequest{Actor: agentActor(), Query: "motor", ProjectID: a.ProjectID}); err != nil {
		t.Fatalf("Search(expired) = %v", err)
	}
	if after := pendingCaseSnapshot(t, h.dbPath); !sameRows(after, beforeRows) {
		t.Errorf("expiry by time alone changed pending_cases:\n before %v\n after  %v", beforeRows, after)
	}
	if after := tableCounts(t, h.dbPath); !equalCounts(after, beforeCounts) {
		t.Errorf("expiry by time alone wrote to the store: %v -> %v", beforeCounts, after)
	}

	// The next write that touches the expired memory closes both cases.
	if _, err := agent.Update(context.Background(), UpdateRequest{
		Actor:           agentActor(),
		IdempotencyKey:  "e6-t191-exp-touch",
		MemoryID:        a.MemoryID,
		ExpectedVersion: 1,
		Relevance:       ptr("otra relevancia"),
	}); err != nil {
		t.Fatalf("Update(expired) = %v", err)
	}
	hist := h.history(t, a.MemoryID)
	incomplete, ok := closedHistoryCase(t, hist, domain.CaseCauseIncompleteMemory)
	if !ok {
		t.Fatalf("history cases = %+v, want the closed incomplete_memory case", hist.Cases)
	}
	assertMechanicalCauseGone(t, incomplete)
	duplicate, ok := closedHistoryCase(t, hist, domain.CaseCauseDuplicate)
	if !ok {
		t.Fatalf("history cases = %+v, want the closed duplicate case", hist.Cases)
	}
	assertMechanicalCauseGone(t, duplicate)
}

// seedDuplicateCase stores one open mechanical duplicate case for the pair
// through the store port, the way duplicate detection (E6T4) will open it.
func (h *t5) seedDuplicateCase(t *testing.T, projectID, memoryID, secondMemoryID domain.ID) domain.ID {
	t.Helper()
	caseID := h.deps.IDs.NewID()
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, port.CaseRecord{
			ID: caseID, Version: 1,
			Actor:     domain.Actor{Kind: domain.ActorMnemora, DeviceID: "mnemora"},
			CreatedAt: h.deps.Clock.Now().UTC(),
			Kind:      domain.CaseKindMechanical, CauseCode: domain.CaseCauseDuplicate,
			ProjectID: projectID, MemoryID: memoryID, SecondMemoryID: secondMemoryID,
			Status: domain.CaseStatusOpen,
		})
	}); err != nil {
		t.Fatalf("seed duplicate case: %v", err)
	}
	return caseID
}

func assertMechanicalCauseGone(t *testing.T, closed CaseEntry) {
	t.Helper()
	if closed.Resolution != domain.CaseResolutionCauseGone {
		t.Errorf("closed case %q resolution = %q, want cause_gone", closed.CaseID, closed.Resolution)
	}
	if closed.ResolutionReason == "" {
		t.Errorf("closed case %q has no resolution_reason", closed.CaseID)
	}
	if closed.ResolvedBy.Kind != domain.ActorMnemora || closed.ResolvedBy.DeviceID != "mnemora" {
		t.Errorf("closed case %q ResolvedBy = %+v, want the core actor mnemora", closed.CaseID, closed.ResolvedBy)
	}
	if closed.ResolvedAt == nil || closed.ResolvedAt.IsZero() {
		t.Errorf("closed case %q ResolvedAt is missing", closed.CaseID)
	}
}

// mechanicalIncompleteCases lists the open incomplete_memory cases of a project
// through pending, the public read of open cases.
func (h *t5) mechanicalIncompleteCases(t *testing.T, projectID domain.ID) []PendingCase {
	t.Helper()
	pending, err := h.agentPending(t, PendingRequest{ProjectID: projectID, Kind: domain.CaseKindMechanical})
	if err != nil {
		t.Fatalf("Pending(mechanical) = %v", err)
	}
	out := make([]PendingCase, 0, len(pending.Cases))
	for _, c := range pending.Cases {
		if c.CauseCode == domain.CaseCauseIncompleteMemory {
			out = append(out, c)
		}
	}
	return out
}
