package sqlite

import (
	"context"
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

// buildV4File writes a real schema_version 4 file exactly as the code before
// E6 left one: the v1, v2, v3 and v4 statements in order over the same sample
// rows, so the v4->v5 migration is exercised against an existing database.
func buildV4File(t *testing.T, path string) {
	t.Helper()
	buildV3File(t, path)
	raw := rawOpen(t, path, url.Values{"_pragma": {"busy_timeout(1000)"}})
	for _, statement := range schemaV4 {
		execRaw(t, raw, statement)
	}
	execRaw(t, raw, "UPDATE metadata SET value = '4' WHERE key = 'schema_version'")
	if err := raw.Close(); err != nil {
		t.Fatalf("close v4 file: %v", err)
	}
}

// appendCommitColumn renders the rows of memory_versions as a v5 dump would:
// the new commit column is appended as NULL to every row stored before v5.
func appendCommitColumn(rows []string) []string {
	out := make([]string, len(rows))
	for i, row := range rows {
		out[i] = row + "|<nil>"
	}
	sort.Strings(out)
	return out
}

// T200 (§3): a schema_version 4 database opens as version 5. The migration
// adds code_state_files and commit on memory_versions, changes the open-case
// unique indexes so duplicate is one open case per unordered pair, and rebuilds
// the text index, keeping every stored row.
func TestT200MigratesV4ToV5KeepingRowsAndRebuildingIndex(t *testing.T) {
	path := filepath.Join(t.TempDir(), "mnemora.db")
	buildV4File(t, path)
	before := rawDump(t, path)

	store := openStoreAt(t, path, testOptions())

	var version string
	if err := store.write.QueryRowContext(context.Background(),
		"SELECT value FROM metadata WHERE key = 'schema_version'").Scan(&version); err != nil {
		t.Fatalf("read schema_version: %v", err)
	}
	if version != "5" {
		t.Fatalf("schema_version after migration = %q, want 5", version)
	}

	// code_state_files exists and is empty; commit exists and is NULL for every
	// version stored before v5.
	if got := countRows(t, store, "SELECT count(*) FROM code_state_files"); got != 0 {
		t.Errorf("code_state_files rows after migration = %d, want 0", got)
	}
	if got := countRows(t, store, `SELECT count(*) FROM memory_versions WHERE "commit" IS NOT NULL`); got != 0 {
		t.Errorf("memory_versions rows with a commit after migration = %d, want 0", got)
	}

	// Every stored row survives; memory_versions only gains its NULL commit.
	after := storeDump(t, store)
	for _, table := range v4DumpTables {
		beforeRows, afterRows := before[table], after[table]
		if table == "memory_versions" {
			beforeRows = appendCommitColumn(beforeRows)
		}
		if !reflect.DeepEqual(beforeRows, afterRows) {
			t.Errorf("table %s changed during migration:\nbefore: %v\nafter:  %v",
				table, beforeRows, afterRows)
		}
	}

	// The text index was rebuilt from memory_versions and keeps secure delete
	// on; the stored text is searchable.
	if got, want := countRows(t, store, "SELECT count(*) FROM memory_search"),
		countRows(t, store, "SELECT count(*) FROM memory_versions"); got != want {
		t.Errorf("memory_search rows after migration = %d, want %d", got, want)
	}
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

	// The v5 indexes: an open mechanical duplicate is one case per unordered
	// pair, so its reverse order collides, two pairs sharing a memory coexist,
	// and the pair is mandatory and distinct.
	insertDuplicate := func(id, memoryID, secondMemoryID string) error {
		var second any
		if secondMemoryID != "" {
			second = secondMemoryID
		}
		_, err := store.write.ExecContext(context.Background(),
			`INSERT INTO pending_cases(id, version, actor_kind, agent_id, device_id, created_at,
				kind, cause_code, project_id, memory_id, second_memory_id, status)
				VALUES(?, 1, 'mnemora', NULL, 'mnemora', ?, 'mechanical', 'duplicate', 'p1', ?, ?, 'open')`,
			id, "2026-01-02T03:04:05.000000000Z", memoryID, second)
		return err
	}
	if err := insertDuplicate("case-dup-1", "note-1", "decision-active"); err != nil {
		t.Fatalf("insert first duplicate case: %v", err)
	}
	openBefore := countRows(t, store, "SELECT count(*) FROM pending_cases")
	err = insertDuplicate("case-dup-reversed", "decision-active", "note-1")
	if err == nil || !strings.Contains(err.Error(), "constraint: second_memory_id") {
		t.Errorf("reverse-order duplicate insert = %v, want constraint: second_memory_id", err)
	}
	if got := countRows(t, store, "SELECT count(*) FROM pending_cases"); got != openBefore {
		t.Errorf("pending_cases rows after refused reverse pair = %d, want %d", got, openBefore)
	}
	if err := insertDuplicate("case-dup-2", "note-1", "decision-preliminary"); err != nil {
		t.Errorf("insert duplicate case sharing a memory = %v, want success", err)
	}
	// A new duplicate case cannot share the pair with an open contradiction.
	if _, err := store.write.ExecContext(context.Background(),
		`INSERT INTO pending_cases(id, version, actor_kind, agent_id, device_id, created_at,
			kind, cause_code, project_id, memory_id, second_memory_id, reason, status)
			VALUES('case-contra-pair', 1, 'agent', 'agent-1', 'device-1', '2026-01-02T03:04:05.000000000Z',
				'contradiction', 'contradiction', 'p1', 'decision-global', 'decision-confirmed', 'se contradicen', 'open')`); err != nil {
		t.Fatalf("insert contradiction case: %v", err)
	}
	if err := insertDuplicate("case-dup-vs-contradiction", "decision-confirmed", "decision-global"); err == nil {
		t.Error("duplicate case sharing a pair with an open contradiction was accepted")
	}
	for _, tc := range []struct {
		name, memoryID, secondMemoryID string
	}{
		{"missing second_memory_id", "decision-confirmed", ""},
		{"same memory twice", "decision-confirmed", "decision-confirmed"},
	} {
		err := insertDuplicate("case-dup-"+tc.name, tc.memoryID, tc.secondMemoryID)
		if err == nil || !strings.Contains(err.Error(), "ck_second_memory_id") {
			t.Errorf("duplicate case with %s = %v, want ck_second_memory_id refusal", tc.name, err)
		}
	}
}

// A migrated v4 file has exactly the schema of a fresh v5 file: every table,
// index and trigger matches by name and definition.
func TestT200MigratedSchemaEqualsFreshSchema(t *testing.T) {
	path := filepath.Join(t.TempDir(), "mnemora.db")
	buildV4File(t, path)
	migrated := openStoreAt(t, path, testOptions())

	fresh, _ := newStore(t)
	if got, want := schemaDump(t, migrated.write), schemaDump(t, fresh.write); !reflect.DeepEqual(got, want) {
		t.Errorf("migrated schema differs from fresh:\nmigrated: %v\nfresh:    %v", got, want)
	}
}

// A failed v5 migration rolls back completely: schema_version stays 4, the
// commit column and code_state_files of v5 are absent, and every v4 row stays
// as it was.
func TestT200FailedV5MigrationLeavesV4Intact(t *testing.T) {
	path := filepath.Join(t.TempDir(), "mnemora.db")
	buildV4File(t, path)
	pendingBefore := countRawRows(t, path, "pending_cases")
	raw := rawOpen(t, path, url.Values{"_pragma": {"busy_timeout(1000)"}})
	execRaw(t, raw, "CREATE TABLE code_state_files (unexpected TEXT) STRICT")
	execRaw(t, raw, "INSERT INTO code_state_files(unexpected) VALUES('kept')")
	if err := raw.Close(); err != nil {
		t.Fatalf("close conflicting v4 file: %v", err)
	}

	if _, err := Open(context.Background(), path, testOptions()); err == nil {
		t.Fatal("Open succeeded over a v4 file whose v5 migration conflicts")
	}

	check := rawOpen(t, path, url.Values{"mode": {"ro"}, "_pragma": {"busy_timeout(1000)"}})
	defer check.Close()
	var version string
	if err := check.QueryRow("SELECT value FROM metadata WHERE key = 'schema_version'").Scan(&version); err != nil {
		t.Fatalf("read schema_version after failed migration: %v", err)
	}
	if version != "4" {
		t.Errorf("schema_version after failed migration = %q, want 4", version)
	}
	var columns int
	if err := check.QueryRow(`SELECT count(*) FROM pragma_table_info('memory_versions') WHERE name = 'commit'`).
		Scan(&columns); err != nil {
		t.Fatalf("read memory_versions columns: %v", err)
	}
	if columns != 0 {
		t.Error("the commit column survived the failed migration")
	}
	var rows, pending int
	if err := check.QueryRow("SELECT count(*) FROM code_state_files").Scan(&rows); err != nil {
		t.Fatalf("count code_state_files: %v", err)
	}
	if rows != 1 {
		t.Errorf("code_state_files rows after failed migration = %d, want the 1 conflicting row", rows)
	}
	if err := check.QueryRow("SELECT count(*) FROM pending_cases").Scan(&pending); err != nil {
		t.Fatalf("count pending_cases: %v", err)
	}
	if pending != pendingBefore {
		t.Errorf("pending_cases rows after failed migration = %d, want %d", pending, pendingBefore)
	}
}

func countRawRows(t *testing.T, path, table string) int {
	t.Helper()
	db := rawOpen(t, path, url.Values{"mode": {"ro"}, "_pragma": {"busy_timeout(1000)"}})
	defer db.Close()
	var n int
	if err := db.QueryRow("SELECT count(*) FROM " + table).Scan(&n); err != nil {
		t.Fatalf("count %s: %v", table, err)
	}
	return n
}

// code_state_files rows belong to an immutable version: UPDATE is refused and
// DELETE is refused outside the authorised deletion window.
func TestCodeStateFilesAreImmutableAndDeleteRequiresWindow(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedVersionOnlyMemory(t, store, "memory-1", at)
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		sqlTx, err := tx.(*msTx).begin()
		if err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, `INSERT INTO code_state_files(memory_version_id, file_path, fingerprint)
			VALUES('memory-1-v1', 'internal/main.go', '`+strings.Repeat("a", 64)+`')`)
		return err
	})
	for _, statement := range []string{
		"UPDATE code_state_files SET fingerprint = 'other' WHERE memory_version_id = 'memory-1-v1'",
		"DELETE FROM code_state_files WHERE memory_version_id = 'memory-1-v1'",
	} {
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			sqlTx, err := tx.(*msTx).begin()
			if err != nil {
				return err
			}
			_, err = sqlTx.ExecContext(ctx, statement)
			return err
		})
		if err == nil || !strings.Contains(err.Error(), "immutable: code_state_files") {
			t.Errorf("%s = %v, want immutability refusal", statement, err)
		}
	}
	if got := countRows(t, store, "SELECT count(*) FROM code_state_files"); got != 1 {
		t.Errorf("code_state_files rows after refused writes = %d, want 1", got)
	}
	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		sqlTx, err := tx.(*msTx).begin()
		if err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx, "INSERT INTO metadata(key, value) VALUES(?, ?)",
			deletionAuthorizationKey, deletionAuthorizationValue); err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx, "DELETE FROM code_state_files WHERE memory_version_id = 'memory-1-v1'"); err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, "DELETE FROM metadata WHERE key = ?", deletionAuthorizationKey)
		return err
	})
	if err != nil {
		t.Fatalf("authorised delete of code_state_files = %v, want success", err)
	}
	if got := countRows(t, store, "SELECT count(*) FROM code_state_files"); got != 0 {
		t.Errorf("code_state_files rows after authorised delete = %d, want 0", got)
	}
}

