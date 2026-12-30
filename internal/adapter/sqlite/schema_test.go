package sqlite

import (
	"context"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// Immutability is enforced by the database itself: triggers refuse UPDATE and
// DELETE on memory_versions, project_locations and user_confirmations.
func TestDatabaseRefusesUpdatesAndDeletesOnImmutableTables(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedVersionOnlyMemory(t, store, "memory-1", at)
	seedProject(t, store, "p1", "/work/repo")
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.PutConfirmation(ctx, port.ConfirmationRecord{
			ID: "conf-1", Version: 1, ProjectID: "p1", LocationID: "p1-loc",
			Action: port.ActionConfirmProjectLink, PersonID: "person-1", DeviceID: "device-1",
			CapturedAt: at, CreatedAt: at,
		})
	})

	cases := []struct {
		name      string
		statement string
		table     string
	}{
		{"update memory_versions", "UPDATE memory_versions SET content = 'changed' WHERE id = 'memory-1-v1'", "memory_versions"},
		{"delete memory_versions", "DELETE FROM memory_versions WHERE id = 'memory-1-v1'", "memory_versions"},
		{"update project_locations", "UPDATE project_locations SET path = '/other' WHERE id = 'p1-loc'", "project_locations"},
		{"delete project_locations", "DELETE FROM project_locations WHERE id = 'p1-loc'", "project_locations"},
		{"update user_confirmations", "UPDATE user_confirmations SET person_id = 'other' WHERE id = 'conf-1'", "user_confirmations"},
		{"delete user_confirmations", "DELETE FROM user_confirmations WHERE id = 'conf-1'", "user_confirmations"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
				raw, ok := tx.(*msTx)
				if !ok {
					return errors.New("tx is not the sqlite transaction")
				}
				sqlTx, err := raw.begin()
				if err != nil {
					return err
				}
				_, err = sqlTx.ExecContext(ctx, tc.statement)
				return err
			})
			if err == nil {
				t.Fatalf("%s succeeded; the database does not enforce immutability", tc.statement)
			}
			if !strings.Contains(err.Error(), "immutable: "+tc.table) {
				t.Errorf("%s failed with %v, want the immutability refusal of %s", tc.statement, err, tc.table)
			}
			assertUnchanged(t, store, tc.table)
		})
	}
}

func assertUnchanged(t *testing.T, store *Store, table string) {
	t.Helper()
	var count int
	query := "SELECT count(*) FROM " + table
	if err := store.write.QueryRowContext(context.Background(), query).Scan(&count); err != nil {
		t.Fatalf("count %s: %v", table, err)
	}
	if count != 1 {
		t.Errorf("rows in %s after a refused write = %d, want 1", table, count)
	}
}

