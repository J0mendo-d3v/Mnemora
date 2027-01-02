package sqlite

import (
	"context"
	"reflect"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// §3, §9: the informative commit and dirty flag of a version round-trip, and a
// version without them reads them absent.
func TestVersionCommitRoundTrip(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedVersionOnlyMemory(t, store, "memory-c1", at)

	dirty := true
	withCommit := mustVersion(t, func() domain.VersionInput {
		in := validVersionInput("memory-c1", "version-c1-2", 2, actorAgent(), at)
		in.Commit = "abc123def456"
		in.Dirty = &dirty
		return in
	}())
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertVersion(ctx, withCommit)
	})
	var got domain.MemoryVersion
	var first domain.MemoryVersion
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.Version(ctx, "memory-c1", 2)
		if err != nil {
			return err
		}
		first, err = tx.Version(ctx, "memory-c1", 1)
		return err
	})
	if got.Commit() != "abc123def456" {
		t.Errorf("Commit = %q, want %q", got.Commit(), "abc123def456")
	}
	if got.Dirty() == nil || !*got.Dirty() {
		t.Errorf("Dirty = %v, want true", got.Dirty())
	}
	if first.Commit() != "" {
		t.Errorf("Commit of a version stored without one = %q, want empty", first.Commit())
	}
}

// §3, §9: code_state_files rows are written per immutable version and read
// back ordered by file path; a duplicate path, a blank row and a missing
// version are refused without storing anything.
func TestCodeStateFilesRoundTripAndRules(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedVersionOnlyMemory(t, store, "memory-cs1", at)
	versionID := domain.ID("memory-cs1-v1")

	fpA := "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
	fpB := "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
	files := []port.CodeStateFileRecord{
		{MemoryVersionID: versionID, FilePath: "internal/z.go", Fingerprint: fpB},
		{MemoryVersionID: versionID, FilePath: "internal/a.go", Fingerprint: fpA},
	}
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCodeStateFiles(ctx, versionID, files)
	})

	var got []port.CodeStateFileRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.ListCodeStateFiles(ctx, versionID)
		return err
	})
	want := []port.CodeStateFileRecord{
		{MemoryVersionID: versionID, FilePath: "internal/a.go", Fingerprint: fpA},
		{MemoryVersionID: versionID, FilePath: "internal/z.go", Fingerprint: fpB},
	}
	if !reflect.DeepEqual(got, want) {
		t.Errorf("ListCodeStateFiles = %+v, want %+v", got, want)
	}

	// An unknown version has no rows.
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		empty, err := tx.ListCodeStateFiles(ctx, "missing-version")
		if err != nil {
			return err
		}
		if len(empty) != 0 {
			t.Errorf("ListCodeStateFiles(missing) = %+v, want empty", empty)
		}
		return nil
	})

	// A duplicate file path is invalid_input on file_path and stores nothing.
	before := countRows(t, store, "SELECT count(*) FROM code_state_files")
	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCodeStateFiles(ctx, versionID, []port.CodeStateFileRecord{
			{MemoryVersionID: versionID, FilePath: "internal/new.go", Fingerprint: fpA},
			{MemoryVersionID: versionID, FilePath: "internal/a.go", Fingerprint: fpA},
		})
	})
	if !domain.IsCode(err, domain.CodeInvalidInput) {
		t.Errorf("duplicate file path insert = %v, want invalid_input", err)
	}
	if after := countRows(t, store, "SELECT count(*) FROM code_state_files"); after != before {
		t.Errorf("code_state_files rows after a refused insert = %d, want %d", after, before)
	}

	// A row whose version id does not match the argument, or that names no
	// existing version, is refused.
	err = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCodeStateFiles(ctx, "missing-version", []port.CodeStateFileRecord{
			{MemoryVersionID: "missing-version", FilePath: "a.go", Fingerprint: fpA},
		})
	})
	if !domain.IsCode(err, domain.CodeNotFound) {
		t.Errorf("insert for a missing version = %v, want not_found", err)
	}
	if after := countRows(t, store, "SELECT count(*) FROM code_state_files"); after != before {
		t.Errorf("code_state_files rows after a missing-version insert = %d, want %d", after, before)
	}
}

func TestCodeStateFilesInsertRejectsMismatchedVersionAndInvalidRow(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedVersionOnlyMemory(t, store, "memory-cs2", at)
	versionID := domain.ID("memory-cs2-v1")
	fp := "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"

	for _, tc := range []struct {
		name    string
		version domain.ID
		record  port.CodeStateFileRecord
	}{
		{"row names another version", versionID,
			port.CodeStateFileRecord{MemoryVersionID: "other-version", FilePath: "a.go", Fingerprint: fp}},
		{"blank file path", versionID,
			port.CodeStateFileRecord{MemoryVersionID: versionID, FilePath: " ", Fingerprint: fp}},
		{"blank fingerprint", versionID,
			port.CodeStateFileRecord{MemoryVersionID: versionID, FilePath: "a.go", Fingerprint: " "}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
				return tx.InsertCodeStateFiles(ctx, tc.version, []port.CodeStateFileRecord{tc.record})
			})
			if !domain.IsCode(err, domain.CodeInvalidInput) {
				t.Errorf("insert = %v, want invalid_input", err)
			}
			if got := countRows(t, store, "SELECT count(*) FROM code_state_files"); got != 0 {
				t.Errorf("code_state_files rows after refusal = %d, want 0", got)
			}
		})
	}
	// No rows at all is a no-op, even without an existing version.
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCodeStateFiles(ctx, "missing", nil)
	})
}
