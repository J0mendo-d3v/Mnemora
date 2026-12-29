package sqlite

import (
	"context"
	"database/sql"
	"errors"
	"net/url"
	"os"
	"path/filepath"
	"sort"
	"testing"
	"time"

	_ "modernc.org/sqlite"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// metadataTableDDL is the shape a version 0 file already had before the first
// schema migration. Tests build those files themselves so they exercise the
// migration from a real earlier file, not from the adapter's own DDL.
const metadataTableDDL = `CREATE TABLE metadata (key TEXT PRIMARY KEY NOT NULL, value TEXT NOT NULL) STRICT`

func testOptions() Options { return Options{BusyTimeout: 2 * time.Second} }

func openStoreAt(t *testing.T, path string, opts Options) *Store {
	t.Helper()
	store, err := Open(context.Background(), path, opts)
	if err != nil {
		t.Fatalf("Open(%s): %v", path, err)
	}
	t.Cleanup(func() { _ = store.Close() })
	return store
}

func newStore(t *testing.T) (*Store, string) {
	t.Helper()
	path := filepath.Join(t.TempDir(), "mnemora.db")
	return openStoreAt(t, path, testOptions()), path
}

func inTx(t *testing.T, store *Store, fn func(context.Context, port.MemoryTx) error) {
	t.Helper()
	if err := store.WithinTx(context.Background(), fn); err != nil {
		t.Fatalf("WithinTx: %v", err)
	}
}

func inReadTx(t *testing.T, store *Store, fn func(context.Context, port.MemoryTx) error) {
	t.Helper()
	if err := store.WithinReadTx(context.Background(), fn); err != nil {
		t.Fatalf("WithinReadTx: %v", err)
	}
}

func wantCode(t *testing.T, err error, code domain.Code, field string) {
	t.Helper()
	if !domain.IsCode(err, code) {
		t.Fatalf("err = %v, want code %s", err, code)
	}
	var de *domain.Error
	if !errors.As(err, &de) {
		t.Fatalf("err = %v, want *domain.Error", err)
	}
	if field != "" && de.Field != field {
		t.Errorf("err field = %q, want %q", de.Field, field)
	}
}

func dirNames(t *testing.T, dir string) []string {
	t.Helper()
	entries, err := os.ReadDir(dir)
	if err != nil {
		t.Fatalf("read dir %s: %v", dir, err)
	}
	names := make([]string, 0, len(entries))
	for _, entry := range entries {
		names = append(names, entry.Name())
	}
	sort.Strings(names)
	return names
}

func readFile(t *testing.T, path string) []byte {
	t.Helper()
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read %s: %v", path, err)
	}
	return data
}

// rawOpen opens the file with the same driver but without the adapter's
// pool, so a test can build or tamper with a file as an outside process.
func rawOpen(t *testing.T, path string, params url.Values) *sql.DB {
	t.Helper()
	dsn := (&url.URL{Scheme: "file", Path: path, RawQuery: params.Encode()}).String()
	db, err := sql.Open("sqlite", dsn)
	if err != nil {
		t.Fatalf("sql.Open(%s): %v", dsn, err)
	}
	t.Cleanup(func() { _ = db.Close() })
	return db
}

func execRaw(t *testing.T, db *sql.DB, query string, args ...any) {
	t.Helper()
	if _, err := db.Exec(query, args...); err != nil {
		t.Fatalf("exec %q: %v", query, err)
	}
}

func asDomainError(err error, target **domain.Error) bool {
	return errors.As(err, target)
}

func actorAgent() domain.Actor {
	return domain.Actor{Kind: domain.ActorAgent, AgentID: "agent-1", DeviceID: "device-1"}
}

func actorPerson() domain.Actor {
	return domain.Actor{Kind: domain.ActorPerson, PersonID: "person-1", DeviceID: "device-1"}
}

func fixedTime() time.Time {
	return time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)
}

func seedProject(t *testing.T, store *Store, projectID domain.ID, path string) port.ProjectRecord {
	t.Helper()
	now := fixedTime()
	var project port.ProjectRecord
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		project, _, err = tx.InsertProject(ctx,
			port.ProjectRecord{ID: projectID, Version: 1, CreatedAt: now, UpdatedAt: now},
			port.ProjectLocationRecord{
				ID:        domain.ID(string(projectID) + "-loc"),
				Version:   1,
				Kind:      port.ProjectKindPath,
				Path:      path,
				CreatedAt: now,
			})
		return err
	})
	return project
}

func globalMemoryRecord(memoryID domain.ID, at time.Time) port.MemoryRecord {
	return port.MemoryRecord{
		ID:                   memoryID,
		Version:              1,
		Scope:                domain.ScopeGlobal,
		MemoryType:           domain.MemoryTypeSemantic,
		Status:               domain.StatusActive,
		CurrentVersion:       1,
		Authority:            domain.AuthorityAgentDeclared,
		DecisionConfirmation: domain.DecisionNotApplicable,
		ValidFrom:            at,
		UpdatedAt:            at,
	}
}

func simpleVersion(t *testing.T, memoryID domain.ID, number int, id domain.ID, actor domain.Actor, createdAt time.Time) domain.MemoryVersion {
	t.Helper()
	version, err := domain.NewVersion(domain.VersionInput{
		ID:              id,
		Version:         1,
		Actor:           actor,
		CreatedAt:       createdAt,
		MemoryID:        memoryID,
		VersionNumber:   number,
		Content:         "content of " + string(id),
		Source:          "source",
		MemoryType:      domain.MemoryTypeSemantic,
		ProvenanceLevel: domain.ProvenanceDeclared,
		EpistemicStatus: domain.EpistemicObservation,
		RetrievalCue:    "cue",
		Relevance:       "relevance",
	})
	if err != nil {
		t.Fatalf("NewVersion(%s): %v", id, err)
	}
	return version
}
