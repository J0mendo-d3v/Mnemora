package app

import (
	"context"
	"errors"
	"reflect"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/adapter/secretdetect"
	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

func ptr[T any](v T) *T { return &v }

func (h *t5) agentUpdate(t *testing.T, req UpdateRequest) (UpdateResult, error) {
	t.Helper()
	if req.Actor == (domain.Actor{}) {
		req.Actor = agentActor()
	}
	return h.agent.Update(context.Background(), req)
}

func (h *t5) trustedUpdate(t *testing.T, req UpdateRequest) (UpdateResult, error) {
	t.Helper()
	if req.Actor == (domain.Actor{}) {
		req.Actor = personActor()
	}
	return h.trusted.Update(context.Background(), req)
}

// saveOne stores one complete memory in a fresh folder and returns it.
func (h *t5) saveOne(t *testing.T, key, content string) SaveResult {
	t.Helper()
	res, err := h.agentSave(t, completeSave(key, content, h.folder(t, "notes-"+key)))
	if err != nil {
		t.Fatalf("Save(%s) = %v", key, err)
	}
	return res
}

// T12 (update part) and T13: completing the expected fields of a preliminary
// memory makes it active and empties missing_fields; the result reports it.
func TestT6UpdateCompletesPreliminaryMemory(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("t13", "El motor de base de datos es SQLite.", folder)
	req.RetrievalCue = ""
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if saved.Status != domain.StatusPreliminary {
		t.Fatalf("Save Status = %q, want preliminary", saved.Status)
	}

	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t13-update",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		RetrievalCue:    ptr("cuando se pregunte por el motor"),
	})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	if res.UnchangedVersion {
		t.Error("UnchangedVersion = true, want false: the version changed")
	}
	if res.Version != 2 {
		t.Errorf("Version = %d, want 2", res.Version)
	}
	if res.Status != domain.StatusActive {
		t.Errorf("Status = %q, want active", res.Status)
	}
	if len(res.MissingFields) != 0 {
		t.Errorf("MissingFields = %v, want empty", res.MissingFields)
	}
	if !reflect.DeepEqual(res.ChangedFields, []string{"retrieval_cue"}) {
		t.Errorf("ChangedFields = %#v, want [retrieval_cue]", res.ChangedFields)
	}
	if !reflect.DeepEqual(res.EmptyFields, []string{"entities", "evidence"}) {
		t.Errorf("EmptyFields = %#v, want [entities evidence]", res.EmptyFields)
	}
	got := h.get(t, saved.MemoryID)
	if got.Version != 2 || got.Status != domain.StatusActive || len(got.MissingFields) != 0 {
		t.Errorf("get = version %d status %q missing %v, want 2 active []", got.Version, got.Status, got.MissingFields)
	}
	if got.RetrievalCue != "cuando se pregunte por el motor" {
		t.Errorf("get RetrievalCue = %q, want the new value", got.RetrievalCue)
	}

	// Removing an expected field makes the memory preliminary again.
	res, err = h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t13-remove",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 2,
		Relevance:       ptr("   "),
	})
	if err != nil {
		t.Fatalf("Update removing relevance = %v", err)
	}
	if res.Status != domain.StatusPreliminary {
		t.Errorf("Status = %q, want preliminary after clearing an expected field", res.Status)
	}
	if !reflect.DeepEqual(res.MissingFields, []string{"relevance"}) {
		t.Errorf("MissingFields = %#v, want [relevance]", res.MissingFields)
	}
}

// T47: the previous version stays byte for byte the same in history, and
// history shows both versions with their changed fields.
func TestT6UpdateKeepsPreviousVersionUnchanged(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved, err := h.agentSave(t, completeSave("t47", "El motor de base de datos es SQLite.", folder))
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	before := h.history(t, saved.MemoryID)

	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t47-update",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("El motor de base de datos es SQLite con FTS5."),
		Source:          ptr("informe del agente"),
	})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	if res.Version != 2 {
		t.Fatalf("Version = %d, want 2", res.Version)
	}
	if !reflect.DeepEqual(res.ChangedFields, []string{"content", "source"}) {
		t.Errorf("ChangedFields = %#v, want [content source]", res.ChangedFields)
	}
	after := h.history(t, saved.MemoryID)
	if len(after.Versions) != 2 {
		t.Fatalf("history versions = %d, want 2", len(after.Versions))
	}
	if !reflect.DeepEqual(after.Versions[0], before.Versions[0]) {
		t.Errorf("version 1 changed in history:\n before %+v\n after  %+v", before.Versions[0], after.Versions[0])
	}
	v2 := after.Versions[1]
	if v2.Number != 2 || v2.Content != "El motor de base de datos es SQLite con FTS5." || v2.Source != "informe del agente" {
		t.Errorf("version 2 = %+v", v2)
	}
	if !reflect.DeepEqual(v2.ChangedFields, []string{"content", "source"}) {
		t.Errorf("version 2 ChangedFields = %#v, want [content source]", v2.ChangedFields)
	}
	if v2.ActorKind != domain.ActorAgent || v2.AgentID != "agent-1" || !v2.AgentIDUnverified {
		t.Errorf("version 2 actor = %+v, want the agent of the update marked unverified", v2)
	}
	if v2.ProvenanceLevel != domain.ProvenanceDeclared {
		t.Errorf("version 2 origin provenance = %q, want declared", v2.ProvenanceLevel)
	}
	// get now returns version 2; version 1's content is still reachable in
	// history and through the store by number.
	got := h.get(t, saved.MemoryID)
	if got.Version != 2 || !strings.Contains(got.Content, "FTS5") {
		t.Errorf("get = version %d content %q", got.Version, got.Content)
	}
	var v1 domain.MemoryVersion
	if err := h.store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		v1, err = tx.Version(ctx, saved.MemoryID, 1)
		return err
	}); err != nil {
		t.Fatalf("Version(1) = %v", err)
	}
	if v1.Content() != "El motor de base de datos es SQLite." || v1.Source() != "agent" {
		t.Errorf("version 1 row changed: content %q source %q", v1.Content(), v1.Source())
	}
}

