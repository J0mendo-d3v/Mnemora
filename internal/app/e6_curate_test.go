package app

import (
	"context"
	"database/sql"
	"reflect"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// rawWrite opens a writable connection to the test database with foreign keys
// off, so a test can seed the broken references and missing entities that
// mechanical curation looks for; no public use case creates them.
func rawWrite(t *testing.T, dbPath string) *sql.DB {
	t.Helper()
	db, err := sql.Open("sqlite", "file:"+dbPath+"?_pragma=busy_timeout(5000)&_pragma=foreign_keys(0)")
	if err != nil {
		t.Fatalf("open raw write %s: %v", dbPath, err)
	}
	t.Cleanup(func() { _ = db.Close() })
	return db
}

// rawTimestamp is the stored timestamp shape: UTC ISO-8601 with nine
// fractional digits.
func rawTimestamp(at time.Time) string {
	return at.UTC().Format("2006-01-02T15:04:05.000000000Z")
}

// seedBrokenRelation stores a relation from memoryID to a target memory that
// does not exist. Foreign keys are off on the raw connection.
func seedBrokenRelation(t *testing.T, dbPath string, memoryID domain.ID, missingTarget domain.ID, at time.Time) {
	t.Helper()
	db := rawWrite(t, dbPath)
	if _, err := db.Exec(`INSERT INTO relations (id, version, actor_kind, agent_id, device_id, created_at,
		relation_type, from_memory_id, to_memory_id)
		VALUES (?, 1, 'agent', 'agent-1', 'device-1', ?, 'relates_to', ?, ?)`,
		"broken-relation-"+string(memoryID), rawTimestamp(at), string(memoryID), string(missingTarget)); err != nil {
		t.Fatalf("seed broken relation: %v", err)
	}
}

// seedMissingMemoryReference stores an evidence row of memoryID for a version
// that does not exist.
func seedBrokenEvidence(t *testing.T, dbPath string, memoryID domain.ID, version int, at time.Time) {
	t.Helper()
	db := rawWrite(t, dbPath)
	if _, err := db.Exec(`INSERT INTO evidence (id, version, actor_kind, agent_id, device_id, created_at,
		memory_id, added_at_version, kind, origin, excerpt)
		VALUES (?, 1, 'agent', 'agent-1', 'device-1', ?, ?, ?, 'report', 'agent', 'dangling evidence')`,
		"broken-evidence-"+string(memoryID), rawTimestamp(at), string(memoryID), version); err != nil {
		t.Fatalf("seed broken evidence: %v", err)
	}
}

// seedMissingEntityLink stores a memory_entities link of the given version to
// an entity that does not exist.
func seedMissingEntityLink(t *testing.T, dbPath string, memoryID domain.ID, version int, entityID domain.ID) {
	t.Helper()
	db := rawWrite(t, dbPath)
	if _, err := db.Exec(`INSERT INTO memory_entities (memory_id, version_number, entity_id)
		VALUES (?, ?, ?)`, string(memoryID), version, string(entityID)); err != nil {
		t.Fatalf("seed missing entity link: %v", err)
	}
}

func (h *t5) openCasesOfCause(t *testing.T, projectID domain.ID, cause domain.CaseCause) []PendingCase {
	t.Helper()
	res, err := h.trustedPending(t, PendingRequest{ProjectID: projectID, Kind: domain.CaseKindMechanical})
	if err != nil {
		t.Fatalf("Pending(mechanical) = %v", err)
	}
	out := make([]PendingCase, 0, len(res.Cases))
	for _, c := range res.Cases {
		if c.CauseCode == cause {
			out = append(out, c)
		}
	}
	return out
}

// T32c (§13, C13, S4): status with curate reflects the expiry of a memory as
// status='expired' without changing its validity, and a second run changes
// nothing.
func TestE6T32cCurateReflectsExpiryWithoutChangingValidity(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	now := time.Now().UTC()
	validFrom := now.Add(-2 * time.Hour)
	until := now.Add(-1 * time.Hour)
	clock := &fixedSearchClock{now: validFrom}
	deps := h.deps
	deps.Clock = clock
	entryBefore := NewAgentEntry(deps)
	req := completeSave("e6-t32c", "El motor de base de datos usa SQLite.", folder)
	req.Actor = agentActor()
	req.ValidUntil = &until
	saved, err := entryBefore.Save(context.Background(), req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if got := h.get(t, saved.MemoryID); got.Status != domain.StatusActive {
		t.Fatalf("status before expiry = %q, want active", got.Status)
	}

	// The clock moves past valid_until: status with curate reflects expired.
	res, err := h.agentStatus(t, StatusRequest{Curate: true, Path: folder})
	if err != nil {
		t.Fatalf("Status(curate) = %v", err)
	}
	if res.Signals == nil {
		t.Error("curate did not return signals")
	}
	got := h.get(t, saved.MemoryID)
	if got.Status != domain.StatusExpired {
		t.Errorf("status after curate = %q, want expired", got.Status)
	}
	if got.ValidUntil == nil || !got.ValidUntil.Equal(until) {
		t.Errorf("ValidUntil = %v, want unchanged %v", got.ValidUntil, until)
	}
	if !got.ValidFrom.Equal(validFrom) {
		t.Errorf("ValidFrom = %v, want unchanged %v", got.ValidFrom, validFrom)
	}
	// The validity does not change: default search still excludes it.
	found, err := h.search(t, SearchRequest{Query: "motor", ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	if containsSearchID(searchEntryIDs(found), saved.MemoryID) {
		t.Errorf("search returned the expired memory: ids = %v", searchEntryIDs(found))
	}

	// Running curation twice changes nothing.
	before := fullStoreCounts(t, h.dbPath)
	second, err := h.agentStatus(t, StatusRequest{Curate: true, Path: folder})
	if err != nil {
		t.Fatalf("second Status(curate) = %v", err)
	}
	after := fullStoreCounts(t, h.dbPath)
	if !equalCounts(after, before) {
		t.Errorf("second curation wrote to the store: %v -> %v", before, after)
	}
	if !reflect.DeepEqual(second.Cases, res.Cases) || !reflect.DeepEqual(second.Signals, res.Signals) {
		t.Errorf("second curation answer differs:\n first  %+v\n second %+v", res, second)
	}
}

// T36 (§13, C13, S4): a broken reference opens one open broken_reference case;
// running curation again keeps the single case, and fixing the reference
// closes it with cause_gone by the core.
func TestE6T36BrokenReferenceOpensOnceAndClosesWhenFixed(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "e6-t36-a", "El motor de base de datos usa SQLite.", folder)
	missing := domain.ID("missing-target")
	seedBrokenRelation(t, h.dbPath, a.MemoryID, missing, time.Now().UTC())

	res, err := h.agentStatus(t, StatusRequest{Curate: true, Path: folder})
	if err != nil {
		t.Fatalf("Status(curate) = %v", err)
	}
	cases := h.openCasesOfCause(t, a.ProjectID, domain.CaseCauseBrokenReference)
	if len(cases) != 1 {
		t.Fatalf("open broken_reference cases = %+v, want exactly one", cases)
	}
	open := cases[0]
	if open.MemoryID != a.MemoryID || open.Kind != domain.CaseKindMechanical {
		t.Errorf("open case = %+v, want mechanical broken_reference on %q", open, a.MemoryID)
	}
	if res.Cases == nil {
		t.Error("curate returned no cases list")
	}
	// The core actor recorded the case (T61c).
	db := openRawDB(t, h.dbPath)
	var actorKind, deviceID string
	if err := db.QueryRow(`SELECT actor_kind, device_id FROM pending_cases WHERE id = ?`,
		string(open.CaseID)).Scan(&actorKind, &deviceID); err != nil {
		t.Fatalf("read stored case actor: %v", err)
	}
	if actorKind != string(domain.ActorMnemora) || deviceID != "mnemora" {
		t.Errorf("stored case actor = %q/%q, want mnemora/mnemora", actorKind, deviceID)
	}

	// A second curation keeps exactly one open case.
	if _, err := h.agentStatus(t, StatusRequest{Curate: true, Path: folder}); err != nil {
		t.Fatalf("second Status(curate) = %v", err)
	}
	if cases := h.openCasesOfCause(t, a.ProjectID, domain.CaseCauseBrokenReference); len(cases) != 1 {
		t.Errorf("open broken_reference cases after second run = %+v, want exactly one", cases)
	}
	if total, openCount := caseCounts(t, h.dbPath); total != 1 || openCount != 1 {
		t.Errorf("pending_cases = %d total / %d open, want one open", total, openCount)
	}

	// The reference is fixed: the missing target memory now exists.
	now := time.Now().UTC()
	version, err := domain.NewVersion(domain.VersionInput{
		ID: h.deps.IDs.NewID(), Version: 1, Actor: agentActor(), CreatedAt: now,
		MemoryID: missing, VersionNumber: 1, Content: "La memoria que faltaba.",
		Source: "agent", MemoryType: domain.MemoryTypeSemantic,
		ProvenanceLevel: domain.ProvenanceDeclared, EpistemicStatus: domain.EpistemicObservation,
		RetrievalCue: "cuando se pregunte", Relevance: "evita repetir", ValidFrom: now,
	})
	if err != nil {
		t.Fatalf("NewVersion(target): %v", err)
	}
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.PutMemory(ctx, port.MemoryRecord{
			ID: missing, Version: 1, ProjectID: a.ProjectID, Scope: domain.ScopeProject,
			MemoryType: domain.MemoryTypeSemantic, Status: domain.StatusActive, CurrentVersion: 1,
			Authority: domain.AuthorityAgentDeclared, DecisionConfirmation: domain.DecisionNotApplicable,
			ValidFrom: now, UpdatedAt: now,
		}); err != nil {
			return err
		}
		return tx.InsertVersion(ctx, version)
	}); err != nil {
		t.Fatalf("create missing target: %v", err)
	}

	if _, err := h.agentStatus(t, StatusRequest{Curate: true, Path: folder}); err != nil {
		t.Fatalf("Status(curate after fix) = %v", err)
	}
	if cases := h.openCasesOfCause(t, a.ProjectID, domain.CaseCauseBrokenReference); len(cases) != 0 {
		t.Errorf("open broken_reference cases after fix = %+v, want none", cases)
	}
	closed, ok := closedHistoryCase(t, h.history(t, a.MemoryID), domain.CaseCauseBrokenReference)
	if !ok {
		t.Fatalf("history cases = %+v, want the closed broken_reference case", h.history(t, a.MemoryID).Cases)
	}
	if closed.CaseID != open.CaseID {
		t.Errorf("closed case = %q, want %q", closed.CaseID, open.CaseID)
	}
	assertMechanicalCauseGone(t, closed)
}

// T37 (§13, C13, S4): a link to a nonexistent entity opens entity_missing and
// that case closes when the entity exists, while an open contradiction case
// stays open.
func TestE6T37EntityMissingClosesWhenEntityExistsAndContradictionStaysOpen(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "e6-t37-a", "El motor de base de datos usa SQLite.", folder)
	b := h.saveSearch(t, "e6-t37-b", "El motor de base de datos no usa SQLite.", folder)
	link, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "e6-t37-contradiction",
		FromMemoryID:   a.MemoryID,
		ToMemoryID:     b.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "una lo afirma y la otra lo niega",
	})
	if err != nil {
		t.Fatalf("Link(contradicts) = %v", err)
	}
	missingEntity := domain.ID("missing-entity")
	seedMissingEntityLink(t, h.dbPath, a.MemoryID, 1, missingEntity)

	if _, err := h.agentStatus(t, StatusRequest{Curate: true, Path: folder}); err != nil {
		t.Fatalf("Status(curate) = %v", err)
	}
	missing := h.openCasesOfCause(t, a.ProjectID, domain.CaseCauseEntityMissing)
	if len(missing) != 1 || missing[0].MemoryID != a.MemoryID {
		t.Fatalf("open entity_missing cases = %+v, want one on %q", missing, a.MemoryID)
	}
	// The contradiction case is untouched.
	openContradiction := pendingContradictions(t, h, a.ProjectID)
	if len(openContradiction) != 1 || openContradiction[0].CaseID != link.CaseID {
		t.Errorf("open contradictions = %+v, want the contradiction %q still open", openContradiction, link.CaseID)
	}

	// The entity now exists: entity_missing closes with cause_gone.
	now := time.Now().UTC()
	entity, err := domain.NewEntity("Motor", "component", domain.ScopeProject, a.ProjectID, now)
	if err != nil {
		t.Fatalf("NewEntity: %v", err)
	}
	entity = entity.WithID(missingEntity)
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.InsertEntity(ctx, entity)
		return err
	}); err != nil {
		t.Fatalf("InsertEntity: %v", err)
	}
	if _, err := h.agentStatus(t, StatusRequest{Curate: true, Path: folder}); err != nil {
		t.Fatalf("Status(curate after entity exists) = %v", err)
	}
	if cases := h.openCasesOfCause(t, a.ProjectID, domain.CaseCauseEntityMissing); len(cases) != 0 {
		t.Errorf("open entity_missing cases = %+v, want none", cases)
	}
	closed, ok := closedHistoryCase(t, h.history(t, a.MemoryID), domain.CaseCauseEntityMissing)
	if !ok {
		t.Fatalf("history cases = %+v, want the closed entity_missing case", h.history(t, a.MemoryID).Cases)
	}
	assertMechanicalCauseGone(t, closed)
	if openContradiction := pendingContradictions(t, h, a.ProjectID); len(openContradiction) != 1 || openContradiction[0].CaseID != link.CaseID {
		t.Errorf("open contradictions after curation = %+v, want the contradiction still open", openContradiction)
	}
}

