package app

import (
	"context"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// saveWithTopic builds a complete save that carries a topic_key.
func saveWithTopic(key, content, path, topicKey string) SaveRequest {
	req := completeSave(key, content, path)
	req.TopicKey = topicKey
	return req
}

func candidateIDs(entries []SearchResultEntry) []domain.ID {
	out := make([]domain.ID, 0, len(entries))
	for _, e := range entries {
		out = append(out, e.MemoryID)
	}
	return out
}

// T33 (duplicate part, D-E2-1): an exact duplicate save creates no new memory
// and answers with duplicate_of pointing at the existing one. The evidence
// part of T33 arrives with E3.
func TestT33SaveExactDuplicateAnswersDuplicateOfAndWritesNoMemory(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	first, err := h.agentSave(t, completeSave("dup-1", "El motor de base de datos usa SQLite.", folder))
	if err != nil {
		t.Fatalf("Save first = %v", err)
	}
	before := h.get(t, first.MemoryID)

	req := completeSave("dup-2", "  el MOTOR de base de datos\tusa sqlite. ", folder)
	// Entities of a duplicate save are not created either: nothing is written.
	req.Entities = []EntityInput{{Name: "motor", Kind: "component"}}
	dup, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save duplicate = %v", err)
	}
	if dup.DuplicateOf != first.MemoryID {
		t.Errorf("DuplicateOf = %q, want %q", dup.DuplicateOf, first.MemoryID)
	}
	if !dup.MemoryID.IsEmpty() {
		t.Errorf("MemoryID = %q, want empty: no memory was created", dup.MemoryID)
	}
	if dup.ProjectID != first.ProjectID {
		t.Errorf("ProjectID = %q, want the resolved project %q", dup.ProjectID, first.ProjectID)
	}
	if after := h.get(t, first.MemoryID); !reflect.DeepEqual(after, before) {
		t.Errorf("existing memory changed:\n before %+v\n after  %+v", before, after)
	}
	// Nothing new is stored: the existing memory and its version stay alone and
	// only the key of the duplicate answer is recorded, so a retry answers the
	// same (S1, §15).
	assertTables(t, h.dbPath, map[string]int{
		"projects": 1, "project_locations": 1, "memories": 1, "memory_versions": 1,
		"entities": 0, "memory_entities": 0, "user_confirmations": 0, "idempotency_keys": 2,
	})
	retry, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save duplicate retry = %v", err)
	}
	if retry.DuplicateOf != first.MemoryID || !retry.MemoryID.IsEmpty() {
		t.Errorf("retry = %+v, want the same duplicate_of and no memory", retry)
	}
}

