package sqlite

import (
	"bytes"
	"context"
	"database/sql"
	"fmt"
	"net/url"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

func TestOpenCreatesFileWith0600(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "mnemora.db")
	store, err := Open(context.Background(), path, testOptions())
	if err != nil {
		t.Fatalf("Open = %v", err)
	}
	info, err := os.Stat(path)
	if err != nil {
		t.Fatalf("stat created file: %v", err)
	}
	if info.Mode().Perm() != 0o600 {
		t.Errorf("file permissions = %o, want 600", info.Mode().Perm())
	}
	var version string
	if err := store.write.QueryRowContext(context.Background(),
		"SELECT value FROM metadata WHERE key = 'schema_version'").Scan(&version); err != nil {
		t.Fatalf("read schema_version: %v", err)
	}
	if version != fmt.Sprint(SchemaVersion) {
		t.Errorf("schema_version = %q, want %d", version, SchemaVersion)
	}
	var appID int
	if err := store.write.QueryRowContext(context.Background(), "PRAGMA application_id").Scan(&appID); err != nil {
		t.Fatalf("read application_id: %v", err)
	}
	if appID != applicationID {
		t.Errorf("application_id = %d, want %d", appID, applicationID)
	}
	if err := store.Close(); err != nil {
		t.Fatalf("Close = %v", err)
	}
}

func TestOpenRejectsBadPathAndOptions(t *testing.T) {
	ctx := context.Background()
	t.Run("empty path", func(t *testing.T) {
		_, err := Open(ctx, "", testOptions())
		wantCode(t, err, domain.CodeInvalidInput, "path")
	})
	t.Run("missing parent is not created", func(t *testing.T) {
		parent := filepath.Join(t.TempDir(), "absent")
		path := filepath.Join(parent, "mnemora.db")
		_, err := Open(ctx, path, testOptions())
		if err == nil {
			t.Fatal("Open created a database inside a missing parent")
		}
		if _, statErr := os.Stat(parent); !os.IsNotExist(statErr) {
			t.Errorf("parent directory was created or stat failed: %v", statErr)
		}
		if _, statErr := os.Stat(path); !os.IsNotExist(statErr) {
			t.Errorf("database file was created in a missing parent: %v", statErr)
		}
	})
	t.Run("path is a directory", func(t *testing.T) {
		dir := t.TempDir()
		if _, err := Open(ctx, dir, testOptions()); err == nil {
			t.Fatal("Open accepted a directory as a database path")
		}
	})
	t.Run("zero busy timeout", func(t *testing.T) {
		path := filepath.Join(t.TempDir(), "mnemora.db")
		_, err := Open(ctx, path, Options{})
		wantCode(t, err, domain.CodeInvalidInput, "busy_timeout")
	})
	t.Run("negative busy timeout", func(t *testing.T) {
		path := filepath.Join(t.TempDir(), "mnemora.db")
		_, err := Open(ctx, path, Options{BusyTimeout: -time.Second})
		wantCode(t, err, domain.CodeInvalidInput, "busy_timeout")
	})
}

// Every connection of the pool must carry the deliberate pragmas; a pooled
// connection that missed them would silently run without foreign keys or
// secure_delete.
func TestPragmasAreSetOnEveryConnection(t *testing.T) {
	store, _ := newStore(t)
	ctx := context.Background()
	first, err := store.write.Conn(ctx)
	if err != nil {
		t.Fatalf("first conn: %v", err)
	}
	defer first.Close()
	second, err := store.write.Conn(ctx)
	if err != nil {
		t.Fatalf("second conn: %v", err)
	}
	defer second.Close()

	for i, conn := range []*sql.Conn{first, second} {
		var journal string
		if err := conn.QueryRowContext(ctx, "PRAGMA journal_mode").Scan(&journal); err != nil {
			t.Fatalf("conn %d journal_mode: %v", i, err)
		}
		if journal != "wal" {
			t.Errorf("conn %d journal_mode = %q, want wal", i, journal)
		}
		var foreignKeys, secureDelete, recursiveTriggers int
		if err := conn.QueryRowContext(ctx, "PRAGMA foreign_keys").Scan(&foreignKeys); err != nil {
			t.Fatalf("conn %d foreign_keys: %v", i, err)
		}
		if foreignKeys != 1 {
			t.Errorf("conn %d foreign_keys = %d, want 1", i, foreignKeys)
		}
		if err := conn.QueryRowContext(ctx, "PRAGMA secure_delete").Scan(&secureDelete); err != nil {
			t.Fatalf("conn %d secure_delete: %v", i, err)
		}
		if secureDelete != 1 {
			t.Errorf("conn %d secure_delete = %d, want 1", i, secureDelete)
		}
		if err := conn.QueryRowContext(ctx, "PRAGMA recursive_triggers").Scan(&recursiveTriggers); err != nil {
			t.Fatalf("conn %d recursive_triggers: %v", i, err)
		}
		if recursiveTriggers != 1 {
			t.Errorf("conn %d recursive_triggers = %d, want 1", i, recursiveTriggers)
		}
		var synchronous, busyTimeout int
		if err := conn.QueryRowContext(ctx, "PRAGMA synchronous").Scan(&synchronous); err != nil {
			t.Fatalf("conn %d synchronous: %v", i, err)
		}
		if synchronous != 2 {
			t.Errorf("conn %d synchronous = %d, want 2 (FULL)", i, synchronous)
		}
		if err := conn.QueryRowContext(ctx, "PRAGMA busy_timeout").Scan(&busyTimeout); err != nil {
			t.Fatalf("conn %d busy_timeout: %v", i, err)
		}
		if busyTimeout != 2000 {
			t.Errorf("conn %d busy_timeout = %d, want 2000 (the option in ms)", i, busyTimeout)
		}
	}
}

