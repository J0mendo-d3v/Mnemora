package app

import (
	"context"
	"errors"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/adapter/secretdetect"
	"github.com/J0mendo-d3v/Mnemora/internal/adapter/sqlite"
	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// port.MemoryTx is embedded in the failing wrapper and satisfies the rest of
// the port through the real store.
var _ port.MemoryTx = (*failingTx)(nil)

// get returns the current memory with its version, effective provenance and
// authority, entities, missing fields, origin project and location data; it
// never writes and an unknown id is not_found.
func TestT5GetReturnsCurrentMemoryAndWritesNothing(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("get-1", "El motor de base de datos es SQLite.", folder)
	req.RetrievalCue = ""
	req.Entities = []EntityInput{{Name: "Motor", Kind: "component"}}
	res, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	before := tableCounts(t, h.dbPath)

	got, err := h.getAs(t, res.MemoryID, true)
	if err != nil {
		t.Fatalf("Get = %v", err)
	}
	if got.MemoryID != res.MemoryID {
		t.Errorf("MemoryID = %q, want %q", got.MemoryID, res.MemoryID)
	}
	if got.Version != 1 || got.Status != domain.StatusPreliminary {
		t.Errorf("version/status = %d/%q, want 1/preliminary", got.Version, got.Status)
	}
	if got.ProjectID != res.ProjectID {
		t.Errorf("ProjectID = %q, want %q", got.ProjectID, res.ProjectID)
	}
	if got.OriginProjectID != "" {
		t.Errorf("OriginProjectID = %q, want empty for a project memory", got.OriginProjectID)
	}
	if got.WorktreePath != "" {
		t.Errorf("WorktreePath = %q, want empty for a folder without Git", got.WorktreePath)
	}
	if got.Scope != domain.ScopeProject {
		t.Errorf("Scope = %q, want project", got.Scope)
	}
	if got.ProvenanceLevel != domain.ProvenanceDeclared || got.Authority != domain.AuthorityAgentDeclared {
		t.Errorf("provenance/authority = %q/%q, want declared/agent_declared", got.ProvenanceLevel, got.Authority)
	}
	if got.DecisionConfirmation != domain.DecisionNotApplicable {
		t.Errorf("DecisionConfirmation = %q, want not_applicable", got.DecisionConfirmation)
	}
	if !reflect.DeepEqual(got.MissingFields, []string{"retrieval_cue"}) {
		t.Errorf("MissingFields = %#v, want [retrieval_cue]", got.MissingFields)
	}
	if len(got.Entities) != 1 || got.Entities[0].Name() != "Motor" {
		t.Errorf("Entities = %+v, want Motor", got.Entities)
	}
	if len(got.Locations) != 1 || got.Locations[0].Path != realPath(t, folder) {
		t.Errorf("Locations = %+v, want the project location", got.Locations)
	}
	if got.ValidFrom.IsZero() || !got.ValidFrom.Equal(got.CreatedAt) {
		t.Errorf("ValidFrom = %v, CreatedAt = %v, want equal", got.ValidFrom, got.CreatedAt)
	}
	if got.UpdatedAt.IsZero() {
		t.Error("UpdatedAt is zero")
	}
	if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, before) {
		t.Errorf("get wrote to the store: %v -> %v", before, after)
	}

	// Unknown id is not_found, on both entry points.
	for _, trusted := range []bool{false, true} {
		_, err := h.getAs(t, "no-such-memory", trusted)
		requireCode(t, err, domain.CodeNotFound, "")
	}
	// An empty id is invalid_input.
	if _, err := h.agent.Get(context.Background(), GetRequest{Actor: agentActor()}); !domain.IsCode(err, domain.CodeInvalidInput) {
		t.Errorf("Get without memory_id = %v, want invalid_input", err)
	}
	// include_deleted on a living memory needs project_id (§14): absent it is
	// invalid_input before any lookup; with it the normal answer comes back
	// with no deletion record.
	_, err = h.agent.Get(context.Background(), GetRequest{
		Actor: agentActor(), MemoryID: res.MemoryID, IncludeDeleted: true,
	})
	requireCode(t, err, domain.CodeInvalidInput, "project_id")
	living, err := h.agent.Get(context.Background(), GetRequest{
		Actor: agentActor(), MemoryID: res.MemoryID, IncludeDeleted: true, ProjectID: res.ProjectID,
	})
	if err != nil {
		t.Fatalf("Get(include_deleted, living) = %v", err)
	}
	if living.Deleted != nil || living.MemoryID != res.MemoryID {
		t.Errorf("Get(include_deleted, living) = %+v, want the normal answer and Deleted nil", living)
	}
}

