package sqlite

import (
	"context"
	"errors"
	"net/url"
	"strings"
	"sync"
	"testing"
	"time"

	driversqlite "modernc.org/sqlite"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

func recordFor(t *testing.T, id domain.ID, at time.Time) (port.MemoryRecord, domain.MemoryVersion) {
	t.Helper()
	record := validGlobalMemory(id, at)
	version := mustVersion(t, validVersionInput(id, domain.ID(string(id)+"-v1"), 1, actorAgent(), at))
	return record, version
}

func putMemoryWithVersion(t *testing.T, tx port.MemoryTx, record port.MemoryRecord, version domain.MemoryVersion) error {
	t.Helper()
	if err := tx.PutMemory(context.Background(), record); err != nil {
		return err
	}
	return tx.InsertVersion(context.Background(), version)
}

func TestWithinTxCommitsAllWrites(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	record, version := recordFor(t, "memory-1", at)

	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return putMemoryWithVersion(t, tx, record, version)
	})
	if err != nil {
		t.Fatalf("WithinTx = %v", err)
	}

	var got port.MemoryRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.CurrentMemory(ctx, record.ID)
		return err
	})
	if got.ID != record.ID || got.CurrentVersion != 1 {
		t.Errorf("memory after commit = %+v", got)
	}
}

func TestWithinTxRollsBackOnError(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	record, version := recordFor(t, "memory-1", at)

	sentinel := domain.NewError(domain.CodeVersionConflict, "expected_version", nil)
	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		if err := putMemoryWithVersion(t, tx, record, version); err != nil {
			return err
		}
		if err := tx.InsertIdempotencyKey(ctx, port.IdempotencyRecord{
			Key: "key-1", Operation: "save", Fingerprint: "f", Result: []byte("{}"), CreatedAt: at,
		}); err != nil {
			return err
		}
		return sentinel
	})
	if !errors.Is(err, sentinel) {
		t.Fatalf("WithinTx error = %v, want the callback error returned unchanged", err)
	}
	err = store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.CurrentMemory(ctx, record.ID)
		return err
	})
	wantCode(t, err, domain.CodeNotFound, "memory_id")
	err = store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.FindIdempotencyKey(ctx, "key-1")
		return err
	})
	wantCode(t, err, domain.CodeNotFound, "idempotency_key")
}

func TestWithinTxRollsBackOnPanicAndRePanics(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	record, version := recordFor(t, "memory-1", at)

	var recovered any
	func() {
		defer func() { recovered = recover() }()
		_ = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			if err := putMemoryWithVersion(t, tx, record, version); err != nil {
				return err
			}
			if err := tx.InsertIdempotencyKey(ctx, port.IdempotencyRecord{
				Key: "key-panic", Operation: "save", Fingerprint: "f", Result: []byte("{}"), CreatedAt: at,
			}); err != nil {
				return err
			}
			panic("boom")
		})
	}()
	if recovered != "boom" {
		t.Fatalf("recovered = %v, want the original panic re-raised", recovered)
	}
	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.CurrentMemory(ctx, record.ID)
		return err
	})
	wantCode(t, err, domain.CodeNotFound, "memory_id")
	err = store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.FindIdempotencyKey(ctx, "key-panic")
		return err
	})
	wantCode(t, err, domain.CodeNotFound, "idempotency_key")

	// The panicking transaction must also release the write lock: a second
	// store on the same file with a short busy timeout writes at once only if
	// the lock was released by the rollback.
	second, err := Open(context.Background(), store.path, Options{BusyTimeout: 100 * time.Millisecond})
	if err != nil {
		t.Fatalf("Open(second store): %v", err)
	}
	t.Cleanup(func() { _ = second.Close() })
	func() {
		defer func() { _ = recover() }()
		_ = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			panic("leak the lock")
		})
	}()
	nextRecord, nextVersion := recordFor(t, "memory-after-panic", at)
	err = second.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return putMemoryWithVersion(t, tx, nextRecord, nextVersion)
	})
	if err != nil {
		t.Fatalf("write after a panicking transaction failed (lock leaked): %v", err)
	}
}