// T200 (§3): v4 may hold duplicate cases with no, self or reversed pair; v5
// migrates them unchanged, rules new rows only, keeps them readable/closable.
func TestT200MigratesV4WithLegacyUnpairedAndReversedDuplicates(t *testing.T) {
	legacy := []struct{ id, memoryID, second string }{
		{"case-legacy-unpaired", "note-1", ""},
		{"case-legacy-self", "decision-confirmed", "decision-confirmed"},
		{"case-legacy-pair-a", "decision-active", "decision-preliminary"},
		{"case-legacy-pair-b", "decision-preliminary", "decision-active"},
	}
	rawDup := `INSERT INTO pending_cases(id, version, actor_kind, device_id, created_at,
		kind, cause_code, project_id, memory_id, second_memory_id, status)
		VALUES(?, 1, 'mnemora', 'mnemora', '2026-01-02T03:04:05.000000000Z',
			'mechanical', 'duplicate', 'p1', ?, NULLIF(?, ''), 'open')` // shared by legacy and raw-insert cases
	path := filepath.Join(t.TempDir(), "mnemora.db")
	buildV4File(t, path)
	raw := rawOpen(t, path, url.Values{"_pragma": {"busy_timeout(1000)"}})
	for _, c := range legacy {
		execRaw(t, raw, rawDup, c.id, c.memoryID, c.second)
	}
	if err := raw.Close(); err != nil {
		t.Fatalf("close v4 file: %v", err)
	}
	before := rawDump(t, path)["pending_cases"]
	store := openStoreAt(t, path, testOptions())

	var version string
	if err := store.write.QueryRowContext(context.Background(),
		"SELECT value FROM metadata WHERE key = 'schema_version'").Scan(&version); err != nil {
		t.Fatalf("read schema_version: %v", err)
	}
	if version != "5" {
		t.Fatalf("schema_version = %q, want 5", version)
	}
	if after := storeDump(t, store)["pending_cases"]; !reflect.DeepEqual(before, after) {
		t.Errorf("rows changed during migration:\nbefore: %v\nafter:  %v", before, after)
	}
	getCase := func(id string) port.CaseRecord {
		var got port.CaseRecord
		inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
			var err error
			got, err = tx.GetCase(ctx, domain.ID(id), "")
			return err
		})
		return got
	}
	for _, c := range legacy {
		if got := getCase(c.id); got.Status != domain.CaseStatusOpen ||
			got.CauseCode != domain.CaseCauseDuplicate {
			t.Errorf("legacy case %s = %+v, want open duplicate", c.id, got)
		}
	}
	// New invalid duplicate cases are refused by the port and by the database.
	for i, tc := range []struct{ memoryID, second string }{
		{"decision-global", ""},
		{"decision-global", "decision-global"},
		{"decision-preliminary", "decision-active"},
	} {
		id := domain.ID("case-new-" + string(rune('a'+i)))
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			return tx.InsertCase(ctx, port.CaseRecord{
				ID: id, Version: 1,
				Actor: domain.Actor{Kind: domain.ActorMnemora, DeviceID: "mnemora"}, CreatedAt: fixedTime(),
				Kind: domain.CaseKindMechanical, CauseCode: domain.CaseCauseDuplicate,
				ProjectID: "p1", MemoryID: domain.ID(tc.memoryID),
				SecondMemoryID: domain.ID(tc.second), Status: domain.CaseStatusOpen,
			})
		})
		if !domain.IsCode(err, domain.CodeInvalidInput) {
			t.Errorf("new duplicate case %+v = %v, want invalid_input", tc, err)
		}
		if _, err := store.write.ExecContext(context.Background(), rawDup,
			"raw-"+string(rune('a'+i)), tc.memoryID, tc.second); err == nil {
			t.Errorf("raw duplicate insert %+v succeeded, want refusal", tc)
		}
	}
	if after := storeDump(t, store)["pending_cases"]; !reflect.DeepEqual(before, after) {
		t.Errorf("refused inserts changed rows:\nbefore: %v\nafter:  %v", before, after)
	}
	// Every legacy row closes: cause_gone, or memory_deleted with no reason.
	for i, c := range legacy {
		resolution, reason := domain.CaseResolutionCauseGone, "the legacy cause is gone"
		if i == 1 {
			resolution, reason = domain.CaseResolutionMemoryDeleted, ""
		}
		inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
			_, err := tx.CloseCase(ctx, port.CaseClosure{
				CaseID: domain.ID(c.id), Resolution: resolution, ResolutionReason: reason,
				Actor: actorPerson(), ResolvedAt: fixedTime().Add(time.Hour),
			})
			return err
		})
		if got := getCase(c.id); got.Status != domain.CaseStatusClosed {
			t.Errorf("legacy case %s after closing = %q, want closed", c.id, got.Status)
		}
	}
}

