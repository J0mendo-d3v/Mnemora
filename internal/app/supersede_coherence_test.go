package app

import (
	"context"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// E4 coherence item 1: update, from either entry and including evidence-only
// changes, on a memory whose stored status is superseded is refused with
// version_conflict on memory_id and writes nothing (§4: the only exit from
// superseded is an approved succession). This covers the reproduced bug in
// e43e157 where an agent update resurrected a replaced memory, and the
// scheduled window where the replaced memory is still in force.
func TestE4UpdateOfReplacedMemoryIsRefused(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	old, err := h.agentSave(t, completeSave("coh-old", "El motor de base de datos es SQLite.", folder))
	if err != nil {
		t.Fatalf("Save old = %v", err)
	}
	res, err := h.agentSupersede(t, supersedeNewContent("coh-sup", old.MemoryID, 1,
		"El motor de base de datos es PostgreSQL."))
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	if got := h.get(t, old.MemoryID); got.Status != domain.StatusSuperseded {
		t.Fatalf("old status = %q, want superseded", got.Status)
	}
	before := fullStoreCounts(t, h.dbPath)
	beforeOld := h.get(t, old.MemoryID)

	newContent := "El motor de base de datos es MariaDB."
	evidenceOnly := UpdateRequest{
		IdempotencyKey:  "coh-evidence",
		MemoryID:        old.MemoryID,
		ExpectedVersion: beforeOld.Version,
		Evidence:        []EvidenceInput{reportEvidence("informe del agente sobre el motor")},
	}
	contentChange := UpdateRequest{
		IdempotencyKey:  "coh-content",
		MemoryID:        old.MemoryID,
		ExpectedVersion: beforeOld.Version,
		Content:         &newContent,
	}
	cases := []struct {
		name    string
		trusted bool
		req     UpdateRequest
	}{
		{"agent content", false, contentChange},
		{"agent evidence only", false, evidenceOnly},
		{"trusted content", true, contentChange},
		{"trusted evidence only", true, evidenceOnly},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			var err error
			if tc.trusted {
				_, err = h.trustedUpdate(t, tc.req)
			} else {
				_, err = h.agentUpdate(t, tc.req)
			}
			requireCode(t, err, domain.CodeVersionConflict, "memory_id")
		})
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("refused update changed the store: %v -> %v", before, after)
	}
	afterOld := h.get(t, old.MemoryID)
	if afterOld.Status != domain.StatusSuperseded || afterOld.Version != beforeOld.Version ||
		!sameOptionalTime(afterOld.ValidUntil, beforeOld.ValidUntil) {
		t.Errorf("old memory changed by refused updates: %+v -> %+v", beforeOld, afterOld)
	}
	for _, key := range []string{"coh-evidence", "coh-content"} {
		assertNoIdempotencyKey(t, h.dbPath, key)
	}
	// Search still returns only the new memory.
	found, err := h.search(t, SearchRequest{Query: "motor", ProjectID: old.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	ids := searchEntryIDs(found)
	if containsSearchID(ids, old.MemoryID) || !containsSearchID(ids, res.MemoryID) {
		t.Errorf("ids = %v, want only the new memory %q", ids, res.MemoryID)
	}

	// The scheduled window is covered too: a replacement that starts in the
	// future leaves the old memory superseded with a future valid_until, and
	// update is still refused.
	h2 := newT5(t)
	old2, err := h2.agentSave(t, completeSave("coh-sched-old", "El motor de base de datos es SQLite.", h2.folder(t, "notes")))
	if err != nil {
		t.Fatalf("Save old2 = %v", err)
	}
	future := time.Now().UTC().Add(48 * time.Hour)
	schedReq := supersedeNewContent("coh-sched-sup", old2.MemoryID, 1, "El motor de base de datos es PostgreSQL.")
	schedReq.ValidFrom = &future
	if _, err := h2.trustedSupersede(t, schedReq); err != nil {
		t.Fatalf("Supersede scheduled = %v", err)
	}
	before2 := fullStoreCounts(t, h2.dbPath)
	_, err = h2.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "coh-sched-update",
		MemoryID:        old2.MemoryID,
		ExpectedVersion: 1,
		Content:         &newContent,
	})
	requireCode(t, err, domain.CodeVersionConflict, "memory_id")
	if after := fullStoreCounts(t, h2.dbPath); !equalCounts(after, before2) {
		t.Errorf("refused scheduled update changed the store: %v -> %v", before2, after)
	}
	assertNoIdempotencyKey(t, h2.dbPath, "coh-sched-update")
	if got := h2.get(t, old2.MemoryID); got.Status != domain.StatusSuperseded || got.Version != 1 {
		t.Errorf("scheduled old memory changed: status %q version %d", got.Status, got.Version)
	}
}

