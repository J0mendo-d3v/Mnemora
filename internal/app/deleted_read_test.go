package app

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/adapter/secretdetect"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// getDeletedAs reads a memory with include_deleted and the given project
// through the agent or trusted entry.
func (h *t5) getDeletedAs(t *testing.T, id domain.ID, projectID domain.ID, trusted bool) (GetResult, error) {
	t.Helper()
	req := GetRequest{Actor: agentActor(), MemoryID: id, IncludeDeleted: true, ProjectID: projectID}
	if trusted {
		req.Actor = personActor()
		return h.trusted.Get(context.Background(), req)
	}
	return h.agent.Get(context.Background(), req)
}

// historyAsProject reads history with the given project.
func (h *t5) historyAsProject(t *testing.T, id domain.ID, projectID domain.ID) (HistoryResult, error) {
	t.Helper()
	return h.agent.History(context.Background(), HistoryRequest{
		Actor: agentActor(), MemoryID: id, ProjectID: projectID,
	})
}

// deleteMemoryOf deletes a memory through the trusted entry with the sensitive
// data reason and returns the preview and the delete result.
func (h *t5) deleteMemoryOf(t *testing.T, id domain.ID, key string) (DeletePreviewResult, DeleteResult) {
	t.Helper()
	p := h.previewFor(t, id)
	res, err := h.deleteFromPreview(t, p, key, domain.ReasonSensitiveData)
	if err != nil {
		t.Fatalf("Delete(%q) = %v", id, err)
	}
	return p, res
}

// assertSameNotFound checks that two errors are the same public answer: the
// same code and field, so a foreign id and an unknown one cannot be told apart.
func assertSameNotFound(t *testing.T, a, b error) {
	t.Helper()
	var ea, eb *domain.Error
	if !errors.As(a, &ea) || !errors.As(b, &eb) {
		t.Fatalf("errors are not *domain.Error: %v / %v", a, b)
	}
	if ea.Code != eb.Code || ea.Field != eb.Field {
		t.Errorf("errors differ: %v vs %v, want the same answer", a, b)
	}
}