// T57: content equal to that of an expired memory of the same project is not
// an exact duplicate: no duplicate_of, a new memory with a new id is stored,
// and the expired memory is left untouched.
func TestT57SaveIsNotDuplicateOfAnExpiredMemory(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	// The clock injected for the first save sits before its valid_until; the
	// real clock of h sits after it, so the memory is expired by valid_until.
	now := time.Now().UTC()
	validFrom := now.Add(-2 * time.Hour)
	validUntil := now.Add(-time.Hour)
	clock := &fixedSearchClock{now: validFrom}
	deps := h.deps
	deps.Clock = clock
	entryBefore := NewAgentEntry(deps)
	req := completeSave("t57-expired", "El motor de base de datos usa SQLite.", folder)
	req.Actor = agentActor()
	req.ValidUntil = &validUntil
	expired, err := entryBefore.Save(context.Background(), req)
	if err != nil {
		t.Fatalf("Save expired = %v", err)
	}
	if expired.MemoryID.IsEmpty() || !expired.DuplicateOf.IsEmpty() {
		t.Fatalf("expired save = %+v, want a stored memory", expired)
	}
	before := h.get(t, expired.MemoryID)
	if before.ValidUntil == nil || !before.ValidUntil.Equal(validUntil) {
		t.Fatalf("expired memory ValidUntil = %v, want %v", before.ValidUntil, validUntil)
	}

	res, err := h.agentSave(t, completeSave("t57-new", "  el MOTOR de base de datos usa sqlite. ", folder))
	if err != nil {
		t.Fatalf("Save equal content = %v", err)
	}
	if !res.DuplicateOf.IsEmpty() {
		t.Errorf("DuplicateOf = %q, want none: an expired memory is not a duplicate", res.DuplicateOf)
	}
	if res.MemoryID.IsEmpty() || res.MemoryID == expired.MemoryID {
		t.Fatalf("MemoryID = %q, want a new id different from the expired %q", res.MemoryID, expired.MemoryID)
	}
	if res.ProjectID != expired.ProjectID {
		t.Errorf("ProjectID = %q, want the same project %q", res.ProjectID, expired.ProjectID)
	}
	if res.Version != 1 || res.Status != domain.StatusActive {
		t.Errorf("new save = version %d status %q, want version 1 active", res.Version, res.Status)
	}
	fresh := h.get(t, res.MemoryID)
	if fresh.Content != "  el MOTOR de base de datos usa sqlite. " {
		t.Errorf("new memory Content = %q, want the given content", fresh.Content)
	}
	if after := h.get(t, expired.MemoryID); !reflect.DeepEqual(after, before) {
		t.Errorf("the expired memory changed: %+v -> %+v", before, after)
	}
	db := openRawDB(t, h.dbPath)
	if got := countRows(t, db, "memories"); got != 2 {
		t.Errorf("memories = %d, want 2: the expired memory and the new one", got)
	}
	if got := countRows(t, db, "memory_versions"); got != 2 {
		t.Errorf("memory_versions = %d, want 2, one per memory", got)
	}
}

// T55, T56: a different memory_type, a different scope_component or another
// project is not an exact duplicate: the save creates its own memory and never
// reveals the other project's memory (S1).
func TestT33SaveIsNotDuplicateAcrossTypeComponentOrProject(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "one")
	other := h.folder(t, "two")
	base := completeSave("nd-base", "El motor de base de datos usa SQLite.", folder)
	if _, err := h.agentSave(t, base); err != nil {
		t.Fatalf("Save base = %v", err)
	}

	cases := []struct {
		name  string
		shape func(*SaveRequest)
	}{
		{"memory type", func(r *SaveRequest) { r.MemoryType = domain.MemoryTypeDecision }},
		{"scope component", func(r *SaveRequest) { r.ScopeComponent = "api" }},
		{"another project", func(r *SaveRequest) { r.Path = other }},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			req := completeSave("nd-"+tc.name, "El motor de base de datos usa SQLite.", folder)
			tc.shape(&req)
			res, err := h.agentSave(t, req)
			if err != nil {
				t.Fatalf("Save = %v", err)
			}
			if !res.DuplicateOf.IsEmpty() {
				t.Errorf("DuplicateOf = %q, want none", res.DuplicateOf)
			}
			if res.MemoryID.IsEmpty() {
				t.Error("MemoryID is empty, want a new memory")
			}
			if tc.name == "another project" && len(res.Candidates) != 0 {
				t.Errorf("Candidates = %v, want none: another project is never revealed", candidateIDs(res.Candidates))
			}
		})
	}
	if got := countRows(t, openRawDB(t, h.dbPath), "memories"); got != 4 {
		t.Errorf("memories = %d, want the base memory and the three non-duplicates", got)
	}
}

