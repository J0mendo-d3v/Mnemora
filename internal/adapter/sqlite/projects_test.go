package sqlite

import (
	"context"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

func pathLocation(projectID domain.ID, id domain.ID, path string, at time.Time) port.ProjectLocationRecord {
	return port.ProjectLocationRecord{
		ID: id, Version: 1, ProjectID: projectID,
		Kind: port.ProjectKindPath, Path: path, CreatedAt: at,
	}
}

func gitLocation(projectID domain.ID, id domain.ID, path, commonDir, remote string, at time.Time) port.ProjectLocationRecord {
	return port.ProjectLocationRecord{
		ID: id, Version: 1, ProjectID: projectID,
		Kind: port.ProjectKindGit, Path: path, GitCommonDir: commonDir, RemoteHint: remote, CreatedAt: at,
	}
}

func projectRecord(id domain.ID, at time.Time) port.ProjectRecord {
	return port.ProjectRecord{ID: id, Version: 1, CreatedAt: at, UpdatedAt: at}
}

func TestInsertProjectAndReadBack(t *testing.T) {
	store, _ := newStore(t)
	at := time.Date(2026, 4, 5, 6, 7, 8, 123456789, time.UTC)
	project := projectRecord("project-1", at)
	first := gitLocation("project-1", "loc-1", "/work/repo", "/work/repo/.git", "github.com/org/repo", at)

	var storedProject port.ProjectRecord
	var storedLocation port.ProjectLocationRecord
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		storedProject, storedLocation, err = tx.InsertProject(ctx, project, first)
		return err
	})
	if storedProject.ID != project.ID || storedProject.Version != 1 {
		t.Errorf("stored project = %+v, want id %q version 1", storedProject, project.ID)
	}
	assertTime(t, "project created_at", storedProject.CreatedAt, at)
	assertTime(t, "project updated_at", storedProject.UpdatedAt, at)
	if storedLocation.ProjectID != project.ID || storedLocation.ID != first.ID {
		t.Errorf("stored location = %+v", storedLocation)
	}
	if storedLocation.Kind != port.ProjectKindGit || storedLocation.Path != first.Path ||
		storedLocation.GitCommonDir != first.GitCommonDir || storedLocation.RemoteHint != first.RemoteHint {
		t.Errorf("stored location fields = %+v", storedLocation)
	}
	assertTime(t, "location created_at", storedLocation.CreatedAt, at)

	var gotProject port.ProjectRecord
	var gotLocations []port.ProjectLocationRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		gotProject, err = tx.ProjectByID(ctx, project.ID)
		if err != nil {
			return err
		}
		gotLocations, err = tx.ProjectLocations(ctx, project.ID)
		return err
	})
	if gotProject.ID != project.ID || gotProject.Version != 1 {
		t.Errorf("ProjectByID = %+v", gotProject)
	}
	assertTime(t, "project created_at read", gotProject.CreatedAt, at)
	assertTime(t, "project updated_at read", gotProject.UpdatedAt, at)
	if len(gotLocations) != 1 || gotLocations[0].ID != first.ID {
		t.Fatalf("ProjectLocations = %+v", gotLocations)
	}
	if gotLocations[0].GitCommonDir != "/work/repo/.git" || gotLocations[0].RemoteHint != "github.com/org/repo" {
		t.Errorf("location read = %+v", gotLocations[0])
	}
}

func TestInsertProjectWithoutGitAndWithDefaults(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	var stored port.ProjectLocationRecord
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		_, stored, err = tx.InsertProject(ctx, projectRecord("project-path", at),
			port.ProjectLocationRecord{ID: "loc-path", Kind: port.ProjectKindPath, Path: "/work/notes", CreatedAt: at})
		return err
	})
	if stored.Version != 1 {
		t.Errorf("location version = %d, want 1", stored.Version)
	}
	if stored.GitCommonDir != "" || stored.RemoteHint != "" {
		t.Errorf("path location carries git fields: %+v", stored)
	}
}

