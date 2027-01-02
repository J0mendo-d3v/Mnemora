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

func (h *t5) agentLink(t *testing.T, req LinkRequest) (LinkResult, error) {
	t.Helper()
	if req.Actor == (domain.Actor{}) {
		req.Actor = agentActor()
	}
	return h.agent.Link(context.Background(), req)
}

func (h *t5) trustedLink(t *testing.T, req LinkRequest) (LinkResult, error) {
	t.Helper()
	if req.Actor == (domain.Actor{}) {
		req.Actor = personActor()
	}
	return h.trusted.Link(context.Background(), req)
}

// fullStoreCounts counts every table a write can touch, including the E3
// tables, so "nothing written" is checked on the whole store.
func fullStoreCounts(t *testing.T, dbPath string) map[string]int {
	t.Helper()
	counts := tableCounts(t, dbPath)
	db := openRawDB(t, dbPath)
	for _, table := range []string{"pending_cases", "relations", "evidence"} {
		counts[table] = countRows(t, db, table)
	}
	return counts
}

func contradictionOpenCount(t *testing.T, dbPath string) int {
	t.Helper()
	db := openRawDB(t, dbPath)
	var n int
	if err := db.QueryRow("SELECT count(*) FROM pending_cases WHERE kind = 'contradiction' AND status = 'open'").Scan(&n); err != nil {
		t.Fatalf("count open contradiction cases: %v", err)
	}
	return n
}

func pendingContradictions(t *testing.T, h *t5, projectID domain.ID) []PendingCase {
	t.Helper()
	res, err := h.agentPending(t, PendingRequest{ProjectID: projectID, Kind: domain.CaseKindContradiction})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	return res.Cases
}

// memoryState is the part of a memory a contradiction link must never change.
type memoryState struct {
	Version              int
	Content              string
	Source               string
	Status               domain.Status
	ProvenanceLevel      domain.ProvenanceLevel
	Authority            domain.Authority
	DecisionConfirmation domain.DecisionConfirmation
	UpdatedAt            time.Time
}

func stateOf(got GetResult) memoryState {
	return memoryState{
		Version:              got.Version,
		Content:              got.Content,
		Source:               got.Source,
		Status:               got.Status,
		ProvenanceLevel:      got.ProvenanceLevel,
		Authority:            got.Authority,
		DecisionConfirmation: got.DecisionConfirmation,
		UpdatedAt:            got.UpdatedAt,
	}
}

func searchEntry(t *testing.T, res SearchResult, id domain.ID) SearchResultEntry {
	t.Helper()
	for _, entry := range res.Entries {
		if entry.MemoryID == id {
			return entry
		}
	}
	t.Fatalf("search entries %v do not contain %q", searchEntryIDs(res), id)
	return SearchResultEntry{}
}

func hasContradiction(entry SearchResultEntry, caseID, first, second domain.ID, reason string) bool {
	for _, label := range entry.Contradictions {
		if label.CaseID == caseID && label.Reason == reason &&
			((label.MemoryID == first && label.SecondMemoryID == second) ||
				(label.MemoryID == second && label.SecondMemoryID == first)) {
			return true
		}
	}
	return false
}

func hasRelationView(views []RelationView, relationType domain.RelationType, from, to domain.ID) bool {
	for _, view := range views {
		if view.RelationType == relationType &&
			((view.FromMemoryID == from && view.ToMemoryID == to) ||
				(view.FromMemoryID == to && view.ToMemoryID == from)) {
			return true
		}
	}
	return false
}

// T85 (§5): a client links two unconfirmed memories with relation_type
// contradicts and a reason. The relation and exactly one open contradiction
// case for the unordered pair are created; both memories stay unchanged; get,
// search and pending show the contradiction with the pair and the reason.
func TestT85LinkContradictsCreatesRelationCaseAndLabels(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	first := h.saveSearch(t, "t85-first", "El motor de base de datos es SQLite.", folder)
	second := h.saveSearch(t, "t85-second", "El motor de base de datos no es SQLite.", folder)
	if first.ProjectID != second.ProjectID {
		t.Fatal("the two memories must share a project")
	}
	beforeFirst := stateOf(h.get(t, first.MemoryID))
	beforeSecond := stateOf(h.get(t, second.MemoryID))
	before := fullStoreCounts(t, h.dbPath)

	res, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t85-link",
		FromMemoryID:   first.MemoryID,
		ToMemoryID:     second.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "una dice que si y la otra que no",
	})
	if err != nil {
		t.Fatalf("Link = %v", err)
	}
	if res.RelationID.IsEmpty() || res.CaseID.IsEmpty() {
		t.Fatalf("Link result = %+v, want a relation id and a case id", res)
	}

	after := fullStoreCounts(t, h.dbPath)
	if after["relations"] != before["relations"]+1 {
		t.Errorf("relations = %d, want %d", after["relations"], before["relations"]+1)
	}
	if after["pending_cases"] != before["pending_cases"]+1 {
		t.Errorf("pending_cases = %d, want %d", after["pending_cases"], before["pending_cases"]+1)
	}
	if got := contradictionOpenCount(t, h.dbPath); got != 1 {
		t.Errorf("open contradiction cases = %d, want 1", got)
	}

	// Both memories are exactly as they were.
	if got := stateOf(h.get(t, first.MemoryID)); !reflect.DeepEqual(got, beforeFirst) {
		t.Errorf("first memory changed by link: %+v -> %+v", beforeFirst, got)
	}
	if got := stateOf(h.get(t, second.MemoryID)); !reflect.DeepEqual(got, beforeSecond) {
		t.Errorf("second memory changed by link: %+v -> %+v", beforeSecond, got)
	}

	// pending lists the one case with both memory ids and the reason.
	pending := pendingContradictions(t, h, first.ProjectID)
	if len(pending) != 1 {
		t.Fatalf("Pending contradictions = %+v, want one case", pending)
	}
	c := pending[0]
	if c.CaseID != res.CaseID || c.Kind != domain.CaseKindContradiction ||
		c.CauseCode != domain.CaseCauseContradiction {
		t.Errorf("pending case = %+v, want contradiction case %q", c, res.CaseID)
	}
	if !((c.MemoryID == first.MemoryID && c.SecondMemoryID == second.MemoryID) ||
		(c.MemoryID == second.MemoryID && c.SecondMemoryID == first.MemoryID)) {
		t.Errorf("pending pair = (%q, %q), want the two memories", c.MemoryID, c.SecondMemoryID)
	}
	if c.Reason != "una dice que si y la otra que no" {
		t.Errorf("pending reason = %q", c.Reason)
	}

	// get shows the open case, the contradiction label with pair and reason,
	// and the relation on both sides.
	for _, id := range []domain.ID{first.MemoryID, second.MemoryID} {
		got := h.get(t, id)
		if len(got.OpenCases) != 1 || got.OpenCases[0].CaseID != res.CaseID ||
			got.OpenCases[0].Kind != domain.CaseKindContradiction {
			t.Errorf("get(%q) OpenCases = %+v, want the contradiction case", id, got.OpenCases)
		}
		if len(got.Contradictions) != 1 {
			t.Fatalf("get(%q) Contradictions = %+v, want one label", id, got.Contradictions)
		}
		label := got.Contradictions[0]
		if label.CaseID != res.CaseID || label.Reason != "una dice que si y la otra que no" ||
			!((label.MemoryID == first.MemoryID && label.SecondMemoryID == second.MemoryID) ||
				(label.MemoryID == second.MemoryID && label.SecondMemoryID == first.MemoryID)) {
			t.Errorf("get(%q) contradiction label = %+v", id, label)
		}
		if !hasRelationView(got.Relations, domain.RelationTypeContradicts, first.MemoryID, second.MemoryID) {
			t.Errorf("get(%q) Relations = %+v, want the contradicts relation", id, got.Relations)
		}
	}

	// search shows the label with the pair and the reason on both entries.
	found, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: first.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	for _, id := range []domain.ID{first.MemoryID, second.MemoryID} {
		entry := searchEntry(t, found, id)
		if !hasContradiction(entry, res.CaseID, first.MemoryID, second.MemoryID, "una dice que si y la otra que no") {
			t.Errorf("search entry %q Contradictions = %+v, want the label", id, entry.Contradictions)
		}
	}

	// history of both memories shows the open case.
	for _, id := range []domain.ID{first.MemoryID, second.MemoryID} {
		hist := h.history(t, id)
		if len(hist.Cases) != 1 || hist.Cases[0].CaseID != res.CaseID ||
			hist.Cases[0].Status != domain.CaseStatusOpen || hist.Cases[0].Kind != domain.CaseKindContradiction {
			t.Errorf("history(%q) Cases = %+v, want the open contradiction case", id, hist.Cases)
		}
	}

	// The relation row and the case row carry the actor that linked them.
	db := openRawDB(t, h.dbPath)
	var relType, actorKind, agentID, caseKind, cause, projectID, reason string
	if err := db.QueryRow(`SELECT relation_type, actor_kind, agent_id FROM relations WHERE id = ?`,
		string(res.RelationID)).Scan(&relType, &actorKind, &agentID); err != nil {
		t.Fatalf("read relation row: %v", err)
	}
	if relType != string(domain.RelationTypeContradicts) || actorKind != string(domain.ActorAgent) || agentID != "agent-1" {
		t.Errorf("relation row = %q/%q/%q, want contradicts/agent/agent-1", relType, actorKind, agentID)
	}
	if err := db.QueryRow(`SELECT kind, cause_code, project_id, reason FROM pending_cases WHERE id = ?`,
		string(res.CaseID)).Scan(&caseKind, &cause, &projectID, &reason); err != nil {
		t.Fatalf("read case row: %v", err)
	}
	if caseKind != string(domain.CaseKindContradiction) || cause != string(domain.CaseCauseContradiction) ||
		projectID != string(first.ProjectID) || reason != "una dice que si y la otra que no" {
		t.Errorf("case row = %q/%q/%q/%q", caseKind, cause, projectID, reason)
	}
}