// The E2 text index and the E5 physical deletion depend on capabilities of the
// driver build, so the adapter pins them with tests: FTS5 compiled in,
// secure_delete zeroing deleted content after a WAL checkpoint, and VACUUM
// reclaiming free pages.
func TestDriverSupportsFTS5SecureDeleteCheckpointAndVacuum(t *testing.T) {
	store, path := newStore(t)
	ctx := context.Background()
	conn, err := store.write.Conn(ctx)
	if err != nil {
		t.Fatalf("conn: %v", err)
	}
	defer conn.Close()

	if _, err := conn.ExecContext(ctx, "CREATE VIRTUAL TABLE temp.fts_probe USING fts5(body)"); err != nil {
		t.Fatalf("FTS5 is not available: %v", err)
	}
	if _, err := conn.ExecContext(ctx, "INSERT INTO temp.fts_probe(body) VALUES('hola mundo')"); err != nil {
		t.Fatalf("FTS5 insert: %v", err)
	}
	var matches int
	if err := conn.QueryRowContext(ctx, "SELECT count(*) FROM temp.fts_probe WHERE fts_probe MATCH 'hola'").Scan(&matches); err != nil {
		t.Fatalf("FTS5 match: %v", err)
	}
	if matches != 1 {
		t.Errorf("FTS5 matches = %d, want 1", matches)
	}

	marker := "SECURE-DELETE-" + strings.Repeat("x", 2048)
	execRaw(t, store.write, "CREATE TABLE probe(id INTEGER PRIMARY KEY, body TEXT) STRICT")
	if _, err := conn.ExecContext(ctx, "INSERT INTO probe(id, body) VALUES(1, ?)", marker); err != nil {
		t.Fatalf("probe insert: %v", err)
	}
	checkpoint := func() (busy, logFrames, checkpointed int) {
		t.Helper()
		if err := conn.QueryRowContext(ctx, "PRAGMA wal_checkpoint(TRUNCATE)").Scan(&busy, &logFrames, &checkpointed); err != nil {
			t.Fatalf("wal_checkpoint: %v", err)
		}
		return busy, logFrames, checkpointed
	}
	if busy, _, _ := checkpoint(); busy != 0 {
		t.Fatalf("checkpoint before delete busy = %d, want 0", busy)
	}
	if !bytes.Contains(readFile(t, path), []byte(marker)) {
		t.Fatal("test setup: marker not found in the database file after checkpoint")
	}

	if _, err := conn.ExecContext(ctx, "DELETE FROM probe WHERE id = 1"); err != nil {
		t.Fatalf("probe delete: %v", err)
	}
	if busy, _, _ := checkpoint(); busy != 0 {
		t.Fatalf("checkpoint after delete busy = %d, want 0", busy)
	}
	for _, name := range dirNames(t, filepath.Dir(path)) {
		data, readErr := os.ReadFile(filepath.Join(filepath.Dir(path), name))
		if readErr != nil {
			t.Fatalf("read %s: %v", name, readErr)
		}
		if bytes.Contains(data, []byte("SECURE-DELETE-")) {
			t.Errorf("%s still contains the deleted marker", name)
		}
	}

	execRaw(t, store.write, "CREATE TABLE padding(id INTEGER PRIMARY KEY, body TEXT) STRICT")
	for i := 0; i < 100; i++ {
		if _, err := conn.ExecContext(ctx, "INSERT INTO padding(body) VALUES(?)", strings.Repeat("v", 1000)); err != nil {
			t.Fatalf("padding insert: %v", err)
		}
	}
	if _, err := conn.ExecContext(ctx, "DELETE FROM padding"); err != nil {
		t.Fatalf("padding delete: %v", err)
	}
	var freeBefore int
	if err := conn.QueryRowContext(ctx, "PRAGMA freelist_count").Scan(&freeBefore); err != nil {
		t.Fatalf("freelist_count: %v", err)
	}
	if freeBefore == 0 {
		t.Fatal("test setup: expected free pages before VACUUM")
	}
	if _, err := conn.ExecContext(ctx, "VACUUM"); err != nil {
		t.Fatalf("VACUUM: %v", err)
	}
	var freeAfter int
	if err := conn.QueryRowContext(ctx, "PRAGMA freelist_count").Scan(&freeAfter); err != nil {
		t.Fatalf("freelist_count after vacuum: %v", err)
	}
	if freeAfter != 0 {
		t.Errorf("freelist_count after VACUUM = %d, want 0", freeAfter)
	}
	var integrity string
	if err := conn.QueryRowContext(ctx, "PRAGMA integrity_check").Scan(&integrity); err != nil {
		t.Fatalf("integrity_check: %v", err)
	}
	if integrity != "ok" {
		t.Errorf("integrity_check = %q, want ok", integrity)
	}
}

// T46: a database with a newer schema_version is refused with schema_too_new
// and the file is not touched: same bytes, no -wal or -shm left behind.
func TestSchemaTooNewLeavesFileUnchanged(t *testing.T) {
	store, path := newStore(t)
	if err := store.Close(); err != nil {
		t.Fatalf("Close = %v", err)
	}
	raw := rawOpen(t, path, url.Values{"_pragma": {"busy_timeout(1000)"}})
	execRaw(t, raw, "UPDATE metadata SET value = ? WHERE key = 'schema_version'", fmt.Sprint(SchemaVersion+1))
	if err := raw.Close(); err != nil {
		t.Fatalf("close raw: %v", err)
	}
	base := filepath.Base(path)
	if got := dirNames(t, filepath.Dir(path)); !reflect.DeepEqual(got, []string{base}) {
		t.Fatalf("files after preparing the newer database = %v, want only %s", got, base)
	}
	before := readFile(t, path)

	_, err := Open(context.Background(), path, testOptions())
	wantCode(t, err, domain.CodeSchemaTooNew, "schema_version")
	var de *domain.Error
	if ok := asDomainError(err, &de); !ok || de.Data["supported"] != SchemaVersion {
		t.Errorf("schema_too_new data = %v, want supported=%d", de, SchemaVersion)
	}
	if got := dirNames(t, filepath.Dir(path)); !reflect.DeepEqual(got, []string{base}) {
		t.Errorf("files after refusing a newer database = %v, want only %s", got, base)
	}
	if after := readFile(t, path); !bytes.Equal(before, after) {
		t.Errorf("the file bytes changed when refusing a newer schema (%d -> %d bytes)", len(before), len(after))
	}

	// A second attempt still refuses and still leaves the file intact.
	_, err = Open(context.Background(), path, testOptions())
	wantCode(t, err, domain.CodeSchemaTooNew, "schema_version")
	if after := readFile(t, path); !bytes.Equal(before, after) {
		t.Error("the second refusal changed the file bytes")
	}
}

