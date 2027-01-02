package app

import (
	"context"
	"fmt"
	"slices"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// seedSignalMemory stores one complete in-force memory with an optional
// topic_key directly through the store, standing in for the mass fixtures of
// the signals tests (T193) where going through save for every row would only
// slow the case down.
func seedSignalMemory(t *testing.T, h *t5, projectID domain.ID, scope domain.Scope, content, topicKey string) domain.ID {
	t.Helper()
	id := h.deps.IDs.NewID()
	now := h.deps.Clock.Now().UTC()
	if scope == domain.ScopeGlobal {
		projectID = ""
	}
	version, err := domain.NewVersion(domain.VersionInput{
		ID: h.deps.IDs.NewID(), Version: 1, Actor: agentActor(), CreatedAt: now,
		MemoryID: id, VersionNumber: 1, Content: content,
		Source: "agent", MemoryType: domain.MemoryTypeSemantic,
		ProvenanceLevel: domain.ProvenanceDeclared, EpistemicStatus: domain.EpistemicObservation,
		RetrievalCue: "cuando se pregunte por el tema", Relevance: "evita repetir la investigacion",
		TopicKey: topicKey, ValidFrom: now,
	})
	if err != nil {
		t.Fatalf("NewVersion(seed signal): %v", err)
	}
	record := port.MemoryRecord{
		ID: id, Version: 1, ProjectID: projectID, Scope: scope,
		MemoryType: domain.MemoryTypeSemantic, Status: domain.StatusActive, CurrentVersion: 1,
		TopicKey: domain.NormalizeTopicKey(topicKey), Authority: domain.AuthorityAgentDeclared,
		DecisionConfirmation: domain.DecisionNotApplicable, ValidFrom: now, UpdatedAt: now,
	}
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.PutMemory(ctx, record); err != nil {
			return err
		}
		return tx.InsertVersion(ctx, version)
	}); err != nil {
		t.Fatalf("seed signal memory: %v", err)
	}
	return id
}

// signalOf returns the signal entry of a memory, or ok false when the memory
// is not in the returned list.
func signalOf(signals *Signals, memoryID domain.ID) (SignalMemory, bool) {
	if signals == nil {
		return SignalMemory{}, false
	}
	for _, entry := range signals.Memories {
		if entry.MemoryID == memoryID {
			return entry, true
		}
	}
	return SignalMemory{}, false
}

// sharedKeysOf returns every shared topic key entry carrying key, in list
// order.
func sharedKeysOf(signals *Signals, key string) []SharedTopicKey {
	if signals == nil {
		return nil
	}
	var out []SharedTopicKey
	for _, entry := range signals.SharedTopicKeys {
		if entry.TopicKey == key {
			out = append(out, entry)
		}
	}
	return out
}

func sortedIDs(ids []domain.ID) []domain.ID {
	out := append([]domain.ID(nil), ids...)
	slices.Sort(out)
	return out
}

func equalIDs(a, b []domain.ID) bool {
	return slices.Equal(a, b)
}

func (h *t5) trustedSaveGlobalWithTopic(t *testing.T, key, content, topicKey string) SaveResult {
	t.Helper()
	req := completeSave(key, content, h.folder(t, "global-"+key))
	req.Scope = domain.ScopeGlobal
	req.TopicKey = topicKey
	res, err := h.trustedSave(t, req)
	if err != nil {
		t.Fatalf("trusted Save(global %s) = %v", key, err)
	}
	return res
}