// T86 (§5): the same contradiction marked twice, in either direction or
// through relationships in save, leaves one open case for the unordered pair
// and never duplicates it. A relates_to in relationships is stored without a
// case.
func TestT86SameContradictionTwiceLeavesOneCase(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	first := h.saveSearch(t, "t86-first", "El motor de base de datos es SQLite.", folder)
	second := h.saveSearch(t, "t86-second", "El motor de base de datos no es SQLite.", folder)

	linked, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t86-link-1",
		FromMemoryID:   first.MemoryID,
		ToMemoryID:     second.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "se contradicen",
	})
	if err != nil {
		t.Fatalf("first Link = %v", err)
	}
	before := fullStoreCounts(t, h.dbPath)

	// The same pair in reverse order is refused: one relation, one case.
	_, err = h.agentLink(t, LinkRequest{
		IdempotencyKey: "t86-link-2",
		FromMemoryID:   second.MemoryID,
		ToMemoryID:     first.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "otra vez",
	})
	requireCode(t, err, domain.CodeInvalidInput, "relation_type")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("refused duplicate contradiction changed the store: %v -> %v", before, after)
	}
	if got := contradictionOpenCount(t, h.dbPath); got != 1 {
		t.Errorf("open contradiction cases = %d, want 1", got)
	}
	if pending := pendingContradictions(t, h, first.ProjectID); len(pending) != 1 || pending[0].CaseID != linked.CaseID {
		t.Errorf("Pending = %+v, want the single case %q", pending, linked.CaseID)
	}

	// The same contradiction by save relationships: the saved memory links to
	// the existing one and opens one case; linking that pair again in either
	// direction is refused and changes nothing.
	saveReq := completeSave("t86-save-rel", "El motor de base de datos usa PostgreSQL.", folder)
	saveReq.Relationships = []RelationshipInput{{
		Type: "contradicts", ToMemoryID: first.MemoryID, Reason: "el motor es otro",
	}}
	saved, err := h.agentSave(t, saveReq)
	if err != nil {
		t.Fatalf("Save with relationships = %v", err)
	}
	if saved.MemoryID.IsEmpty() {
		t.Fatal("Save with relationships created no memory")
	}
	afterSave := fullStoreCounts(t, h.dbPath)
	if afterSave["pending_cases"] != before["pending_cases"]+1 || afterSave["relations"] != before["relations"]+1 {
		t.Errorf("save relationships counts = %v, want one more case and relation than %v", afterSave, before)
	}
	if got := contradictionOpenCount(t, h.dbPath); got != 2 {
		t.Errorf("open contradiction cases = %d, want 2 (two different pairs)", got)
	}
	got := h.get(t, saved.MemoryID)
	if len(got.Contradictions) != 1 || got.Contradictions[0].Reason != "el motor es otro" {
		t.Errorf("get(saved) Contradictions = %+v, want the saved contradiction label", got.Contradictions)
	}
	if !hasRelationView(got.Relations, domain.RelationTypeContradicts, saved.MemoryID, first.MemoryID) {
		t.Errorf("get(saved) Relations = %+v, want the contradicts relation", got.Relations)
	}
	if !hasContradiction(searchEntry(t, mustSearch(t, h, "postgresql", first.ProjectID), saved.MemoryID),
		got.Contradictions[0].CaseID, saved.MemoryID, first.MemoryID, "el motor es otro") {
		t.Error("search entry of the saved memory lacks the contradiction label")
	}
	// get(first) now carries both open contradiction labels.
	firstGot := h.get(t, first.MemoryID)
	if len(firstGot.Contradictions) != 2 {
		t.Errorf("get(first) Contradictions = %+v, want two labels", firstGot.Contradictions)
	}

	// Linking the saved pair again, in either direction, is refused and adds
	// nothing: one case for the unordered pair.
	beforeAgain := fullStoreCounts(t, h.dbPath)
	for i, pair := range [][2]domain.ID{
		{saved.MemoryID, first.MemoryID},
		{first.MemoryID, saved.MemoryID},
	} {
		_, err = h.agentLink(t, LinkRequest{
			IdempotencyKey: "t86-link-again-" + string(rune('a'+i)),
			FromMemoryID:   pair[0],
			ToMemoryID:     pair[1],
			RelationType:   domain.RelationTypeContradicts,
			Reason:         "de nuevo",
		})
		requireCode(t, err, domain.CodeInvalidInput, "relation_type")
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, beforeAgain) {
		t.Errorf("refused duplicate changed the store: %v -> %v", beforeAgain, after)
	}
	if got := contradictionOpenCount(t, h.dbPath); got != 2 {
		t.Errorf("open contradiction cases = %d, want 2", got)
	}

	// A single save that marks the same target contradictory twice is refused
	// as a whole: the open-case uniqueness rolls the memory and both relations
	// back, leaving one case and no extra memory.
	beforeDouble := fullStoreCounts(t, h.dbPath)
	double := completeSave("t86-save-double", "El motor de base de datos usa MongoDB.", folder)
	double.Relationships = []RelationshipInput{
		{Type: "contradicts", ToMemoryID: first.MemoryID, Reason: "el motor es otro"},
		{Type: "contradicts", ToMemoryID: first.MemoryID, Reason: "el motor es otro"},
	}
	_, err = h.agentSave(t, double)
	requireCode(t, err, domain.CodeInvalidInput, "relation_type")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, beforeDouble) {
		t.Errorf("refused double contradiction save changed the store: %v -> %v", beforeDouble, after)
	}

	// relates_to in relationships is stored without opening any case.
	relatesReq := completeSave("t86-save-relates", "El motor de base de datos admite transacciones.", folder)
	relatesReq.Relationships = []RelationshipInput{{
		Type: "relates_to", ToMemoryID: second.MemoryID, Reason: "trata del mismo tema",
	}}
	relates, err := h.agentSave(t, relatesReq)
	if err != nil {
		t.Fatalf("Save with relates_to = %v", err)
	}
	beforeRelates := fullStoreCounts(t, h.dbPath)
	if beforeRelates["pending_cases"] != beforeDouble["pending_cases"] {
		t.Errorf("relates_to opened a case: pending_cases %d -> %d", beforeDouble["pending_cases"], beforeRelates["pending_cases"])
	}
	if beforeRelates["relations"] != beforeDouble["relations"]+1 {
		t.Errorf("relates_to stored %d relations, want %d", beforeRelates["relations"], beforeDouble["relations"]+1)
	}
	relatesGot := h.get(t, relates.MemoryID)
	if !hasRelationView(relatesGot.Relations, domain.RelationTypeRelatesTo, relates.MemoryID, second.MemoryID) {
		t.Errorf("get(relates) Relations = %+v, want the relates_to relation", relatesGot.Relations)
	}
	if len(relatesGot.Contradictions) != 0 {
		t.Errorf("get(relates) Contradictions = %+v, want none", relatesGot.Contradictions)
	}
	// Save relationships validate before anything is written.
	beforeInvalid := fullStoreCounts(t, h.dbPath)
	missingReason := completeSave("t86-save-noreason", "El motor de base de datos usa VACUUM.", folder)
	missingReason.Relationships = []RelationshipInput{{Type: "contradicts", ToMemoryID: first.MemoryID}}
	_, err = h.agentSave(t, missingReason)
	requireCode(t, err, domain.CodeInvalidInput, "reason")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, beforeInvalid) {
		t.Errorf("save with a reason-less contradiction changed the store: %v -> %v", beforeInvalid, after)
	}
	secret := fakeSecrets()[port.SecretToken]
	secretReason := completeSave("t86-save-secret", "El motor de base de datos usa VACUUM FULL.", folder)
	secretReason.Relationships = []RelationshipInput{{Type: "contradicts", ToMemoryID: first.MemoryID, Reason: secret}}
	_, err = h.agentSave(t, secretReason)
	requireCode(t, err, domain.CodeSecretRejected, "reason")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, beforeInvalid) {
		t.Errorf("save with a secret-only reason changed the store: %v -> %v", beforeInvalid, after)
	}
	// A reason with a secret keeps the rest, reports the marker and never
	// stores the secret.
	masked := completeSave("t86-save-masked", "El motor de base de datos usa VACUUM INTO.", folder)
	masked.Relationships = []RelationshipInput{{
		Type: "contradicts", ToMemoryID: first.MemoryID, Reason: "motivo con password = " + secret,
	}}
	maskedRes, err := h.agentSave(t, masked)
	if err != nil {
		t.Fatalf("Save with a masked reason = %v", err)
	}
	if !containsMarker(maskedRes.SecretMarkers, "relationships", port.SecretToken) {
		t.Errorf("SecretMarkers = %+v, want relationships/token", maskedRes.SecretMarkers)
	}
	assertSecretAbsentFromValue(t, "SaveResult", maskedRes, secret)
	assertSecretAbsentFromStore(t, h.dbPath, secret)
	maskedGot := h.get(t, maskedRes.MemoryID)
	if len(maskedGot.Contradictions) != 1 ||
		maskedGot.Contradictions[0].Reason != "motivo con password = [secret:token]" {
		t.Errorf("masked contradiction reason = %+v", maskedGot.Contradictions)
	}
}