// T173 (§14): the deletion record is readable only from its own project (or
// from any project when the memory was global); another project and an unknown
// id give the same not_found on memory_id; the record carries every mark field
// and no content.
func TestT173DeletedRecordOnlyFromItsProject(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveSearch(t, "t173-memory", "El motor de base de datos es SQLite.", folder)
	other := h.saveSearch(t, "t173-other-project", "El motor de base de datos es PostgreSQL.", h.folder(t, "other"))
	_, del := h.deleteMemoryOf(t, saved.MemoryID, "t173-delete")

	// Without include_deleted the deleted id is not_found.
	if _, err := h.getAs(t, saved.MemoryID, false); !domain.IsCode(err, domain.CodeNotFound) {
		t.Errorf("get without include_deleted err = %v, want not_found", err)
	}
	// include_deleted without project_id is invalid_input before any lookup, so
	// it reveals nothing about whether the memory exists.
	_, err := h.getDeletedAs(t, saved.MemoryID, "", true)
	requireCode(t, err, domain.CodeInvalidInput, "project_id")
	_, err = h.getDeletedAs(t, "never-existed", "", true)
	requireCode(t, err, domain.CodeInvalidInput, "project_id")

	// From its own project: the record with every mark field and no content.
	got, err := h.getDeletedAs(t, saved.MemoryID, saved.ProjectID, true)
	if err != nil {
		t.Fatalf("get(include_deleted, own project) = %v", err)
	}
	if got.Deleted == nil {
		t.Fatalf("get result Deleted = nil, want the deletion record")
	}
	rec := got.Deleted
	if rec.MemoryID != saved.MemoryID || rec.MemoryType != domain.MemoryTypeSemantic ||
		rec.Scope != domain.ScopeProject || rec.ProjectID != saved.ProjectID {
		t.Errorf("record identity = %+v", rec)
	}
	if rec.OriginProjectID != "" {
		t.Errorf("record OriginProjectID = %q, want empty for a project memory", rec.OriginProjectID)
	}
	if rec.CreatedAt.IsZero() || rec.ValidFrom.IsZero() {
		t.Errorf("record dates = created %v valid_from %v, want set", rec.CreatedAt, rec.ValidFrom)
	}
	if rec.ValidUntil != nil {
		t.Errorf("record ValidUntil = %v, want nil", rec.ValidUntil)
	}
	if rec.CreatedBy != agentActor() {
		t.Errorf("record CreatedBy = %+v, want the version creator", rec.CreatedBy)
	}
	if rec.LastStatus == "" || rec.ProvenanceLevel == "" || rec.Authority == "" || rec.VersionCount != 1 {
		t.Errorf("record state = %+v, want status, provenance, authority and version count", rec)
	}
	if rec.DeletedAt.IsZero() || !rec.DeletedAt.Equal(del.DeletedAt) {
		t.Errorf("record DeletedAt = %v, want %v", rec.DeletedAt, del.DeletedAt)
	}
	if rec.DeletedByPersonID != personActor().PersonID || rec.DeletedByDeviceID != personActor().DeviceID {
		t.Errorf("record deleted by = %q/%q, want the person and device", rec.DeletedByPersonID, rec.DeletedByDeviceID)
	}
	if rec.ReasonCode != domain.ReasonSensitiveData {
		t.Errorf("record ReasonCode = %q, want sensitive_data", rec.ReasonCode)
	}
	// The record never carries content or any memory version data.
	if got.Content != "" || got.Version != 0 || len(got.Entities) != 0 || len(got.Evidence) != 0 {
		t.Errorf("get(include_deleted) returned memory data: %+v", got)
	}

	// Another project and a never-existed id give the same not_found on
	// memory_id, through both entry points.
	_, foreignErr := h.getDeletedAs(t, saved.MemoryID, other.ProjectID, true)
	_, unknownErr := h.getDeletedAs(t, "never-existed", other.ProjectID, true)
	requireCode(t, foreignErr, domain.CodeNotFound, "memory_id")
	requireCode(t, unknownErr, domain.CodeNotFound, "memory_id")
	assertSameNotFound(t, foreignErr, unknownErr)
	_, agentForeign := h.getDeletedAs(t, saved.MemoryID, other.ProjectID, false)
	requireCode(t, agentForeign, domain.CodeNotFound, "memory_id")

	// An agent may read it too.
	if _, err := h.getDeletedAs(t, saved.MemoryID, saved.ProjectID, false); err != nil {
		t.Errorf("agent get(include_deleted) = %v", err)
	}

	// IncludeDeleted on a living memory gives the normal answer with Deleted nil.
	living, err := h.trusted.Get(context.Background(), GetRequest{
		Actor: personActor(), MemoryID: other.MemoryID, IncludeDeleted: true, ProjectID: other.ProjectID,
	})
	if err != nil {
		t.Fatalf("get(include_deleted, living) = %v", err)
	}
	if living.Deleted != nil {
		t.Errorf("living memory Deleted = %+v, want nil", living.Deleted)
	}
	if living.Content != "El motor de base de datos es PostgreSQL." {
		t.Errorf("living memory Content = %q, want the normal answer", living.Content)
	}
}

// A deleted GLOBAL memory is readable from any project; its origin_project_id
// and replaced/replacing ids are shown only from the mark's project or origin
// project.
func TestT173DeletedGlobalRecordReadableFromAnyProject(t *testing.T) {
	h := newT5(t)
	one := h.folder(t, "one")
	originReq := completeSave("t173-global-origin", "Decidimos usar SQLite en todos los proyectos.", one)
	originReq.Scope = domain.ScopeGlobal
	global, err := h.trustedSave(t, originReq)
	if err != nil {
		t.Fatalf("trusted Save(global) = %v", err)
	}
	h.deleteMemoryOf(t, global.MemoryID, "t173-delete-global")
	otherProject := h.saveSearch(t, "t173-other", "El motor de base de datos es PostgreSQL.", h.folder(t, "other"))

	own, err := h.getDeletedAs(t, global.MemoryID, global.ProjectID, true)
	if err != nil {
		t.Fatalf("get(global deleted, origin project) = %v", err)
	}
	if own.Deleted == nil || own.Deleted.Scope != domain.ScopeGlobal {
		t.Fatalf("global record = %+v, want a global mark", own.Deleted)
	}
	if own.Deleted.OriginProjectID != global.ProjectID {
		t.Errorf("global record OriginProjectID = %q, want the origin project %q", own.Deleted.OriginProjectID, global.ProjectID)
	}

	// From another project the global record is readable, but the origin
	// project is not shown.
	foreign, err := h.getDeletedAs(t, global.MemoryID, otherProject.ProjectID, true)
	if err != nil {
		t.Fatalf("get(global deleted, other project) = %v", err)
	}
	if foreign.Deleted == nil || foreign.Deleted.MemoryID != global.MemoryID {
		t.Fatalf("foreign global record = %+v, want the global mark", foreign.Deleted)
	}
	if foreign.Deleted.OriginProjectID != "" {
		t.Errorf("foreign OriginProjectID = %q, want hidden", foreign.Deleted.OriginProjectID)
	}
}

