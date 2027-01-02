package app

import (
	"context"
	"errors"
	"reflect"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// saveGlobalTrusted stores a complete memory with scope='global' through the
// trusted client entry point, in a fresh folder. It fails the test when the
// save is refused.
func (h *t5) saveGlobalTrusted(t *testing.T, key, content string) SaveResult {
	t.Helper()
	req := completeSave(key, content, h.folder(t, "global-"+key))
	req.Scope = domain.ScopeGlobal
	res, err := h.trustedSave(t, req)
	if err != nil {
		t.Fatalf("trusted Save(global %s) = %v", key, err)
	}
	return res
}

// confirmationsOf returns the user_confirmations rows of one memory, ordered
// by capture time and insertion, read straight from the database file.
func confirmationsOf(t *testing.T, dbPath string, memoryID domain.ID) []port.ConfirmationRecord {
	t.Helper()
	db := openRawDB(t, dbPath)
	rows, err := db.Query(`SELECT id, memory_id, memory_version, COALESCE(case_id, ''),
		action, person_id, device_id, captured_at
		FROM user_confirmations WHERE memory_id = ? ORDER BY captured_at ASC, rowid ASC`, string(memoryID))
	if err != nil {
		t.Fatalf("read confirmations: %v", err)
	}
	defer rows.Close()
	out := make([]port.ConfirmationRecord, 0)
	for rows.Next() {
		var (
			id, memoryIDValue, action, personID, deviceID, capturedAt string
			memoryVersion                                             int
			caseID                                                    string
		)
		if err := rows.Scan(&id, &memoryIDValue, &memoryVersion, &caseID, &action, &personID, &deviceID, &capturedAt); err != nil {
			t.Fatalf("scan confirmation: %v", err)
		}
		at, err := time.Parse(time.RFC3339Nano, capturedAt)
		if err != nil {
			t.Fatalf("parse captured_at %q: %v", capturedAt, err)
		}
		out = append(out, port.ConfirmationRecord{
			ID:            domain.ID(id),
			MemoryID:      domain.ID(memoryIDValue),
			MemoryVersion: memoryVersion,
			CaseID:        domain.ID(caseID),
			Action:        port.ConfirmationAction(action),
			PersonID:      domain.ID(personID),
			DeviceID:      domain.ID(deviceID),
			CapturedAt:    at,
		})
	}
	if err := rows.Err(); err != nil {
		t.Fatalf("read confirmations: %v", err)
	}
	return out
}

func caseCounts(t *testing.T, dbPath string) (total, open int) {
	t.Helper()
	db := openRawDB(t, dbPath)
	if err := db.QueryRow("SELECT count(*), COALESCE(sum(status = 'open'), 0) FROM pending_cases").Scan(&total, &open); err != nil {
		t.Fatalf("count pending_cases: %v", err)
	}
	return total, open
}

// T08 (§8.1 confirmada, §5, S6): the user saves directly with scope='global'
// through TrustedClientPort. The memory is stored with scope='global', no
// project, its origin project kept as provenance, a confirm_global
// confirmation is recorded for version 1 with person and device, and no
// approval case is opened; another project's global search finds it.
func TestT08TrustedSaveGlobalScopeConfirmsAndIsVisible(t *testing.T) {
	h := newT5(t)
	req := completeSave("t08", "El zafiro de base de datos usa SQLite.", h.folder(t, "notes"))
	req.Scope = domain.ScopeGlobal
	res, err := h.trustedSave(t, req)
	if err != nil {
		t.Fatalf("trusted Save(global) = %v", err)
	}
	if res.MemoryID.IsEmpty() || res.Version != 1 {
		t.Fatalf("result = %+v, want memory at version 1", res)
	}
	if !res.PendingCaseID.IsEmpty() {
		t.Errorf("PendingCaseID = %q, want none: a trusted global save needs no approval", res.PendingCaseID)
	}

	got := h.get(t, res.MemoryID)
	if got.Scope != domain.ScopeGlobal {
		t.Errorf("get Scope = %q, want global", got.Scope)
	}
	if !got.ProjectID.IsEmpty() {
		t.Errorf("get ProjectID = %q, want empty for a global memory", got.ProjectID)
	}
	if got.OriginProjectID.IsEmpty() {
		t.Errorf("get OriginProjectID = %q, want the source project kept as provenance", got.OriginProjectID)
	}
	if got.Version != 1 || got.ProvenanceLevel != domain.ProvenanceSelected || got.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("get = version %d provenance %q authority %q, want 1/selected/user_confirmed",
			got.Version, got.ProvenanceLevel, got.Authority)
	}
	if len(got.OpenCases) != 0 {
		t.Errorf("get OpenCases = %+v, want none", got.OpenCases)
	}

	// The confirm_global row names version 1 with person and device, and it is
	// the only confirmation written.
	rows := confirmationsOf(t, h.dbPath, res.MemoryID)
	if len(rows) != 1 {
		t.Fatalf("user_confirmations = %+v, want exactly one confirm_global", rows)
	}
	row := rows[0]
	if row.Action != port.ActionConfirmGlobal || row.MemoryVersion != 1 ||
		row.PersonID != "person-1" || row.DeviceID != "device-1" || row.CapturedAt.IsZero() {
		t.Errorf("confirmation = %+v, want confirm_global v1 person-1 device-1 with date", row)
	}
	if total, open := caseCounts(t, h.dbPath); total != 0 || open != 0 {
		t.Errorf("pending_cases = %d total / %d open, want none", total, open)
	}
	hist := h.history(t, res.MemoryID)
	if len(hist.Versions) != 1 || !hist.Versions[0].Confirmed {
		t.Errorf("history = %+v, want one confirmed version", hist.Versions)
	}

	// Another project sees the global memory in its global search.
	other := h.saveOne(t, "t08-other", "Otra memoria del otro proyecto sobre girasoles.")
	found, err := h.search(t, SearchRequest{Query: "zafiro", ProjectID: other.ProjectID, ScopeFilter: port.ScopeFilterGlobal})
	if err != nil {
		t.Fatalf("Search(global) = %v", err)
	}
	if len(found.Entries) != 1 || found.Entries[0].MemoryID != res.MemoryID {
		t.Errorf("global search from another project = %+v, want the saved global memory", found.Entries)
	}
	if found.Entries[0].ProvenanceLevel != domain.ProvenanceSelected {
		t.Errorf("search ProvenanceLevel = %q, want selected", found.Entries[0].ProvenanceLevel)
	}
}

