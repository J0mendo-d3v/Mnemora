package sqlite

import (
	"context"
	"database/sql"
	"encoding/json"
	"fmt"
	"net/url"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// seedTwoVersionMemory writes a project memory with two versions, so a
// deletion test has more than one version, index row and entity link to remove.
func seedTwoVersionMemory(t *testing.T, store *Store, memoryID domain.ID, at time.Time) {
	t.Helper()
	seedProjectMemory(t, store, "p1", memoryID, domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)
	second := mustVersion(t, validVersionInput(memoryID, domain.ID(string(memoryID)+"-v2"), 2, actorAgent(), at))
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.InsertVersion(ctx, second); err != nil {
			return err
		}
		record, err := tx.CurrentMemory(ctx, memoryID)
		if err != nil {
			return err
		}
		record.Version++
		record.CurrentVersion = 2
		return tx.UpdateMemory(ctx, record)
	})
}

func seedEntity(t *testing.T, store *Store, id domain.ID, name string) domain.Entity {
	t.Helper()
	entity, err := domain.NewEntity(name, "component", domain.ScopeProject, "p1", fixedTime())
	if err != nil {
		t.Fatalf("NewEntity(%s): %v", name, err)
	}
	entity = entity.WithID(id)
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.InsertEntity(ctx, entity)
		return err
	})
	return entity
}

func linkEntity(t *testing.T, store *Store, memoryID domain.ID, version int, entityID domain.ID) {
	t.Helper()
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.LinkEntity(ctx, port.MemoryEntityLink{
			MemoryID: memoryID, VersionNumber: version, EntityID: entityID,
		})
	})
}

func countRows(t *testing.T, store *Store, query string, args ...any) int {
	t.Helper()
	var n int
	if err := store.write.QueryRowContext(context.Background(), query, args...).Scan(&n); err != nil {
		t.Fatalf("%s: %v", query, err)
	}
	return n
}

// Step 1: DeleteMemory removes every row of one memory inside the authorised
// window, keeps every row of another memory and the shared entity, removes the
// exclusive entity and leaves no authorisation key behind.
func TestDeleteMemoryRemovesEveryRow(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedTwoVersionMemory(t, store, "memory-1", at)
	seedProjectMemory(t, store, "p1", "memory-2", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)

	exclusive := seedEntity(t, store, "entity-exclusive", "Exclusive")
	shared := seedEntity(t, store, "entity-shared", "Shared")
	linkEntity(t, store, "memory-1", 1, exclusive.ID())
	linkEntity(t, store, "memory-1", 2, exclusive.ID())
	linkEntity(t, store, "memory-1", 1, shared.ID())
	linkEntity(t, store, "memory-2", 1, shared.ID())

	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertEvidence(ctx, port.EvidenceRecord{
			ID: "ev-1", Version: 1, Actor: actorAgent(), CreatedAt: at,
			MemoryID: "memory-1", AddedAtVersion: 1, Kind: domain.EvidenceReport,
			Origin: domain.EvidenceOriginAgent, Excerpt: "evidence of memory-1",
		})
	})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertRelation(ctx, port.RelationRecord{
			ID: "rel-1", Version: 1, Actor: actorAgent(), CreatedAt: at,
			RelationType: domain.RelationTypeRelatesTo,
			FromMemoryID: "memory-1", ToMemoryID: "memory-2",
		})
	})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.PutConfirmation(ctx, port.ConfirmationRecord{
			ID: "conf-1", Version: 1, MemoryID: "memory-1", MemoryVersion: 1,
			Action: port.ActionApproveMemory, PersonID: "person-1", DeviceID: "device-1",
			CapturedAt: at, CreatedAt: at,
		})
	})

	beforeMemory2 := dumpMemoryRows(t, store, "memory-2")

	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.DeleteMemory(ctx, "memory-1")
	})

	for _, query := range []string{
		"SELECT count(*) FROM memories WHERE id = 'memory-1'",
		"SELECT count(*) FROM memory_versions WHERE memory_id = 'memory-1'",
		"SELECT count(*) FROM memory_entities WHERE memory_id = 'memory-1'",
		"SELECT count(*) FROM evidence WHERE memory_id = 'memory-1'",
		"SELECT count(*) FROM relations WHERE from_memory_id = 'memory-1' OR to_memory_id = 'memory-1'",
		"SELECT count(*) FROM user_confirmations WHERE memory_id = 'memory-1'",
		"SELECT count(*) FROM memory_search WHERE memory_id = 'memory-1'",
		"SELECT count(*) FROM entities WHERE id = 'entity-exclusive'",
		"SELECT count(*) FROM metadata WHERE key = 'deletion_authorization'",
	} {
		if got := countRows(t, store, query); got != 0 {
			t.Errorf("%s = %d, want 0", query, got)
		}
	}
	if got := countRows(t, store, "SELECT count(*) FROM entities WHERE id = 'entity-shared'"); got != 1 {
		t.Errorf("shared entity count = %d, want 1", got)
	}
	if got := countRows(t, store, "SELECT count(*) FROM memory_entities WHERE memory_id = 'memory-2'"); got != 1 {
		t.Errorf("memory-2 entity links = %d, want 1", got)
	}
	if after := dumpMemoryRows(t, store, "memory-2"); after != beforeMemory2 {
		t.Errorf("memory-2 changed during deletion:\nbefore: %s\nafter:  %s", beforeMemory2, after)
	}
}