// T173, §14: history of a deleted memory returns the record under the same
// visibility, with the memory's remaining cases; an empty or foreign project is
// not_found except for a global memory.
func TestT173HistoryOfDeletedMemory(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.confirmedDecision(t, "t173-history", "Decidimos usar SQLite como motor.", folder)
	other := h.saveSearch(t, "t173-history-other", "El motor de base de datos no es SQLite.", folder)
	link, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t173-history-link",
		FromMemoryID:   saved.MemoryID,
		ToMemoryID:     other.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "se contradicen",
	})
	if err != nil {
		t.Fatalf("Link = %v", err)
	}
	h.deleteMemoryOf(t, saved.MemoryID, "t173-history-delete")

	// Its own project: the record and the remaining cases without text.
	hist, err := h.historyAsProject(t, saved.MemoryID, saved.ProjectID)
	if err != nil {
		t.Fatalf("history(deleted, own project) = %v", err)
	}
	if hist.Deleted == nil || hist.Deleted.MemoryID != saved.MemoryID {
		t.Fatalf("history Deleted = %+v, want the record of %q", hist.Deleted, saved.MemoryID)
	}
	if len(hist.Versions) != 0 {
		t.Errorf("history Versions = %+v, want none for a deleted memory", hist.Versions)
	}
	var sawContradiction bool
	for _, c := range hist.Cases {
		if c.CaseID == link.CaseID {
			sawContradiction = true
			if c.Reason != "" || c.ResolutionReason != "" {
				t.Errorf("deleted memory case keeps text: %+v", c)
			}
		}
	}
	if !sawContradiction {
		t.Errorf("history Cases = %+v, want the contradiction case %q kept", hist.Cases, link.CaseID)
	}

	// Empty project and a real other project are not_found.
	_, err = h.historyAsProject(t, saved.MemoryID, "")
	requireCode(t, err, domain.CodeNotFound, "memory_id")
	foreignProject := h.saveSearch(t, "t173-history-foreign", "Otra cosa distinta.", h.folder(t, "other"))
	_, err = h.historyAsProject(t, saved.MemoryID, foreignProject.ProjectID)
	requireCode(t, err, domain.CodeNotFound, "memory_id")

	// A global deleted memory is readable from any project and from an empty
	// project.
	originReq := completeSave("t173-history-global", "Decidimos usar SQLite en todos los proyectos.", folder)
	originReq.Scope = domain.ScopeGlobal
	global, err := h.trustedSave(t, originReq)
	if err != nil {
		t.Fatalf("trusted Save(global) = %v", err)
	}
	h.deleteMemoryOf(t, global.MemoryID, "t173-history-global-delete")
	for _, projectID := range []domain.ID{global.ProjectID, foreignProject.ProjectID, ""} {
		got, err := h.historyAsProject(t, global.MemoryID, projectID)
		if err != nil {
			t.Errorf("history(deleted global, project %q) = %v, want the record", projectID, err)
			continue
		}
		if got.Deleted == nil || got.Deleted.MemoryID != global.MemoryID {
			t.Errorf("history(deleted global, project %q) Deleted = %+v", projectID, got.Deleted)
		}
	}
}