// T04: expected_version older than the current one is version_conflict with
// the current number in the data, nothing written and no key stored.
func TestT6UpdateExpectedVersionConflict(t *testing.T) {
	h := newT5(t)
	saved := h.saveOne(t, "t04", "El motor de base de datos es SQLite.")

	first, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t04-first",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("El motor de base de datos es SQLite 3."),
	})
	if err != nil {
		t.Fatalf("first Update = %v", err)
	}
	if first.Version != 2 {
		t.Fatalf("first Version = %d, want 2", first.Version)
	}
	before := tableCounts(t, h.dbPath)

	_, err = h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t04-stale",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("No debe guardarse."),
	})
	requireCode(t, err, domain.CodeVersionConflict, "expected_version")
	var de *domain.Error
	if !errors.As(err, &de) {
		t.Fatalf("err = %v, want *domain.Error", err)
	}
	if de.Data["current_version"] != 2 {
		t.Errorf("data[current_version] = %v, want 2", de.Data["current_version"])
	}
	if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, before) {
		t.Errorf("a conflicting update wrote: %v -> %v", before, after)
	}
	// The current version and its content are unchanged.
	got := h.get(t, saved.MemoryID)
	if got.Version != 2 || got.Content != "El motor de base de datos es SQLite 3." {
		t.Errorf("get = version %d content %q, want version 2 unchanged", got.Version, got.Content)
	}
	// A rejected write stores no key: the same key is evaluated again and the
	// stale version still conflicts.
	_, err = h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t04-stale",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("No debe guardarse."),
	})
	requireCode(t, err, domain.CodeVersionConflict, "expected_version")
	if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, before) {
		t.Errorf("a conflicting retry wrote: %v -> %v", before, after)
	}
}

// T99: a rejected write stores no idempotency key, so a retry with the same
// key is evaluated afresh. Correcting expected_version after a version_conflict
// and keeping the key succeeds and creates exactly one new version; the
// rejected attempt stored no key and changed nothing.
func TestT99UpdateRetryAfterVersionConflictWithSameKeyIsEvaluatedAfresh(t *testing.T) {
	h := newT5(t)
	saved := h.saveOne(t, "t99", "El motor de base de datos es SQLite.")

	first, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t99-first",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("El motor de base de datos es SQLite 3."),
	})
	if err != nil {
		t.Fatalf("first Update = %v", err)
	}
	if first.Version != 2 {
		t.Fatalf("first Version = %d, want 2", first.Version)
	}

	before := tableCounts(t, h.dbPath)
	rejected := UpdateRequest{
		IdempotencyKey:  "t99-retry",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("El motor de base de datos es SQLite 4."),
	}
	_, err = h.agentUpdate(t, rejected)
	requireCode(t, err, domain.CodeVersionConflict, "expected_version")
	if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, before) {
		t.Errorf("a conflicting update wrote: %v -> %v", before, after)
	}
	if got := h.get(t, saved.MemoryID); got.Version != 2 || got.Content != "El motor de base de datos es SQLite 3." {
		t.Errorf("get after conflict = version %d content %q, want version 2 unchanged", got.Version, got.Content)
	}

	// Retrying with the same key but the corrected expected_version is a fresh
	// write: it succeeds and creates exactly one new version.
	retried := rejected
	retried.ExpectedVersion = 2
	res, err := h.agentUpdate(t, retried)
	if err != nil {
		t.Fatalf("retry with corrected expected_version = %v", err)
	}
	if res.UnchangedVersion || res.Version != 3 {
		t.Errorf("retry = %+v, want a new version 3", res)
	}
	if res.MemoryID != saved.MemoryID {
		t.Errorf("retry MemoryID = %q, want %q", res.MemoryID, saved.MemoryID)
	}
	hist := h.history(t, saved.MemoryID)
	if len(hist.Versions) != 3 {
		t.Fatalf("history versions = %d, want 3", len(hist.Versions))
	}
	if hist.Versions[2].Number != 3 || hist.Versions[2].Content != "El motor de base de datos es SQLite 4." {
		t.Errorf("version 3 = %+v, want the retried content", hist.Versions[2])
	}
	if got := h.get(t, saved.MemoryID); got.Version != 3 || got.Content != "El motor de base de datos es SQLite 4." {
		t.Errorf("get = version %d content %q, want version 3 with the retried content", got.Version, got.Content)
	}
	after := tableCounts(t, h.dbPath)
	if after["memory_versions"] != before["memory_versions"]+1 || after["idempotency_keys"] != before["idempotency_keys"]+1 {
		t.Errorf("counts after retry = %v, want one new version and one stored key over %v", after, before)
	}

	// The key now belongs to the successful retry: repeating it answers the
	// same result and creates no further version.
	again, err := h.agentUpdate(t, retried)
	if err != nil {
		t.Fatalf("retry of the successful request = %v", err)
	}
	if !reflect.DeepEqual(again, res) {
		t.Errorf("idempotent retry = %+v, want the first %+v", again, res)
	}
	if final := tableCounts(t, h.dbPath); !reflect.DeepEqual(final, after) {
		t.Errorf("idempotent retry wrote: %v -> %v", after, final)
	}
}