// T49b (§13, C15, S4): an agent trying to close a mechanical case receives
// forbidden and the case stays open.
func TestE6T49bAgentCannotCloseMechanicalCase(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "e6-t49b", "El motor de base de datos usa SQLite.", folder)
	seedBrokenRelation(t, h.dbPath, a.MemoryID, domain.ID("missing-target"), time.Now().UTC())
	if _, err := h.agentStatus(t, StatusRequest{Curate: true, Path: folder}); err != nil {
		t.Fatalf("Status(curate) = %v", err)
	}
	cases := h.openCasesOfCause(t, a.ProjectID, domain.CaseCauseBrokenReference)
	if len(cases) != 1 {
		t.Fatalf("open broken_reference cases = %+v, want one", cases)
	}
	before := fullStoreCounts(t, h.dbPath)
	_, err := h.agentResolve(t, ResolveRequest{
		Actor: agentActor(), IdempotencyKey: "e6-t49b-resolve", CaseID: cases[0].CaseID,
		Resolution: domain.CaseResolutionCauseGone, ResolutionReason: "ya no aplica",
	})
	requireCode(t, err, domain.CodeForbidden, "case_id")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("a forbidden resolve wrote to the store: %v -> %v", before, after)
	}
	if open := h.openCasesOfCause(t, a.ProjectID, domain.CaseCauseBrokenReference); len(open) != 1 {
		t.Errorf("open mechanical case after the forbidden resolve = %+v, want it still open", open)
	}
}

