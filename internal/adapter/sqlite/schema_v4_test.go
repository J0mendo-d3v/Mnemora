package sqlite

import (
	"bytes"
	"context"
	"database/sql"
	"fmt"
	"net/url"
	"path/filepath"
	"reflect"
	"sort"
	"strings"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// v4DumpTables lists every table of the schema, including the FTS index, so a
// migration test can compare a complete database row by row.
var v4DumpTables = []string{
	"projects", "project_locations", "memories", "memory_versions",
	"entities", "memory_entities", "user_confirmations", "idempotency_keys",
	"pending_cases", "relations", "evidence", "memory_search",
}

// dumpRows renders every table of db as a sorted list of row strings, so two
// databases (before and after a migration, or migrated and fresh) compare
// byte-equal.
func dumpRows(t *testing.T, db *sql.DB) map[string][]string {
	t.Helper()
	out := map[string][]string{}
	for _, table := range v4DumpTables {
		rows, err := db.Query("SELECT * FROM " + table)
		if err != nil {
			t.Fatalf("dump %s: %v", table, err)
		}
		cols, err := rows.Columns()
		if err != nil {
			rows.Close()
			t.Fatalf("columns %s: %v", table, err)
		}
		var list []string
		for rows.Next() {
			cells := make([]any, len(cols))
			pointers := make([]any, len(cols))
			for i := range cells {
				pointers[i] = &cells[i]
			}
			if err := rows.Scan(pointers...); err != nil {
				rows.Close()
				t.Fatalf("scan %s: %v", table, err)
			}
			parts := make([]string, len(cells))
			for i, cell := range cells {
				switch v := cell.(type) {
				case nil:
					parts[i] = "<nil>"
				case []byte:
					parts[i] = fmt.Sprintf("%q", string(v))
				default:
					parts[i] = fmt.Sprintf("%v", v)
				}
			}
			list = append(list, strings.Join(parts, "|"))
		}
		if err := rows.Err(); err != nil {
			rows.Close()
			t.Fatalf("rows %s: %v", table, err)
		}
		rows.Close()
		sort.Strings(list)
		out[table] = list
	}
	return out
}

// rawDump reads every table of a database file through a read-only connection
// that is closed before the store opens the same path.
func rawDump(t *testing.T, path string) map[string][]string {
	t.Helper()
	db := rawOpen(t, path, url.Values{"mode": {"ro"}, "_pragma": {"busy_timeout(1500)"}})
	dump := dumpRows(t, db)
	if err := db.Close(); err != nil {
		t.Fatalf("close dump connection: %v", err)
	}
	return dump
}

// storeDump reads every table through the store's own write pool.
func storeDump(t *testing.T, store *Store) map[string][]string {
	t.Helper()
	return dumpRows(t, store.write)
}

// TestT177MigratesV3KeepingEveryRow builds a real schema_version 3 file with
// rows in every table, reopens it through the store and expects schema version
// 4, an empty deletion_marks table and every existing row byte-equal.
func TestT177MigratesV3KeepingEveryRow(t *testing.T) {
	path := filepath.Join(t.TempDir(), "mnemora.db")
	buildV3File(t, path)

	before := rawDump(t, path)
	store := openStoreAt(t, path, testOptions())

	var version string
	if err := store.write.QueryRowContext(context.Background(),
		"SELECT value FROM metadata WHERE key = 'schema_version'").Scan(&version); err != nil {
		t.Fatalf("read schema_version: %v", err)
	}
	if version != fmt.Sprint(SchemaVersion) {
		t.Fatalf("schema_version after migration = %q, want %d", version, SchemaVersion)
	}
	var marks int
	if err := store.write.QueryRowContext(context.Background(),
		"SELECT count(*) FROM deletion_marks").Scan(&marks); err != nil {
		t.Fatalf("count deletion_marks: %v", err)
	}
	if marks != 0 {
		t.Errorf("deletion_marks rows after migration = %d, want 0", marks)
	}

	after := storeDump(t, store)
	if len(before) != len(after) {
		t.Fatalf("table count before/after = %d/%d", len(before), len(after))
	}
	for _, table := range v4DumpTables {
		beforeRows := before[table]
		if table == "memory_versions" {
			// v5 adds the informative commit column, NULL for older rows.
			beforeRows = appendCommitColumn(beforeRows)
		}
		if !reflect.DeepEqual(beforeRows, after[table]) {
			t.Errorf("table %s changed during migration:\nbefore: %v\nafter:  %v",
				table, beforeRows, after[table])
		}
	}
}

// buildV3File writes a real schema_version 3 file with rows in every table:
// projects, memories with two versions, entities and links, confirmations,
// idempotency keys, open and closed cases (with text), relations, evidence and
// the E2 text index.
func buildV3File(t *testing.T, path string) {
	t.Helper()
	buildV2File(t, path)
	raw := rawOpen(t, path, url.Values{"_pragma": {"busy_timeout(1000)"}})
	for _, statement := range schemaV3 {
		execRaw(t, raw, statement)
	}
	execRaw(t, raw, "UPDATE metadata SET value = '3' WHERE key = 'schema_version'")
	ts := "2026-01-02T03:04:05.000000000Z"
	execRaw(t, raw, `INSERT INTO entities(id, version, created_at, project_id, name, normalized_name, kind, scope)
		VALUES('ent-1', 1, ?, 'p1', 'SQLite', 'sqlite', 'technology', 'project')`, ts)
	execRaw(t, raw, `INSERT INTO memory_entities(memory_id, version_number, entity_id)
		VALUES('note-1', 1, 'ent-1')`)
	execRaw(t, raw, `INSERT INTO project_locations(id, version, project_id, kind, path, created_at)
		VALUES('p1-loc', 1, 'p1', 'path', '/work/repo', ?)`, ts)
	execRaw(t, raw, `INSERT INTO user_confirmations(id, version, actor_kind, created_at, memory_id, memory_version,
		project_id, location_id, action, person_id, device_id, captured_at)
		VALUES('conf-1', 1, 'person', ?, NULL, NULL, 'p1', 'p1-loc', 'confirm_project_link',
			'person-1', 'device-1', ?)`, ts, ts)
	execRaw(t, raw, `INSERT INTO idempotency_keys(key, operation, fingerprint, result, created_at)
		VALUES('key-1', 'save', 'fingerprint-1', X'0102', ?)`, ts)
	execRaw(t, raw, `INSERT INTO pending_cases(id, version, actor_kind, agent_id, device_id, created_at,
		kind, cause_code, project_id, memory_id, second_memory_id, reason, proposed_change, status,
		resolution, resolution_reason, resolved_by_actor_kind, resolved_by_person_id,
		resolved_by_device_id, resolved_at)
		VALUES('case-closed-1', 2, 'agent', 'agent-1', 'device-1', ?, 'mechanical', 'duplicate', 'p1',
			'note-1', 'decision-active', 'the duplicate reason', 'the proposed change', 'closed', 'cause_gone',
			'the earlier cause is gone', 'person', 'person-1', 'device-1', ?)`, ts, ts)
	execRaw(t, raw, `INSERT INTO pending_cases(id, version, actor_kind, person_id, device_id, created_at,
		kind, cause_code, project_id, memory_id, status)
		VALUES('case-open-1', 1, 'person', 'person-1', 'device-1', ?, 'approval',
			'unconfirmed_decision', 'p1', 'decision-active', 'open')`, ts)
	execRaw(t, raw, `INSERT INTO relations(id, version, actor_kind, agent_id, device_id, created_at,
		relation_type, from_memory_id, to_memory_id, reason)
		VALUES('rel-1', 1, 'agent', 'agent-1', 'device-1', ?, 'relates_to', 'decision-active', 'note-1', NULL)`, ts)
	execRaw(t, raw, `INSERT INTO evidence(id, version, actor_kind, agent_id, device_id, created_at,
		memory_id, added_at_version, kind, origin, excerpt)
		VALUES('ev-1', 1, 'agent', 'agent-1', 'device-1', ?, 'note-1', 1, 'report', 'agent', 'evidence text')`, ts)
	if err := raw.Close(); err != nil {
		t.Fatalf("close v3 file: %v", err)
	}
}

// schemaDump renders every object SQLite stores for the schema: tables,
// indexes and triggers, ordered by name, so a migrated file compares equal to
// a freshly created one.
func schemaDump(t *testing.T, db *sql.DB) []string {
	t.Helper()
	rows, err := db.Query(`SELECT type, name, COALESCE(sql, '') FROM sqlite_schema
		WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name`)
	if err != nil {
		t.Fatalf("read sqlite_schema: %v", err)
	}
	defer rows.Close()
	var out []string
	for rows.Next() {
		var kind, name, sqlText string
		if err := rows.Scan(&kind, &name, &sqlText); err != nil {
			t.Fatalf("scan sqlite_schema: %v", err)
		}
		out = append(out, kind+"|"+name+"|"+sqlText)
	}
	if err := rows.Err(); err != nil {
		t.Fatalf("sqlite_schema rows: %v", err)
	}
	return out
}

// A migrated v3 file has exactly the schema of a fresh v4 file: every table,
// index and trigger matches by name and definition.
func TestT177MigratedSchemaEqualsFreshSchema(t *testing.T) {
	path := filepath.Join(t.TempDir(), "mnemora.db")
	buildV3File(t, path)
	migrated := openStoreAt(t, path, testOptions())

	fresh, _ := newStore(t)
	if got, want := schemaDump(t, migrated.write), schemaDump(t, fresh.write); !reflect.DeepEqual(got, want) {
		t.Errorf("migrated schema differs from fresh:\nmigrated: %v\nfresh:    %v", got, want)
	}
}

// After the migration the stored text is still searchable through the
// rebuilt index, and the index has its secure deletion option on.
func TestT177MigratedSearchStillWorks(t *testing.T) {
	path := filepath.Join(t.TempDir(), "mnemora.db")
	buildV3File(t, path)
	store := openStoreAt(t, path, testOptions())

	var secureDelete string
	if err := store.write.QueryRowContext(context.Background(),
		`SELECT v FROM memory_search_config WHERE k = 'secure-delete'`).Scan(&secureDelete); err != nil {
		t.Fatalf("read secure-delete config: %v", err)
	}
	if secureDelete != "1" {
		t.Errorf("memory_search secure-delete = %q, want 1", secureDelete)
	}

	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		entries, err := tx.SearchText(ctx, port.TextQuery{
			Text: "sqlite", ProjectID: "p1", ScopeFilter: port.ScopeFilterBoth, At: fixedTime().Add(24 * time.Hour),
		})
		if err != nil {
			return err
		}
		if len(entries) == 0 {
			t.Error("SearchText after migration found nothing")
		}
		return nil
	})
	if err != nil {
		t.Fatalf("SearchText after migration: %v", err)
	}
}

