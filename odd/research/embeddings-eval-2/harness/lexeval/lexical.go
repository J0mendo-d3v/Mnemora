package lexeval

import (
	"context"
	"database/sql"
	"os"
	"path/filepath"

	_ "modernc.org/sqlite"
)

// LexicalIndex is the FTS5 table of one lexical competitor of addendum 1. It
// lives in the same fresh system temp directory as the baseline index and is
// removed when the process exits.
type LexicalIndex struct {
	db *sql.DB
}

// BuildStemIndex is competitor A: an FTS5 table whose two indexed columns hold
// the memory's cue and content already transformed by the Spanish/English
// stemmer rule of addendum A1. The tokenizer keeps underscores inside a token
// so a code identifier is one term and not two.
func BuildStemIndex(ctx context.Context, memories []Memory) (*LexicalIndex, error) {
	idx, err := newLexicalIndex("mnemora-eval2-stem-")
	if err != nil {
		return nil, err
	}
	if _, err := idx.db.ExecContext(ctx, `CREATE VIRTUAL TABLE memory_stem USING fts5(
		content, retrieval_cue, memory_id UNINDEXED,
		tokenize = 'unicode61 remove_diacritics 2 tokenchars ''_''')`); err != nil {
		idx.Close()
		return nil, err
	}
	for _, m := range memories {
		if _, err := idx.db.ExecContext(ctx,
			`INSERT INTO memory_stem(memory_id, content, retrieval_cue) VALUES(?, ?, ?)`,
			m.ID,
			StemDocumentText(m.Content, m.Language),
			StemDocumentText(m.RetrievalCue, m.Language)); err != nil {
			idx.Close()
			return nil, err
		}
	}
	return idx, nil
}

// BuildTrigramIndex is competitor B: FTS5's trigram tokenizer over the
// original text, without a stemmer. removeDiacritics selects between
// `trigram remove_diacritics 1` (the B variant) and plain `trigram` (the
// extra pre-registered variant).
func BuildTrigramIndex(ctx context.Context, memories []Memory, removeDiacritics bool) (*LexicalIndex, error) {
	idx, err := newLexicalIndex("mnemora-eval2-trigram-")
	if err != nil {
		return nil, err
	}
	tokenizer := "trigram remove_diacritics 1"
	if !removeDiacritics {
		tokenizer = "trigram"
	}
	if _, err := idx.db.ExecContext(ctx, `CREATE VIRTUAL TABLE memory_trigram USING fts5(
		content, retrieval_cue, memory_id UNINDEXED,
		tokenize = '`+tokenizer+`')`); err != nil {
		idx.Close()
		return nil, err
	}
	for _, m := range memories {
		if _, err := idx.db.ExecContext(ctx,
			`INSERT INTO memory_trigram(memory_id, content, retrieval_cue) VALUES(?, ?, ?)`,
			m.ID, m.Content, m.RetrievalCue); err != nil {
			idx.Close()
			return nil, err
		}
	}
	return idx, nil
}

func newLexicalIndex(prefix string) (*LexicalIndex, error) {
	dir, err := os.MkdirTemp("", prefix)
	if err != nil {
		return nil, err
	}
	db, err := sql.Open("sqlite", filepath.Join(dir, "lexical.db"))
	if err != nil {
		return nil, err
	}
	db.SetMaxOpenConns(1)
	return &LexicalIndex{db: db}, nil
}

// Search runs one FTS5 MATCH expression ordered by bm25 with ties by id.
func (l *LexicalIndex) Search(ctx context.Context, table, expr string, limit int) ([]string, error) {
	if expr == "" {
		return nil, nil
	}
	rows, err := l.db.QueryContext(ctx,
		`SELECT memory_id FROM `+table+` WHERE `+table+` MATCH ? ORDER BY bm25(`+table+`), memory_id ASC LIMIT ?`,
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
func (l *LexicalIndex) Close() {
	if l != nil && l.db != nil {
		l.db.Close()
	}
}