func TestInsertProjectBoundaries(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	validFirst := pathLocation("project-1", "loc-1", "/work/one", at)

	cases := []struct {
		name      string
		project   port.ProjectRecord
		first     port.ProjectLocationRecord
		wantCode  domain.Code
		wantField string
	}{
		{"empty project id", port.ProjectRecord{CreatedAt: at, UpdatedAt: at}, validFirst, domain.CodeInvalidInput, "id"},
		{"zero project created_at", port.ProjectRecord{ID: "p"}, validFirst, domain.CodeInvalidInput, "created_at"},
		{"invalid location kind", projectRecord("p", at),
			port.ProjectLocationRecord{ID: "l", Kind: "svn", Path: "/work/x", CreatedAt: at}, domain.CodeInvalidInput, "kind"},
		{"relative location path", projectRecord("p", at),
			port.ProjectLocationRecord{ID: "l", Kind: port.ProjectKindPath, Path: "rel", CreatedAt: at}, domain.CodeInvalidInput, "path"},
		{"git location without common dir", projectRecord("p", at),
			port.ProjectLocationRecord{ID: "l", Kind: port.ProjectKindGit, Path: "/work/x", CreatedAt: at}, domain.CodeInvalidInput, "git_common_dir"},
		{"path location with common dir", projectRecord("p", at),
			port.ProjectLocationRecord{ID: "l", Kind: port.ProjectKindPath, Path: "/work/x", GitCommonDir: "/work/x/.git", CreatedAt: at}, domain.CodeInvalidInput, "git_common_dir"},
		{"empty location id", projectRecord("p", at),
			port.ProjectLocationRecord{Kind: port.ProjectKindPath, Path: "/work/x", CreatedAt: at}, domain.CodeInvalidInput, "id"},
		{"zero location created_at", projectRecord("p", at),
			port.ProjectLocationRecord{ID: "l", Kind: port.ProjectKindPath, Path: "/work/x"}, domain.CodeInvalidInput, "created_at"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
				_, _, err := tx.InsertProject(ctx, tc.project, tc.first)
				return err
			})
			wantCode(t, err, tc.wantCode, tc.wantField)
		})
	}
	t.Run("duplicate project id", func(t *testing.T) {
		seedProject(t, store, "project-dup", "/work/dup")
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			_, _, err := tx.InsertProject(ctx, projectRecord("project-dup", at),
				pathLocation("project-dup", "loc-dup", "/work/other", at))
			return err
		})
		wantCode(t, err, domain.CodeInvalidInput, "id")
	})
}

func TestProjectByIDNotFound(t *testing.T) {
	store, _ := newStore(t)
	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.ProjectByID(ctx, "missing")
		return err
	})
	wantCode(t, err, domain.CodeNotFound, "project_id")
}

func TestProjectLocationsEmptyForUnknownProject(t *testing.T) {
	store, _ := newStore(t)
	var got []port.ProjectLocationRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.ProjectLocations(ctx, "missing")
		return err
	})
	if got == nil || len(got) != 0 {
		t.Errorf("ProjectLocations(missing) = %#v, want empty non-nil slice", got)
	}
}

// A common directory may have several rows only within the same project; a
// different project claiming the same common directory is refused.
func TestCommonDirSharedOnlyWithinProject(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, _, err := tx.InsertProject(ctx, projectRecord("p1", at),
			gitLocation("p1", "l1", "/work/repo", "/work/repo/.git", "github.com/org/repo", at))
		return err
	})
	// Another project claiming the same common directory is refused.
	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, _, err := tx.InsertProject(ctx, projectRecord("p2", at),
			gitLocation("p2", "l2", "/work/repo-clone", "/work/repo/.git", "github.com/org/repo", at))
		return err
	})
	wantCode(t, err, domain.CodeInvalidInput, "git_common_dir")
	// The same project may add a second row for the same common directory.
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.AddProjectLocation(ctx, gitLocation("p1", "l3", "/work/repo-wt", "/work/repo/.git", "github.com/org/repo", at.Add(time.Second)))
		return err
	})
	// A different project cannot add a location of that common directory.
	seedProject(t, store, "p2", "/work/other")
	err = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.AddProjectLocation(ctx, gitLocation("p2", "l4", "/work/repo-copy", "/work/repo/.git", "", at.Add(time.Second)))
		return err
	})
	wantCode(t, err, domain.CodeInvalidInput, "git_common_dir")
}

func TestPathUniqueOnlyAmongPathLocations(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, _, err := tx.InsertProject(ctx, projectRecord("p1", at), pathLocation("p1", "l1", "/work/folder", at))
		return err
	})
	// A second path location for the same path is refused, within the same
	// project too.
	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.AddProjectLocation(ctx, pathLocation("p1", "l2", "/work/folder", at))
		return err
	})
	wantCode(t, err, domain.CodeInvalidInput, "path")
	err = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, _, err := tx.InsertProject(ctx, projectRecord("p2", at), pathLocation("p2", "l3", "/work/folder", at))
		return err
	})
	wantCode(t, err, domain.CodeInvalidInput, "path")

	// A Git location with the same path is allowed: uniqueness of path only
	// applies among locations of kind path.
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.AddProjectLocation(ctx, gitLocation("p1", "l4", "/work/folder", "/work/folder/.git", "", at))
		return err
	})
}

