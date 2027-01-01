package app

import (
	"context"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// searchEntryByID returns the entry of id in res, or ok false.
func searchEntryByID(res SearchResult, id domain.ID) (SearchResultEntry, bool) {
	for _, entry := range res.Entries {
		if entry.MemoryID == id {
			return entry, true
		}
	}
	return SearchResultEntry{}, false
}

// T63 (§10, §12): supersede with a new memory that starts later closes the old
// memory at the new valid_from; as_of before the new start returns the old
// memory labelled superseded, and as_of from the new start returns the new one.
func TestT63SearchAsOfBeforeAndAfterReplacementStart(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	now := time.Now().UTC()
	oldFrom := now.Add(-2 * time.Hour)
	oldReq := completeSave("t63-old", "El motor de base de datos es SQLite.", folder)
	oldReq.ValidFrom = &oldFrom
	old, err := h.agentSave(t, oldReq)
	if err != nil {
		t.Fatalf("Save old = %v", err)
	}
	newFrom := now.Add(48 * time.Hour)
	req := supersedeNewContent("t63-supersede", old.MemoryID, 1, "El motor de base de datos es PostgreSQL.")
	req.ValidFrom = &newFrom
	res, err := h.trustedSupersede(t, req)
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}

	gotOld := h.get(t, old.MemoryID)
	if gotOld.ValidUntil == nil || !gotOld.ValidUntil.Equal(newFrom) {
		t.Fatalf("old ValidUntil = %v, want the new valid_from %v", gotOld.ValidUntil, newFrom)
	}
	gotNew := h.get(t, res.MemoryID)
	if !gotNew.ValidFrom.Equal(newFrom) {
		t.Fatalf("new ValidFrom = %v, want %v", gotNew.ValidFrom, newFrom)
	}

	// as_of between the old start and the new start: the old memory is in
	// force and appears labelled superseded; the new one has not started.
	before := newFrom.Add(-time.Hour)
	found, err := h.search(t, SearchRequest{Query: "motor", ProjectID: old.ProjectID, AsOf: &before})
	if err != nil {
		t.Fatalf("Search(as_of before) = %v", err)
	}
	if ids := searchEntryIDs(found); containsSearchID(ids, res.MemoryID) {
		t.Errorf("ids = %v, the new memory must not appear before its valid_from", ids)
	}
	entry, ok := searchEntryByID(found, old.MemoryID)
	if !ok {
		t.Fatalf("ids = %v, want the old memory under as_of before the new start", searchEntryIDs(found))
	}
	if entry.ReplacementLabel != domain.ReplacementSuperseded {
		t.Errorf("old ReplacementLabel = %q, want %q", entry.ReplacementLabel, domain.ReplacementSuperseded)
	}

	// as_of from the new start on: only the new memory.
	after := newFrom.Add(time.Hour)
	found, err = h.search(t, SearchRequest{Query: "motor", ProjectID: old.ProjectID, AsOf: &after})
	if err != nil {
		t.Fatalf("Search(as_of after) = %v", err)
	}
	ids := searchEntryIDs(found)
	if len(ids) != 1 || ids[0] != res.MemoryID {
		t.Errorf("ids = %v, want only the new memory %q", ids, res.MemoryID)
	}
	if entry, ok := searchEntryByID(found, res.MemoryID); !ok || entry.ReplacementLabel != domain.ReplacementNone {
		t.Errorf("new entry = %+v, want the new memory without a replacement label", entry)
	}

	// The exact boundary instant belongs to the new memory and not the old.
	atBoundary := newFrom
	found, err = h.search(t, SearchRequest{Query: "motor", ProjectID: old.ProjectID, AsOf: &atBoundary})
	if err != nil {
		t.Fatalf("Search(as_of boundary) = %v", err)
	}
	ids = searchEntryIDs(found)
	if len(ids) != 1 || ids[0] != res.MemoryID {
		t.Errorf("ids at boundary = %v, want only the new memory %q", ids, res.MemoryID)
	}

	// Project isolation holds under as_of: another project never sees the old
	// memory.
	other := h.folder(t, "other")
	otherSaved := h.saveSearch(t, "t63-other", "El motor de base de datos es SQLite en otro proyecto.", other)
	foreign, err := h.search(t, SearchRequest{
		Query: "motor", ProjectID: otherSaved.ProjectID, ScopeFilter: port.ScopeFilterProject, AsOf: &before,
	})
	if err != nil {
		t.Fatalf("Search(other, as_of) = %v", err)
	}
	if containsSearchID(searchEntryIDs(foreign), old.MemoryID) {
		t.Errorf("ids = %v, another project's replaced memory was revealed under as_of", searchEntryIDs(foreign))
	}
}