// Two concurrent updates with the same expected version: exactly one wins.
func TestT6ConcurrentUpdatesWithSameExpectedVersionOneWins(t *testing.T) {
	h := newT5(t)
	saved := h.saveOne(t, "race", "El motor de base de datos es SQLite.")
	const workers = 4
	results := make([]UpdateResult, workers)
	errs := make([]error, workers)
	var wg sync.WaitGroup
	for i := 0; i < workers; i++ {
		wg.Add(1)
		go func(index int) {
			defer wg.Done()
			results[index], errs[index] = h.agent.Update(context.Background(), UpdateRequest{
				Actor:           agentActor(),
				IdempotencyKey:  "race-" + string(rune('a'+index)),
				MemoryID:        saved.MemoryID,
				ExpectedVersion: 1,
				Content:         ptr("Contenido ganador numero " + string(rune('a'+index)) + " del motor."),
			})
		}(i)
	}
	wg.Wait()
	winners := 0
	conflicts := 0
	for i := 0; i < workers; i++ {
		switch {
		case errs[i] == nil:
			winners++
		case domain.IsCode(errs[i], domain.CodeVersionConflict):
			conflicts++
		default:
			t.Fatalf("worker %d unexpected error: %v", i, errs[i])
		}
	}
	if winners != 1 || conflicts != workers-1 {
		t.Fatalf("winners=%d conflicts=%d, want 1 and %d", winners, conflicts, workers-1)
	}
	hist := h.history(t, saved.MemoryID)
	if len(hist.Versions) != 2 {
		t.Fatalf("history versions = %d, want exactly 2", len(hist.Versions))
	}
	got := h.get(t, saved.MemoryID)
	if got.Version != 2 {
		t.Errorf("current version = %d, want 2", got.Version)
	}
}

// Absent fields keep their value; optional fields can be set, moved and
// cleared with pointers; content and source cannot be cleared.
func TestT6UpdateAbsentKeepsAndPointersClear(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	until := time.Now().UTC().Add(24 * time.Hour)
	confidence := domain.ConfidenceHigh
	req := completeSave("keep", "El motor de base de datos es SQLite.", folder)
	req.ScopeComponent = "motor"
	req.Confidence = &confidence
	req.ValidUntil = &until
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}

	// Change only the content: everything else stays.
	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "keep-1",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("El motor de base de datos es SQLite 3."),
	})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	if !reflect.DeepEqual(res.ChangedFields, []string{"content"}) {
		t.Errorf("ChangedFields = %#v, want [content]", res.ChangedFields)
	}
	got := h.get(t, saved.MemoryID)
	if got.ScopeComponent != "motor" || got.RetrievalCue != req.RetrievalCue || got.Relevance != req.Relevance ||
		got.MemoryType != req.MemoryType || got.Source != req.Source ||
		got.EpistemicStatus != req.EpistemicStatus || got.Confidence == nil || *got.Confidence != domain.ConfidenceHigh ||
		got.ValidUntil == nil || !got.ValidUntil.Equal(until) {
		t.Errorf("absent fields changed: %+v", got)
	}

	// A pointer to empty clears an optional field; a pointer to a new value
	// sets it. valid_until can be moved and cleared.
	newUntil := until.Add(48 * time.Hour)
	res, err = h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "keep-2",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 2,
		ScopeComponent:  ptr(""),
		Confidence:      ptr(domain.Confidence("")),
		ValidUntil:      OptionalTime{Present: true, At: &newUntil},
	})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	wantChanged := []string{"confidence", "valid_until", "scope_component"}
	if !reflect.DeepEqual(res.ChangedFields, wantChanged) {
		t.Errorf("ChangedFields = %#v, want %#v", res.ChangedFields, wantChanged)
	}
	got = h.get(t, saved.MemoryID)
	if got.ScopeComponent != "" {
		t.Errorf("ScopeComponent = %q, want cleared", got.ScopeComponent)
	}
	if got.Confidence != nil {
		t.Errorf("Confidence = %v, want cleared", *got.Confidence)
	}
	if got.ValidUntil == nil || !got.ValidUntil.Equal(newUntil) {
		t.Errorf("ValidUntil = %v, want %v", got.ValidUntil, newUntil)
	}

	// Clear valid_until with Present true and At nil.
	res, err = h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "keep-3",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 3,
		ValidUntil:      OptionalTime{Present: true},
	})
	if err != nil {
		t.Fatalf("Update clearing valid_until = %v", err)
	}
	if !reflect.DeepEqual(res.ChangedFields, []string{"valid_until"}) {
		t.Errorf("ChangedFields = %#v, want [valid_until]", res.ChangedFields)
	}
	if got := h.get(t, saved.MemoryID); got.ValidUntil != nil {
		t.Errorf("ValidUntil = %v, want nil after clearing", got.ValidUntil)
	}

	// Content and source cannot be cleared.
	for _, tc := range []struct {
		name  string
		shape func(*UpdateRequest)
		field string
	}{
		{"empty content", func(r *UpdateRequest) { r.Content = ptr("") }, "content"},
		{"whitespace content", func(r *UpdateRequest) { r.Content = ptr(" \t\n ") }, "content"},
		{"empty source", func(r *UpdateRequest) { r.Source = ptr("") }, "source"},
		{"whitespace source", func(r *UpdateRequest) { r.Source = ptr("   ") }, "source"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			req := UpdateRequest{IdempotencyKey: "clear-" + tc.name, MemoryID: saved.MemoryID, ExpectedVersion: 4}
			tc.shape(&req)
			_, err := h.agentUpdate(t, req)
			requireCode(t, err, domain.CodeInvalidInput, tc.field)
		})
	}
	// valid_until equal to or before valid_from is invalid_input, as in save.
	from := time.Date(2025, 1, 1, 0, 0, 0, 0, time.UTC)
	_, err = h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "bad-until",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 4,
		ValidFrom:       &from,
		ValidUntil:      OptionalTime{Present: true, At: &from},
	})
	requireCode(t, err, domain.CodeInvalidInput, "valid_until")
	// The memory is still at version 4.
	if got := h.get(t, saved.MemoryID); got.Version != 4 {
		t.Errorf("rejected updates advanced the version to %d", got.Version)
	}
}