// T35 (§13, S4, C13): a memory in force without entities or relations appears
// in signals with its reasons, is not an error and opens no case.
func TestE6T35IsolatedMemoryIsSignalWithoutCase(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveSearch(t, "e6-t35", "El motor de base de datos usa SQLite.", folder)

	res, err := h.agentStatus(t, StatusRequest{Curate: true, Path: folder})
	if err != nil {
		t.Fatalf("Status(curate) = %v", err)
	}
	if res.Signals == nil {
		t.Fatal("curate returned no signals")
	}
	entry, ok := signalOf(res.Signals, saved.MemoryID)
	if !ok {
		t.Fatalf("signals = %+v, want the isolated memory %q", res.Signals, saved.MemoryID)
	}
	wantReasons := []SignalReason{SignalIsolated, SignalEmptyEntities, SignalEmptyEvidence}
	if !slices.Equal(entry.Reasons, wantReasons) {
		t.Errorf("Reasons = %v, want %v", entry.Reasons, wantReasons)
	}
	var seen int
	for _, m := range res.Signals.Memories {
		if m.MemoryID == saved.MemoryID {
			seen++
		}
	}
	if seen != 1 {
		t.Errorf("memory %q appears %d times in signals, want once", saved.MemoryID, seen)
	}
	if total, open := caseCounts(t, h.dbPath); total != 0 || open != 0 {
		t.Errorf("pending_cases = %d total / %d open, want none: an isolated memory opens no case", total, open)
	}
	if cases := h.openCasesOfCause(t, saved.ProjectID, domain.CaseCauseIncompleteMemory); len(cases) != 0 {
		t.Errorf("incomplete_memory cases = %+v, want none", cases)
	}
}

// T117 (§13, S4, C13): two in-force memories of the same project with the same
// topic_key are a signal listed by key, with no case and no error.
func TestE6T117SharedTopicKeySameProjectIsSignalWithoutCase(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	first, err := h.agentSave(t, saveWithTopic("e6-t117-a",
		"El motor de base de datos usa SQLite.", folder, "base-de-datos/motor"))
	if err != nil {
		t.Fatalf("Save first = %v", err)
	}
	second, err := h.agentSave(t, saveWithTopic("e6-t117-b",
		"Las migraciones se aplican con la herramienta del proyecto.", folder, "Base de Datos / Motor"))
	if err != nil {
		t.Fatalf("Save second = %v", err)
	}

	res, err := h.agentStatus(t, StatusRequest{Curate: true, Path: folder})
	if err != nil {
		t.Fatalf("Status(curate) = %v", err)
	}
	if res.Signals == nil {
		t.Fatal("curate returned no signals")
	}
	entries := sharedKeysOf(res.Signals, "base-de-datos/motor")
	if len(entries) != 1 {
		t.Fatalf("shared topic key entries = %+v, want exactly one for base-de-datos/motor", res.Signals.SharedTopicKeys)
	}
	want := sortedIDs([]domain.ID{first.MemoryID, second.MemoryID})
	if !equalIDs(entries[0].MemoryIDs, want) {
		t.Errorf("shared topic key MemoryIDs = %v, want %v in stable order", entries[0].MemoryIDs, want)
	}
	if res.Signals.TotalSharedTopicKeys != 1 {
		t.Errorf("TotalSharedTopicKeys = %d, want 1", res.Signals.TotalSharedTopicKeys)
	}
	if total, open := caseCounts(t, h.dbPath); total != 0 || open != 0 {
		t.Errorf("pending_cases = %d total / %d open, want none: a shared topic_key is a signal, not a case", total, open)
	}
}