// T84 (§13, C15, S4): an agent runs status with curate and path, receives the
// signals and the open cases, and criterion cases stay open.
func TestE6T84AgentCurateWithPathReturnsSignalsAndKeepsCriterionCases(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "e6-t84-a", "El motor de base de datos usa SQLite.", folder)
	b := h.saveSearch(t, "e6-t84-b", "El motor de base de datos no usa SQLite.", folder)
	if _, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "e6-t84-contradiction",
		FromMemoryID:   a.MemoryID,
		ToMemoryID:     b.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "se contradicen",
	}); err != nil {
		t.Fatalf("Link = %v", err)
	}
	res, err := h.agentStatus(t, StatusRequest{Curate: true, Path: folder})
	if err != nil {
		t.Fatalf("agent Status(curate, path) = %v", err)
	}
	if res.Signals == nil {
		t.Fatal("agent curate returned no signals")
	}
	if len(res.Cases) != 1 || res.Cases[0].Kind != domain.CaseKindContradiction {
		t.Errorf("curate Cases = %+v, want the open contradiction case", res.Cases)
	}
	if open := pendingContradictions(t, h, a.ProjectID); len(open) != 1 {
		t.Errorf("curate resolved criterion cases: %+v", open)
	}
	if res.Project == nil || res.Project.State != ProjectStateLinked {
		t.Errorf("Project = %+v, want linked", res.Project)
	}
}