// E5's authorised deletion stays possible: the immutability triggers of the
// delete-guarded tables let rows go only while the deletion_authorization
// metadata key is set, which E5 sets and removes inside its single delete
// transaction (§14). Every ordinary DELETE is still refused, as tested above.
func TestAuthorisedDeletionWindowLetsE5RemoveRows(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedVersionOnlyMemory(t, store, "memory-1", at)
	seedProject(t, store, "p1", "/work/repo")
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.PutConfirmation(ctx, port.ConfirmationRecord{
			ID: "conf-1", Version: 1, ProjectID: "p1", LocationID: "p1-loc",
			Action: port.ActionConfirmProjectLink, PersonID: "person-1", DeviceID: "device-1",
			CapturedAt: at, CreatedAt: at,
		})
	})

	// Without the key, the delete is refused (also covered above).
	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		raw := tx.(*msTx)
		sqlTx, err := raw.begin()
		if err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, "DELETE FROM memory_versions WHERE id = 'memory-1-v1'")
		return err
	})
	if err == nil || !strings.Contains(err.Error(), "immutable: memory_versions") {
		t.Fatalf("delete without authorisation = %v, want immutability refusal", err)
	}

	// Inside an authorised transaction, E5 can remove the rows of one memory
	// and clean the key before committing.
	err = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		raw := tx.(*msTx)
		sqlTx, err := raw.begin()
		if err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx,
			"INSERT INTO metadata(key, value) VALUES(?, ?)", deletionAuthorizationKey, deletionAuthorizationValue); err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx, "DELETE FROM user_confirmations WHERE id = 'conf-1'"); err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx, "DELETE FROM memory_versions WHERE id = 'memory-1-v1'"); err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx, "DELETE FROM memories WHERE id = 'memory-1'"); err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx, "DELETE FROM project_locations WHERE id = 'p1-loc'"); err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, "DELETE FROM metadata WHERE key = ?", deletionAuthorizationKey)
		return err
	})
	if err != nil {
		t.Fatalf("authorised deletion = %v, want success", err)
	}
	for _, table := range []string{"memory_versions", "project_locations", "user_confirmations"} {
		var count int
		if err := store.write.QueryRowContext(context.Background(), "SELECT count(*) FROM "+table).Scan(&count); err != nil {
			t.Fatalf("count %s: %v", table, err)
		}
		if count != 0 {
			t.Errorf("rows in %s after authorised deletion = %d, want 0", table, count)
		}
	}
	var keys int
	if err := store.write.QueryRowContext(context.Background(),
		"SELECT count(*) FROM metadata WHERE key = ?", deletionAuthorizationKey).Scan(&keys); err != nil {
		t.Fatalf("count authorisation key: %v", err)
	}
	if keys != 0 {
		t.Error("the deletion authorisation key survived; it must be removed before commit")
	}
}

// Constraint failures map to the typed errors the port promises; every other
// failure is wrapped with context and never carries stored content.
func TestErrorsNeverCarryStoredContent(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	marker := "SECRET-CONTENT-" + strings.Repeat("q", 32)
	version, err := domain.NewVersion(domain.VersionInput{
		ID:            "version-marker-1",
		Version:       1,
		Actor:         actorAgent(),
		CreatedAt:     at,
		MemoryID:      "memory-marker",
		VersionNumber: 1,
		Content:       marker,
		Source:        "source",
	})
	if err != nil {
		t.Fatalf("NewVersion: %v", err)
	}
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.PutMemory(ctx, validGlobalMemory("memory-marker", at)); err != nil {
			return err
		}
		return tx.InsertVersion(ctx, version)
	})

	// A duplicate identity failure must not echo the content of either row.
	dup, err := domain.NewVersion(domain.VersionInput{
		ID:            "version-marker-1",
		Version:       1,
		Actor:         actorAgent(),
		CreatedAt:     at,
		MemoryID:      "memory-marker",
		VersionNumber: 2,
		Content:       marker,
		Source:        "source",
	})
	if err != nil {
		t.Fatalf("NewVersion(dup): %v", err)
	}
	err = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertVersion(ctx, dup)
	})
	wantCode(t, err, domain.CodeInvalidInput, "id")
	if strings.Contains(err.Error(), marker) {
		t.Errorf("typed error echoed stored content: %v", err)
	}

	// A raw SQLite failure also never carries stored content.
	err = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		raw := tx.(*msTx)
		sqlTx, err := raw.begin()
		if err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, "UPDATE memory_versions SET content = 'x' WHERE id = 'version-marker-1'")
		return raw.mapError(err)
	})
	if err == nil {
		t.Fatal("update on memory_versions succeeded")
	}
	if strings.Contains(err.Error(), marker) {
		t.Errorf("wrapped error echoed stored content: %v", err)
	}
}