// V-001: a new open contradiction sharing the pair of an open mechanical
// duplicate is refused in both orders with the same typed error the shared
// unique index gave; nothing is stored.
func TestV001ContradictionRefusedAgainstOpenDuplicateBothOrders(t *testing.T) {
	for _, tc := range []struct{ dup, contra string }{
		{"note-1", "decision-active"}, {"decision-active", "note-1"},
	} {
		store, _ := newStore(t)
		at := fixedTime()
		seedProjectMemory(t, store, "p1", domain.ID(tc.dup), domain.MemoryTypeSemantic,
			domain.StatusActive, domain.DecisionNotApplicable, at)
		seedProjectMemory(t, store, "p1", domain.ID(tc.contra), domain.MemoryTypeSemantic,
			domain.StatusActive, domain.DecisionNotApplicable, at)
		if _, err := store.write.ExecContext(context.Background(),
			`INSERT INTO pending_cases(id, version, actor_kind, device_id, created_at,
				kind, cause_code, project_id, memory_id, second_memory_id, status)
				VALUES('case-dup', 1, 'mnemora', 'mnemora', '2026-01-02T03:04:05.000000000Z',
					'mechanical', 'duplicate', 'p1', ?, ?, 'open')`, tc.dup, tc.contra); err != nil {
			t.Fatalf("seed duplicate: %v", err)
		}
		before := storeDump(t, store)["pending_cases"]
		var second domain.ID = domain.ID(tc.dup)
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			return tx.InsertCase(ctx, port.CaseRecord{
				ID: "case-contra", Version: 1, Actor: actorAgent(), CreatedAt: fixedTime(),
				Kind: domain.CaseKindContradiction, CauseCode: domain.CaseCauseContradiction,
				ProjectID: "p1", MemoryID: domain.ID(tc.contra), SecondMemoryID: second,
				Reason: "se contradicen", Status: domain.CaseStatusOpen,
			})
		})
		var de *domain.Error
		if !domain.IsCode(err, domain.CodeInvalidInput) || !asDomainError(err, &de) || de.Field != "memory_id" {
			t.Errorf("contradiction %+v = %v, want invalid_input on memory_id (as the unique index mapped)", tc, err)
		}
		if after := storeDump(t, store)["pending_cases"]; !reflect.DeepEqual(before, after) {
			t.Errorf("refused contradiction changed rows:\nbefore: %v\nafter:  %v", before, after)
		}
	}
}