// The v4 schema accepts a deletion mark with every field, refuses a reason
// outside the fixed list, and refuses UPDATE and DELETE on the mark.
func TestDeletionMarksAreImmutableAndReasonIsFixed(t *testing.T) {
	store, _ := newStore(t)
	ts := "2026-01-02T03:04:05.000000000Z"
	insert := `INSERT INTO deletion_marks (memory_id, memory_type, scope, project_id, origin_project_id,
		created_at, created_by_actor_kind, created_by_agent_id, created_by_device_id, last_status,
		provenance_level, authority, version_count, valid_from, valid_until, replaced_memory_ids,
		replacing_memory_ids, deleted_at, deleted_by_person_id, deleted_by_device_id, reason_code)
		VALUES (?, 'semantic', 'project', 'p1', 'p1', ?, 'agent', 'agent-1', 'device-1', 'active',
			'declared', 'agent_declared', 2, ?, NULL, '[]', '[]', ?, 'person-1', 'device-1', ?)`
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		sqlTx, err := tx.(*msTx).begin()
		if err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, insert, "memory-1", ts, ts, ts, "incorrect")
		return err
	})
	for _, reason := range []string{"other", "sensitive_data", "no_longer_useful", "duplicate"} {
		inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
			sqlTx, err := tx.(*msTx).begin()
			if err != nil {
				return err
			}
			_, err = sqlTx.ExecContext(ctx, insert, "memory-"+reason, ts, ts, ts, reason)
			return err
		})
	}
	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		sqlTx, err := tx.(*msTx).begin()
		if err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, insert, "memory-bad", ts, ts, ts, "free text")
		return err
	})
	if err == nil || !strings.Contains(err.Error(), "ck_reason_code") {
		t.Errorf("free text reason = %v, want ck_reason_code refusal", err)
	}
	// The same memory cannot have two marks.
	err = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		sqlTx, err := tx.(*msTx).begin()
		if err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, insert, "memory-1", ts, ts, ts, "other")
		return err
	})
	if err == nil {
		t.Error("a second deletion mark for the same memory was accepted")
	}
	for _, statement := range []string{
		"UPDATE deletion_marks SET reason_code = 'other' WHERE memory_id = 'memory-1'",
		"DELETE FROM deletion_marks WHERE memory_id = 'memory-1'",
	} {
		err = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			sqlTx, err := tx.(*msTx).begin()
			if err != nil {
				return err
			}
			_, err = sqlTx.ExecContext(ctx, statement)
			return err
		})
		if err == nil || !strings.Contains(err.Error(), "immutable: deletion_marks") {
			t.Errorf("%s = %v, want immutability refusal", statement, err)
		}
	}
	var count int
	if err := store.write.QueryRowContext(context.Background(),
		"SELECT count(*) FROM deletion_marks").Scan(&count); err != nil {
		t.Fatalf("count marks: %v", err)
	}
	if count != 5 {
		t.Errorf("deletion_marks rows = %d, want 5", count)
	}
}