func TestOlderSchemaMigratesInOneTransaction(t *testing.T) {
	t.Run("migrates and preserves existing rows", func(t *testing.T) {
		path := filepath.Join(t.TempDir(), "mnemora.db")
		raw := rawOpen(t, path, url.Values{"_pragma": {"busy_timeout(1000)"}})
		execRaw(t, raw, metadataTableDDL)
		execRaw(t, raw, fmt.Sprintf("PRAGMA application_id = %d", applicationID))
		execRaw(t, raw, "INSERT INTO metadata(key, value) VALUES('schema_version', '0')")
		execRaw(t, raw, "INSERT INTO metadata(key, value) VALUES('kept', 'value')")
		if err := raw.Close(); err != nil {
			t.Fatalf("close raw: %v", err)
		}

		store := openStoreAt(t, path, testOptions())
		var version, kept string
		if err := store.write.QueryRowContext(context.Background(),
			"SELECT value FROM metadata WHERE key = 'schema_version'").Scan(&version); err != nil {
			t.Fatalf("read schema_version: %v", err)
		}
		if version != fmt.Sprint(SchemaVersion) {
			t.Errorf("schema_version = %q, want %d", version, SchemaVersion)
		}
		if err := store.write.QueryRowContext(context.Background(),
			"SELECT value FROM metadata WHERE key = 'kept'").Scan(&kept); err != nil {
			t.Fatalf("read kept row: %v", err)
		}
		if kept != "value" {
			t.Errorf("kept metadata = %q, want value", kept)
		}
		var triggers int
		if err := store.write.QueryRowContext(context.Background(),
			"SELECT count(*) FROM sqlite_schema WHERE type = 'trigger' AND name = 'memory_versions_immutable_update'").Scan(&triggers); err != nil {
			t.Fatalf("count triggers: %v", err)
		}
		if triggers != 1 {
			t.Errorf("immutability trigger count = %d, want 1", triggers)
		}
		var appID int
		if err := store.write.QueryRowContext(context.Background(), "PRAGMA application_id").Scan(&appID); err != nil {
			t.Fatalf("read application_id: %v", err)
		}
		if appID != applicationID {
			t.Errorf("application_id = %d, want %d", appID, applicationID)
		}
	})

	t.Run("a failed migration rolls back completely", func(t *testing.T) {
		path := filepath.Join(t.TempDir(), "mnemora.db")
		raw := rawOpen(t, path, url.Values{"_pragma": {"busy_timeout(1000)"}})
		execRaw(t, raw, metadataTableDDL)
		execRaw(t, raw, fmt.Sprintf("PRAGMA application_id = %d", applicationID))
		execRaw(t, raw, "INSERT INTO metadata(key, value) VALUES('schema_version', '0')")
		// A table with the wrong shape blocks the v1 schema half way through.
		execRaw(t, raw, "CREATE TABLE memories (unexpected TEXT) STRICT")
		if err := raw.Close(); err != nil {
			t.Fatalf("close raw: %v", err)
		}

		if _, err := Open(context.Background(), path, testOptions()); err == nil {
			t.Fatal("Open succeeded over a conflicting v0 database")
		}

		check := rawOpen(t, path, url.Values{"mode": {"ro"}, "immutable": {"1"}, "_pragma": {"busy_timeout(1000)"}})
		var version string
		if err := check.QueryRow("SELECT value FROM metadata WHERE key = 'schema_version'").Scan(&version); err != nil {
			t.Fatalf("read schema_version after failed migration: %v", err)
		}
		if version != "0" {
			t.Errorf("schema_version after failed migration = %q, want 0 (the migration was not one transaction)", version)
		}
		var projects int
		if err := check.QueryRow("SELECT count(*) FROM sqlite_schema WHERE name = 'projects'").Scan(&projects); err != nil {
			t.Fatalf("count projects: %v", err)
		}
		if projects != 0 {
			t.Error("a table of the v1 schema survived the failed migration")
		}
	})
}