// §14: history of a living memory whose replacement was deleted reports the
// deleted replacement as a neutral entry with its id and deletion date.
func TestHistoryOfLivingMemoryListsDeletedReplacements(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "t173-living", "El motor de base de datos es SQLite.", folder)
	b, err := h.agentSupersede(t, supersedeNewContent("t173-living-b", a.MemoryID, 1,
		"El motor de base de datos es PostgreSQL."))
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	_, del := h.deleteMemoryOf(t, b.MemoryID, "t173-living-delete")

	hist := h.history(t, a.MemoryID)
	if len(hist.DeletedReplacements) != 1 {
		t.Fatalf("history DeletedReplacements = %+v, want one entry", hist.DeletedReplacements)
	}
	entry := hist.DeletedReplacements[0]
	if entry.MemoryID != b.MemoryID {
		t.Errorf("DeletedReplacements[0].MemoryID = %q, want %q", entry.MemoryID, b.MemoryID)
	}
	if !entry.DeletedAt.Equal(del.DeletedAt) {
		t.Errorf("DeletedReplacements[0].DeletedAt = %v, want %v", entry.DeletedAt, del.DeletedAt)
	}
	// A memory never replaced has no deleted replacements.
	other := h.saveSearch(t, "t173-living-other", "El motor de base de datos es MySQL.", folder)
	if got := h.history(t, other.MemoryID); len(got.DeletedReplacements) != 0 {
		t.Errorf("history of never-replaced memory = %+v, want no deleted replacements", got.DeletedReplacements)
	}
}

// T69, review: two concurrent first calls of status with cleanup and the same
// idempotency key: both answer complete (one inserts the key, the other reads
// it again as a replay), one key stored, no invalid_input.
func TestStatusCleanupConcurrentFirstCallsSameKey(t *testing.T) {
	h := newT5(t)
	req := StatusRequest{Actor: personActor(), Cleanup: true, IdempotencyKey: "cleanup-race"}
	type outcome struct {
		res StatusResult
		err error
	}
	results := make(chan outcome, 2)
	start := make(chan struct{})
	for i := 0; i < 2; i++ {
		go func() {
			<-start
			res, err := h.trusted.Status(context.Background(), req)
			results <- outcome{res: res, err: err}
		}()
	}
	close(start)
	for i := 0; i < 2; i++ {
		o := <-results
		if o.err != nil {
			t.Fatalf("concurrent cleanup err = %v, want nil", o.err)
		}
		if o.res.Cleanup != port.PhysicalCleanupComplete {
			t.Errorf("concurrent cleanup result = %q, want complete", o.res.Cleanup)
		}
	}
	db := openRawDB(t, h.dbPath)
	if n := countRows(t, db, "idempotency_keys"); n != 1 {
		t.Errorf("idempotency_keys rows = %d, want 1", n)
	}
}