// T193 (§13, S4, C13, D-E6-7): each memory appears once with its list of
// reasons, shared topic keys are listed per key, and every list returns at
// most 100 entries in a stable order while reporting the complete total.
func TestE6T193SignalsListMemoriesOnceWithReasonsCappedAndTotalled(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")

	// An in-force memory without entities, evidence or relations: isolated and
	// flagged for empty entities and empty evidence at the same time.
	isolated := h.saveSearch(t, "e6-t193-isolated", "El motor de base de datos usa SQLite.", folder)

	// A memory with an entity and no evidence: only empty_evidence.
	emptyEvidenceReq := completeSave("e6-t193-empty-evidence",
		"Las migraciones se aplican con la herramienta del proyecto.", folder)
	emptyEvidenceReq.Entities = []EntityInput{{Name: "Motor", Kind: "component"}}
	emptyEvidence, err := h.agentSave(t, emptyEvidenceReq)
	if err != nil {
		t.Fatalf("Save(empty evidence) = %v", err)
	}

	// A memory with evidence and a relation, no entities: only empty_entities.
	emptyEntitiesReq := completeSave("e6-t193-empty-entities",
		"El registro de cambios se guarda en la base de datos.", folder)
	emptyEntitiesReq.Evidence = []EvidenceInput{reportEvidence("el agente informa el hecho")}
	emptyEntities, err := h.agentSave(t, emptyEntitiesReq)
	if err != nil {
		t.Fatalf("Save(empty entities) = %v", err)
	}
	if _, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "e6-t193-relation",
		FromMemoryID:   emptyEntities.MemoryID,
		ToMemoryID:     emptyEvidence.MemoryID,
		RelationType:   domain.RelationTypeRelatesTo,
	}); err != nil {
		t.Fatalf("Link(relates_to) = %v", err)
	}

	// Two memories sharing one topic key.
	pairA, err := h.agentSave(t, saveWithTopic("e6-t193-pair-a",
		"La copia de seguridad se hace cada noche.", folder, "tema/compartido"))
	if err != nil {
		t.Fatalf("Save(pair A) = %v", err)
	}
	pairB, err := h.agentSave(t, saveWithTopic("e6-t193-pair-b",
		"La copia de seguridad se verifica cada semana.", folder, "tema/compartido"))
	if err != nil {
		t.Fatalf("Save(pair B) = %v", err)
	}

	// 150 memories sharing another topic key.
	massive := make([]domain.ID, 0, 150)
	for i := 0; i < 150; i++ {
		massive = append(massive, seedSignalMemory(t, h, isolated.ProjectID, domain.ScopeProject,
			fmt.Sprintf("Memoria masiva numero %03d del tema compartido.", i), "tema/masivo"))
	}

	res, err := h.agentStatus(t, StatusRequest{Curate: true, Path: folder})
	if err != nil {
		t.Fatalf("Status(curate) = %v", err)
	}
	signals := res.Signals
	if signals == nil {
		t.Fatal("curate returned no signals")
	}

	// Every memory appears at most once in the returned list, and the list is
	// capped at SignalListLimit while the total is complete.
	if len(signals.Memories) != SignalListLimit {
		t.Errorf("len(Memories) = %d, want the cap %d", len(signals.Memories), SignalListLimit)
	}
	wantTotal := 5 + 150
	if signals.TotalMemories != wantTotal {
		t.Errorf("TotalMemories = %d, want %d", signals.TotalMemories, wantTotal)
	}
	seen := map[domain.ID]int{}
	for i, entry := range signals.Memories {
		seen[entry.MemoryID]++
		if i > 0 && signals.Memories[i-1].MemoryID >= entry.MemoryID {
			t.Errorf("Memories not in stable ascending order at %d: %q then %q",
				i, signals.Memories[i-1].MemoryID, entry.MemoryID)
		}
	}
	for id, count := range seen {
		if count != 1 {
			t.Errorf("memory %q appears %d times in Memories, want once", id, count)
		}
	}

	// The reasons of each memory are its own list, once. These memories were
	// saved before the mass fixture, so their ids sort inside the first 100.
	for _, tc := range []struct {
		memoryID domain.ID
		want     []SignalReason
	}{
		{isolated.MemoryID, []SignalReason{SignalIsolated, SignalEmptyEntities, SignalEmptyEvidence}},
		{emptyEvidence.MemoryID, []SignalReason{SignalEmptyEvidence}},
		{emptyEntities.MemoryID, []SignalReason{SignalEmptyEntities}},
		{pairA.MemoryID, []SignalReason{SignalIsolated, SignalEmptyEntities, SignalEmptyEvidence}},
	} {
		entry, ok := signalOf(signals, tc.memoryID)
		if !ok {
			t.Fatalf("signals list misses memory %q, want it within the cap", tc.memoryID)
		}
		if !slices.Equal(entry.Reasons, tc.want) {
			t.Errorf("memory %q Reasons = %v, want %v", tc.memoryID, entry.Reasons, tc.want)
		}
	}

	// Shared topic keys are listed per key, sorted, with the full membership.
	if signals.TotalSharedTopicKeys != 2 {
		t.Errorf("TotalSharedTopicKeys = %d, want 2", signals.TotalSharedTopicKeys)
	}
	if len(signals.SharedTopicKeys) != 2 {
		t.Fatalf("SharedTopicKeys = %+v, want two entries", signals.SharedTopicKeys)
	}
	if signals.SharedTopicKeys[0].TopicKey != "tema/compartido" || signals.SharedTopicKeys[1].TopicKey != "tema/masivo" {
		t.Errorf("SharedTopicKeys keys = %q, %q, want tema/compartido then tema/masivo",
			signals.SharedTopicKeys[0].TopicKey, signals.SharedTopicKeys[1].TopicKey)
	}
	wantPair := sortedIDs([]domain.ID{pairA.MemoryID, pairB.MemoryID})
	if !equalIDs(signals.SharedTopicKeys[0].MemoryIDs, wantPair) {
		t.Errorf("tema/compartido MemoryIDs = %v, want %v", signals.SharedTopicKeys[0].MemoryIDs, wantPair)
	}
	wantMassive := sortedIDs(massive)
	if !equalIDs(signals.SharedTopicKeys[1].MemoryIDs, wantMassive) {
		t.Errorf("tema/masivo MemoryIDs = %d entries, want the 150 memories in stable order", len(signals.SharedTopicKeys[1].MemoryIDs))
	}

	// No case is opened for any of these memories: signals are not cases.
	if total, open := caseCounts(t, h.dbPath); total != 0 || open != 0 {
		t.Errorf("pending_cases = %d total / %d open, want none", total, open)
	}

	// A second run returns the same signals in the same order.
	again, err := h.agentStatus(t, StatusRequest{Curate: true, Path: folder})
	if err != nil {
		t.Fatalf("second Status(curate) = %v", err)
	}
	if again.Signals == nil {
		t.Fatal("second curate returned no signals")
	}
	if len(again.Signals.Memories) != len(signals.Memories) ||
		again.Signals.TotalMemories != signals.TotalMemories ||
		again.Signals.TotalSharedTopicKeys != signals.TotalSharedTopicKeys ||
		len(again.Signals.SharedTopicKeys) != len(signals.SharedTopicKeys) {
		t.Fatalf("second run signals shape = %+v, want %+v", again.Signals, signals)
	}
	for i := range signals.Memories {
		if again.Signals.Memories[i].MemoryID != signals.Memories[i].MemoryID ||
			!slices.Equal(again.Signals.Memories[i].Reasons, signals.Memories[i].Reasons) {
			t.Errorf("Memories[%d] changed between runs: %+v -> %+v",
				i, signals.Memories[i], again.Signals.Memories[i])
		}
	}
	for i := range signals.SharedTopicKeys {
		if again.Signals.SharedTopicKeys[i].TopicKey != signals.SharedTopicKeys[i].TopicKey ||
			!equalIDs(again.Signals.SharedTopicKeys[i].MemoryIDs, signals.SharedTopicKeys[i].MemoryIDs) {
			t.Errorf("SharedTopicKeys[%d] changed between runs: %+v -> %+v",
				i, signals.SharedTopicKeys[i], again.Signals.SharedTopicKeys[i])
		}
	}
}