// Nothing really changes: unchanged_version, no new version, and the key is
// stored so the retry answers the same.
func TestT6UpdateWithNothingChangedReturnsUnchangedVersion(t *testing.T) {
	h := newT5(t)
	saved := h.saveOne(t, "unchanged", "El motor de base de datos es SQLite.")
	got := h.get(t, saved.MemoryID)
	before := tableCounts(t, h.dbPath)

	// The same value explicitly sent is not a change either.
	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "unchanged-1",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr(got.Content),
		Source:          ptr(got.Source),
		MemoryType:      ptr(got.MemoryType),
		RetrievalCue:    ptr(got.RetrievalCue),
		Relevance:       ptr(got.Relevance),
		EpistemicStatus: ptr(got.EpistemicStatus),
	})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	if !res.UnchangedVersion {
		t.Error("UnchangedVersion = false, want true when nothing changed")
	}
	if res.Version != 1 {
		t.Errorf("Version = %d, want 1: no version was created", res.Version)
	}
	if len(res.ChangedFields) != 0 {
		t.Errorf("ChangedFields = %v, want empty", res.ChangedFields)
	}
	hist := h.history(t, saved.MemoryID)
	if len(hist.Versions) != 1 {
		t.Errorf("history versions = %d, want 1", len(hist.Versions))
	}
	after := tableCounts(t, h.dbPath)
	if after["memory_versions"] != before["memory_versions"] || after["memories"] != before["memories"] {
		t.Errorf("an unchanged update wrote rows: %v -> %v", before, after)
	}
	// The key is stored: one new key row, so the retry answers the same.
	if after["idempotency_keys"] != before["idempotency_keys"]+1 {
		t.Errorf("idempotency keys = %d, want %d (the unchanged answer is stored)", after["idempotency_keys"], before["idempotency_keys"]+1)
	}
	again, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "unchanged-1",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr(got.Content),
		Source:          ptr(got.Source),
		MemoryType:      ptr(got.MemoryType),
		RetrievalCue:    ptr(got.RetrievalCue),
		Relevance:       ptr(got.Relevance),
		EpistemicStatus: ptr(got.EpistemicStatus),
	})
	if err != nil {
		t.Fatalf("retry = %v", err)
	}
	if !reflect.DeepEqual(again, res) {
		t.Errorf("retry = %+v, want the first %+v", again, res)
	}
	// Giving the same complete entity set explicitly is not a change either.
	none := []EntityInput{}
	noEntities, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "unchanged-2",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Entities:        &none,
	})
	if err != nil {
		t.Fatalf("Update with the same empty entity set = %v", err)
	}
	if !noEntities.UnchangedVersion || noEntities.Version != 1 {
		t.Errorf("Update with the same empty entity set = %+v, want unchanged version 1", noEntities)
	}
	// Same key with another request conflicts.
	_, err = h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "unchanged-1",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("Otro contenido distinto del motor."),
	})
	requireCode(t, err, domain.CodeIdempotencyConflict, "idempotency_key")
}

