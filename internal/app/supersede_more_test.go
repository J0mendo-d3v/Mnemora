package app

import (
	"context"
	"reflect"
	"strings"
	"sync"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/app/secretfilter"
	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// T57b (§11): saving content equal to a replaced memory is not a duplicate: a
// new memory is stored and the superseded one stays untouched.
func TestT57bSaveIsNotDuplicateOfASupersededMemory(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	old, err := h.agentSave(t, completeSave("t57b-old", "El motor de base de datos es SQLite.", folder))
	if err != nil {
		t.Fatalf("Save old = %v", err)
	}
	if _, err := h.agentSupersede(t, supersedeNewContent("t57b-supersede", old.MemoryID, 1,
		"El motor de base de datos es PostgreSQL.")); err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	beforeOld := h.get(t, old.MemoryID)

	res, err := h.agentSave(t, completeSave("t57b-new", "  el MOTOR de base de datos usa sqlite. ", folder))
	if err != nil {
		t.Fatalf("Save equal content = %v", err)
	}
	if !res.DuplicateOf.IsEmpty() {
		t.Errorf("DuplicateOf = %q, want none: a superseded memory is not a duplicate", res.DuplicateOf)
	}
	if res.MemoryID.IsEmpty() || res.MemoryID == old.MemoryID {
		t.Fatalf("MemoryID = %q, want a new id different from %q", res.MemoryID, old.MemoryID)
	}
	if res.Status != domain.StatusActive || res.Version != 1 {
		t.Errorf("new save = version %d status %q, want v1 active", res.Version, res.Status)
	}
	if got := h.get(t, old.MemoryID); !reflect.DeepEqual(got, beforeOld) {
		t.Errorf("superseded memory changed by the save: before %+v after %+v", beforeOld, got)
	}
}

// T151 (§3): the scope restriction of the supersedes relation is checked when
// the relation is created; when the new memory later moves to global, the old
// relation stays as history and is never shown to other projects.
func TestT151SupersedesRelationStaysHistoryAfterMoveToGlobal(t *testing.T) {
	h := newT5(t)
	ownFolder := h.folder(t, "one")
	otherFolder := h.folder(t, "two")
	old, err := h.agentSave(t, completeSave("t151-old", "El motor de base de datos es SQLite.", ownFolder))
	if err != nil {
		t.Fatalf("Save old = %v", err)
	}
	other, err := h.agentSave(t, completeSave("t151-other", "Otra memoria de otro proyecto.", otherFolder))
	if err != nil {
		t.Fatalf("Save other = %v", err)
	}
	if old.ProjectID == other.ProjectID {
		t.Fatal("the two folders must resolve to two projects")
	}
	sup, err := h.agentSupersede(t, supersedeNewContent("t151-supersede", old.MemoryID, 1,
		"El motor de base de datos es PostgreSQL."))
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}

	// The new memory moves to global through the trusted client's update.
	if _, err := h.trustedUpdate(t, UpdateRequest{
		IdempotencyKey:  "t151-move",
		MemoryID:        sup.MemoryID,
		ExpectedVersion: 1,
		Scope:           ptr(domain.ScopeGlobal),
	}); err != nil {
		t.Fatalf("trusted Update(global) = %v", err)
	}
	moved := h.get(t, sup.MemoryID)
	if moved.Scope != domain.ScopeGlobal || !moved.ProjectID.IsEmpty() {
		t.Fatalf("moved memory = scope %q project %q, want global", moved.Scope, moved.ProjectID)
	}

	// The old replaced memory keeps its superseded state and valid_until.
	if got := h.get(t, old.MemoryID); got.Status != domain.StatusSuperseded || got.ValidUntil == nil {
		t.Errorf("old memory = status %q valid_until %v, want superseded with valid_until kept", got.Status, got.ValidUntil)
	}
	// The global memory no longer shows the relation to the project memory
	// (another project's view), and the old project memory still shows it.
	if hasRelationView(moved.Relations, domain.RelationTypeSupersedes, sup.MemoryID, old.MemoryID) {
		t.Errorf("global memory Relations = %+v, want the old project relation hidden", moved.Relations)
	}
	if got := h.get(t, old.MemoryID); !hasRelationView(got.Relations, domain.RelationTypeSupersedes, sup.MemoryID, old.MemoryID) {
		t.Errorf("old memory Relations = %+v, want the supersedes relation kept as history", got.Relations)
	}
	// Another project never sees the replaced memory of the origin project.
	found, err := h.search(t, SearchRequest{Query: "motor", ProjectID: other.ProjectID, ScopeFilter: port.ScopeFilterBoth})
	if err != nil {
		t.Fatalf("Search(other) = %v", err)
	}
	if containsSearchID(searchEntryIDs(found), old.MemoryID) {
		t.Errorf("search(other) = %v, another project's replaced memory was revealed", searchEntryIDs(found))
	}
	// The supersedes relation row itself is kept: the scope was checked when
	// it was created, never rechecked later.
	db := openRawDB(t, h.dbPath)
	var rels int
	if err := db.QueryRow("SELECT count(*) FROM relations WHERE relation_type = 'supersedes' AND id = ?",
		string(sup.RelationID)).Scan(&rels); err != nil || rels != 1 {
		t.Errorf("supersedes relations = %d (err %v), want the relation kept as history", rels, err)
	}
}