// mustSearch runs a search and fails the test on error.
func mustSearch(t *testing.T, h *t5, query string, projectID domain.ID) SearchResult {
	t.Helper()
	res, err := h.search(t, SearchRequest{Query: query, ProjectID: projectID})
	if err != nil {
		t.Fatalf("Search(%q) = %v", query, err)
	}
	return res
}

// T87 (§5, §7): link contradicts without a reason is invalid_input and writes
// nothing; the reason passes the secret filter and the markers are reported.
func TestT87LinkContradictsRequiresReasonAndWritesNothing(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	first := h.saveSearch(t, "t87-first", "El motor de base de datos es SQLite.", folder)
	second := h.saveSearch(t, "t87-second", "El motor de base de datos no es SQLite.", folder)
	secret := fakeSecrets()[port.SecretToken]

	before := fullStoreCounts(t, h.dbPath)
	cases := []struct {
		name  string
		req   LinkRequest
		code  domain.Code
		field string
	}{
		{
			name: "contradicts without reason",
			req: LinkRequest{IdempotencyKey: "t87-1", FromMemoryID: first.MemoryID, ToMemoryID: second.MemoryID,
				RelationType: domain.RelationTypeContradicts, Reason: "   "},
			code: domain.CodeInvalidInput, field: "reason",
		},
		{
			name: "contradicts with a reason of only a secret",
			req: LinkRequest{IdempotencyKey: "t87-2", FromMemoryID: first.MemoryID, ToMemoryID: second.MemoryID,
				RelationType: domain.RelationTypeContradicts, Reason: secret},
			code: domain.CodeSecretRejected, field: "reason",
		},
		{
			name: "same memory on both sides",
			req: LinkRequest{IdempotencyKey: "t87-3", FromMemoryID: first.MemoryID, ToMemoryID: first.MemoryID,
				RelationType: domain.RelationTypeContradicts, Reason: "motivo"},
			code: domain.CodeInvalidInput, field: "to_memory_id",
		},
		{
			name: "unknown relation type",
			req: LinkRequest{IdempotencyKey: "t87-4", FromMemoryID: first.MemoryID, ToMemoryID: second.MemoryID,
				RelationType: domain.RelationType("bogus"), Reason: "motivo"},
			code: domain.CodeInvalidInput, field: "relation_type",
		},
		{
			name: "supersedes belongs to a later slice",
			req: LinkRequest{IdempotencyKey: "t87-5", FromMemoryID: first.MemoryID, ToMemoryID: second.MemoryID,
				RelationType: domain.RelationTypeSupersedes, Reason: "motivo"},
			code: domain.CodeInvalidInput, field: "relation_type",
		},
		{
			name: "unknown to memory",
			req: LinkRequest{IdempotencyKey: "t87-6", FromMemoryID: first.MemoryID, ToMemoryID: "no-such-memory",
				RelationType: domain.RelationTypeRelatesTo},
			code: domain.CodeNotFound, field: "to_memory_id",
		},
		{
			name: "unknown from memory",
			req: LinkRequest{IdempotencyKey: "t87-7", FromMemoryID: "no-such-memory", ToMemoryID: second.MemoryID,
				RelationType: domain.RelationTypeRelatesTo},
			// T148: a missing memory always answers on to_memory_id so a
			// foreign id and a nonexistent id are indistinguishable.
			code: domain.CodeNotFound, field: "to_memory_id",
		},
		{
			name: "missing idempotency key",
			req: LinkRequest{FromMemoryID: first.MemoryID, ToMemoryID: second.MemoryID,
				RelationType: domain.RelationTypeRelatesTo},
			code: domain.CodeInvalidInput, field: "idempotency_key",
		},
		{
			name: "missing from memory",
			req: LinkRequest{IdempotencyKey: "t87-8", ToMemoryID: second.MemoryID,
				RelationType: domain.RelationTypeRelatesTo},
			code: domain.CodeInvalidInput, field: "from_memory_id",
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			_, err := h.agentLink(t, tc.req)
			requireCode(t, err, tc.code, tc.field)
		})
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("refused link changed the store: %v -> %v", before, after)
	}

	// A secret inside a reason is masked, the rest kept, the marker reported
	// and the secret never stored.
	ok, err := h.trustedLink(t, LinkRequest{
		IdempotencyKey: "t87-ok",
		FromMemoryID:   first.MemoryID,
		ToMemoryID:     second.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "motivo con password = " + secret,
	})
	if err != nil {
		t.Fatalf("Link with a masked reason = %v", err)
	}
	if !containsMarker(ok.SecretMarkers, "reason", port.SecretToken) {
		t.Errorf("SecretMarkers = %+v, want reason/token", ok.SecretMarkers)
	}
	assertSecretAbsentFromValue(t, "LinkResult", ok, secret)
	assertSecretAbsentFromStore(t, h.dbPath, secret)
	got := h.get(t, first.MemoryID)
	if len(got.Contradictions) != 1 || got.Contradictions[0].Reason != "motivo con password = [secret:token]" {
		t.Errorf("stored contradiction reason = %+v, want the masked reason", got.Contradictions)
	}

	// link is idempotent: the same key and request return the same ids and
	// write nothing new; the same key with another request conflicts.
	beforeRetry := fullStoreCounts(t, h.dbPath)
	retry, err := h.trustedLink(t, LinkRequest{
		IdempotencyKey: "t87-ok",
		FromMemoryID:   first.MemoryID,
		ToMemoryID:     second.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "motivo con password = " + secret,
	})
	if err != nil {
		t.Fatalf("retry Link = %v", err)
	}
	if retry.RelationID != ok.RelationID || retry.CaseID != ok.CaseID {
		t.Errorf("retry = %+v, want the first ids %+v", retry, ok)
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, beforeRetry) {
		t.Errorf("a retry wrote to the store: %v -> %v", beforeRetry, after)
	}
	_, err = h.trustedLink(t, LinkRequest{
		IdempotencyKey: "t87-ok",
		FromMemoryID:   first.MemoryID,
		ToMemoryID:     second.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "otro motivo",
	})
	requireCode(t, err, domain.CodeIdempotencyConflict, "idempotency_key")

	// A rejected link stores no key: the key of the reason-less attempt is
	// evaluated again and succeeds.
	if _, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t87-1",
		FromMemoryID:   first.MemoryID,
		ToMemoryID:     second.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "ahora con motivo",
	}); err == nil {
		t.Fatal("link after the rejected attempt = nil, want invalid_input: the case of the pair is already open")
	}
}

