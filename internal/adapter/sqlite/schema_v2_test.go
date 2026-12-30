package sqlite

import (
	"context"
	"fmt"
	"net/url"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// The E2 schema adds the normalised content and the text index to a database
// created by E1. An existing schema_version 1 file migrates in place: its rows
// survive, its versions gain their normalised content, and the index is
// populated with the text that was already stored.
func TestSchemaMigratesFromE1ToE2(t *testing.T) {
	path := filepath.Join(t.TempDir(), "mnemora.db")

	// Build an E1 file with the E1 schema and one stored memory, as an
	// earlier version of Mnemora left it.
	raw := rawOpen(t, path, url.Values{"_pragma": {"busy_timeout(1000)"}})
	for _, statement := range schemaV1 {
		execRaw(t, raw, statement)
	}
	execRaw(t, raw, fmt.Sprintf("PRAGMA application_id = %d", applicationID))
	execRaw(t, raw, "INSERT INTO metadata(key, value) VALUES('schema_version', '1')")
	execRaw(t, raw, `INSERT INTO projects(id, version, created_at, updated_at)
		VALUES('p1', 1, '2026-01-02T03:04:05.000000000Z', '2026-01-02T03:04:05.000000000Z')`)
	execRaw(t, raw, `INSERT INTO memories(id, version, project_id, scope, memory_type, status,
		current_version, topic_key, authority, decision_confirmation, proposal_state,
		valid_from, updated_at)
		VALUES('memory-1', 1, 'p1', 'project', 'semantic', 'active', 1, 'base-de-datos/motor',
			'agent_declared', 'not_applicable', 'none',
			'2026-01-02T03:04:05.000000000Z', '2026-01-02T03:04:05.000000000Z')`)
	execRaw(t, raw, `INSERT INTO memory_versions(id, version, actor_kind, agent_id, device_id, created_at,
		memory_id, version_number, content, source, memory_type, topic_key, provenance_level,
		epistemic_status, retrieval_cue, relevance, valid_from)
		VALUES('memory-1-v1', 1, 'agent', 'agent-1', 'device-1', '2026-01-02T03:04:05.000000000Z',
			'memory-1', 1, 'El motor de base de datos es SQLite.', 'agent', 'semantic',
			'base-de-datos/motor', 'declared', 'observation', 'cuando se pregunte por la sesión',
			'relevance', '2026-01-02T03:04:05.000000000Z')`)
	if err := raw.Close(); err != nil {
		t.Fatalf("close E1 file: %v", err)
	}

	// Opening the file migrates it to the current schema.
	store := openStoreAt(t, path, testOptions())
	var version string
	if err := store.write.QueryRowContext(context.Background(),
		"SELECT value FROM metadata WHERE key = 'schema_version'").Scan(&version); err != nil {
		t.Fatalf("read schema_version: %v", err)
	}
	if version != fmt.Sprint(SchemaVersion) {
		t.Errorf("schema_version after migration = %q, want %d", version, SchemaVersion)
	}

	// The stored version survived, gained its normalised content and is in the
	// index already: the text is searchable right after the migration.
	var got domain.MemoryVersion
	var normalized string
	if err := store.write.QueryRowContext(context.Background(),
		"SELECT normalized_content FROM memory_versions WHERE id = 'memory-1-v1'").Scan(&normalized); err != nil {
		t.Fatalf("read normalized_content: %v", err)
	}
	if normalized != "el motor de base de datos es sqlite." {
		t.Errorf("normalized_content after migration = %q, want the normalised content", normalized)
	}
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.Version(ctx, "memory-1", 1)
		return err
	})
	if got.Content() != "El motor de base de datos es SQLite." || got.TopicKey() != "base-de-datos/motor" {
		t.Errorf("migrated version = %q/%q", got.Content(), got.TopicKey())
	}

	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		entries, err := tx.SearchText(ctx, port.TextQuery{
			Text: "sesion", ProjectID: "p1", ScopeFilter: port.ScopeFilterProject,
			At: fixedTime().Add(24 * time.Hour),
		})
		if err != nil {
			return err
		}
		if len(entries) != 1 || entries[0].MemoryID != "memory-1" {
			t.Errorf("SearchText after migration = %v, want memory-1 in the populated index", briefIDs(entries))
		}
		return nil
	})
	if err != nil {
		t.Fatalf("SearchText after migration: %v", err)
	}

	// The immutability trigger is back after the backfill: the migrated table
	// stays append-only, and a new version on the migrated file is indexed
	// with its normalised content as any other write.
	err = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		raw := tx.(*msTx)
		sqlTx, err := raw.begin()
		if err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, "UPDATE memory_versions SET content = 'x' WHERE id = 'memory-1-v1'")
		return err
	})
	if err == nil || !strings.Contains(err.Error(), "immutable: memory_versions") {
		t.Errorf("update on migrated memory_versions = %v, want the immutability refusal", err)
	}

	next := mustVersion(t, validVersionInput("memory-1", "memory-1-v2", 2, actorAgent(), fixedTime()))
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertVersion(ctx, next)
	})
	if err := store.write.QueryRowContext(context.Background(),
		"SELECT normalized_content FROM memory_versions WHERE id = 'memory-1-v2'").Scan(&normalized); err != nil {
		t.Fatalf("read normalized_content of the new version: %v", err)
	}
	if normalized != "content of memory-1-v2" {
		t.Errorf("normalized_content of the new version = %q, want the normalised content", normalized)
	}
}