// T34: a similar memory is returned in candidates of save as a brief index
// entry of §12 and is never merged (S6).
func TestT34SaveSimilarMemoryIsReturnedAsCandidateAndNeverMerged(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	first, err := h.agentSave(t, completeSave("cand-1", "El motor de base de datos usa SQLite con transacciones.", folder))
	if err != nil {
		t.Fatalf("Save first = %v", err)
	}
	before := h.get(t, first.MemoryID)

	second, err := h.agentSave(t, completeSave("cand-2", "El motor de base de datos usa SQLite.", folder))
	if err != nil {
		t.Fatalf("Save second = %v", err)
	}
	if second.MemoryID.IsEmpty() || !second.DuplicateOf.IsEmpty() {
		t.Fatalf("second save = %+v, want a new memory that is not a duplicate", second)
	}
	ids := candidateIDs(second.Candidates)
	if len(ids) != 1 || ids[0] != first.MemoryID {
		t.Fatalf("Candidates = %v, want [%s] and never the saved memory itself", ids, first.MemoryID)
	}
	entry := second.Candidates[0]
	if entry.RetrievalCue != "cuando se pregunte por el tema" ||
		entry.MemoryType != domain.MemoryTypeSemantic ||
		entry.Status != domain.StatusActive ||
		entry.TopicKey != "" {
		t.Errorf("candidate entry = %+v, want the brief index of the first memory", entry)
	}
	if entry.ValidFrom.IsZero() || entry.ValidUntil != nil {
		t.Errorf("candidate validity = %v..%v, want valid_from set and no end", entry.ValidFrom, entry.ValidUntil)
	}
	if entry.Preliminary || entry.NotConfirmed {
		t.Errorf("candidate flags = preliminary %v not_confirmed %v, want false on a complete semantic memory",
			entry.Preliminary, entry.NotConfirmed)
	}
	if got := h.get(t, first.MemoryID); !reflect.DeepEqual(got, before) {
		t.Errorf("the candidate memory was modified by the save: %+v -> %+v", before, got)
	}
	if got := countRows(t, openRawDB(t, h.dbPath), "memories"); got != 2 {
		t.Errorf("memories = %d, want 2: a candidate is never merged", got)
	}
}

// §11, S6: similar candidates keep the conjunction, so a memory sharing only
// some words of the saved content is never reported as similar.
func TestT34CandidatesRequireEveryWordOfTheContent(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	if _, err := h.agentSave(t, completeSave("cand-common", "El motor usa PostgreSQL.", folder)); err != nil {
		t.Fatalf("Save common = %v", err)
	}
	res, err := h.agentSave(t, completeSave("cand-new", "El motor de base de datos usa SQLite con transacciones.", folder))
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if ids := candidateIDs(res.Candidates); len(ids) != 0 {
		t.Errorf("Candidates = %v, want none: the partial overlap is not a similar memory", ids)
	}
}

// T34 continued, T43: candidates stay in the same project or global; another
// project's similar memory is never revealed.
func TestT34CandidatesStayInProjectOrGlobal(t *testing.T) {
	h := newT5(t)
	one := h.folder(t, "one")
	two := h.folder(t, "two")
	if _, err := h.agentSave(t, completeSave("cand-other", "El motor de base de datos usa SQLite con transacciones.", two)); err != nil {
		t.Fatalf("Save other project = %v", err)
	}
	globalID := seedSearchMemory(t, h, "", domain.ScopeGlobal, "El motor de base de datos global usa SQLite con indices.")

	res, err := h.agentSave(t, completeSave("cand-this", "El motor de base de datos usa SQLite.", one))
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	ids := candidateIDs(res.Candidates)
	if len(ids) != 1 || ids[0] != globalID {
		t.Errorf("Candidates = %v, want [%s]: the global memory only", ids, globalID)
	}
	// The other project's memory is kept and the save adds exactly one memory:
	// candidates never merge or copy across projects.
	db := openRawDB(t, h.dbPath)
	if got := countRows(t, db, "memories"); got != 3 {
		t.Errorf("memories = %d, want 3: the other project's, the global and the new one", got)
	}
	if got := countRows(t, db, "memory_versions"); got != 3 {
		t.Errorf("memory_versions = %d, want 3, one per memory", got)
	}
}

