package app

import (
	"context"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// S4 (§13): mechanical curation also runs at the end of every write that
// leaves a memory in force, so a write over a memory with a broken reference
// opens one open broken_reference case, a further write keeps the single case,
// and a write after the reference is fixed closes it with cause_gone by the
// core.
func TestE6WriteCurationBrokenReferenceOpensAndClosesOnWrite(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "e6-write-broken-a", "El motor de base de datos usa SQLite.", folder)
	missing := domain.ID("missing-write-target")
	seedBrokenRelation(t, h.dbPath, a.MemoryID, missing, time.Now().UTC())

	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-write-broken-1",
		MemoryID:        a.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("El motor de base de datos usa SQLite en modo WAL."),
	}); err != nil {
		t.Fatalf("Update(broken reference) = %v", err)
	}
	cases := h.openCasesOfCause(t, a.ProjectID, domain.CaseCauseBrokenReference)
	if len(cases) != 1 {
		t.Fatalf("open broken_reference cases after write = %+v, want exactly one", cases)
	}
	open := cases[0]
	if open.MemoryID != a.MemoryID || open.Kind != domain.CaseKindMechanical {
		t.Errorf("open case = %+v, want mechanical broken_reference on %q", open, a.MemoryID)
	}

	// A second write over the same broken reference keeps the single case.
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-write-broken-2",
		MemoryID:        a.MemoryID,
		ExpectedVersion: 2,
		Content:         ptr("El motor de base de datos usa SQLite con WAL activado."),
	}); err != nil {
		t.Fatalf("second Update(broken reference) = %v", err)
	}
	if cases := h.openCasesOfCause(t, a.ProjectID, domain.CaseCauseBrokenReference); len(cases) != 1 || cases[0].CaseID != open.CaseID {
		t.Errorf("open broken_reference cases after second write = %+v, want only %q", cases, open.CaseID)
	}

	// The reference is fixed: the missing target memory now exists, and the
	// next write over the memory closes the case with cause_gone.
	seedMemoryRow(t, h, missing, a.ProjectID, "La memoria referenciada ya existe.", time.Now().UTC())
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-write-broken-3",
		MemoryID:        a.MemoryID,
		ExpectedVersion: 3,
		Content:         ptr("El motor de base de datos usa SQLite con WAL y checkpoint."),
	}); err != nil {
		t.Fatalf("Update(after fix) = %v", err)
	}
	if cases := h.openCasesOfCause(t, a.ProjectID, domain.CaseCauseBrokenReference); len(cases) != 0 {
		t.Errorf("open broken_reference cases after fix = %+v, want none", cases)
	}
	closed, ok := closedHistoryCase(t, h.history(t, a.MemoryID), domain.CaseCauseBrokenReference)
	if !ok {
		t.Fatalf("history cases = %+v, want the closed broken_reference case", h.history(t, a.MemoryID).Cases)
	}
	if closed.CaseID != open.CaseID {
		t.Errorf("closed case = %q, want %q", closed.CaseID, open.CaseID)
	}
	assertMechanicalCauseGone(t, closed)
}