// T105b (§14, §13, S4): curation, duplicate and the preliminary mark never
// delete a memory or a version: all remain.
func TestE6T105bCurationNeverDeletesMemoriesOrVersions(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("e6-t105b-prelim", "El motor de base de datos usa SQLite.", folder)
	req.RetrievalCue = ""
	prelim, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save(preliminary) = %v", err)
	}
	a := h.saveSearch(t, "e6-t105b-a", "El motor de base de datos usa PostgreSQL.", folder)
	b := h.saveSearch(t, "e6-t105b-b", "El motor de base de datos usa MySQL.", folder)
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-t105b-dup",
		MemoryID:        b.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("El motor de base de datos usa PostgreSQL."),
	}); err != nil {
		t.Fatalf("Update(B duplicate) = %v", err)
	}
	seedBrokenRelation(t, h.dbPath, a.MemoryID, domain.ID("missing-target"), time.Now().UTC())
	dbBefore := openRawDB(t, h.dbPath)
	memoriesBefore := countRows(t, dbBefore, "memories")
	versionsBefore := countRows(t, dbBefore, "memory_versions")

	if _, err := h.agentStatus(t, StatusRequest{Curate: true, Path: folder}); err != nil {
		t.Fatalf("Status(curate) = %v", err)
	}
	if _, err := h.agentStatus(t, StatusRequest{Curate: true, Path: folder}); err != nil {
		t.Fatalf("second Status(curate) = %v", err)
	}
	dbAfter := openRawDB(t, h.dbPath)
	if got := countRows(t, dbAfter, "memories"); got != memoriesBefore {
		t.Errorf("memories = %d -> %d, curation deleted a memory", memoriesBefore, got)
	}
	if got := countRows(t, dbAfter, "memory_versions"); got != versionsBefore {
		t.Errorf("memory_versions = %d -> %d, curation deleted a version", versionsBefore, got)
	}
	for _, id := range []domain.ID{prelim.MemoryID, a.MemoryID, b.MemoryID} {
		if got := h.get(t, id); got.MemoryID != id {
			t.Errorf("memory %q is no longer readable", id)
		}
	}
}