// Entities (D12): absent keeps the complete set, given replaces it, cleared
// empties it; each version keeps its own complete set and the earlier one is
// untouched.
func TestT6UpdateEntitySetOfEachVersion(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("ent", "El motor de base de datos es SQLite.", folder)
	req.Entities = []EntityInput{{Name: "Motor", Kind: "component"}, {Name: "SQLite", Kind: "technology"}}
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}

	// Absent entities keeps the set even though a version is created.
	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "ent-1",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("El motor de base de datos es SQLite con FTS5."),
	})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	if res.Version != 2 {
		t.Fatalf("Version = %d, want 2", res.Version)
	}
	got := h.get(t, saved.MemoryID)
	if len(got.Entities) != 2 {
		t.Fatalf("entities of version 2 = %+v, want the 2 kept", got.Entities)
	}
	// Version 1 keeps its own set.
	var v1Entities []domain.Entity
	if err := h.store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		v1Entities, err = tx.EntitiesOfVersion(ctx, saved.MemoryID, 1)
		return err
	}); err != nil {
		t.Fatalf("EntitiesOfVersion(1) = %v", err)
	}
	if len(v1Entities) != 2 {
		t.Errorf("entities of version 1 = %+v, want 2", v1Entities)
	}

	// Given entities replaces the set: Motor stays (reused), SQLite goes, and
	// a new one is created.
	replacement := []EntityInput{{Name: "motor", Kind: "component"}, {Name: "FTS5", Kind: "component"}}
	res, err = h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "ent-2",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 2,
		Entities:        &replacement,
	})
	if err != nil {
		t.Fatalf("Update entities = %v", err)
	}
	if res.Version != 3 {
		t.Fatalf("Version = %d, want 3", res.Version)
	}
	got = h.get(t, saved.MemoryID)
	if len(got.Entities) != 2 {
		t.Fatalf("entities of version 3 = %+v, want 2", got.Entities)
	}
	names := map[string]bool{}
	for _, e := range got.Entities {
		names[e.NormalizedName()] = true
	}
	if !names["motor"] || !names["fts5"] || names["sqlite"] {
		t.Errorf("entities of version 3 = %v, want motor and fts5 only", names)
	}
	// Version 2 kept its own complete set (the kept entities).
	var v2Entities []domain.Entity
	if err := h.store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		v2Entities, err = tx.EntitiesOfVersion(ctx, saved.MemoryID, 2)
		return err
	}); err != nil {
		t.Fatalf("EntitiesOfVersion(2) = %v", err)
	}
	if len(v2Entities) != 2 {
		t.Errorf("entities of version 2 = %+v, want 2", v2Entities)
	}
	db := openRawDB(t, h.dbPath)
	if n := countRows(t, db, "entities"); n != 3 {
		t.Errorf("entities rows = %d, want 3 distinct entities", n)
	}

	// Cleared entities empties the set, and empty_fields reports entities.
	empty := []EntityInput{}
	res, err = h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "ent-3",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 3,
		Entities:        &empty,
	})
	if err != nil {
		t.Fatalf("Update clearing entities = %v", err)
	}
	if !hasString(res.EmptyFields, "entities") {
		t.Errorf("EmptyFields = %v, want entities", res.EmptyFields)
	}
	got = h.get(t, saved.MemoryID)
	if len(got.Entities) != 0 {
		t.Errorf("entities = %+v, want empty after clearing", got.Entities)
	}
	if res.Status != domain.StatusActive {
		t.Errorf("Status = %q, want active: entities are not an expected field", res.Status)
	}
}

// Authority is computed from the new version: the author is an agent, so
// declared. verified_fact is lowered; a decision becomes pending, and a
// memory that stops being a decision becomes not_applicable.
func TestT6UpdateComputesAuthorityAndDecisionConfirmation(t *testing.T) {
	h := newT5(t)
	saved := h.saveOne(t, "auth", "El motor de base de datos es SQLite.")

	// Update as the trusted client: since E3T5 the trusted path is Mnemora's
	// own confirmation, so the new version is born selected and confirmed
	// (T54, §5, §16).
	res, err := h.trustedUpdate(t, UpdateRequest{
		IdempotencyKey:  "auth-person",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("El motor de base de datos es SQLite 3."),
	})
	if err != nil {
		t.Fatalf("trusted Update = %v", err)
	}
	if res.ProvenanceLevel != domain.ProvenanceSelected || res.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("provenance/authority = %q/%q, want selected/user_confirmed", res.ProvenanceLevel, res.Authority)
	}
	v2 := h.history(t, saved.MemoryID).Versions[1]
	if v2.ActorKind != domain.ActorPerson || v2.PersonID != "person-1" || v2.AgentID != "" {
		t.Errorf("version 2 actor = %+v, want the person", v2)
	}
	if v2.ProvenanceLevel != domain.ProvenanceSelected || !v2.Confirmed {
		t.Errorf("version 2 origin/confirmed = %q/%v, want selected and confirmed", v2.ProvenanceLevel, v2.Confirmed)
	}

	// verified_fact is lowered in the new version.
	res, err = h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "auth-verified",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 2,
		EpistemicStatus: ptr(domain.EpistemicVerifiedFact),
	})
	if err != nil {
		t.Fatalf("Update verified = %v", err)
	}
	if res.EpistemicStatus != domain.EpistemicInference || !res.EpistemicStatusLowered {
		t.Errorf("epistemic = %q lowered %v, want inference and lowered", res.EpistemicStatus, res.EpistemicStatusLowered)
	}
	if got := h.get(t, saved.MemoryID); got.EpistemicStatus != domain.EpistemicInference {
		t.Errorf("get EpistemicStatus = %q, want inference", got.EpistemicStatus)
	}

	// Becoming a decision sets decision_confirmation pending.
	res, err = h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "auth-decision",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 3,
		MemoryType:      ptr(domain.MemoryTypeDecision),
	})
	if err != nil {
		t.Fatalf("Update to decision = %v", err)
	}
	if res.DecisionConfirmation != domain.DecisionPending {
		t.Errorf("DecisionConfirmation = %q, want pending", res.DecisionConfirmation)
	}
	if got := h.get(t, saved.MemoryID); got.DecisionConfirmation != domain.DecisionPending {
		t.Errorf("get DecisionConfirmation = %q, want pending", got.DecisionConfirmation)
	}
	if res.Authority != domain.AuthorityAgentDeclared {
		t.Errorf("Authority = %q, want agent_declared", res.Authority)
	}

	// Stopping being a decision sets not_applicable.
	res, err = h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "auth-not-decision",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 4,
		MemoryType:      ptr(domain.MemoryTypeSemantic),
	})
	if err != nil {
		t.Fatalf("Update from decision = %v", err)
	}
	if res.DecisionConfirmation != domain.DecisionNotApplicable {
		t.Errorf("DecisionConfirmation = %q, want not_applicable", res.DecisionConfirmation)
	}
	if got := h.get(t, saved.MemoryID); got.DecisionConfirmation != domain.DecisionNotApplicable {
		t.Errorf("get DecisionConfirmation = %q, want not_applicable", got.DecisionConfirmation)
	}
	// The current version is the one the update produced.
	hist := h.history(t, saved.MemoryID)
	if len(hist.Versions) != 5 {
		t.Errorf("history versions = %d, want 5", len(hist.Versions))
	}
}