// relates_to links memories of the same project or global pair without opening
// a case, and both the agent and the trusted client may link.
func TestE3LinkRelatesToStoresRelationWithoutCase(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	first := h.saveSearch(t, "relates-first", "El motor de base de datos es SQLite.", folder)
	second := h.saveSearch(t, "relates-second", "El motor de base de datos admite transacciones.", folder)

	agentRes, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "relates-agent",
		FromMemoryID:   first.MemoryID,
		ToMemoryID:     second.MemoryID,
		RelationType:   domain.RelationTypeRelatesTo,
	})
	if err != nil {
		t.Fatalf("agent Link relates_to = %v", err)
	}
	if agentRes.RelationID.IsEmpty() || !agentRes.CaseID.IsEmpty() {
		t.Errorf("relates_to result = %+v, want a relation id and no case id", agentRes)
	}
	if got := contradictionOpenCount(t, h.dbPath); got != 0 {
		t.Errorf("open contradiction cases = %d, want 0", got)
	}
	if pending, err := h.agentPending(t, PendingRequest{ProjectID: first.ProjectID}); err != nil || len(pending.Cases) != 0 {
		t.Errorf("Pending = %+v (err %v), want no case for relates_to", pending, err)
	}

	trustedRes, err := h.trustedLink(t, LinkRequest{
		IdempotencyKey: "relates-trusted",
		FromMemoryID:   second.MemoryID,
		ToMemoryID:     first.MemoryID,
		RelationType:   domain.RelationTypeRelatesTo,
		Reason:         "mismo tema",
	})
	if err != nil {
		t.Fatalf("trusted Link relates_to = %v", err)
	}
	if trustedRes.RelationID.IsEmpty() || !trustedRes.CaseID.IsEmpty() {
		t.Errorf("trusted relates_to result = %+v, want a relation id and no case id", trustedRes)
	}

	got := h.get(t, first.MemoryID)
	if len(got.Relations) != 2 {
		t.Fatalf("get Relations = %+v, want the two relates_to relations", got.Relations)
	}
	if len(got.Contradictions) != 0 || len(got.OpenCases) != 0 {
		t.Errorf("get = contradictions %+v open cases %+v, want none", got.Contradictions, got.OpenCases)
	}
	found, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: first.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	for _, entry := range found.Entries {
		if len(entry.Contradictions) != 0 {
			t.Errorf("search entry %q Contradictions = %+v, want none", entry.MemoryID, entry.Contradictions)
		}
	}
	db := openRawDB(t, h.dbPath)
	var actorKind, personID string
	if err := db.QueryRow(`SELECT actor_kind, person_id FROM relations WHERE id = ?`,
		string(trustedRes.RelationID)).Scan(&actorKind, &personID); err != nil {
		t.Fatalf("read trusted relation: %v", err)
	}
	if actorKind != string(domain.ActorPerson) || personID != "person-1" {
		t.Errorf("trusted relation actor = %q/%q, want person/person-1", actorKind, personID)
	}
}

// T88 (§5): an agent resolves a contradiction between unconfirmed memories
// with dissolved and a reason. The case closes with the reason, the agent
// actor, its device and the date, visible in history of both memories; the
// label disappears from get and search and pending no longer lists it.
func TestT88AgentResolvesContradictionBetweenUnconfirmedMemories(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	first := h.saveSearch(t, "t88-first", "El motor de base de datos es SQLite.", folder)
	second := h.saveSearch(t, "t88-second", "El motor de base de datos no es SQLite.", folder)
	linked, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t88-link",
		FromMemoryID:   first.MemoryID,
		ToMemoryID:     second.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "se contradicen",
	})
	if err != nil {
		t.Fatalf("Link = %v", err)
	}

	res, err := h.agentResolve(t, ResolveRequest{
		IdempotencyKey:   "t88-resolve",
		CaseID:           linked.CaseID,
		Resolution:       domain.CaseResolutionDissolved,
		ResolutionReason: "hablan de contextos distintos",
	})
	if err != nil {
		t.Fatalf("agent Resolve = %v", err)
	}
	if res.CaseID != linked.CaseID || res.Status != domain.CaseStatusClosed ||
		res.Resolution != domain.CaseResolutionDissolved ||
		res.ResolutionReason != "hablan de contextos distintos" {
		t.Errorf("Resolve result = %+v, want the closed dissolved case", res)
	}
	if res.ResolvedBy != agentActor() || res.ResolvedAt.IsZero() {
		t.Errorf("resolver = %+v at %v, want the agent and now", res.ResolvedBy, res.ResolvedAt)
	}
	if res.MemoryID != first.MemoryID || res.SecondMemoryID != second.MemoryID {
		t.Errorf("result pair = (%q, %q), want the case pair", res.MemoryID, res.SecondMemoryID)
	}

	// The stored case carries the agent, its device, the reason and the date.
	db := openRawDB(t, h.dbPath)
	var status, resolution, reason, actorKind, agentID, deviceID, resolvedAt string
	if err := db.QueryRow(`SELECT status, resolution, resolution_reason, resolved_by_actor_kind,
		resolved_by_agent_id, resolved_by_device_id, resolved_at FROM pending_cases WHERE id = ?`,
		string(linked.CaseID)).Scan(&status, &resolution, &reason, &actorKind, &agentID, &deviceID, &resolvedAt); err != nil {
		t.Fatalf("read closed case: %v", err)
	}
	if status != string(domain.CaseStatusClosed) || resolution != string(domain.CaseResolutionDissolved) ||
		reason != "hablan de contextos distintos" || actorKind != string(domain.ActorAgent) ||
		agentID != "agent-1" || deviceID != "device-1" || resolvedAt == "" {
		t.Errorf("closed case row = %q/%q/%q/%q/%q/%q/%q", status, resolution, reason, actorKind, agentID, deviceID, resolvedAt)
	}

	// history of both memories shows the closed case with its resolver.
	for _, id := range []domain.ID{first.MemoryID, second.MemoryID} {
		hist := h.history(t, id)
		if len(hist.Cases) != 1 {
			t.Fatalf("history(%q) Cases = %+v, want the closed case", id, hist.Cases)
		}
		c := hist.Cases[0]
		if c.CaseID != linked.CaseID || c.Status != domain.CaseStatusClosed ||
			c.Resolution != domain.CaseResolutionDissolved ||
			c.ResolutionReason != "hablan de contextos distintos" ||
			c.ResolvedBy != agentActor() || c.ResolvedAt == nil {
			t.Errorf("history(%q) case = %+v, want the closed dissolved case with the agent", id, c)
		}
	}

	// The label and the open case are gone from get, search and pending.
	for _, id := range []domain.ID{first.MemoryID, second.MemoryID} {
		got := h.get(t, id)
		if len(got.Contradictions) != 0 || len(got.OpenCases) != 0 {
			t.Errorf("get(%q) = contradictions %+v open cases %+v, want none", id, got.Contradictions, got.OpenCases)
		}
		if !hasRelationView(got.Relations, domain.RelationTypeContradicts, first.MemoryID, second.MemoryID) {
			t.Errorf("get(%q) Relations = %+v, want the relation kept", id, got.Relations)
		}
	}
	found, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: first.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	for _, entry := range found.Entries {
		if len(entry.Contradictions) != 0 {
			t.Errorf("search entry %q Contradictions = %+v, want none after resolve", entry.MemoryID, entry.Contradictions)
		}
	}
	if pending := pendingContradictions(t, h, first.ProjectID); len(pending) != 0 {
		t.Errorf("Pending = %+v, want none after resolve", pending)
	}

	// The memories themselves were never changed by link or resolve.
	if got := h.get(t, first.MemoryID); got.Version != 1 || got.Content != "El motor de base de datos es SQLite." {
		t.Errorf("first memory after resolve = version %d content %q, want unchanged", got.Version, got.Content)
	}
	if got := h.get(t, second.MemoryID); got.Version != 1 || got.Content != "El motor de base de datos no es SQLite." {
		t.Errorf("second memory after resolve = version %d content %q, want unchanged", got.Version, got.Content)
	}

	// Retrying with the same key returns the same result and writes nothing.
	before := fullStoreCounts(t, h.dbPath)
	again, err := h.agentResolve(t, ResolveRequest{
		IdempotencyKey:   "t88-resolve",
		CaseID:           linked.CaseID,
		Resolution:       domain.CaseResolutionDissolved,
		ResolutionReason: "hablan de contextos distintos",
	})
	if err != nil {
		t.Fatalf("retry Resolve = %v", err)
	}
	if again.Resolution != res.Resolution || again.ResolutionReason != res.ResolutionReason {
		t.Errorf("retry result = %+v, want the first result", again)
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("retry wrote to the store: %v -> %v", before, after)
	}
}

