// Package sqlite implements port.MemoryStore on a single SQLite file. It owns
// the file, its schema, its transactions and the pragmas every pooled
// connection carries.
package sqlite

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"net/url"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	driversqlite "modernc.org/sqlite"

	"github.com/J0mendo-d3v/Mnemora/internal/adapter/system"
	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// SchemaVersion is the newest schema this adapter opens, migrates to and
// reports to status (§3). A file that declares a newer one is refused.
// Version 1 is E1; version 2 adds the normalised content and the text index
// of E2 (§11, §12); version 3 adds pending_cases, relations and evidence and
// the approval cases of the decisions E1 and E2 stored (E3, §3, §5, §6);
// version 4 adds the immutable deletion marks registry and lets a memory be
// deleted while a case or a proposal still names it (E5, §3, §14); version 5
// adds code_state_files, the informative commit on memory_versions and the
// mechanical duplicate case as one open case per unordered pair (E6, §3, §9).
const SchemaVersion = 5

// applicationID marks a Mnemora database so a foreign SQLite file is refused
// instead of initialised over. "MNMR".
const applicationID = 0x4D4E4D52

// Options are the explicit settings of an open store. BusyTimeout is how long
// a connection waits for another writer's lock before failing; zero would make
// concurrent writers fail at once, so the caller must choose one.
//
// Clock and IDs are optional sources for the rows a migration writes itself.
// The v3 migration opens the approval case of each decision stored before E3
// (D-E3-1), and those rows need a date and an id. When the caller injects
// them (the composition already owns a Clock and an IDGenerator), the
// migration uses them; when they are absent, Open falls back to the system UTC
// clock and the local UUIDv7 generator of internal/adapter/system, which are
// the same implementation the stage-1 composition uses, so an injected source
// is always preferred and a nil one never makes Open fail.
type Options struct {
	BusyTimeout time.Duration
	Clock       port.Clock
	IDs         port.IDGenerator
}

// Store is the SQLite implementation of port.MemoryStore. Writes use one pool
// that takes the write lock at BEGIN IMMEDIATE; reads use a read-only pool so
// SQLite itself refuses a write inside a read transaction.
type Store struct {
	write *sql.DB
	read  *sql.DB
	path  string
	busy  time.Duration
}