// ProjectLocationByPath returns the most recent row of the path whatever its
// kind, and breaks equal created_at by insertion order.
func TestProjectLocationByPathMostRecentWhateverKind(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, _, err := tx.InsertProject(ctx, projectRecord("p1", at), pathLocation("p1", "l1", "/work/folder", at))
		return err
	})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.AddProjectLocation(ctx, gitLocation("p1", "l2", "/work/folder", "/work/folder/.git", "github.com/o/r", at.Add(time.Second)))
		return err
	})
	// Same created_at as the latest row: the later insertion wins.
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.AddProjectLocation(ctx, gitLocation("p1", "l3", "/work/folder", "/work/folder/.git", "github.com/o/r2", at.Add(time.Second)))
		return err
	})

	var got port.ProjectLocationRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.ProjectLocationByPath(ctx, "/work/folder")
		return err
	})
	if got.ID != "l3" {
		t.Errorf("ProjectLocationByPath = %q, want the most recent insertion l3", got.ID)
	}
	if got.Kind != port.ProjectKindGit {
		t.Errorf("kind = %q, want git (most recent whatever its kind)", got.Kind)
	}

	// An older path row is returned when it is the only row.
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.AddProjectLocation(ctx, pathLocation("p1", "l4", "/work/other", at))
		return err
	})
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.ProjectLocationByPath(ctx, "/work/other")
		return err
	})
	if got.ID != "l4" || got.Kind != port.ProjectKindPath {
		t.Errorf("ProjectLocationByPath(other) = %+v, want path row l4", got)
	}

	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.ProjectLocationByPath(ctx, "/work/missing")
		return err
	})
	wantCode(t, err, domain.CodeNotFound, "path")
}

// ProjectLocationByCommonDir returns the most recent row of the common
// directory, with a deterministic tie-break on insertion order.
func TestProjectLocationByCommonDirMostRecent(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, _, err := tx.InsertProject(ctx, projectRecord("p1", at),
			gitLocation("p1", "l1", "/work/repo", "/work/repo/.git", "github.com/o/r1", at))
		return err
	})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.AddProjectLocation(ctx, gitLocation("p1", "l2", "/work/repo-wt", "/work/repo/.git", "github.com/o/r2", at.Add(time.Second)))
		return err
	})
	// Equal created_at to l2: insertion order breaks the tie.
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.AddProjectLocation(ctx, gitLocation("p1", "l3", "/work/repo-wt2", "/work/repo/.git", "github.com/o/r3", at.Add(time.Second)))
		return err
	})
	var got port.ProjectLocationRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.ProjectLocationByCommonDir(ctx, "/work/repo/.git")
		return err
	})
	if got.ID != "l3" || got.RemoteHint != "github.com/o/r3" {
		t.Errorf("ProjectLocationByCommonDir = %+v, want l3", got)
	}
	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.ProjectLocationByCommonDir(ctx, "/missing/.git")
		return err
	})
	wantCode(t, err, domain.CodeNotFound, "git_common_dir")
}

func TestProjectLocationsOrderedOldestFirst(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, _, err := tx.InsertProject(ctx, projectRecord("p1", at), pathLocation("p1", "l1", "/work/a", at))
		return err
	})
	// Inserted earlier in time but later in sequence.
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.AddProjectLocation(ctx, pathLocation("p1", "l0", "/work/old", at.Add(-time.Second)))
		return err
	})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.AddProjectLocation(ctx, pathLocation("p1", "l2", "/work/b", at.Add(time.Second)))
		return err
	})
	var got []port.ProjectLocationRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.ProjectLocations(ctx, "p1")
		return err
	})
	want := []domain.ID{"l0", "l1", "l2"}
	if len(got) != len(want) {
		t.Fatalf("ProjectLocations len = %d, want %d", len(got), len(want))
	}
	for i := range want {
		if got[i].ID != want[i] {
			t.Errorf("ProjectLocations[%d] = %q, want %q", i, got[i].ID, want[i])
		}
	}
}

func TestProjectLocationsByRemoteHintOldestFirst(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, _, err := tx.InsertProject(ctx, projectRecord("p1", at),
			gitLocation("p1", "l1", "/work/a", "/work/a/.git", "github.com/o/r", at))
		return err
	})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, _, err := tx.InsertProject(ctx, projectRecord("p2", at),
			gitLocation("p2", "l2", "/work/b", "/work/b/.git", "github.com/o/r", at))
		return err
	})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.AddProjectLocation(ctx, gitLocation("p1", "l0", "/work/old", "/work/old/.git", "github.com/o/r", at.Add(-time.Hour)))
		return err
	})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, _, err := tx.InsertProject(ctx, projectRecord("p3", at),
			gitLocation("p3", "l3", "/work/c", "/work/c/.git", "github.com/other/repo", at))
		return err
	})
	var got []port.ProjectLocationRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.ProjectLocationsByRemoteHint(ctx, "github.com/o/r")
		return err
	})
	want := []domain.ID{"l0", "l1", "l2"}
	if len(got) != len(want) {
		t.Fatalf("ByRemoteHint len = %d, want %d: %+v", len(got), len(want), got)
	}
	for i := range want {
		if got[i].ID != want[i] {
			t.Errorf("ByRemoteHint[%d] = %q, want %q", i, got[i].ID, want[i])
		}
	}

	var none []port.ProjectLocationRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		none, err = tx.ProjectLocationsByRemoteHint(ctx, "github.com/no/thing")
		return err
	})
	if none == nil || len(none) != 0 {
		t.Errorf("ByRemoteHint(unknown) = %#v, want empty non-nil slice", none)
	}
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		none, err = tx.ProjectLocationsByRemoteHint(ctx, "  ")
		return err
	})
	if none == nil || len(none) != 0 {
		t.Errorf("ByRemoteHint(blank) = %#v, want empty non-nil slice", none)
	}
}