// T89 counterpart (§5): an agent may resolve a contradiction that involves an
// unconfirmed decision, and resolve addresses a case by its id alone, so the
// person resolves a case of a project named in its row.
func TestE3AgentResolvesContradictionWithUnconfirmedDecision(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	decision := h.saveDecision(t, "t89u", "Decidimos usar SQLite como motor.", folder)
	other := h.saveSearch(t, "t89u-other", "El motor de base de datos no es SQLite.", folder)
	linked, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t89u-link",
		FromMemoryID:   decision.MemoryID,
		ToMemoryID:     other.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "la decision aun sin confirmar se contradice",
	})
	if err != nil {
		t.Fatalf("Link = %v", err)
	}
	res, err := h.agentResolve(t, ResolveRequest{
		IdempotencyKey:   "t89u-resolve",
		CaseID:           linked.CaseID,
		Resolution:       domain.CaseResolutionDissolved,
		ResolutionReason: "contextos distintos",
	})
	if err != nil {
		t.Fatalf("agent Resolve of an unconfirmed decision contradiction = %v, want allowed", err)
	}
	if res.Status != domain.CaseStatusClosed || res.ResolvedBy != agentActor() {
		t.Errorf("Resolve result = %+v, want the case closed by the agent", res)
	}
	// The decision is still unconfirmed with its approval case open.
	got := h.get(t, decision.MemoryID)
	if got.DecisionConfirmation != domain.DecisionPending {
		t.Errorf("DecisionConfirmation = %q, want pending: resolving the contradiction confirms nothing", got.DecisionConfirmation)
	}
	var approvals int
	if err := openRawDB(t, h.dbPath).QueryRow(
		"SELECT count(*) FROM pending_cases WHERE kind = 'approval' AND status = 'open'").Scan(&approvals); err != nil {
		t.Fatalf("count open approvals: %v", err)
	}
	if approvals != 1 {
		t.Errorf("open approval cases = %d, want the decision's own case still open", approvals)
	}
}

// A case is addressed by its id alone (resolve receives no project): the person
// resolves a contradiction whose row names a project, and the history of a
// memory shows its cases with their closure.
func TestE3PersonResolvesContradictionCaseByIDAndHistoryShowsClosure(t *testing.T) {
	h := newT5(t)
	folderOne := h.folder(t, "one")
	folderTwo := h.folder(t, "two")
	first := h.saveSearch(t, "caseid-first", "El motor de base de datos es SQLite.", folderOne)
	second := h.saveSearch(t, "caseid-second", "El motor de base de datos no es SQLite.", folderOne)
	linked, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "caseid-link",
		FromMemoryID:   first.MemoryID,
		ToMemoryID:     second.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "se contradicen",
	})
	if err != nil {
		t.Fatalf("Link = %v", err)
	}
	_, err = h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "caseid-resolve",
		CaseID:           linked.CaseID,
		Resolution:       domain.CaseResolutionCorrected,
		ResolutionReason: "una estaba mal y se corrigio",
	})
	if err != nil {
		t.Fatalf("person Resolve = %v", err)
	}
	// Another project never sees the case in its pending list.
	otherProject := seedProjectForSearch(t, h, folderTwo)
	if pending := pendingContradictions(t, h, otherProject); len(pending) != 0 {
		t.Errorf("Pending(other) = %+v, want nothing", pending)
	}
	// Both memories keep the closed case in history with its resolver.
	for _, id := range []domain.ID{first.MemoryID, second.MemoryID} {
		hist := h.history(t, id)
		if len(hist.Cases) != 1 || hist.Cases[0].Status != domain.CaseStatusClosed ||
			hist.Cases[0].Resolution != domain.CaseResolutionCorrected ||
			hist.Cases[0].ResolvedBy != personActor() || hist.Cases[0].ResolvedAt == nil {
			t.Errorf("history(%q) Cases = %+v, want the closed corrected case", id, hist.Cases)
		}
	}
}