// Open opens or initialises the database at path. It creates the file with
// mode 0600 only when it does not exist and refuses a missing parent directory
// instead of creating it. An existing file is probed read-only before the
// write pool opens: a file that is not a Mnemora database, a corrupt one or one
// with a newer schema_version is refused without writing to it. A file with no
// content (empty, or a valid SQLite database with an empty sqlite_schema and
// application_id 0) is an interrupted creation, and Open completes it.
func Open(ctx context.Context, path string, opts Options) (*Store, error) {
	if strings.TrimSpace(path) == "" {
		return nil, domain.NewError(domain.CodeInvalidInput, "path", nil)
	}
	if opts.BusyTimeout <= 0 {
		return nil, domain.NewError(domain.CodeInvalidInput, "busy_timeout", nil)
	}
	absolute, err := filepath.Abs(path)
	if err != nil {
		return nil, domain.NewError(domain.CodeInvalidInput, "path", nil)
	}
	absolute = filepath.Clean(absolute)

	exists, err := prepareFile(absolute)
	if err != nil {
		return nil, err
	}

	var probed probeState
	if exists {
		var probeErr error
		probed, probeErr = probeFile(ctx, absolute, opts.BusyTimeout)
		if probeErr != nil {
			return nil, probeErr
		}
		switch {
		case probed.kind == probeTooNew:
			return nil, domain.NewError(domain.CodeSchemaTooNew, "schema_version",
				map[string]any{"supported": SchemaVersion})
		case probed.kind == probeForeign || probed.kind == probeCorrupt:
			return nil, probed.err
		}
	}

	// A file the probe found ready at the current schema with no deletion
	// authorisation to clear needs no write transaction: Open takes no write
	// lock, so opening while another writer holds it succeeds at once instead
	// of waiting out the busy timeout. Every other case (new file, interrupted
	// creation, older schema, committed authorisation) still runs the
	// migration and cleanup transaction.
	clean := exists && probed.kind == probeReady &&
		probed.schemaVersion == SchemaVersion && !probed.deletionAuthorisation

	writeDB, err := sql.Open("sqlite", storeDSN(absolute, opts.BusyTimeout, false))
	if err != nil {
		return nil, fmt.Errorf("sqlite: open %s: %w", absolute, err)
	}
	writeDB.SetMaxIdleConns(4)
	if !clean {
		clock, ids := migrationSources(opts)
		if err := migrate(ctx, writeDB, opts.BusyTimeout, clock, ids); err != nil {
			_ = writeDB.Close()
			return nil, err
		}
		if err := clearDeletionAuthorisation(ctx, writeDB, opts.BusyTimeout); err != nil {
			_ = writeDB.Close()
			return nil, err
		}
	}

	// A pending cleanup left by a crash or a busy checkpoint is retried once
	// on the write pool. A busy or failing retry never prevents opening and
	// leaves the flag for status with cleanup (§14, E5T4).
	retryCleanupOnOpen(ctx, &Store{write: writeDB, path: absolute}, exists && probed.kind == probeReady &&
		probed.cleanupPending && probed.schemaVersion == SchemaVersion)

	readDB, err := sql.Open("sqlite", storeDSN(absolute, opts.BusyTimeout, true))
	if err != nil {
		_ = writeDB.Close()
		return nil, fmt.Errorf("sqlite: open read pool: %w", err)
	}
	readDB.SetMaxIdleConns(4)
	return &Store{write: writeDB, read: readDB, path: absolute, busy: opts.BusyTimeout}, nil
}

// prepareFile reports whether a database file already exists. When it does not,
// it creates it exclusively with mode 0600 inside an existing directory; it
// never creates the parent.
func prepareFile(path string) (bool, error) {
	info, err := os.Stat(path)
	switch {
	case err == nil:
		if info.IsDir() {
			return false, fmt.Errorf("sqlite: database path %s is a directory", path)
		}
		if !info.Mode().IsRegular() {
			return false, fmt.Errorf("sqlite: database path %s is not a regular file", path)
		}
		return true, nil
	case !errors.Is(err, os.ErrNotExist):
		return false, fmt.Errorf("sqlite: stat %s: %w", path, err)
	}

	parent := filepath.Dir(path)
	parentInfo, err := os.Stat(parent)
	if err != nil || !parentInfo.IsDir() {
		return false, fmt.Errorf("sqlite: parent directory %s does not exist", parent)
	}
	file, err := os.OpenFile(path, os.O_CREATE|os.O_EXCL|os.O_RDWR, 0o600)
	if err != nil {
		if errors.Is(err, os.ErrExist) {
			// Another process created the file between the stat and the
			// exclusive create; treat it as an existing file and probe it.
			return true, nil
		}
		return false, fmt.Errorf("sqlite: create %s: %w", path, err)
	}
	if err := file.Close(); err != nil {
		return false, fmt.Errorf("sqlite: close new %s: %w", path, err)
	}
	return false, nil
}

// storeDSN builds the file URI. Every connection of the pool runs the same
// pragmas: WAL, foreign keys, secure_delete, busy timeout, synchronous=FULL and
// recursive triggers (so a trigger fires even for an insert-or-replace). The
// write pool takes the write lock at BEGIN IMMEDIATE.
func storeDSN(path string, busy time.Duration, readOnly bool) string {
	ms := strconv.FormatInt(busy.Milliseconds(), 10)
	if busy < time.Millisecond {
		ms = "1"
	}
	query := url.Values{}
	// The busy timeout goes through _busy_timeout, not _pragma: the driver
	// applies it before the other query pragmas, so a write pragma such as
	// journal_mode(WAL) waits for another connection's lock instead of failing
	// at once with SQLITE_BUSY.
	query.Set("_busy_timeout", ms)
	query["_pragma"] = []string{
		"foreign_keys(1)",
		"journal_mode(WAL)",
		"synchronous(FULL)",
		"secure_delete(1)",
		"recursive_triggers(1)",
	}
	if readOnly {
		query.Set("mode", "ro")
	} else {
		query.Set("_txlock", "immediate")
	}
	return (&url.URL{Scheme: "file", Path: path, RawQuery: query.Encode()}).String()
}