func TestWithinTxRollsBackOnCancelledContext(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	record, version := recordFor(t, "memory-1", at)

	ctx, cancel := context.WithCancel(context.Background())
	err := store.WithinTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		if err := putMemoryWithVersion(t, tx, record, version); err != nil {
			return err
		}
		if err := tx.InsertIdempotencyKey(ctx, port.IdempotencyRecord{
			Key: "key-cancel", Operation: "save", Fingerprint: "f", Result: []byte("{}"), CreatedAt: at,
		}); err != nil {
			return err
		}
		// The callback reports success, but the context was cancelled before
		// it returned: the transaction must roll back.
		cancel()
		return nil
	})
	if !errors.Is(err, context.Canceled) {
		t.Fatalf("WithinTx = %v, want context.Canceled", err)
	}
	err = store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.CurrentMemory(ctx, record.ID)
		return err
	})
	wantCode(t, err, domain.CodeNotFound, "memory_id")
	err = store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.FindIdempotencyKey(ctx, "key-cancel")
		return err
	})
	wantCode(t, err, domain.CodeNotFound, "idempotency_key")

	t.Run("cancelled before starting", func(t *testing.T) {
		cancelled, stop := context.WithCancel(context.Background())
		stop()
		err := store.WithinTx(cancelled, func(ctx context.Context, tx port.MemoryTx) error {
			t.Fatal("callback ran with a cancelled context")
			return nil
		})
		if !errors.Is(err, context.Canceled) {
			t.Errorf("WithinTx(cancelled) = %v, want context.Canceled", err)
		}
	})
}

func TestUsingTransactionAfterItEndedFailsClearly(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	record, _ := recordFor(t, "memory-1", at)

	var leaked port.MemoryTx
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		leaked = tx
		return nil
	})
	err := leaked.PutMemory(context.Background(), record)
	if !errors.Is(err, errTxFinished) {
		t.Fatalf("PutMemory after commit = %v, want errTxFinished", err)
	}
	if err := leaked.InsertIdempotencyKey(context.Background(), port.IdempotencyRecord{
		Key: "k", Operation: "op", Result: []byte("{}"), CreatedAt: at,
	}); !errors.Is(err, errTxFinished) {
		t.Errorf("InsertIdempotencyKey after commit = %v, want errTxFinished", err)
	}
	_, err = leaked.CurrentMemory(context.Background(), record.ID)
	if !errors.Is(err, errTxFinished) {
		t.Errorf("CurrentMemory after commit = %v, want errTxFinished", err)
	}

	var leakedRead port.MemoryTx
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		leakedRead = tx
		return nil
	})
	_, err = leakedRead.CurrentMemory(context.Background(), record.ID)
	if !errors.Is(err, errTxFinished) {
		t.Errorf("CurrentMemory after read tx = %v, want errTxFinished", err)
	}
}

// WithinReadTx cannot write: SQLite refuses the write on the read-only
// connection and the store reports the refusal instead of pretending success.
func TestWithinReadTxCannotWrite(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	record, _ := recordFor(t, "memory-readonly", at)
	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.PutMemory(ctx, record)
	})
	if err == nil {
		t.Fatal("PutMemory in a read transaction succeeded")
	}
	var se *driversqlite.Error
	if !errors.As(err, &se) || se.Code()&0xff != 8 { // SQLITE_READONLY
		t.Errorf("write in read tx error = %v, want a SQLITE_READONLY failure", err)
	}
	// Nothing was written.
	err = store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.CurrentMemory(ctx, record.ID)
		return err
	})
	wantCode(t, err, domain.CodeNotFound, "memory_id")
}

// A read transaction sees one consistent snapshot while a writer commits.
func TestWithinReadTxSeesOneSnapshotWhileWriterCommits(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()

	var before int
	writerDone := make(chan error, 1)
	var afterInTx int
	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		if err := countProjects(ctx, tx, &before); err != nil {
			return err
		}
		go func() {
			writerDone <- store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
				_, _, err := tx.InsertProject(ctx, projectRecord("p-snapshot", at),
					pathLocation("p-snapshot", "l-snapshot", "/work/snapshot", at))
				return err
			})
		}()
		if err := <-writerDone; err != nil {
			return err
		}
		return countProjects(ctx, tx, &afterInTx)
	})
	if err != nil {
		t.Fatalf("WithinReadTx = %v", err)
	}
	if before != 0 {
		t.Errorf("projects before = %d, want 0", before)
	}
	if afterInTx != 0 {
		t.Errorf("projects inside the same read transaction after a writer committed = %d, want the original snapshot 0", afterInTx)
	}

	var fresh int
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return countProjects(ctx, tx, &fresh)
	})
	if fresh != 1 {
		t.Errorf("projects in a new read transaction = %d, want 1", fresh)
	}
}