// A memory can be deleted while a case or another memory's proposal still
// names it; an insert that names a memory that does not exist is still
// refused, and a deleted identifier can never be reused.
func TestMemoryDeletionWithCasesAndProposalsAndInsertTriggers(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)
	seedProjectMemory(t, store, "p1", "memory-2", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)

	// memory-2 is a proposal for memory-1; memory-1 has a case naming it.
	record := validGlobalMemory("memory-2", at)
	_ = record
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.(*msTx).exec(ctx, `UPDATE memories SET proposal_state = 'pending_approval',
			proposal_for_memory_id = 'memory-1', proposal_for_version = 1 WHERE id = 'memory-2'`)
		return err
	})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, newApprovalCase("memory-1", "p1", at))
	})

	// An insert naming a missing memory is refused, as the lost foreign keys did.
	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		sqlTx, err := tx.(*msTx).begin()
		if err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, `INSERT INTO pending_cases(id, version, actor_kind, person_id,
			device_id, created_at, kind, cause_code, project_id, memory_id, status)
			VALUES('case-missing', 1, 'person', 'person-1', 'device-1', ?, 'approval',
				'unconfirmed_decision', 'p1', 'missing', 'open')`, "2026-01-02T03:04:05.000000000Z")
		return err
	})
	if err == nil || !strings.Contains(err.Error(), "foreign_key: memory_id") {
		t.Errorf("case naming missing memory = %v, want foreign_key: memory_id", err)
	}
	err = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		sqlTx, err := tx.(*msTx).begin()
		if err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, `UPDATE memories SET proposal_state = 'pending_approval',
			proposal_for_memory_id = 'missing', proposal_for_version = 1 WHERE id = 'memory-2'`)
		return err
	})
	if err == nil || !strings.Contains(err.Error(), "foreign_key: proposal_for_memory_id") {
		t.Errorf("proposal naming missing memory = %v, want foreign_key: proposal_for_memory_id", err)
	}

	// Delete memory-1 inside the authorised window, with the case and the
	// proposal still naming it: both tables must accept the deletion.
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		sqlTx, err := tx.(*msTx).begin()
		if err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx, "INSERT INTO metadata(key, value) VALUES(?, ?)",
			deletionAuthorizationKey, deletionAuthorizationValue); err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx, "DELETE FROM memory_versions WHERE memory_id = 'memory-1'"); err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx, "DELETE FROM memories WHERE id = 'memory-1'"); err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, "DELETE FROM metadata WHERE key = ?", deletionAuthorizationKey)
		return err
	})
	var remaining int
	if err := store.write.QueryRowContext(context.Background(),
		"SELECT count(*) FROM memories WHERE id = 'memory-1'").Scan(&remaining); err != nil {
		t.Fatalf("count memory-1: %v", err)
	}
	if remaining != 0 {
		t.Error("memory-1 survived the authorised deletion")
	}

	// A deleted identifier is never reused: writing a mark for it and then
	// inserting a new memory with that id is refused.
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		sqlTx, err := tx.(*msTx).begin()
		if err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, `INSERT INTO deletion_marks (memory_id, scope, project_id, created_at,
			created_by_actor_kind, created_by_agent_id, created_by_device_id, last_status, provenance_level, authority,
			version_count, valid_from, deleted_at, deleted_by_person_id, deleted_by_device_id, reason_code)
			VALUES('memory-1', 'project', 'p1', ?, 'agent', 'agent-1', 'device-1', 'active', 'declared', 'agent_declared',
				1, ?, ?, 'person-1', 'device-1', 'other')`,
			"2026-01-02T03:04:05.000000000Z", "2026-01-02T03:04:05.000000000Z", "2026-01-02T03:04:05.000000000Z")
		return err
	})
	record = port.MemoryRecord{
		ID: "memory-1", Version: 1, ProjectID: "p1", OriginProjectID: "p1",
		Scope: domain.ScopeProject, MemoryType: domain.MemoryTypeSemantic,
		Status: domain.StatusActive, CurrentVersion: 1,
		Authority: domain.AuthorityAgentDeclared, DecisionConfirmation: domain.DecisionNotApplicable,
		ValidFrom: at, UpdatedAt: at,
	}
	version := mustVersion(t, validVersionInput("memory-1", "memory-1-v1", 1, actorAgent(), at))
	err = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.PutMemory(ctx, record); err != nil {
			return err
		}
		return tx.InsertVersion(ctx, version)
	})
	wantCode(t, err, domain.CodeInvalidInput, "memory_id")
}