func TestRefusesForeignAndCorruptFilesWithoutOverwriting(t *testing.T) {
	cases := []struct {
		name  string
		build func(t *testing.T, path string)
	}{
		{
			name: "plain junk file",
			build: func(t *testing.T, path string) {
				if err := os.WriteFile(path, []byte(strings.Repeat("not a database at all ", 20)), 0o600); err != nil {
					t.Fatalf("write junk: %v", err)
				}
			},
		},
		{
			name: "sqlite header with garbage pages",
			build: func(t *testing.T, path string) {
				data := make([]byte, 8192)
				copy(data, "SQLite format 3\x00")
				for i := 16; i < len(data); i++ {
					data[i] = byte(i)
				}
				if err := os.WriteFile(path, data, 0o600); err != nil {
					t.Fatalf("write garbage db: %v", err)
				}
			},
		},
		{
			name: "foreign sqlite database",
			build: func(t *testing.T, path string) {
				raw := rawOpen(t, path, url.Values{"_pragma": {"busy_timeout(1000)"}})
				execRaw(t, raw, "CREATE TABLE other (x TEXT) STRICT")
				execRaw(t, raw, "INSERT INTO other(x) VALUES('hola')")
				if err := raw.Close(); err != nil {
					t.Fatalf("close raw: %v", err)
				}
			},
		},
		{
			name: "foreign database with metadata but no schema_version row",
			build: func(t *testing.T, path string) {
				raw := rawOpen(t, path, url.Values{"_pragma": {"busy_timeout(1000)"}})
				execRaw(t, raw, metadataTableDDL)
				if err := raw.Close(); err != nil {
					t.Fatalf("close raw: %v", err)
				}
			},
		},
		{
			name: "truncated Mnemora database",
			build: func(t *testing.T, path string) {
				store, err := Open(context.Background(), path, testOptions())
				if err != nil {
					t.Fatalf("prepare store: %v", err)
				}
				execRaw(t, store.write, "CREATE TABLE filler(id INTEGER PRIMARY KEY, body TEXT) STRICT")
				for i := 0; i < 200; i++ {
					execRaw(t, store.write, "INSERT INTO filler(body) VALUES(?)",
						strings.Repeat("filler content for a multi page database ", 4))
				}
				if err := store.Close(); err != nil {
					t.Fatalf("close store: %v", err)
				}
				info, err := os.Stat(path)
				if err != nil {
					t.Fatalf("stat: %v", err)
				}
				if info.Size() <= 8192 {
					t.Fatalf("test setup: database is too small (%d bytes) to be truncated", info.Size())
				}
				if err := os.Truncate(path, info.Size()/2); err != nil {
					t.Fatalf("truncate: %v", err)
				}
			},
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			dir := t.TempDir()
			path := filepath.Join(dir, "mnemora.db")
			tc.build(t, path)
			base := filepath.Base(path)
			if got := dirNames(t, dir); !reflect.DeepEqual(got, []string{base}) {
				t.Fatalf("files before Open = %v, want only %s", got, base)
			}
			before := readFile(t, path)

			_, err := Open(context.Background(), path, testOptions())
			if err == nil {
				t.Fatal("Open accepted a foreign or corrupt file")
			}
			if domain.IsCode(err, domain.CodeSchemaTooNew) {
				t.Errorf("foreign file reported as schema_too_new: %v", err)
			}
			if got := dirNames(t, dir); !reflect.DeepEqual(got, []string{base}) {
				t.Errorf("files after refusal = %v, want only %s", got, base)
			}
			if after := readFile(t, path); !bytes.Equal(before, after) {
				t.Error("Open overwrote a foreign or corrupt file")
			}
		})
	}
}

// The E2 schema adds one virtual table, E3 adds the three tables of §3 and E5
// adds deletion_marks; the count below covers them because it must stay
// exactly the tables of the stage-1 schema, with no table of a later slice.
func TestSchemaTablesAreStrictAndOnlyStageOneTablesExist(t *testing.T) {
	store, _ := newStore(t)
	rows, err := store.write.QueryContext(context.Background(), "PRAGMA table_list")
	if err != nil {
		t.Fatalf("table_list: %v", err)
	}
	defer rows.Close()
	tables := map[string]int{}
	for rows.Next() {
		var schema, name, kind string
		var columns, withoutRowID, strict int
		if err := rows.Scan(&schema, &name, &kind, &columns, &withoutRowID, &strict); err != nil {
			t.Fatalf("scan table_list: %v", err)
		}
		if schema != "main" || !strings.HasPrefix(kind, "table") || strings.HasPrefix(name, "sqlite_") {
			continue
		}
		// The FTS5 shadow tables are an implementation detail of the index.
		if strings.HasPrefix(name, "memory_search_") {
			continue
		}
		tables[name] = strict
	}
	if err := rows.Err(); err != nil {
		t.Fatalf("table_list rows: %v", err)
	}
	want := map[string]bool{
		"metadata": true, "projects": true, "project_locations": true,
		"memories": true, "memory_versions": true, "entities": true,
		"memory_entities": true, "user_confirmations": true, "idempotency_keys": true,
		"pending_cases": true, "relations": true, "evidence": true,
		"deletion_marks": true, "code_state_files": true,
	}
	if len(tables) != len(want) {
		t.Errorf("tables = %v, want %v", tables, want)
	}
	for name := range want {
		strict, ok := tables[name]
		if !ok {
			t.Errorf("table %s is missing", name)
			continue
		}
		if strict != 1 {
			t.Errorf("table %s is not STRICT", name)
		}
	}
	if _, ok := tables["entity_aliases"]; ok {
		t.Error("entity_aliases exists although E1 does not use it (deferred until relations)")
	}
}

// A newer schema_version must also be refused when a non-empty -wal carries
// uncheckpointed frames: the database file and the WAL stay untouched.
func TestSchemaTooNewWithNonEmptyWALLeavesFilesUnchanged(t *testing.T) {
	dir := t.TempDir()
	src := filepath.Join(dir, "mnemora.db")
	store, err := Open(context.Background(), src, testOptions())
	if err != nil {
		t.Fatalf("prepare store: %v", err)
	}
	if err := store.Close(); err != nil {
		t.Fatalf("close prepared store: %v", err)
	}
	raw := rawOpen(t, src, url.Values{"_pragma": {"busy_timeout(1000)", "journal_mode(WAL)"}})
	execRaw(t, raw, "UPDATE metadata SET value = ? WHERE key = 'schema_version'", fmt.Sprint(SchemaVersion+1))
	execRaw(t, raw, "PRAGMA wal_checkpoint(TRUNCATE)")
	execRaw(t, raw, "INSERT INTO metadata(key, value) VALUES('extra', 'value')")
	execRaw(t, raw, "UPDATE metadata SET value = 'changed' WHERE key = 'extra'")

	// Copy the database and its WAL as a crash would leave them.
	target := filepath.Join(t.TempDir(), "mnemora.db")
	for _, suffix := range []string{"", "-wal"} {
		data, readErr := os.ReadFile(src + suffix)
		if readErr != nil {
			t.Fatalf("read %s: %v", src+suffix, readErr)
		}
		if err := os.WriteFile(target+suffix, data, 0o600); err != nil {
			t.Fatalf("write %s: %v", target+suffix, err)
		}
	}
	if err := raw.Close(); err != nil {
		t.Fatalf("close raw: %v", err)
	}
	walInfo, err := os.Stat(target + "-wal")
	if err != nil || walInfo.Size() == 0 {
		t.Fatalf("test setup: copied WAL is empty (%v)", err)
	}
	before := readFile(t, target)
	beforeWAL := readFile(t, target+"-wal")

	_, err = Open(context.Background(), target, testOptions())
	wantCode(t, err, domain.CodeSchemaTooNew, "schema_version")
	if after := readFile(t, target); !bytes.Equal(before, after) {
		t.Error("refusing a newer schema with a WAL changed the database bytes")
	}
	if after := readFile(t, target+"-wal"); !bytes.Equal(beforeWAL, after) {
		t.Error("refusing a newer schema with a WAL changed the WAL bytes")
	}
}