// probeKind is what a read-only probe found in an existing file.
type probeKind int

const (
	probeReady   probeKind = iota // a Mnemora database at a supported version
	probeEmpty                    // a file with no content: an interrupted creation
	probeTooNew                   // a Mnemora database with a newer schema_version
	probeForeign                  // not a Mnemora database
	probeCorrupt                  // a damaged file
)

// probeState is the result of probing an existing file. err carries the
// refusal for foreign and corrupt files; a file with no content needs no
// refusal. schemaVersion and deletionAuthorisation tell Open whether the file
// is already current with nothing to clear, so no write transaction is needed.
type probeState struct {
	kind probeKind
	// schemaVersion is the stored schema_version of a ready file.
	schemaVersion         int
	deletionAuthorisation bool
	cleanupPending        bool
	err                   error
}

// probeHookKey carries a test-only seam in the context of one probe call: the
// hook runs right after the probe reads application_id and before it reads
// sqlite_schema. It is per-call instead of a package variable, so parallel
// tests cannot race on it.
type probeHookKey struct{}

// withAfterProbeApplicationID returns a context whose probe calls fn once,
// right after reading application_id.
func withAfterProbeApplicationID(ctx context.Context, fn func()) context.Context {
	return context.WithValue(ctx, probeHookKey{}, fn)
}

func afterProbeApplicationID(ctx context.Context) {
	if fn, ok := ctx.Value(probeHookKey{}).(func()); ok {
		fn()
	}
}

