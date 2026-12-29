package sqlite

import (
	"context"
	"net/url"
	"path/filepath"
	"testing"
)

// FTS5 must be available in the pinned driver build and the chosen tokenizer
// (D-E2-5: unicode61 with remove_diacritics 2) must match accented Spanish,
// English and code identifiers. This is the E2T1 probe before building the
// index on top of it.
func TestFTS5ProbeWithTokenizer(t *testing.T) {
	ctx := context.Background()
	db := rawOpen(t, filepath.Join(t.TempDir(), "probe.db"),
		url.Values{"_pragma": {"busy_timeout(1000)", "foreign_keys(1)", "recursive_triggers(1)"}})
	execRaw(t, db, `CREATE VIRTUAL TABLE fts_probe USING fts5(
		content, retrieval_cue, memory_id UNINDEXED, version_number UNINDEXED,
		tokenize = 'unicode61 remove_diacritics 2')`)
	execRaw(t, db,
		`INSERT INTO fts_probe(memory_id, version_number, content, retrieval_cue)
		 VALUES('memory-1', 1, 'La sesión expira; usa SQLITE_BUSY y get_or_create_user y db.QueryRowContext', 'pista de sesión')`)

	queries := []string{
		`"sesion"`,
		`"sesión"`,
		`"session"`,
		`"SQLITE_BUSY"`,
		`"get or create user"`,
		`"db.QueryRowContext"`,
		`"base-de-datos"`,
		`"pista"`,
	}
	want := map[string]int{
		`"sesion"`:             1,
		`"sesión"`:             1,
		`"session"`:            0,
		`"SQLITE_BUSY"`:        1,
		`"get or create user"`: 1,
		`"db.QueryRowContext"`: 1,
		`"base-de-datos"`:      0,
		`"pista"`:              1,
	}
	for _, q := range queries {
		var matches int
		if err := db.QueryRowContext(ctx,
			`SELECT count(*) FROM fts_probe WHERE fts_probe MATCH ?`, q).Scan(&matches); err != nil {
			t.Fatalf("FTS5 match %q: %v", q, err)
		}
		if matches != want[q] {
			t.Errorf("FTS5 match %q = %d, want %d", q, matches, want[q])
		}
	}

	// A join onto the index with a match and bm25 ranking must work, and the
	// UNINDEXED columns must be readable as ordinary columns.
	execRaw(t, db, `CREATE TABLE memories (id TEXT PRIMARY KEY NOT NULL, current_version INTEGER NOT NULL) STRICT`)
	execRaw(t, db, `INSERT INTO memories(id, current_version) VALUES('memory-1', 1)`)
	var id, cue string
	if err := db.QueryRowContext(ctx,
		`SELECT m.id, f.retrieval_cue
		 FROM fts_probe f
		 JOIN memories m ON m.id = f.memory_id AND m.current_version = f.version_number
		 WHERE fts_probe MATCH ?
		 ORDER BY bm25(fts_probe), m.id ASC`, `"sesion"`).Scan(&id, &cue); err != nil {
		t.Fatalf("FTS5 join with bm25: %v", err)
	}
	if id != "memory-1" || cue != "pista de sesión" {
		t.Errorf("joined row = %q/%q", id, cue)
	}

	// A trigger on another table must be able to remove the index row.
	execRaw(t, db, `CREATE TABLE sources (id TEXT PRIMARY KEY NOT NULL) STRICT`)
	execRaw(t, db, `CREATE TRIGGER sources_cleanup AFTER DELETE ON sources BEGIN
		DELETE FROM fts_probe WHERE memory_id = OLD.id;
	END`)
	execRaw(t, db, `INSERT INTO sources(id) VALUES('memory-1')`)
	execRaw(t, db, `DELETE FROM sources WHERE id = 'memory-1'`)
	var remaining int
	if err := db.QueryRowContext(ctx, `SELECT count(*) FROM fts_probe`).Scan(&remaining); err != nil {
		t.Fatalf("count index rows: %v", err)
	}
	if remaining != 0 {
		t.Errorf("index rows after trigger delete = %d, want 0", remaining)
	}
}