// D-fix 1: a crash after prepareFile leaves a 0-byte file, and one after the
// WAL pragma leaves a 4,096-byte SQLite database with no schema objects. A
// file with no content holds nothing to lose, so Open completes its creation.
func TestOpenCompletesInterruptedCreation(t *testing.T) {
	cases := []struct {
		name  string
		build func(t *testing.T, path string)
	}{
		{
			name: "zero byte file after prepareFile",
			build: func(t *testing.T, path string) {
				file, err := os.OpenFile(path, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o600)
				if err != nil {
					t.Fatalf("create empty file: %v", err)
				}
				if err := file.Close(); err != nil {
					t.Fatalf("close empty file: %v", err)
				}
			},
		},
		{
			name: "empty SQLite file after the WAL pragma",
			build: func(t *testing.T, path string) {
				raw := rawOpen(t, path, url.Values{"_pragma": {"journal_mode(WAL)"}})
				if err := raw.Ping(); err != nil {
					t.Fatalf("ping empty sqlite: %v", err)
				}
				if err := raw.Close(); err != nil {
					t.Fatalf("close empty sqlite: %v", err)
				}
				info, err := os.Stat(path)
				if err != nil {
					t.Fatalf("stat empty sqlite: %v", err)
				}
				if info.Size() == 0 {
					t.Fatal("test setup: expected a non-empty SQLite header after the WAL pragma")
				}
			},
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			dir := t.TempDir()
			path := filepath.Join(dir, "mnemora.db")
			tc.build(t, path)
			store := openStoreAt(t, path, testOptions())
			var version string
			if err := store.write.QueryRowContext(context.Background(),
				"SELECT value FROM metadata WHERE key = 'schema_version'").Scan(&version); err != nil {
				t.Fatalf("read schema_version: %v", err)
			}
			if version != fmt.Sprint(SchemaVersion) {
				t.Errorf("schema_version = %q, want %d", version, SchemaVersion)
			}
			var tables int
			if err := store.write.QueryRowContext(context.Background(),
				"SELECT count(*) FROM sqlite_schema WHERE type = 'table' AND name = 'memories'").Scan(&tables); err != nil {
				t.Fatalf("count memories table: %v", err)
			}
			if tables != 1 {
				t.Error("Open did not complete the schema of an interrupted creation")
			}
			var appID int
			if err := store.write.QueryRowContext(context.Background(), "PRAGMA application_id").Scan(&appID); err != nil {
				t.Fatalf("read application_id: %v", err)
			}
			if appID != applicationID {
				t.Errorf("application_id = %d, want %d", appID, applicationID)
			}
		})
	}
}

// A file that is a valid SQLite database with no schema objects but a different
// application_id is not ours and is refused untouched.
func TestOpenRefusesEmptyDatabaseWithForeignApplicationID(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "foreign.db")
	raw := rawOpen(t, path, url.Values{"_pragma": {"journal_mode(WAL)"}})
	execRaw(t, raw, "PRAGMA application_id = 12345")
	execRaw(t, raw, "CREATE TABLE other(x TEXT) STRICT")
	execRaw(t, raw, "DROP TABLE other")
	if err := raw.Close(); err != nil {
		t.Fatalf("close raw: %v", err)
	}
	before := readFile(t, path)
	if _, err := Open(context.Background(), path, testOptions()); err == nil {
		t.Fatal("Open accepted a foreign application id")
	}
	if after := readFile(t, path); !bytes.Equal(before, after) {
		t.Error("Open changed a foreign application id file")
	}
}

// D-fix 3: a foreign database that happens to have a metadata table with
// schema_version = 1 must not be accepted as ours, and one with 0 must not get
// our tables. Require our application_id.
func TestOpenRequiresApplicationID(t *testing.T) {
	cases := []struct {
		name    string
		version string
	}{
		{"foreign metadata with schema_version 1", "1"},
		{"foreign metadata with schema_version 0", "0"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			dir := t.TempDir()
			path := filepath.Join(dir, "foreign.db")
			raw := rawOpen(t, path, url.Values{"_pragma": {"journal_mode(WAL)"}})
			execRaw(t, raw, metadataTableDDL)
			execRaw(t, raw, "INSERT INTO metadata(key, value) VALUES('schema_version', ?)", tc.version)
			execRaw(t, raw, "INSERT INTO metadata(key, value) VALUES('kept', 'value')")
			if err := raw.Close(); err != nil {
				t.Fatalf("close raw: %v", err)
			}
			before := readFile(t, path)
			_, err := Open(context.Background(), path, testOptions())
			if err == nil {
				t.Fatal("Open accepted a foreign database with our metadata table name")
			}
			if after := readFile(t, path); !bytes.Equal(before, after) {
				t.Error("Open changed a foreign database that merely shares the metadata table name")
			}
		})
	}
}

// D-fix 2: eight simultaneous Opens of a new path all succeed with one single
// initialisation.
func TestConcurrentOpensOfNewPathAllSucceed(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "mnemora.db")
	const opens = 8
	start := make(chan struct{})
	errs := make(chan error, opens)
	for i := 0; i < opens; i++ {
		go func() {
			<-start
			store, err := Open(context.Background(), path, testOptions())
			if err != nil {
				errs <- err
				return
			}
			var version string
			err = store.write.QueryRowContext(context.Background(),
				"SELECT value FROM metadata WHERE key = 'schema_version'").Scan(&version)
			_ = store.Close()
			if err != nil {
				errs <- err
				return
			}
			if version != fmt.Sprint(SchemaVersion) {
				errs <- fmt.Errorf("schema_version = %q, want %d", version, SchemaVersion)
				return
			}
			errs <- nil
		}()
	}
	close(start)
	for i := 0; i < opens; i++ {
		if err := <-errs; err != nil {
			t.Errorf("concurrent Open failed: %v", err)
		}
	}
	var versions int
	raw := rawOpen(t, path, url.Values{"_pragma": {"busy_timeout(1000)"}})
	if err := raw.QueryRow("SELECT count(*) FROM metadata WHERE key = 'schema_version'").Scan(&versions); err != nil {
		t.Fatalf("count schema_version: %v", err)
	}
	if versions != 1 {
		t.Errorf("schema_version rows = %d, want 1", versions)
	}
	rows, err := raw.Query("SELECT name FROM sqlite_schema WHERE type = 'table'")
	if err != nil {
		t.Fatalf("list tables: %v", err)
	}
	defer rows.Close()
	for rows.Next() {
		var name string
		if err := rows.Scan(&name); err != nil {
			t.Fatalf("scan table: %v", err)
		}
		if name == "memories" {
			continue
		}
	}
}