func TestAddProjectLocation(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedProject(t, store, "p1", "/work/one")
	var added port.ProjectLocationRecord
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		added, err = tx.AddProjectLocation(ctx, pathLocation("p1", "l2", "/work/two", at.Add(time.Minute)))
		return err
	})
	if added.ProjectID != "p1" || added.Version != 1 {
		t.Errorf("added = %+v", added)
	}

	t.Run("missing project", func(t *testing.T) {
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			_, err := tx.AddProjectLocation(ctx, pathLocation("missing", "l3", "/work/three", at))
			return err
		})
		wantCode(t, err, domain.CodeNotFound, "project_id")
	})
	t.Run("invalid location", func(t *testing.T) {
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			_, err := tx.AddProjectLocation(ctx, port.ProjectLocationRecord{
				ID: "l3", ProjectID: "p1", Kind: port.ProjectKindPath, Path: "rel", CreatedAt: at,
			})
			return err
		})
		wantCode(t, err, domain.CodeInvalidInput, "path")
	})
	t.Run("empty location id", func(t *testing.T) {
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			_, err := tx.AddProjectLocation(ctx, port.ProjectLocationRecord{
				ProjectID: "p1", Kind: port.ProjectKindPath, Path: "/work/x", CreatedAt: at,
			})
			return err
		})
		wantCode(t, err, domain.CodeInvalidInput, "id")
	})
	t.Run("zero created_at", func(t *testing.T) {
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			_, err := tx.AddProjectLocation(ctx, port.ProjectLocationRecord{
				ID: "l3", ProjectID: "p1", Kind: port.ProjectKindPath, Path: "/work/x",
			})
			return err
		})
		wantCode(t, err, domain.CodeInvalidInput, "created_at")
	})
}

func TestPutConfirmationAndReadBack(t *testing.T) {
	store, _ := newStore(t)
	at := time.Date(2026, 5, 6, 7, 8, 9, 111222333, time.UTC)
	seedProject(t, store, "p1", "/work/repo")
	record := port.ConfirmationRecord{
		ID:         "conf-1",
		Version:    1,
		ProjectID:  "p1",
		LocationID: "p1-loc",
		Action:     port.ActionConfirmProjectLink,
		PersonID:   "person-1",
		DeviceID:   "device-1",
		CapturedAt: at,
		CreatedAt:  at,
	}
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.PutConfirmation(ctx, record)
	})
	var got []port.ConfirmationRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.ConfirmationsOfProjectLink(ctx, "p1")
		return err
	})
	if len(got) != 1 {
		t.Fatalf("ConfirmationsOfProjectLink len = %d, want 1", len(got))
	}
	c := got[0]
	if c.ID != record.ID || c.Version != 1 || c.ProjectID != record.ProjectID || c.LocationID != record.LocationID {
		t.Errorf("confirmation ids = %+v", c)
	}
	if c.Action != record.Action || c.PersonID != record.PersonID || c.DeviceID != record.DeviceID {
		t.Errorf("confirmation fields = %+v", c)
	}
	if c.MemoryID != "" || c.MemoryVersion != 0 || c.CaseID != "" {
		t.Errorf("optional confirmation fields = %+v", c)
	}
	assertTime(t, "captured_at", c.CapturedAt, at)
	assertTime(t, "created_at", c.CreatedAt, at)
}

func TestPutConfirmationWithMemoryAndOrdering(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedVersionOnlyMemory(t, store, "memory-1", at)
	seedProject(t, store, "p1", "/work/repo")
	later := at.Add(time.Minute)
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.PutConfirmation(ctx, port.ConfirmationRecord{
			ID: "conf-mem", Version: 1, MemoryID: "memory-1", MemoryVersion: 1,
			CaseID: "case-1", Action: port.ActionApproveDecision,
			PersonID: "person-1", DeviceID: "device-1", CapturedAt: at, CreatedAt: at,
		})
	})
	for i, id := range []domain.ID{"conf-link-2", "conf-link-1"} {
		when := later
		if i == 1 {
			when = at
		}
		inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
			return tx.PutConfirmation(ctx, port.ConfirmationRecord{
				ID: id, Version: 1, ProjectID: "p1", LocationID: "p1-loc",
				Action: port.ActionConfirmProjectLink, PersonID: "person-1", DeviceID: "device-1",
				CapturedAt: when, CreatedAt: when,
			})
		})
	}
	var got []port.ConfirmationRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.ConfirmationsOfProjectLink(ctx, "p1")
		return err
	})
	if len(got) != 2 {
		t.Fatalf("ConfirmationsOfProjectLink len = %d, want 2", len(got))
	}
	if got[0].ID != "conf-link-1" || got[1].ID != "conf-link-2" {
		t.Errorf("confirmation order = %q,%q, want captured_at ascending", got[0].ID, got[1].ID)
	}
	var none []port.ConfirmationRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		none, err = tx.ConfirmationsOfProjectLink(ctx, "p-other")
		return err
	})
	if none == nil || len(none) != 0 {
		t.Errorf("ConfirmationsOfProjectLink(other) = %#v, want empty non-nil slice", none)
	}
}