// T112, T118: a save with a topic_key that another valid memory of the same
// project already has is a normal save; topic_matches carries the existing
// memory and it is not modified (S2).
func TestT112SaveWithExistingTopicKeyReturnsTopicMatches(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	first, err := h.agentSave(t, saveWithTopic("topic-1", "El motor de base de datos es SQLite.", folder, "base-de-datos/motor"))
	if err != nil {
		t.Fatalf("Save first = %v", err)
	}
	if first.MemoryID.IsEmpty() || first.Status != domain.StatusActive {
		t.Fatalf("first save = %+v, want an active memory", first)
	}
	before := h.get(t, first.MemoryID)

	// The other spelling normalises to the same key (T118).
	second, err := h.agentSave(t, saveWithTopic("topic-2", "Las migraciones se aplican con la herramienta del proyecto.", folder, "Base de Datos / Motor"))
	if err != nil {
		t.Fatalf("Save second = %v", err)
	}
	if second.MemoryID.IsEmpty() || second.Status != domain.StatusActive {
		t.Fatalf("second save = %+v, want saved as always and active", second)
	}
	if ids := candidateIDs(second.TopicMatches); len(ids) != 1 || ids[0] != first.MemoryID {
		t.Fatalf("TopicMatches = %v, want [%s] and never the saved memory itself", ids, first.MemoryID)
	}
	entry := second.TopicMatches[0]
	if entry.TopicKey != "base-de-datos/motor" || entry.RetrievalCue != "cuando se pregunte por el tema" ||
		entry.MemoryType != domain.MemoryTypeSemantic || entry.Status != domain.StatusActive {
		t.Errorf("topic match entry = %+v, want the brief index of the existing memory under the normalised key", entry)
	}
	if after := h.get(t, first.MemoryID); !reflect.DeepEqual(after, before) {
		t.Errorf("the existing memory was modified: %+v -> %+v", before, after)
	}
	if hist := h.history(t, first.MemoryID); len(hist.Versions) != 1 {
		t.Errorf("history versions of the existing memory = %d, want 1", len(hist.Versions))
	}
	// The new memory stores the normalised key and search shows it.
	res, err := h.search(t, SearchRequest{Query: "migraciones", ProjectID: first.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	if len(res.Entries) != 1 || res.Entries[0].MemoryID != second.MemoryID || res.Entries[0].TopicKey != "base-de-datos/motor" {
		t.Errorf("search entries = %+v, want the new memory with the normalised topic key", res.Entries)
	}
}

// T113: a topic_key that only exists in another project gives an empty
// topic_matches and reveals nothing of that project (S2).
func TestT113SaveWithTopicKeyOfAnotherProjectRevealsNothing(t *testing.T) {
	h := newT5(t)
	one := h.folder(t, "one")
	two := h.folder(t, "two")
	first, err := h.agentSave(t, saveWithTopic("topic-p1", "El motor de base de datos es SQLite.", one, "base-de-datos/motor"))
	if err != nil {
		t.Fatalf("Save first project = %v", err)
	}

	second, err := h.agentSave(t, saveWithTopic("topic-p2", "Las migraciones se aplican con la herramienta del proyecto.", two, "base-de-datos/motor"))
	if err != nil {
		t.Fatalf("Save second project = %v", err)
	}
	if second.ProjectID == first.ProjectID {
		t.Fatalf("both saves resolved to project %q, want two projects", second.ProjectID)
	}
	if len(second.TopicMatches) != 0 {
		t.Errorf("TopicMatches = %v, want empty: another project's memory is never revealed", candidateIDs(second.TopicMatches))
	}
}

// T115: a topic_key nobody has leaves everything as it was and answers an
// empty topic_matches; an explicit degenerate key is invalid_input on
// topic_key and writes nothing (D-E2-8c).
func TestT115TopicKeyThatMatchesNothingOrIsDegenerate(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	first, err := h.agentSave(t, saveWithTopic("topic-none-1", "El motor de base de datos es SQLite.", folder, "base-de-datos/motor"))
	if err != nil {
		t.Fatalf("Save first = %v", err)
	}
	before := h.get(t, first.MemoryID)
	countsBefore := tableCounts(t, h.dbPath)

	none, err := h.agentSave(t, saveWithTopic("topic-none-2", "Las migraciones se aplican con la herramienta.", folder, "tema-que-nadie-tiene"))
	if err != nil {
		t.Fatalf("Save with unknown topic key = %v", err)
	}
	if len(none.TopicMatches) != 0 {
		t.Errorf("TopicMatches = %v, want empty for a key nobody has", candidateIDs(none.TopicMatches))
	}
	if after := h.get(t, first.MemoryID); !reflect.DeepEqual(after, before) {
		t.Errorf("the existing memory changed: %+v -> %+v", before, after)
	}
	countsAfterNone := tableCounts(t, h.dbPath)
	if countsAfterNone["memories"] != countsBefore["memories"]+1 ||
		countsAfterNone["memory_versions"] != countsBefore["memory_versions"]+1 {
		t.Errorf("counts = %v, want only the new memory and version over %v", countsAfterNone, countsBefore)
	}

	for i, key := range []string{"-", "///", " / "} {
		bad := saveWithTopic("topic-bad-"+string(rune('a'+i)), "Otra memoria valida del proyecto.", folder, key)
		_, err := h.agentSave(t, bad)
		requireCode(t, err, domain.CodeInvalidInput, "topic_key")
		bad.IdempotencyKey = "topic-bad-trusted-" + string(rune('a'+i))
		_, err = h.trustedSave(t, bad)
		requireCode(t, err, domain.CodeInvalidInput, "topic_key")
	}
	if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, countsAfterNone) {
		t.Errorf("degenerate keys wrote to the store: %v -> %v", countsAfterNone, after)
	}
}

// T116: save without a topic_key is active with no missing fields and an
// empty topic_matches: the absence of the key does not make the memory
// preliminary and opens no case or signal (S2).
func TestT116SaveWithoutTopicKeyIsActiveWithNoTopicMatches(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	res, err := h.agentSave(t, completeSave("no-topic", "El motor de base de datos es SQLite.", folder))
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if res.Status != domain.StatusActive {
		t.Errorf("Status = %q, want active", res.Status)
	}
	if len(res.MissingFields) != 0 {
		t.Errorf("MissingFields = %v, want empty", res.MissingFields)
	}
	if len(res.TopicMatches) != 0 {
		t.Errorf("TopicMatches = %v, want empty when the memory has no key", candidateIDs(res.TopicMatches))
	}
	hist := h.history(t, res.MemoryID)
	if len(hist.Versions) != 1 || hist.Versions[0].TopicKey != "" {
		t.Errorf("history = %+v, want one version with an empty topic_key", hist.Versions)
	}
	// Nothing beyond the memory, its version, the project, its location and the
	// idempotency key was written: no case and no signal exist.
	assertTables(t, h.dbPath, map[string]int{
		"projects": 1, "project_locations": 1, "memories": 1, "memory_versions": 1,
		"entities": 0, "memory_entities": 0, "user_confirmations": 0, "idempotency_keys": 1,
	})
}

// T119: a secret in topic_key is replaced by its typed marker, the answer
// reports field and kind, and the value is never stored (S2, §7).
func TestT119TopicKeySecretIsMarkedAndNeverStored(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	secret := fakeSecrets()[port.SecretPassword]
	req := saveWithTopic("topic-secret", "El motor de base de datos es SQLite.", folder, "base-de-datos/password = "+secret)
	res, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if !containsMarker(res.SecretMarkers, "topic_key", port.SecretPassword) {
		t.Errorf("SecretMarkers = %+v, want topic_key/password", res.SecretMarkers)
	}
	assertSecretAbsentFromValue(t, "SaveResult", res, secret)
	assertSecretAbsentFromStore(t, h.dbPath, secret)
	got := h.history(t, res.MemoryID).Versions[0].TopicKey
	if strings.Contains(got, secret) {
		t.Errorf("stored topic_key = %q still holds the secret", got)
	}
	if !strings.Contains(got, "[secret:password]") {
		t.Errorf("stored topic_key = %q, want the typed marker", got)
	}
}

// T122: update changes topic_key: a new immutable version is created, history
// shows the previous and the new key, and the mirror in memories reflects the
// current key (S2).
func TestT122UpdateChangesTopicKeyWithNewVersionAndHistory(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved, err := h.agentSave(t, completeSave("upd-topic-1", "El motor de base de datos es SQLite.", folder))
	if err != nil {
		t.Fatalf("Save = %v", err)
	}

	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "upd-topic-2",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		TopicKey:        ptr("Base de Datos / Motor"),
	})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	if res.UnchangedVersion || res.Version != 2 {
		t.Fatalf("Update = %+v, want a new version 2", res)
	}
	if !hasString(res.ChangedFields, "topic_key") {
		t.Errorf("ChangedFields = %v, want topic_key", res.ChangedFields)
	}
	hist := h.history(t, saved.MemoryID)
	if len(hist.Versions) != 2 {
		t.Fatalf("history versions = %d, want 2", len(hist.Versions))
	}
	if hist.Versions[0].TopicKey != "" || hist.Versions[1].TopicKey != "base-de-datos/motor" {
		t.Errorf("history topic keys = %q, %q, want empty and base-de-datos/motor",
			hist.Versions[0].TopicKey, hist.Versions[1].TopicKey)
	}
	if !hasString(hist.Versions[1].ChangedFields, "topic_key") {
		t.Errorf("newest version ChangedFields = %v, want topic_key", hist.Versions[1].ChangedFields)
	}

	var record port.MemoryRecord
	err = h.store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		record, err = tx.CurrentMemory(ctx, saved.MemoryID)
		return err
	})
	if err != nil {
		t.Fatalf("CurrentMemory = %v", err)
	}
	if record.TopicKey != "base-de-datos/motor" {
		t.Errorf("stored mirror topic_key = %q, want the normalised current key", record.TopicKey)
	}
	found, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: saved.ProjectID, TopicKey: "base-de-datos/motor"})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	if len(found.Entries) != 1 || found.Entries[0].MemoryID != saved.MemoryID {
		t.Errorf("search by the new key = %+v, want [%s]", found.Entries, saved.MemoryID)
	}

	// Writing the same key in another spelling changes nothing.
	same, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "upd-topic-3",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 2,
		TopicKey:        ptr("base-de-datos/motor"),
	})
	if err != nil {
		t.Fatalf("Update with the same key = %v", err)
	}
	if !same.UnchangedVersion || same.Version != 2 {
		t.Errorf("Update with the same key = %+v, want unchanged version 2", same)
	}
	// Clearing the key creates a version that records the empty key.
	cleared, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "upd-topic-4",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 2,
		TopicKey:        ptr(""),
	})
	if err != nil {
		t.Fatalf("Update clearing the key = %v", err)
	}
	if cleared.Version != 3 {
		t.Errorf("Version = %d, want 3", cleared.Version)
	}
	clearedHist := h.history(t, saved.MemoryID)
	if got := clearedHist.Versions[2].TopicKey; got != "" {
		t.Errorf("newest topic key = %q, want empty", got)
	}
	if got := clearedHist.Versions[2].ChangedFields; !hasString(got, "topic_key") {
		t.Errorf("ChangedFields = %v, want topic_key", got)
	}
}