// E4 coherence item 2: the start date of a memory that replaces another one
// (it has an outgoing supersedes relation) cannot change; update refuses
// valid_from with invalid_input and writes nothing. Its other fields stay
// editable and the replaced memory is not altered.
func TestE4UpdateCannotChangeStartOfReplacementMemory(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	old, err := h.agentSave(t, completeSave("start-old", "El motor de base de datos es SQLite.", folder))
	if err != nil {
		t.Fatalf("Save old = %v", err)
	}
	res, err := h.agentSupersede(t, supersedeNewContent("start-sup", old.MemoryID, 1,
		"El motor de base de datos es PostgreSQL."))
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	beforeOld := h.get(t, old.MemoryID)
	beforeNew := h.get(t, res.MemoryID)
	before := fullStoreCounts(t, h.dbPath)

	earlier := beforeNew.ValidFrom.Add(-time.Hour)
	_, err = h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "start-move",
		MemoryID:        res.MemoryID,
		ExpectedVersion: beforeNew.Version,
		ValidFrom:       &earlier,
	})
	requireCode(t, err, domain.CodeInvalidInput, "valid_from")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("refused valid_from change wrote to the store: %v -> %v", before, after)
	}
	assertNoIdempotencyKey(t, h.dbPath, "start-move")
	if got := h.get(t, res.MemoryID); !got.ValidFrom.Equal(beforeNew.ValidFrom) || got.Version != beforeNew.Version {
		t.Errorf("replacement start changed: %v -> %v (version %d)", beforeNew.ValidFrom, got.ValidFrom, got.Version)
	}

	// Other fields of the replacement stay editable and do not alter the
	// replaced memory.
	newCue := "cuando se pregunte por la base de datos"
	updated, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "start-cue",
		MemoryID:        res.MemoryID,
		ExpectedVersion: beforeNew.Version,
		RetrievalCue:    &newCue,
	})
	if err != nil {
		t.Fatalf("Update(replacement retrieval_cue) = %v", err)
	}
	if updated.Version != beforeNew.Version+1 || updated.UnchangedVersion {
		t.Errorf("update = version %d unchanged %v, want a new version", updated.Version, updated.UnchangedVersion)
	}
	if got := h.get(t, res.MemoryID); got.RetrievalCue != newCue || !got.ValidFrom.Equal(beforeNew.ValidFrom) {
		t.Errorf("replacement = cue %q valid_from %v, want %q and %v", got.RetrievalCue, got.ValidFrom, newCue, beforeNew.ValidFrom)
	}
	afterOld := h.get(t, old.MemoryID)
	if afterOld.Version != beforeOld.Version || afterOld.Status != beforeOld.Status ||
		!sameOptionalTime(afterOld.ValidUntil, beforeOld.ValidUntil) {
		t.Errorf("replaced memory changed by editing the replacement: %+v -> %+v", beforeOld, afterOld)
	}
}

