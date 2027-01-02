package app

import (
	"context"
	"reflect"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// saveWithValidity saves a complete content memory through the agent entry
// with an explicit validity window.
func (h *t5) saveWithValidity(t *testing.T, key, content, folder string, from, until *time.Time) SaveResult {
	t.Helper()
	req := completeSave(key, content, folder)
	req.ValidFrom = from
	req.ValidUntil = until
	res, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save(%s) = %v", key, err)
	}
	return res
}

// scheduledReplacement supersedes memoryID with new content starting at
// validFrom, through the agent entry (an existing replacement's valid_from is
// its version's).
func (h *t5) scheduledReplacement(t *testing.T, key string, memoryID domain.ID, version int, content string, validFrom time.Time) SupersedeResult {
	t.Helper()
	req := supersedeNewContent(key, memoryID, version, content)
	req.ValidFrom = &validFrom
	res, err := h.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("Supersede(%s) = %v", key, err)
	}
	return res
}

// openSuccessionCases lists the open succession cases of one memory.
func (h *t5) openSuccessionCases(t *testing.T, memoryID domain.ID) []PendingCase {
	t.Helper()
	res, err := h.trustedPending(t, PendingRequest{ProjectID: domain.ID("")})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	var out []PendingCase
	for _, c := range res.Cases {
		if c.Kind == domain.CaseKindSuccession && c.MemoryID == memoryID {
			out = append(out, c)
		}
	}
	return out
}

// previewEffects maps each effect's memory to its effect name.
func previewEffects(res DeletePreviewResult) map[domain.ID]string {
	out := make(map[domain.ID]string, len(res.Effects))
	for _, e := range res.Effects {
		out[e.MemoryID] = e.Effect
	}
	return out
}