// T08 (§5, S5 matriz de actor_kind): the trusted client's update asking for
// scope='global' applies directly with its own confirm_global confirmation and
// no approval case, and the same memory becomes global without a new version
// because scope is not versioned.
func TestE3TrustedUpdateGlobalScopeConfirmsAndOpensNoCase(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved, err := h.agentSave(t, completeSave("trusted-global-update", "El zafiro de base de datos usa SQLite.", folder))
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if saved.PendingCaseID != "" {
		t.Fatalf("fixture PendingCaseID = %q, want none for a semantic memory", saved.PendingCaseID)
	}

	res, err := h.trustedUpdate(t, UpdateRequest{
		IdempotencyKey:  "trusted-global-update-scope",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Scope:           ptr(domain.ScopeGlobal),
	})
	if err != nil {
		t.Fatalf("trusted Update(global) = %v", err)
	}
	if !res.PendingCaseID.IsEmpty() {
		t.Errorf("PendingCaseID = %q, want none: the trusted client confirms the move instead of proposing", res.PendingCaseID)
	}

	after := h.get(t, saved.MemoryID)
	if after.MemoryID != saved.MemoryID || after.Scope != domain.ScopeGlobal || !after.ProjectID.IsEmpty() {
		t.Errorf("memory after update = id %q scope %q project %q, want same id, global and no project",
			after.MemoryID, after.Scope, after.ProjectID)
	}
	if after.OriginProjectID != saved.ProjectID {
		t.Errorf("OriginProjectID = %q, want the source project %q", after.OriginProjectID, saved.ProjectID)
	}
	if after.Version != 1 {
		t.Errorf("Version = %d, want 1: scope is not a versioned field", after.Version)
	}
	if after.ProvenanceLevel != domain.ProvenanceSelected || after.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("provenance/authority = %q/%q, want selected/user_confirmed", after.ProvenanceLevel, after.Authority)
	}
	if len(after.OpenCases) != 0 {
		t.Errorf("OpenCases = %+v, want none: no approval case for a direct global move", after.OpenCases)
	}
	if total, open := caseCounts(t, h.dbPath); total != 0 || open != 0 {
		t.Errorf("pending_cases = %d total / %d open, want none", total, open)
	}

	rows := confirmationsOf(t, h.dbPath, saved.MemoryID)
	if len(rows) != 1 {
		t.Fatalf("user_confirmations = %+v, want exactly one confirm_global", rows)
	}
	if rows[0].Action != port.ActionConfirmGlobal || rows[0].MemoryVersion != 1 ||
		rows[0].PersonID != "person-1" || rows[0].DeviceID != "device-1" {
		t.Errorf("confirmation = %+v, want confirm_global v1 person-1 device-1", rows[0])
	}

	// Another project sees it as global.
	other := h.saveOne(t, "trusted-global-other", "Otra memoria del otro proyecto sobre girasoles.")
	found, err := h.search(t, SearchRequest{Query: "zafiro", ProjectID: other.ProjectID, ScopeFilter: port.ScopeFilterGlobal})
	if err != nil {
		t.Fatalf("Search(global) = %v", err)
	}
	if len(found.Entries) != 1 || found.Entries[0].MemoryID != saved.MemoryID {
		t.Errorf("global search from another project = %+v, want the promoted memory", found.Entries)
	}
}

// T10 (§9.1 confirmada, §5): an agent sending provenance_level selected or
// cited gets forbidden and writes nothing — no memory, no project, no key.
func TestT10AgentSaveSelectedOrCitedIsForbiddenAndWritesNothing(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	for _, level := range []domain.ProvenanceLevel{domain.ProvenanceSelected, domain.ProvenanceCited} {
		t.Run(string(level), func(t *testing.T) {
			req := completeSave("t10-"+string(level), "Decidimos usar SQLite como motor.", folder)
			req.ProvenanceLevel = level
			_, err := h.agentSave(t, req)
			requireCode(t, err, domain.CodeForbidden, "provenance_level")
		})
	}
	assertStoreEmpty(t, h.dbPath)
	assertNoIdempotencyKey(t, h.dbPath, "t10-selected")
	assertNoIdempotencyKey(t, h.dbPath, "t10-cited")
}

// T104 (§5): an agent sending provenance_level selected or cited in update
// gets forbidden and nothing is written: no version, no changed row, no key.
func TestT104AgentUpdateSelectedOrCitedIsForbiddenAndWritesNothing(t *testing.T) {
	h := newT5(t)
	saved := h.saveOne(t, "t104-base", "El motor de base de datos es SQLite.")
	before := tableCounts(t, h.dbPath)
	for _, level := range []domain.ProvenanceLevel{domain.ProvenanceSelected, domain.ProvenanceCited} {
		t.Run(string(level), func(t *testing.T) {
			_, err := h.agentUpdate(t, UpdateRequest{
				IdempotencyKey:  "t104-" + string(level),
				MemoryID:        saved.MemoryID,
				ExpectedVersion: 1,
				Content:         ptr("El motor de base de datos es SQLite 3."),
				ProvenanceLevel: level,
			})
			requireCode(t, err, domain.CodeForbidden, "provenance_level")
		})
	}
	if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, before) {
		t.Errorf("forbidden updates wrote to the store: %v -> %v", before, after)
	}
	assertNoIdempotencyKey(t, h.dbPath, "t104-selected")
	assertNoIdempotencyKey(t, h.dbPath, "t104-cited")
	if got := h.get(t, saved.MemoryID); got.Version != 1 {
		t.Errorf("Version = %d, want 1: a forbidden update creates no version", got.Version)
	}
}

// assertNoIdempotencyKey requires that a rejected write stored no idempotency
// key, so the retry is evaluated again (§15).
func assertNoIdempotencyKey(t *testing.T, dbPath, key string) {
	t.Helper()
	db := openRawDB(t, dbPath)
	var n int
	if err := db.QueryRow("SELECT count(*) FROM idempotency_keys WHERE key = ?", key).Scan(&n); err != nil {
		t.Fatalf("count idempotency key %q: %v", key, err)
	}
	if n != 0 {
		t.Errorf("idempotency_keys has %d row for rejected key %q, want 0", n, key)
	}
}