// probeFile reads a file without changing it: a read-only connection, and
// immutable only when neither -wal nor -shm exists. With a WAL or its -shm,
// SQLite needs the shared-memory index and an immutable read would be unsafe
// (it can report a false corruption while another process writes). A file
// with no content is an interrupted creation, not a foreign database.
func probeFile(ctx context.Context, path string, busy time.Duration) (probeState, error) {
	if info, statErr := os.Stat(path); statErr == nil && info.Size() == 0 {
		return probeState{kind: probeEmpty}, nil
	}
	query := url.Values{}
	ms := busy.Milliseconds()
	if ms < 1 {
		ms = 1
	}
	query.Set("_busy_timeout", strconv.FormatInt(ms, 10))
	query.Set("mode", "ro")
	if _, walErr := os.Stat(path + "-wal"); errors.Is(walErr, os.ErrNotExist) {
		if _, shmErr := os.Stat(path + "-shm"); errors.Is(shmErr, os.ErrNotExist) {
			query.Set("immutable", "1")
		}
	}
	dsn := (&url.URL{Scheme: "file", Path: path, RawQuery: query.Encode()}).String()
	db, err := sql.Open("sqlite", dsn)
	if err != nil {
		return probeState{}, fmt.Errorf("sqlite: probe %s: %w", path, err)
	}
	defer db.Close()

	var applicationIDValue int
	if err := db.QueryRowContext(ctx, "PRAGMA application_id").Scan(&applicationIDValue); err != nil {
		return probeState{}, corruptOrWrap("probe "+path, err)
	}
	afterProbeApplicationID(ctx)
	var objects int
	if err := db.QueryRowContext(ctx,
		"SELECT count(*) FROM sqlite_schema WHERE type IN ('table', 'index', 'view', 'trigger')").Scan(&objects); err != nil {
		return probeState{}, corruptOrWrap("probe "+path, err)
	}
	if objects > 0 && applicationIDValue == 0 {
		// The two reads are separate snapshots: another process opening the
		// same path may have committed its first migration (which sets
		// application_id, the schema and metadata in one transaction) between
		// them. Re-read application_id once; a genuinely foreign database
		// still reports 0 and is refused below.
		if err := db.QueryRowContext(ctx, "PRAGMA application_id").Scan(&applicationIDValue); err != nil {
			return probeState{}, corruptOrWrap("probe "+path, err)
		}
	}
	if objects == 0 {
		if applicationIDValue == 0 {
			// A valid SQLite database with an empty schema and no application
			// id holds nothing to lose: an interrupted creation.
			return probeState{kind: probeEmpty}, nil
		}
		return probeState{kind: probeForeign, err: fmt.Errorf("sqlite: %s is not a Mnemora database: foreign application_id %d",
			path, applicationIDValue)}, nil
	}
	if applicationIDValue != applicationID {
		return probeState{kind: probeForeign, err: fmt.Errorf("sqlite: %s is not a Mnemora database: application_id is %d, want %d",
			path, applicationIDValue, applicationID)}, nil
	}

	if check, checkErr := quickCheck(ctx, db); checkErr != nil {
		return probeState{kind: probeCorrupt, err: corruptOrWrap("probe "+path, checkErr)}, nil
	} else if check != "ok" {
		return probeState{kind: probeCorrupt, err: fmt.Errorf("sqlite: %s is corrupt: %s", path, check)}, nil
	}

	var value string
	err = db.QueryRowContext(ctx, "SELECT value FROM metadata WHERE key = 'schema_version'").Scan(&value)
	if err != nil {
		if errors.Is(err, sql.ErrNoRows) {
			return probeState{kind: probeForeign, err: fmt.Errorf("sqlite: %s is not a Mnemora database: metadata has no schema_version", path)}, nil
		}
		return probeState{kind: probeCorrupt, err: corruptOrWrap("probe "+path, err)}, nil
	}
	version, convErr := strconv.Atoi(strings.TrimSpace(value))
	if convErr != nil || version < 0 {
		return probeState{kind: probeCorrupt, err: fmt.Errorf("sqlite: %s has an invalid schema_version", path)}, nil
	}
	if version > SchemaVersion {
		return probeState{kind: probeTooNew}, nil
	}
	authorised, err := probeDeletionAuthorisation(ctx, db)
	if err != nil {
		return probeState{kind: probeCorrupt, err: corruptOrWrap("probe "+path, err)}, nil
	}
	cleanup, err := probeCleanupPending(ctx, db)
	if err != nil {
		return probeState{kind: probeCorrupt, err: corruptOrWrap("probe "+path, err)}, nil
	}
	return probeState{kind: probeReady, schemaVersion: version, deletionAuthorisation: authorised, cleanupPending: cleanup}, nil
}

// probeDeletionAuthorisation reports whether the metadata holds the deletion
// authorisation key. It runs as its own read-only statement, not in a shared
// snapshot with the rest of the probe; a stale answer only makes Open run the
// idempotent cleanup transaction again.
func probeDeletionAuthorisation(ctx context.Context, db *sql.DB) (bool, error) {
	var value string
	err := db.QueryRowContext(ctx, "SELECT value FROM metadata WHERE key = ?", deletionAuthorizationKey).Scan(&value)
	if errors.Is(err, sql.ErrNoRows) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	return value == deletionAuthorizationValue, nil
}

// probeCleanupPending reports whether the metadata holds the cleanup_pending
// flag, so Open retries a cleanup a previous process could not finish (§14).
func probeCleanupPending(ctx context.Context, db *sql.DB) (bool, error) {
	var value string
	err := db.QueryRowContext(ctx, "SELECT value FROM metadata WHERE key = ?", cleanupPendingKey).Scan(&value)
	if errors.Is(err, sql.ErrNoRows) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	return true, nil
}