// E4 coherence item 3: one "in force" predicate. A replaced memory is in force
// while its closed valid_until is after the instant; default search,
// SimilarCandidates, TopicMatches and ExactDuplicate compare against memories
// in force, so during the scheduled window the old memory is returned
// labelled scheduled_replacement and still answers as a duplicate and topic
// match. A superseded row with NULL valid_until stays excluded.
func TestE4ReplacedMemoryInForceDuringScheduledWindow(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	oldReq := completeSave("inforce-old", "El motor de base de datos es SQLite en produccion.", folder)
	oldReq.TopicKey = "base-de-datos/motor"
	old, err := h.agentSave(t, oldReq)
	if err != nil {
		t.Fatalf("Save old = %v", err)
	}
	future := time.Now().UTC().Add(48 * time.Hour)
	supReq := supersedeNewContent("inforce-sup", old.MemoryID, 1, "El motor de base de datos es PostgreSQL en produccion.")
	supReq.ValidFrom = &future
	supReq.TopicKey = "base-de-datos/motor"
	replacement, err := h.trustedSupersede(t, supReq)
	if err != nil {
		t.Fatalf("Supersede scheduled = %v", err)
	}

	// Default search returns the old memory labelled scheduled_replacement.
	found, err := h.search(t, SearchRequest{Query: "motor", ProjectID: old.ProjectID})
	if err != nil {
		t.Fatalf("Search(default) = %v", err)
	}
	entry, ok := searchEntryByID(found, old.MemoryID)
	if !ok || entry.ReplacementLabel != domain.ReplacementScheduled {
		t.Errorf("old entry = %+v ok %v, want scheduled_replacement during the scheduled window", entry, ok)
	}

	// The label appears only on returned entries: the new memory, not returned
	// yet, carries none, and the scheduled old memory has no label outside a
	// brief index result.
	if got := h.get(t, replacement.MemoryID); got.Status != domain.StatusActive {
		t.Errorf("replacement status = %q, want active", got.Status)
	}

	// The old memory in force answers as an exact duplicate of its own content:
	// save of the same content finds it as duplicate_of instead of creating
	// another memory.
	dupReq := completeSave("inforce-dup", "El motor de base de datos es SQLite en produccion.", folder)
	dupReq.TopicKey = "base-de-datos/motor"
	dup, err := h.agentSave(t, dupReq)
	if err != nil {
		t.Fatalf("Save duplicate content = %v", err)
	}
	if dup.DuplicateOf != old.MemoryID {
		t.Errorf("DuplicateOf = %q, want the old memory in force %q", dup.DuplicateOf, old.MemoryID)
	}
	if !dup.MemoryID.IsEmpty() {
		t.Errorf("MemoryID = %q, want none for an exact duplicate", dup.MemoryID)
	}

	// TopicMatches of a new save with the same topic includes the old memory
	// in force.
	topicReq := completeSave("inforce-topic", "Otra nota sobre el tema compartido.", folder)
	topicReq.TopicKey = "base-de-datos/motor"
	topicSaved, err := h.agentSave(t, topicReq)
	if err != nil {
		t.Fatalf("Save topic = %v", err)
	}
	if ids := candidateIDs(topicSaved.TopicMatches); !containsSearchID(ids, old.MemoryID) {
		t.Errorf("TopicMatches = %v, want the old memory in force %q", ids, old.MemoryID)
	}

	// SimilarCandidates of a save with similar text includes the old memory in
	// force during the window.
	similarReq := completeSave("inforce-similar", "El motor de base de datos es SQLite.", folder)
	similar, err := h.agentSave(t, similarReq)
	if err != nil {
		t.Fatalf("Save similar = %v", err)
	}
	if ids := candidateIDs(similar.Candidates); !containsSearchID(ids, old.MemoryID) {
		t.Errorf("Candidates = %v, want the old memory in force %q", ids, old.MemoryID)
	}

	// A superseded row with NULL valid_until stays excluded everywhere.
	h2 := newT5(t)
	orphan, err := h2.agentSave(t, completeSave("orphan", "El motor de base de datos es SQLite.", h2.folder(t, "notes")))
	if err != nil {
		t.Fatalf("Save orphan = %v", err)
	}
	if err := h2.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		record, err := tx.CurrentMemory(ctx, orphan.MemoryID)
		if err != nil {
			return err
		}
		record.Status = domain.StatusSuperseded
		record.ValidUntil = nil
		record.Version++
		record.UpdatedAt = time.Now().UTC()
		return tx.UpdateMemory(ctx, record)
	}); err != nil {
		t.Fatalf("mark orphan superseded: %v", err)
	}
	orphanSearch, err := h2.search(t, SearchRequest{Query: "motor", ProjectID: orphan.ProjectID})
	if err != nil {
		t.Fatalf("Search(orphan) = %v", err)
	}
	if containsSearchID(searchEntryIDs(orphanSearch), orphan.MemoryID) {
		t.Errorf("ids = %v, a superseded row with NULL valid_until must stay excluded", searchEntryIDs(orphanSearch))
	}
	dupOrphan, err := h2.agentSave(t, completeSave("orphan-dup", "El motor de base de datos es SQLite.", h2.folder(t, "notes")))
	if err != nil {
		t.Fatalf("Save duplicate of orphan = %v", err)
	}
	if dupOrphan.DuplicateOf == orphan.MemoryID {
		t.Errorf("DuplicateOf = %q, want none: a superseded row with NULL valid_until is not in force", dupOrphan.DuplicateOf)
	}
}