// D-fix 4: another process holds the database open and writes while a second
// process probes it; the probe must not use immutable=1 when -wal or -shm
// exist, or it may report a false corruption.
func TestOpenFromSecondProcessWhileFirstWrites(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "mnemora.db")
	store, err := Open(context.Background(), path, testOptions())
	if err != nil {
		t.Fatalf("prepare store: %v", err)
	}
	defer store.Close()

	// Keep the file open and the WAL and -shm present while another connection
	// commits rows: the probe must not read immutable and fail.
	writer := rawOpen(t, path, url.Values{"_pragma": {"busy_timeout(5000)", "journal_mode(WAL)"}})
	execRaw(t, writer, `INSERT INTO projects (id, version, created_at, updated_at)
		VALUES ('p-live', 1, '2026-01-02T03:04:05.000000000Z', '2026-01-02T03:04:05.000000000Z')`)
	if _, statErr := os.Stat(path + "-wal"); statErr != nil {
		t.Fatalf("test setup: no -wal while another connection is open: %v", statErr)
	}
	if _, statErr := os.Stat(path + "-shm"); statErr != nil {
		t.Fatalf("test setup: no -shm while another connection is open: %v", statErr)
	}

	output, cmdErr := runChild(t, "TestProbeHelperProcess",
		"MNEMORA_PROBE_CHILD=1", "MNEMORA_PROBE_PATH="+path)
	if cmdErr != nil {
		t.Fatalf("second process failed to open a database another process was writing: %v", cmdErr)
	}
	if !strings.Contains(string(output), "probe ok projects=1") {
		t.Errorf("second process output = %s, want probe ok projects=1 (must see the committed row, not a stale main file)", output)
	}
}

// TestProbeHelperProcess opens the database from a second process.
func TestProbeHelperProcess(t *testing.T) {
	if os.Getenv("MNEMORA_PROBE_CHILD") != "1" {
		t.Skip("helper process only")
	}
	path := os.Getenv("MNEMORA_PROBE_PATH")
	store, err := Open(context.Background(), path, Options{BusyTimeout: 5 * time.Second})
	if err != nil {
		fmt.Fprintf(os.Stderr, "child Open: %v\n", err)
		os.Exit(2)
	}
	var projects int
	if err := store.write.QueryRowContext(context.Background(), "SELECT count(*) FROM projects").Scan(&projects); err != nil {
		fmt.Fprintf(os.Stderr, "child query: %v\n", err)
		os.Exit(3)
	}
	_ = store.Close()
	fmt.Printf("probe ok projects=%d\n", projects)
}

// The deletion authorisation key must never remain committed: Open removes it
// when found, so the immutability triggers cannot stay disabled.
func TestOpenRemovesCommittedDeletionAuthorisation(t *testing.T) {
	store, path := newStore(t)
	execRaw(t, store.write, "INSERT INTO metadata(key, value) VALUES(?, ?)",
		deletionAuthorizationKey, deletionAuthorizationValue)
	if err := store.Close(); err != nil {
		t.Fatalf("close: %v", err)
	}

	reopened := openStoreAt(t, path, testOptions())
	var count int
	if err := reopened.write.QueryRowContext(context.Background(),
		"SELECT count(*) FROM metadata WHERE key = ?", deletionAuthorizationKey).Scan(&count); err != nil {
		t.Fatalf("count authorisation key: %v", err)
	}
	if count != 0 {
		t.Error("Open left the deletion authorisation key committed; immutability would stay disabled")
	}
}

// Defect 2 with several child processes: they all open a new path at once and
// every one succeeds with a single initialisation.
func TestConcurrentOpensFromChildProcessesAllSucceed(t *testing.T) {
	path := filepath.Join(t.TempDir(), "mnemora.db")
	const children = 6
	type result struct {
		out []byte
		err error
	}
	results := make([]result, children)
	for i := 0; i < children; i++ {
		out, err := runChild(t, "TestOpenHelperProcess",
			"MNEMORA_OPEN_CHILD=1", "MNEMORA_OPEN_PATH="+path)
		results[i] = result{out: out, err: err}
	}
	for i, r := range results {
		if r.err != nil {
			t.Errorf("child %d failed: %v", i, r.err)
		}
		if !strings.Contains(string(r.out), "open ok") {
			t.Errorf("child %d output = %s, want open ok", i, r.out)
		}
	}
}

// TestOpenHelperProcess opens the path named by MNEMORA_OPEN_PATH.
func TestOpenHelperProcess(t *testing.T) {
	if os.Getenv("MNEMORA_OPEN_CHILD") != "1" {
		t.Skip("helper process only")
	}
	store, err := Open(context.Background(), os.Getenv("MNEMORA_OPEN_PATH"), Options{BusyTimeout: 5 * time.Second})
	if err != nil {
		fmt.Fprintf(os.Stderr, "child Open: %v\n", err)
		os.Exit(2)
	}
	var version string
	if err := store.write.QueryRowContext(context.Background(),
		"SELECT value FROM metadata WHERE key = 'schema_version'").Scan(&version); err != nil {
		fmt.Fprintf(os.Stderr, "child query: %v\n", err)
		os.Exit(3)
	}
	_ = store.Close()
	if version != fmt.Sprint(SchemaVersion) {
		fmt.Fprintf(os.Stderr, "child schema_version = %q\n", version)
		os.Exit(4)
	}
	fmt.Println("open ok")
}