// T89 (§5): an agent cannot resolve a contradiction in which a confirmed
// decision participates, even with a person_id smuggled in its data and even
// after that decision was superseded or expired; the person always can.
func TestT89AgentCannotResolveContradictionWithConfirmedDecision(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	decision := h.saveDecision(t, "t89", "Decidimos usar SQLite como motor.", folder)
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t89-approve",
		CaseID:           decision.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona lo aprueba",
		ExpectedVersion:  1,
	}); err != nil {
		t.Fatalf("approve decision = %v", err)
	}
	other := h.saveSearch(t, "t89-other", "El motor de base de datos no es SQLite.", folder)
	linked, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t89-link",
		FromMemoryID:   decision.MemoryID,
		ToMemoryID:     other.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "la decision y la otra memoria se contradicen",
	})
	if err != nil {
		t.Fatalf("Link = %v", err)
	}

	smuggled := domain.Actor{Kind: domain.ActorPerson, PersonID: "person-1", AgentID: "agent-1", DeviceID: "device-1"}
	for _, tc := range []struct {
		name string
		req  ResolveRequest
	}{
		{
			name: "plain agent",
			req: ResolveRequest{IdempotencyKey: "t89-agent", CaseID: linked.CaseID,
				Resolution: domain.CaseResolutionDissolved, ResolutionReason: "el agente lo disuelve"},
		},
		{
			name: "agent smuggling a person_id",
			req: ResolveRequest{Actor: smuggled, IdempotencyKey: "t89-smuggle", CaseID: linked.CaseID,
				Resolution: domain.CaseResolutionDissolved, ResolutionReason: "el agente se hace pasar por la persona"},
		},
		{
			name: "agent resolving as replaced",
			req: ResolveRequest{IdempotencyKey: "t89-replaced", CaseID: linked.CaseID,
				Resolution: domain.CaseResolutionReplaced, ResolutionReason: "reemplazada"},
		},
	} {
		t.Run(tc.name, func(t *testing.T) {
			before := fullStoreCounts(t, h.dbPath)
			_, err := h.agentResolve(t, tc.req)
			requireCode(t, err, domain.CodeForbidden, "case_id")
			if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
				t.Errorf("a forbidden resolve changed the store: %v -> %v", before, after)
			}
		})
	}
	if pending := pendingContradictions(t, h, decision.ProjectID); len(pending) != 1 || pending[0].CaseID != linked.CaseID {
		t.Errorf("Pending = %+v, want the contradiction case still open", pending)
	}

	// Even after the confirmed decision is superseded or expired, the agent is
	// still forbidden: the case belongs to the person.
	for _, status := range []domain.Status{domain.StatusSuperseded, domain.StatusExpired} {
		if err := setSearchStatus(t, h, decision.MemoryID, status); err != nil {
			t.Fatalf("set status %q: %v", status, err)
		}
		_, err := h.agentResolve(t, ResolveRequest{
			IdempotencyKey:   "t89-after-" + string(status),
			CaseID:           linked.CaseID,
			Resolution:       domain.CaseResolutionDissolved,
			ResolutionReason: "el agente insiste",
		})
		requireCode(t, err, domain.CodeForbidden, "case_id")
		if pending := pendingContradictions(t, h, decision.ProjectID); len(pending) != 1 || pending[0].CaseID != linked.CaseID {
			t.Errorf("Pending after %q = %+v, want the case still open", status, pending)
		}
	}

	// The forbidden attempts stored no idempotency key: the person can reuse
	// the same key and resolve the contradiction.
	res, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t89-agent",
		CaseID:           linked.CaseID,
		Resolution:       domain.CaseResolutionDissolved,
		ResolutionReason: "la persona lo disuelve",
	})
	if err != nil {
		t.Fatalf("person Resolve = %v", err)
	}
	if res.Status != domain.CaseStatusClosed || res.Resolution != domain.CaseResolutionDissolved ||
		res.ResolvedBy != personActor() {
		t.Errorf("person Resolve result = %+v, want the case closed by the person", res)
	}
}

// T90 (§5, §15): resolve of a contradiction without a reason is invalid_input
// and the case stays open; a reason that is only a secret is secret_rejected;
// a resolution that does not belong to the kind is invalid_input.
func TestT90ResolveContradictionWithoutReasonKeepsCaseOpen(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	first := h.saveSearch(t, "t90-first", "El motor de base de datos es SQLite.", folder)
	second := h.saveSearch(t, "t90-second", "El motor de base de datos no es SQLite.", folder)
	linked, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t90-link",
		FromMemoryID:   first.MemoryID,
		ToMemoryID:     second.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "se contradicen",
	})
	if err != nil {
		t.Fatalf("Link = %v", err)
	}
	secret := fakeSecrets()[port.SecretToken]

	before := fullStoreCounts(t, h.dbPath)
	cases := []struct {
		name  string
		req   ResolveRequest
		code  domain.Code
		field string
	}{
		{
			name: "person without reason",
			req: ResolveRequest{IdempotencyKey: "t90-1", CaseID: linked.CaseID,
				Resolution: domain.CaseResolutionDissolved, ResolutionReason: "   "},
			code: domain.CodeInvalidInput, field: "resolution_reason",
		},
		{
			name: "agent without reason",
			req: ResolveRequest{IdempotencyKey: "t90-2", CaseID: linked.CaseID,
				Resolution: domain.CaseResolutionDissolved},
			code: domain.CodeInvalidInput, field: "resolution_reason",
		},
		{
			name: "reason of only a secret",
			req: ResolveRequest{IdempotencyKey: "t90-3", CaseID: linked.CaseID,
				Resolution: domain.CaseResolutionDissolved, ResolutionReason: secret},
			code: domain.CodeSecretRejected, field: "resolution_reason",
		},
		{
			name: "memory_deleted is reserved to the core",
			req: ResolveRequest{IdempotencyKey: "t90-4", CaseID: linked.CaseID,
				Resolution: domain.CaseResolutionMemoryDeleted, ResolutionReason: "motivo"},
			code: domain.CodeInvalidInput, field: "resolution",
		},
		{
			name: "approval resolution on a contradiction",
			req: ResolveRequest{IdempotencyKey: "t90-5", CaseID: linked.CaseID,
				Resolution: domain.CaseResolutionApproved, ResolutionReason: "motivo"},
			code: domain.CodeInvalidInput, field: "resolution",
		},
		{
			name: "unknown case",
			req: ResolveRequest{IdempotencyKey: "t90-6", CaseID: "no-such-case",
				Resolution: domain.CaseResolutionDissolved, ResolutionReason: "motivo"},
			code: domain.CodeNotFound, field: "case_id",
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if tc.name == "agent without reason" {
				_, err := h.agentResolve(t, tc.req)
				requireCode(t, err, tc.code, tc.field)
				return
			}
			_, err := h.trustedResolve(t, tc.req)
			requireCode(t, err, tc.code, tc.field)
		})
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("refused resolve changed the store: %v -> %v", before, after)
	}
	if pending := pendingContradictions(t, h, first.ProjectID); len(pending) != 1 || pending[0].CaseID != linked.CaseID {
		t.Errorf("Pending = %+v, want the contradiction case still open", pending)
	}
	if got := h.get(t, first.MemoryID); len(got.Contradictions) != 1 {
		t.Errorf("get Contradictions = %+v, want the open label", got.Contradictions)
	}

	// replaced and corrected only record the outcome: the memories are not
	// superseded or updated by resolve itself.
	for _, resolution := range []domain.CaseResolution{domain.CaseResolutionReplaced, domain.CaseResolutionCorrected} {
		t.Run(string(resolution), func(t *testing.T) {
			h := newT5(t)
			folder := h.folder(t, "notes")
			a := h.saveSearch(t, "t90-out-a", "El motor de base de datos es SQLite.", folder)
			b := h.saveSearch(t, "t90-out-b", "El motor de base de datos no es SQLite.", folder)
			l, err := h.agentLink(t, LinkRequest{
				IdempotencyKey: "t90-out-link",
				FromMemoryID:   a.MemoryID,
				ToMemoryID:     b.MemoryID,
				RelationType:   domain.RelationTypeContradicts,
				Reason:         "se contradicen",
			})
			if err != nil {
				t.Fatalf("Link = %v", err)
			}
			res, err := h.trustedResolve(t, ResolveRequest{
				IdempotencyKey:   "t90-out-resolve",
				CaseID:           l.CaseID,
				Resolution:       resolution,
				ResolutionReason: "se resolvio asi",
			})
			if err != nil {
				t.Fatalf("Resolve %s = %v", resolution, err)
			}
			if res.Resolution != resolution || res.Status != domain.CaseStatusClosed {
				t.Errorf("Resolve result = %+v, want %s closed", res, resolution)
			}
			for _, id := range []domain.ID{a.MemoryID, b.MemoryID} {
				got := h.get(t, id)
				if got.Version != 1 || got.Status != domain.StatusActive {
					t.Errorf("memory %q after resolve %s = version %d status %q, want untouched v1 active",
						id, resolution, got.Version, got.Status)
				}
			}
		})
	}
}