// T160 (§14): deleting a scheduled replacement restores the previous memory:
// active again with its own original valid_until from the immutable version,
// same version number, found by search with no scheduled_replacement label, no
// succession case, and the deletion mark names the replaced memory.
func TestT160DeleteScheduledReplacementRestoresPrevious(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	now := time.Now().UTC()
	originalUntil := now.Add(10 * 24 * time.Hour)
	a := h.saveWithValidity(t, "t160-a", "El motor de base de datos es SQLite.", folder, nil, &originalUntil)

	startB := time.Now().UTC().Add(3 * 24 * time.Hour)
	b := h.scheduledReplacement(t, "t160-b", a.MemoryID, 1, "El motor de base de datos es PostgreSQL.", startB)

	// A is superseded with its valid_until closed at B's start.
	superseded := h.get(t, a.MemoryID)
	if superseded.Status != domain.StatusSuperseded {
		t.Fatalf("A status after supersede = %q, want superseded", superseded.Status)
	}
	if superseded.ValidUntil == nil || !superseded.ValidUntil.Equal(startB) {
		t.Fatalf("A ValidUntil = %v, want B start %v", superseded.ValidUntil, startB)
	}
	versionBefore := superseded.Version

	p := h.previewFor(t, b.MemoryID)
	if effects := previewEffects(p); effects[a.MemoryID] != "annulled" {
		t.Fatalf("preview Effects = %+v, want %q annulled", p.Effects, a.MemoryID)
	}
	if _, err := h.deleteFromPreview(t, p, "t160-delete", domain.ReasonOther); err != nil {
		t.Fatalf("Delete(B) = %v", err)
	}

	// A is active again with its original valid_until and the same version.
	gotA := h.get(t, a.MemoryID)
	if gotA.Status != domain.StatusActive {
		t.Errorf("A status = %q, want active", gotA.Status)
	}
	if gotA.ValidUntil == nil || !gotA.ValidUntil.Equal(originalUntil) {
		t.Errorf("A ValidUntil = %v, want its original %v", gotA.ValidUntil, originalUntil)
	}
	if gotA.Version != versionBefore {
		t.Errorf("A version = %d, want unchanged %d", gotA.Version, versionBefore)
	}

	// Found by default search with no scheduled_replacement label.
	found, err := h.search(t, SearchRequest{Query: "motor", ProjectID: a.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	entry, ok := searchEntryByID(found, a.MemoryID)
	if !ok {
		t.Fatalf("search ids = %v, want A %q back", searchEntryIDs(found), a.MemoryID)
	}
	if entry.ReplacementLabel != domain.ReplacementNone {
		t.Errorf("A ReplacementLabel = %q, want none", entry.ReplacementLabel)
	}
	if entry.Status != domain.StatusActive {
		t.Errorf("A search status = %q, want active", entry.Status)
	}

	// No succession case was opened.
	if cases := h.openSuccessionCases(t, a.MemoryID); len(cases) != 0 {
		t.Errorf("open succession cases = %+v, want none for an annulled scheduled replacement", cases)
	}

	// B's deletion mark names A as the replaced memory.
	mark, err := h.findDeletionMark(t, b.MemoryID)
	if err != nil {
		t.Fatalf("FindDeletionMark(B) = %v", err)
	}
	if len(mark.ReplacedMemoryIDs) != 1 || mark.ReplacedMemoryIDs[0] != a.MemoryID {
		t.Errorf("mark ReplacedMemoryIDs = %v, want [%q]", mark.ReplacedMemoryIDs, a.MemoryID)
	}
	if len(mark.ReplacingMemoryIDs) != 0 {
		t.Errorf("mark ReplacingMemoryIDs = %v, want empty", mark.ReplacingMemoryIDs)
	}
}

// The effect of a deletion is computed in the shared read state, so preview and
// delete agree; an annulled scheduled replacement reports the effect in the
// delete result too, and the effect is part of the state mark: a preview taken
// before the replacement started (annulled) and one after it started
// (succession) give different marks for the same memory.
func TestDeleteResultReportsEffects(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "effect-a", "El motor de base de datos es SQLite.", folder)
	startB := time.Now().UTC().Add(72 * time.Hour)
	b := h.scheduledReplacement(t, "effect-b", a.MemoryID, 1, "El motor de base de datos es PostgreSQL.", startB)

	p := h.previewFor(t, b.MemoryID)
	lateDeps := h.deps
	lateDeps.Clock = &fixedSearchClock{now: startB.Add(time.Hour)}
	late, err := NewTrustedClientEntry(lateDeps).DeletePreview(context.Background(), DeletePreviewRequest{
		Actor: personActor(), MemoryID: b.MemoryID,
	})
	if err != nil {
		t.Fatalf("DeletePreview(late) = %v", err)
	}
	if p.StateMark == late.StateMark {
		t.Errorf("state mark did not change with the effect: both %q", p.StateMark)
	}
	if effects := previewEffects(late); effects[a.MemoryID] != "succession" {
		t.Errorf("late preview Effects = %+v, want succession on %q", late.Effects, a.MemoryID)
	}

	res, err := h.deleteFromPreview(t, p, "effect-delete", domain.ReasonOther)
	if err != nil {
		t.Fatalf("Delete(B) = %v", err)
	}
	if len(res.Effects) != 1 || res.Effects[0].MemoryID != a.MemoryID || res.Effects[0].Effect != "annulled" {
		t.Errorf("Delete Effects = %+v, want one annulled effect on %q", res.Effects, a.MemoryID)
	}
}

// T40 (§14): deleting a replacement that was in force opens one succession
// case on the previous memory, which stays superseded, and both preview and
// delete report the effect.
func TestT40DeleteInForceReplacementOpensSuccession(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "t40-a", "El motor de base de datos es SQLite.", folder)
	b, err := h.agentSupersede(t, supersedeNewContent("t40-b", a.MemoryID, 1, "El motor de base de datos es PostgreSQL."))
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	// A is superseded and B is in force: the deletion of B opens succession.
	if got := h.get(t, a.MemoryID); got.Status != domain.StatusSuperseded {
		t.Fatalf("A status = %q, want superseded", got.Status)
	}

	p := h.previewFor(t, b.MemoryID)
	if effects := previewEffects(p); effects[a.MemoryID] != "succession" {
		t.Fatalf("preview Effects = %+v, want %q succession", p.Effects, a.MemoryID)
	}
	res, err := h.deleteFromPreview(t, p, "t40-delete", domain.ReasonOther)
	if err != nil {
		t.Fatalf("Delete(B) = %v", err)
	}
	if len(res.Effects) != 1 || res.Effects[0].MemoryID != a.MemoryID || res.Effects[0].Effect != "succession" {
		t.Errorf("Delete Effects = %+v, want one succession effect on %q", res.Effects, a.MemoryID)
	}

	cases := h.openSuccessionCases(t, a.MemoryID)
	if len(cases) != 1 {
		t.Fatalf("open succession cases = %+v, want exactly one", cases)
	}
	if cases[0].CauseCode != domain.CaseCauseDeletionSuccession {
		t.Errorf("succession case = %+v, want cause deletion_succession", cases[0])
	}
	if got := h.get(t, a.MemoryID); got.Status != domain.StatusSuperseded {
		t.Errorf("A status = %q, want still superseded until the person resolves", got.Status)
	}
	mark, err := h.findDeletionMark(t, b.MemoryID)
	if err != nil {
		t.Fatalf("FindDeletionMark(B) = %v", err)
	}
	if len(mark.ReplacedMemoryIDs) != 1 || mark.ReplacedMemoryIDs[0] != a.MemoryID {
		t.Errorf("mark ReplacedMemoryIDs = %v, want [%q]", mark.ReplacedMemoryIDs, a.MemoryID)
	}
}