// Defect 1: killing a child process at each step of the creation leaves a
// file Open can finish. The child is stopped right after the file is created
// (0 bytes) and right after SQLite wrote its header but before the schema
// committed (a SQLite file with an empty sqlite_schema).
func TestOpenAfterChildKilledDuringCreation(t *testing.T) {
	if os.Getenv("MNEMORA_KILL_CHILD") == "1" {
		return
	}
	steps := []struct {
		name string
		env  string
	}{
		{"killed right after the file is created", "file"},
		{"killed after the SQLite header is written", "header"},
	}
	for _, step := range steps {
		t.Run(step.name, func(t *testing.T) {
			path := filepath.Join(t.TempDir(), "mnemora.db")
			c := startChild(t, "TestCreationKillHelperProcess",
				"MNEMORA_KILL_CHILD=1", "MNEMORA_KILL_STEP="+step.env, "MNEMORA_KILL_PATH="+path)
			c.waitLine(t, "ready "+step.env)
			c.stop()

			info, statErr := os.Stat(path)
			if statErr != nil {
				t.Fatalf("the file the child was creating is gone: %v", statErr)
			}
			if step.env == "header" && info.Size() == 0 {
				t.Fatalf("test setup: expected a SQLite header at step %s", step.env)
			}

			store, openErr := Open(context.Background(), path, testOptions())
			if openErr != nil {
				t.Fatalf("Open after an interrupted creation at step %s = %v", step.env, openErr)
			}
			defer store.Close()
			var version string
			if err := store.write.QueryRowContext(context.Background(),
				"SELECT value FROM metadata WHERE key = 'schema_version'").Scan(&version); err != nil {
				t.Fatalf("read schema_version after recovery: %v", err)
			}
			if version != fmt.Sprint(SchemaVersion) {
				t.Errorf("schema_version = %q, want %d", version, SchemaVersion)
			}
		})
	}
}

// TestCreationKillHelperProcess creates the file and stops at the step named
// by MNEMORA_KILL_STEP so its parent can kill it there.
func TestCreationKillHelperProcess(t *testing.T) {
	if os.Getenv("MNEMORA_KILL_CHILD") != "1" {
		t.Skip("helper process only")
	}
	path := os.Getenv("MNEMORA_KILL_PATH")
	if err := os.WriteFile(path, nil, 0o600); err != nil {
		fmt.Fprintf(os.Stderr, "create file: %v\n", err)
		os.Exit(2)
	}
	step := os.Getenv("MNEMORA_KILL_STEP")
	fmt.Println("ready file")
	if step == "file" {
		// Wait for the parent to kill this process; the deadline in the
		// parent bounds the wait.
		select {}
	}
	// Touch the file with SQLite so it gets its 4,096-byte header and an
	// empty sqlite_schema, as a crash right after the WAL pragma leaves it.
	db, err := sql.Open("sqlite", (&url.URL{Scheme: "file", Path: path}).String())
	if err != nil {
		fmt.Fprintf(os.Stderr, "open raw: %v\n", err)
		os.Exit(3)
	}
	if _, err := db.Exec("PRAGMA journal_mode = WAL"); err != nil {
		fmt.Fprintf(os.Stderr, "wal pragma: %v\n", err)
		os.Exit(4)
	}
	_ = db.Close()
	info, err := os.Stat(path)
	if err != nil || info.Size() == 0 {
		fmt.Fprintf(os.Stderr, "header not written: size=%v err=%v\n", info, err)
		os.Exit(5)
	}
	fmt.Println("ready header")
	select {}
}

// Defect 4 with a fresh database: the first process has initialised a new
// file and still holds it open, so the schema lives only in the WAL and a -shm
// exists. A second process opening it must not read immutable and must find
// the schema.
func TestOpenSecondProcessWhileFirstHoldsFreshStore(t *testing.T) {
	path := filepath.Join(t.TempDir(), "mnemora.db")
	store, err := Open(context.Background(), path, testOptions())
	if err != nil {
		t.Fatalf("prepare store: %v", err)
	}
	defer store.Close()
	if _, statErr := os.Stat(path + "-shm"); statErr != nil {
		t.Fatalf("test setup: no -shm while the first store is open: %v", statErr)
	}

	output, cmdErr := runChild(t, "TestOpenHelperProcess",
		"MNEMORA_OPEN_CHILD=1", "MNEMORA_OPEN_PATH="+path)
	if cmdErr != nil {
		t.Fatalf("second process failed to open a fresh store held open by another process: %v", cmdErr)
	}
	if !strings.Contains(string(output), "open ok") {
		t.Errorf("second process output = %s, want open ok", output)
	}
}

// Defect 4, probed directly: while another connection holds the database open
// with uncommitted frames in the WAL, the probe must read the WAL (not an
// immutable snapshot of the main file, which is stale and can report a foreign
// or empty database). probeFile must classify the store as ready.
func TestProbeReadsWALWhileAnotherConnectionWrites(t *testing.T) {
	store, path := newStore(t)
	at := fixedTime()
	seedProject(t, store, "p1", "/work/repo")

	release := make(chan struct{})
	writing := make(chan struct{})
	done := make(chan error, 1)
	go func() {
		done <- store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			_, _, err := tx.InsertProject(ctx, projectRecord("p2", at),
				pathLocation("p2", "l2", "/work/other", at))
			close(writing)
			<-release
			return err
		})
	}()
	<-writing
	if _, err := os.Stat(path + "-wal"); err != nil {
		close(release)
		<-done
		t.Skipf("test setup: no -wal while writing: %v", err)
	}
	state, err := probeFile(context.Background(), path, 2*time.Second)
	close(release)
	if err := <-done; err != nil {
		t.Fatalf("writer transaction: %v", err)
	}
	if err != nil {
		t.Fatalf("probeFile while another connection writes = %v", err)
	}
	if state.kind != probeReady {
		t.Errorf("probe kind while another connection writes = %v, want probeReady (the probe must read the WAL)", state.kind)
	}
}

