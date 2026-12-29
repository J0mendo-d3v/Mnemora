package sqlite

import (
	"context"
	"database/sql"
	"fmt"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// applyE2Schema brings a schema V1 transaction to V2 and populates the new
// columns from the rows already stored. E1 files migrate in place: every
// existing version gains its normalised content and its full-text row, so an
// updated database is immediately searchable. It runs inside the migration's
// single transaction, so a failure leaves the file as it was.
func applyE2Schema(ctx context.Context, tx *sql.Tx) error {
	for _, statement := range schemaV2 {
		if _, err := tx.ExecContext(ctx, statement); err != nil {
			return fmt.Errorf("sqlite: migrate schema: %w", err)
		}
	}
	if err := backfillE2Schema(ctx, tx); err != nil {
		return err
	}
	// The immutability trigger returns after the backfill, so memory_versions
	// stays append-only for every ordinary write.
	if _, err := tx.ExecContext(ctx, memoryVersionsImmutableUpdate); err != nil {
		return fmt.Errorf("sqlite: migrate schema: %w", err)
	}
	return nil
}

// backfillE2Schema computes the derived E2 data of the rows an earlier schema
// stored: the normalised content of every version and its row in the text
// index. The text stored is the already secret-filtered text of the version,
// the same text the index receives on every write.
func backfillE2Schema(ctx context.Context, tx *sql.Tx) error {
	rows, err := tx.QueryContext(ctx,
		`SELECT id, memory_id, version_number, content, COALESCE(retrieval_cue, '')
		 FROM memory_versions`)
	if err != nil {
		return fmt.Errorf("sqlite: read versions to backfill: %w", err)
	}
	type versionText struct {
		id            string
		memoryID      string
		versionNumber int
		content       string
		retrievalCue  string
	}
	var stored []versionText
	for rows.Next() {
		var v versionText
		if err := rows.Scan(&v.id, &v.memoryID, &v.versionNumber, &v.content, &v.retrievalCue); err != nil {
			rows.Close()
			return fmt.Errorf("sqlite: scan version to backfill: %w", err)
		}
		stored = append(stored, v)
	}
	if err := rows.Err(); err != nil {
		rows.Close()
		return fmt.Errorf("sqlite: read versions to backfill: %w", err)
	}
	rows.Close()

	for _, v := range stored {
		if _, err := tx.ExecContext(ctx,
			`UPDATE memory_versions SET normalized_content = ? WHERE id = ?`,
			domain.NormalizeContent(v.content), v.id); err != nil {
			return fmt.Errorf("sqlite: backfill normalized content: %w", err)
		}
		if err := insertSearchRow(ctx, tx, v.memoryID, v.versionNumber, v.content, v.retrievalCue); err != nil {
			return err
		}
	}
	return nil
}

// insertSearchRow stores one version's searchable text in the full-text index.
// The values arriving here are the filtered ones the store holds; nothing
// else may be written to the index (D-E2-3).
func insertSearchRow(ctx context.Context, exec interface {
	ExecContext(context.Context, string, ...any) (sql.Result, error)
}, memoryID string, versionNumber int, content, retrievalCue string) error {
	if _, err := exec.ExecContext(ctx,
		`INSERT INTO memory_search (memory_id, version_number, content, retrieval_cue) VALUES (?, ?, ?, ?)`,
		memoryID, versionNumber, content, retrievalCue); err != nil {
		return fmt.Errorf("sqlite: index memory text: %w", err)
	}
	return nil
}
