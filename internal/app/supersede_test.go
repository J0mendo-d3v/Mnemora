package app

import (
	"context"
	"errors"
	"reflect"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

func (h *t5) agentSupersede(t *testing.T, req SupersedeRequest) (SupersedeResult, error) {
	t.Helper()
	if req.Actor == (domain.Actor{}) {
		req.Actor = agentActor()
	}
	return h.agent.Supersede(context.Background(), req)
}

func (h *t5) trustedSupersede(t *testing.T, req SupersedeRequest) (SupersedeResult, error) {
	t.Helper()
	if req.Actor == (domain.Actor{}) {
		req.Actor = personActor()
	}
	return h.trusted.Supersede(context.Background(), req)
}

// supersedeNewContent builds a supersede request carrying the content of a
// new memory, complete so the replacement is active.
func supersedeNewContent(key string, memoryID domain.ID, version int, content string) SupersedeRequest {
	return SupersedeRequest{
		IdempotencyKey:  key,
		MemoryID:        memoryID,
		ExpectedVersion: version,
		Content:         content,
		Source:          "agent",
		MemoryType:      domain.MemoryTypeSemantic,
		RetrievalCue:    "cuando se pregunte por el tema",
		Relevance:       "evita repetir la investigacion",
		EpistemicStatus: domain.EpistemicObservation,
	}
}

// T78 (§5, §9.2 confirmada): an agent supersedes an unconfirmed memory of its
// project with the content of a new memory. The old memory becomes superseded
// with valid_until set, the supersedes relation goes from the new memory to
// the old one, and history keeps both memories with their versions.
func TestT78AgentSupersedesUnconfirmedMemoryInSameProject(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	old, err := h.agentSave(t, completeSave("t78-old", "El motor de base de datos es SQLite.", folder))
	if err != nil {
		t.Fatalf("Save old = %v", err)
	}
	req := supersedeNewContent("t78-supersede", old.MemoryID, 1, "El motor de base de datos es PostgreSQL.")
	res, err := h.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	if res.MemoryID.IsEmpty() || res.MemoryID == old.MemoryID {
		t.Fatalf("result MemoryID = %q, want a new memory id", res.MemoryID)
	}
	if res.RelationID.IsEmpty() {
		t.Error("RelationID is empty, want the supersedes relation id")
	}
	if res.Status != domain.StatusSuperseded {
		t.Errorf("result Status = %q, want superseded", res.Status)
	}
	if res.ValidUntil == nil {
		t.Error("result ValidUntil = nil, want the closing instant")
	}
	if res.ProposalState != domain.ProposalNone {
		t.Errorf("result ProposalState = %q, want none for a direct replacement", res.ProposalState)
	}
	if !res.PendingCaseID.IsEmpty() {
		t.Errorf("result PendingCaseID = %q, want none for a direct replacement", res.PendingCaseID)
	}

	gotOld := h.get(t, old.MemoryID)
	if gotOld.Status != domain.StatusSuperseded {
		t.Errorf("old Status = %q, want superseded", gotOld.Status)
	}
	if gotOld.ValidUntil == nil || res.ValidUntil == nil || !gotOld.ValidUntil.Equal(*res.ValidUntil) {
		t.Errorf("old ValidUntil = %v, want the result's %v", gotOld.ValidUntil, res.ValidUntil)
	}
	gotNew := h.get(t, res.MemoryID)
	if gotNew.Status != domain.StatusActive || gotNew.Content != req.Content || gotNew.Version != 1 {
		t.Errorf("new memory = status %q version %d content %q, want active v1 with the new content", gotNew.Status, gotNew.Version, gotNew.Content)
	}
	if gotNew.ProjectID != old.ProjectID {
		t.Errorf("new ProjectID = %q, want the old project %q", gotNew.ProjectID, old.ProjectID)
	}
	if gotNew.ProvenanceLevel != domain.ProvenanceDeclared || gotNew.Authority != domain.AuthorityAgentDeclared {
		t.Errorf("new provenance/authority = %q/%q, want declared/agent_declared", gotNew.ProvenanceLevel, gotNew.Authority)
	}

	// The supersedes relation goes from the new memory to the replaced one and
	// is visible from both sides.
	if !hasRelationView(gotOld.Relations, domain.RelationTypeSupersedes, res.MemoryID, old.MemoryID) {
		t.Errorf("old Relations = %+v, want supersedes from the new memory", gotOld.Relations)
	}
	if !hasRelationView(gotNew.Relations, domain.RelationTypeSupersedes, res.MemoryID, old.MemoryID) {
		t.Errorf("new Relations = %+v, want supersedes to the old memory", gotNew.Relations)
	}
	db := openRawDB(t, h.dbPath)
	var relType, fromID, toID, actorKind, agentID string
	if err := db.QueryRow(`SELECT relation_type, from_memory_id, to_memory_id, actor_kind, agent_id
		FROM relations WHERE id = ?`, string(res.RelationID)).Scan(&relType, &fromID, &toID, &actorKind, &agentID); err != nil {
		t.Fatalf("read relation row: %v", err)
	}
	if relType != string(domain.RelationTypeSupersedes) || fromID != string(res.MemoryID) || toID != string(old.MemoryID) ||
		actorKind != string(domain.ActorAgent) || agentID != "agent-1" {
		t.Errorf("relation row = %q %q->%q by %q/%q, want supersedes new->old by agent-1", relType, fromID, toID, actorKind, agentID)
	}

	// History keeps both memories: the old one with its one version, the new
	// one with its first version.
	histOld := h.history(t, old.MemoryID)
	if len(histOld.Versions) != 1 || histOld.Versions[0].Content != "El motor de base de datos es SQLite." {
		t.Errorf("old history = %+v, want its one version kept", histOld.Versions)
	}
	histNew := h.history(t, res.MemoryID)
	if len(histNew.Versions) != 1 || histNew.Versions[0].Content != req.Content {
		t.Errorf("new history = %+v, want its first version", histNew.Versions)
	}

	// The replaced memory is no longer returned by the default search, and the
	// new one is.
	found, err := h.search(t, SearchRequest{Query: "motor", ProjectID: old.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	ids := searchEntryIDs(found)
	if containsSearchID(ids, old.MemoryID) {
		t.Errorf("search ids = %v, superseded memory must be excluded by default", ids)
	}
	if !containsSearchID(ids, res.MemoryID) {
		t.Errorf("search ids = %v, want the new memory", ids)
	}

	// Nothing was deleted: two memories and two versions remain.
	if n := countRows(t, db, "memories"); n != 2 {
		t.Errorf("memories = %d, want 2", n)
	}
	if n := countRows(t, db, "memory_versions"); n != 2 {
		t.Errorf("memory_versions = %d, want 2", n)
	}
}

// T79 (§5, D-E4-1): a supersede whose replacement belongs to another project
// answers not_found with the same shape as a nonexistent id and writes
// nothing; T108 (§3, C3): a project memory against a global one is
// invalid_input and writes nothing.
func TestT79T108SupersedeScopeRulesWriteNothing(t *testing.T) {
	h := newT5(t)
	ownFolder := h.folder(t, "one")
	foreignFolder := h.folder(t, "two")
	own := h.saveSearch(t, "t79-own", "El motor de base de datos es SQLite.", ownFolder)
	foreign := h.saveSearch(t, "t79-foreign", "El motor de base de datos no es SQLite.", foreignFolder)
	global := h.saveGlobalTrusted(t, "t79-global", "El motor de base de datos global usa SQLite.")

	before := fullStoreCounts(t, h.dbPath)
	missing := supersedeNewContent("t79-missing", own.MemoryID, 1, "El motor de base de datos es PostgreSQL.")
	missing.ReplacementID = "no-such-memory"
	missing.Content = ""
	_, errMissing := h.agentSupersede(t, missing)
	requireCode(t, errMissing, domain.CodeNotFound, "replacement_id")

	foreignReq := supersedeNewContent("t79-foreign-req", own.MemoryID, 1, "")
	foreignReq.Content = ""
	foreignReq.ReplacementID = foreign.MemoryID
	_, errForeign := h.agentSupersede(t, foreignReq)
	requireCode(t, errForeign, domain.CodeNotFound, "replacement_id")
	if errMissing.Error() != errForeign.Error() {
		t.Errorf("foreign answer %q differs from missing answer %q", errForeign, errMissing)
	}
	var deMissing, deForeign *domain.Error
	if !errors.As(errMissing, &deMissing) || !errors.As(errForeign, &deForeign) ||
		deMissing.Code != deForeign.Code || deMissing.Field != deForeign.Field ||
		!reflect.DeepEqual(deMissing.Data, deForeign.Data) {
		t.Errorf("missing %v and foreign %v must be the same answer", errMissing, errForeign)
	}

	// Project against global and global against project are invalid_input.
	req := supersedeNewContent("t108-pg", own.MemoryID, 1, "")
	req.Content = ""
	req.ReplacementID = global.MemoryID
	_, err := h.trustedSupersede(t, req)
	requireCode(t, err, domain.CodeInvalidInput, "replacement_id")
	if got := h.get(t, global.MemoryID); got.Status != domain.StatusActive {
		t.Errorf("global memory changed to %q", got.Status)
	}
	reverse := supersedeNewContent("t108-gp", global.MemoryID, 1, "")
	reverse.Content = ""
	reverse.ReplacementID = own.MemoryID
	_, err = h.trustedSupersede(t, reverse)
	requireCode(t, err, domain.CodeInvalidInput, "replacement_id")

	// The replacement target is read with the same not_found shape when the
	// target id does not exist, and a foreign target as target is not found.
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("refused supersede changed the store: %v -> %v", before, after)
	}
	assertNoIdempotencyKey(t, h.dbPath, "t79-missing")
	assertNoIdempotencyKey(t, h.dbPath, "t79-foreign-req")
	assertNoIdempotencyKey(t, h.dbPath, "t108-pg")
	assertNoIdempotencyKey(t, h.dbPath, "t108-gp")
}

// Input rules of supersede: propose_only is refused with invalid_input naming
// the field, the same memory on both sides, both inputs or neither, and
// expected_version, idempotency_key and memory_id are mandatory. Every
// rejection writes nothing and stores no key.
func TestE4SupersedeInputRulesWriteNothing(t *testing.T) {
	h := newT5(t)
	own := h.saveOne(t, "t-input", "El motor de base de datos es SQLite.")
	before := fullStoreCounts(t, h.dbPath)

	base := supersedeNewContent("t-input-ok", own.MemoryID, 1, "El motor de base de datos es PostgreSQL.")
	both := base
	both.ReplacementID = h.saveOne(t, "t-input-other", "Otra memoria del proyecto.").MemoryID
	before = fullStoreCounts(t, h.dbPath)
	propose := base
	propose.ProposeOnly = true
	sameID := base
	sameID.Content = ""
	sameID.ReplacementID = own.MemoryID
	neither := base
	neither.Content = "   "
	noVersion := base
	noVersion.ExpectedVersion = 0
	stale := base
	stale.ExpectedVersion = 2
	noKey := base
	noKey.IdempotencyKey = ""
	noMemory := base
	noMemory.MemoryID = ""

	cases := []struct {
		name  string
		req   SupersedeRequest
		code  domain.Code
		field string
	}{
		{"propose_only", propose, domain.CodeInvalidInput, "propose_only"},
		{"both replacement_id and content", both, domain.CodeInvalidInput, "replacement_id"},
		{"same memory on both sides", sameID, domain.CodeInvalidInput, "replacement_id"},
		{"neither replacement_id nor content", neither, domain.CodeInvalidInput, "content"},
		{"missing expected_version", noVersion, domain.CodeInvalidInput, "expected_version"},
		{"stale expected_version", stale, domain.CodeVersionConflict, "expected_version"},
		{"missing idempotency_key", noKey, domain.CodeInvalidInput, "idempotency_key"},
		{"missing memory_id", noMemory, domain.CodeInvalidInput, "memory_id"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			_, err := h.agentSupersede(t, tc.req)
			requireCode(t, err, tc.code, tc.field)
		})
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("refused supersede changed the store: %v -> %v", before, after)
	}
	for _, key := range []string{"t-input-ok"} {
		assertNoIdempotencyKey(t, h.dbPath, key)
	}
}

// T152 (§10, D-E4-2): a replacement that started before or at the same time
// as the replaced memory ends it at the replacement instant, not at the new
// valid_from; an existing valid_until is never extended, and a replacement
// whose closing instant cannot follow the old valid_from is invalid_input.
func TestT152SupersedeClosesAtReplacementInstantWhenNewStartedEarlier(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	now := time.Now().UTC()
	oldFrom := now.Add(-2 * time.Hour)
	oldReq := completeSave("t152-old", "El motor de base de datos es SQLite.", folder)
	oldReq.ValidFrom = &oldFrom
	old, err := h.agentSave(t, oldReq)
	if err != nil {
		t.Fatalf("Save old = %v", err)
	}
	newFrom := now.Add(-3 * time.Hour)
	replacementReq := completeSave("t152-new", "El motor de base de datos es PostgreSQL.", folder)
	replacementReq.ValidFrom = &newFrom
	replacement, err := h.agentSave(t, replacementReq)
	if err != nil {
		t.Fatalf("Save replacement = %v", err)
	}

	res, err := h.trustedSupersede(t, SupersedeRequest{
		IdempotencyKey:  "t152-supersede",
		MemoryID:        old.MemoryID,
		ExpectedVersion: 1,
		ReplacementID:   replacement.MemoryID,
	})
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	if res.MemoryID != replacement.MemoryID || res.Status != domain.StatusSuperseded {
		t.Errorf("result = %+v, want the existing replacement superseded", res)
	}
	gotOld := h.get(t, old.MemoryID)
	if gotOld.Status != domain.StatusSuperseded || gotOld.ValidUntil == nil {
		t.Fatalf("old = status %q valid_until %v, want superseded with valid_until", gotOld.Status, gotOld.ValidUntil)
	}
	// The closing instant is the replacement instant (now, after oldFrom), not
	// the new memory's earlier valid_from.
	if !gotOld.ValidUntil.After(oldFrom) {
		t.Errorf("old ValidUntil = %v, want after the old valid_from %v", gotOld.ValidUntil, oldFrom)
	}
	if res.ValidUntil == nil || !res.ValidUntil.Equal(*gotOld.ValidUntil) {
		t.Errorf("result ValidUntil = %v, want the stored %v", res.ValidUntil, gotOld.ValidUntil)
	}
	if gotOld.ValidUntil.Before(now.Add(-time.Minute)) {
		t.Errorf("old ValidUntil = %v, want the replacement instant near %v, not the new valid_from %v",
			gotOld.ValidUntil, now, newFrom)
	}

	// The replacement with a later valid_from closes the old memory at that
	// valid_from (the general rule of §10).
	h2 := newT5(t)
	old2, err := h2.agentSave(t, completeSave("t152b-old", "El motor de base de datos es SQLite.", h2.folder(t, "notes")))
	if err != nil {
		t.Fatalf("Save old2 = %v", err)
	}
	future := time.Now().UTC().Add(48 * time.Hour)
	newReq := supersedeNewContent("t152b", old2.MemoryID, 1, "El motor de base de datos es PostgreSQL.")
	newReq.ValidFrom = &future
	if _, err := h2.trustedSupersede(t, newReq); err != nil {
		t.Fatalf("Supersede future = %v", err)
	}
	gotOld2 := h2.get(t, old2.MemoryID)
	if gotOld2.Status != domain.StatusSuperseded || gotOld2.ValidUntil == nil || !gotOld2.ValidUntil.Equal(future) {
		t.Errorf("old2 = status %q valid_until %v, want superseded until the new valid_from %v",
			gotOld2.Status, gotOld2.ValidUntil, future)
	}

	// An existing valid_until is never extended: an old memory that already
	// ends before the replacement instant keeps its earlier end.
	h3 := newT5(t)
	from3 := time.Now().UTC().Add(-2 * time.Hour)
	until3 := time.Now().UTC().Add(time.Hour)
	req3 := completeSave("t152c-old", "El motor de base de datos es SQLite.", h3.folder(t, "notes"))
	req3.ValidFrom = &from3
	req3.ValidUntil = &until3
	old3, err := h3.agentSave(t, req3)
	if err != nil {
		t.Fatalf("Save old3 = %v", err)
	}
	future3 := time.Now().UTC().Add(72 * time.Hour)
	req3b := supersedeNewContent("t152c", old3.MemoryID, 1, "El motor de base de datos es PostgreSQL.")
	req3b.ValidFrom = &future3
	if _, err := h3.trustedSupersede(t, req3b); err != nil {
		t.Fatalf("Supersede bounded = %v", err)
	}
	gotOld3 := h3.get(t, old3.MemoryID)
	if gotOld3.ValidUntil == nil || !gotOld3.ValidUntil.Equal(until3) {
		t.Errorf("old3 ValidUntil = %v, want its existing %v kept, never extended", gotOld3.ValidUntil, until3)
	}

	// A closing instant that cannot follow the old valid_from is invalid_input
	// and writes nothing: with the clock pinned to the old memory's own start
	// instant, the replacement falls on that same instant and the closing
	// instant would equal valid_from, which the schema forbids.
	h4 := newT5(t)
	pinned := time.Now().UTC().Add(-time.Hour)
	pinDeps := h4.deps
	pinDeps.Clock = &fixedSearchClock{now: pinned}
	entry := NewTrustedClientEntry(pinDeps)
	pinReq := completeSave("t152d-old", "El motor de base de datos es SQLite.", h4.folder(t, "notes"))
	pinReq.Actor = personActor()
	pinReq.ValidFrom = &pinned
	old4, err := entry.Save(context.Background(), pinReq)
	if err != nil {
		t.Fatalf("pinned Save old = %v", err)
	}
	before4 := fullStoreCounts(t, h4.dbPath)
	pinRes, err := entry.Supersede(context.Background(), SupersedeRequest{
		Actor:           personActor(),
		IdempotencyKey:  "t152d-supersede",
		MemoryID:        old4.MemoryID,
		ExpectedVersion: 1,
		Content:         "El motor de base de datos es PostgreSQL.",
		Source:          "person",
		MemoryType:      domain.MemoryTypeSemantic,
		RetrievalCue:    "cuando se pregunte por el tema",
		Relevance:       "evita repetir la investigacion",
		EpistemicStatus: domain.EpistemicObservation,
	})
	_ = pinRes
	requireCode(t, err, domain.CodeInvalidInput, "valid_until")
	if after := fullStoreCounts(t, h4.dbPath); !equalCounts(after, before4) {
		t.Errorf("refused supersede changed the store: %v -> %v", before4, after)
	}
	assertNoIdempotencyKey(t, h4.dbPath, "t152d-supersede")
	if got := h4.get(t, old4.MemoryID); got.Status != domain.StatusActive || got.ValidUntil != nil {
		t.Errorf("old4 = status %q valid_until %v, want untouched active", got.Status, got.ValidUntil)
	}

}