// T199 (§13, S4, D-E6-12): broken_reference examines only relations, evidence
// and open cases; the closed case of a deleted memory and a succession case
// citing a deleted memory are never broken references.
func TestE6T199BrokenReferenceOnlyRelationsEvidenceAndOpenCases(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	// A replaced memory whose replacement is deleted opens a open succession
	// case citing the deleted memory.
	a := h.saveSearch(t, "e6-t199-a", "El motor de base de datos usa SQLite.", folder)
	replacement, err := h.agentSupersede(t, supersedeNewContent("e6-t199-b", a.MemoryID, 1,
		"El motor de base de datos usa PostgreSQL."))
	if err != nil {
		t.Fatalf("Supersede(A) = %v", err)
	}
	preview := h.previewFor(t, replacement.MemoryID)
	if _, err := h.deleteFromPreview(t, preview, "e6-t199-delete", domain.ReasonOther); err != nil {
		t.Fatalf("Delete(replacement) = %v", err)
	}
	succession := h.openSuccessionCases(t, a.MemoryID)
	if len(succession) != 1 {
		t.Fatalf("succession cases = %+v, want one", succession)
	}

	// A separate memory with a deleted memory's closed case: save a decision
	// (opens its approval case) and delete the memory.
	doomed := h.saveDecision(t, "e6-t199-decision", "Decidimos usar SQLite como motor.", folder)
	dp := h.previewFor(t, doomed.MemoryID)
	if _, err := h.deleteFromPreview(t, dp, "e6-t199-delete-decision", domain.ReasonOther); err != nil {
		t.Fatalf("Delete(decision) = %v", err)
	}

	// Curation without broken data opens no broken_reference case for the
	// succession or the closed case of the deleted memory.
	if _, err := h.agentStatus(t, StatusRequest{Curate: true, Path: folder}); err != nil {
		t.Fatalf("Status(curate) = %v", err)
	}
	if cases := h.openCasesOfCause(t, a.ProjectID, domain.CaseCauseBrokenReference); len(cases) != 0 {
		t.Fatalf("open broken_reference cases = %+v, want none: succession and closed deleted cases are not broken", cases)
	}

	// Now a real broken relation and broken evidence on A open exactly one
	// broken_reference case on A.
	survivor := h.saveSearch(t, "e6-t199-survivor", "El motor de base de datos usa MariaDB.", folder)
	seedBrokenRelation(t, h.dbPath, survivor.MemoryID, domain.ID("missing-relation-target"), time.Now().UTC())
	seedBrokenEvidence(t, h.dbPath, survivor.MemoryID, 99, time.Now().UTC())
	if _, err := h.agentStatus(t, StatusRequest{Curate: true, Path: folder}); err != nil {
		t.Fatalf("Status(curate with broken data) = %v", err)
	}
	cases := h.openCasesOfCause(t, survivor.ProjectID, domain.CaseCauseBrokenReference)
	if len(cases) != 1 {
		t.Fatalf("open broken_reference cases = %+v, want exactly one", cases)
	}
	if cases[0].MemoryID != survivor.MemoryID {
		t.Errorf("broken_reference case memory = %q, want %q", cases[0].MemoryID, survivor.MemoryID)
	}
	if cases := h.openCasesOfCause(t, a.ProjectID, domain.CaseCauseBrokenReference); len(cases) != 1 || cases[0].MemoryID != survivor.MemoryID {
		t.Errorf("broken_reference cases on the first project = %+v, want only the survivor's case %q", cases, survivor.MemoryID)
	}
	if cases := h.openCasesOfCause(t, a.ProjectID, domain.CaseCauseBrokenReference); containsCaseMemory(cases, a.MemoryID) {
		t.Errorf("broken_reference case opened on the succession memory %q", a.MemoryID)
	}
}

