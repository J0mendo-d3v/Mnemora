package sqlite

import (
	"context"
	"crypto/rand"
	"database/sql"
	"encoding/hex"
	"errors"
	"fmt"
	"os"

	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// cleanupPendingKey is the metadata row an authorised deletion sets inside
// its transaction (§14) and physical cleanup removes only after the WAL is
// truncated. Its value is a fresh random token on every set, so a clear can
// tell "the flag I saw" from a later deletion's flag even after the row was
// cleared and set again.
const cleanupPendingKey = "cleanup_pending"

// MarkCleanupPending sets the pending cleanup flag inside the caller's
// transaction, so the flag and the deletion commit or roll back together
// (§14). Every call writes a fresh 16-byte random token: clearing deletes the
// row, so a counter would restart and an older cleaner's guarded clear could
// remove a newer deletion's flag.
func (t *msTx) MarkCleanupPending(ctx context.Context) error {
	buf := make([]byte, 16)
	if _, err := rand.Read(buf); err != nil {
		return fmt.Errorf("sqlite: generate cleanup token: %w", err)
	}
	token := hex.EncodeToString(buf)
	_, err := t.exec(ctx, `INSERT INTO metadata (key, value) VALUES (?, ?)
		ON CONFLICT(key) DO UPDATE SET value = excluded.value`, cleanupPendingKey, token)
	return err
}

// CleanupPending reads the pending cleanup flag and its token. It returns a
// zero token and false when no deletion has left cleanup pending.
func (t *msTx) CleanupPending(ctx context.Context) (string, bool, error) {
	rows, err := t.query(ctx, `SELECT value FROM metadata WHERE key = ?`, cleanupPendingKey)
	if err != nil {
		return "", false, err
	}
	defer rows.Close()
	if !rows.Next() {
		if err := rows.Err(); err != nil {
			return "", false, fmt.Errorf("sqlite: read cleanup flag: %w", err)
		}
		return "", false, nil
	}
	var token string
	if err := rows.Scan(&token); err != nil {
		return "", false, fmt.Errorf("sqlite: read cleanup flag: %w", err)
	}
	return token, true, rows.Err()
}

// PhysicalCleanup truncates the WAL and clears the pending flag only on
// proof. The WAL is empty when the checkpoint reports no busy value and the
// -wal file is absent or zero bytes long: a busy checkpoint from a concurrent
// reader leaves the flag in place and returns incomplete (§14, T69).
//
// Clearing the flag is itself a write and adds a frame to the WAL, so the
// condition "the WAL is really empty" is checked again right after the
// clear's own transaction, before reporting complete. The clear is guarded by
// the token read before the truncate: a deletion committed in between wrote a
// new token, and the guarded DELETE leaves its flag untouched.
func (s *Store) PhysicalCleanup(ctx context.Context) (port.PhysicalCleanupResult, error) {
	token, pending, err := s.readCleanupToken(ctx)
	if err != nil {
		return "", err
	}
	if !pending {
		// Without a pending flag status still runs and answers complete
		// (§15, E5T4): the checkpoint is attempted as a best-effort tidy-up
		// and never reported as pending work.
		_ = s.checkpointTruncate(ctx)
		return port.PhysicalCleanupComplete, nil
	}

	if err := s.checkpointTruncate(ctx); err != nil || !s.walEmpty() {
		return port.PhysicalCleanupIncomplete, nil
	}

	cleared, err := s.clearCleanupToken(ctx, token)
	if err != nil {
		return "", err
	}
	if !cleared {
		// A deletion committed between the read and the clear set a new
		// token: its bytes are in the WAL and its flag stays. Retry once; a
		// further deletion keeps it pending and reported incomplete.
		return port.PhysicalCleanupIncomplete, nil
	}

	// The clear's own transaction added frames to the WAL. Truncate again so
	// no deleted bytes remain there; the flag is already gone, so an empty
	// proof holds even when this second truncate is busy.
	if err := s.checkpointTruncate(ctx); err == nil && s.walEmpty() {
		return port.PhysicalCleanupComplete, nil
	}
	if s.walEmpty() {
		return port.PhysicalCleanupComplete, nil
	}
	return port.PhysicalCleanupIncomplete, nil
}

func (s *Store) readCleanupToken(ctx context.Context) (string, bool, error) {
	var token string
	var pending bool
	err := s.WithinReadTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		token, pending, err = tx.CleanupPending(ctx)
		return err
	})
	return token, pending, err
}