// T174 (§14): chain A←B←C. Deleting B opens nothing; deleting C opens
// succession on the nearest surviving previous memory A.
func TestT174ChainDeleteMiddleOpensNothingThenDeleteTopOffersA(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "t174-a", "El motor de base de datos es SQLite.", folder)
	b, err := h.agentSupersede(t, supersedeNewContent("t174-b", a.MemoryID, 1, "El motor de base de datos es PostgreSQL."))
	if err != nil {
		t.Fatalf("Supersede B = %v", err)
	}
	c, err := h.agentSupersede(t, supersedeNewContent("t174-c", b.MemoryID, 1, "El motor de base de datos es MySQL."))
	if err != nil {
		t.Fatalf("Supersede C = %v", err)
	}

	// Deleting B (already replaced by C) opens nothing.
	pb := h.previewFor(t, b.MemoryID)
	if len(pb.Effects) != 0 {
		t.Errorf("preview Effects of B = %+v, want none", pb.Effects)
	}
	if _, err := h.deleteFromPreview(t, pb, "t174-delete-b", domain.ReasonOther); err != nil {
		t.Fatalf("Delete(B) = %v", err)
	}
	if cases := h.openSuccessionCases(t, a.MemoryID); len(cases) != 0 {
		t.Errorf("succession cases after deleting B = %+v, want none", cases)
	}

	// Deleting C offers the nearest surviving previous memory A.
	pc := h.previewFor(t, c.MemoryID)
	if effects := previewEffects(pc); effects[a.MemoryID] != "succession" {
		t.Fatalf("preview Effects of C = %+v, want %q succession", pc.Effects, a.MemoryID)
	}
	if _, err := h.deleteFromPreview(t, pc, "t174-delete-c", domain.ReasonOther); err != nil {
		t.Fatalf("Delete(C) = %v", err)
	}
	cases := h.openSuccessionCases(t, a.MemoryID)
	if len(cases) != 1 {
		t.Fatalf("succession cases after deleting C = %+v, want one on A %q", cases, a.MemoryID)
	}
}

// T174b: a chain with two deleted memories in the middle still reaches the
// nearest surviving previous memory, and one effect per deleted predecessor.
func TestT174ChainTwoDeletedInTheMiddle(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "chain-a", "El motor de base de datos es SQLite.", folder)
	b, err := h.agentSupersede(t, supersedeNewContent("chain-b", a.MemoryID, 1, "El motor de base de datos es PostgreSQL."))
	if err != nil {
		t.Fatalf("Supersede B = %v", err)
	}
	c, err := h.agentSupersede(t, supersedeNewContent("chain-c", b.MemoryID, 1, "El motor de base de datos es MySQL."))
	if err != nil {
		t.Fatalf("Supersede C = %v", err)
	}
	d, err := h.agentSupersede(t, supersedeNewContent("chain-d", c.MemoryID, 1, "El motor de base de datos es MariaDB."))
	if err != nil {
		t.Fatalf("Supersede D = %v", err)
	}

	// Delete B and C first: neither opens anything.
	for _, id := range []domain.ID{b.MemoryID, c.MemoryID} {
		p := h.previewFor(t, id)
		if _, err := h.deleteFromPreview(t, p, "chain-delete-"+string(id), domain.ReasonOther); err != nil {
			t.Fatalf("Delete(%q) = %v", id, err)
		}
	}
	if cases := h.openSuccessionCases(t, a.MemoryID); len(cases) != 0 {
		t.Errorf("succession cases after deleting B and C = %+v, want none", cases)
	}

	// Delete D: succession reaches A through the deletion marks of C and B.
	pd := h.previewFor(t, d.MemoryID)
	if effects := previewEffects(pd); effects[a.MemoryID] != "succession" {
		t.Fatalf("preview Effects of D = %+v, want %q succession", pd.Effects, a.MemoryID)
	}
	if _, err := h.deleteFromPreview(t, pd, "chain-delete-d", domain.ReasonOther); err != nil {
		t.Fatalf("Delete(D) = %v", err)
	}
	cases := h.openSuccessionCases(t, a.MemoryID)
	if len(cases) != 1 {
		t.Fatalf("succession cases after deleting D = %+v, want one on A %q", cases, a.MemoryID)
	}
}