// T188 (§13, §15, D-E6-3): status with curate needs no idempotency_key, an
// agent without path receives invalid_input on path, a key sent with curate is
// rejected, cleanup cannot be combined with curate, and path scopes curation
// as the spec says without ever creating a project.
func TestE6T188CurateKeyAndPathRules(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	other := h.folder(t, "other")
	inProject := h.saveSearch(t, "e6-t188-in", "El motor de base de datos usa SQLite.", folder)
	otherProject := h.saveSearch(t, "e6-t188-other", "El motor de base de datos usa MySQL.", other)
	global := h.saveGlobalTrusted(t, "e6-t188-global", "El motor global de base de datos usa WAL.")

	seedBrokenRelation(t, h.dbPath, inProject.MemoryID, domain.ID("missing-in"), time.Now().UTC())
	seedBrokenRelation(t, h.dbPath, otherProject.MemoryID, domain.ID("missing-other"), time.Now().UTC())
	seedBrokenRelation(t, h.dbPath, global.MemoryID, domain.ID("missing-global"), time.Now().UTC())

	t.Run("agent without path", func(t *testing.T) {
		before := fullStoreCounts(t, h.dbPath)
		_, err := h.agentStatus(t, StatusRequest{Curate: true})
		requireCode(t, err, domain.CodeInvalidInput, "path")
		if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
			t.Errorf("rejected curate wrote to the store: %v -> %v", before, after)
		}
	})

	t.Run("idempotency key with curate", func(t *testing.T) {
		before := fullStoreCounts(t, h.dbPath)
		_, err := h.agentStatus(t, StatusRequest{Curate: true, Path: folder, IdempotencyKey: "curate-key"})
		requireCode(t, err, domain.CodeInvalidInput, "idempotency_key")
		if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
			t.Errorf("curate with a key wrote to the store: %v -> %v", before, after)
		}
	})

	t.Run("cleanup with curate", func(t *testing.T) {
		_, err := h.trusted.Status(context.Background(), StatusRequest{
			Actor: personActor(), Cleanup: true, Curate: true, IdempotencyKey: "cleanup-curate",
		})
		requireCode(t, err, domain.CodeInvalidInput, "cleanup")
	})

	t.Run("unlinked path curates only globals and creates no project", func(t *testing.T) {
		unlinked := h.folder(t, "unlinked")
		before := fullStoreCounts(t, h.dbPath)
		res, err := h.agentStatus(t, StatusRequest{Curate: true, Path: unlinked})
		if err != nil {
			t.Fatalf("Status(curate, unlinked) = %v", err)
		}
		if res.Project == nil || res.Project.State != ProjectStateNew {
			t.Errorf("Project = %+v, want state new", res.Project)
		}
		if res.Signals == nil {
			t.Error("curate did not return signals")
		}
		after := fullStoreCounts(t, h.dbPath)
		if after["projects"] != before["projects"] || after["project_locations"] != before["project_locations"] {
			t.Errorf("projects/locations = %d/%d -> %d/%d, curate must never create a project",
				before["projects"], before["project_locations"], after["projects"], after["project_locations"])
		}
		// Only the global memory's broken reference was curated, and its case is
		// part of the answer even though the case carries its origin project.
		if cases := h.openCasesOfCause(t, globalOriginProject(t, h, global.MemoryID), domain.CaseCauseBrokenReference); !containsCaseMemory(cases, global.MemoryID) {
			t.Errorf("global broken_reference case missing after unlinked curate: %+v", cases)
		} else if !containsCaseMemory(res.Cases, global.MemoryID) {
			t.Errorf("unlinked curate Cases = %+v, want the global memory's case", res.Cases)
		}
		if cases := h.openCasesOfCause(t, inProject.ProjectID, domain.CaseCauseBrokenReference); len(cases) != 0 {
			t.Errorf("unlinked curate curated a project memory: %+v", cases)
		}
		if cases := h.openCasesOfCause(t, otherProject.ProjectID, domain.CaseCauseBrokenReference); len(cases) != 0 {
			t.Errorf("unlinked curate curated another project's memory: %+v", cases)
		}
	})

	t.Run("linked path curates that project and globals", func(t *testing.T) {
		res, err := h.agentStatus(t, StatusRequest{Curate: true, Path: folder})
		if err != nil {
			t.Fatalf("Status(curate, linked) = %v", err)
		}
		if res.Project == nil || res.Project.State != ProjectStateLinked || res.Project.ProjectID != inProject.ProjectID {
			t.Errorf("Project = %+v, want linked to %q", res.Project, inProject.ProjectID)
		}
		if !containsCaseMemory(h.openCasesOfCause(t, inProject.ProjectID, domain.CaseCauseBrokenReference), inProject.MemoryID) {
			t.Errorf("linked curate did not curate the project memory")
		}
		if !containsCaseMemory(h.openCasesOfCause(t, globalOriginProject(t, h, global.MemoryID), domain.CaseCauseBrokenReference), global.MemoryID) {
			t.Errorf("linked curate did not curate the global memory")
		}
		if cases := h.openCasesOfCause(t, otherProject.ProjectID, domain.CaseCauseBrokenReference); len(cases) != 0 {
			t.Errorf("linked curate curated another project's memory: %+v", cases)
		}
	})

	t.Run("person without path curates everything", func(t *testing.T) {
		res, err := h.trusted.Status(context.Background(), StatusRequest{Actor: personActor(), Curate: true})
		if err != nil {
			t.Fatalf("person Status(curate) = %v", err)
		}
		if res.Signals == nil {
			t.Error("person curate returned no signals")
		}
		for _, tc := range []struct {
			projectID domain.ID
			memoryID  domain.ID
		}{
			{inProject.ProjectID, inProject.MemoryID},
			{otherProject.ProjectID, otherProject.MemoryID},
			{globalOriginProject(t, h, global.MemoryID), global.MemoryID},
		} {
			if !containsCaseMemory(h.openCasesOfCause(t, tc.projectID, domain.CaseCauseBrokenReference), tc.memoryID) {
				t.Errorf("person curate did not curate memory %q", tc.memoryID)
			}
		}
	})
}