// E4 coherence item 4: direct supersede closes the replaced memory's open
// unconfirmed_decision case with cause_gone and a recorded reason, visible in
// history; its other open cases stay open, and resolve on the closed case is
// refused. Replaces the observation-only test.
func TestE4SupersedeAbsorbsUnconfirmedDecisionCase(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveDecision(t, "abs-dec", "Decidimos usar SQLite como motor.", folder)
	if saved.PendingCaseID.IsEmpty() {
		t.Fatal("fixture has no unconfirmed_decision case")
	}
	// A second open case of the decision: an agent contradicts it, which must
	// stay open.
	other := h.saveSearch(t, "abs-other", "Decidimos usar PostgreSQL como motor.", folder)
	linked, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "abs-contradicts",
		FromMemoryID:   other.MemoryID,
		ToMemoryID:     saved.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "las dos decisiones se contradicen",
	})
	if err != nil {
		t.Fatalf("Link contradicts = %v", err)
	}

	res, err := h.agentSupersede(t, supersedeNewContent("abs-sup", saved.MemoryID, 1,
		"Decidimos usar MariaDB como motor."))
	if err != nil {
		t.Fatalf("Supersede decision = %v", err)
	}
	if !res.PendingCaseID.IsEmpty() {
		t.Errorf("PendingCaseID = %q, want none for a non-decision replacement", res.PendingCaseID)
	}

	// The old unconfirmed_decision case is closed with cause_gone, a recorded
	// reason and the mnemora resolver; the contradiction case stays open.
	hist := h.history(t, saved.MemoryID)
	closedFound := false
	contradictionOpen := false
	for _, c := range hist.Cases {
		switch c.CaseID {
		case saved.PendingCaseID:
			closedFound = true
			if c.Status != domain.CaseStatusClosed || c.Resolution != domain.CaseResolutionCauseGone {
				t.Errorf("unconfirmed_decision case = %+v, want closed with cause_gone", c)
			}
			if c.ResolutionReason == "" {
				t.Error("unconfirmed_decision case has no resolution_reason, want it recorded")
			}
			if c.ResolvedBy.Kind != domain.ActorMnemora {
				t.Errorf("resolved by = %q, want mnemora", c.ResolvedBy.Kind)
			}
			if c.ResolvedAt == nil {
				t.Error("ResolvedAt is nil, want the closure date recorded")
			}
		case linked.CaseID:
			contradictionOpen = c.Status == domain.CaseStatusOpen
		}
	}
	if !closedFound {
		t.Errorf("history cases = %+v, want the closed unconfirmed_decision case %q", hist.Cases, saved.PendingCaseID)
	}
	if !contradictionOpen {
		t.Errorf("history cases = %+v, want the contradiction case %q still open", hist.Cases, linked.CaseID)
	}

	// The memory keeps its stored state: superseded, version untouched.
	got := h.get(t, saved.MemoryID)
	if got.Status != domain.StatusSuperseded || got.Version != 1 {
		t.Errorf("superseded decision = status %q version %d, want superseded v1", got.Status, got.Version)
	}
	if got.DecisionConfirmation != domain.DecisionPending {
		t.Errorf("DecisionConfirmation = %q, want pending kept: the case was closed, not approved", got.DecisionConfirmation)
	}

	// resolve on the closed case is refused and changes nothing.
	before := fullStoreCounts(t, h.dbPath)
	_, err = h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "abs-resolve",
		CaseID:           saved.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba",
		ExpectedVersion:  1,
	})
	requireCode(t, err, domain.CodeInvalidInput, "")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("refused resolve changed the store: %v -> %v", before, after)
	}
}