// The text of an already closed case can be blanked only inside the
// authorised deletion window; any other change to a closed case stays
// forbidden, also inside the window.
func TestClosedCaseTextBlanksOnlyInDeletionWindow(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeDecision,
		domain.StatusActive, domain.DecisionPending, at)
	seedProjectMemory(t, store, "p1", "memory-2", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)

	closed := newContradictionCase("case-closed", "p1", "memory-1", "memory-2", at)
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, closed)
	})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.CloseCase(ctx, port.CaseClosure{
			CaseID: closed.ID, Resolution: domain.CaseResolutionDissolved,
			ResolutionReason: "different contexts", Actor: actorPerson(), ResolvedAt: at.Add(time.Hour),
		})
		return err
	})

	blank := `UPDATE pending_cases SET reason = NULL, proposed_change = NULL, proposed_fields = NULL,
		missing_fields = NULL, resolution_reason = NULL WHERE id = 'case-closed'`
	// Outside the window the blanking is refused.
	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		sqlTx, err := tx.(*msTx).begin()
		if err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, blank)
		return err
	})
	if err == nil || !strings.Contains(err.Error(), "immutable: pending_cases") {
		t.Errorf("blanking a closed case outside the window = %v, want immutability refusal", err)
	}
	// Inside the window any other change to the closed case is still refused.
	for _, statement := range []string{
		"UPDATE pending_cases SET resolution = 'corrected' WHERE id = 'case-closed'",
		"UPDATE pending_cases SET resolved_by_person_id = 'other' WHERE id = 'case-closed'",
		"UPDATE pending_cases SET resolved_at = '2026-01-03T03:04:05.000000000Z' WHERE id = 'case-closed'",
		"UPDATE pending_cases SET memory_id = 'memory-2' WHERE id = 'case-closed'",
	} {
		err = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			sqlTx, err := tx.(*msTx).begin()
			if err != nil {
				return err
			}
			if _, err := sqlTx.ExecContext(ctx, "INSERT INTO metadata(key, value) VALUES(?, ?)",
				deletionAuthorizationKey, deletionAuthorizationValue); err != nil {
				return err
			}
			_, err = sqlTx.ExecContext(ctx, statement)
			return err
		})
		if err == nil || !strings.Contains(err.Error(), "immutable: pending_cases") {
			t.Errorf("%s inside the window = %v, want immutability refusal", statement, err)
		}
	}
	// A closed approval case with a proposal: inside the window its proposal
	// target must stay as it was or be cleared as a pair, never point at
	// another memory.
	approval := newApprovalCase("memory-1", "p1", at)
	approval.ID = "case-approval-closed"
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, approval)
	})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.CloseCase(ctx, port.CaseClosure{
			CaseID: approval.ID, Resolution: domain.CaseResolutionApproved,
			ResolutionReason: "the user approved it", Actor: actorPerson(), ResolvedAt: at.Add(time.Hour),
		})
		return err
	})
	blankText := `reason = NULL, proposed_change = NULL, proposed_fields = NULL,
		missing_fields = NULL, resolution_reason = NULL`
	for _, statement := range []string{
		"UPDATE pending_cases SET " + blankText + ", proposed_for_memory_id = 'memory-2' WHERE id = 'case-approval-closed'",
		"UPDATE pending_cases SET " + blankText + ", proposed_for_version = 2 WHERE id = 'case-approval-closed'",
		"UPDATE pending_cases SET " + blankText + ", proposed_for_memory_id = NULL WHERE id = 'case-approval-closed'",
		"UPDATE pending_cases SET " + blankText + ", proposed_for_version = NULL WHERE id = 'case-approval-closed'",
	} {
		err = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			sqlTx, err := tx.(*msTx).begin()
			if err != nil {
				return err
			}
			if _, err := sqlTx.ExecContext(ctx, "INSERT INTO metadata(key, value) VALUES(?, ?)",
				deletionAuthorizationKey, deletionAuthorizationValue); err != nil {
				return err
			}
			_, err = sqlTx.ExecContext(ctx, statement)
			return err
		})
		if err == nil || !strings.Contains(err.Error(), "immutable: pending_cases") {
			t.Errorf("%s inside the window = %v, want immutability refusal", statement, err)
		}
	}
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		sqlTx, err := tx.(*msTx).begin()
		if err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx, "INSERT INTO metadata(key, value) VALUES(?, ?)",
			deletionAuthorizationKey, deletionAuthorizationValue); err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx,
			`UPDATE pending_cases SET proposed_for_memory_id = NULL, proposed_for_version = NULL, `+
				blankText+` WHERE id = 'case-approval-closed'`); err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, "DELETE FROM metadata WHERE key = ?", deletionAuthorizationKey)
		return err
	})
	var proposalTarget sql.NullString
	var proposalVersion sql.NullInt64
	if err := store.write.QueryRowContext(context.Background(),
		"SELECT proposed_for_memory_id, proposed_for_version FROM pending_cases WHERE id = 'case-approval-closed'").
		Scan(&proposalTarget, &proposalVersion); err != nil {
		t.Fatalf("read cleared proposal: %v", err)
	}
	if proposalTarget.Valid || proposalVersion.Valid {
		t.Errorf("cleared proposal = %q/%v, want NULL/NULL", proposalTarget.String, proposalVersion)
	}

	// Inside the window the text is blanked and the resolution, resolver and
	// dates stay as they were.
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		sqlTx, err := tx.(*msTx).begin()
		if err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx, "INSERT INTO metadata(key, value) VALUES(?, ?)",
			deletionAuthorizationKey, deletionAuthorizationValue); err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx, blank); err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, "DELETE FROM metadata WHERE key = ?", deletionAuthorizationKey)
		return err
	})
	var reason, resolution, resolvedAt sql.NullString
	if err := store.write.QueryRowContext(context.Background(),
		"SELECT reason, resolution, resolved_at FROM pending_cases WHERE id = 'case-closed'").
		Scan(&reason, &resolution, &resolvedAt); err != nil {
		t.Fatalf("read closed case: %v", err)
	}
	if reason.Valid {
		t.Errorf("closed case reason after blanking = %q, want NULL", reason.String)
	}
	if resolution.String != "dissolved" || resolvedAt.String != "2026-01-02T04:04:05.000000000Z" {
		t.Errorf("blanking changed the closure: resolution %q, resolved_at %q", resolution.String, resolvedAt.String)
	}
}