// dumpMemoryRows renders every row that belongs to or names one memory, so a
// test can compare the other memory byte-equal before and after a deletion.
func dumpMemoryRows(t *testing.T, store *Store, memoryID domain.ID) string {
	t.Helper()
	queries := []string{
		"SELECT id || '|' || version || '|' || status FROM memories WHERE id = ?",
		"SELECT id || '|' || content FROM memory_versions WHERE memory_id = ? ORDER BY version_number",
		"SELECT entity_id FROM memory_entities WHERE memory_id = ? ORDER BY entity_id",
		"SELECT id FROM evidence WHERE memory_id = ? ORDER BY id",
		"SELECT id FROM relations WHERE from_memory_id = ? AND to_memory_id = ? ORDER BY id",
		"SELECT id FROM user_confirmations WHERE memory_id = ? ORDER BY id",
	}
	var parts []string
	for i, query := range queries {
		args := []any{string(memoryID)}
		if i == 4 {
			// A relation to another memory is legitimately removed with it.
			args = append(args, string(memoryID))
		}
		rows, err := store.write.QueryContext(context.Background(), query, args...)
		if err != nil {
			t.Fatalf("dump %s: %v", query, err)
		}
		for rows.Next() {
			var value string
			if err := rows.Scan(&value); err != nil {
				rows.Close()
				t.Fatalf("scan dump: %v", err)
			}
			parts = append(parts, value)
		}
		if err := rows.Err(); err != nil {
			rows.Close()
			t.Fatalf("dump rows: %v", err)
		}
		rows.Close()
	}
	return strings.Join(parts, ";")
}

// An unknown memory id is not_found and a deletion that fails rolls back
// everything it already did, including the authorisation key.
func TestDeleteMemoryUnknownAndRollback(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedTwoVersionMemory(t, store, "memory-1", at)

	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.DeleteMemory(ctx, "missing")
	})
	wantCode(t, err, domain.CodeNotFound, "memory_id")

	// An open case naming the memory makes the deletion fail and leaves every
	// row of memory-1 and the authorisation key untouched.
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, newApprovalCase("memory-1", "p1", at))
	})
	err = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.DeleteMemory(ctx, "memory-1")
	})
	wantCode(t, err, domain.CodeInvalidInput, "open_cases")
	for _, query := range []string{
		"SELECT count(*) FROM memories WHERE id = 'memory-1'",
		"SELECT count(*) FROM memory_versions WHERE memory_id = 'memory-1'",
		"SELECT count(*) FROM memory_search WHERE memory_id = 'memory-1'",
	} {
		if got := countRows(t, store, query); got == 0 {
			t.Errorf("%s = 0 after a refused deletion, want the rows intact", query)
		}
	}
	if got := countRows(t, store, "SELECT count(*) FROM metadata WHERE key = 'deletion_authorization'"); got != 0 {
		t.Errorf("authorisation key after a refused deletion = %d, want 0", got)
	}
}

// An open replacement case of another memory proposing this one refuses the
// deletion with invalid_input on open_cases and leaves the memory intact.
func TestDeleteMemoryRefusesReplacementCaseNaming(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedTwoVersionMemory(t, store, "memory-1", at)
	seedProjectMemory(t, store, "p1", "memory-2", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, port.CaseRecord{
			ID: "case-replacement", Version: 1, Actor: actorAgent(), CreatedAt: at,
			Kind: domain.CaseKindApproval, CauseCode: domain.CaseCauseVoluntaryProposal,
			ProjectID: "p1", MemoryID: "memory-2",
			ProposedChange:      "replacement_memory_id=memory-1\nreplacement_memory_type=semantic",
			ProposedFields:      []string{"replacement"},
			ProposedForMemoryID: "memory-2", ProposedForVersion: 1,
			Status: domain.CaseStatusOpen,
		})
	})
	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.DeleteMemory(ctx, "memory-1")
	})
	wantCode(t, err, domain.CodeInvalidInput, "open_cases")
	if got := countRows(t, store, "SELECT count(*) FROM memories WHERE id = 'memory-1'"); got != 1 {
		t.Errorf("memory-1 rows after a refused deletion = %d, want 1", got)
	}
	if got := countRows(t, store, "SELECT count(*) FROM metadata WHERE key = 'deletion_authorization'"); got != 0 {
		t.Errorf("authorisation key after a refused deletion = %d, want 0", got)
	}
}

