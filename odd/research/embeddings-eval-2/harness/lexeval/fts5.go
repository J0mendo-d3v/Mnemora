package lexeval

import (
	"context"
	"database/sql"
	"os"
	"path/filepath"
	"strings"
	"unicode"

	_ "modernc.org/sqlite"
)

// FTS5Index holds one FTS5 table with the columns Mnemora's schemaV2 indexes
// and two query shapes over it: the product conjunction and a fair OR.
type FTS5Index struct {
	db *sql.DB
}

// BuildFTS5Index creates the index in a fresh system temp directory, which is
// never inside the repository. The SQLite scratch file is removed when the
// process exits.
func BuildFTS5Index(ctx context.Context, memories []Memory) (*FTS5Index, error) {
	dir, err := os.MkdirTemp("", "mnemora-eval2-fts5-")
	if err != nil {
		return nil, err
	}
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
	return &FTS5Index{db: db}, nil
}

// SearchConjunction is Mnemora's product query shape: every token quoted and
// joined by spaces, so FTS5 reads it as a conjunction.
func (f *FTS5Index) SearchConjunction(ctx context.Context, raw string, limit int) ([]string, error) {
	return f.Search(ctx, BuildFTSExpression(raw, " "), limit)
}

// SearchOR is the fair lexical baseline: the same quoted tokens joined by OR
// and ranked by the same bm25 column.
func (f *FTS5Index) SearchOR(ctx context.Context, raw string, limit int) ([]string, error) {
	return f.Search(ctx, BuildFTSExpression(raw, " OR "), limit)
}

// Search runs one FTS5 MATCH expression ordered by bm25 with ties by id.
func (f *FTS5Index) Search(ctx context.Context, expr string, limit int) ([]string, error) {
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

// Close closes the SQLite handle.
func (f *FTS5Index) Close() {
	if f != nil && f.db != nil {
		f.db.Close()
	}
}

// BuildFTSExpression mirrors internal/adapter/sqlite/search.go: every token
// is quoted and the tokens are joined by the given separator, so FTS never
// reads raw query syntax. The product uses a space (conjunction); the OR
// baseline uses " OR ".
func BuildFTSExpression(raw, sep string) string {
	tokens := FtsTokens(raw)
	if len(tokens) == 0 {
		return ""
	}
	quoted := make([]string, 0, len(tokens))
	for _, token := range tokens {
		quoted = append(quoted, `"`+token+`"`)
	}
	return strings.Join(quoted, sep)
}

// FtsTokens splits the raw query the way the unicode61 tokenizer does and
// keeps combining marks, exactly as Mnemora's search.go does.
func FtsTokens(raw string) []string {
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