func TestPutConfirmationBoundaries(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedProject(t, store, "p1", "/work/repo")
	valid := port.ConfirmationRecord{
		ID: "conf-1", Version: 1, ProjectID: "p1", LocationID: "p1-loc",
		Action: port.ActionConfirmProjectLink, PersonID: "person-1", DeviceID: "device-1",
		CapturedAt: at, CreatedAt: at,
	}
	cases := []struct {
		name      string
		mutate    func(*port.ConfirmationRecord)
		wantCode  domain.Code
		wantField string
	}{
		{"empty id", func(r *port.ConfirmationRecord) { r.ID = "" }, domain.CodeInvalidInput, "id"},
		{"zero captured_at", func(r *port.ConfirmationRecord) { r.CapturedAt = time.Time{} }, domain.CodeInvalidInput, "captured_at"},
		{"unknown action", func(r *port.ConfirmationRecord) { r.Action = "select" }, domain.CodeInvalidInput, "action"},
		{"missing person", func(r *port.ConfirmationRecord) { r.PersonID = "" }, domain.CodeInvalidInput, "person_id"},
		{"missing device", func(r *port.ConfirmationRecord) { r.DeviceID = "" }, domain.CodeInvalidInput, "device_id"},
		{"link without project", func(r *port.ConfirmationRecord) { r.ProjectID = "" }, domain.CodeInvalidInput, "project_id"},
		{"link without location", func(r *port.ConfirmationRecord) { r.LocationID = "" }, domain.CodeInvalidInput, "location_id"},
		{"memory id without version", func(r *port.ConfirmationRecord) {
			r.Action = port.ActionApproveMemory
			r.ProjectID, r.LocationID = "", ""
			r.MemoryID = "memory-1"
		}, domain.CodeInvalidInput, "memory_version"},
		{"memory version without id", func(r *port.ConfirmationRecord) {
			r.Action = port.ActionApproveMemory
			r.ProjectID, r.LocationID = "", ""
			r.MemoryVersion = 1
		}, domain.CodeInvalidInput, "memory_id"},
		{"unknown project", func(r *port.ConfirmationRecord) { r.ProjectID = "missing" }, domain.CodeNotFound, ""},
		{"unknown location", func(r *port.ConfirmationRecord) { r.LocationID = "missing" }, domain.CodeNotFound, ""},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			record := valid
			tc.mutate(&record)
			err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
				return tx.PutConfirmation(ctx, record)
			})
			wantCode(t, err, tc.wantCode, tc.wantField)
		})
	}
	t.Run("duplicate id", func(t *testing.T) {
		inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
			return tx.PutConfirmation(ctx, valid)
		})
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			return tx.PutConfirmation(ctx, valid)
		})
		wantCode(t, err, domain.CodeInvalidInput, "id")
	})
	t.Run("memory version must exist", func(t *testing.T) {
		seedVersionOnlyMemory(t, store, "memory-1", at)
		record := valid
		record.ID = "conf-mem-bad"
		record.Action = port.ActionApproveMemory
		record.ProjectID, record.LocationID = "", ""
		record.MemoryID = "memory-1"
		record.MemoryVersion = 2
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			return tx.PutConfirmation(ctx, record)
		})
		wantCode(t, err, domain.CodeNotFound, "")
	})
}

func globalEntity(t *testing.T, name, kind string, createdAt time.Time) domain.Entity {
	t.Helper()
	entity, err := domain.NewEntity(name, kind, domain.ScopeGlobal, "", createdAt)
	if err != nil {
		t.Fatalf("NewEntity(%q): %v", name, err)
	}
	return entity
}

func projectEntity(t *testing.T, name, kind string, projectID domain.ID, createdAt time.Time) domain.Entity {
	t.Helper()
	entity, err := domain.NewEntity(name, kind, domain.ScopeProject, projectID, createdAt)
	if err != nil {
		t.Fatalf("NewEntity(%q): %v", name, err)
	}
	return entity
}