// A failure inside the deletion window rolls back every row and leaves no
// authorisation key behind.
func TestDeleteMemoryRollsBackInsideDeletionWindow(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedTwoVersionMemory(t, store, "memory-1", at)
	if _, err := store.write.ExecContext(context.Background(), `CREATE TRIGGER fail_versions
		BEFORE DELETE ON memory_versions BEGIN SELECT RAISE(ABORT, 'blocked versions'); END`); err != nil {
		t.Fatalf("create trigger: %v", err)
	}
	before := dumpMemoryRows(t, store, "memory-1")
	beforeSearch := countRows(t, store, "SELECT count(*) FROM memory_search WHERE memory_id = 'memory-1'")
	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.DeleteMemory(ctx, "memory-1")
	})
	if err == nil || !strings.Contains(err.Error(), "blocked versions") {
		t.Fatalf("DeleteMemory with a failing trigger = %v, want the trigger abort", err)
	}
	if after := dumpMemoryRows(t, store, "memory-1"); after != before {
		t.Errorf("rows changed after a rolled back deletion:\nbefore: %s\nafter:  %s", before, after)
	}
	if got := countRows(t, store, "SELECT count(*) FROM memory_search WHERE memory_id = 'memory-1'"); got != beforeSearch {
		t.Errorf("memory_search rows after rollback = %d, want %d", got, beforeSearch)
	}
	if got := countRows(t, store, "SELECT count(*) FROM metadata WHERE key = 'deletion_authorization'"); got != 0 {
		t.Errorf("authorisation key after a rolled back deletion = %d, want 0", got)
	}
}

// DeletionMark round trips through the database, and FindDeletionMark answers
// not_found for a memory that was never deleted.
func TestDeletionMarkRoundTrip(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	mark := port.DeletionMark{
		MemoryID:           "memory-1",
		MemoryType:         domain.MemoryTypeSemantic,
		Scope:              domain.ScopeProject,
		ProjectID:          "p1",
		OriginProjectID:    "p1",
		CreatedAt:          at,
		CreatedBy:          actorAgent(),
		LastStatus:         domain.StatusActive,
		ProvenanceLevel:    domain.ProvenanceDeclared,
		Authority:          domain.AuthorityAgentDeclared,
		VersionCount:       2,
		ValidFrom:          at,
		ReplacedMemoryIDs:  []domain.ID{"memory-0"},
		ReplacingMemoryIDs: []domain.ID{"memory-2"},
		DeletedAt:          at.Add(time.Hour),
		DeletedByPersonID:  "person-1",
		DeletedByDeviceID:  "device-1",
		ReasonCode:         domain.ReasonSensitiveData,
	}
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertDeletionMark(ctx, mark)
	})
	var got port.DeletionMark
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.FindDeletionMark(ctx, "memory-1")
		return err
	})
	if got.MemoryID != "memory-1" || got.MemoryType != domain.MemoryTypeSemantic ||
		got.Scope != domain.ScopeProject || got.ProjectID != "p1" || got.OriginProjectID != "p1" ||
		!got.CreatedAt.Equal(at) || got.CreatedBy != actorAgent() || got.LastStatus != domain.StatusActive ||
		got.ProvenanceLevel != domain.ProvenanceDeclared || got.Authority != domain.AuthorityAgentDeclared ||
		got.VersionCount != 2 || !got.ValidFrom.Equal(at) || got.ValidUntil != nil ||
		len(got.ReplacedMemoryIDs) != 1 || got.ReplacedMemoryIDs[0] != "memory-0" ||
		len(got.ReplacingMemoryIDs) != 1 || got.ReplacingMemoryIDs[0] != "memory-2" ||
		!got.DeletedAt.Equal(at.Add(time.Hour)) || got.DeletedByPersonID != "person-1" ||
		got.DeletedByDeviceID != "device-1" || got.ReasonCode != domain.ReasonSensitiveData {
		t.Errorf("deletion mark after round trip = %+v", got)
	}
	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.FindDeletionMark(ctx, "missing")
		return err
	})
	wantCode(t, err, domain.CodeNotFound, "memory_id")

	// A second mark for the same memory is refused.
	err = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertDeletionMark(ctx, mark)
	})
	wantCode(t, err, domain.CodeInvalidInput, "memory_id")
}