// quickCheck runs PRAGMA quick_check and returns "ok" or the first problem it
// reports. On a healthy 100 MB database it takes about 70 ms, so it runs on
// every Open of an existing Mnemora file: a damaged file is refused before any
// write, and the cost is small next to opening a store.
func quickCheck(ctx context.Context, db *sql.DB) (string, error) {
	var check string
	if err := db.QueryRowContext(ctx, "PRAGMA quick_check").Scan(&check); err != nil {
		return "", err
	}
	return check, nil
}

// migrationSources returns the clock and id generator a migration writes its
// own rows with: the injected ones when present, otherwise the system clock
// and the local UUIDv7 generator (the same implementations the composition
// injects). An absent source never fails Open; a supplied one is always used.
func migrationSources(opts Options) (port.Clock, port.IDGenerator) {
	clock := opts.Clock
	if clock == nil {
		clock = system.NewClock()
	}
	ids := opts.IDs
	if ids == nil {
		ids = system.NewIDGenerator()
	}
	return clock, ids
}

// migrate brings a database to SchemaVersion. The current version is read
// inside the migration's write transaction, not from the earlier probe: when
// several processes open a new path at once, the first one creates the schema
// and commits, and the others see the committed version and do nothing. The
// whole change, including metadata and application_id, runs in one
// transaction, so a failure leaves the file as it was (§3).
func migrate(ctx context.Context, db *sql.DB, busy time.Duration, clock port.Clock, ids port.IDGenerator) error {
	// The migration runs its own transaction on the same connection, so the
	// table rebuild of v4 can run with foreign keys off and verify the whole
	// database before commit, while every pool connection keeps the pragma
	// on.
	conn, err := migrationConn(ctx, db, busy)
	if err != nil {
		return err
	}
	defer conn.Close()
	// PRAGMA foreign_keys is a no-op inside a transaction, so it is switched
	// off on this dedicated connection before the transaction starts and
	// restored before the connection returns to the pool.
	return withForeignKeysOff(ctx, conn, func() error {
		return migrateOn(ctx, conn, busy, clock, ids)
	})
}

// withForeignKeysOff runs fn on conn with foreign keys switched off and
// restores the pragma before returning, even when the caller's context is
// cancelled: the restore uses a live context and reads the pragma back, so a
// connection never returns to the pool with foreign keys off.
func withForeignKeysOff(ctx context.Context, conn *sql.Conn, fn func() error) error {
	if _, err := conn.ExecContext(ctx, "PRAGMA foreign_keys = OFF"); err != nil {
		return fmt.Errorf("sqlite: disable foreign keys for migration: %w", err)
	}
	runErr := fn()
	restoreCtx := context.WithoutCancel(ctx)
	if _, err := conn.ExecContext(restoreCtx, "PRAGMA foreign_keys = ON"); err != nil {
		return errors.Join(runErr, fmt.Errorf("sqlite: restore foreign keys after migration: %w", err))
	}
	var on int
	if err := conn.QueryRowContext(restoreCtx, "PRAGMA foreign_keys").Scan(&on); err != nil {
		return errors.Join(runErr, fmt.Errorf("sqlite: read foreign keys after migration: %w", err))
	}
	if on != 1 {
		return errors.Join(runErr, fmt.Errorf("sqlite: foreign keys after migration = %d, want 1", on))
	}
	return runErr
}

