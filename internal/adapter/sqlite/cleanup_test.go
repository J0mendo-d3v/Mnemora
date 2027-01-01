package sqlite

import (
	"bytes"
	"context"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// T69: a cleanup that cannot truncate the WAL reports incomplete and keeps the
// pending flag; once the concurrent reader ends, the next attempt completes.
func TestT69CleanupIncompleteThenCompletes(t *testing.T) {
	ctx := context.Background()
	path := filepath.Join(t.TempDir(), "mnemora.db")
	store := openStoreAt(t, path, Options{BusyTimeout: 500 * time.Millisecond})

	// A deletion transaction marks cleanup pending.
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.MarkCleanupPending(ctx)
	})

	// Another connection holds a read snapshot open while cleanup runs.
	snapshot := make(chan struct{})
	release := make(chan struct{})
	readerDone := make(chan error, 1)
	go func() {
		readerDone <- store.WithinReadTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
			if _, err := tx.ProjectLocations(ctx, "no-such-project"); err != nil {
				return err
			}
			close(snapshot)
			<-release
			return nil
		})
	}()
	<-snapshot

	started := time.Now()
	result, err := store.PhysicalCleanup(ctx)
	elapsed := time.Since(started)
	if err != nil {
		t.Fatalf("PhysicalCleanup while a reader holds a snapshot: %v", err)
	}
	if result != port.PhysicalCleanupIncomplete {
		t.Fatalf("PhysicalCleanup = %q, want incomplete while a reader holds a snapshot", result)
	}
	if elapsed > 3*time.Second {
		t.Errorf("PhysicalCleanup took %s, want a bounded wait", elapsed)
	}

	pending := false
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		_, pending, err = tx.CleanupPending(ctx)
		return err
	})
	if !pending {
		t.Fatal("pending flag was cleared without proof of an empty WAL")
	}

	close(release)
	if err := <-readerDone; err != nil {
		t.Fatalf("reader transaction: %v", err)
	}

	result, err = store.PhysicalCleanup(ctx)
	if err != nil {
		t.Fatalf("PhysicalCleanup after the reader ended: %v", err)
	}
	if result != port.PhysicalCleanupComplete {
		t.Fatalf("PhysicalCleanup = %q, want complete after the reader ended", result)
	}

	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		_, pending, err = tx.CleanupPending(ctx)
		return err
	})
	if pending {
		t.Error("pending flag remains set after a complete cleanup")
	}
}

// T69: a crash leaves the pending flag committed without any checkpoint; the
// next Open retries the cleanup once and clears the flag.
func TestCleanupPendingIsRetriedOnOpen(t *testing.T) {
	path := filepath.Join(t.TempDir(), "mnemora.db")
	store := openStoreAt(t, path, testOptions())
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.MarkCleanupPending(ctx)
	})
	if err := store.Close(); err != nil {
		t.Fatalf("close: %v", err)
	}

	reopened := openStoreAt(t, path, testOptions())
	inReadTx(t, reopened, func(ctx context.Context, tx port.MemoryTx) error {
		_, pending, err := tx.CleanupPending(ctx)
		if err != nil {
			return err
		}
		if pending {
			t.Error("pending flag survived Open; the open-time retry did not run")
		}
		return nil
	})
}

// T69: opening while another connection holds a read snapshot still succeeds:
// the busy cleanup never prevents opening and keeps the flag.
func TestOpenWithPendingCleanupAndBusyReaderStillOpens(t *testing.T) {
	ctx := context.Background()
	path := filepath.Join(t.TempDir(), "mnemora.db")
	store := openStoreAt(t, path, testOptions())
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.MarkCleanupPending(ctx)
	})

	snapshot := make(chan struct{})
	release := make(chan struct{})
	readerDone := make(chan error, 1)
	go func() {
		readerDone <- store.WithinReadTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
			if _, err := tx.ProjectLocations(ctx, "none"); err != nil {
				return err
			}
			close(snapshot)
			<-release
			return nil
		})
	}()
	<-snapshot
	defer func() {
		close(release)
		<-readerDone
	}()

	started := time.Now()
	reopened, err := Open(ctx, path, Options{BusyTimeout: 250 * time.Millisecond})
	if err != nil {
		t.Fatalf("Open with a pending cleanup and busy reader = %v", err)
	}
	defer reopened.Close()
	if elapsed := time.Since(started); elapsed > 3*time.Second {
		t.Errorf("Open took %s, want a bounded wait", elapsed)
	}
	var pending bool
	inReadTx(t, reopened, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		_, pending, err = tx.CleanupPending(ctx)
		return err
	})
	if !pending {
		t.Error("pending flag was cleared while a reader held the WAL busy")
	}
}