// Step 2: BlankClosedCaseText clears the text of closed cases naming the
// memory in memory_id or second_memory_id and keeps their closure; open cases
// are left untouched.
func TestBlankClosedCaseText(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)
	seedProjectMemory(t, store, "p1", "memory-2", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)
	seedProjectMemory(t, store, "p1", "memory-3", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)

	closed := newContradictionCase("case-closed", "p1", "memory-1", "memory-2", at)
	open := newContradictionCase("case-open", "p1", "memory-2", "memory-3", at)
	open.ID = "case-open"
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.InsertCase(ctx, closed); err != nil {
			return err
		}
		return tx.InsertCase(ctx, open)
	})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.CloseCase(ctx, port.CaseClosure{
			CaseID: closed.ID, Resolution: domain.CaseResolutionDissolved,
			ResolutionReason: "different contexts", Actor: actorPerson(), ResolvedAt: at.Add(time.Hour),
		})
		return err
	})

	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.BlankClosedCaseText(ctx, "memory-1")
	})

	var reason, resolutionReason, resolution, resolvedBy, resolvedAt string
	if err := store.write.QueryRowContext(context.Background(), `SELECT
		COALESCE(reason, ''), COALESCE(resolution_reason, ''), COALESCE(resolution, ''),
		COALESCE(resolved_by_person_id, ''), COALESCE(resolved_at, '')
		FROM pending_cases WHERE id = 'case-closed'`).Scan(
		&reason, &resolutionReason, &resolution, &resolvedBy, &resolvedAt); err != nil {
		t.Fatalf("read closed case: %v", err)
	}
	if reason != "" || resolutionReason != "" {
		t.Errorf("closed case text after blanking = %q/%q, want blank", reason, resolutionReason)
	}
	if resolution != "dissolved" || resolvedBy != "person-1" || resolvedAt != "2026-01-02T04:04:05.000000000Z" {
		t.Errorf("closed case closure after blanking = %q/%q/%q", resolution, resolvedBy, resolvedAt)
	}
	var openReason string
	if err := store.write.QueryRowContext(context.Background(),
		"SELECT reason FROM pending_cases WHERE id = 'case-open'").Scan(&openReason); err != nil {
		t.Fatalf("read open case: %v", err)
	}
	if openReason != "the two memories disagree" {
		t.Errorf("open case reason after blanking = %q, want untouched", openReason)
	}
}