// migrateOn is the body of migrate on the connection whose foreign keys were
// switched off by withForeignKeysOff.
func migrateOn(ctx context.Context, conn *sql.Conn, busy time.Duration, clock port.Clock, ids port.IDGenerator) error {
	tx, err := beginWriteTxOn(ctx, conn, busy)
	if err != nil {
		return err
	}
	version, err := storedSchemaVersion(ctx, tx)
	if err != nil {
		_ = tx.Rollback()
		return err
	}
	if version > SchemaVersion {
		_ = tx.Rollback()
		return domain.NewError(domain.CodeSchemaTooNew, "schema_version",
			map[string]any{"supported": SchemaVersion})
	}
	if version == SchemaVersion {
		if err := tx.Commit(); err != nil {
			return fmt.Errorf("sqlite: commit migration: %w", err)
		}
		return nil
	}
	// A brand-new or version 0 file needs the whole E1 schema first; a file
	// created by E1 already has it and only receives what E2 adds; a file
	// created by E1 or E2 receives what E3 adds.
	if version == 0 {
		for _, statement := range schemaV1 {
			if _, err := tx.ExecContext(ctx, statement); err != nil {
				_ = tx.Rollback()
				return fmt.Errorf("sqlite: migrate schema: %w", err)
			}
		}
	}
	if version < 2 {
		if err := applyE2Schema(ctx, tx); err != nil {
			_ = tx.Rollback()
			return err
		}
	}
	if version < 3 {
		if err := applyE3Schema(ctx, tx, clock, ids); err != nil {
			_ = tx.Rollback()
			return err
		}
	}
	if _, err := tx.ExecContext(ctx,
		`INSERT INTO metadata (key, value) VALUES ('schema_version', ?)
		 ON CONFLICT(key) DO UPDATE SET value = excluded.value`,
		strconv.Itoa(SchemaVersion)); err != nil {
		_ = tx.Rollback()
		return fmt.Errorf("sqlite: write schema_version: %w", err)
	}
	if version < 4 {
		// SQLite's documented table-rebuild procedure: foreign keys are off
		// while the tables that named a memory are recreated, and the whole
		// database is checked again before the transaction commits.
		if err := applyV4Schema(ctx, tx); err != nil {
			_ = tx.Rollback()
			return err
		}
		if err := checkForeignKeys(ctx, tx); err != nil {
			_ = tx.Rollback()
			return err
		}
	}
	if version < 5 {
		// The v5 rebuild of pending_cases runs with foreign keys off and the
		// whole database is checked again before the transaction commits.
		if err := applyV5Schema(ctx, tx); err != nil {
			_ = tx.Rollback()
			return err
		}
		if err := checkForeignKeys(ctx, tx); err != nil {
			_ = tx.Rollback()
			return err
		}
	}
	if _, err := tx.ExecContext(ctx, fmt.Sprintf("PRAGMA application_id = %d", applicationID)); err != nil {
		_ = tx.Rollback()
		return fmt.Errorf("sqlite: set application_id: %w", err)
	}
	if err := tx.Commit(); err != nil {
		return fmt.Errorf("sqlite: commit migration: %w", err)
	}
	return nil
}

// checkForeignKeys refuses a migration that would leave a row naming a parent
// that does not exist: the migration runs with foreign keys off, so this
// replaces the check the foreign keys would have made.
func checkForeignKeys(ctx context.Context, tx *sql.Tx) error {
	rows, err := tx.QueryContext(ctx, "PRAGMA foreign_key_check")
	if err != nil {
		return fmt.Errorf("sqlite: check foreign keys: %w", err)
	}
	defer rows.Close()
	if rows.Next() {
		return fmt.Errorf("sqlite: migrate leaves a foreign key violation")
	}
	if err := rows.Err(); err != nil {
		return fmt.Errorf("sqlite: check foreign keys: %w", err)
	}
	return nil
}

// storedSchemaVersion reads the committed schema_version of the open write
// transaction, or 0 when the metadata table or the row does not exist yet.
func storedSchemaVersion(ctx context.Context, tx *sql.Tx) (int, error) {
	rows, err := tx.QueryContext(ctx,
		"SELECT count(*) FROM sqlite_schema WHERE type = 'table' AND name = 'metadata'")
	if err != nil {
		return 0, fmt.Errorf("sqlite: read schema: %w", err)
	}
	hasMetadata := false
	if rows.Next() {
		var count int
		if err := rows.Scan(&count); err != nil {
			rows.Close()
			return 0, fmt.Errorf("sqlite: read schema: %w", err)
		}
		hasMetadata = count > 0
	}
	if err := rows.Err(); err != nil {
		rows.Close()
		return 0, fmt.Errorf("sqlite: read schema: %w", err)
	}
	rows.Close()
	if !hasMetadata {
		return 0, nil
	}
	var value string
	err = tx.QueryRowContext(ctx, "SELECT value FROM metadata WHERE key = 'schema_version'").Scan(&value)
	if errors.Is(err, sql.ErrNoRows) {
		return 0, nil
	}
	if err != nil {
		return 0, fmt.Errorf("sqlite: read schema_version: %w", err)
	}
	version, convErr := strconv.Atoi(strings.TrimSpace(value))
	if convErr != nil || version < 0 {
		return 0, fmt.Errorf("sqlite: invalid schema_version")
	}
	return version, nil
}