// TestE6SignalsSharedTopicKeysCapAndOrder: the shared topic key list itself is
// capped at 100 entries in a stable order while reporting the full total.
func TestE6SignalsSharedTopicKeysCapAndOrder(t *testing.T) {
	h := newT5(t)
	projectID := seedProjectForSearch(t, h, "signals-cap")
	const sharedKeys = 105
	for i := 0; i < sharedKeys; i++ {
		key := fmt.Sprintf("tema/cap-%03d", i)
		seedSignalMemory(t, h, projectID, domain.ScopeProject,
			fmt.Sprintf("Contenido A de la clave compartida %03d.", i), key)
		seedSignalMemory(t, h, projectID, domain.ScopeProject,
			fmt.Sprintf("Contenido B de la clave compartida %03d.", i), key)
	}

	res, err := h.trusted.Status(context.Background(), StatusRequest{Actor: personActor(), Curate: true})
	if err != nil {
		t.Fatalf("person Status(curate) = %v", err)
	}
	signals := res.Signals
	if signals == nil {
		t.Fatal("curate returned no signals")
	}
	if signals.TotalSharedTopicKeys != sharedKeys {
		t.Errorf("TotalSharedTopicKeys = %d, want %d", signals.TotalSharedTopicKeys, sharedKeys)
	}
	if len(signals.SharedTopicKeys) != SignalListLimit {
		t.Fatalf("len(SharedTopicKeys) = %d, want the cap %d", len(signals.SharedTopicKeys), SignalListLimit)
	}
	for i, entry := range signals.SharedTopicKeys {
		wantKey := fmt.Sprintf("tema/cap-%03d", i)
		if entry.TopicKey != wantKey {
			t.Errorf("SharedTopicKeys[%d].TopicKey = %q, want %q", i, entry.TopicKey, wantKey)
		}
		if len(entry.MemoryIDs) != 2 || entry.MemoryIDs[0] >= entry.MemoryIDs[1] {
			t.Errorf("SharedTopicKeys[%d].MemoryIDs = %v, want two ids in stable ascending order", i, entry.MemoryIDs)
		}
	}
	if signals.TotalMemories != 2*sharedKeys {
		t.Errorf("TotalMemories = %d, want %d", signals.TotalMemories, 2*sharedKeys)
	}
}