// Step 3: RedactIdempotencyFor reduces the keys whose result names the memory:
// its own save, a duplicate_of of it and another memory's candidate list; an
// unrelated row stays byte-equal and delete keys are never touched.
func TestRedactIdempotencyFor(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	rows := []port.IdempotencyRecord{
		{Key: "own-save", Operation: "save", Fingerprint: "fp-own",
			Result: []byte(`{"memory_id":"memory-1","version":1,"status":"active"}`)},
		{Key: "duplicate-save", Operation: "save", Fingerprint: "fp-dup",
			Result: []byte(`{"memory_id":"memory-2","duplicate_of":"memory-1"}`)},
		{Key: "candidate-save", Operation: "save", Fingerprint: "fp-cand",
			Result: []byte(`{"memory_id":"memory-3","candidates":[{"memory_id":"memory-1","content":"cue"},{"memory_id":"memory-4","content":"other"}]}`)},
		{Key: "unrelated-save", Operation: "save", Fingerprint: "fp-unrelated",
			Result: []byte(`{"memory_id":"memory-5","candidates":[{"memory_id":"memory-6"}]}`)},
		{Key: "delete-key", Operation: "delete", Fingerprint: "",
			Result: []byte(`{"memory_id":"memory-1","deleted":true}`)},
		{Key: "nested-object", Operation: "status", Fingerprint: "fp-status",
			Result: []byte(`{"project":{"candidates":[{"memory_id":"memory-1","state":"possible_match"}],"linked":true},"count":2}`)},
	}
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		for i := range rows {
			rows[i].CreatedAt = at
			if err := tx.InsertIdempotencyKey(ctx, rows[i]); err != nil {
				return err
			}
		}
		return nil
	})

	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.RedactIdempotencyFor(ctx, "memory-1", nil)
	})

	check := func(key string) port.IdempotencyRecord {
		t.Helper()
		var got port.IdempotencyRecord
		inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
			var err error
			got, err = tx.FindIdempotencyKey(ctx, key)
			return err
		})
		return got
	}

	own := check("own-save")
	if own.Fingerprint != "" || len(own.Result) != 0 || own.Operation != "save" {
		t.Errorf("own save key after redaction = %+v, want reduced to key and operation", own)
	}
	dup := check("duplicate-save")
	if dup.Fingerprint != "" || len(dup.Result) != 0 {
		t.Errorf("duplicate save key after redaction = %+v, want reduced", dup)
	}
	unrelated := check("unrelated-save")
	if unrelated.Fingerprint != rows[3].Fingerprint || string(unrelated.Result) != string(rows[3].Result) {
		t.Errorf("unrelated key changed: %+v", unrelated)
	}
	deleted := check("delete-key")
	if string(deleted.Result) != string(rows[4].Result) {
		t.Errorf("delete key changed: %+v", deleted)
	}

	candidate := check("candidate-save")
	if candidate.Fingerprint != "fp-cand" {
		t.Errorf("candidate save fingerprint = %q, want kept", candidate.Fingerprint)
	}
	var candidatePayload struct {
		MemoryID   string           `json:"memory_id"`
		Candidates []map[string]any `json:"candidates"`
	}
	if err := json.Unmarshal(candidate.Result, &candidatePayload); err != nil {
		t.Fatalf("decode candidate save result %q: %v", candidate.Result, err)
	}
	if candidatePayload.MemoryID != "memory-3" || len(candidatePayload.Candidates) != 1 ||
		candidatePayload.Candidates[0]["memory_id"] != "memory-4" {
		t.Errorf("candidate save after redaction = %s", candidate.Result)
	}

	nested := check("nested-object")
	if nested.Fingerprint != "fp-status" {
		t.Errorf("nested fingerprint = %q, want kept", nested.Fingerprint)
	}
	var nestedPayload struct {
		Project map[string]any `json:"project"`
		Count   int            `json:"count"`
	}
	if err := json.Unmarshal(nested.Result, &nestedPayload); err != nil {
		t.Fatalf("decode nested result %q: %v", nested.Result, err)
	}
	candidates, _ := nestedPayload.Project["candidates"].([]any)
	if len(candidates) != 0 {
		t.Errorf("nested candidates after redaction = %v, want the element dropped", candidates)
	}
	if nestedPayload.Project["linked"] != true || nestedPayload.Count != 2 {
		t.Errorf("nested result lost unrelated data: %s", nested.Result)
	}

	// A field naming the memory as a string becomes null and the rest stays.
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertIdempotencyKey(ctx, port.IdempotencyRecord{
			Key: "field-null", Operation: "get", Fingerprint: "fp-field",
			Result: []byte(`{"memory":{"id":"memory-1"},"other":"kept"}`), CreatedAt: at,
		})
	})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.RedactIdempotencyFor(ctx, "memory-1", nil)
	})
	field := check("field-null")
	var fieldPayload map[string]any
	if err := json.Unmarshal(field.Result, &fieldPayload); err != nil {
		t.Fatalf("decode field result %q: %v", field.Result, err)
	}
	if fieldPayload["memory"] != nil || fieldPayload["other"] != "kept" {
		t.Errorf("field result after redaction = %s, want memory null and other kept", field.Result)
	}

	// A bare string equal to the id inside a nested array is dropped and the
	// rest of the result with its fingerprint is kept; an id the removal cannot
	// reach, or invalid JSON naming the id, reduces the whole key; invalid JSON
	// without the id stays byte-equal.
	extra := []port.IdempotencyRecord{
		{Key: "nested-array", Operation: "save", Fingerprint: "fp-array",
			Result: []byte(`{"MemoryID":"m2","Info":{"ids":["memory-1","memory-3"],"Cue":"text"}}`), CreatedAt: at},
		{Key: "object-key", Operation: "save", Fingerprint: "fp-key",
			Result: []byte(`{"memory-1":{"note":"x"},"kept":true}`), CreatedAt: at},
		{Key: "unreachable", Operation: "save", Fingerprint: "fp-unreachable",
			Result: []byte(`{"items":[{"memory-1":{"nested":true}}],"kept":true}`), CreatedAt: at},
		{Key: "invalid-json-id", Operation: "save", Fingerprint: "fp-invalid",
			Result: []byte(`{"broken":"memory-1"`), CreatedAt: at},
		{Key: "invalid-json-other", Operation: "save", Fingerprint: "fp-invalid-other",
			Result: []byte(`{"broken":"other"`), CreatedAt: at},
	}
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		for i := range extra {
			if err := tx.InsertIdempotencyKey(ctx, extra[i]); err != nil {
				return err
			}
		}
		return nil
	})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.RedactIdempotencyFor(ctx, "memory-1", nil)
	})
	array := check("nested-array")
	if array.Fingerprint != "fp-array" {
		t.Errorf("nested array fingerprint = %q, want kept", array.Fingerprint)
	}
	var arrayPayload struct {
		MemoryID string `json:"MemoryID"`
		Info     struct {
			IDs []string `json:"ids"`
			Cue string   `json:"Cue"`
		} `json:"Info"`
	}
	if err := json.Unmarshal(array.Result, &arrayPayload); err != nil {
		t.Fatalf("decode nested array result %q: %v", array.Result, err)
	}
	if arrayPayload.MemoryID != "m2" || len(arrayPayload.Info.IDs) != 1 ||
		arrayPayload.Info.IDs[0] != "memory-3" || arrayPayload.Info.Cue != "text" {
		t.Errorf("nested array result after redaction = %s", array.Result)
	}
	for _, key := range []string{"object-key", "unreachable", "invalid-json-id"} {
		reducedRow := check(key)
		if reducedRow.Fingerprint != "" || len(reducedRow.Result) != 0 {
			t.Errorf("%s after redaction = %+v, want reduced", key, reducedRow)
		}
	}
	invalidOther := check("invalid-json-other")
	if invalidOther.Fingerprint != "fp-invalid-other" ||
		string(invalidOther.Result) != string(extra[4].Result) {
		t.Errorf("invalid JSON without the id changed: %+v", invalidOther)
	}
}