// T68/T69: a marker word deleted from an ordinary table is absent from the
// database, -wal and -shm bytes after a complete cleanup, and the clear's own
// write leaves no deleted bytes in the WAL.
func TestCleanupLeavesNoDeletedMarkerBytes(t *testing.T) {
	ctx := context.Background()
	path := filepath.Join(t.TempDir(), "mnemora.db")
	store := openStoreAt(t, path, testOptions())
	marker := "MARKER-" + strings.Repeat("z", 1024)

	execRaw(t, store.write, "CREATE TABLE probe(id INTEGER PRIMARY KEY, body TEXT) STRICT")
	execRaw(t, store.write, "INSERT INTO probe(id, body) VALUES(1, ?)", marker)
	execRaw(t, store.write, "DELETE FROM probe WHERE id = 1")

	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.MarkCleanupPending(ctx)
	})
	result, err := store.PhysicalCleanup(ctx)
	if err != nil {
		t.Fatalf("PhysicalCleanup: %v", err)
	}
	if result != port.PhysicalCleanupComplete {
		t.Fatalf("PhysicalCleanup = %q, want complete", result)
	}

	for _, name := range dirNames(t, filepath.Dir(path)) {
		data := readFile(t, filepath.Join(filepath.Dir(path), name))
		if bytes.Contains(data, []byte("MARKER-")) {
			t.Errorf("%s still contains the deleted marker", name)
		}
	}
}

// T69: two connections to the same file share the flag; the second one
// observes it set by the first and clears it after its own cleanup.
func TestCleanupFlagIsSharedBetweenTwoConnections(t *testing.T) {
	ctx := context.Background()
	path := filepath.Join(t.TempDir(), "mnemora.db")
	first := openStoreAt(t, path, testOptions())
	second := openStoreAt(t, path, testOptions())

	inTx(t, first, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.MarkCleanupPending(ctx)
	})
	var pending bool
	inReadTx(t, second, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		_, pending, err = tx.CleanupPending(ctx)
		return err
	})
	if !pending {
		t.Fatal("second connection does not see the pending flag written by the first")
	}

	result, err := second.PhysicalCleanup(ctx)
	if err != nil || result != port.PhysicalCleanupComplete {
		t.Fatalf("PhysicalCleanup on second connection = %q, %v; want complete", result, err)
	}
	inReadTx(t, first, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		_, pending, err = tx.CleanupPending(ctx)
		return err
	})
	if pending {
		t.Error("first connection still sees the flag after the second completed the cleanup")
	}
}

// T69: a deletion that commits between the truncate and the clear must not
// lose its flag: the clear removes only the token read before the truncate.
func TestCleanupClearDoesNotDropNewerDeletionFlag(t *testing.T) {
	ctx := context.Background()
	store, _ := newStore(t)

	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.MarkCleanupPending(ctx)
	})
	oldToken := ""
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		oldToken, _, err = tx.CleanupPending(ctx)
		return err
	})

	// A newer deletion replaces the token.
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.MarkCleanupPending(ctx)
	})
	cleared, err := store.clearCleanupToken(ctx, oldToken)
	if err != nil {
		t.Fatalf("clearCleanupToken: %v", err)
	}
	if cleared {
		t.Fatal("clear removed a token that a newer deletion had replaced")
	}
	var pending bool
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		_, pending, err = tx.CleanupPending(ctx)
		return err
	})
	if !pending {
		t.Error("the newer deletion's pending flag was lost")
	}
}