// beginWriteTx starts a write transaction with the write lock taken at once.
// BEGIN IMMEDIATE may be rejected with SQLITE_BUSY without honouring the busy
// timeout in every path (for example when another connection is still setting
// up the shared-memory index), so it retries until the timeout expires.
func beginWriteTx(ctx context.Context, db *sql.DB, busy time.Duration) (*sql.Tx, error) {
	deadline := time.Now().Add(busy)
	for {
		tx, err := db.BeginTx(ctx, nil)
		if err == nil {
			return tx, nil
		}
		if !isBusy(err) || time.Now().After(deadline) {
			return nil, fmt.Errorf("sqlite: begin write transaction: %w", err)
		}
		if ctxErr := ctx.Err(); ctxErr != nil {
			return nil, ctxErr
		}
		select {
		case <-ctx.Done():
			return nil, ctx.Err()
		case <-time.After(time.Millisecond):
		}
	}
}

// migrationConn takes a dedicated connection from the pool, retrying while
// another process still holds the file, as beginWriteTx does.
func migrationConn(ctx context.Context, db *sql.DB, busy time.Duration) (*sql.Conn, error) {
	deadline := time.Now().Add(busy)
	for {
		conn, err := db.Conn(ctx)
		if err == nil {
			return conn, nil
		}
		if !isBusy(err) || time.Now().After(deadline) {
			return nil, fmt.Errorf("sqlite: open migration connection: %w", err)
		}
		if ctxErr := ctx.Err(); ctxErr != nil {
			return nil, ctxErr
		}
		select {
		case <-ctx.Done():
			return nil, ctx.Err()
		case <-time.After(time.Millisecond):
		}
	}
}

// beginWriteTxOn starts a write transaction on one dedicated connection with
// the same retry as beginWriteTx.
func beginWriteTxOn(ctx context.Context, conn *sql.Conn, busy time.Duration) (*sql.Tx, error) {
	deadline := time.Now().Add(busy)
	for {
		tx, err := conn.BeginTx(ctx, nil)
		if err == nil {
			return tx, nil
		}
		if !isBusy(err) || time.Now().After(deadline) {
			return nil, fmt.Errorf("sqlite: begin write transaction: %w", err)
		}
		if ctxErr := ctx.Err(); ctxErr != nil {
			return nil, ctxErr
		}
		select {
		case <-ctx.Done():
			return nil, ctx.Err()
		case <-time.After(time.Millisecond):
		}
	}
}

func isBusy(err error) bool {
	var se *driversqlite.Error
	return errors.As(err, &se) && se.Code()&0xff == 5 // SQLITE_BUSY
}

// clearDeletionAuthorisation removes a committed deletion authorisation key.
// While the key is present the immutability triggers let rows of the protected
// tables go, so Open refuses to leave it there: the key belongs only to E5's
// single delete transaction, which sets and removes it before committing.
func clearDeletionAuthorisation(ctx context.Context, db *sql.DB, busy time.Duration) error {
	tx, err := beginWriteTx(ctx, db, busy)
	if err != nil {
		return err
	}
	result, err := tx.ExecContext(ctx, "DELETE FROM metadata WHERE key = ?", deletionAuthorizationKey)
	if err != nil {
		_ = tx.Rollback()
		return fmt.Errorf("sqlite: clear deletion authorisation: %w", err)
	}
	affected, err := result.RowsAffected()
	if err != nil {
		_ = tx.Rollback()
		return fmt.Errorf("sqlite: clear deletion authorisation: %w", err)
	}
	if affected == 0 {
		_ = tx.Rollback()
		return nil
	}
	if err := tx.Commit(); err != nil {
		return fmt.Errorf("sqlite: commit authorisation cleanup: %w", err)
	}
	return nil
}