// Step 4: a raw DELETE on memories outside the authorised window is refused by
// the database; inside the window it is allowed.
func TestMemoriesDeleteRequiresAuthorisation(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedTwoVersionMemory(t, store, "memory-1", at)

	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		sqlTx, err := tx.(*msTx).begin()
		if err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, "DELETE FROM memories WHERE id = 'memory-1'")
		return err
	})
	if err == nil || !strings.Contains(err.Error(), "immutable: memories") {
		t.Errorf("raw delete outside the window = %v, want immutability refusal", err)
	}
	if got := countRows(t, store, "SELECT count(*) FROM memories WHERE id = 'memory-1'"); got != 1 {
		t.Errorf("memory-1 rows after a refused delete = %d, want 1", got)
	}
}

// A v3 file whose foreign keys are already broken fails the v4 migration: the
// transaction rolls back, schema_version stays 3, the rows stay as they were
// and the migration connection still carries foreign keys on.
func TestFailedV4MigrationLeavesV3IntactAndForeignKeysOn(t *testing.T) {
	path := filepath.Join(t.TempDir(), "mnemora.db")
	buildV3File(t, path)
	raw := rawOpen(t, path, url.Values{"_pragma": {"busy_timeout(1000)", "foreign_keys(0)"}})
	execRaw(t, raw, `INSERT INTO evidence (id, version, actor_kind, agent_id, device_id, created_at,
		memory_id, added_at_version, kind, origin, excerpt)
		VALUES('ev-dangling', 1, 'agent', 'agent-1', 'device-1', '2026-01-02T03:04:05.000000000Z',
			'missing-memory', 1, 'report', 'agent', 'dangling evidence')`)
	if err := raw.Close(); err != nil {
		t.Fatalf("close v3 file: %v", err)
	}

	if _, err := Open(context.Background(), path, testOptions()); err == nil {
		t.Fatal("Open succeeded over a v3 file with a dangling foreign key")
	}

	check := rawOpen(t, path, url.Values{"mode": {"ro"}, "_pragma": {"busy_timeout(1000)"}})
	defer check.Close()
	var version string
	if err := check.QueryRow("SELECT value FROM metadata WHERE key = 'schema_version'").Scan(&version); err != nil {
		t.Fatalf("read schema_version after failed migration: %v", err)
	}
	if version != "3" {
		t.Errorf("schema_version after failed migration = %q, want 3", version)
	}
	var marks, evidence int
	if err := check.QueryRow("SELECT count(*) FROM sqlite_schema WHERE name = 'deletion_marks'").Scan(&marks); err != nil {
		t.Fatalf("count deletion_marks: %v", err)
	}
	if marks != 0 {
		t.Error("a v4 table survived the failed migration")
	}
	if err := check.QueryRow("SELECT count(*) FROM evidence").Scan(&evidence); err != nil {
		t.Fatalf("count evidence: %v", err)
	}
	if evidence != 2 {
		t.Errorf("evidence rows after failed migration = %d, want the 2 rows as they were", evidence)
	}

	// The pool connection used by the failed migration carries foreign keys
	// on again: the pragma is not left off after the refusal.
	conn, err := sql.Open("sqlite", storeDSN(path, time.Second, false))
	if err != nil {
		t.Fatalf("open pool: %v", err)
	}
	defer conn.Close()
	var on int
	if err := conn.QueryRow("PRAGMA foreign_keys").Scan(&on); err != nil {
		t.Fatalf("read foreign_keys: %v", err)
	}
	if on != 1 {
		t.Errorf("foreign_keys on the pool connection = %d, want 1", on)
	}
}