// T61 (§15, C2): every write records actor_kind, person_id when it exists,
// agent_id when it is an agent and device_id, in save and in update.
func TestT61ActorRecordedInSaveAndUpdate(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")

	byAgent, err := h.agentSave(t, completeSave("t61-agent-save", "El motor de base de datos es SQLite.", folder))
	if err != nil {
		t.Fatalf("agent Save = %v", err)
	}
	byPerson, err := h.trustedSave(t, completeSave("t61-person-save", "La persona prefiere tablas normalizadas.", folder))
	if err != nil {
		t.Fatalf("trusted Save = %v", err)
	}

	agentSaved := h.history(t, byAgent.MemoryID).Versions[0]
	if agentSaved.ActorKind != domain.ActorAgent || agentSaved.AgentID != "agent-1" ||
		agentSaved.DeviceID != "device-1" || agentSaved.PersonID != "" {
		t.Errorf("agent save record = %+v, want actor agent, agent-1, device-1 and no person", agentSaved)
	}
	personSaved := h.history(t, byPerson.MemoryID).Versions[0]
	if personSaved.ActorKind != domain.ActorPerson || personSaved.PersonID != "person-1" ||
		personSaved.DeviceID != "device-1" || personSaved.AgentID != "" {
		t.Errorf("person save record = %+v, want actor person, person-1, device-1 and no agent", personSaved)
	}

	// Updates record the actor of the version they create, for both entries.
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t61-agent-update",
		MemoryID:        byPerson.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("La persona prefiere tablas normalizadas y explicitas."),
	}); err != nil {
		t.Fatalf("agent Update = %v", err)
	}
	if _, err := h.trustedUpdate(t, UpdateRequest{
		IdempotencyKey:  "t61-person-update",
		MemoryID:        byPerson.MemoryID,
		ExpectedVersion: 2,
		Content:         ptr("La persona prefiere tablas normalizadas y explicitas siempre."),
	}); err != nil {
		t.Fatalf("trusted Update = %v", err)
	}
	hist := h.history(t, byPerson.MemoryID)
	if len(hist.Versions) != 3 {
		t.Fatalf("history versions = %d, want 3", len(hist.Versions))
	}
	agentUpdated := hist.Versions[1]
	if agentUpdated.ActorKind != domain.ActorAgent || agentUpdated.AgentID != "agent-1" ||
		agentUpdated.DeviceID != "device-1" || agentUpdated.PersonID != "" {
		t.Errorf("agent update record = %+v, want actor agent, agent-1, device-1 and no person", agentUpdated)
	}
	personUpdated := hist.Versions[2]
	if personUpdated.ActorKind != domain.ActorPerson || personUpdated.PersonID != "person-1" ||
		personUpdated.DeviceID != "device-1" || personUpdated.AgentID != "" {
		t.Errorf("person update record = %+v, want actor person, person-1, device-1 and no agent", personUpdated)
	}
}

// T61b (§3, C2, C5): every user confirmation stores person_id and device_id,
// whichever action writes it.
func TestT61bEveryUserConfirmationStoresPersonAndDevice(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")

	// 1. A save that carries its own confirm_global.
	global := completeSave("t61b-global", "El zafiro de base de datos usa SQLite.", folder)
	global.Scope = domain.ScopeGlobal
	savedGlobal, err := h.trustedSave(t, global)
	if err != nil {
		t.Fatalf("trusted Save(global) = %v", err)
	}

	// 2. A trusted decision carried confirmed at birth, plus 3. a resolution of
	// an unconfirmed decision case.
	saved := h.saveDecision(t, "t61b-decision", "Decidimos usar SQLite como motor.", folder)
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t61b-approve",
		CaseID:           saved.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona lo aprueba",
		ExpectedVersion:  1,
	}); err != nil {
		t.Fatalf("trusted Resolve = %v", err)
	}
	carried := completeSave("t61b-carried", "Decidimos usar Go para el nucleo.", folder)
	carried.MemoryType = domain.MemoryTypeDecision
	carriedByPerson, err := h.trustedSave(t, carried)
	if err != nil {
		t.Fatalf("trusted Save(decision) = %v", err)
	}

	for _, memoryID := range []domain.ID{savedGlobal.MemoryID, saved.MemoryID, carriedByPerson.MemoryID} {
		rows := confirmationsOf(t, h.dbPath, memoryID)
		if len(rows) == 0 {
			t.Errorf("memory %q has no user_confirmations rows", memoryID)
			continue
		}
		for _, row := range rows {
			if row.PersonID != "person-1" || row.DeviceID != "device-1" {
				t.Errorf("confirmation %+v on memory %q does not carry person-1 and device-1", row, memoryID)
			}
		}
	}
}