// E4 coherence item 5a: project isolation holds under as_of. The test asserts
// the other project does not see the replaced memory, and that its own memory
// with the same text is all it sees.
func TestE4SearchAsOfProjectIsolation(t *testing.T) {
	h := newT5(t)
	own := h.folder(t, "one")
	other := h.folder(t, "two")
	old, err := h.agentSave(t, completeSave("iso-old", "El motor de base de datos es SQLite.", own))
	if err != nil {
		t.Fatalf("Save old = %v", err)
	}
	foreignSaved := h.saveSearch(t, "iso-foreign", "El motor de base de datos es SQLite en otro proyecto.", other)
	if old.ProjectID == foreignSaved.ProjectID {
		t.Fatal("two folders must resolve to two project ids")
	}
	newFrom := time.Now().UTC().Add(48 * time.Hour)
	supReq := supersedeNewContent("iso-sup", old.MemoryID, 1, "El motor de base de datos es PostgreSQL.")
	supReq.ValidFrom = &newFrom
	if _, err := h.trustedSupersede(t, supReq); err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	beforeStart := newFrom.Add(-time.Hour)
	found, err := h.search(t, SearchRequest{
		Query: "motor", ProjectID: foreignSaved.ProjectID, ScopeFilter: port.ScopeFilterProject, AsOf: &beforeStart,
	})
	if err != nil {
		t.Fatalf("Search(foreign, as_of) = %v", err)
	}
	ids := searchEntryIDs(found)
	if containsSearchID(ids, old.MemoryID) {
		t.Errorf("ids = %v, another project's replaced memory was revealed under as_of", ids)
	}
	if len(ids) != 1 || ids[0] != foreignSaved.MemoryID {
		t.Errorf("ids = %v, want only the other project's own memory %q", ids, foreignSaved.MemoryID)
	}
	// The own project sees its replaced memory labelled superseded at the same
	// instant.
	ownFound, err := h.search(t, SearchRequest{Query: "motor", ProjectID: old.ProjectID, AsOf: &beforeStart})
	if err != nil {
		t.Fatalf("Search(own, as_of) = %v", err)
	}
	if entry, ok := searchEntryByID(ownFound, old.MemoryID); !ok || entry.ReplacementLabel != domain.ReplacementSuperseded {
		t.Errorf("own entry = %+v ok %v, want the replaced memory labelled superseded", entry, ok)
	}
}