// T69: the cleanup token is never reused. Clearing the flag deletes the row,
// so a later MarkCleanupPending must not write the same token again: an older
// cleaner holding the previous token could otherwise remove the newer
// deletion's flag.
func TestCleanupTokenIsNeverReused(t *testing.T) {
	ctx := context.Background()
	store, _ := newStore(t)

	readToken := func() string {
		t.Helper()
		var token string
		inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
			var err error
			token, _, err = tx.CleanupPending(ctx)
			return err
		})
		return token
	}

	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.MarkCleanupPending(ctx)
	})
	t1 := readToken()
	if t1 == "" {
		t.Fatal("first pending token is empty")
	}
	if cleared, err := store.clearCleanupToken(ctx, t1); err != nil || !cleared {
		t.Fatalf("clear t1 = %v, %v; want cleared", cleared, err)
	}

	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.MarkCleanupPending(ctx)
	})
	t2 := readToken()
	if t2 == "" {
		t.Fatal("second pending token is empty")
	}
	if t2 == t1 {
		t.Fatalf("token reused across mark/clear/mark: %q", t2)
	}

	if cleared, err := store.clearCleanupToken(ctx, t1); err != nil {
		t.Fatalf("clear with old token: %v", err)
	} else if cleared {
		t.Fatal("cleared the newer deletion's flag with the old token")
	}
	var pending bool
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		_, pending, err = tx.CleanupPending(ctx)
		return err
	})
	if !pending {
		t.Error("the newer deletion's pending flag was removed by an old token")
	}
}

// R1-002: without a pending flag cleanup still reports complete only on proof.
// A concurrent reader holding a snapshot with frames in the WAL makes the
// checkpoint busy, so the answer is incomplete until the reader ends.
func TestCleanupWithoutFlagStillNeedsProof(t *testing.T) {
	ctx := context.Background()
	path := filepath.Join(t.TempDir(), "mnemora.db")
	store := openStoreAt(t, path, Options{BusyTimeout: 500 * time.Millisecond})
	at := fixedTime()
	seedProject(t, store, "p1", "/work/repo")

	snapshot := make(chan struct{})
	release := make(chan struct{})
	readerDone := make(chan error, 1)
	go func() {
		readerDone <- store.WithinReadTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
			if _, err := tx.ProjectLocations(ctx, "p1"); err != nil {
				return err
			}
			close(snapshot)
			<-release
			return nil
		})
	}()
	<-snapshot

	// A committed write puts frames in the WAL while the reader holds its
	// snapshot, so a TRUNCATE checkpoint cannot complete.
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, _, err := tx.InsertProject(ctx, projectRecord("p2", at),
			pathLocation("p2", "l2", "/work/other", at))
		return err
	})

	result, err := store.PhysicalCleanup(ctx)
	if err != nil {
		t.Fatalf("PhysicalCleanup with a busy reader and no flag: %v", err)
	}
	if result != port.PhysicalCleanupIncomplete {
		t.Fatalf("PhysicalCleanup = %q, want incomplete while the WAL cannot be truncated", result)
	}

	close(release)
	if err := <-readerDone; err != nil {
		t.Fatalf("reader transaction: %v", err)
	}
	result, err = store.PhysicalCleanup(ctx)
	if err != nil {
		t.Fatalf("PhysicalCleanup after the reader ended: %v", err)
	}
	if result != port.PhysicalCleanupComplete {
		t.Fatalf("PhysicalCleanup = %q, want complete after the reader ended", result)
	}
}

// R3-001: ReplaceIdempotencyResult rewrites the stored result of an existing
// key and reports not_found for an unknown key.
func TestReplaceIdempotencyResult(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertIdempotencyKey(ctx, port.IdempotencyRecord{
			Key: "k1", Operation: "status.cleanup", Fingerprint: "f1",
			Result: []byte(`"incomplete"`), CreatedAt: at,
		})
	})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.ReplaceIdempotencyResult(ctx, "k1", []byte(`"complete"`))
	})
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		rec, err := tx.FindIdempotencyKey(ctx, "k1")
		if err != nil {
			return err
		}
		if string(rec.Result) != `"complete"` {
			t.Errorf("stored result = %s, want \"complete\"", rec.Result)
		}
		if rec.Operation != "status.cleanup" || rec.Fingerprint != "f1" || !rec.CreatedAt.Equal(at) {
			t.Errorf("replace changed metadata: %+v", rec)
		}
		return nil
	})
	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.ReplaceIdempotencyResult(ctx, "missing", []byte(`"complete"`))
	})
	wantCode(t, err, domain.CodeNotFound, "idempotency_key")
}