// Same filter, fingerprint, idempotency and error rules as save: the filter
// runs before anything uses the text, a secret in the updated content is
// marked and never stored, content with nothing useful left is
// secret_rejected, and a field that loses its meaning counts as absent.
func TestT6UpdateFiltersAndRejectsSecrets(t *testing.T) {
	h := newT5(t)
	saved := h.saveOne(t, "filter", "El motor de base de datos es SQLite.")
	secret := fakeSecrets()[port.SecretToken]

	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "filter-1",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("usa " + secret + " para autenticar el motor"),
		RetrievalCue:    ptr(secret),
	})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	if !containsMarker(res.SecretMarkers, "content", port.SecretToken) {
		t.Errorf("SecretMarkers = %+v, want content/token", res.SecretMarkers)
	}
	if !containsMarker(res.SecretMarkers, "retrieval_cue", port.SecretToken) {
		t.Errorf("SecretMarkers = %+v, want retrieval_cue/token", res.SecretMarkers)
	}
	assertSecretAbsentFromValue(t, "UpdateResult", res, secret)
	got := h.get(t, saved.MemoryID)
	if strings.Contains(got.Content, secret) || strings.Contains(got.RetrievalCue, secret) {
		t.Errorf("stored content or cue still holds the secret: %q / %q", got.Content, got.RetrievalCue)
	}
	if got.Content != "usa [secret:token] para autenticar el motor" {
		t.Errorf("content = %q, want the typed marker keeping the rest", got.Content)
	}
	if got.RetrievalCue != "" {
		t.Errorf("retrieval_cue = %q, want absent: the field lost its meaning after filtering", got.RetrievalCue)
	}
	if got.Status != domain.StatusPreliminary {
		t.Errorf("Status = %q, want preliminary: retrieval_cue lost its meaning", got.Status)
	}
	assertSecretAbsentFromStore(t, h.dbPath, secret)
	hist := h.history(t, saved.MemoryID)
	assertSecretAbsentFromValue(t, "HistoryResult", hist, secret)

	// Content that is only a secret is secret_rejected and stores no key.
	before := tableCounts(t, h.dbPath)
	_, err = h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "filter-only-secret",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 2,
		Content:         ptr(secret),
	})
	requireCode(t, err, domain.CodeSecretRejected, "content")
	if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, before) {
		t.Errorf("a secret_rejected update wrote: %v -> %v", before, after)
	}
	// The key was not consumed: the same key with a clean request works.
	clean, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "filter-only-secret",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 2,
		Content:         ptr("El motor de base de datos es SQLite 3."),
	})
	if err != nil {
		t.Fatalf("Update with the reused key = %v", err)
	}
	if clean.Version != 3 {
		t.Errorf("Version = %d, want 3", clean.Version)
	}
	// A secret in the idempotency key itself is invalid_input.
	_, err = h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "clave-con-password = " + fakeSecrets()[port.SecretPassword],
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 3,
		Content:         ptr("El motor de base de datos es SQLite 4."),
	})
	requireCode(t, err, domain.CodeInvalidInput, "idempotency_key")
	// A secret in an entity name or kind is filtered too.
	withEntity := []EntityInput{{Name: "servicio con password = " + fakeSecrets()[port.SecretPassword], Kind: "component"}}
	res, err = h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "filter-entity",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 3,
		Entities:        &withEntity,
	})
	if err != nil {
		t.Fatalf("Update entity = %v", err)
	}
	if !containsMarker(res.SecretMarkers, "entities", port.SecretPassword) {
		t.Errorf("SecretMarkers = %+v, want entities/password", res.SecretMarkers)
	}
	got = h.get(t, saved.MemoryID)
	if len(got.Entities) != 1 || strings.Contains(got.Entities[0].Name(), fakeSecrets()[port.SecretPassword]) {
		t.Errorf("entity = %+v, want the secret replaced by its marker", got.Entities)
	}
	assertSecretAbsentFromStore(t, h.dbPath, fakeSecrets()[port.SecretPassword])
}