// T45 (§9.1 confirmada, §5): a cited decision saved by the trusted client is
// pending, opens its approval case and answers authority user_cited; approving
// it through Mnemora's own path keeps the stored origin cited, raises the
// effective level to selected with authority user_confirmed, and history shows
// both the origin and the confirmation.
func TestT45CitedDecisionApprovalKeepsOriginAndRaisesEffectiveLevel(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("t45", "Decidimos usar SQLite como motor.", folder)
	req.MemoryType = domain.MemoryTypeDecision
	req.ProvenanceLevel = domain.ProvenanceCited
	req.Evidence = []EvidenceInput{reportEvidence("el usuario dijo: decidimos usar SQLite como motor")}
	res, err := h.trustedSave(t, req)
	if err != nil {
		t.Fatalf("trusted Save(cited decision) = %v", err)
	}
	if res.ProvenanceLevel != domain.ProvenanceCited || res.Authority != domain.AuthorityUserCited {
		t.Errorf("Save provenance/authority = %q/%q, want cited/user_cited", res.ProvenanceLevel, res.Authority)
	}
	if res.DecisionConfirmation != domain.DecisionPending {
		t.Errorf("Save DecisionConfirmation = %q, want pending", res.DecisionConfirmation)
	}
	if res.PendingCaseID.IsEmpty() {
		t.Fatal("PendingCaseID is empty, want the approval case of the cited decision")
	}
	if rows := confirmationsOf(t, h.dbPath, res.MemoryID); len(rows) != 0 {
		t.Errorf("user_confirmations = %+v, want none: a cited decision is not confirmed at birth", rows)
	}

	got := h.get(t, res.MemoryID)
	if !got.NotConfirmed || len(got.OpenCases) != 1 || got.OpenCases[0].CaseID != res.PendingCaseID {
		t.Errorf("get = not_confirmed %v cases %+v, want the open approval case %q",
			got.NotConfirmed, got.OpenCases, res.PendingCaseID)
	}
	if got.Authority != domain.AuthorityUserCited || got.ProvenanceLevel != domain.ProvenanceCited {
		t.Errorf("get provenance/authority = %q/%q, want cited/user_cited", got.ProvenanceLevel, got.Authority)
	}
	if len(got.Evidence) != 1 || got.Evidence[0].Kind != domain.EvidenceReport ||
		got.Evidence[0].Origin != domain.EvidenceOriginTrustedClient {
		t.Errorf("get Evidence = %+v, want the cited proof stored as report from trusted_client", got.Evidence)
	}

	approved, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t45-approve",
		CaseID:           res.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona lo confirma",
		ExpectedVersion:  1,
	})
	if err != nil {
		t.Fatalf("trusted Resolve = %v", err)
	}
	if approved.ProvenanceLevel != domain.ProvenanceSelected || approved.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("Resolve provenance/authority = %q/%q, want selected/user_confirmed",
			approved.ProvenanceLevel, approved.Authority)
	}
	if approved.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("Resolve DecisionConfirmation = %q, want confirmed", approved.DecisionConfirmation)
	}

	after := h.get(t, res.MemoryID)
	if after.ProvenanceLevel != domain.ProvenanceSelected || after.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("get provenance/authority = %q/%q, want effective selected/user_confirmed",
			after.ProvenanceLevel, after.Authority)
	}
	if after.DecisionConfirmation != domain.DecisionConfirmed || after.NotConfirmed {
		t.Errorf("get DecisionConfirmation = %q not_confirmed %v, want confirmed", after.DecisionConfirmation, after.NotConfirmed)
	}
	if len(after.OpenCases) != 0 {
		t.Errorf("get OpenCases = %+v, want none after approval", after.OpenCases)
	}

	// The stored origin level of the version never changes.
	storedOrigin := storedVersionProvenance(t, h.dbPath, res.MemoryID, 1)
	if storedOrigin != domain.ProvenanceCited {
		t.Errorf("stored version provenance = %q, want cited: approval never rewrites the version", storedOrigin)
	}

	hist := h.history(t, res.MemoryID)
	if len(hist.Versions) != 1 {
		t.Fatalf("history versions = %d, want 1", len(hist.Versions))
	}
	if hist.Versions[0].ProvenanceLevel != domain.ProvenanceCited || !hist.Versions[0].Confirmed {
		t.Errorf("history version = provenance %q confirmed %v, want cited and confirmed",
			hist.Versions[0].ProvenanceLevel, hist.Versions[0].Confirmed)
	}

	// Every confirmation carries person and device (T61b).
	rows := confirmationsOf(t, h.dbPath, res.MemoryID)
	if len(rows) != 1 || rows[0].Action != port.ActionApproveDecision ||
		rows[0].MemoryVersion != 1 || rows[0].PersonID != "person-1" || rows[0].DeviceID != "device-1" {
		t.Errorf("confirmation = %+v, want one approve_decision v1 with person-1 and device-1", rows)
	}
}

func storedVersionProvenance(t *testing.T, dbPath string, memoryID domain.ID, version int) domain.ProvenanceLevel {
	t.Helper()
	db := openRawDB(t, dbPath)
	var origin string
	if err := db.QueryRow(`SELECT provenance_level FROM memory_versions
		WHERE memory_id = ? AND version_number = ?`, string(memoryID), version).Scan(&origin); err != nil {
		t.Fatalf("read stored version provenance: %v", err)
	}
	return domain.ProvenanceLevel(origin)
}

// T54 (C5): a user confirmation on version 1 and then an update by the user
// through TrustedClientPort. Version 2 is new, with origin level selected and
// authority user_confirmed; version 1 keeps its origin and the confirmation of
// version 1 does not move.
func TestT54TrustedUpdateConfirmsNewVersionAndKeepsVersionOneConfirmation(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveDecision(t, "t54", "Decidimos usar SQLite como motor.", folder)
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t54-confirm",
		CaseID:           saved.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona lo aprueba",
		ExpectedVersion:  1,
	}); err != nil {
		t.Fatalf("confirm version 1 = %v", err)
	}
	beforeRows := confirmationsOf(t, h.dbPath, saved.MemoryID)
	if len(beforeRows) != 1 || beforeRows[0].MemoryVersion != 1 {
		t.Fatalf("confirmations after confirming v1 = %+v, want exactly one row on v1", beforeRows)
	}

	res, err := h.trustedUpdate(t, UpdateRequest{
		IdempotencyKey:  "t54-update",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("Decidimos usar SQLite en modo WAL."),
	})
	if err != nil {
		t.Fatalf("trusted Update = %v", err)
	}
	if res.Version != 2 || res.UnchangedVersion {
		t.Fatalf("Update = version %d unchanged %v, want new version 2", res.Version, res.UnchangedVersion)
	}
	if res.ProvenanceLevel != domain.ProvenanceSelected || res.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("Update provenance/authority = %q/%q, want selected/user_confirmed", res.ProvenanceLevel, res.Authority)
	}
	if res.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("Update DecisionConfirmation = %q, want confirmed", res.DecisionConfirmation)
	}
	if !res.PendingCaseID.IsEmpty() {
		t.Errorf("Update PendingCaseID = %q, want none: the trusted path confirms the new version", res.PendingCaseID)
	}

	// Version 2 has origin level selected; version 1 keeps its origin declared.
	hist := h.history(t, saved.MemoryID)
	if len(hist.Versions) != 2 {
		t.Fatalf("history versions = %d, want 2", len(hist.Versions))
	}
	v1, v2 := hist.Versions[0], hist.Versions[1]
	if v1.ProvenanceLevel != domain.ProvenanceDeclared || !v1.Confirmed {
		t.Errorf("version 1 = provenance %q confirmed %v, want declared and confirmed", v1.ProvenanceLevel, v1.Confirmed)
	}
	if v2.ProvenanceLevel != domain.ProvenanceSelected || !v2.Confirmed {
		t.Errorf("version 2 = provenance %q confirmed %v, want selected and confirmed", v2.ProvenanceLevel, v2.Confirmed)
	}
	if storedVersionProvenance(t, h.dbPath, saved.MemoryID, 1) != domain.ProvenanceDeclared ||
		storedVersionProvenance(t, h.dbPath, saved.MemoryID, 2) != domain.ProvenanceSelected {
		t.Errorf("stored origins = v1 %q v2 %q, want declared and selected",
			storedVersionProvenance(t, h.dbPath, saved.MemoryID, 1),
			storedVersionProvenance(t, h.dbPath, saved.MemoryID, 2))
	}

	// The confirmation of version 1 stays on version 1 and a new one names
	// version 2: the first row is unchanged.
	afterRows := confirmationsOf(t, h.dbPath, saved.MemoryID)
	if len(afterRows) != 2 {
		t.Fatalf("confirmations after update = %+v, want two rows", afterRows)
	}
	if afterRows[0].MemoryVersion != 1 || afterRows[0].Action != beforeRows[0].Action ||
		afterRows[0].PersonID != beforeRows[0].PersonID || afterRows[0].DeviceID != beforeRows[0].DeviceID ||
		!afterRows[0].CapturedAt.Equal(beforeRows[0].CapturedAt) {
		t.Errorf("version 1 confirmation moved: %+v -> %+v", beforeRows[0], afterRows[0])
	}
	if afterRows[1].MemoryVersion != 2 || afterRows[1].PersonID != "person-1" || afterRows[1].DeviceID != "device-1" {
		t.Errorf("version 2 confirmation = %+v, want a row on version 2 with person-1 and device-1", afterRows[1])
	}

	got := h.get(t, saved.MemoryID)
	if got.Version != 2 || got.ProvenanceLevel != domain.ProvenanceSelected ||
		got.Authority != domain.AuthorityUserConfirmed || got.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("get = version %d provenance %q authority %q decision %q, want 2/selected/user_confirmed/confirmed",
			got.Version, got.ProvenanceLevel, got.Authority, got.DecisionConfirmation)
	}
	if len(got.OpenCases) != 0 {
		t.Errorf("get OpenCases = %+v, want none", got.OpenCases)
	}
}