// §14: history of a deleted GLOBAL memory shows only the cases of the reading
// project or of no project: a contradiction case of P1 naming P1's memory is
// present from P1 without text, and absent from P2 and from an empty project.
func TestT173HistoryOfDeletedGlobalMemoryHidesOtherProjectCases(t *testing.T) {
	h := newT5(t)
	p1Folder := h.folder(t, "p1")
	globalReq := completeSave("t173-gcase-global", "Decidimos usar SQLite en todos los proyectos.", p1Folder)
	globalReq.Scope = domain.ScopeGlobal
	global, err := h.trustedSave(t, globalReq)
	if err != nil {
		t.Fatalf("trusted Save(global) = %v", err)
	}
	// A memory of P1 contradicted with the global one: its contradiction case
	// belongs to P1.
	otherP1 := h.saveSearch(t, "t173-gcase-p1", "El motor de base de datos no es SQLite.", p1Folder)
	link, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t173-gcase-link",
		FromMemoryID:   otherP1.MemoryID,
		ToMemoryID:     global.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "se contradicen",
	})
	if err != nil {
		t.Fatalf("Link = %v", err)
	}
	// A second project P2 and the deletion of the global memory.
	otherP2 := h.saveSearch(t, "t173-gcase-p2", "El motor de base de datos es PostgreSQL.", h.folder(t, "p2"))
	h.deleteMemoryOf(t, global.MemoryID, "t173-gcase-delete")

	hasCase := func(hist HistoryResult, caseID domain.ID) (CaseEntry, bool) {
		for _, c := range hist.Cases {
			if c.CaseID == caseID {
				return c, true
			}
		}
		return CaseEntry{}, false
	}

	// From P1 the case is present and without text.
	histP1, err := h.historyAsProject(t, global.MemoryID, otherP1.ProjectID)
	if err != nil {
		t.Fatalf("history(global deleted, P1) = %v", err)
	}
	c, ok := hasCase(histP1, link.CaseID)
	if !ok {
		t.Fatalf("history(global deleted, P1) cases = %+v, want the P1 contradiction case %q", histP1.Cases, link.CaseID)
	}
	if c.Reason != "" || c.ResolutionReason != "" {
		t.Errorf("P1 contradiction case in deleted history keeps text: %+v", c)
	}

	// From P2 and from an empty project the P1 case is absent.
	for _, projectID := range []domain.ID{otherP2.ProjectID, ""} {
		hist, err := h.historyAsProject(t, global.MemoryID, projectID)
		if err != nil {
			t.Fatalf("history(global deleted, project %q) = %v", projectID, err)
		}
		if _, ok := hasCase(hist, link.CaseID); ok {
			t.Errorf("history(global deleted, project %q) shows P1's case %q: %+v", projectID, link.CaseID, hist.Cases)
		}
	}
}

// cleanupRaceStore forces the lost-race interleaving of statusCleanup: while
// the cleanup runs, another writer stores the same key for another operation,
// so the first insert fails as a duplicate and the re-read must answer
// idempotency_conflict, not invalid_input.
type cleanupRaceStore struct {
	port.MemoryStore
	insert func() error
	done   bool
}

func (s *cleanupRaceStore) PhysicalCleanup(ctx context.Context) (port.PhysicalCleanupResult, error) {
	res, err := s.MemoryStore.PhysicalCleanup(ctx)
	if err != nil {
		return res, err
	}
	if !s.done {
		s.done = true
		if err := s.insert(); err != nil {
			return "", err
		}
	}
	return res, nil
}

func TestStatusCleanupRereadOtherOperationIsIdempotencyConflict(t *testing.T) {
	base := newMemStore()
	var clock port.Clock = newStepClock()
	deps := Dependencies{
		Store:         base,
		Inspector:     nil,
		Clock:         clock,
		IDs:           &seqIDGen{},
		Detector:      secretdetect.New(),
		SchemaVersion: 1,
	}
	race := &cleanupRaceStore{MemoryStore: base}
	race.insert = func() error {
		return base.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			return tx.InsertIdempotencyKey(ctx, port.IdempotencyRecord{
				Key: "cleanup-race-other", Operation: "save", Fingerprint: "other",
				Result: []byte(`{}`), CreatedAt: time.Now().UTC(),
			})
		})
	}
	deps.Store = race
	entry := NewTrustedClientEntry(deps)

	_, err := entry.Status(context.Background(), StatusRequest{
		Actor: personActor(), Cleanup: true, IdempotencyKey: "cleanup-race-other",
	})
	requireCode(t, err, domain.CodeIdempotencyConflict, "idempotency_key")
}

// The recovery of statusCleanup treats a rejected insert as a lost key race
// only when the re-read finds the key: if it is not_found, the original error
// is returned unchanged.
type cleanupNoKeyStore struct {
	port.MemoryStore
	failInsert bool
}

func (s *cleanupNoKeyStore) WithinTx(ctx context.Context, fn func(ctx context.Context, tx port.MemoryTx) error) error {
	return s.MemoryStore.WithinTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		if s.failInsert {
			return domain.NewError(domain.CodeInvalidInput, "some_other_field", nil)
		}
		return fn(ctx, tx)
	})
}