// Inputs of later slices and changes of scope or project are refused naming
// the field (D1); authority as input is invalid_input; selected and cited are
// forbidden; a missing key or memory is refused.
func TestT6UpdateRejectsOutOfScopeInputs(t *testing.T) {
	h := newT5(t)
	saved := h.saveOne(t, "scope", "El motor de base de datos es SQLite.")

	cases := []struct {
		name  string
		shape func(*UpdateRequest)
		code  domain.Code
		field string
	}{
		{"code_state", func(r *UpdateRequest) { r.CodeState = "main.go" }, domain.CodeInvalidInput, "code_state"},
		{"relationships", func(r *UpdateRequest) {
			r.Relationships = []RelationshipInput{{Type: "relates_to", ToMemoryID: "m-1"}}
		}, domain.CodeInvalidInput, "relationships"},
		{"scope project", func(r *UpdateRequest) { r.Scope = ptr(domain.ScopeProject) }, domain.CodeInvalidInput, "scope"},
		{"project change", func(r *UpdateRequest) { r.ProjectID = "another-project" }, domain.CodeInvalidInput, "project_id"},
		{"authority", func(r *UpdateRequest) { r.Authority = "user_confirmed" }, domain.CodeInvalidInput, "authority"},
		// provenance selected is accepted only on the trusted path (T104), so
		// the agent entry point of the loop below refuses it with forbidden; the
		// trusted entry point is checked apart below.
		{"provenance cited", func(r *UpdateRequest) { r.ProvenanceLevel = domain.ProvenanceCited }, domain.CodeForbidden, "provenance_level"},
		{"provenance unknown", func(r *UpdateRequest) { r.ProvenanceLevel = "chosen" }, domain.CodeInvalidInput, "provenance_level"},
		{"missing memory id", func(r *UpdateRequest) { r.MemoryID = "" }, domain.CodeInvalidInput, "memory_id"},
		{"missing key", func(r *UpdateRequest) { r.IdempotencyKey = "  " }, domain.CodeInvalidInput, "idempotency_key"},
		{"expected version zero", func(r *UpdateRequest) { r.ExpectedVersion = 0 }, domain.CodeInvalidInput, "expected_version"},
		{"invalid memory type", func(r *UpdateRequest) { r.MemoryType = ptr(domain.MemoryType("working")) }, domain.CodeInvalidInput, "memory_type"},
		{"invalid epistemic status", func(r *UpdateRequest) { r.EpistemicStatus = ptr(domain.EpistemicStatus("proven")) }, domain.CodeInvalidInput, "epistemic_status"},
		{"invalid confidence", func(r *UpdateRequest) { r.Confidence = ptr(domain.Confidence("0.7")) }, domain.CodeInvalidInput, "confidence"},
	}
	before := tableCounts(t, h.dbPath)
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			req := UpdateRequest{IdempotencyKey: "scope-" + tc.name, MemoryID: saved.MemoryID, ExpectedVersion: 1}
			tc.shape(&req)
			_, err := h.agentUpdate(t, req)
			requireCode(t, err, tc.code, tc.field)
			// A trusted update of the same shape is refused the same way, except
			// for the cited provenance, which only the trusted path accepts.
			if tc.field == "provenance_level" && tc.code == domain.CodeForbidden {
				return
			}
			_, err = h.trustedUpdate(t, req)
			requireCode(t, err, tc.code, tc.field)
		})
	}
	// The two entry points refusing selected and cited: the agent gets
	// forbidden (T104) and the trusted path accepts both as input.
	for _, level := range []domain.ProvenanceLevel{domain.ProvenanceSelected, domain.ProvenanceCited} {
		_, err := h.agentUpdate(t, UpdateRequest{
			IdempotencyKey: "scope-provenance-" + string(level), MemoryID: saved.MemoryID,
			ExpectedVersion: 1, ProvenanceLevel: level,
		})
		requireCode(t, err, domain.CodeForbidden, "provenance_level")
	}
	if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, before) {
		t.Errorf("rejected updates wrote: %v -> %v", before, after)
	}
	// The trusted client's update asking for global scope applies directly with
	// its own confirm_global confirmation and no approval case (E3T5, T08); the
	// scenario is covered by TestE3TrustedUpdateGlobalScopeConfirmsAndOpensNoCase.
	// Unknown memory is not_found; an empty update with a valid key and
	// version is unchanged_version, not an error.
	_, err := h.agentUpdate(t, UpdateRequest{IdempotencyKey: "scope-unknown", MemoryID: "no-such-memory", ExpectedVersion: 1})
	requireCode(t, err, domain.CodeNotFound, "memory_id")
	res, err := h.agentUpdate(t, UpdateRequest{IdempotencyKey: "scope-noop", MemoryID: saved.MemoryID, ExpectedVersion: 1})
	if err != nil {
		t.Fatalf("Update without fields = %v", err)
	}
	if !res.UnchangedVersion || res.Version != 1 {
		t.Errorf("Update without fields = %+v, want unchanged version 1", res)
	}
	// Trusted client update records the person and no agent id.
	res, err = h.trustedUpdate(t, UpdateRequest{
		IdempotencyKey:  "scope-person",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("El motor de base de datos es SQLite 3."),
	})
	if err != nil {
		t.Fatalf("trusted Update = %v", err)
	}
	v := h.history(t, saved.MemoryID).Versions[1]
	if v.ActorKind != domain.ActorPerson || v.PersonID != "person-1" || v.DeviceID != "device-1" || v.AgentID != "" {
		t.Errorf("person update record = %+v", v)
	}
	if res.Version != 2 {
		t.Errorf("Version = %d, want 2", res.Version)
	}
}

