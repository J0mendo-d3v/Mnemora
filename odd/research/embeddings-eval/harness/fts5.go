package main

import (
	"context"
	"database/sql"
	"os"
	"path/filepath"
	"strings"
	"unicode"

	_ "modernc.org/sqlite"
)

// fts5Index is the baseline: the FTS5 table of Mnemora's schemaV2 and the
// quoted-conjunction expression of internal/adapter/sqlite/search.go, ranked
// by bm25.
type fts5Index struct {
	db *sql.DB
}

// openFTS5 creates the baseline index in a temp directory. The temp directory
// is removed when the process exits; it never lives in the repository.
func buildFTS5Index(ctx context.Context, memories []Memory) (*fts5Index, error) {
	dir, err := os.MkdirTemp("", "mnemora-fts5-")
	if err != nil {
		return nil, err
	}
	// The database file is scratch state of this run.
	path := filepath.Join(dir, "baseline.db")
	db, err := sql.Open("sqlite", path)
	if err != nil {
		return nil, err
	}
	db.SetMaxOpenConns(1)
	if _, err := db.ExecContext(ctx, `CREATE VIRTUAL TABLE memory_search USING fts5(
		content, retrieval_cue, memory_id UNINDEXED, version_number UNINDEXED,
		tokenize = 'unicode61 remove_diacritics 2')`); err != nil {
		db.Close()
		return nil, err
	}
	for _, m := range memories {
		if _, err := db.ExecContext(ctx,
			`INSERT INTO memory_search(memory_id, version_number, content, retrieval_cue) VALUES(?, 1, ?, ?)`,
			m.ID, m.Content, m.RetrievalCue); err != nil {
			db.Close()
			return nil, err
		}
	}
	return &fts5Index{db: db}, nil
}

// search returns memory ids in bm25 order, the same shape as Mnemora's
// search: a conjunction of quoted tokens, never raw FTS syntax.
func (f *fts5Index) search(ctx context.Context, raw string, limit int) ([]string, error) {
	expr := buildFTSExpression(raw)
	if expr == "" {
		return nil, nil
	}
	rows, err := f.db.QueryContext(ctx,
		`SELECT memory_id FROM memory_search WHERE memory_search MATCH ? ORDER BY bm25(memory_search), memory_id ASC LIMIT ?`,
		expr, limit)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var ids []string
	for rows.Next() {
		var id string
		if err := rows.Scan(&id); err != nil {
			return nil, err
		}
		ids = append(ids, id)
	}
	return ids, rows.Err()
}

func (f *fts5Index) close() {
	if f != nil && f.db != nil {
		f.db.Close()
	}
}

// buildFTSExpression mirrors internal/adapter/sqlite/search.go: every token
// is quoted and the tokens are joined with spaces, so FTS reads the query as
// a conjunction and never as phrase, OR or column syntax.
func buildFTSExpression(raw string) string {
	tokens := ftsTokens(raw)
	if len(tokens) == 0 {
		return ""
	}
	quoted := make([]string, 0, len(tokens))
	for _, token := range tokens {
		quoted = append(quoted, `"`+token+`"`)
	}
	return strings.Join(quoted, " ")
}

// ftsTokens splits the raw query the way the unicode61 tokenizer does and
// keeps combining marks, exactly as Mnemora's search.go does.
func ftsTokens(raw string) []string {
	var tokens []string
	var current strings.Builder
	flush := func() {
		if current.Len() == 0 {
			return
		}
		tokens = append(tokens, current.String())
		current.Reset()
	}
	for _, r := range raw {
		if unicode.IsLetter(r) || unicode.IsDigit(r) || r == '_' || unicode.Is(unicode.Mn, r) {
			current.WriteRune(r)
			continue
		}
		flush()
	}
	flush()
	return tokens
}