// A scheduled memory that was itself already replaced by a newer living
// memory has no effect on delete, whatever its dates: its own predecessor A
// must not be revived or offered back while C replaces B.
func TestDeleteAlreadyReplacedScheduledHasNoEffect(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "rsched-a", "El motor de base de datos es SQLite.", folder)
	startB := time.Now().UTC().Add(72 * time.Hour)
	b := h.scheduledReplacement(t, "rsched-b", a.MemoryID, 1, "El motor de base de datos es PostgreSQL.", startB)
	aBefore := h.get(t, a.MemoryID)
	if aBefore.Status != domain.StatusSuperseded || aBefore.ValidUntil == nil || !aBefore.ValidUntil.Equal(startB) {
		t.Fatalf("A before = %+v, want superseded with valid_until %v", aBefore, startB)
	}

	// C is a newer living memory replacing B; supersede refuses a not-started
	// memory, so seed C's relation and B's superseded status through the store.
	c := h.saveSearch(t, "rsched-c", "El motor de base de datos es MySQL.", folder)
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.InsertRelation(ctx, port.RelationRecord{
			ID: h.deps.IDs.NewID(), Version: 1, Actor: agentActor(), CreatedAt: time.Now().UTC(),
			RelationType: domain.RelationTypeSupersedes,
			FromMemoryID: c.MemoryID, ToMemoryID: b.MemoryID,
		}); err != nil {
			return err
		}
		record, err := tx.CurrentMemory(ctx, b.MemoryID)
		if err != nil {
			return err
		}
		record.Status = domain.StatusSuperseded
		record.Version++
		record.UpdatedAt = time.Now().UTC()
		return tx.UpdateMemory(ctx, record)
	}); err != nil {
		t.Fatalf("seed C supersedes B: %v", err)
	}
	cBefore := h.get(t, c.MemoryID)

	p := h.previewFor(t, b.MemoryID)
	if len(p.Effects) != 0 {
		t.Errorf("preview Effects of B = %+v, want none", p.Effects)
	}
	res, err := h.deleteFromPreview(t, p, "rsched-delete-b", domain.ReasonOther)
	if err != nil {
		t.Fatalf("Delete(B) = %v", err)
	}
	if len(res.Effects) != 0 {
		t.Errorf("Delete Effects of B = %+v, want none", res.Effects)
	}
	if cases := h.openSuccessionCases(t, a.MemoryID); len(cases) != 0 {
		t.Errorf("succession cases for A = %+v, want none", cases)
	}
	gotA := h.get(t, a.MemoryID)
	if gotA.Status != domain.StatusSuperseded {
		t.Errorf("A status = %q, want still superseded", gotA.Status)
	}
	if gotA.ValidUntil == nil || !gotA.ValidUntil.Equal(startB) {
		t.Errorf("A ValidUntil = %v, want unchanged %v", gotA.ValidUntil, startB)
	}
	if gotA.Version != aBefore.Version {
		t.Errorf("A version = %d, want unchanged %d", gotA.Version, aBefore.Version)
	}
	if gotC := h.get(t, c.MemoryID); !reflect.DeepEqual(stateOf(gotC), stateOf(cBefore)) || gotC.Version != cBefore.Version || gotC.Content != cBefore.Content {
		t.Errorf("C changed by deleting B:\n before %+v\n after  %+v", cBefore, gotC)
	}
}