// T140: an update that changes topic_key answers topic_matches with the
// currently valid memories of the same project and the global ones that carry
// the new key (S2).
func TestT140UpdateChangingTopicKeyReturnsTopicMatches(t *testing.T) {
	h := newT5(t)
	one := h.folder(t, "one")
	two := h.folder(t, "two")
	target, err := h.agentSave(t, completeSave("t140-target", "El motor de base de datos es SQLite.", one))
	if err != nil {
		t.Fatalf("Save target = %v", err)
	}
	sibling, err := h.agentSave(t, saveWithTopic("t140-sibling", "Las migraciones se aplican con la herramienta.", one, "base-de-datos/motor"))
	if err != nil {
		t.Fatalf("Save sibling = %v", err)
	}
	globalID := seedSearchMemory(t, h, "", domain.ScopeGlobal, "Nota global sobre el almacenamiento.")
	if err := setSearchTopicKey(t, h, globalID, "base-de-datos/motor"); err != nil {
		t.Fatalf("set global topic key: %v", err)
	}
	if _, err := h.agentSave(t, saveWithTopic("t140-other", "Otra memoria del otro proyecto.", two, "base-de-datos/motor")); err != nil {
		t.Fatalf("Save other project = %v", err)
	}

	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t140-update",
		MemoryID:        target.MemoryID,
		ExpectedVersion: 1,
		TopicKey:        ptr("Base de Datos / Motor"),
	})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	ids := candidateIDs(res.TopicMatches)
	if len(ids) != 2 || !containsSearchID(ids, sibling.MemoryID) || !containsSearchID(ids, globalID) {
		t.Fatalf("TopicMatches = %v, want [%s %s] only: same project plus global, never another project",
			ids, sibling.MemoryID, globalID)
	}
	for _, entry := range res.TopicMatches {
		if entry.TopicKey != "base-de-datos/motor" {
			t.Errorf("topic match entry = %+v, want the normalised key", entry)
		}
		if entry.MemoryID == target.MemoryID {
			t.Error("TopicMatches carries the memory being updated itself")
		}
	}

	// An update that does not change topic_key does not touch topic_matches.
	plain, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t140-plain",
		MemoryID:        target.MemoryID,
		ExpectedVersion: 2,
		Relevance:       ptr("otra relevancia"),
	})
	if err != nil {
		t.Fatalf("Update without topic_key = %v", err)
	}
	if len(plain.TopicMatches) != 0 {
		t.Errorf("TopicMatches = %v, want none when topic_key did not change", candidateIDs(plain.TopicMatches))
	}
	// Changing to a key nobody has answers an empty topic_matches.
	none, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t140-none",
		MemoryID:        target.MemoryID,
		ExpectedVersion: 3,
		TopicKey:        ptr("tema-que-nadie-tiene"),
	})
	if err != nil {
		t.Fatalf("Update to an unknown key = %v", err)
	}
	if len(none.TopicMatches) != 0 {
		t.Errorf("TopicMatches = %v, want empty for a key nobody has", candidateIDs(none.TopicMatches))
	}
}