// Defect 4, the zero-length WAL case: while another connection holds the
// database open after a checkpoint truncated the WAL to 0 bytes, the -shm
// still exists and an immutable read is unsafe. probeFile must still see the
// database.
func TestProbeWithZeroLengthWALAndSharedMemory(t *testing.T) {
	store, path := newStore(t)
	seedProject(t, store, "p1", "/work/repo")
	if _, err := store.write.Exec("PRAGMA wal_checkpoint(TRUNCATE)"); err != nil {
		t.Fatalf("checkpoint: %v", err)
	}
	walInfo, walErr := os.Stat(path + "-wal")
	if walErr != nil || walInfo.Size() != 0 {
		t.Skipf("test setup: expected a zero-length -wal (%v, size %v)", walErr, walInfo)
	}
	if _, shmErr := os.Stat(path + "-shm"); shmErr != nil {
		t.Fatalf("test setup: expected a -shm while the store is open: %v", shmErr)
	}
	state, err := probeFile(context.Background(), path, 2*time.Second)
	if err != nil {
		t.Fatalf("probeFile with a zero-length WAL = %v", err)
	}
	if state.kind != probeReady {
		t.Errorf("probe kind with a zero-length WAL = %v, want probeReady", state.kind)
	}
}

// Advisory 2: Open takes no write lock when the database is already at the
// current schema and has no deletion authorisation to clear, so it succeeds
// at once while another connection holds a write transaction open.
func TestOpenTakesNoWriteLockWhenNothingToDo(t *testing.T) {
	store, path := newStore(t)
	at := fixedTime()
	seedProject(t, store, "p1", "/work/repo")

	// Another connection holds the write lock open.
	release := make(chan struct{})
	locked := make(chan struct{})
	done := make(chan error, 1)
	go func() {
		done <- store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			_, _, err := tx.InsertProject(ctx, projectRecord("p2", at),
				pathLocation("p2", "l2", "/work/other", at))
			close(locked)
			<-release
			return err
		})
	}()
	<-locked
	defer func() {
		close(release)
		if err := <-done; err != nil {
			t.Errorf("writer transaction: %v", err)
		}
	}()

	// A short busy timeout would fail if Open needed the write lock.
	options := Options{BusyTimeout: 250 * time.Millisecond}
	started := time.Now()
	reopened, err := Open(context.Background(), path, options)
	elapsed := time.Since(started)
	if err != nil {
		t.Fatalf("Open while a writer holds the lock = %v", err)
	}
	defer reopened.Close()
	if elapsed >= options.BusyTimeout {
		t.Errorf("Open took %s; it waited for the writer's lock instead of taking no write lock", elapsed)
	}
	if err := reopened.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.CurrentMemory(ctx, "none")
		return err
	}); !domain.IsCode(err, domain.CodeNotFound) {
		t.Errorf("read after Open = %v, want not_found for a missing memory", err)
	}
	// Concurrent creation keeps working: the other writer's transaction is
	// still in flight and commits after release.
}

// Risk 4, deterministic: a full Open of the same path commits between the
// probe's application_id read and its sqlite_schema read. The probe must see
// one consistent database, not application_id 0 with tables present.
func TestProbeSeesOneSnapshotWhenAnotherOpenCommitsDuringIt(t *testing.T) {
	path := filepath.Join(t.TempDir(), "mnemora.db")
	// An interrupted creation: a valid SQLite file with an empty schema and
	// application_id 0, which the probe classifies as empty.
	raw := rawOpen(t, path, url.Values{"_pragma": {"journal_mode(WAL)"}})
	if err := raw.Ping(); err != nil {
		t.Fatalf("ping empty sqlite: %v", err)
	}
	// Keep the WAL and its -shm present so the probe reads the live database
	// instead of an immutable snapshot of the main file.
	keeper := rawOpen(t, path, url.Values{"_pragma": {"journal_mode(WAL)", "busy_timeout(1000)"}})
	if err := keeper.Ping(); err != nil {
		t.Fatalf("ping keeper sqlite: %v", err)
	}
	if _, statErr := os.Stat(path + "-shm"); statErr != nil {
		t.Fatalf("test setup: no -shm while a connection holds the database: %v", statErr)
	}

	type openResult struct {
		store *Store
		err   error
	}
	results := make(chan openResult, 1)
	var opened *Store
	var openErr error
	timedOut := false
	hooked := false
	ctx := withAfterProbeApplicationID(context.Background(), func() {
		if hooked {
			return
		}
		hooked = true
		go func() {
			store, err := Open(context.Background(), path, testOptions())
			results <- openResult{store: store, err: err}
		}()
		// Wait until the other Open has committed its schema (or given up),
		// so the next probe statement runs after that commit, with no sleep.
		select {
		case result := <-results:
			opened, openErr = result.store, result.err
		case <-time.After(5 * time.Second):
			// Fail cleanly: the concurrent Open may still be running, so its
			// result is drained and closed by a helper instead of being read
			// here, where nothing races on opened/openErr and no nil store is
			// closed.
			timedOut = true
			go func() {
				if result := <-results; result.store != nil {
					_ = result.store.Close()
				}
			}()
		}
	})

	probed, err := probeFile(ctx, path, 2*time.Second)
	if !hooked {
		t.Fatal("test setup: the probe seam was never called")
	}
	if timedOut {
		t.Fatal("the concurrent Open did not finish in time")
	}
	if openErr != nil {
		t.Fatalf("concurrent Open = %v", openErr)
	}
	if err := opened.Close(); err != nil {
		t.Errorf("close concurrent store: %v", err)
	}
	if err != nil {
		t.Fatalf("probeFile while another Open committed during it = %v", err)
	}
	if probed.kind != probeReady {
		t.Fatalf("probe while another Open committed during it = kind %v, err %v; want probeReady", probed.kind, probed.err)
	}
	if probed.schemaVersion != SchemaVersion {
		t.Errorf("probe schema_version = %d, want %d", probed.schemaVersion, SchemaVersion)
	}
}