// Close releases both pools. The read pool goes first, then the write pool
// checkpoints and truncates the WAL on an open write connection so the -wal
// and -shm files are gone when the last connection closes. A checkpoint that
// another process holds busy is not an error: the WAL is still valid.
func (s *Store) Close() error {
	readErr := s.read.Close()
	if s.write != nil {
		ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		var busy, logFrames, checkpointed int
		_ = s.write.QueryRowContext(ctx, "PRAGMA wal_checkpoint(TRUNCATE)").Scan(&busy, &logFrames, &checkpointed)
		cancel()
	}
	writeErr := s.write.Close()
	if readErr != nil {
		return readErr
	}
	return writeErr
}

// errTxFinished is what every method of a transaction returns once the
// transaction has ended, so a leaked transaction value fails clearly instead
// of touching a pooled connection.
var errTxFinished = errors.New("sqlite: transaction already finished")

// msTx is the transactional view handed to a WithinTx or WithinReadTx callback.
type msTx struct {
	tx       *sql.Tx
	finished bool
}

func (t *msTx) begin() (*sql.Tx, error) {
	if t.finished || t.tx == nil {
		return nil, errTxFinished
	}
	return t.tx, nil
}

func (t *msTx) finish() {
	t.finished = true
	t.tx = nil
}

// WithinTx runs fn in one atomic write transaction. BEGIN IMMEDIATE takes the
// write lock at the start, so two writers never race to upgrade a lock. The
// transaction commits only when fn returns nil and the context is still live;
// an error, a panic or a cancelled context rolls everything back. A panic is
// re-raised after rollback.
func (s *Store) WithinTx(ctx context.Context, fn func(context.Context, port.MemoryTx) error) error {
	sqlTx, err := beginWriteTx(ctx, s.write, s.busy)
	if err != nil {
		return err
	}
	tx := &msTx{tx: sqlTx}
	return runTx(ctx, sqlTx, tx, fn)
}

// WithinReadTx runs fn in a read-only transaction. The read pool is opened
// read-only so SQLite refuses any write, and the transaction sees one snapshot
// for its whole life while other connections commit.
func (s *Store) WithinReadTx(ctx context.Context, fn func(context.Context, port.MemoryTx) error) error {
	sqlTx, err := s.read.BeginTx(ctx, &sql.TxOptions{ReadOnly: true})
	if err != nil {
		return fmt.Errorf("sqlite: begin read transaction: %w", err)
	}
	tx := &msTx{tx: sqlTx}
	return runTx(ctx, sqlTx, tx, fn)
}

func runTx(ctx context.Context, sqlTx *sql.Tx, tx *msTx, fn func(context.Context, port.MemoryTx) error) error {
	defer func() {
		if recovered := recover(); recovered != nil {
			tx.finish()
			_ = sqlTx.Rollback()
			panic(recovered)
		}
	}()
	if err := fn(ctx, tx); err != nil {
		tx.finish()
		if rollbackErr := sqlTx.Rollback(); rollbackErr != nil && !errors.Is(rollbackErr, sql.ErrTxDone) {
			return errors.Join(err, fmt.Errorf("sqlite: rollback: %w", rollbackErr))
		}
		return err
	}
	if err := ctx.Err(); err != nil {
		tx.finish()
		_ = sqlTx.Rollback()
		return err
	}
	tx.finish()
	if err := sqlTx.Commit(); err != nil {
		return fmt.Errorf("sqlite: commit transaction: %w", err)
	}
	return nil
}