// Step 1 of E5T2a follow-up: a link answer names the relation and the case,
// so its key is reduced when either related id is passed; a link key of other
// memories stays byte-equal.
func TestRedactIdempotencyForRelatedIDs(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	rows := []port.IdempotencyRecord{
		{Key: "link-key", Operation: "link", Fingerprint: "fp-link",
			Result: []byte(`{"RelationID":"r1","CaseID":"c1"}`)},
		{Key: "other-link", Operation: "link", Fingerprint: "fp-other",
			Result: []byte(`{"RelationID":"r9","CaseID":"c9"}`)},
		{Key: "resolve-key", Operation: "resolve", Fingerprint: "fp-resolve",
			Result: []byte(`{"CaseID":"c1","status":"closed"}`)},
	}
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		for i := range rows {
			rows[i].CreatedAt = at
			if err := tx.InsertIdempotencyKey(ctx, rows[i]); err != nil {
				return err
			}
		}
		return nil
	})

	check := func(key string) port.IdempotencyRecord {
		t.Helper()
		var got port.IdempotencyRecord
		inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
			var err error
			got, err = tx.FindIdempotencyKey(ctx, key)
			return err
		})
		return got
	}

	for _, test := range []struct {
		name               string
		relatedIDs         []domain.ID
		wantResolveReduced bool
	}{
		{"relation id", []domain.ID{"r1"}, false},
		{"case id", []domain.ID{"c1"}, true},
	} {
		t.Run(test.name, func(t *testing.T) {
			// Restore the rows so each case starts from the original state.
			inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
				sqlTx, err := tx.(*msTx).begin()
				if err != nil {
					return err
				}
				if _, err := sqlTx.ExecContext(ctx, `UPDATE idempotency_keys SET fingerprint = ?, result = ? WHERE key = 'link-key'`,
					"fp-link", []byte(`{"RelationID":"r1","CaseID":"c1"}`)); err != nil {
					return err
				}
				_, err = sqlTx.ExecContext(ctx, `UPDATE idempotency_keys SET fingerprint = ?, result = ? WHERE key = 'resolve-key'`,
					"fp-resolve", []byte(`{"CaseID":"c1","status":"closed"}`))
				return err
			})
			inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
				return tx.RedactIdempotencyFor(ctx, "memory-1", test.relatedIDs)
			})
			link := check("link-key")
			if link.Fingerprint != "" || len(link.Result) != 0 {
				t.Errorf("link key after redaction = %+v, want reduced", link)
			}
			other := check("other-link")
			if other.Fingerprint != "fp-other" || string(other.Result) != string(rows[1].Result) {
				t.Errorf("other link key changed: %+v", other)
			}
			resolve := check("resolve-key")
			reduced := resolve.Fingerprint == "" && len(resolve.Result) == 0
			if reduced != test.wantResolveReduced {
				t.Errorf("resolve key after redaction = %+v, want reduced=%v by the related ids",
					resolve, test.wantResolveReduced)
			}
		})
	}

	// Nested-object removal still happens by the memory id only: a linked
	// key that names a related id nested is not rewritten through it.
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertIdempotencyKey(ctx, port.IdempotencyRecord{
			Key: "nested-related", Operation: "save", Fingerprint: "fp-nested",
			Result: []byte(`{"memory_id":"memory-2","candidates":[{"memory_id":"c7"}],"kept":true}`), CreatedAt: at,
		})
	})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.RedactIdempotencyFor(ctx, "memory-1", []domain.ID{"c7"})
	})
	nested := check("nested-related")
	if nested.Fingerprint != "fp-nested" || string(nested.Result) !=
		`{"memory_id":"memory-2","candidates":[{"memory_id":"c7"}],"kept":true}` {
		t.Errorf("nested related id key changed: %+v", nested)
	}
}