// §5, §15: widening the closed set so the core can absorb an
// unconfirmed_decision case with cause_gone never lets a client close an
// approval case with that resolution: an agent is forbidden as always, the
// person gets invalid_input on resolution, and the case stays open.
func TestE3ClientCannotCloseApprovalCaseWithCauseGone(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveDecision(t, "cause-gone-client", "Decidimos usar SQLite como motor.", folder)
	req := ResolveRequest{
		IdempotencyKey:   "cause-gone-client-resolve",
		CaseID:           saved.PendingCaseID,
		Resolution:       domain.CaseResolutionCauseGone,
		ResolutionReason: "ya no aplica",
		ExpectedVersion:  1,
	}
	_, err := h.agentResolve(t, req)
	requireCode(t, err, domain.CodeForbidden, "case_id")
	req.IdempotencyKey = "cause-gone-client-resolve-person"
	_, err = h.trustedResolve(t, req)
	requireCode(t, err, domain.CodeInvalidInput, "resolution")
	got := h.get(t, saved.MemoryID)
	if got.DecisionConfirmation != domain.DecisionPending || len(got.OpenCases) != 1 ||
		got.OpenCases[0].CaseID != saved.PendingCaseID {
		t.Errorf("case after refused resolve = decision %q cases %+v, want pending and the case still open",
			got.DecisionConfirmation, got.OpenCases)
	}
}

// T58 (C11, §11, §5): a trusted-client save whose content is an exact duplicate
// of an existing memory creates no memory: it returns duplicate_of and records
// the confirmation on the existing memory and version — approve_decision for a
// decision, approve_memory otherwise.
func TestT58TrustedDuplicateSaveConfirmsExistingMemory(t *testing.T) {
	t.Run("non-decision", func(t *testing.T) {
		h := newT5(t)
		folder := h.folder(t, "notes")
		first, err := h.agentSave(t, completeSave("t58-memory", "El motor de base de datos usa SQLite.", folder))
		if err != nil {
			t.Fatalf("Save first = %v", err)
		}
		dupReq := completeSave("t58-memory-dup", "  el MOTOR de base de datos usa sqlite. ", folder)
		dup, err := h.trustedSave(t, dupReq)
		if err != nil {
			t.Fatalf("trusted Save(duplicate) = %v", err)
		}
		if dup.DuplicateOf != first.MemoryID || !dup.MemoryID.IsEmpty() {
			t.Errorf("duplicate = %+v, want duplicate_of %q and no new memory", dup, first.MemoryID)
		}
		if countRows(t, openRawDB(t, h.dbPath), "memories") != 1 {
			t.Errorf("memories = %d, want 1", countRows(t, openRawDB(t, h.dbPath), "memories"))
		}
		rows := confirmationsOf(t, h.dbPath, first.MemoryID)
		if len(rows) != 1 || rows[0].Action != port.ActionApproveMemory || rows[0].MemoryVersion != 1 {
			t.Fatalf("confirmations = %+v, want one approve_memory on version 1", rows)
		}
		if rows[0].PersonID != "person-1" || rows[0].DeviceID != "device-1" {
			t.Errorf("confirmation = %+v, want person-1 and device-1", rows[0])
		}
		got := h.get(t, first.MemoryID)
		if got.Version != 1 || got.ProvenanceLevel != domain.ProvenanceSelected ||
			got.Authority != domain.AuthorityUserConfirmed {
			t.Errorf("get = version %d provenance %q authority %q, want 1/selected/user_confirmed",
				got.Version, got.ProvenanceLevel, got.Authority)
		}
	})

	t.Run("decision", func(t *testing.T) {
		h := newT5(t)
		folder := h.folder(t, "notes")
		saved := h.saveDecision(t, "t58-decision", "Decidimos usar SQLite como motor.", folder)
		if saved.PendingCaseID.IsEmpty() {
			t.Fatalf("fixture PendingCaseID is empty, want the open unconfirmed_decision case")
		}
		dupReq := completeSave("t58-decision-dup", "  decidimos USAR sqlite como motor. ", folder)
		dupReq.MemoryType = domain.MemoryTypeDecision
		dup, err := h.trustedSave(t, dupReq)
		if err != nil {
			t.Fatalf("trusted Save(duplicate decision) = %v", err)
		}
		if dup.DuplicateOf != saved.MemoryID || !dup.MemoryID.IsEmpty() {
			t.Errorf("duplicate = %+v, want duplicate_of %q and no new memory", dup, saved.MemoryID)
		}
		rows := confirmationsOf(t, h.dbPath, saved.MemoryID)
		if len(rows) != 1 || rows[0].Action != port.ActionApproveDecision || rows[0].MemoryVersion != 1 {
			t.Fatalf("confirmations = %+v, want one approve_decision on version 1", rows)
		}
		if rows[0].PersonID != "person-1" || rows[0].DeviceID != "device-1" {
			t.Errorf("confirmation = %+v, want person-1 and device-1", rows[0])
		}

		// The open unconfirmed_decision case is absorbed: the cause is gone
		// because the user confirmed that exact version, so the case closes
		// with resolution='cause_gone' and records the core actor, a stable
		// reason and the closure date (§3, §5, §13).
		got := h.get(t, saved.MemoryID)
		if got.Version != 1 || got.ProvenanceLevel != domain.ProvenanceSelected ||
			got.Authority != domain.AuthorityUserConfirmed {
			t.Errorf("get = version %d provenance %q authority %q, want 1/selected/user_confirmed",
				got.Version, got.ProvenanceLevel, got.Authority)
		}
		if got.DecisionConfirmation != domain.DecisionConfirmed {
			t.Errorf("get DecisionConfirmation = %q, want confirmed", got.DecisionConfirmation)
		}
		if got.NotConfirmed {
			t.Error("get NotConfirmed = true, want false after the confirmation")
		}
		if len(got.OpenCases) != 0 {
			t.Errorf("get OpenCases = %+v, want none: the unconfirmed_decision case is absorbed", got.OpenCases)
		}
		if total, open := caseCounts(t, h.dbPath); total != 1 || open != 0 {
			t.Errorf("pending_cases = %d total / %d open, want 1 closed and none open", total, open)
		}
		hist := h.history(t, saved.MemoryID)
		if len(hist.Cases) != 1 {
			t.Fatalf("history Cases = %+v, want the absorbed case", hist.Cases)
		}
		closed := hist.Cases[0]
		if closed.CaseID != saved.PendingCaseID || closed.Status != domain.CaseStatusClosed ||
			closed.Resolution != domain.CaseResolutionCauseGone {
			t.Errorf("closed case = %+v, want case %q closed with cause_gone", closed, saved.PendingCaseID)
		}
		if closed.ResolutionReason == "" {
			t.Error("closed case resolution_reason is empty, want the stable reason code")
		}
		if closed.ResolvedBy.Kind != domain.ActorMnemora || closed.ResolvedBy.DeviceID == "" {
			t.Errorf("closed case ResolvedBy = %+v, want the core actor mnemora with its device", closed.ResolvedBy)
		}
		if closed.ResolvedAt == nil || closed.ResolvedAt.IsZero() {
			t.Error("closed case ResolvedAt is missing")
		}
		pending, err := h.trustedPending(t, PendingRequest{ProjectID: saved.ProjectID})
		if err != nil {
			t.Fatalf("Pending = %v", err)
		}
		if len(pending.Cases) != 0 {
			t.Errorf("Pending = %+v, want no open case after the absorption", pending.Cases)
		}
	})
}