func TestEntityRepository(t *testing.T) {
	store, _ := newStore(t)
	at := time.Date(2026, 4, 5, 6, 7, 8, 123456789, time.UTC)
	seedProject(t, store, "p1", "/work/repo")

	entity := projectEntity(t, "Motor SQL", "component", "p1", at).WithID("entity-1")
	var stored domain.Entity
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		stored, err = tx.InsertEntity(ctx, entity)
		return err
	})
	if stored.ID() != "entity-1" || stored.Name() != "Motor SQL" || stored.NormalizedName() != "motor sql" ||
		stored.Kind() != "component" || stored.Scope() != domain.ScopeProject {
		t.Errorf("InsertEntity returned %+v", stored)
	}
	if stored.ProjectID() != "p1" {
		t.Errorf("stored project id = %q, want p1", stored.ProjectID())
	}
	assertTime(t, "entity created_at", stored.CreatedAt(), at)

	var found domain.Entity
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		found, err = tx.FindEntity(ctx, port.EntityKey{
			ProjectID: "p1", Scope: domain.ScopeProject, Kind: "component", NormalizedName: "motor sql",
		})
		return err
	})
	if found.ID() != "entity-1" || found.Name() != "Motor SQL" || found.Kind() != "component" ||
		found.Scope() != domain.ScopeProject || found.ProjectID() != "p1" {
		t.Errorf("FindEntity = %+v", found)
	}
	assertTime(t, "found entity created_at", found.CreatedAt(), at)

	// A global entity has an empty ProjectID and its own uniqueness key.
	global := globalEntity(t, "Redis", "component", at).WithID("entity-global")
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.InsertEntity(ctx, global)
		return err
	})
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		found, err = tx.FindEntity(ctx, port.EntityKey{
			Scope: domain.ScopeGlobal, Kind: "component", NormalizedName: "redis",
		})
		return err
	})
	if found.ID() != "entity-global" || found.ProjectID() != "" {
		t.Errorf("FindEntity(global) = %+v", found)
	}
	assertTime(t, "global entity created_at", found.CreatedAt(), at)
}

func TestEntityRepositoryBoundaries(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	entity := globalEntity(t, "Motor", "component", at).WithID("entity-1")
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.InsertEntity(ctx, entity)
		return err
	})

	t.Run("find missing", func(t *testing.T) {
		err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			_, err := tx.FindEntity(ctx, port.EntityKey{
				Scope: domain.ScopeGlobal, Kind: "component", NormalizedName: "absent",
			})
			return err
		})
		wantCode(t, err, domain.CodeNotFound, "entity_id")
	})
	t.Run("duplicate uniqueness key", func(t *testing.T) {
		dup := globalEntity(t, "motor", "component", at).WithID("entity-2")
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			_, err := tx.InsertEntity(ctx, dup)
			return err
		})
		wantCode(t, err, domain.CodeInvalidInput, "entity")
	})
	t.Run("zero entity", func(t *testing.T) {
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			_, err := tx.InsertEntity(ctx, domain.Entity{})
			return err
		})
		wantCode(t, err, domain.CodeInvalidInput, "name")
	})
	t.Run("empty id", func(t *testing.T) {
		noID := globalEntity(t, "Other", "component", at)
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			_, err := tx.InsertEntity(ctx, noID)
			return err
		})
		wantCode(t, err, domain.CodeInvalidInput, "id")
	})
	t.Run("project-scoped entity needs an existing project", func(t *testing.T) {
		scoped := projectEntity(t, "Other", "component", "missing-project", at).WithID("entity-noproject")
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			_, err := tx.InsertEntity(ctx, scoped)
			return err
		})
		wantCode(t, err, domain.CodeNotFound, "")
	})
	t.Run("project-scoped entity stores its project", func(t *testing.T) {
		seedProject(t, store, "p1", "/work/repo")
		scoped := projectEntity(t, "Other", "component", "p1", at).WithID("entity-scoped")
		inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
			_, err := tx.InsertEntity(ctx, scoped)
			return err
		})
		var found domain.Entity
		inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
			var err error
			found, err = tx.FindEntity(ctx, port.EntityKey{
				ProjectID: "p1", Scope: domain.ScopeProject, Kind: "component", NormalizedName: "other",
			})
			return err
		})
		if found.ProjectID() != "p1" || found.ID() != "entity-scoped" {
			t.Errorf("FindEntity(p1) = %+v", found)
		}
		assertTime(t, "scoped entity created_at", found.CreatedAt(), at)
	})
}