// T148 (§3): any relation with a memory of another project is not_found and
// reveals nothing; the error is identical to the one for a memory that does
// not exist, and nothing is written.
func TestT148RelationWithAnotherProjectsMemoryIsNotFound(t *testing.T) {
	h := newT5(t)
	folderOne := h.folder(t, "one")
	folderTwo := h.folder(t, "two")
	own := h.saveSearch(t, "t148-own", "El motor de base de datos es SQLite.", folderOne)
	foreign := h.saveSearch(t, "t148-foreign", "El motor de base de datos no es SQLite.", folderTwo)
	if own.ProjectID == foreign.ProjectID {
		t.Fatal("the two folders must resolve to two projects")
	}

	before := fullStoreCounts(t, h.dbPath)
	for _, tc := range []struct {
		name string
		req  LinkRequest
	}{
		{
			name: "contradicts with a foreign project memory",
			req: LinkRequest{IdempotencyKey: "t148-1", FromMemoryID: own.MemoryID, ToMemoryID: foreign.MemoryID,
				RelationType: domain.RelationTypeContradicts, Reason: "se contradicen"},
		},
		{
			name: "relates_to with a foreign project memory",
			req: LinkRequest{IdempotencyKey: "t148-2", FromMemoryID: own.MemoryID, ToMemoryID: foreign.MemoryID,
				RelationType: domain.RelationTypeRelatesTo},
		},
		{
			name: "foreign memory as the source",
			req: LinkRequest{IdempotencyKey: "t148-3", FromMemoryID: foreign.MemoryID, ToMemoryID: own.MemoryID,
				RelationType: domain.RelationTypeRelatesTo},
		},
		{
			name: "memory that does not exist",
			req: LinkRequest{IdempotencyKey: "t148-4", FromMemoryID: own.MemoryID, ToMemoryID: "no-such-memory",
				RelationType: domain.RelationTypeContradicts, Reason: "se contradicen"},
		},
	} {
		t.Run(tc.name, func(t *testing.T) {
			_, err := h.agentLink(t, tc.req)
			requireCode(t, err, domain.CodeNotFound, "to_memory_id")
			var de *domain.Error
			if !errors.As(err, &de) {
				t.Fatalf("err = %v, want *domain.Error", err)
			}
			if de.Field != "to_memory_id" || de.Code != domain.CodeNotFound {
				t.Errorf("err = %v, want the same not_found on to_memory_id as a missing memory", err)
			}
		})
	}
	// The trusted client is refused exactly the same way.
	_, err := h.trustedLink(t, LinkRequest{
		IdempotencyKey: "t148-trusted", FromMemoryID: own.MemoryID, ToMemoryID: foreign.MemoryID,
		RelationType: domain.RelationTypeRelatesTo,
	})
	requireCode(t, err, domain.CodeNotFound, "to_memory_id")

	// Save with a relationship to another project's memory is refused and the
	// whole save rolls back.
	req := completeSave("t148-save", "El motor de base de datos usa WAL.", folderOne)
	req.Relationships = []RelationshipInput{{Type: "contradicts", ToMemoryID: foreign.MemoryID, Reason: "se contradicen"}}
	_, err = h.agentSave(t, req)
	requireCode(t, err, domain.CodeNotFound, "relationships")

	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("a refused cross-project relation changed the store: %v -> %v", before, after)
	}
}

// T107 (§5, §2): a contradiction between a project memory and a global memory
// belongs to the project of the project memory. Another project sees neither
// the case nor the label nor the project memory through the global. Two
// global memories belong to no project and are labelled everywhere.
func TestT107ContradictionBetweenProjectAndGlobalBelongsToProject(t *testing.T) {
	h := newT5(t)
	folderOne := h.folder(t, "one")
	folderTwo := h.folder(t, "two")
	own := h.saveSearch(t, "t107-own", "El motor de base de datos es SQLite.", folderOne)
	other := h.saveSearch(t, "t107-other", "El motor de base de datos usa indices.", folderTwo)
	globalID := seedSearchMemory(t, h, "", domain.ScopeGlobal, "El motor de base de datos global no es SQLite.")

	linked, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t107-link",
		FromMemoryID:   own.MemoryID,
		ToMemoryID:     globalID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "una dice que si y la global que no",
	})
	if err != nil {
		t.Fatalf("Link project-global = %v", err)
	}
	if linked.CaseID.IsEmpty() {
		t.Fatal("Link project-global opened no case")
	}

	// The case belongs to the project of the project memory.
	db := openRawDB(t, h.dbPath)
	var caseProject string
	if err := db.QueryRow("SELECT project_id FROM pending_cases WHERE id = ?", string(linked.CaseID)).Scan(&caseProject); err != nil {
		t.Fatalf("read case project: %v", err)
	}
	if caseProject != string(own.ProjectID) {
		t.Errorf("case project = %q, want %q", caseProject, own.ProjectID)
	}
	if pending := pendingContradictions(t, h, own.ProjectID); len(pending) != 1 || pending[0].CaseID != linked.CaseID {
		t.Errorf("Pending(own) = %+v, want the project's contradiction case", pending)
	}
	if pending := pendingContradictions(t, h, other.ProjectID); len(pending) != 0 {
		t.Errorf("Pending(other) = %+v, want nothing", pending)
	}

	// In the project of the project memory, search labels both memories with
	// the pair and the reason.
	ownSearch, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: own.ProjectID})
	if err != nil {
		t.Fatalf("Search(own) = %v", err)
	}
	if !hasContradiction(searchEntry(t, ownSearch, own.MemoryID), linked.CaseID, own.MemoryID, globalID, "una dice que si y la global que no") {
		t.Errorf("Search(own) own entry = %+v, want the contradiction label", searchEntry(t, ownSearch, own.MemoryID))
	}
	if !hasContradiction(searchEntry(t, ownSearch, globalID), linked.CaseID, own.MemoryID, globalID, "una dice que si y la global que no") {
		t.Errorf("Search(own) global entry = %+v, want the contradiction label", searchEntry(t, ownSearch, globalID))
	}

	// Another project sees the global memory without the label and never the
	// project memory.
	otherSearch, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: other.ProjectID})
	if err != nil {
		t.Fatalf("Search(other) = %v", err)
	}
	if ids := searchEntryIDs(otherSearch); containsSearchID(ids, own.MemoryID) {
		t.Errorf("Search(other) ids = %v, another project's memory was revealed", ids)
	}
	globalEntry := searchEntry(t, otherSearch, globalID)
	if len(globalEntry.Contradictions) != 0 {
		t.Errorf("Search(other) global entry Contradictions = %+v, want none", globalEntry.Contradictions)
	}

	// get and history of the global memory reveal neither the case, nor the
	// label, nor the relation, nor the project memory.
	globalGot := h.get(t, globalID)
	if len(globalGot.Contradictions) != 0 || len(globalGot.OpenCases) != 0 || len(globalGot.Relations) != 0 {
		t.Errorf("get(global) = contradictions %+v cases %+v relations %+v, want none",
			globalGot.Contradictions, globalGot.OpenCases, globalGot.Relations)
	}
	if hist := h.history(t, globalID); len(hist.Cases) != 0 {
		t.Errorf("history(global) Cases = %+v, want none", hist.Cases)
	}
	// The project memory's get shows the label and the relation.
	ownGot := h.get(t, own.MemoryID)
	if len(ownGot.Contradictions) != 1 || ownGot.Contradictions[0].CaseID != linked.CaseID {
		t.Errorf("get(own) Contradictions = %+v, want the label", ownGot.Contradictions)
	}
	if !hasRelationView(ownGot.Relations, domain.RelationTypeContradicts, own.MemoryID, globalID) {
		t.Errorf("get(own) Relations = %+v, want the relation", ownGot.Relations)
	}

	// Two global memories: the case belongs to no project and is visible from
	// every project, with the label on both memories.
	secondGlobal := seedSearchMemory(t, h, "", domain.ScopeGlobal, "El motor de base de datos global usa indices.")
	globalLink, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t107-global",
		FromMemoryID:   globalID,
		ToMemoryID:     secondGlobal,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "las dos globales se contradicen",
	})
	if err != nil {
		t.Fatalf("Link global-global = %v", err)
	}
	var globalCaseProject *string
	if err := db.QueryRow("SELECT project_id FROM pending_cases WHERE id = ?", string(globalLink.CaseID)).Scan(&globalCaseProject); err != nil {
		t.Fatalf("read global case project: %v", err)
	}
	if globalCaseProject != nil {
		t.Errorf("global-global case project = %q, want none", *globalCaseProject)
	}
	all, err := h.trustedPending(t, PendingRequest{})
	if err != nil {
		t.Fatalf("Pending all = %v", err)
	}
	foundGlobal := false
	for _, c := range all.Cases {
		if c.CaseID == globalLink.CaseID {
			foundGlobal = true
		}
	}
	if !foundGlobal {
		t.Errorf("Pending all = %+v, want the global-global case", all.Cases)
	}
	for _, projectID := range []domain.ID{own.ProjectID, other.ProjectID} {
		res, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: projectID})
		if err != nil {
			t.Fatalf("Search(%q) = %v", projectID, err)
		}
		if !hasContradiction(searchEntry(t, res, globalID), globalLink.CaseID, globalID, secondGlobal, "las dos globales se contradicen") {
			t.Errorf("Search(%q) global entry = %+v, want the global-global label", projectID, searchEntry(t, res, globalID))
		}
	}
	if got := h.get(t, globalID); len(got.Contradictions) != 1 || got.Contradictions[0].CaseID != globalLink.CaseID {
		t.Errorf("get(global) Contradictions = %+v, want the global-global label only", got.Contradictions)
	}
}