// T175 (§14): deleting an already replaced memory or an expired one opens no
// succession and reports no effect.
func TestT175DeletingAlreadyReplacedOrExpiredOpensNothing(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	now := time.Now().UTC()
	expiredFrom := now.Add(-48 * time.Hour)
	expiredUntil := now.Add(-time.Hour)
	expired := h.saveWithValidity(t, "t175-expired", "El motor de base de datos es SQLite.", folder, &expiredFrom, &expiredUntil)
	ep := h.previewFor(t, expired.MemoryID)
	if len(ep.Effects) != 0 {
		t.Errorf("preview Effects of expired = %+v, want none", ep.Effects)
	}
	if _, err := h.deleteFromPreview(t, ep, "t175-delete-expired", domain.ReasonOther); err != nil {
		t.Fatalf("Delete(expired) = %v", err)
	}

	a := h.saveSearch(t, "t175-a", "El motor de base de datos es PostgreSQL.", folder)
	b, err := h.agentSupersede(t, supersedeNewContent("t175-b", a.MemoryID, 1, "El motor de base de datos es MySQL."))
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	// Delete B so A has no living replacement, then delete A: A is superseded
	// and no longer replaced, so deleting it opens no succession either.
	pb := h.previewFor(t, b.MemoryID)
	if _, err := h.deleteFromPreview(t, pb, "t175-delete-b", domain.ReasonOther); err != nil {
		t.Fatalf("Delete(B) = %v", err)
	}
	pa := h.previewFor(t, a.MemoryID)
	if len(pa.Effects) != 0 {
		t.Errorf("preview Effects of A = %+v, want none", pa.Effects)
	}
	if _, err := h.deleteFromPreview(t, pa, "t175-delete-a", domain.ReasonOther); err != nil {
		t.Fatalf("Delete(A) = %v", err)
	}
	if cases := h.openSuccessionCases(t, a.MemoryID); len(cases) != 0 {
		t.Errorf("succession cases = %+v, want none", cases)
	}
}

// A replacement of two memories gives one annulled effect for each predecessor.
func TestDeleteReplacementOfTwoMemoriesGivesOneEffectEach(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a1 := h.saveSearch(t, "two-a1", "El motor de base de datos es SQLite.", folder)
	a2 := h.saveSearch(t, "two-a2", "El motor de base de datos es PostgreSQL.", folder)

	// B is a new memory that replaces A1 directly, then replaces A2 through an
	// existing replacement_id (an existing replacement is in force and can be
	// the replacement of a second memory).
	b, err := h.agentSupersede(t, supersedeNewContent("two-b", a1.MemoryID, 1, "El motor de base de datos es MySQL."))
	if err != nil {
		t.Fatalf("Supersede A1 = %v", err)
	}
	if _, err := h.trustedSupersede(t, SupersedeRequest{
		IdempotencyKey:  "two-replace-a2",
		MemoryID:        a2.MemoryID,
		ExpectedVersion: 1,
		ReplacementID:   b.MemoryID,
	}); err != nil {
		t.Fatalf("Supersede A2 with existing B = %v", err)
	}

	p := h.previewFor(t, b.MemoryID)
	effects := previewEffects(p)
	if len(p.Effects) != 2 {
		t.Fatalf("preview Effects = %+v, want one per predecessor", p.Effects)
	}
	if effects[a1.MemoryID] != "succession" || effects[a2.MemoryID] != "succession" {
		t.Errorf("preview Effects = %+v, want succession for %q and %q", p.Effects, a1.MemoryID, a2.MemoryID)
	}
	res, err := h.deleteFromPreview(t, p, "two-delete-b", domain.ReasonOther)
	if err != nil {
		t.Fatalf("Delete(B) = %v", err)
	}
	if len(res.Effects) != 2 {
		t.Errorf("Delete Effects = %+v, want two", res.Effects)
	}
	for _, prev := range []domain.ID{a1.MemoryID, a2.MemoryID} {
		if cases := h.openSuccessionCases(t, prev); len(cases) != 1 {
			t.Errorf("succession cases for %q = %+v, want one", prev, cases)
		}
	}
}