// history returns every version in order with number, date, actor (kind,
// person, agent, device; agent_id marked as informed, not verified), origin
// provenance level and the fields that changed; it never writes.
func TestT5HistoryReturnsVersionsActorsAndChangedFields(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	res, err := h.agentSave(t, completeSave("hist-1", "El motor de base de datos es SQLite.", folder))
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	before := tableCounts(t, h.dbPath)

	hist, err := h.historyAs(t, res.MemoryID, true)
	if err != nil {
		t.Fatalf("History = %v", err)
	}
	if hist.MemoryID != res.MemoryID {
		t.Errorf("MemoryID = %q, want %q", hist.MemoryID, res.MemoryID)
	}
	if len(hist.Versions) != 1 {
		t.Fatalf("Versions = %d, want 1", len(hist.Versions))
	}
	v := hist.Versions[0]
	if v.Number != 1 {
		t.Errorf("Number = %d, want 1", v.Number)
	}
	if v.Date.IsZero() {
		t.Error("Date is zero")
	}
	if v.ActorKind != domain.ActorAgent || v.AgentID != "agent-1" || v.DeviceID != "device-1" || v.PersonID != "" {
		t.Errorf("actor = kind %q person %q agent %q device %q", v.ActorKind, v.PersonID, v.AgentID, v.DeviceID)
	}
	if !v.AgentIDUnverified {
		t.Error("AgentIDUnverified = false; agent_id is informed by the client, not verified")
	}
	if v.ProvenanceLevel != domain.ProvenanceDeclared {
		t.Errorf("origin provenance = %q, want declared", v.ProvenanceLevel)
	}
	if len(v.ChangedFields) != 0 {
		t.Errorf("ChangedFields of the first version = %v, want empty: there is nothing before it", v.ChangedFields)
	}
	if v.Content != "El motor de base de datos es SQLite." || v.Source != "agent" {
		t.Errorf("snapshot = content %q source %q", v.Content, v.Source)
	}
	if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, before) {
		t.Errorf("history wrote to the store: %v -> %v", before, after)
	}

	// Unknown id is not_found on both entry points; empty id invalid_input.
	for _, trusted := range []bool{false, true} {
		_, err := h.historyAs(t, "no-such-memory", trusted)
		requireCode(t, err, domain.CodeNotFound, "")
	}
	if _, err := h.agent.History(context.Background(), HistoryRequest{Actor: agentActor()}); !domain.IsCode(err, domain.CodeInvalidInput) {
		t.Errorf("History without memory_id = %v, want invalid_input", err)
	}
}

// The history of a memory with several versions lists them in ascending order
// and names the changed fields against the previous version. The versions are
// inserted straight through the store because update belongs to T6.
func TestT5HistoryOrdersVersionsAndReportsChangedFields(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	res, err := h.agentSave(t, completeSave("hist-multi", "El motor de base de datos es SQLite.", folder))
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		previous, err := tx.Version(ctx, res.MemoryID, 1)
		if err != nil {
			return err
		}
		record, err := tx.CurrentMemory(ctx, res.MemoryID)
		if err != nil {
			return err
		}
		now := time.Now().UTC()
		next, err := domain.NewVersion(domain.VersionInput{
			ID:              h.deps.IDs.NewID(),
			Version:         1,
			Actor:           personActor(),
			CreatedAt:       now,
			MemoryID:        res.MemoryID,
			VersionNumber:   2,
			Content:         "El motor de base de datos es SQLite con FTS5.",
			Source:          previous.Source(),
			MemoryType:      previous.MemoryType(),
			ProvenanceLevel: domain.ProvenanceDeclared,
			EpistemicStatus: previous.EpistemicStatus(),
			RetrievalCue:    previous.RetrievalCue(),
			Relevance:       previous.Relevance(),
			ValidFrom:       previous.ValidFrom(),
			ValidUntil:      previous.ValidUntil(),
		})
		if err != nil {
			return err
		}
		if err := tx.InsertVersion(ctx, next); err != nil {
			return err
		}
		record.CurrentVersion = 2
		record.Version = 2
		record.UpdatedAt = now
		return tx.UpdateMemory(ctx, record)
	}); err != nil {
		t.Fatalf("insert version 2: %v", err)
	}

	hist := h.history(t, res.MemoryID)
	if len(hist.Versions) != 2 {
		t.Fatalf("Versions = %d, want 2", len(hist.Versions))
	}
	if hist.Versions[0].Number != 1 || hist.Versions[1].Number != 2 {
		t.Fatalf("order = %d, %d, want 1 then 2", hist.Versions[0].Number, hist.Versions[1].Number)
	}
	if !reflect.DeepEqual(hist.Versions[1].ChangedFields, []string{"content"}) {
		t.Errorf("ChangedFields = %v, want [content]", hist.Versions[1].ChangedFields)
	}
	if hist.Versions[1].ActorKind != domain.ActorPerson || hist.Versions[1].PersonID != "person-1" || hist.Versions[1].AgentIDUnverified {
		t.Errorf("second version actor = %+v", hist.Versions[1])
	}
	if hist.Versions[0].Content != "El motor de base de datos es SQLite." {
		t.Errorf("first version content changed: %q", hist.Versions[0].Content)
	}
	// get now returns the current version 2.
	got := h.get(t, res.MemoryID)
	if got.Version != 2 || !strings.Contains(got.Content, "FTS5") {
		t.Errorf("get = version %d content %q, want version 2", got.Version, got.Content)
	}
}