// T141 (§9.1 confirmada, §5, D-E3-4): the trusted client saves a choice made
// in another tool's question. It is stored cited with its proof as a report
// from trusted_client, decision_confirmation pending, an approval case open and
// authority user_cited; Mnemora's own confirmation confirms that version, so
// operations answer the effective level selected while the origin stays cited.
func TestT141TrustedChoiceFromAnotherToolIsCitedUntilConfirmed(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("t141", "Decidimos usar SQLite como motor.", folder)
	req.MemoryType = domain.MemoryTypeDecision
	req.ProvenanceLevel = domain.ProvenanceCited
	req.Evidence = []EvidenceInput{reportEvidence("pregunta de otra herramienta: eleccion del usuario = SQLite")}
	res, err := h.trustedSave(t, req)
	if err != nil {
		t.Fatalf("trusted Save = %v", err)
	}
	if res.ProvenanceLevel != domain.ProvenanceCited || res.Authority != domain.AuthorityUserCited {
		t.Errorf("Save provenance/authority = %q/%q, want cited/user_cited", res.ProvenanceLevel, res.Authority)
	}
	if res.DecisionConfirmation != domain.DecisionPending {
		t.Errorf("Save DecisionConfirmation = %q, want pending", res.DecisionConfirmation)
	}
	if res.PendingCaseID.IsEmpty() {
		t.Fatal("PendingCaseID is empty, want the approval case")
	}

	got := h.get(t, res.MemoryID)
	if got.Authority != domain.AuthorityUserCited || got.ProvenanceLevel != domain.ProvenanceCited ||
		!got.NotConfirmed {
		t.Errorf("get = provenance %q authority %q not_confirmed %v, want cited/user_cited/true",
			got.ProvenanceLevel, got.Authority, got.NotConfirmed)
	}
	if len(got.OpenCases) != 1 || got.OpenCases[0].CauseCode != domain.CaseCauseUnconfirmedDecision {
		t.Errorf("get OpenCases = %+v, want one unconfirmed_decision case", got.OpenCases)
	}
	if len(got.Evidence) != 1 || got.Evidence[0].Kind != domain.EvidenceReport ||
		got.Evidence[0].Origin != domain.EvidenceOriginTrustedClient {
		t.Errorf("get Evidence = %+v, want the proof as report from trusted_client (D-E3-4)", got.Evidence)
	}

	approved, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t141-approve",
		CaseID:           res.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona lo confirma",
		ExpectedVersion:  1,
	})
	if err != nil {
		t.Fatalf("trusted Resolve = %v", err)
	}
	if approved.ProvenanceLevel != domain.ProvenanceSelected || approved.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("Resolve provenance/authority = %q/%q, want selected/user_confirmed",
			approved.ProvenanceLevel, approved.Authority)
	}
	after := h.get(t, res.MemoryID)
	if after.ProvenanceLevel != domain.ProvenanceSelected || after.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("get after approval = %q/%q, want selected/user_confirmed", after.ProvenanceLevel, after.Authority)
	}
	if storedVersionProvenance(t, h.dbPath, res.MemoryID, 1) != domain.ProvenanceCited {
		t.Errorf("stored origin = %q, want cited: the origin level never changes",
			storedVersionProvenance(t, h.dbPath, res.MemoryID, 1))
	}
}