// Annulment of an unconfirmed decision reopens its unconfirmed_decision case,
// and the person can confirm it afterwards.
func TestDeleteScheduledReplacementReopensUnconfirmedDecisionCase(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveDecision(t, "annul-decision", "Decidimos usar SQLite como motor.", folder)
	if a.PendingCaseID.IsEmpty() {
		t.Fatal("fixture has no unconfirmed_decision case")
	}

	// The scheduled replacement is confirmed by the person (its own decision)
	// so it can replace A; A stays superseded and unconfirmed.
	startB := time.Now().UTC().Add(72 * time.Hour)
	req := supersedeNewContent("annul-b", a.MemoryID, 1, "Decidimos usar PostgreSQL como motor.")
	req.MemoryType = domain.MemoryTypeDecision
	req.ValidFrom = &startB
	b, err := h.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}

	p := h.previewFor(t, b.MemoryID)
	res, err := h.deleteFromPreview(t, p, "annul-delete", domain.ReasonOther)
	if err != nil {
		t.Fatalf("Delete(B) = %v", err)
	}
	if len(res.Effects) != 1 || res.Effects[0].Effect != "annulled" {
		t.Fatalf("Delete Effects = %+v, want annulled on A", res.Effects)
	}

	gotA := h.get(t, a.MemoryID)
	if gotA.Status != domain.StatusActive {
		t.Errorf("A status = %q, want active", gotA.Status)
	}
	if gotA.DecisionConfirmation != domain.DecisionPending {
		t.Errorf("A DecisionConfirmation = %q, want pending", gotA.DecisionConfirmation)
	}

	// The unconfirmed_decision case of A is open again, and the person can
	// confirm it.
	var reopened domain.ID
	for _, c := range gotA.OpenCases {
		if c.CauseCode == domain.CaseCauseUnconfirmedDecision {
			reopened = c.CaseID
		}
	}
	if reopened.IsEmpty() {
		t.Fatalf("A OpenCases = %+v, want a reopened unconfirmed_decision case", gotA.OpenCases)
	}
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "annul-confirm",
		CaseID:           reopened,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona confirma la decision",
		ExpectedVersion:  gotA.Version,
	}); err != nil {
		t.Fatalf("Resolve(reopened case) = %v", err)
	}
	if confirmed := h.get(t, a.MemoryID); confirmed.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("A DecisionConfirmation after confirmation = %q, want confirmed", confirmed.DecisionConfirmation)
	}
}

// Deleting a memory that has an open succession case closes that case with
// memory_deleted.
func TestDeleteMemoryWithOpenSuccessionCaseClosesIt(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "succ-a", "El motor de base de datos es SQLite.", folder)
	b, err := h.agentSupersede(t, supersedeNewContent("succ-b", a.MemoryID, 1, "El motor de base de datos es PostgreSQL."))
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	pb := h.previewFor(t, b.MemoryID)
	if _, err := h.deleteFromPreview(t, pb, "succ-delete-b", domain.ReasonOther); err != nil {
		t.Fatalf("Delete(B) = %v", err)
	}
	cases := h.openSuccessionCases(t, a.MemoryID)
	if len(cases) != 1 {
		t.Fatalf("open succession cases = %+v, want one", cases)
	}
	successionID := cases[0].CaseID

	pa := h.previewFor(t, a.MemoryID)
	res, err := h.deleteFromPreview(t, pa, "succ-delete-a", domain.ReasonOther)
	if err != nil {
		t.Fatalf("Delete(A) = %v", err)
	}
	if !containsID(res.ClosedCaseIDs, successionID) {
		t.Errorf("ClosedCaseIDs = %v, want the succession case %q", res.ClosedCaseIDs, successionID)
	}
	row := readCaseRow(t, h, successionID)
	if row.Status != "closed" || row.Resolution != "memory_deleted" {
		t.Errorf("succession case after deleting A = %+v, want closed/memory_deleted", row)
	}
}

// A preview taken before the scheduled replacement started and a delete after
// it started conflict on state_mark: time passing changes the effect.
func TestDeletePreviewBeforeStartAndDeleteAfterStartConflictsOnStateMark(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "pass-a", "El motor de base de datos es SQLite.", folder)
	startB := time.Now().UTC().Add(72 * time.Hour)
	b := h.scheduledReplacement(t, "pass-b", a.MemoryID, 1, "El motor de base de datos es PostgreSQL.", startB)

	p := h.previewFor(t, b.MemoryID)
	if effects := previewEffects(p); effects[a.MemoryID] != "annulled" {
		t.Fatalf("preview before start Effects = %+v, want annulled", p.Effects)
	}

	// The delete runs after B's start, when the effect is succession: the mark
	// from the preview no longer matches.
	laterDeps := h.deps
	laterDeps.Clock = &fixedSearchClock{now: startB.Add(time.Hour)}
	later := NewTrustedClientEntry(laterDeps)
	_, err := later.Delete(context.Background(), DeleteRequest{
		Actor:           personActor(),
		MemoryID:        b.MemoryID,
		ExpectedVersion: p.CurrentVersion,
		StateMark:       p.StateMark,
		ReasonCode:      domain.ReasonOther,
		IdempotencyKey:  "pass-delete",
	})
	requireCode(t, err, domain.CodeVersionConflict, "state_mark")
	if got := h.get(t, b.MemoryID); got.Status != domain.StatusActive {
		t.Errorf("conflicting delete changed B: %+v", got)
	}
}