func countProjects(ctx context.Context, tx port.MemoryTx, out *int) error {
	// The snapshot test counts projects through a read on the transaction's
	// own connection, so it observes exactly what the transaction sees.
	raw, ok := tx.(*msTx)
	if !ok {
		return errors.New("tx is not the sqlite transaction")
	}
	sqlTx, err := raw.begin()
	if err != nil {
		return err
	}
	return sqlTx.QueryRowContext(ctx, "SELECT count(*) FROM projects").Scan(out)
}

// A write transaction takes the write lock from the start (BEGIN IMMEDIATE):
// another connection cannot start its own write transaction while it runs,
// while a reader still can.
func TestWithinTxTakesWriteLockFromStart(t *testing.T) {
	store, path := newStore(t)
	at := fixedTime()
	record, version := recordFor(t, "memory-lock", at)

	other := rawOpen(t, path, url.Values{"_pragma": {"busy_timeout(1)"}})
	reader := rawOpen(t, path, url.Values{"_pragma": {"busy_timeout(1)"}})

	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		if err := putMemoryWithVersion(t, tx, record, version); err != nil {
			return err
		}
		if _, err := other.Exec("BEGIN IMMEDIATE"); err == nil {
			_, _ = other.Exec("ROLLBACK")
			t.Error("another connection started a write transaction while WithinTx was open; the write lock was not taken at the start")
		} else {
			var se *driversqlite.Error
			if !errors.As(err, &se) || se.Code()&0xff != 5 { // SQLITE_BUSY
				t.Errorf("second writer error = %v, want SQLITE_BUSY", err)
			}
		}
		var n int
		if err := reader.QueryRowContext(ctx, "SELECT count(*) FROM metadata").Scan(&n); err != nil {
			t.Errorf("reader failed while a write transaction was open: %v", err)
		}
		return nil
	})
	if err != nil {
		t.Fatalf("WithinTx = %v", err)
	}
	// The lock is released after commit.
	if _, err := other.Exec("BEGIN IMMEDIATE"); err != nil {
		t.Errorf("BEGIN IMMEDIATE after commit = %v, want success", err)
	} else {
		_, _ = other.Exec("ROLLBACK")
	}
}

func TestConcurrentWritersDoNotLoseUpdatesOrReportLocked(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	record, version := recordFor(t, "memory-counter", at)
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return putMemoryWithVersion(t, tx, record, version)
	})

	const goroutines = 8
	const increments = 10
	start := make(chan struct{})
	errs := make(chan error, goroutines)
	var wg sync.WaitGroup
	for g := 0; g < goroutines; g++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			<-start
			for i := 0; i < increments; i++ {
				err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
					current, err := tx.CurrentMemory(ctx, record.ID)
					if err != nil {
						return err
					}
					current.Version++
					current.UpdatedAt = at.Add(time.Duration(current.Version) * time.Nanosecond)
					return tx.UpdateMemory(ctx, current)
				})
				if err != nil {
					errs <- err
					return
				}
			}
		}()
	}
	close(start)
	wg.Wait()
	close(errs)
	for err := range errs {
		t.Errorf("concurrent write failed: %v", err)
	}

	var got port.MemoryRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.CurrentMemory(ctx, record.ID)
		return err
	})
	want := 1 + goroutines*increments
	if got.Version != want {
		t.Errorf("version after concurrent updates = %d, want %d (lost update)", got.Version, want)
	}
}

func TestConcurrentWritersNoBusyReachesCaller(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	const goroutines = 8
	start := make(chan struct{})
	errs := make(chan error, goroutines)
	var wg sync.WaitGroup
	for g := 0; g < goroutines; g++ {
		wg.Add(1)
		go func(g int) {
			defer wg.Done()
			<-start
			projectID := domain.ID("p-" + string(rune('a'+g)))
			locationID := domain.ID("l-" + string(rune('a'+g)))
			err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
				_, _, err := tx.InsertProject(ctx, projectRecord(projectID, at),
					pathLocation(projectID, locationID, "/work/"+string(projectID), at))
				return err
			})
			if err != nil {
				errs <- err
			}
		}(g)
	}
	close(start)
	wg.Wait()
	close(errs)
	for err := range errs {
		if strings.Contains(err.Error(), "database is locked") {
			t.Errorf("database is locked reached the caller within the busy timeout: %v", err)
		} else {
			t.Errorf("concurrent insert failed: %v", err)
		}
	}
}