// E6T6 finding (§13, §11.1, D-E6-7): a shared topic_key only groups memories
// of the same project, or global memories among themselves; a person without
// path curating everything never mixes projects in one shared key entry, and a
// project memory does not group with a global one.
func TestE6SignalsSharedTopicKeyOnlyGroupsSameProjectOrGlobals(t *testing.T) {
	h := newT5(t)
	folderA := h.folder(t, "one")
	folderB := h.folder(t, "two")

	a1, err := h.agentSave(t, saveWithTopic("e6-shared-a1",
		"El motor de base de datos usa SQLite.", folderA, "tema/motor"))
	if err != nil {
		t.Fatalf("Save(a1) = %v", err)
	}
	a2, err := h.agentSave(t, saveWithTopic("e6-shared-a2",
		"Las migraciones se aplican con la herramienta del proyecto.", folderA, "tema/motor"))
	if err != nil {
		t.Fatalf("Save(a2) = %v", err)
	}
	b1, err := h.agentSave(t, saveWithTopic("e6-shared-b1",
		"El registro de cambios se guarda en la base de datos.", folderB, "tema/motor"))
	if err != nil {
		t.Fatalf("Save(b1) = %v", err)
	}
	g1 := h.trustedSaveGlobalWithTopic(t, "e6-shared-g1", "La copia de seguridad se hace cada noche.", "tema/motor")
	g2 := h.trustedSaveGlobalWithTopic(t, "e6-shared-g2", "La copia de seguridad se verifica cada semana.", "tema/motor")

	// A lone project memory and a lone global memory sharing another key do not
	// form a shared topic: neither is of the same project nor both global.
	if _, err := h.agentSave(t, saveWithTopic("e6-shared-solo-p",
		"El servidor de aplicaciones usa dos procesos.", folderA, "tema/solo")); err != nil {
		t.Fatalf("Save(solo project) = %v", err)
	}
	h.trustedSaveGlobalWithTopic(t, "e6-shared-solo-g", "El servidor de aplicaciones registra en disco.", "tema/solo")

	res, err := h.trusted.Status(context.Background(), StatusRequest{Actor: personActor(), Curate: true})
	if err != nil {
		t.Fatalf("person Status(curate) = %v", err)
	}
	signals := res.Signals
	if signals == nil {
		t.Fatal("curate returned no signals")
	}
	entries := sharedKeysOf(signals, "tema/motor")
	if len(entries) != 2 {
		t.Fatalf("shared entries for tema/motor = %+v, want two: the project A pair and the global pair", entries)
	}
	if signals.TotalSharedTopicKeys != 2 {
		t.Errorf("TotalSharedTopicKeys = %d, want 2", signals.TotalSharedTopicKeys)
	}
	wantA := sortedIDs([]domain.ID{a1.MemoryID, a2.MemoryID})
	wantG := sortedIDs([]domain.ID{g1.MemoryID, g2.MemoryID})
	got := [][]domain.ID{entries[0].MemoryIDs, entries[1].MemoryIDs}
	if !equalIDs(got[0], wantA) && !equalIDs(got[1], wantA) {
		t.Errorf("no shared entry holds only project A's pair %v: %+v", wantA, entries)
	}
	if !equalIDs(got[0], wantG) && !equalIDs(got[1], wantG) {
		t.Errorf("no shared entry holds only the global pair %v: %+v", wantG, entries)
	}
	for _, entry := range entries {
		for _, id := range entry.MemoryIDs {
			if id == b1.MemoryID {
				t.Errorf("shared entry %+v mixes project B's memory %q", entry, b1.MemoryID)
			}
		}
	}
	if solo := sharedKeysOf(signals, "tema/solo"); len(solo) != 0 {
		t.Errorf("tema/solo entries = %+v, want none: a project memory and a global one do not share a topic", solo)
	}
}