// Both pools carry every deliberate pragma on more than one connection.
func TestReadPoolAlsoCarriesEveryPragma(t *testing.T) {
	store, _ := newStore(t)
	ctx := context.Background()
	for i := 0; i < 2; i++ {
		conn, err := store.read.Conn(ctx)
		if err != nil {
			t.Fatalf("read conn %d: %v", i, err)
		}
		var journal string
		if err := conn.QueryRowContext(ctx, "PRAGMA journal_mode").Scan(&journal); err != nil {
			t.Fatalf("read conn %d journal_mode: %v", i, err)
		}
		if journal != "wal" {
			t.Errorf("read conn %d journal_mode = %q, want wal", i, journal)
		}
		var foreignKeys, secureDelete int
		if err := conn.QueryRowContext(ctx, "PRAGMA foreign_keys").Scan(&foreignKeys); err != nil {
			t.Fatalf("read conn %d foreign_keys: %v", i, err)
		}
		if foreignKeys != 1 {
			t.Errorf("read conn %d foreign_keys = %d, want 1", i, foreignKeys)
		}
		if err := conn.QueryRowContext(ctx, "PRAGMA secure_delete").Scan(&secureDelete); err != nil {
			t.Fatalf("read conn %d secure_delete: %v", i, err)
		}
		if secureDelete != 1 {
			t.Errorf("read conn %d secure_delete = %d, want 1", i, secureDelete)
		}
		var synchronous, busyTimeout int
		if err := conn.QueryRowContext(ctx, "PRAGMA synchronous").Scan(&synchronous); err != nil {
			t.Fatalf("read conn %d synchronous: %v", i, err)
		}
		if synchronous != 2 {
			t.Errorf("read conn %d synchronous = %d, want 2 (FULL)", i, synchronous)
		}
		if err := conn.QueryRowContext(ctx, "PRAGMA busy_timeout").Scan(&busyTimeout); err != nil {
			t.Fatalf("read conn %d busy_timeout: %v", i, err)
		}
		if busyTimeout != 2000 {
			t.Errorf("read conn %d busy_timeout = %d, want 2000", i, busyTimeout)
		}
		_ = conn.Close()
	}
}

// Opening an existing Mnemora database again keeps its rows and leaves no -wal
// or -shm behind once it is closed.
func TestReopenExistingDatabaseKeepsRowsAndCleansWAL(t *testing.T) {
	store, path := newStore(t)
	at := fixedTime()
	seedProject(t, store, "p1", "/work/repo")
	seedVersionOnlyMemory(t, store, "memory-1", at)
	if err := store.Close(); err != nil {
		t.Fatalf("first Close: %v", err)
	}
	if got := dirNames(t, dirOf(path)); len(got) != 1 {
		t.Errorf("files after close = %v, want only the database file", got)
	}

	reopened := openStoreAt(t, path, testOptions())
	var project port.ProjectRecord
	var memory port.MemoryRecord
	inReadTx(t, reopened, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		project, err = tx.ProjectByID(ctx, "p1")
		if err != nil {
			return err
		}
		memory, err = tx.CurrentMemory(ctx, "memory-1")
		return err
	})
	if project.ID != "p1" {
		t.Errorf("reopened project = %+v", project)
	}
	if memory.ID != "memory-1" {
		t.Errorf("reopened memory = %+v", memory)
	}
	if err := reopened.Close(); err != nil {
		t.Fatalf("second Close: %v", err)
	}
	if got := dirNames(t, dirOf(path)); len(got) != 1 {
		t.Errorf("files after second close = %v, want only the database file", got)
	}
}

func dirOf(path string) string {
	return path[:strings.LastIndex(path, string(os.PathSeparator))]
}