// Global memories: a scheduled global replacement deleted restores the global
// previous memory, and a global replacement in force opens succession on it.
func TestDeleteReplacementGlobalMemories(t *testing.T) {
	h := newT5(t)
	a := h.saveGlobalConfirmedDecision(t, "global-a", "Decidimos usar SQLite en todos los proyectos.")
	startB := time.Now().UTC().Add(72 * time.Hour)
	req := supersedeNewContent("global-b", a.MemoryID, 1, "Decidimos usar PostgreSQL en todos los proyectos.")
	req.MemoryType = domain.MemoryTypeDecision
	req.ValidFrom = &startB
	b, err := h.trustedSupersede(t, req)
	if err != nil {
		t.Fatalf("trusted Supersede global = %v", err)
	}
	p := h.previewFor(t, b.MemoryID)
	if effects := previewEffects(p); effects[a.MemoryID] != "annulled" {
		t.Fatalf("preview Effects = %+v, want annulled", p.Effects)
	}
	if _, err := h.deleteFromPreview(t, p, "global-delete-b", domain.ReasonOther); err != nil {
		t.Fatalf("Delete(global B) = %v", err)
	}
	gotA := h.get(t, a.MemoryID)
	if gotA.Status != domain.StatusActive {
		t.Errorf("global A status = %q, want active", gotA.Status)
	}
	if gotA.ValidUntil != nil {
		t.Errorf("global A ValidUntil = %v, want its original nil", gotA.ValidUntil)
	}
	mark, err := h.findDeletionMark(t, b.MemoryID)
	if err != nil {
		t.Fatalf("FindDeletionMark = %v", err)
	}
	if len(mark.ReplacedMemoryIDs) != 1 || mark.ReplacedMemoryIDs[0] != a.MemoryID || mark.Scope != domain.ScopeGlobal {
		t.Errorf("mark = %+v, want global mark naming %q", mark, a.MemoryID)
	}
}