// Reopening the store returns the same data: versions, entities and
// history survive a close and a fresh open.
func TestT5ReopeningTheStoreReturnsTheSameData(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("reopen-1", "El motor de base de datos es SQLite.", folder)
	req.Entities = []EntityInput{{Name: "Motor", Kind: "component"}}
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	beforeGet := h.get(t, saved.MemoryID)
	beforeHistory := h.history(t, saved.MemoryID)
	if err := h.store.Close(); err != nil {
		t.Fatalf("Close = %v", err)
	}

	reopened, err := sqlite.Open(context.Background(), h.dbPath, sqlite.Options{BusyTimeout: 5 * time.Second})
	if err != nil {
		t.Fatalf("reopen = %v", err)
	}
	t.Cleanup(func() { _ = reopened.Close() })
	next := newT5WithStore(t, reopened, h.dbPath, filepath.Dir(folder))

	afterGet := next.get(t, saved.MemoryID)
	if !reflect.DeepEqual(afterGet, beforeGet) {
		t.Errorf("get after reopen differs:\n before %+v\n after  %+v", beforeGet, afterGet)
	}
	afterHistory := next.history(t, saved.MemoryID)
	if !reflect.DeepEqual(afterHistory, beforeHistory) {
		t.Errorf("history after reopen differs:\n before %+v\n after  %+v", beforeHistory, afterHistory)
	}
	// The idempotency key still answers the same result.
	again, err := next.agentSave(t, req)
	if err != nil {
		t.Fatalf("retry after reopen = %v", err)
	}
	if again.MemoryID != saved.MemoryID {
		t.Errorf("retry after reopen = %q, want %q", again.MemoryID, saved.MemoryID)
	}
	// And the folder still resolves to the same project.
	third, err := next.agentSave(t, completeSave("reopen-2", "Otra memoria tras reabrir.", folder))
	if err != nil {
		t.Fatalf("second save after reopen = %v", err)
	}
	if third.ProjectID != saved.ProjectID || third.ProjectCreated {
		t.Errorf("save after reopen = %+v, want project %q", third, saved.ProjectID)
	}
}

// A rejected write leaves nothing, at every step of the write. The failures
// are injected with the in-memory store only where the failure must be
// injected (the clean path is covered against the real SQLite store above).
func TestT5FailureAtEachWriteStepLeavesNothing(t *testing.T) {
	steps := []string{"InsertProject", "InsertEntity", "PutMemory", "InsertVersion", "LinkEntity", "InsertIdempotencyKey"}
	for _, step := range steps {
		t.Run(step, func(t *testing.T) {
			h := newHarness(t)
			store := &failingStore{memStore: h.store, failOn: step}
			entry := NewAgentEntry(Dependencies{
				Store: store, Inspector: h.inspector, Clock: h.clock, IDs: h.ids,
				Detector: secretdetect.New(), SchemaVersion: 1,
			})
			folder := t.TempDir()
			req := completeSave("fail-"+step, "El motor de base de datos es SQLite.", folder)
			req.Actor = agentActor()
			req.Entities = []EntityInput{{Name: "Motor", Kind: "component"}}
			_, err := entry.Save(context.Background(), req)
			if !errors.Is(err, errInjected) {
				t.Fatalf("Save = %v, want the injected failure", err)
			}
			if h.store.countProjects() != 0 || h.store.countLocations() != 0 ||
				h.store.countIdempotencyKeys() != 0 {
				t.Fatalf("%s: failed write left rows: projects=%d locations=%d keys=%d",
					step, h.store.countProjects(), h.store.countLocations(), h.store.countIdempotencyKeys())
			}
			if len(h.store.state.confirmations) != 0 {
				t.Fatalf("%s: failed write left confirmations", step)
			}
		})
	}
}