// D12: the entities of a memory are the complete set of EACH version: an
// update that removes an entity drops it from the new version only, while the
// older version keeps it.
func TestEntitiesOfVersionIsCompleteSetPerVersion(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedVersionOnlyMemory(t, store, "memory-1", at)
	first := globalEntity(t, "Beta", "component", at).WithID("entity-b")
	second := globalEntity(t, "Alpha", "component", at).WithID("entity-a")
	third := globalEntity(t, "Gamma", "concept", at).WithID("entity-g")
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		for _, e := range []domain.Entity{first, second, third} {
			if _, err := tx.InsertEntity(ctx, e); err != nil {
				return err
			}
		}
		return nil
	})
	version2 := mustVersion(t, validVersionInput("memory-1", "memory-1-v2", 2, actorAgent(), at))
	version3 := mustVersion(t, validVersionInput("memory-1", "memory-1-v3", 3, actorAgent(), at))
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.InsertVersion(ctx, version2); err != nil {
			return err
		}
		return tx.InsertVersion(ctx, version3)
	})

	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		// Version 1 has Alpha and Beta; version 2 keeps only Alpha (Beta was
		// removed by the update) and adds Gamma; version 3 has no entities.
		if err := tx.LinkEntity(ctx, port.MemoryEntityLink{MemoryID: "memory-1", VersionNumber: 1, EntityID: "entity-b"}); err != nil {
			return err
		}
		if err := tx.LinkEntity(ctx, port.MemoryEntityLink{MemoryID: "memory-1", VersionNumber: 1, EntityID: "entity-a"}); err != nil {
			return err
		}
		if err := tx.LinkEntity(ctx, port.MemoryEntityLink{MemoryID: "memory-1", VersionNumber: 2, EntityID: "entity-a"}); err != nil {
			return err
		}
		return tx.LinkEntity(ctx, port.MemoryEntityLink{MemoryID: "memory-1", VersionNumber: 2, EntityID: "entity-g"})
	})

	sets := map[int][]domain.ID{1: {"entity-a", "entity-b"}, 2: {"entity-a", "entity-g"}, 3: {}}
	for number, want := range sets {
		var got []domain.Entity
		inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
			var err error
			got, err = tx.EntitiesOfVersion(ctx, "memory-1", number)
			return err
		})
		if len(got) != len(want) {
			t.Errorf("EntitiesOfVersion(%d) = %+v, want %d entities", number, got, len(want))
			continue
		}
		for i, id := range want {
			if got[i].ID() != id {
				t.Errorf("EntitiesOfVersion(%d)[%d] = %q, want %q (ordered by normalized name)", number, i, got[i].ID(), id)
			}
		}
	}
	var v2 []domain.Entity
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		v2, err = tx.EntitiesOfVersion(ctx, "memory-1", 2)
		return err
	})
	if len(v2) == 2 && (v2[1].Name() != "Gamma" || v2[1].Kind() != "concept" ||
		v2[1].Scope() != domain.ScopeGlobal || v2[1].ProjectID() != "") {
		t.Errorf("entities of version 2 = %+v", v2)
	}
	assertTime(t, "entity created_at from store", v2[0].CreatedAt(), at)

	// An entity linked to a version stays tied to that version's version row,
	// so a memory_entities row cannot outlive its version (FK + immutability).
	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		raw := tx.(*msTx)
		sqlTx, err := raw.begin()
		if err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, "DELETE FROM memory_entities")
		return err
	})
	if err == nil || !strings.Contains(err.Error(), "immutable: memory_entities") {
		t.Errorf("delete on memory_entities = %v, want immutability refusal", err)
	}
	err = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		raw := tx.(*msTx)
		sqlTx, err := raw.begin()
		if err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, "UPDATE memory_entities SET entity_id = 'entity-b'")
		return err
	})
	if err == nil || !strings.Contains(err.Error(), "immutable: memory_entities") {
		t.Errorf("update on memory_entities = %v, want immutability refusal", err)
	}
}

func TestLinkEntityBoundaries(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedVersionOnlyMemory(t, store, "memory-1", at)
	entity := globalEntity(t, "Motor", "component", at).WithID("entity-1")
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.InsertEntity(ctx, entity)
		return err
	})
	cases := []struct {
		name      string
		link      port.MemoryEntityLink
		wantCode  domain.Code
		wantField string
	}{
		{"empty memory", port.MemoryEntityLink{VersionNumber: 1, EntityID: "entity-1"}, domain.CodeInvalidInput, "memory_id"},
		{"empty entity", port.MemoryEntityLink{MemoryID: "memory-1", VersionNumber: 1}, domain.CodeInvalidInput, "entity_id"},
		{"zero version number", port.MemoryEntityLink{MemoryID: "memory-1", EntityID: "entity-1"}, domain.CodeInvalidInput, "version_number"},
		{"missing memory", port.MemoryEntityLink{MemoryID: "missing", VersionNumber: 1, EntityID: "entity-1"}, domain.CodeNotFound, ""},
		{"missing entity", port.MemoryEntityLink{MemoryID: "memory-1", VersionNumber: 1, EntityID: "missing"}, domain.CodeNotFound, ""},
		{"missing version", port.MemoryEntityLink{MemoryID: "memory-1", VersionNumber: 2, EntityID: "entity-1"}, domain.CodeNotFound, ""},
		{"duplicate link", port.MemoryEntityLink{MemoryID: "memory-1", VersionNumber: 1, EntityID: "entity-1"}, domain.CodeInvalidInput, "entity_id"},
	}
	first := true
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if first {
				first = false
				// Seed the pair so the duplicate-link case has something to clash with.
				inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
					return tx.LinkEntity(ctx, port.MemoryEntityLink{
						MemoryID: "memory-1", VersionNumber: 1, EntityID: "entity-1",
					})
				})
			}
			err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
				return tx.LinkEntity(ctx, tc.link)
			})
			wantCode(t, err, tc.wantCode, tc.wantField)
		})
	}
}