// Durability: a store killed abruptly (the child process is terminated with
// SIGKILL while writing) reopens with every transaction whose commit was
// acknowledged present, and no partial transaction.
func TestDurabilityAfterAbruptProcessKill(t *testing.T) {
	if os.Getenv("MNEMORA_DURABILITY_CHILD") == "1" {
		t.Skip("child mode runs in TestDurabilityHelperProcess")
	}
	path := filepath.Join(t.TempDir(), "mnemora.db")
	c := startChild(t, "TestDurabilityHelperProcess",
		"MNEMORA_DURABILITY_CHILD=1", "MNEMORA_DURABILITY_PATH="+path)

	acked := 0
	const wantAcks = 5
	for acked < wantAcks {
		line, err := c.reader.ReadString('\n')
		if len(line) > 0 {
			c.output.WriteString(line)
			if strings.HasPrefix(strings.TrimSpace(line), "ack ") {
				acked++
			}
		}
		if err != nil {
			c.stop()
			t.Fatalf("child ended before %d acknowledgements (got %d): %v\nstdout:\n%s\nstderr:\n%s",
				wantAcks, acked, err, c.output.String(), c.stderr.String())
		}
	}
	c.stop()

	store := openStoreAt(t, path, testOptions())
	var projects, locations, memories, versions int
	for _, q := range []struct {
		query string
		out   *int
	}{
		{"SELECT count(*) FROM projects", &projects},
		{"SELECT count(*) FROM project_locations", &locations},
		{"SELECT count(*) FROM memories", &memories},
		{"SELECT count(*) FROM memory_versions", &versions},
	} {
		if err := store.write.QueryRowContext(context.Background(), q.query).Scan(q.out); err != nil {
			t.Fatalf("%s: %v", q.query, err)
		}
	}
	if projects < acked {
		t.Errorf("committed projects after kill = %d, want at least the %d acknowledged", projects, acked)
	}
	if locations != projects || memories != projects || versions != projects {
		t.Errorf("partial transaction survived the kill: projects=%d locations=%d memories=%d versions=%d",
			projects, locations, memories, versions)
	}
	for i := 1; i <= acked; i++ {
		var n int
		projectID := fmt.Sprintf("kill-project-%d", i)
		if err := store.write.QueryRowContext(context.Background(),
			`SELECT count(*) FROM project_locations WHERE project_id = ?`, projectID).Scan(&n); err != nil {
			t.Fatalf("check %s: %v", projectID, err)
		}
		if n != 1 {
			t.Errorf("acknowledged project %s has %d locations, want 1", projectID, n)
		}
		if err := store.write.QueryRowContext(context.Background(),
			`SELECT count(*) FROM memory_versions WHERE memory_id = ?`, fmt.Sprintf("kill-memory-%d", i)).Scan(&n); err != nil {
			t.Fatalf("check kill-memory-%d: %v", i, err)
		}
		if n != 1 {
			t.Errorf("acknowledged memory kill-memory-%d has %d versions, want 1", i, n)
		}
	}
}

// TestDurabilityHelperProcess is the child of TestDurabilityAfterAbruptProcessKill.
func TestDurabilityHelperProcess(t *testing.T) {
	if os.Getenv("MNEMORA_DURABILITY_CHILD") != "1" {
		t.Skip("helper process only")
	}
	path := os.Getenv("MNEMORA_DURABILITY_PATH")
	store, err := Open(context.Background(), path, Options{BusyTimeout: 5 * time.Second})
	if err != nil {
		fmt.Fprintf(os.Stderr, "child Open: %v\n", err)
		os.Exit(2)
	}
	at := fixedTime()
	for i := 1; ; i++ {
		projectID := domain.ID(fmt.Sprintf("kill-project-%d", i))
		memoryID := domain.ID(fmt.Sprintf("kill-memory-%d", i))
		record := validGlobalMemory(memoryID, at.Add(time.Duration(i)*time.Nanosecond))
		version := mustVersion(t, validVersionInput(memoryID, domain.ID(fmt.Sprintf("kill-version-%d", i)), 1, actorAgent(), at))
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			if _, _, err := tx.InsertProject(ctx, projectRecord(projectID, at),
				pathLocation(projectID, domain.ID(fmt.Sprintf("kill-location-%d", i)),
					fmt.Sprintf("/work/kill/%d", i), at)); err != nil {
				return err
			}
			if err := tx.PutMemory(ctx, record); err != nil {
				return err
			}
			return tx.InsertVersion(ctx, version)
		})
		if err != nil {
			fmt.Fprintf(os.Stderr, "child tx %d: %v\n", i, err)
			os.Exit(3)
		}
		fmt.Fprintf(os.Stdout, "ack %d\n", i)
	}
}