// T153 (§10, D-E4-3): a replacement that starts in the future closes the old
// memory at the new valid_from; the default search without as_of keeps
// returning the old memory labelled scheduled_replacement until that day, and
// that day returns the new one, with no gap and no overlap at the boundary.
func TestT153SearchScheduledReplacementWindowAndBoundary(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	old, err := h.agentSave(t, completeSave("t153-old", "El motor de base de datos es SQLite.", folder))
	if err != nil {
		t.Fatalf("Save old = %v", err)
	}
	future := time.Now().UTC().Add(48 * time.Hour)
	req := supersedeNewContent("t153-supersede", old.MemoryID, 1, "El motor de base de datos es PostgreSQL.")
	req.ValidFrom = &future
	res, err := h.trustedSupersede(t, req)
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	gotOld := h.get(t, old.MemoryID)
	if gotOld.ValidUntil == nil || !gotOld.ValidUntil.Equal(future) {
		t.Fatalf("old ValidUntil = %v, want the new valid_from %v", gotOld.ValidUntil, future)
	}

	// Default search without as_of during the scheduled window: the old memory
	// is still returned, labelled scheduled_replacement, and the new one has
	// not started.
	found, err := h.search(t, SearchRequest{Query: "motor", ProjectID: old.ProjectID})
	if err != nil {
		t.Fatalf("Search(default) = %v", err)
	}
	ids := searchEntryIDs(found)
	if containsSearchID(ids, res.MemoryID) {
		t.Errorf("ids = %v, the scheduled replacement must not appear before its valid_from", ids)
	}
	entry, ok := searchEntryByID(found, old.MemoryID)
	if !ok {
		t.Fatalf("ids = %v, want the old memory during the scheduled window (R3-002)", ids)
	}
	if entry.ReplacementLabel != domain.ReplacementScheduled {
		t.Errorf("old ReplacementLabel = %q, want %q", entry.ReplacementLabel, domain.ReplacementScheduled)
	}
	if entry.Status == domain.StatusSuperseded && entry.ReplacementLabel != domain.ReplacementScheduled {
		t.Errorf("old entry = %+v, want scheduled_replacement", entry)
	}

	// One nanosecond before the new start the old memory is still returned
	// labelled scheduled_replacement.
	justBefore := future.Add(-time.Nanosecond)
	found, err = h.search(t, SearchRequest{Query: "motor", ProjectID: old.ProjectID, AsOf: &justBefore})
	if err != nil {
		t.Fatalf("Search(as_of before boundary) = %v", err)
	}
	if entry, ok := searchEntryByID(found, old.MemoryID); !ok || entry.ReplacementLabel != domain.ReplacementSuperseded {
		t.Errorf("ids = %v entry = %+v, want the old memory labelled superseded before the boundary", searchEntryIDs(found), entry)
	}

	// On the start instant the new memory appears and the old one disappears,
	// with no gap and no overlap.
	onStart := future
	found, err = h.search(t, SearchRequest{Query: "motor", ProjectID: old.ProjectID, AsOf: &onStart})
	if err != nil {
		t.Fatalf("Search(as_of boundary) = %v", err)
	}
	ids = searchEntryIDs(found)
	if len(ids) != 1 || ids[0] != res.MemoryID {
		t.Errorf("ids at boundary = %v, want only the new memory %q", ids, res.MemoryID)
	}

	// The default search with the clock at the boundary returns the new memory.
	h2 := newT5WithStore(t, h.store, h.dbPath, h.base)
	deps := h2.deps
	deps.Clock = &fixedSearchClock{now: future}
	agentAtBoundary := NewAgentEntry(deps)
	atBoundary, err := agentAtBoundary.Search(context.Background(), SearchRequest{
		Actor: agentActor(), Query: "motor", ProjectID: old.ProjectID,
	})
	if err != nil {
		t.Fatalf("Search(default, clock at boundary) = %v", err)
	}
	ids = searchEntryIDs(atBoundary)
	if len(ids) != 1 || ids[0] != res.MemoryID {
		t.Errorf("ids with clock at boundary = %v, want only the new memory %q", ids, res.MemoryID)
	}
}