// T46 regression: a schema version newer than supported is still refused
// with schema_too_new after the bump, and the file is not touched.
func TestSchemaVersionNewerThanE2IsRefused(t *testing.T) {
	store, path := newStore(t)
	if err := store.Close(); err != nil {
		t.Fatalf("Close: %v", err)
	}
	raw := rawOpen(t, path, url.Values{"_pragma": {"busy_timeout(1000)"}})
	execRaw(t, raw, "UPDATE metadata SET value = ? WHERE key = 'schema_version'", fmt.Sprint(SchemaVersion+1))
	if err := raw.Close(); err != nil {
		t.Fatalf("close raw: %v", err)
	}
	before := readFile(t, path)

	_, err := Open(context.Background(), path, testOptions())
	wantCode(t, err, domain.CodeSchemaTooNew, "schema_version")
	var de *domain.Error
	if ok := asDomainError(err, &de); !ok || de.Data["supported"] != SchemaVersion {
		t.Errorf("schema_too_new data = %v, want supported=%d", de.Data, SchemaVersion)
	}
	if after := readFile(t, path); len(after) != len(before) {
		t.Errorf("file changed when refusing a newer schema")
	}
}

// E5's authorised deletion removes a memory's version rows; the index row of a
// removed version goes with it in the same transaction, so a deleted memory
// leaves nothing searchable behind (§14, T39).
func TestAuthorisedVersionDeletionRemovesItsIndexRow(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedVersionOnlyMemory(t, store, "memory-1", at)

	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		raw := tx.(*msTx)
		sqlTx, err := raw.begin()
		if err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx,
			"INSERT INTO metadata(key, value) VALUES(?, ?)", deletionAuthorizationKey, deletionAuthorizationValue); err != nil {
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
	if err != nil {
		t.Fatalf("authorised deletion: %v", err)
	}

	var indexed int
	if err := store.write.QueryRowContext(context.Background(),
		"SELECT count(*) FROM memory_search").Scan(&indexed); err != nil {
		t.Fatalf("count index rows: %v", err)
	}
	if indexed != 0 {
		t.Errorf("index rows after authorised deletion = %d, want 0", indexed)
	}
	err = store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		entries, err := tx.SearchText(ctx, port.TextQuery{
			Text: "content", ProjectID: "p1", ScopeFilter: port.ScopeFilterBoth, At: at.Add(time.Hour),
		})
		if err != nil {
			return err
		}
		if len(entries) != 0 {
			t.Errorf("SearchText after deletion = %v, want nothing", briefIDs(entries))
		}
		return nil
	})
	if err != nil {
		t.Fatalf("SearchText after deletion: %v", err)
	}
}