// T176 at storage level: a unique marker word deleted from the text index is
// gone from the bytes of the database, -wal and -shm after a checkpoint. The
// index carries the secure deletion option, without which the word survives.
func TestT176DeletedMarkerLeavesNoBytesInDatabaseFiles(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "mnemora.db")
	store := openStoreAt(t, path, testOptions())
	var secureDelete string
	if err := store.write.QueryRowContext(context.Background(),
		`SELECT v FROM memory_search_config WHERE k = 'secure-delete'`).Scan(&secureDelete); err != nil {
		t.Fatalf("read secure-delete config: %v", err)
	}
	if secureDelete != "1" {
		t.Fatalf("memory_search secure-delete = %q, want 1", secureDelete)
	}
	at := fixedTime()
	seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)
	marker := "ZEBRAQUUXMARKER"
	in := validVersionInput("memory-1", "memory-1-v1", 1, actorAgent(), at)
	in.Content = "the unique word " + marker + " appears only here"
	version := mustVersion(t, in)
	// Replace the seeded version content with the marker word.
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		sqlTx, err := tx.(*msTx).begin()
		if err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx, "INSERT INTO metadata(key, value) VALUES(?, ?)",
			deletionAuthorizationKey, deletionAuthorizationValue); err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx, "DELETE FROM memory_versions WHERE memory_id = 'memory-1'"); err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx, "DELETE FROM memories WHERE id = 'memory-1'"); err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx, "DELETE FROM metadata WHERE key = ?", deletionAuthorizationKey); err != nil {
			return err
		}
		if err := tx.PutMemory(ctx, port.MemoryRecord{
			ID: "memory-1", Version: 1, ProjectID: "p1", OriginProjectID: "p1",
			Scope: domain.ScopeProject, MemoryType: domain.MemoryTypeSemantic,
			Status: domain.StatusActive, CurrentVersion: 1,
			Authority: domain.AuthorityAgentDeclared, DecisionConfirmation: domain.DecisionNotApplicable,
			ValidFrom: at, UpdatedAt: at,
		}); err != nil {
			return err
		}
		return tx.InsertVersion(ctx, version)
	})
	if _, err := store.write.ExecContext(context.Background(), "PRAGMA wal_checkpoint(TRUNCATE)"); err != nil {
		t.Fatalf("checkpoint: %v", err)
	}
	if !bytes.Contains(readFile(t, path), []byte(marker)) {
		t.Fatal("test setup: marker not found in the database file after checkpoint")
	}

	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		sqlTx, err := tx.(*msTx).begin()
		if err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx, "INSERT INTO metadata(key, value) VALUES(?, ?)",
			deletionAuthorizationKey, deletionAuthorizationValue); err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx, "DELETE FROM memory_versions WHERE memory_id = 'memory-1'"); err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx, "DELETE FROM memories WHERE id = 'memory-1'"); err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, "DELETE FROM metadata WHERE key = ?", deletionAuthorizationKey)
		return err
	})
	if _, err := store.write.ExecContext(context.Background(), "PRAGMA wal_checkpoint(TRUNCATE)"); err != nil {
		t.Fatalf("checkpoint after delete: %v", err)
	}
	for _, name := range dirNames(t, dir) {
		data := readFile(t, filepath.Join(dir, name))
		if bytes.Contains(data, []byte(marker)) {
			t.Errorf("%s still contains the deleted marker word", name)
		}
	}
}