// S4 (§13): a write over a memory whose entity link points at a nonexistent
// entity opens one open entity_missing case, and a write after the entity
// exists closes it with cause_gone by the core.
func TestE6WriteCurationEntityMissingOpensAndClosesOnWrite(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "e6-write-entity-a", "El motor de base de datos usa SQLite.", folder)
	missingEntity := domain.ID("missing-write-entity")
	seedMissingEntityLink(t, h.dbPath, a.MemoryID, 1, missingEntity)

	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-write-entity-1",
		MemoryID:        a.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("El motor de base de datos usa SQLite en modo WAL."),
	}); err != nil {
		t.Fatalf("Update(missing entity link) = %v", err)
	}
	missing := h.openCasesOfCause(t, a.ProjectID, domain.CaseCauseEntityMissing)
	if len(missing) != 1 {
		t.Fatalf("open entity_missing cases after write = %+v, want exactly one", missing)
	}
	open := missing[0]
	if open.MemoryID != a.MemoryID || open.Kind != domain.CaseKindMechanical {
		t.Errorf("open case = %+v, want mechanical entity_missing on %q", open, a.MemoryID)
	}

	// A second write while the link is still broken keeps the single case.
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-write-entity-2",
		MemoryID:        a.MemoryID,
		ExpectedVersion: 2,
		Content:         ptr("El motor de base de datos usa SQLite con WAL activado."),
	}); err != nil {
		t.Fatalf("second Update(missing entity link) = %v", err)
	}
	if cases := h.openCasesOfCause(t, a.ProjectID, domain.CaseCauseEntityMissing); len(cases) != 1 || cases[0].CaseID != open.CaseID {
		t.Errorf("open entity_missing cases after second write = %+v, want only %q", cases, open.CaseID)
	}

	// The entity now exists: the next write over the memory closes the case.
	now := time.Now().UTC()
	entity, err := domain.NewEntity("Motor", "component", domain.ScopeProject, a.ProjectID, now)
	if err != nil {
		t.Fatalf("NewEntity: %v", err)
	}
	entity = entity.WithID(missingEntity)
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.InsertEntity(ctx, entity)
		return err
	}); err != nil {
		t.Fatalf("InsertEntity: %v", err)
	}
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-write-entity-3",
		MemoryID:        a.MemoryID,
		ExpectedVersion: 3,
		Content:         ptr("El motor de base de datos usa SQLite con WAL y checkpoint."),
	}); err != nil {
		t.Fatalf("Update(after entity exists) = %v", err)
	}
	if cases := h.openCasesOfCause(t, a.ProjectID, domain.CaseCauseEntityMissing); len(cases) != 0 {
		t.Errorf("open entity_missing cases after entity exists = %+v, want none", cases)
	}
	closed, ok := closedHistoryCase(t, h.history(t, a.MemoryID), domain.CaseCauseEntityMissing)
	if !ok {
		t.Fatalf("history cases = %+v, want the closed entity_missing case", h.history(t, a.MemoryID).Cases)
	}
	if closed.CaseID != open.CaseID {
		t.Errorf("closed case = %q, want %q", closed.CaseID, open.CaseID)
	}
	assertMechanicalCauseGone(t, closed)
}

// S4 (§13): a rejected write changes nothing: it opens no broken_reference or
// entity_missing case and leaves the stored data intact.
func TestE6WriteCurationRejectedWriteChangesNothing(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "e6-write-rejected-a", "El motor de base de datos usa SQLite.", folder)
	seedBrokenRelation(t, h.dbPath, a.MemoryID, domain.ID("missing-rejected-target"), time.Now().UTC())
	seedMissingEntityLink(t, h.dbPath, a.MemoryID, 1, domain.ID("missing-rejected-entity"))

	before := fullStoreCounts(t, h.dbPath)
	_, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-write-rejected",
		MemoryID:        a.MemoryID,
		ExpectedVersion: 99,
		Content:         ptr("El motor de base de datos usa SQLite en modo WAL."),
	})
	requireCode(t, err, domain.CodeVersionConflict, "expected_version")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("a rejected write wrote to the store: %v -> %v", before, after)
	}
	if cases := h.openCasesOfCause(t, a.ProjectID, domain.CaseCauseBrokenReference); len(cases) != 0 {
		t.Errorf("rejected write opened broken_reference cases: %+v", cases)
	}
	if cases := h.openCasesOfCause(t, a.ProjectID, domain.CaseCauseEntityMissing); len(cases) != 0 {
		t.Errorf("rejected write opened entity_missing cases: %+v", cases)
	}
	if got := h.get(t, a.MemoryID); got.Version != 1 {
		t.Errorf("memory version after rejected write = %d, want 1", got.Version)
	}
}