// Step 2: CandidatesFor returns every memory proposing to replace memoryID,
// of any proposal state, ordered by id.
func TestCandidatesFor(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeDecision,
		domain.StatusActive, domain.DecisionPending, at)
	seedProjectMemory(t, store, "p1", "memory-2", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)
	seedProjectMemory(t, store, "p1", "memory-3", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)

	for _, tc := range []struct {
		id    domain.ID
		state domain.ProposalState
	}{
		{"memory-3", domain.ProposalRejected},
		{"memory-2", domain.ProposalPendingApproval},
	} {
		inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
			_, err := tx.(*msTx).exec(ctx, `UPDATE memories SET proposal_state = ?,
				proposal_for_memory_id = 'memory-1', proposal_for_version = 1 WHERE id = ?`,
				string(tc.state), string(tc.id))
			return err
		})
	}

	var got []port.MemoryRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.CandidatesFor(ctx, "memory-1")
		return err
	})
	if len(got) != 2 || got[0].ID != "memory-2" || got[1].ID != "memory-3" {
		t.Fatalf("CandidatesFor = %+v, want memory-2 then memory-3", got)
	}
	if got[0].ProposalState != domain.ProposalPendingApproval ||
		got[1].ProposalState != domain.ProposalRejected ||
		got[0].ProposalForMemoryID != "memory-1" || got[1].ProposalForMemoryID != "memory-1" {
		t.Errorf("CandidatesFor records = %+v", got)
	}
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		none, err := tx.CandidatesFor(ctx, "memory-2")
		if err != nil {
			return err
		}
		if len(none) != 0 {
			t.Errorf("CandidatesFor(memory-2) = %+v, want empty", none)
		}
		return nil
	})
}

// Step 2: ReplacementCasesNaming returns the open cases whose proposed_fields
// is exactly ["replacement"] and whose proposed_change first line is exactly
// "replacement_memory_id=<id>"; an id that is a prefix of another does not
// match.
func TestReplacementCasesNaming(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)
	seedProjectMemory(t, store, "p1", "memory-2", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)
	seedProjectMemory(t, store, "p2", "memory-9", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)

	makeCase := func(id domain.ID, projectID, memoryID, proposedFor domain.ID, cause domain.CaseCause, change string, fields []string) port.CaseRecord {
		return port.CaseRecord{
			ID: id, Version: 1, Actor: actorAgent(), CreatedAt: at,
			Kind: domain.CaseKindApproval, CauseCode: cause,
			ProjectID: projectID, MemoryID: memoryID,
			ProposedChange: change, ProposedFields: fields,
			ProposedForMemoryID: proposedFor, ProposedForVersion: 1,
			Status: domain.CaseStatusOpen,
		}
	}
	exact := makeCase("case-exact", "p1", "memory-1", "memory-1", domain.CaseCauseVoluntaryProposal,
		"replacement_memory_id=memory-1\nreplacement_memory_type=semantic",
		[]string{"replacement"})
	prefix := makeCase("case-prefix", "p1", "memory-2", "memory-2", domain.CaseCauseVoluntaryProposal,
		"replacement_memory_id=memory-10\nreplacement_memory_type=semantic",
		[]string{"replacement"})
	otherProject := makeCase("case-p2", "p2", "memory-9", "memory-9", domain.CaseCauseVoluntaryProposal,
		"replacement_memory_id=memory-1\nreplacement_memory_type=semantic",
		[]string{"replacement"})
	otherFields := makeCase("case-fields", "p1", "memory-1", "memory-1", domain.CaseCauseGlobalScope,
		"replacement_memory_id=memory-1\nreplacement_memory_type=semantic",
		[]string{"replacement", "retrieval_cue"})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		for _, record := range []port.CaseRecord{exact, prefix, otherProject, otherFields} {
			if err := record.Validate(); err != nil {
				return fmt.Errorf("validate %s: %w", record.ID, err)
			}
			if err := tx.InsertCase(ctx, record); err != nil {
				return fmt.Errorf("insert %s: %w", record.ID, err)
			}
		}
		return nil
	})

	var got []port.CaseRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.ReplacementCasesNaming(ctx, "memory-1")
		return err
	})
	if len(got) != 2 {
		t.Fatalf("ReplacementCasesNaming = %d cases, want 2: %+v", len(got), got)
	}
	ids := map[domain.ID]bool{}
	for _, record := range got {
		ids[record.ID] = true
	}
	if !ids["case-exact"] || !ids["case-p2"] {
		t.Errorf("ReplacementCasesNaming ids = %v, want case-exact and case-p2", ids)
	}
	if ids["case-prefix"] {
		t.Error("a prefix id matched replacement_memory_id=memory-10")
	}
	if ids["case-fields"] {
		t.Error("a case with other proposed_fields matched")
	}

	// A closed case is not returned.
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.CloseCase(ctx, port.CaseClosure{
			CaseID: "case-exact", Resolution: domain.CaseResolutionRejected,
			ResolutionReason: "not now", Actor: actorPerson(), ResolvedAt: at.Add(time.Hour),
		})
		return err
	})
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		got, err := tx.ReplacementCasesNaming(ctx, "memory-1")
		if err != nil {
			return err
		}
		if len(got) != 1 || got[0].ID != "case-p2" {
			t.Errorf("ReplacementCasesNaming after closing = %+v, want only case-p2", got)
		}
		return nil
	})
}