var errInjected = errors.New("injected failure")

// failingStore wraps a MemoryStore and fails one named port method, so a test
// proves the write transaction rolls back everything before it, not just its
// own step.
type failingStore struct {
	*memStore
	failOn string
}

func (s *failingStore) WithinTx(ctx context.Context, fn func(context.Context, port.MemoryTx) error) error {
	return s.memStore.WithinTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		return fn(ctx, &failingTx{MemoryTx: tx, failOn: s.failOn})
	})
}

type failingTx struct {
	port.MemoryTx
	failOn string
}

func (t *failingTx) InsertProject(ctx context.Context, project port.ProjectRecord, first port.ProjectLocationRecord) (port.ProjectRecord, port.ProjectLocationRecord, error) {
	if t.failOn == "InsertProject" {
		return port.ProjectRecord{}, port.ProjectLocationRecord{}, errInjected
	}
	return t.MemoryTx.InsertProject(ctx, project, first)
}

func (t *failingTx) InsertEntity(ctx context.Context, entity domain.Entity) (domain.Entity, error) {
	if t.failOn == "InsertEntity" {
		return domain.Entity{}, errInjected
	}
	return t.MemoryTx.InsertEntity(ctx, entity)
}

func (t *failingTx) PutMemory(ctx context.Context, record port.MemoryRecord) error {
	if t.failOn == "PutMemory" {
		return errInjected
	}
	return t.MemoryTx.PutMemory(ctx, record)
}

func (t *failingTx) InsertVersion(ctx context.Context, version domain.MemoryVersion) error {
	if t.failOn == "InsertVersion" {
		return errInjected
	}
	return t.MemoryTx.InsertVersion(ctx, version)
}

func (t *failingTx) LinkEntity(ctx context.Context, link port.MemoryEntityLink) error {
	if t.failOn == "LinkEntity" {
		return errInjected
	}
	return t.MemoryTx.LinkEntity(ctx, link)
}

func (t *failingTx) InsertIdempotencyKey(ctx context.Context, record port.IdempotencyRecord) error {
	if t.failOn == "InsertIdempotencyKey" {
		return errInjected
	}
	return t.MemoryTx.InsertIdempotencyKey(ctx, record)
}

// The store is the real SQLite one for the failure-free path; the injection
// test above proves the rollback. This test repeats the same guarantee with
// a real store and a rejected write after a successful one: the rejected write
// leaves the store exactly as it was.
func TestT5RejectedWritesLeaveTheSQLiteStoreUnchanged(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	first, err := h.agentSave(t, completeSave("unchanged-1", "El motor de base de datos es SQLite.", folder))
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	before := tableCounts(t, h.dbPath)

	// A second folder that would create a project if the write were not
	// atomic: the memory fails at the version insert and the project must go.
	newFolder := h.folder(t, "would-create")
	bad := completeSave("unchanged-2", "Memoria que falla al final.", newFolder)
	same := time.Now().UTC()
	bad.ValidFrom = &same
	bad.ValidUntil = &same
	_, err = h.agentSave(t, bad)
	requireCode(t, err, domain.CodeInvalidInput, "valid_until")
	if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, before) {
		t.Errorf("a rejected save changed the store: %v -> %v", before, after)
	}
	// get of the first memory is unchanged and no key was stored for the
	// rejected request.
	again := h.get(t, first.MemoryID)
	if again.Content != "El motor de base de datos es SQLite." {
		t.Errorf("first memory content changed: %q", again.Content)
	}
	db := openRawDB(t, h.dbPath)
	var keys int
	if err := db.QueryRow("SELECT count(*) FROM idempotency_keys WHERE key = ?", "unchanged-2").Scan(&keys); err != nil {
		t.Fatalf("read keys: %v", err)
	}
	if keys != 0 {
		t.Errorf("rejected write stored %d idempotency keys, want 0", keys)
	}
}

// An entity whose name or kind loses its meaning after filtering cannot be
// stored: it is invalid_input and nothing is written.
func TestT5EntityLosingItsMeaningIsInvalidInput(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("entity-lost", "El motor de base de datos es SQLite.", folder)
	req.Entities = []EntityInput{{Name: fakeSecrets()[port.SecretToken], Kind: "component"}}
	_, err := h.agentSave(t, req)
	requireCode(t, err, domain.CodeInvalidInput, "entities")
	assertStoreEmpty(t, h.dbPath)
}