// E6T6 finding (§13): empty_evidence is a property of the memory's evidence,
// not only of its current version: a memory that keeps evidence rows from an
// earlier version is not reported as empty_evidence, while a memory with no
// evidence rows at all is.
func TestE6SignalsEmptyEvidenceConsidersMemoryEvidenceNotOnlyCurrentVersion(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("e6-signals-evidence", "El motor de base de datos usa SQLite.", folder)
	req.Evidence = []EvidenceInput{reportEvidence("el agente informa el hecho")}
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	updated, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-signals-evidence-update",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("El motor de base de datos usa SQLite en produccion."),
	})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	if updated.Version != 2 {
		t.Fatalf("Update version = %d, want 2", updated.Version)
	}
	got := h.get(t, saved.MemoryID)
	if len(got.Evidence) == 0 {
		t.Fatal("get Evidence = none, want the evidence rows of the memory still listed")
	}

	none := h.saveSearch(t, "e6-signals-no-evidence", "La copia de seguridad se hace cada noche.", folder)

	res, err := h.agentStatus(t, StatusRequest{Curate: true, Path: folder})
	if err != nil {
		t.Fatalf("Status(curate) = %v", err)
	}
	if res.Signals == nil {
		t.Fatal("curate returned no signals")
	}
	entry, ok := signalOf(res.Signals, saved.MemoryID)
	if !ok {
		t.Fatalf("signals = %+v, want the memory with evidence %q", res.Signals, saved.MemoryID)
	}
	if slices.Contains(entry.Reasons, SignalEmptyEvidence) {
		t.Errorf("Reasons of the memory with evidence on an earlier version = %v, want no empty_evidence", entry.Reasons)
	}
	entryNone, ok := signalOf(res.Signals, none.MemoryID)
	if !ok {
		t.Fatalf("signals = %+v, want the memory without evidence %q", res.Signals, none.MemoryID)
	}
	if !slices.Contains(entryNone.Reasons, SignalEmptyEvidence) {
		t.Errorf("Reasons of the memory with no evidence = %v, want empty_evidence", entryNone.Reasons)
	}
}