// S2 (§3, §15): a trusted-client write is one atomic transaction: a failure
// while writing the confirmation rolls back the memory, its version and the
// idempotency key of a trusted save, and the version, the memory state and the
// case move of a trusted update.
func TestE3TrustedConfirmationIsAtomicWithTheWrite(t *testing.T) {
	t.Run("save", func(t *testing.T) {
		h := newT5(t)
		folder := h.folder(t, "notes")
		entry := NewTrustedClientEntry(Dependencies{
			Store:     &sqliteFailingStore{store: h.store, failOn: "PutConfirmation"},
			Inspector: h.deps.Inspector, Clock: h.deps.Clock, IDs: h.deps.IDs,
			Detector: h.deps.Detector, SchemaVersion: h.deps.SchemaVersion,
		})
		_, err := entry.Save(context.Background(), SaveRequest{
			Actor: personActor(), IdempotencyKey: "trusted-atomic-save",
			Content: "Decidimos usar SQLite como motor.", Source: "agent",
			Scope: domain.ScopeProject, Path: folder,
			MemoryType: domain.MemoryTypeDecision, RetrievalCue: "cue", Relevance: "rel",
			EpistemicStatus: domain.EpistemicObservation,
		})
		if !errors.Is(err, errInjected) {
			t.Fatalf("trusted Save = %v, want the injected failure", err)
		}
		assertStoreEmpty(t, h.dbPath)
		assertNoIdempotencyKey(t, h.dbPath, "trusted-atomic-save")
	})

	t.Run("update", func(t *testing.T) {
		h := newT5(t)
		saved := h.saveOne(t, "trusted-atomic-base", "El motor de base de datos es SQLite.")
		before := tableCounts(t, h.dbPath)
		entry := NewTrustedClientEntry(Dependencies{
			Store:     &sqliteFailingStore{store: h.store, failOn: "PutConfirmation"},
			Inspector: h.deps.Inspector, Clock: h.deps.Clock, IDs: h.deps.IDs,
			Detector: h.deps.Detector, SchemaVersion: h.deps.SchemaVersion,
		})
		_, err := entry.Update(context.Background(), UpdateRequest{
			Actor: personActor(), IdempotencyKey: "trusted-atomic-update",
			MemoryID: saved.MemoryID, ExpectedVersion: 1,
			Content: ptr("El motor de base de datos es SQLite 3."),
		})
		if !errors.Is(err, errInjected) {
			t.Fatalf("trusted Update = %v, want the injected failure", err)
		}
		if after := tableCounts(t, h.dbPath); !equalCounts(after, before) {
			t.Errorf("failed trusted update changed the store: %v -> %v", before, after)
		}
		if got := h.get(t, saved.MemoryID); got.Version != 1 {
			t.Errorf("Version = %d, want 1 after a rolled back trusted update", got.Version)
		}
	})
}

// S2: a trusted-client save of a complete decision carries its confirmation at
// birth: it is stored confirmed with origin selected and authority
// user_confirmed, and opens no unconfirmed_decision case.
func TestE3TrustedSaveDecisionIsConfirmedAtBirth(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("trusted-decision", "Decidimos usar SQLite como motor.", folder)
	req.MemoryType = domain.MemoryTypeDecision
	res, err := h.trustedSave(t, req)
	if err != nil {
		t.Fatalf("trusted Save(decision) = %v", err)
	}
	if res.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("DecisionConfirmation = %q, want confirmed", res.DecisionConfirmation)
	}
	if res.ProvenanceLevel != domain.ProvenanceSelected || res.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("provenance/authority = %q/%q, want selected/user_confirmed", res.ProvenanceLevel, res.Authority)
	}
	if !res.PendingCaseID.IsEmpty() {
		t.Errorf("PendingCaseID = %q, want none: a confirmed decision opens no case", res.PendingCaseID)
	}
	got := h.get(t, res.MemoryID)
	if got.DecisionConfirmation != domain.DecisionConfirmed || got.NotConfirmed {
		t.Errorf("get = decision %q not_confirmed %v, want confirmed", got.DecisionConfirmation, got.NotConfirmed)
	}
	if len(got.OpenCases) != 0 {
		t.Errorf("get OpenCases = %+v, want none", got.OpenCases)
	}
	if total, open := caseCounts(t, h.dbPath); total != 0 || open != 0 {
		t.Errorf("pending_cases = %d total / %d open, want none", total, open)
	}
	rows := confirmationsOf(t, h.dbPath, res.MemoryID)
	if len(rows) != 1 || rows[0].Action != port.ActionApproveDecision || rows[0].MemoryVersion != 1 {
		t.Fatalf("confirmations = %+v, want one approve_decision on version 1", rows)
	}
	if rows[0].PersonID != "person-1" || rows[0].DeviceID != "device-1" {
		t.Errorf("confirmation = %+v, want person-1 and device-1", rows[0])
	}
	if storedVersionProvenance(t, h.dbPath, res.MemoryID, 1) != domain.ProvenanceSelected {
		t.Errorf("stored origin = %q, want selected",
			storedVersionProvenance(t, h.dbPath, res.MemoryID, 1))
	}
}

// S2 (§4, §5): a trusted-client update that completes a preliminary decision
// carries its confirmation with the new version: the memory becomes active and
// confirmed with origin selected and authority user_confirmed, and opens no
// approval case for the new version.
func TestE3TrustedUpdateCompletingPreliminaryDecisionConfirmsNewVersion(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("trusted-prelim", "Decidimos usar SQLite como motor.", folder)
	req.MemoryType = domain.MemoryTypeDecision
	req.Relevance = ""
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if saved.Status != domain.StatusPreliminary {
		t.Fatalf("saved Status = %q, want preliminary", saved.Status)
	}
	if !saved.PendingCaseID.IsEmpty() {
		t.Fatalf("PendingCaseID = %q, want none for a preliminary decision", saved.PendingCaseID)
	}

	res, err := h.trustedUpdate(t, UpdateRequest{
		IdempotencyKey:  "trusted-prelim-complete",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Relevance:       ptr("guia las decisiones del proyecto"),
	})
	if err != nil {
		t.Fatalf("trusted Update = %v", err)
	}
	if res.Status != domain.StatusActive || res.Version != 2 {
		t.Errorf("Update = status %q version %d, want active version 2", res.Status, res.Version)
	}
	if res.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("DecisionConfirmation = %q, want confirmed", res.DecisionConfirmation)
	}
	if res.ProvenanceLevel != domain.ProvenanceSelected || res.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("provenance/authority = %q/%q, want selected/user_confirmed", res.ProvenanceLevel, res.Authority)
	}
	if !res.PendingCaseID.IsEmpty() {
		t.Errorf("PendingCaseID = %q, want none: the trusted path confirms the new version", res.PendingCaseID)
	}
	got := h.get(t, saved.MemoryID)
	if got.Status != domain.StatusActive || got.DecisionConfirmation != domain.DecisionConfirmed || got.NotConfirmed {
		t.Errorf("get = status %q decision %q not_confirmed %v, want active/confirmed/false",
			got.Status, got.DecisionConfirmation, got.NotConfirmed)
	}
	if len(got.OpenCases) != 0 {
		t.Errorf("get OpenCases = %+v, want none", got.OpenCases)
	}
	// The incomplete_memory case of the preliminary memory closed with
	// cause_gone on completion; no approval case was opened for the confirmed
	// version.
	if total, open := caseCounts(t, h.dbPath); total != 1 || open != 0 {
		t.Errorf("pending_cases = %d total / %d open, want the closed incomplete_memory case only", total, open)
	}
	rows := confirmationsOf(t, h.dbPath, saved.MemoryID)
	if len(rows) != 1 || rows[0].Action != port.ActionApproveDecision || rows[0].MemoryVersion != 2 {
		t.Fatalf("confirmations = %+v, want one approve_decision on version 2", rows)
	}
	if rows[0].PersonID != "person-1" || rows[0].DeviceID != "device-1" {
		t.Errorf("confirmation = %+v, want person-1 and device-1", rows[0])
	}
}