// Deleting the REPLACED memory (A, superseded by a living B) leaves B
// unchanged and in force, opens nothing, and its deletion mark names B in
// ReplacingMemoryIDs and nothing in ReplacedMemoryIDs. The preview links both
// directions: A lists B as "replacement", B lists A as "replaced".
func TestDeleteReplacedMemoryLeavesReplacementInForce(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "replaced-a", "El motor de base de datos es SQLite.", folder)
	b, err := h.agentSupersede(t, supersedeNewContent("replaced-b", a.MemoryID, 1, "El motor de base de datos es PostgreSQL."))
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	bBefore := h.get(t, b.MemoryID)

	// Previewing A lists B as "replacement"; previewing B lists A as "replaced".
	pa := h.previewFor(t, a.MemoryID)
	entry, ok := previewLinked(pa, b.MemoryID, DeleteLinkReplacement)
	if !ok || entry.Content != bBefore.Content {
		t.Errorf("preview of A Linked = %+v, want B %q with link replacement", pa.Linked, b.MemoryID)
	}
	if _, swapped := previewLinked(pa, b.MemoryID, DeleteLinkReplaced); swapped {
		t.Errorf("preview of A lists B with the swapped link replaced: %+v", pa.Linked)
	}
	pb := h.previewFor(t, b.MemoryID)
	entry, ok = previewLinked(pb, a.MemoryID, DeleteLinkReplaced)
	if !ok || entry.Content != bBefore.Content && entry.MemoryID != a.MemoryID {
		t.Errorf("preview of B Linked = %+v, want A %q with link replaced", pb.Linked, a.MemoryID)
	}
	if _, swapped := previewLinked(pb, a.MemoryID, DeleteLinkReplacement); swapped {
		t.Errorf("preview of B lists A with the swapped link replacement: %+v", pb.Linked)
	}

	// Deleting A opens no effect and no case.
	if len(pa.Effects) != 0 {
		t.Errorf("preview Effects of A = %+v, want none", pa.Effects)
	}
	res, err := h.deleteFromPreview(t, pa, "replaced-delete-a", domain.ReasonOther)
	if err != nil {
		t.Fatalf("Delete(A) = %v", err)
	}
	if len(res.Effects) != 0 {
		t.Errorf("Delete Effects = %+v, want none", res.Effects)
	}
	if cases := h.openSuccessionCases(t, a.MemoryID); len(cases) != 0 {
		t.Errorf("succession cases = %+v, want none", cases)
	}

	// The deletion mark names B as the replacement, and nothing replaced.
	mark, err := h.findDeletionMark(t, a.MemoryID)
	if err != nil {
		t.Fatalf("FindDeletionMark(A) = %v", err)
	}
	if len(mark.ReplacedMemoryIDs) != 0 {
		t.Errorf("mark ReplacedMemoryIDs = %v, want empty", mark.ReplacedMemoryIDs)
	}
	if len(mark.ReplacingMemoryIDs) != 1 || mark.ReplacingMemoryIDs[0] != b.MemoryID {
		t.Errorf("mark ReplacingMemoryIDs = %v, want [%q]", mark.ReplacingMemoryIDs, b.MemoryID)
	}
	if mark.LastStatus != domain.StatusSuperseded {
		t.Errorf("mark LastStatus = %q, want superseded", mark.LastStatus)
	}

	// B is unchanged and still in force: same row, version, content and
	// validity; only the relation to the deleted A is gone with A.
	afterB := h.get(t, b.MemoryID)
	if !reflect.DeepEqual(stateOf(afterB), stateOf(bBefore)) || afterB.Version != bBefore.Version ||
		afterB.Content != bBefore.Content || afterB.Status != domain.StatusActive {
		t.Errorf("B changed by deleting A:\n before %+v\n after  %+v", bBefore, afterB)
	}
	if len(afterB.Relations) != 0 {
		t.Errorf("B Relations = %+v, want the relation to the deleted A gone", afterB.Relations)
	}
	found, err := h.search(t, SearchRequest{Query: "postgresql", ProjectID: a.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	if !containsSearchID(searchEntryIDs(found), b.MemoryID) {
		t.Errorf("search ids = %v, want B %q still in force", searchEntryIDs(found), b.MemoryID)
	}
}

// Step 0 (§14): A←B applied and in force; C a scheduled replacement of B.
// Deleting B has no effect (C replaces it); deleting C before its start must
// NOT revive A by itself: A is only an indirect predecessor of C (found through
// the deletion mark of B), so it gets a succession case instead of being
// annulled. Only DIRECT predecessors (C's own supersedes relations) are
// annulled; those found through deletion marks get succession.
func TestDeleteScheduledAfterDeletedMiddleAsksInsteadOfReviving(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "mid-a", "El motor de base de datos es SQLite.", folder)
	b, err := h.agentSupersede(t, supersedeNewContent("mid-b", a.MemoryID, 1, "El motor de base de datos es PostgreSQL."))
	if err != nil {
		t.Fatalf("Supersede B = %v", err)
	}
	startC := time.Now().UTC().Add(72 * time.Hour)
	req := supersedeNewContent("mid-c", b.MemoryID, 1, "El motor de base de datos es MySQL.")
	req.ValidFrom = &startC
	c, err := h.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("Supersede C = %v", err)
	}

	// Delete B: B was replaced by C, so nothing happens to A.
	pb := h.previewFor(t, b.MemoryID)
	if len(pb.Effects) != 0 {
		t.Errorf("preview Effects of B = %+v, want none", pb.Effects)
	}
	if _, err := h.deleteFromPreview(t, pb, "mid-delete-b", domain.ReasonOther); err != nil {
		t.Fatalf("Delete(B) = %v", err)
	}
	if cases := h.openSuccessionCases(t, a.MemoryID); len(cases) != 0 {
		t.Fatalf("succession cases for A after deleting B = %+v, want none", cases)
	}

	// Delete C before its start: A is an indirect predecessor of C, so C's
	// deletion must not revive A as annulled; it asks with a succession case.
	pc := h.previewFor(t, c.MemoryID)
	effects := previewEffects(pc)
	if effects[a.MemoryID] == "annulled" {
		t.Fatalf("preview Effects of C = %+v, A must not be annulled by an indirect replacement", pc.Effects)
	}
	if effects[a.MemoryID] != "succession" {
		t.Fatalf("preview Effects of C = %+v, want succession on indirect predecessor A %q", pc.Effects, a.MemoryID)
	}
	if _, err := h.deleteFromPreview(t, pc, "mid-delete-c", domain.ReasonOther); err != nil {
		t.Fatalf("Delete(C) = %v", err)
	}
	if got := h.get(t, a.MemoryID); got.Status != domain.StatusSuperseded {
		t.Errorf("A status = %q, want still superseded (not revived without the person)", got.Status)
	}
	cases := h.openSuccessionCases(t, a.MemoryID)
	if len(cases) != 1 {
		t.Fatalf("succession cases for A = %+v, want one", cases)
	}
}