// globalOriginProject returns the origin project of a global memory, which is
// the project its cases belong to.
func globalOriginProject(t *testing.T, h *t5, memoryID domain.ID) domain.ID {
	t.Helper()
	return h.get(t, memoryID).OriginProjectID
}

// seedMemoryRow stores one complete memory with its first version directly
// through the store, standing in for a memory another path would create.
func seedMemoryRow(t *testing.T, h *t5, memoryID, projectID domain.ID, content string, at time.Time) {
	t.Helper()
	version, err := domain.NewVersion(domain.VersionInput{
		ID: h.deps.IDs.NewID(), Version: 1, Actor: agentActor(), CreatedAt: at,
		MemoryID: memoryID, VersionNumber: 1, Content: content,
		Source: "agent", MemoryType: domain.MemoryTypeSemantic,
		ProvenanceLevel: domain.ProvenanceDeclared, EpistemicStatus: domain.EpistemicObservation,
		RetrievalCue: "cuando se pregunte", Relevance: "evita repetir", ValidFrom: at,
	})
	if err != nil {
		t.Fatalf("NewVersion(seed): %v", err)
	}
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.PutMemory(ctx, port.MemoryRecord{
			ID: memoryID, Version: 1, ProjectID: projectID, Scope: domain.ScopeProject,
			MemoryType: domain.MemoryTypeSemantic, Status: domain.StatusActive, CurrentVersion: 1,
			Authority: domain.AuthorityAgentDeclared, DecisionConfirmation: domain.DecisionNotApplicable,
			ValidFrom: at, UpdatedAt: at,
		}); err != nil {
			return err
		}
		return tx.InsertVersion(ctx, version)
	}); err != nil {
		t.Fatalf("seed memory row: %v", err)
	}
}