// TS5 (§15, §5): a trusted-client save naming provenance_level='selected' is
// accepted as input only on that path: the version stores origin selected and
// answers selected/user_confirmed. The same request from the agent entry point
// is forbidden.
func TestE3TrustedSaveSelectedIsAcceptedOnlyOnTrustedPath(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("trusted-selected", "El motor de base de datos es SQLite.", folder)
	req.ProvenanceLevel = domain.ProvenanceSelected
	res, err := h.trustedSave(t, req)
	if err != nil {
		t.Fatalf("trusted Save(selected) = %v", err)
	}
	if res.ProvenanceLevel != domain.ProvenanceSelected || res.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("Save provenance/authority = %q/%q, want selected/user_confirmed", res.ProvenanceLevel, res.Authority)
	}
	if storedVersionProvenance(t, h.dbPath, res.MemoryID, 1) != domain.ProvenanceSelected {
		t.Errorf("stored origin = %q, want selected", storedVersionProvenance(t, h.dbPath, res.MemoryID, 1))
	}

	// `cited` is accepted on the trusted path too, but never confirmed.
	citedReq := completeSave("trusted-cited", "La persona cito una preferencia.", folder)
	citedReq.ProvenanceLevel = domain.ProvenanceCited
	citedRes, err := h.trustedSave(t, citedReq)
	if err != nil {
		t.Fatalf("trusted Save(cited) = %v", err)
	}
	if citedRes.ProvenanceLevel != domain.ProvenanceCited || citedRes.Authority != domain.AuthorityUserCited {
		t.Errorf("Save provenance/authority = %q/%q, want cited/user_cited", citedRes.ProvenanceLevel, citedRes.Authority)
	}

	// The same selected save through the agent entry point is forbidden.
	agentReq := completeSave("agent-selected", "El motor de base de datos es SQLite.", h.folder(t, "other"))
	agentReq.ProvenanceLevel = domain.ProvenanceSelected
	_, err = h.agentSave(t, agentReq)
	requireCode(t, err, domain.CodeForbidden, "provenance_level")
}

// R1-001 (§3, §5, T80): adding evidence never creates a version and never
// strips the confirmation of the current version. An agent adding evidence to
// a selected/confirmed memory must take the unchanged-version path: no new
// version, provenance and authority untouched, decision still confirmed and no
// unconfirmed_decision case opened, while the evidence is stored.
func TestE3AgentEvidenceOnlyUpdateKeepsSelectedConfirmation(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("r1-confirmed", "Decidimos usar SQLite como motor.", folder)
	req.MemoryType = domain.MemoryTypeDecision
	saved, err := h.trustedSave(t, req)
	if err != nil {
		t.Fatalf("trusted Save = %v", err)
	}
	before := h.get(t, saved.MemoryID)
	if before.ProvenanceLevel != domain.ProvenanceSelected || before.Authority != domain.AuthorityUserConfirmed ||
		before.DecisionConfirmation != domain.DecisionConfirmed || before.Version != 1 {
		t.Fatalf("fixture = version %d provenance %q authority %q decision %q, want 1/selected/user_confirmed/confirmed",
			before.Version, before.ProvenanceLevel, before.Authority, before.DecisionConfirmation)
	}
	confirmationsBefore := len(confirmationsOf(t, h.dbPath, saved.MemoryID))
	totalCasesBefore, openCasesBefore := caseCounts(t, h.dbPath)

	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "r1-agent-evidence",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Evidence:        []EvidenceInput{reportEvidence("informe adicional del agente")},
	})
	if err != nil {
		t.Fatalf("agent Update(evidence only) = %v", err)
	}
	if !res.UnchangedVersion || res.Version != 1 {
		t.Errorf("Update = version %d unchanged %v, want unchanged version 1: evidence creates no version",
			res.Version, res.UnchangedVersion)
	}
	if res.ProvenanceLevel != domain.ProvenanceSelected || res.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("Update provenance/authority = %q/%q, want selected/user_confirmed",
			res.ProvenanceLevel, res.Authority)
	}
	if res.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("Update DecisionConfirmation = %q, want confirmed", res.DecisionConfirmation)
	}
	if !res.PendingCaseID.IsEmpty() {
		t.Errorf("Update PendingCaseID = %q, want none: no case for an evidence-only update", res.PendingCaseID)
	}

	got := h.get(t, saved.MemoryID)
	if got.Version != 1 {
		t.Errorf("get Version = %d, want 1", got.Version)
	}
	if got.ProvenanceLevel != domain.ProvenanceSelected || got.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("get provenance/authority = %q/%q, want selected/user_confirmed",
			got.ProvenanceLevel, got.Authority)
	}
	if got.DecisionConfirmation != domain.DecisionConfirmed || got.NotConfirmed {
		t.Errorf("get DecisionConfirmation = %q not_confirmed %v, want confirmed",
			got.DecisionConfirmation, got.NotConfirmed)
	}
	if len(got.OpenCases) != 0 {
		t.Errorf("get OpenCases = %+v, want none", got.OpenCases)
	}
	if len(got.Evidence) != 1 || got.Evidence[0].AddedAtVersion != 1 ||
		got.Evidence[0].Kind != domain.EvidenceReport || got.Evidence[0].Origin != domain.EvidenceOriginAgent {
		t.Errorf("get Evidence = %+v, want one report from the agent at version 1", got.Evidence)
	}
	if after := len(confirmationsOf(t, h.dbPath, saved.MemoryID)); after != confirmationsBefore {
		t.Errorf("user_confirmations = %d rows, want %d: an evidence-only update writes no confirmation",
			after, confirmationsBefore)
	}
	if total, open := caseCounts(t, h.dbPath); total != totalCasesBefore || open != openCasesBefore {
		t.Errorf("pending_cases = %d total / %d open, want %d/%d unchanged",
			total, open, totalCasesBefore, openCasesBefore)
	}
	hist := h.history(t, saved.MemoryID)
	if len(hist.Versions) != 1 || hist.Versions[0].ProvenanceLevel != domain.ProvenanceSelected ||
		!hist.Versions[0].Confirmed {
		t.Errorf("history = %+v, want one version with origin selected and confirmed", hist.Versions)
	}
}