// §5, T54b analogue: an agent on a confirmed decision never applies a
// replacement directly. Since E4T3 the agent's supersede is a proposal: it
// creates the candidate in pending_approval and one approval case of cause
// confirmed_decision_change, and leaves the confirmed memory untouched. A
// person through the trusted entry may replace a confirmed decision directly:
// the new memory gains no more authority than the same save would grant, and
// the confirmed decision becomes superseded.
func TestE4SupersedeConfirmedDecisionActorRules(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "t-confirmed", "Decidimos usar SQLite como motor.", folder)
	before := stateOf(h.get(t, confirmed.MemoryID))
	req := supersedeNewContent("t-confirmed-agent", confirmed.MemoryID, 1, "Decidimos usar PostgreSQL como motor.")
	proposed, err := h.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("agent Supersede on confirmed decision = %v, want a proposal", err)
	}
	if proposed.ProposalState != domain.ProposalPendingApproval || proposed.PendingCaseID.IsEmpty() {
		t.Errorf("agent Supersede result = %+v, want pending_approval with a pending case", proposed)
	}
	if proposed.MemoryID.IsEmpty() || proposed.MemoryID == confirmed.MemoryID {
		t.Errorf("agent Supersede result MemoryID = %q, want a new candidate id", proposed.MemoryID)
	}
	if got := h.get(t, confirmed.MemoryID); !reflect.DeepEqual(stateOf(got), before) {
		t.Errorf("confirmed decision changed by the proposal: %+v -> %+v", before, stateOf(got))
	}
	candidate := h.get(t, proposed.MemoryID)
	if candidate.ProposalState != domain.ProposalPendingApproval ||
		candidate.ProposalForMemoryID != confirmed.MemoryID || candidate.ProposalForVersion != 1 {
		t.Errorf("candidate = state %q for %q v%d, want pending_approval for the confirmed decision v1",
			candidate.ProposalState, candidate.ProposalForMemoryID, candidate.ProposalForVersion)
	}

	// A person through the trusted entry replaces the confirmed decision.
	res, err := h.trustedSupersede(t, SupersedeRequest{
		IdempotencyKey:  "t-confirmed-person",
		MemoryID:        confirmed.MemoryID,
		ExpectedVersion: 1,
		Content:         "Decidimos usar PostgreSQL como motor.",
		Source:          "person",
		MemoryType:      domain.MemoryTypeDecision,
		RetrievalCue:    "cuando se pregunte por el tema",
		Relevance:       "evita repetir la investigacion",
		EpistemicStatus: domain.EpistemicObservation,
	})
	if err != nil {
		t.Fatalf("trusted Supersede = %v", err)
	}
	if res.Status != domain.StatusSuperseded {
		t.Errorf("result Status = %q, want superseded", res.Status)
	}
	if got := h.get(t, confirmed.MemoryID); got.Status != domain.StatusSuperseded || got.ValidUntil == nil {
		t.Errorf("old confirmed = status %q valid_until %v, want superseded", got.Status, got.ValidUntil)
	}
	gotNew := h.get(t, res.MemoryID)
	// The new memory is a complete decision saved through the trusted path:
	// it is confirmed at birth, like the same save would grant, never more.
	if gotNew.DecisionConfirmation != domain.DecisionConfirmed ||
		gotNew.ProvenanceLevel != domain.ProvenanceSelected || gotNew.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("new decision = %q/%q/%q, want confirmed/selected/user_confirmed like a trusted save",
			gotNew.DecisionConfirmation, gotNew.ProvenanceLevel, gotNew.Authority)
	}
	if len(gotNew.OpenCases) != 0 {
		t.Errorf("new decision OpenCases = %+v, want none", gotNew.OpenCases)
	}
}