func TestIdempotencyRepository(t *testing.T) {
	store, _ := newStore(t)
	at := time.Date(2026, 7, 8, 9, 10, 11, 123456789, time.UTC)
	record := port.IdempotencyRecord{
		Key:         "key-1",
		Operation:   "save",
		Fingerprint: "fingerprint-1",
		Result:      []byte(`{"memory_id":"memory-1"}`),
		CreatedAt:   at,
	}
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertIdempotencyKey(ctx, record)
	})
	var got port.IdempotencyRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.FindIdempotencyKey(ctx, record.Key)
		return err
	})
	if got.Key != record.Key || got.Operation != record.Operation || got.Fingerprint != record.Fingerprint {
		t.Errorf("idempotency record = %+v", got)
	}
	if string(got.Result) != string(record.Result) {
		t.Errorf("result = %q, want %q", got.Result, record.Result)
	}
	assertTime(t, "created_at", got.CreatedAt, at)
	if got.CreatedAt.Location() != time.UTC {
		t.Errorf("created_at location = %v, want UTC", got.CreatedAt.Location())
	}

	// An empty result is still a stored result, not a missing row.
	empty := port.IdempotencyRecord{
		Key: "key-empty", Operation: "delete", Fingerprint: "", Result: []byte{}, CreatedAt: at,
	}
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertIdempotencyKey(ctx, empty)
	})
	var gotEmpty port.IdempotencyRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		gotEmpty, err = tx.FindIdempotencyKey(ctx, "key-empty")
		return err
	})
	if gotEmpty.Fingerprint != "" || len(gotEmpty.Result) != 0 {
		t.Errorf("empty idempotency record = %+v", gotEmpty)
	}

	// A returned slice is a copy: mutating it does not change stored data.
	got.Result[0] = 'X'
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.FindIdempotencyKey(ctx, "key-1")
		return err
	})
	if string(got.Result) != `{"memory_id":"memory-1"}` {
		t.Errorf("stored result changed after mutating the returned copy: %q", got.Result)
	}
}

func TestIdempotencyRepositoryBoundaries(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	valid := port.IdempotencyRecord{
		Key: "key-1", Operation: "save", Fingerprint: "f", Result: []byte("{}"), CreatedAt: at,
	}
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertIdempotencyKey(ctx, valid)
	})
	t.Run("find missing", func(t *testing.T) {
		err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			_, err := tx.FindIdempotencyKey(ctx, "missing")
			return err
		})
		wantCode(t, err, domain.CodeNotFound, "idempotency_key")
	})
	t.Run("duplicate key", func(t *testing.T) {
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			return tx.InsertIdempotencyKey(ctx, valid)
		})
		wantCode(t, err, domain.CodeInvalidInput, "key")
	})
	cases := []struct {
		name      string
		record    port.IdempotencyRecord
		wantField string
	}{
		{"empty key", port.IdempotencyRecord{Operation: "op", CreatedAt: at}, "idempotency_key"},
		{"blank key", port.IdempotencyRecord{Key: "  ", Operation: "op", CreatedAt: at}, "idempotency_key"},
		{"empty operation", port.IdempotencyRecord{Key: "k2", CreatedAt: at}, "operation"},
		{"zero created_at", port.IdempotencyRecord{Key: "k3", Operation: "op"}, "created_at"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
				return tx.InsertIdempotencyKey(ctx, tc.record)
			})
			wantCode(t, err, domain.CodeInvalidInput, tc.wantField)
		})
	}
}

// Advisory 1: LinkEntity must return not_found only when the row is missing.
// A cancelled context (or a busy database) is a real failure and must not be
// reported as a missing version or entity.
func TestLinkEntityDoesNotTurnRealErrorsIntoNotFound(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedVersionOnlyMemory(t, store, "memory-1", at)
	entity := globalEntity(t, "Motor", "component", at).WithID("entity-1")
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.InsertEntity(ctx, entity)
		return err
	})

	ctx, cancel := context.WithCancel(context.Background())
	err := store.WithinTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		cancel()
		return tx.LinkEntity(ctx, port.MemoryEntityLink{
			MemoryID: "memory-1", VersionNumber: 1, EntityID: "entity-1",
		})
	})
	if err == nil {
		t.Fatal("LinkEntity with a cancelled context succeeded")
	}
	if domain.IsCode(err, domain.CodeNotFound) {
		t.Fatalf("LinkEntity reported a cancelled context as not_found: %v", err)
	}
	if !errors.Is(err, context.Canceled) {
		t.Errorf("LinkEntity error = %v, want the underlying cancellation", err)
	}
	// The link was not written, and the missing-row cases still report
	// not_found with the port contract.
	var count int
	if err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		entities, err := tx.EntitiesOfVersion(ctx, "memory-1", 1)
		count = len(entities)
		return err
	}); err != nil {
		t.Fatalf("EntitiesOfVersion = %v", err)
	}
	if count != 0 {
		t.Errorf("a cancelled LinkEntity wrote %d links", count)
	}
	for _, link := range []port.MemoryEntityLink{
		{MemoryID: "missing", VersionNumber: 1, EntityID: "entity-1"},
		{MemoryID: "memory-1", VersionNumber: 1, EntityID: "missing"},
		{MemoryID: "memory-1", VersionNumber: 2, EntityID: "entity-1"},
	} {
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			return tx.LinkEntity(ctx, link)
		})
		wantCode(t, err, domain.CodeNotFound, "")
	}
}