// §11, §13: an update that changes the content or the type until it equals
// another currently valid memory is still a version, and the answer surfaces
// the duplicate. An update that leaves the duplicate fields alone cannot
// create a duplicate (the mechanical duplicate case arrives with E3).
func TestUpdateThatMakesAMemoryExactDuplicateSurfacesDuplicateOf(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	first, err := h.agentSave(t, completeSave("upd-dup-1", "El motor de base de datos usa SQLite.", folder))
	if err != nil {
		t.Fatalf("Save first = %v", err)
	}
	second, err := h.agentSave(t, completeSave("upd-dup-2", "El motor usa PostgreSQL.", folder))
	if err != nil {
		t.Fatalf("Save second = %v", err)
	}
	if !second.DuplicateOf.IsEmpty() {
		t.Fatalf("second save = %+v, want no duplicate", second)
	}

	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "upd-dup-3",
		MemoryID:        second.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("  el MOTOR de base de datos usa sqlite. "),
	})
	if err != nil {
		t.Fatalf("Update content = %v", err)
	}
	if res.UnchangedVersion || res.Version != 2 {
		t.Fatalf("Update = %+v, want a new version 2", res)
	}
	if res.DuplicateOf != first.MemoryID {
		t.Errorf("DuplicateOf = %q, want %q", res.DuplicateOf, first.MemoryID)
	}
	if hist := h.history(t, second.MemoryID); len(hist.Versions) != 2 {
		t.Errorf("history versions = %d, want 2: the write is still a version", len(hist.Versions))
	}
	// Nothing was merged: both memories keep their own content.
	if got := h.get(t, second.MemoryID); got.Content != "  el MOTOR de base de datos usa sqlite. " {
		t.Errorf("get Content = %q, want the updated content of this memory", got.Content)
	}
	if got := countRows(t, openRawDB(t, h.dbPath), "memories"); got != 2 {
		t.Errorf("memories = %d, want 2: an update never merges", got)
	}

	// A type change that equals another currently valid memory also surfaces
	// the duplicate.
	decisionReq := completeSave("upd-dup-4", "El motor de base de datos usa SQLite.", folder)
	decisionReq.MemoryType = domain.MemoryTypeDecision
	decision, err := h.agentSave(t, decisionReq)
	if err != nil {
		t.Fatalf("Save decision = %v", err)
	}
	typeRes, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "upd-dup-5",
		MemoryID:        decision.MemoryID,
		ExpectedVersion: 1,
		MemoryType:      ptr(domain.MemoryTypeSemantic),
	})
	if err != nil {
		t.Fatalf("Update type = %v", err)
	}
	if typeRes.DuplicateOf != first.MemoryID {
		t.Errorf("DuplicateOf after a type change = %q, want %q", typeRes.DuplicateOf, first.MemoryID)
	}

	// An update that changes neither content, type nor component does not
	// report a duplicate: the duplicate appeared by the earlier update.
	plain, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "upd-dup-6",
		MemoryID:        second.MemoryID,
		ExpectedVersion: 2,
		Relevance:       ptr("otra relevancia"),
	})
	if err != nil {
		t.Fatalf("Update relevance = %v", err)
	}
	if !plain.DuplicateOf.IsEmpty() {
		t.Errorf("DuplicateOf = %q, want none when the update cannot create a duplicate", plain.DuplicateOf)
	}
	if plain.UnchangedVersion || plain.Version != 3 {
		t.Errorf("plain update = %+v, want a new version 3", plain)
	}
	if !reflect.DeepEqual(plain.ChangedFields, []string{"relevance"}) {
		t.Errorf("plain update ChangedFields = %#v, want [relevance]", plain.ChangedFields)
	}
	if hist := h.history(t, second.MemoryID); len(hist.Versions) != 3 || hist.Versions[2].Number != 3 {
		t.Errorf("history versions = %d, want 3 with version 3 newest", len(hist.Versions))
	}
	if got := h.get(t, second.MemoryID); got.Version != 3 || got.Relevance != "otra relevancia" {
		t.Errorf("get = version %d relevance %q, want version 3 with the updated relevance", got.Version, got.Relevance)
	}
}