// Idempotency of supersede: a replay answers the first result without writing
// and a changed request under the same key is idempotency_conflict.
func TestE4SupersedeIdempotency(t *testing.T) {
	h := newT5(t)
	old := h.saveOne(t, "t-idem-old", "El motor de base de datos es SQLite.")
	req := supersedeNewContent("t-idem", old.MemoryID, 1, "El motor de base de datos es PostgreSQL.")
	first, err := h.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	before := fullStoreCounts(t, h.dbPath)
	again, err := h.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("Supersede replay = %v", err)
	}
	if !reflect.DeepEqual(again, first) {
		t.Errorf("replay = %+v, want the first %+v", again, first)
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("idempotent replay wrote: %v -> %v", before, after)
	}
	changed := supersedeNewContent("t-idem", old.MemoryID, 1, "Otro contenido distinto del motor.")
	_, err = h.agentSupersede(t, changed)
	requireCode(t, err, domain.CodeIdempotencyConflict, "idempotency_key")
}

// §7: the secret filter applies to the new content. Content that loses its
// meaning is secret_rejected and writes nothing; a secret inside useful
// content is masked, reported in the markers and never stored.
func TestE4SupersedeFiltersSecretsInNewContent(t *testing.T) {
	h := newT5(t)
	old := h.saveOne(t, "t-hidden-old", "El motor de base de datos es SQLite.")
	secret := fakeSecrets()[port.SecretToken]
	before := fullStoreCounts(t, h.dbPath)
	onlySecret := supersedeNewContent("t-hidden-reject", old.MemoryID, 1, secret)
	_, err := h.agentSupersede(t, onlySecret)
	requireCode(t, err, domain.CodeSecretRejected, secretfilter.ContentField)
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("refused supersede wrote: %v -> %v", before, after)
	}
	assertNoIdempotencyKey(t, h.dbPath, "t-hidden-reject")
	assertSecretAbsentFromStore(t, h.dbPath, secret)
	if got := h.get(t, old.MemoryID); got.Status != domain.StatusActive {
		t.Errorf("old memory after secret rejection = %q, want active", got.Status)
	}

	mixed := supersedeNewContent("t-hidden-mixed", old.MemoryID, 1, "El motor usa "+secret+" como clave.")
	res, err := h.agentSupersede(t, mixed)
	if err != nil {
		t.Fatalf("Supersede with mixed content = %v", err)
	}
	if len(res.SecretMarkers) == 0 {
		t.Errorf("SecretMarkers = %+v, want the content marker", res.SecretMarkers)
	}
	got := h.get(t, res.MemoryID)
	if strings.Contains(got.Content, secret) {
		t.Errorf("stored content %q carries the secret value", got.Content)
	}
	assertSecretAbsentFromStore(t, h.dbPath, secret)
}

// Two concurrent supersedes of one memory: exactly one wins, the loser gets
// version_conflict, and only one supersedes relation and one replacement exist.
func TestE4ConcurrentSupersedesOfOneMemoryLeaveOneWinner(t *testing.T) {
	h := newT5(t)
	old := h.saveOne(t, "t-race-old", "El motor de base de datos es SQLite.")
	const workers = 4
	errs := make([]error, workers)
	var wg sync.WaitGroup
	for i := 0; i < workers; i++ {
		wg.Add(1)
		go func(index int) {
			defer wg.Done()
			req := supersedeNewContent("t-race-"+string(rune('a'+index)), old.MemoryID, 1,
				"El motor de base de datos es PostgreSQL "+string(rune('a'+index))+".")
			req.Actor = agentActor()
			_, errs[index] = h.agent.Supersede(context.Background(), req)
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
	db := openRawDB(t, h.dbPath)
	if n := countRows(t, db, "memories"); n != 2 {
		t.Errorf("memories = %d, want 2 (one old plus one replacement)", n)
	}
	var supersedes int
	if err := db.QueryRow("SELECT count(*) FROM relations WHERE relation_type = 'supersedes'").Scan(&supersedes); err != nil || supersedes != 1 {
		t.Errorf("supersedes relations = %d (err %v), want exactly 1", supersedes, err)
	}
	got := h.get(t, old.MemoryID)
	if got.Status != domain.StatusSuperseded || got.ValidUntil == nil {
		t.Errorf("old memory = status %q valid_until %v, want superseded by the winner", got.Status, got.ValidUntil)
	}
}