// A failure at each write step leaves nothing: no new version, no changed
// memory row, no new entity, no key, and the memory stays at its version. The
// failure is injected through the port over the real SQLite store.
func TestT6UpdateFailureAtEachWriteStepLeavesNothing(t *testing.T) {
	steps := []string{"InsertVersion", "UpdateMemory", "InsertEntity", "LinkEntity", "InsertIdempotencyKey"}
	for _, step := range steps {
		t.Run(step, func(t *testing.T) {
			h := newT5(t)
			store := &injectStore{MemoryStore: h.store}
			deps := Dependencies{
				Store: store, Inspector: h.deps.Inspector, Clock: h.deps.Clock, IDs: h.deps.IDs,
				Detector: secretdetect.New(), SchemaVersion: 1,
			}
			entry := NewAgentEntry(deps)
			folder := h.folder(t, "notes")
			saveReq := completeSave("fail-save", "El motor de base de datos es SQLite.", folder)
			saveReq.Actor = agentActor()
			saved, err := entry.Save(context.Background(), saveReq)
			if err != nil {
				t.Fatalf("Save = %v", err)
			}
			before := tableCounts(t, h.dbPath)
			// Arm the failure only now, so the save itself succeeds and only
			// the update fails at the named step.
			store.failOn = step
			entities := []EntityInput{{Name: "Motor", Kind: "component"}}
			_, err = entry.Update(context.Background(), UpdateRequest{
				Actor: agentActor(), IdempotencyKey: "fail-update-" + step,
				MemoryID: saved.MemoryID, ExpectedVersion: 1,
				Content: ptr("El motor de base de datos es SQLite 3."), Entities: &entities,
			})
			if !errors.Is(err, errInjected) {
				t.Fatalf("Update = %v, want the injected failure", err)
			}
			store.failOn = ""
			if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, before) {
				t.Errorf("%s: failed update left rows: %v -> %v", step, before, after)
			}
			got, err := entry.Get(context.Background(), GetRequest{Actor: agentActor(), MemoryID: saved.MemoryID})
			if err != nil {
				t.Fatalf("Get = %v", err)
			}
			if got.Version != 1 || got.Content != "El motor de base de datos es SQLite." || len(got.Entities) != 0 {
				t.Errorf("%s: failed update changed the memory: version %d content %q entities %d",
					step, got.Version, got.Content, len(got.Entities))
			}
			hist, err := entry.History(context.Background(), HistoryRequest{Actor: agentActor(), MemoryID: saved.MemoryID})
			if err != nil {
				t.Fatalf("History = %v", err)
			}
			if len(hist.Versions) != 1 {
				t.Errorf("%s: failed update created %d versions", step, len(hist.Versions))
			}
		})
	}
}

// injectStore injects a failure at one named write step of the port over the
// real store underneath, so a rolled-back update is proven on real database
// state.
type injectStore struct {
	port.MemoryStore
	failOn string
}

func (s *injectStore) WithinTx(ctx context.Context, fn func(context.Context, port.MemoryTx) error) error {
	return s.MemoryStore.WithinTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		return fn(ctx, &injectTx{MemoryTx: tx, failOn: s.failOn})
	})
}

type injectTx struct {
	port.MemoryTx
	failOn string
}

func (t *injectTx) InsertVersion(ctx context.Context, version domain.MemoryVersion) error {
	if t.failOn == "InsertVersion" {
		return errInjected
	}
	return t.MemoryTx.InsertVersion(ctx, version)
}

func (t *injectTx) UpdateMemory(ctx context.Context, record port.MemoryRecord) error {
	if t.failOn == "UpdateMemory" {
		return errInjected
	}
	return t.MemoryTx.UpdateMemory(ctx, record)
}

func (t *injectTx) InsertEntity(ctx context.Context, entity domain.Entity) (domain.Entity, error) {
	if t.failOn == "InsertEntity" {
		return domain.Entity{}, errInjected
	}
	return t.MemoryTx.InsertEntity(ctx, entity)
}

func (t *injectTx) LinkEntity(ctx context.Context, link port.MemoryEntityLink) error {
	if t.failOn == "LinkEntity" {
		return errInjected
	}
	return t.MemoryTx.LinkEntity(ctx, link)
}

func (t *injectTx) InsertIdempotencyKey(ctx context.Context, record port.IdempotencyRecord) error {
	if t.failOn == "InsertIdempotencyKey" {
		return errInjected
	}
	return t.MemoryTx.InsertIdempotencyKey(ctx, record)
}