// clearCleanupToken removes the flag only when it still holds token, the value
// read before the truncate. A deletion that set a new token between the read
// and this write is never lost.
func (s *Store) clearCleanupToken(ctx context.Context, token string) (bool, error) {
	cleared := false
	err := s.WithinTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		m, ok := tx.(*msTx)
		if !ok {
			return errors.New("sqlite: clear cleanup token needs a sqlite transaction")
		}
		sqlTx, err := m.begin()
		if err != nil {
			return err
		}
		result, err := sqlTx.ExecContext(ctx,
			`DELETE FROM metadata WHERE key = ? AND value = ?`, cleanupPendingKey, token)
		if err != nil {
			return fmt.Errorf("sqlite: clear cleanup flag: %w", err)
		}
		affected, err := result.RowsAffected()
		if err != nil {
			return fmt.Errorf("sqlite: clear cleanup flag: %w", err)
		}
		if affected == 0 {
			return errNoCleanupClear
		}
		cleared = true
		return nil
	})
	if errors.Is(err, errNoCleanupClear) {
		return false, nil
	}
	return cleared, err
}

var errNoCleanupClear = errors.New("sqlite: cleanup token changed")

// checkpointTruncate runs PRAGMA wal_checkpoint(TRUNCATE) on a write
// connection and reads its three result values (busy, log frames,
// checkpointed frames). It fails when the pragma reports busy.
func (s *Store) checkpointTruncate(ctx context.Context) error {
	conn, err := s.write.Conn(ctx)
	if err != nil {
		return err
	}
	defer conn.Close()
	var busy, logFrames, checkpointed int
	if err := conn.QueryRowContext(ctx, "PRAGMA wal_checkpoint(TRUNCATE)").Scan(&busy, &logFrames, &checkpointed); err != nil {
		if isBusy(err) {
			return err
		}
		return err
	}
	if busy != 0 {
		return errCheckpointBusy
	}
	return nil
}

var errCheckpointBusy = errors.New("sqlite: checkpoint busy")

// walEmpty reports whether the -wal file is absent or empty: the proof that
// no deleted bytes remain beside the database file.
func (s *Store) walEmpty() bool {
	info, err := os.Stat(s.path + "-wal")
	if errors.Is(err, os.ErrNotExist) {
		return true
	}
	if err != nil {
		return false
	}
	return info.Size() == 0
}

// retryCleanupOnOpen retries a pending physical cleanup once when Open finds
// the flag committed by a deletion whose cleanup did not finish (§14). A
// failing or busy cleanup never prevents opening: the flag stays and status
// with cleanup retries later.
func retryCleanupOnOpen(ctx context.Context, store *Store, committed bool) {
	if !committed {
		return
	}
	token, pending, err := readCleanupTokenOn(ctx, store.write)
	if err != nil || !pending {
		return
	}
	if err := store.checkpointTruncate(ctx); err != nil || !store.walEmpty() {
		return
	}
	if cleared, err := store.clearCleanupToken(ctx, token); err != nil || !cleared {
		return
	}
	_ = store.checkpointTruncate(ctx)
}

func readCleanupTokenOn(ctx context.Context, db *sql.DB) (string, bool, error) {
	var token string
	err := db.QueryRowContext(ctx, `SELECT value FROM metadata WHERE key = ?`, cleanupPendingKey).Scan(&token)
	if errors.Is(err, sql.ErrNoRows) {
		return "", false, nil
	}
	if err != nil {
		return "", false, err
	}
	return token, true, nil
}