// T152 as_of part (§10, D-E4-2): a replacement that started before or at the
// same time as the replaced memory ends it at the replacement instant; as_of
// before that instant shows both memories, and from the replacement on only
// the new one.
func TestT152SearchAsOfShowsBothMemoriesBeforeReplacementInstant(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	now := time.Now().UTC()
	oldFrom := now.Add(-2 * time.Hour)
	oldReq := completeSave("t152-asof-old", "El motor de base de datos es SQLite.", folder)
	oldReq.ValidFrom = &oldFrom
	old, err := h.agentSave(t, oldReq)
	if err != nil {
		t.Fatalf("Save old = %v", err)
	}
	newFrom := now.Add(-3 * time.Hour)
	replReq := completeSave("t152-asof-new", "El motor de base de datos es PostgreSQL.", folder)
	replReq.ValidFrom = &newFrom
	replacement, err := h.agentSave(t, replReq)
	if err != nil {
		t.Fatalf("Save replacement = %v", err)
	}
	res, err := h.trustedSupersede(t, SupersedeRequest{
		IdempotencyKey:  "t152-asof-supersede",
		MemoryID:        old.MemoryID,
		ExpectedVersion: 1,
		ReplacementID:   replacement.MemoryID,
	})
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	if res.ValidUntil == nil {
		t.Fatal("result ValidUntil = nil, want the replacement instant")
	}
	closing := *res.ValidUntil

	// as_of one hour before the earliest start: neither memory is valid yet.
	beforeAll := newFrom.Add(-time.Hour)
	found, err := h.search(t, SearchRequest{Query: "motor", ProjectID: old.ProjectID, AsOf: &beforeAll})
	if err != nil {
		t.Fatalf("Search(as_of before all) = %v", err)
	}
	if ids := searchEntryIDs(found); len(ids) != 0 {
		t.Errorf("ids before all = %v, want none", ids)
	}

	// as_of between the old start and the replacement instant: both memories
	// are shown, the replaced one labelled superseded.
	between := oldFrom.Add(30 * time.Minute)
	found, err = h.search(t, SearchRequest{Query: "motor", ProjectID: old.ProjectID, AsOf: &between})
	if err != nil {
		t.Fatalf("Search(as_of between) = %v", err)
	}
	ids := searchEntryIDs(found)
	if len(ids) != 2 || !containsSearchID(ids, old.MemoryID) || !containsSearchID(ids, replacement.MemoryID) {
		t.Fatalf("ids between = %v, want both memories", ids)
	}
	if entry, ok := searchEntryByID(found, old.MemoryID); !ok || entry.ReplacementLabel != domain.ReplacementSuperseded {
		t.Errorf("old entry = %+v, want labelled superseded", entry)
	}

	// as_of at the replacement instant and after: only the new memory.
	for _, at := range []time.Time{closing, closing.Add(time.Hour)} {
		found, err = h.search(t, SearchRequest{Query: "motor", ProjectID: old.ProjectID, AsOf: &at})
		if err != nil {
			t.Fatalf("Search(as_of %v) = %v", at, err)
		}
		ids = searchEntryIDs(found)
		if len(ids) != 1 || ids[0] != replacement.MemoryID {
			t.Errorf("ids at %v = %v, want only the new memory %q", at, ids, replacement.MemoryID)
		}
	}
}