func TestStatusCleanupOriginalErrorWhenKeyNotFoundOnReread(t *testing.T) {
	base := newMemStore()
	store := &cleanupNoKeyStore{MemoryStore: base}
	deps := Dependencies{
		Store:         store,
		Clock:         newStepClock(),
		IDs:           &seqIDGen{},
		Detector:      secretdetect.New(),
		SchemaVersion: 1,
	}
	entry := NewTrustedClientEntry(deps)

	// The read before the cleanup sees no key; the cleanup runs; the insert
	// fails with invalid_input on another field and the re-read finds no key.
	store.failInsert = true
	_, err := entry.Status(context.Background(), StatusRequest{
		Actor: personActor(), Cleanup: true, IdempotencyKey: "cleanup-original",
	})
	requireCode(t, err, domain.CodeInvalidInput, "some_other_field")
}

// R3-003 (§14): for a deleted GLOBAL memory that had replaced another and was
// saved from P1, read from P2 the record shows no project, no origin project
// and no replacement ids; from P1 the origin project and the replacement ids
// are shown.
func TestT173DeletedGlobalRecordHidesProjectAndReplacementIDsFromOtherProject(t *testing.T) {
	h := newT5(t)
	p1Folder := h.folder(t, "p1")
	// A global previous memory and a global replacement saved from P1.
	prevReq := completeSave("r3-prev", "Decidimos usar SQLite en todos los proyectos.", p1Folder)
	prevReq.Scope = domain.ScopeGlobal
	prev, err := h.trustedSave(t, prevReq)
	if err != nil {
		t.Fatalf("trusted Save(prev global) = %v", err)
	}
	nextReq := supersedeNewContent("r3-next", prev.MemoryID, 1, "Decidimos usar PostgreSQL en todos los proyectos.")
	nextReq.ValidFrom = nil
	next, err := h.trustedSupersede(t, nextReq)
	if err != nil {
		t.Fatalf("trusted Supersede(global) = %v", err)
	}
	otherP2 := h.saveSearch(t, "r3-p2", "El motor de base de datos es MySQL.", h.folder(t, "p2"))
	h.deleteMemoryOf(t, next.MemoryID, "r3-delete-next")

	// From P1: origin project and the replaced id are present.
	own, err := h.getDeletedAs(t, next.MemoryID, prev.ProjectID, true)
	if err != nil {
		t.Fatalf("get(deleted global, P1) = %v", err)
	}
	if own.Deleted == nil {
		t.Fatal("get(deleted global, P1) Deleted = nil")
	}
	if own.Deleted.OriginProjectID != prev.ProjectID {
		t.Errorf("P1 OriginProjectID = %q, want %q", own.Deleted.OriginProjectID, prev.ProjectID)
	}
	if len(own.Deleted.ReplacedMemoryIDs) != 1 || own.Deleted.ReplacedMemoryIDs[0] != prev.MemoryID {
		t.Errorf("P1 ReplacedMemoryIDs = %v, want [%q]", own.Deleted.ReplacedMemoryIDs, prev.MemoryID)
	}
	if len(own.Deleted.ReplacingMemoryIDs) != 0 {
		t.Errorf("P1 ReplacingMemoryIDs = %v, want empty (nothing replaced it)", own.Deleted.ReplacingMemoryIDs)
	}
	if own.Deleted.ProjectID != "" {
		t.Errorf("P1 ProjectID = %q, want empty for a global mark", own.Deleted.ProjectID)
	}

	// From P2: project, origin project and replacement ids are all empty.
	foreign, err := h.getDeletedAs(t, next.MemoryID, otherP2.ProjectID, true)
	if err != nil {
		t.Fatalf("get(deleted global, P2) = %v", err)
	}
	if foreign.Deleted == nil {
		t.Fatal("get(deleted global, P2) Deleted = nil")
	}
	rec := foreign.Deleted
	if rec.ProjectID != "" || rec.OriginProjectID != "" {
		t.Errorf("P2 ProjectID/OriginProjectID = %q/%q, want both empty", rec.ProjectID, rec.OriginProjectID)
	}
	if len(rec.ReplacedMemoryIDs) != 0 || len(rec.ReplacingMemoryIDs) != 0 {
		t.Errorf("P2 Replaced/Replacing ids = %v/%v, want both empty", rec.ReplacedMemoryIDs, rec.ReplacingMemoryIDs)
	}
}