// PRESERVE (§4, §10): curation never moves a superseded memory to expired: a
// replaced memory only leaves superseded through an approved succession, even
// when its valid_until is in the past.
func TestE6PreserveCurateKeepsSupersededStatus(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "e6-preserve-sup-a", "El motor de base de datos usa SQLite.", folder)
	future := time.Now().UTC().Add(48 * time.Hour)
	req := supersedeNewContent("e6-preserve-sup-b", a.MemoryID, 1, "El motor de base de datos usa PostgreSQL.")
	req.ValidFrom = &future
	if _, err := h.agentSupersede(t, req); err != nil {
		t.Fatalf("Supersede(scheduled) = %v", err)
	}
	if got := h.get(t, a.MemoryID); got.Status != domain.StatusSuperseded {
		t.Fatalf("A status after supersede = %q, want superseded", got.Status)
	}
	later := future.Add(24 * time.Hour)
	deps := h.deps
	deps.Clock = &fixedSearchClock{now: later}
	if _, err := NewAgentEntry(deps).Status(context.Background(), StatusRequest{
		Actor: agentActor(), Curate: true, Path: folder,
	}); err != nil {
		t.Fatalf("Status(curate after expiry) = %v", err)
	}
	if got := h.get(t, a.MemoryID); got.Status != domain.StatusSuperseded {
		t.Errorf("A status after curate = %q, want superseded untouched", got.Status)
	}
}

// T61c (§2, §13, S4): every record the core writes during curation carries
// actor_kind='mnemora' with the core device, on the case it opens and on the
// closure it performs.
func TestE6T61cCurationRecordsCoreActorOnOpenAndClosure(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "e6-t61c", "El motor de base de datos usa SQLite.", folder)
	missing := domain.ID("missing-target-t61c")
	seedBrokenRelation(t, h.dbPath, a.MemoryID, missing, time.Now().UTC())
	if _, err := h.agentStatus(t, StatusRequest{Curate: true, Path: folder}); err != nil {
		t.Fatalf("Status(curate) = %v", err)
	}
	cases := h.openCasesOfCause(t, a.ProjectID, domain.CaseCauseBrokenReference)
	if len(cases) != 1 {
		t.Fatalf("open broken_reference cases = %+v, want one", cases)
	}
	db := openRawDB(t, h.dbPath)
	var actorKind, deviceID string
	if err := db.QueryRow(`SELECT actor_kind, device_id FROM pending_cases WHERE id = ?`,
		string(cases[0].CaseID)).Scan(&actorKind, &deviceID); err != nil {
		t.Fatalf("read opened case actor: %v", err)
	}
	if actorKind != string(domain.ActorMnemora) || deviceID != "mnemora" {
		t.Errorf("opened case actor = %q/%q, want mnemora/mnemora", actorKind, deviceID)
	}

	// The referenced memory now exists: the closure records the core actor too.
	seedMemoryRow(t, h, missing, a.ProjectID, "La memoria referenciada ya existe.", time.Now().UTC())
	if _, err := h.agentStatus(t, StatusRequest{Curate: true, Path: folder}); err != nil {
		t.Fatalf("Status(curate after fix) = %v", err)
	}
	var resolvedKind, resolvedDevice, resolution, reason string
	if err := db.QueryRow(`SELECT resolved_by_actor_kind, resolved_by_device_id, resolution, resolution_reason
		FROM pending_cases WHERE id = ?`, string(cases[0].CaseID)).Scan(&resolvedKind, &resolvedDevice, &resolution, &reason); err != nil {
		t.Fatalf("read closed case actor: %v", err)
	}
	if resolvedKind != string(domain.ActorMnemora) || resolvedDevice != "mnemora" {
		t.Errorf("closure actor = %q/%q, want mnemora/mnemora", resolvedKind, resolvedDevice)
	}
	if resolution != string(domain.CaseResolutionCauseGone) || reason == "" {
		t.Errorf("closure = %q/%q, want cause_gone with a reason", resolution, reason)
	}
}

func containsCaseMemory(cases []PendingCase, memoryID domain.ID) bool {
	for _, c := range cases {
		if c.MemoryID == memoryID {
			return true
		}
	}
	return false
}