// T32b (§10, D-E4-4): a memory whose valid_until has passed is visible under
// as_of inside its range, and get reports the stored validity data.
func TestT32bSearchAsOfSeesMemoryWithPastValidUntilAndGetReportsValidity(t *testing.T) {
	h := newT5(t)
	clock := &fixedSearchClock{now: time.Date(2026, 3, 1, 0, 0, 0, 0, time.UTC)}
	deps := h.deps
	deps.Clock = clock
	agent := NewAgentEntry(deps)
	folder := h.folder(t, "notes")

	from := time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)
	until := time.Date(2026, 2, 1, 0, 0, 0, 0, time.UTC)
	req := completeSave("t32b", "El motor de base de datos usa SQLite.", folder)
	req.Actor = agentActor()
	req.ValidFrom = &from
	req.ValidUntil = &until
	saved, err := agent.Save(context.Background(), req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}

	// Default search excludes it: its validity has ended.
	found, err := agent.Search(context.Background(), SearchRequest{
		Actor: agentActor(), Query: "sqlite", ProjectID: saved.ProjectID,
	})
	if err != nil {
		t.Fatalf("Search(default) = %v", err)
	}
	if containsSearchID(searchEntryIDs(found), saved.MemoryID) {
		t.Errorf("ids = %v, expired memory must be excluded by default (T32)", searchEntryIDs(found))
	}

	// as_of inside the range returns it.
	inside := time.Date(2026, 1, 15, 0, 0, 0, 0, time.UTC)
	found, err = agent.Search(context.Background(), SearchRequest{
		Actor: agentActor(), Query: "sqlite", ProjectID: saved.ProjectID, AsOf: &inside,
	})
	if err != nil {
		t.Fatalf("Search(as_of inside) = %v", err)
	}
	if ids := searchEntryIDs(found); len(ids) != 1 || ids[0] != saved.MemoryID {
		t.Errorf("ids = %v, want the expired memory under as_of inside its range (T32b)", ids)
	}
	entry, _ := searchEntryByID(found, saved.MemoryID)
	if entry.ValidUntil == nil || !entry.ValidUntil.Equal(until) || !entry.ValidFrom.Equal(from) {
		t.Errorf("entry validity = %v..%v, want %v..%v", entry.ValidFrom, entry.ValidUntil, from, until)
	}
	if entry.ReplacementLabel != domain.ReplacementNone {
		t.Errorf("ReplacementLabel = %q, want none: the memory expired, it was not replaced", entry.ReplacementLabel)
	}

	// as_of at or after valid_until excludes it.
	for _, at := range []time.Time{until, until.Add(time.Hour)} {
		found, err = agent.Search(context.Background(), SearchRequest{
			Actor: agentActor(), Query: "sqlite", ProjectID: saved.ProjectID, AsOf: &at,
		})
		if err != nil {
			t.Fatalf("Search(as_of %v) = %v", at, err)
		}
		if ids := searchEntryIDs(found); len(ids) != 0 {
			t.Errorf("ids at %v = %v, want none", at, ids)
		}
	}

	// get reports the stored validity interval of the memory.
	got := h.get(t, saved.MemoryID)
	if !got.ValidFrom.Equal(from) || got.ValidUntil == nil || !got.ValidUntil.Equal(until) {
		t.Errorf("get validity = %v..%v, want %v..%v", got.ValidFrom, got.ValidUntil, from, until)
	}
}

// Proposals stay hidden under as_of unless include_proposals asks for them
// (§12), and the project isolation of as_of holds for a proposal target.
func TestSearchAsOfKeepsProposalsHiddenByDefault(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	old, err := h.agentSave(t, completeSave("asof-prop-old", "El motor de base de datos es SQLite.", folder))
	if err != nil {
		t.Fatalf("Save old = %v", err)
	}
	future := time.Now().UTC().Add(48 * time.Hour)
	req := supersedeNewContent("asof-prop-sup", old.MemoryID, 1, "El motor de base de datos es PostgreSQL.")
	req.ValidFrom = &future
	if _, err := h.trustedSupersede(t, req); err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	// Turn the replacement into a pending proposal directly through the store,
	// standing in for the proposal path of E4T3.
	var proposalID domain.ID
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		relations, err := tx.ListRelations(ctx, old.MemoryID, old.ProjectID)
		if err != nil {
			return err
		}
		for _, rel := range relations {
			if rel.RelationType == domain.RelationTypeSupersedes && rel.ToMemoryID == old.MemoryID {
				proposalID = rel.FromMemoryID
			}
		}
		record, err := tx.CurrentMemory(ctx, proposalID)
		if err != nil {
			return err
		}
		record.ProposalState = domain.ProposalPendingApproval
		record.ProposalForMemoryID = old.MemoryID
		record.ProposalForVersion = 1
		record.Version++
		return tx.UpdateMemory(ctx, record)
	}); err != nil {
		t.Fatalf("mark proposal: %v", err)
	}

	// The proposal starts in the future: as_of inside its validity still hides
	// it by default, and include_proposals returns it.
	inside := future.Add(time.Hour)
	found, err := h.search(t, SearchRequest{Query: "motor", ProjectID: old.ProjectID, AsOf: &inside})
	if err != nil {
		t.Fatalf("Search(as_of) = %v", err)
	}
	if containsSearchID(searchEntryIDs(found), proposalID) {
		t.Errorf("ids = %v, a pending proposal must stay hidden under as_of", searchEntryIDs(found))
	}
	withProposals, err := h.search(t, SearchRequest{
		Query: "motor", ProjectID: old.ProjectID, AsOf: &inside, IncludeProposals: true,
	})
	if err != nil {
		t.Fatalf("Search(as_of, include_proposals) = %v", err)
	}
	if !containsSearchID(searchEntryIDs(withProposals), proposalID) {
		t.Errorf("ids = %v, want the proposal with include_proposals", searchEntryIDs(withProposals))
	}
}
