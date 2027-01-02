package sqlite

import (
	"context"
	"fmt"
	"strings"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// InsertCodeStateFiles stores the `code_state_files` rows of one immutable
// version (§3, §9). Every row is validated and must name the version the
// caller passed; the version must exist. A second row for the same path of a
// version is refused by the primary key and maps to invalid_input on
// file_path. All rows are written in the caller's transaction, so a failure
// stores nothing.
func (t *msTx) InsertCodeStateFiles(ctx context.Context, versionID domain.ID, files []port.CodeStateFileRecord) error {
	if versionID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "memory_version_id", nil)
	}
	if len(files) == 0 {
		return nil
	}
	if err := t.exists(ctx, `SELECT 1 FROM memory_versions WHERE id = ?`, string(versionID)); err != nil {
		if domain.IsCode(err, domain.CodeNotFound) {
			return domain.NewError(domain.CodeNotFound, "memory_version_id", nil)
		}
		return err
	}
	for _, file := range files {
		if err := file.Validate(); err != nil {
			return err
		}
		if file.MemoryVersionID != versionID {
			return domain.NewError(domain.CodeInvalidInput, "memory_version_id", nil)
		}
		if _, err := t.exec(ctx, `INSERT INTO code_state_files(memory_version_id, file_path, fingerprint)
			VALUES (?, ?, ?)`,
			string(versionID), strings.TrimSpace(file.FilePath), strings.TrimSpace(file.Fingerprint)); err != nil {
			return err
		}
	}
	return nil
}

// ListCodeStateFiles returns the code state files of the version ordered by
// file path ascending. An unknown version id gives an empty slice, not an
// error: a version stored before schema v5 or a memory without code state has
// no rows.
func (t *msTx) ListCodeStateFiles(ctx context.Context, versionID domain.ID) ([]port.CodeStateFileRecord, error) {
	if versionID.IsEmpty() {
		return nil, domain.NewError(domain.CodeInvalidInput, "memory_version_id", nil)
	}
	rows, err := t.query(ctx, `SELECT memory_version_id, file_path, fingerprint
		FROM code_state_files WHERE memory_version_id = ? ORDER BY file_path ASC`, string(versionID))
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]port.CodeStateFileRecord, 0)
	for rows.Next() {
		var record port.CodeStateFileRecord
		var versionIDText string
		if err := rows.Scan(&versionIDText, &record.FilePath, &record.Fingerprint); err != nil {
			return nil, fmt.Errorf("sqlite: scan code state file: %w", err)
		}
		record.MemoryVersionID = domain.ID(versionIDText)
		out = append(out, record)
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("sqlite: list code state files: %w", err)
	}
	return out, nil
}