// Update also filters and validates topic_key: a secret is marked, a
// degenerate key is invalid_input, and an update refused for it writes nothing.
func TestUpdateTopicKeyIsFilteredAndValidated(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved, err := h.agentSave(t, completeSave("upd-topic-filter", "El motor de base de datos es SQLite.", folder))
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	counts := tableCounts(t, h.dbPath)

	for _, key := range []string{"-", "///", " / "} {
		_, err := h.agentUpdate(t, UpdateRequest{
			IdempotencyKey:  "upd-topic-bad-" + key,
			MemoryID:        saved.MemoryID,
			ExpectedVersion: 1,
			TopicKey:        ptr(key),
		})
		requireCode(t, err, domain.CodeInvalidInput, "topic_key")
	}
	if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, counts) {
		t.Errorf("rejected updates wrote to the store: %v -> %v", counts, after)
	}

	secret := fakeSecrets()[port.SecretPassword]
	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "upd-topic-secret",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		TopicKey:        ptr("base-de-datos/password = " + secret),
	})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	if !containsMarker(res.SecretMarkers, "topic_key", port.SecretPassword) {
		t.Errorf("SecretMarkers = %+v, want topic_key/password", res.SecretMarkers)
	}
	assertSecretAbsentFromValue(t, "UpdateResult", res, secret)
	assertSecretAbsentFromStore(t, h.dbPath, secret)
	if got := h.history(t, saved.MemoryID).Versions[1].TopicKey; strings.Contains(got, secret) || !strings.Contains(got, "[secret:password]") {
		t.Errorf("stored topic_key = %q, want the typed marker and not the secret", got)
	}
}