// After a v3 file migrates, every connection of the write pool carries
// foreign_keys on again and a write naming a missing parent is refused, even
// when the caller's context is cancelled right after the migration starts.
func TestMigrationRestoresForeignKeys(t *testing.T) {
	path := filepath.Join(t.TempDir(), "mnemora.db")
	buildV3File(t, path)
	store := openStoreAt(t, path, testOptions())

	ctx := context.Background()
	var conns []*sql.Conn
	for i := 0; i < 4; i++ {
		conn, err := store.write.Conn(ctx)
		if err != nil {
			t.Fatalf("conn %d: %v", i, err)
		}
		conns = append(conns, conn)
		var on int
		if err := conn.QueryRowContext(ctx, "PRAGMA foreign_keys").Scan(&on); err != nil {
			t.Fatalf("conn %d foreign_keys: %v", i, err)
		}
		if on != 1 {
			t.Errorf("conn %d foreign_keys = %d, want 1", i, on)
		}
	}
	for _, conn := range conns {
		conn.Close()
	}

	// A write naming a missing parent is still refused by the pool.
	err := store.WithinTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		sqlTx, err := tx.(*msTx).begin()
		if err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, `INSERT INTO relations(id, version, actor_kind, agent_id,
			device_id, created_at, relation_type, from_memory_id, to_memory_id)
			VALUES('rel-missing', 1, 'agent', 'agent-1', 'device-1', ?, 'relates_to', 'missing', 'note-1')`,
			"2026-01-02T03:04:05.000000000Z")
		return err
	})
	if err == nil || !strings.Contains(err.Error(), "FOREIGN KEY") {
		t.Errorf("insert naming a missing parent = %v, want a foreign key refusal", err)
	}

	// The helper restores foreign keys with a cancelled caller context.
	conn, err := store.write.Conn(ctx)
	if err != nil {
		t.Fatalf("conn for helper: %v", err)
	}
	defer conn.Close()
	cancelled, cancel := context.WithCancel(context.Background())
	err = withForeignKeysOff(cancelled, conn, func() error {
		cancel()
		return nil
	})
	if err != nil {
		t.Fatalf("withForeignKeysOff with cancelled ctx: %v", err)
	}
	var on int
	if err := conn.QueryRowContext(context.Background(), "PRAGMA foreign_keys").Scan(&on); err != nil {
		t.Fatalf("read foreign_keys after helper: %v", err)
	}
	if on != 1 {
		t.Errorf("foreign_keys after helper with cancelled ctx = %d, want 1", on)
	}
}