// E4 coherence item 5b: an old memory with its own valid_until V before the
// future start F of its replacement ends at V, never extended to F, and is
// returned labelled scheduled_replacement until V, then disappears while the
// replacement is still not started.
func TestE4ScheduledReplacementDoesNotExtendOldValidUntil(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	now := time.Now().UTC()
	from := now.Add(-2 * time.Hour)
	until := now.Add(24 * time.Hour)
	oldReq := completeSave("bounded-old", "El motor de base de datos es SQLite.", folder)
	oldReq.ValidFrom = &from
	oldReq.ValidUntil = &until
	old, err := h.agentSave(t, oldReq)
	if err != nil {
		t.Fatalf("Save old = %v", err)
	}
	future := now.Add(72 * time.Hour)
	supReq := supersedeNewContent("bounded-sup", old.MemoryID, 1, "El motor de base de datos es PostgreSQL.")
	supReq.ValidFrom = &future
	res, err := h.trustedSupersede(t, supReq)
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	gotOld := h.get(t, old.MemoryID)
	if gotOld.ValidUntil == nil || !gotOld.ValidUntil.Equal(until) {
		t.Fatalf("old ValidUntil = %v, want its own %v kept, never extended to %v", gotOld.ValidUntil, until, future)
	}
	if res.ValidUntil == nil || !res.ValidUntil.Equal(until) {
		t.Errorf("result ValidUntil = %v, want %v", res.ValidUntil, until)
	}

	// Default search before V returns the old memory labelled
	// scheduled_replacement.
	found, err := h.search(t, SearchRequest{Query: "motor", ProjectID: old.ProjectID})
	if err != nil {
		t.Fatalf("Search(default) = %v", err)
	}
	if entry, ok := searchEntryByID(found, old.MemoryID); !ok || entry.ReplacementLabel != domain.ReplacementScheduled {
		t.Errorf("entry = %+v ok %v, want scheduled_replacement before V", entry, ok)
	}

	// Default search between V and F returns neither memory: the old one
	// expired at V and the replacement has not started.
	betweenDeps := h.deps
	betweenDeps.Clock = &fixedSearchClock{now: until.Add(time.Hour)}
	betweenEntry := NewAgentEntry(betweenDeps)
	between, err := betweenEntry.Search(context.Background(), SearchRequest{
		Actor: agentActor(), Query: "motor", ProjectID: old.ProjectID,
	})
	if err != nil {
		t.Fatalf("Search(default, between V and F) = %v", err)
	}
	if ids := searchEntryIDs(between); len(ids) != 0 {
		t.Errorf("ids between V and F = %v, want none", ids)
	}

	// Default search at F returns the new memory only.
	atFDeps := h.deps
	atFDeps.Clock = &fixedSearchClock{now: future}
	atFEntry := NewAgentEntry(atFDeps)
	atF, err := atFEntry.Search(context.Background(), SearchRequest{
		Actor: agentActor(), Query: "motor", ProjectID: old.ProjectID,
	})
	if err != nil {
		t.Fatalf("Search(default, at F) = %v", err)
	}
	if ids := searchEntryIDs(atF); len(ids) != 1 || ids[0] != res.MemoryID {
		t.Errorf("ids at F = %v, want only the new memory %q", ids, res.MemoryID)
	}

	// as_of at V returns neither; as_of before V returns the old one labelled
	// superseded.
	atV, err := h.search(t, SearchRequest{Query: "motor", ProjectID: old.ProjectID, AsOf: &until})
	if err != nil {
		t.Fatalf("Search(as_of V) = %v", err)
	}
	if ids := searchEntryIDs(atV); len(ids) != 0 {
		t.Errorf("ids at V = %v, want none", ids)
	}
	beforeV := until.Add(-time.Hour)
	asOfBefore, err := h.search(t, SearchRequest{Query: "motor", ProjectID: old.ProjectID, AsOf: &beforeV})
	if err != nil {
		t.Fatalf("Search(as_of before V) = %v", err)
	}
	if entry, ok := searchEntryByID(asOfBefore, old.MemoryID); !ok || entry.ReplacementLabel != domain.ReplacementSuperseded {
		t.Errorf("entry = %+v ok %v, want superseded before V", entry, ok)
	}
}

// E4 coherence item 5c: a query with a rare term and a common term under a
// small limit returns the rare match, because filters and limit never hide a
// relevant row behind common matches.
func TestE4SearchRareTermWithCommonTermUnderSmallLimit(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	rare := h.saveSearch(t, "rare-match", "El motor de base de datos usa SQLite con zetaunica.", folder)
	for i := 0; i < 5; i++ {
		// Each common memory repeats the common term many times, so bm25 alone
		// could rank one of them above the rare match.
		h.saveSearch(t, "common-"+string(rune('a'+i)),
			"El motor de base de datos usa SQLite en produccion. El motor usa SQLite. Motor SQLite en produccion.", folder)
	}
	found, err := h.search(t, SearchRequest{
		Query: "motor zetaunica", ProjectID: rare.ProjectID, Limit: 1,
	})
	if err != nil {
		t.Fatalf("Search(rare+common, limit 1) = %v", err)
	}
	ids := searchEntryIDs(found)
	if len(ids) != 1 || ids[0] != rare.MemoryID {
		t.Errorf("ids = %v, want the rare match %q under limit 1", ids, rare.MemoryID)
	}
}