// T70 analogue (§5, §13): writing to the memories of an open contradiction
// never closes the case; only resolve does.
func TestE3WritesToMemoriesNeverCloseAContradictionCase(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	first := h.saveSearch(t, "t70c-first", "El motor de base de datos es SQLite.", folder)
	second := h.saveSearch(t, "t70c-second", "El motor de base de datos no es SQLite.", folder)
	linked, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t70c-link",
		FromMemoryID:   first.MemoryID,
		ToMemoryID:     second.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "se contradicen",
	})
	if err != nil {
		t.Fatalf("Link = %v", err)
	}
	for i, id := range []domain.ID{first.MemoryID, second.MemoryID} {
		if _, err := h.agentUpdate(t, UpdateRequest{
			IdempotencyKey:  "t70c-update-" + string(rune('a'+i)),
			MemoryID:        id,
			ExpectedVersion: 1,
			Content:         ptr("El motor de base de datos cambio de idea " + string(rune('a'+i))),
		}); err != nil {
			t.Fatalf("Update(%q) = %v", id, err)
		}
	}
	if pending := pendingContradictions(t, h, first.ProjectID); len(pending) != 1 ||
		pending[0].CaseID != linked.CaseID || pending[0].Reason != "se contradicen" {
		t.Errorf("Pending = %+v, want the case still open with its reason", pending)
	}
	for _, id := range []domain.ID{first.MemoryID, second.MemoryID} {
		got := h.get(t, id)
		if len(got.OpenCases) != 1 || got.OpenCases[0].CaseID != linked.CaseID {
			t.Errorf("get(%q) OpenCases = %+v, want the case still open", id, got.OpenCases)
		}
		if len(got.Contradictions) != 1 || got.Contradictions[0].CaseID != linked.CaseID {
			t.Errorf("get(%q) Contradictions = %+v, want the label still present", id, got.Contradictions)
		}
	}
	db := openRawDB(t, h.dbPath)
	var closed int
	if err := db.QueryRow("SELECT count(*) FROM pending_cases WHERE kind = 'contradiction' AND status = 'closed'").Scan(&closed); err != nil {
		t.Fatalf("count closed contradiction cases: %v", err)
	}
	if closed != 0 {
		t.Errorf("closed contradiction cases = %d, want 0: writes never close the case", closed)
	}
}

// The relation and the contradiction case of link commit together or not at
// all, and so do the closure and its idempotency key of resolve; a save whose
// relationship fails to open its case leaves no memory behind.
func TestE3ContradictionLinkAndResolveAreAtomic(t *testing.T) {
	for _, step := range []string{"InsertRelation", "InsertCase", "InsertIdempotencyKey"} {
		t.Run("link/"+step, func(t *testing.T) {
			h := newT5(t)
			folder := h.folder(t, "notes")
			first := h.saveSearch(t, "atomic-link-a", "El motor de base de datos es SQLite.", folder)
			second := h.saveSearch(t, "atomic-link-b", "El motor de base de datos no es SQLite.", folder)
			before := fullStoreCounts(t, h.dbPath)

			store := &sqliteFailingStore{store: h.store, failOn: step}
			entry := NewAgentEntry(Dependencies{
				Store: store, Inspector: h.deps.Inspector, Clock: h.deps.Clock, IDs: h.deps.IDs,
				Detector: h.deps.Detector, SchemaVersion: h.deps.SchemaVersion,
			})
			_, err := entry.Link(context.Background(), LinkRequest{
				Actor: agentActor(), IdempotencyKey: "atomic-link-" + step,
				FromMemoryID: first.MemoryID, ToMemoryID: second.MemoryID,
				RelationType: domain.RelationTypeContradicts, Reason: "se contradicen",
			})
			if !errors.Is(err, errInjected) {
				t.Fatalf("Link = %v, want the injected failure", err)
			}
			if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
				t.Errorf("failed link at %s changed the store: %v -> %v", step, before, after)
			}
			if got := h.get(t, first.MemoryID); len(got.Contradictions) != 0 || len(got.Relations) != 0 {
				t.Errorf("failed link left a label or relation: %+v %+v", got.Contradictions, got.Relations)
			}
		})
	}
	for _, step := range []string{"CloseCase", "InsertIdempotencyKey"} {
		t.Run("resolve/"+step, func(t *testing.T) {
			h := newT5(t)
			folder := h.folder(t, "notes")
			first := h.saveSearch(t, "atomic-resolve-a", "El motor de base de datos es SQLite.", folder)
			second := h.saveSearch(t, "atomic-resolve-b", "El motor de base de datos no es SQLite.", folder)
			linked, err := h.agentLink(t, LinkRequest{
				IdempotencyKey: "atomic-resolve-link",
				FromMemoryID:   first.MemoryID,
				ToMemoryID:     second.MemoryID,
				RelationType:   domain.RelationTypeContradicts,
				Reason:         "se contradicen",
			})
			if err != nil {
				t.Fatalf("Link = %v", err)
			}
			before := fullStoreCounts(t, h.dbPath)

			store := &sqliteFailingStore{store: h.store, failOn: step}
			entry := NewAgentEntry(Dependencies{
				Store: store, Inspector: h.deps.Inspector, Clock: h.deps.Clock, IDs: h.deps.IDs,
				Detector: h.deps.Detector, SchemaVersion: h.deps.SchemaVersion,
			})
			_, err = entry.Resolve(context.Background(), ResolveRequest{
				Actor: agentActor(), IdempotencyKey: "atomic-resolve-" + step,
				CaseID: linked.CaseID, Resolution: domain.CaseResolutionDissolved,
				ResolutionReason: "contextos distintos",
			})
			if !errors.Is(err, errInjected) {
				t.Fatalf("Resolve = %v, want the injected failure", err)
			}
			if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
				t.Errorf("failed resolve at %s changed the store: %v -> %v", step, before, after)
			}
			if pending := pendingContradictions(t, h, first.ProjectID); len(pending) != 1 || pending[0].CaseID != linked.CaseID {
				t.Errorf("Pending after failed resolve = %+v, want the case still open", pending)
			}
		})
	}
	t.Run("save-relationship/InsertCase", func(t *testing.T) {
		h := newT5(t)
		folder := h.folder(t, "notes")
		first := h.saveSearch(t, "atomic-save-rel-a", "El motor de base de datos es SQLite.", folder)
		before := fullStoreCounts(t, h.dbPath)

		store := &sqliteFailingStore{store: h.store, failOn: "InsertCase"}
		entry := NewAgentEntry(Dependencies{
			Store: store, Inspector: h.deps.Inspector, Clock: h.deps.Clock, IDs: h.deps.IDs,
			Detector: h.deps.Detector, SchemaVersion: h.deps.SchemaVersion,
		})
		req := completeSave("atomic-save-rel", "El motor de base de datos no es SQLite.", folder)
		req.Actor = agentActor()
		req.Relationships = []RelationshipInput{{Type: "contradicts", ToMemoryID: first.MemoryID, Reason: "se contradicen"}}
		_, err := entry.Save(context.Background(), req)
		if !errors.Is(err, errInjected) {
			t.Fatalf("Save = %v, want the injected failure", err)
		}
		if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
			t.Errorf("failed save relationship changed the store: %v -> %v", before, after)
		}
	})
}
