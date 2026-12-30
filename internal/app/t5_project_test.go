package app

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"sync"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// D12: save receives either project_id or path. With a path it resolves the
// project as status does: a linked folder is used, a new one creates the
// project and its first location in the same transaction.
func TestT5SaveWithProjectIDOrPath(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")

	// project_id only: unknown project is not_found.
	_, err := h.agentSave(t, SaveRequest{
		IdempotencyKey: "pid-unknown", Content: "El motor es SQLite.", Source: "agent",
		Scope: domain.ScopeProject, ProjectID: "no-such-project",
		MemoryType: domain.MemoryTypeSemantic, RetrievalCue: "cue", Relevance: "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})
	requireCode(t, err, domain.CodeNotFound, "project_id")
	assertStoreEmpty(t, h.dbPath)

	// Neither project_id nor path is invalid_input.
	_, err = h.agentSave(t, SaveRequest{
		IdempotencyKey: "pid-none", Content: "El motor es SQLite.", Source: "agent",
		Scope: domain.ScopeProject, MemoryType: domain.MemoryTypeSemantic,
		RetrievalCue: "cue", Relevance: "rel", EpistemicStatus: domain.EpistemicObservation,
	})
	requireCode(t, err, domain.CodeInvalidInput, "project_id")
	assertStoreEmpty(t, h.dbPath)

	// Path only: the project and its first location are created in the same
	// transaction as the memory.
	first, err := h.agentSave(t, completeSave("pid-path", "El motor es SQLite.", folder))
	if err != nil {
		t.Fatalf("Save path = %v", err)
	}
	if !first.ProjectCreated || first.ProjectID == "" {
		t.Fatalf("first save = %+v, want a created project", first)
	}
	wantCounts := map[string]int{
		"projects": 1, "project_locations": 1, "memories": 1, "memory_versions": 1,
		"entities": 0, "memory_entities": 0, "user_confirmations": 0, "idempotency_keys": 1,
	}
	assertTables(t, h.dbPath, wantCounts)

	// project_id only, known: the memory uses that project.
	second, err := h.agentSave(t, SaveRequest{
		IdempotencyKey: "pid-known", Content: "Otra memoria del mismo proyecto.", Source: "agent",
		Scope: domain.ScopeProject, ProjectID: first.ProjectID,
		MemoryType: domain.MemoryTypeSemantic, RetrievalCue: "cue", Relevance: "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})
	if err != nil {
		t.Fatalf("Save project_id = %v", err)
	}
	if second.ProjectID != first.ProjectID {
		t.Errorf("project = %q, want %q", second.ProjectID, first.ProjectID)
	}
	if second.ProjectCreated {
		t.Error("ProjectCreated = true for an existing project")
	}
	got := h.get(t, second.MemoryID)
	if got.WorktreePath != "" {
		t.Errorf("WorktreePath = %q, want empty: no folder was given", got.WorktreePath)
	}
	if len(got.Locations) != 1 || got.Locations[0].ProjectID != first.ProjectID {
		t.Errorf("Locations = %+v, want the project's own location", got.Locations)
	}

	// Both given and in agreement: the project they name is used.
	third, err := h.agentSave(t, SaveRequest{
		IdempotencyKey: "pid-both-agree", Content: "Memoria con proyecto y ruta.", Source: "agent",
		Scope: domain.ScopeProject, ProjectID: first.ProjectID, Path: folder,
		MemoryType: domain.MemoryTypeSemantic, RetrievalCue: "cue", Relevance: "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})
	if err != nil {
		t.Fatalf("Save both = %v", err)
	}
	if third.ProjectID != first.ProjectID || third.ProjectCreated {
		t.Errorf("Save both = %+v, want the existing project", third)
	}

	// Both given and in disagreement: invalid_input, nothing written.
	other := h.folder(t, "other")
	before := tableCounts(t, h.dbPath)
	otherProject, err := h.trustedSave(t, completeSave("pid-other-project", "Proyecto distinto.", other))
	if err != nil {
		t.Fatalf("Save other = %v", err)
	}
	before = tableCounts(t, h.dbPath)
	_, err = h.agentSave(t, SaveRequest{
		IdempotencyKey: "pid-disagree", Content: "No debe guardarse.", Source: "agent",
		Scope: domain.ScopeProject, ProjectID: otherProject.ProjectID, Path: folder,
		MemoryType: domain.MemoryTypeSemantic, RetrievalCue: "cue", Relevance: "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})
	requireCode(t, err, domain.CodeInvalidInput, "path")
	if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, before) {
		t.Errorf("a disagreeing save wrote: %v -> %v", before, after)
	}

	// A stated project with a folder nobody linked is also a disagreement.
	newFolder := h.folder(t, "unlinked")
	before = tableCounts(t, h.dbPath)
	_, err = h.agentSave(t, SaveRequest{
		IdempotencyKey: "pid-unlinked-path", Content: "No debe guardarse.", Source: "agent",
		Scope: domain.ScopeProject, ProjectID: first.ProjectID, Path: newFolder,
		MemoryType: domain.MemoryTypeSemantic, RetrievalCue: "cue", Relevance: "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})
	requireCode(t, err, domain.CodeInvalidInput, "path")
	if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, before) {
		t.Errorf("a disagreeing save wrote: %v -> %v", before, after)
	}
}

// D12: a possible match writes nothing and returns a typed error whose data
// carries the candidates and the match token, so a person decides.
func TestT5SaveOnPossibleMatchWritesNothingAndReturnsCandidates(t *testing.T) {
	h := newT5(t)
	originURL := "https://github.com/org/shared.git"
	repo := h.repo(t, "repo", originURL)
	clone := filepath.Join(h.base, "clone")
	runGit(t, h.base, "clone", "-q", repo, clone)
	runGit(t, clone, "remote", "set-url", "origin", originURL)

	project, err := h.agentSave(t, completeSave("pm-1", "El motor es SQLite.", repo))
	if err != nil {
		t.Fatalf("Save repo = %v", err)
	}
	before := tableCounts(t, h.dbPath)

	_, err = h.agentSave(t, completeSave("pm-clone", "Memoria del clon.", clone))
	requireCode(t, err, domain.CodeInvalidInput, "path")
	var de *domain.Error
	if !errors.As(err, &de) {
		t.Fatalf("err = %v, want *domain.Error", err)
	}
	if de.Data["state"] != ProjectStatePossibleMatch {
		t.Errorf("data[state] = %v, want possible_match", de.Data["state"])
	}
	token, _ := de.Data["match_token"].(string)
	if token == "" {
		t.Error("data[match_token] is empty; a person needs it to confirm the link")
	}
	candidates, ok := de.Data["candidates"].([]Candidate)
	if !ok || len(candidates) != 1 {
		t.Fatalf("data[candidates] = %#v, want one candidate", de.Data["candidates"])
	}
	if candidates[0].ProjectID != project.ProjectID {
		t.Errorf("candidate project = %v, want %q", candidates[0].ProjectID, project.ProjectID)
	}
	if _, leaked := de.Data["secret"]; leaked {
		t.Error("error data carries a secret field")
	}
	if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, before) {
		t.Errorf("a possible_match save wrote: %v -> %v", before, after)
	}

	// The token works with status confirmation, which adds the location and
	// then the save resolves without asking.
	seen, err := h.agentStatus(t, StatusRequest{Path: clone})
	if err != nil {
		t.Fatalf("Status(clone) = %v", err)
	}
	if seen.Project.State != ProjectStatePossibleMatch {
		t.Fatalf("Status(clone) = %+v, want possible_match", seen.Project)
	}
	if seen.Project.MatchToken != token {
		t.Error("the token of the possible_match save differs from the one status builds for the same state")
	}
	if _, err := h.trusted.Status(context.Background(), StatusRequest{
		Actor:              personActor(),
		Path:               clone,
		ConfirmProjectLink: &ConfirmProjectLinkRequest{Path: clone, MatchToken: token},
		IdempotencyKey:     "confirm-clone-pm",
	}); err != nil {
		t.Fatalf("confirm = %v", err)
	}
	res, err := h.agentSave(t, completeSave("pm-clone", "Memoria del clon.", clone))
	if err != nil {
		t.Fatalf("Save after confirm = %v", err)
	}
	if res.ProjectID != project.ProjectID {
		t.Errorf("ProjectID = %q, want %q", res.ProjectID, project.ProjectID)
	}
}

// D12: when the common directory is already linked, its stored remote hint is
// empty and there is one now, save appends a location row with the new hint
// in the same transaction, without asking.
func TestT5SaveAppendsLocationWhenEmptyRemoteHintGainsOne(t *testing.T) {
	h := newT5(t)
	repo := h.repo(t, "repo", "")
	first, err := h.agentSave(t, completeSave("hint-1", "El motor es SQLite.", repo))
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if first.ProjectCreated != true {
		t.Fatalf("first save = %+v, want created project", first)
	}
	assertTables(t, h.dbPath, map[string]int{
		"projects": 1, "project_locations": 1, "memories": 1, "memory_versions": 1,
		"entities": 0, "memory_entities": 0, "user_confirmations": 0, "idempotency_keys": 1,
	})

	// A remote appears on the already linked repository.
	runGit(t, repo, "remote", "add", "origin", "https://github.com/org/repo.git")
	second, err := h.agentSave(t, completeSave("hint-2", "Otra memoria del mismo repo.", repo))
	if err != nil {
		t.Fatalf("Save after remote = %v", err)
	}
	if second.ProjectID != first.ProjectID {
		t.Errorf("ProjectID = %q, want %q: the folder is already linked", second.ProjectID, first.ProjectID)
	}
	if second.ProjectCreated {
		t.Error("ProjectCreated = true: the project already existed")
	}
	assertTables(t, h.dbPath, map[string]int{
		"projects": 1, "project_locations": 2, "memories": 2, "memory_versions": 2,
		"entities": 0, "memory_entities": 0, "user_confirmations": 0, "idempotency_keys": 2,
	})
	var locations []port.ProjectLocationRecord
	if err := h.store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		locations, err = tx.ProjectLocations(ctx, first.ProjectID)
		return err
	}); err != nil {
		t.Fatalf("ProjectLocations = %v", err)
	}
	if len(locations) != 2 {
		t.Fatalf("locations = %d, want 2", len(locations))
	}
	if locations[0].RemoteHint != "" {
		t.Errorf("old row remote hint = %q, want empty: locations are never rewritten", locations[0].RemoteHint)
	}
	if locations[1].RemoteHint != "github.com/org/repo" || locations[1].GitCommonDir != locations[0].GitCommonDir {
		t.Errorf("new row = %+v, want the same common dir with the new hint", locations[1])
	}

	// A later save with nothing new adds no row, and no confirmation was
	// needed to append the hint.
	third, err := h.agentSave(t, completeSave("hint-3", "Tercera memoria.", repo))
	if err != nil {
		t.Fatalf("Save third = %v", err)
	}
	if third.ProjectID != first.ProjectID {
		t.Errorf("ProjectID = %q, want %q", third.ProjectID, first.ProjectID)
	}
	assertTables(t, h.dbPath, map[string]int{
		"projects": 1, "project_locations": 2, "memories": 3, "memory_versions": 3,
		"entities": 0, "memory_entities": 0, "user_confirmations": 0, "idempotency_keys": 3,
	})

	// When both sides now have a remote that differs, it is a possible match
	// and nothing is written silently.
	runGit(t, repo, "remote", "set-url", "origin", "https://github.com/org/other.git")
	before := tableCounts(t, h.dbPath)
	_, err = h.agentSave(t, completeSave("hint-4", "Cuarta memoria.", repo))
	requireCode(t, err, domain.CodeInvalidInput, "path")
	if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, before) {
		t.Errorf("a changed-remote save wrote: %v -> %v", before, after)
	}
}

// T25 and D12: two worktrees share a project and each memory records the
// worktree it came from.
func TestT5WorktreeIsRecordedAndSharesProject(t *testing.T) {
	h := newT5(t)
	repo := h.repo(t, "repo", "")
	worktree := filepath.Join(h.base, "worktree")
	runGit(t, repo, "worktree", "add", "-q", worktree, "-b", "other")
	subdir := filepath.Join(worktree, "nested")
	if err := os.MkdirAll(subdir, 0o755); err != nil {
		t.Fatalf("mkdir: %v", err)
	}

	mainRes, err := h.agentSave(t, completeSave("wt-main", "El motor es SQLite.", repo))
	if err != nil {
		t.Fatalf("Save main = %v", err)
	}
	wtRes, err := h.agentSave(t, completeSave("wt-linked", "Memoria del worktree.", worktree))
	if err != nil {
		t.Fatalf("Save worktree = %v", err)
	}
	if wtRes.ProjectID != mainRes.ProjectID {
		t.Errorf("worktree project = %q, want %q", wtRes.ProjectID, mainRes.ProjectID)
	}
	if wtRes.ProjectCreated {
		t.Error("ProjectCreated = true for a linked worktree")
	}
	subRes, err := h.agentSave(t, completeSave("wt-sub", "Memoria del subdirectorio.", subdir))
	if err != nil {
		t.Fatalf("Save subdir = %v", err)
	}
	if subRes.ProjectID != mainRes.ProjectID {
		t.Errorf("subdir project = %q, want %q", subRes.ProjectID, mainRes.ProjectID)
	}
	assertTables(t, h.dbPath, map[string]int{
		"projects": 1, "project_locations": 1, "memories": 3, "memory_versions": 3,
		"entities": 0, "memory_entities": 0, "user_confirmations": 0, "idempotency_keys": 3,
	})

	if got := h.get(t, mainRes.MemoryID).WorktreePath; got != realPath(t, repo) {
		t.Errorf("main worktree_path = %q, want %q", got, realPath(t, repo))
	}
	if got := h.get(t, wtRes.MemoryID).WorktreePath; got != realPath(t, worktree) {
		t.Errorf("worktree_path = %q, want %q", got, realPath(t, worktree))
	}
	if got := h.get(t, subRes.MemoryID).WorktreePath; got != realPath(t, worktree) {
		t.Errorf("subdir worktree_path = %q, want the worktree root %q", got, realPath(t, worktree))
	}
	// A folder without Git has no worktree to record.
	noGit, err := h.agentSave(t, completeSave("wt-plain", "El motor es SQLite.", h.folder(t, "plain")))
	if err != nil {
		t.Fatalf("Save plain = %v", err)
	}
	if got := h.get(t, noGit.MemoryID).WorktreePath; got != "" {
		t.Errorf("plain folder worktree_path = %q, want empty", got)
	}
}

// T24, T27 against SQLite: folders with the same name are different projects,
// and a folder without Git is registered by its absolute path.
func TestT5ProjectIdentityCasesAgainstSQLite(t *testing.T) {
	t.Run("T24 same folder name is not identity", func(t *testing.T) {
		h := newT5(t)
		first := h.repo(t, filepath.Join("one", "project"), "")
		second := h.repo(t, filepath.Join("two", "project"), "")
		res1, err := h.agentSave(t, completeSave("t24-1", "El motor es SQLite.", first))
		if err != nil {
			t.Fatalf("Save first = %v", err)
		}
		res2, err := h.agentSave(t, completeSave("t24-2", "El motor es SQLite.", second))
		if err != nil {
			t.Fatalf("Save second = %v", err)
		}
		if res1.ProjectID == res2.ProjectID {
			t.Fatalf("both folders named project resolved to %q", res1.ProjectID)
		}
		got1 := h.get(t, res1.MemoryID)
		got2 := h.get(t, res2.MemoryID)
		if got1.ProjectID == got2.ProjectID || got1.Locations[0].Path == got2.Locations[0].Path {
			t.Errorf("two same-named folders share identity: %+v vs %+v", got1, got2)
		}
		assertTables(t, h.dbPath, map[string]int{
			"projects": 2, "project_locations": 2, "memories": 2, "memory_versions": 2,
			"entities": 0, "memory_entities": 0, "user_confirmations": 0, "idempotency_keys": 2,
		})
	})

	t.Run("T27 folder without Git is registered by absolute path", func(t *testing.T) {
		h := newT5(t)
		folder := h.folder(t, "notes")
		res, err := h.agentSave(t, completeSave("t27-1", "El motor es SQLite.", folder))
		if err != nil {
			t.Fatalf("Save = %v", err)
		}
		got := h.get(t, res.MemoryID)
		if len(got.Locations) != 1 {
			t.Fatalf("Locations = %+v, want 1", got.Locations)
		}
		loc := got.Locations[0]
		if loc.Kind != port.ProjectKindPath || loc.Path != realPath(t, folder) || loc.GitCommonDir != "" {
			t.Errorf("location = %+v, want a path location at the absolute resolved path", loc)
		}
		// A subfolder of a folder without Git is a different location.
		sub := filepath.Join(folder, "inner")
		if err := os.MkdirAll(sub, 0o755); err != nil {
			t.Fatal(err)
		}
		subRes, err := h.agentSave(t, completeSave("t27-2", "Otra memoria.", sub))
		if err != nil {
			t.Fatalf("Save sub = %v", err)
		}
		if subRes.ProjectID == res.ProjectID {
			t.Error("a subfolder of a folder without Git reused its project")
		}
		// The same folder again resolves to the same project.
		sameRes, err := h.agentSave(t, completeSave("t27-3", "Tercera memoria.", folder))
		if err != nil {
			t.Fatalf("Save same = %v", err)
		}
		if sameRes.ProjectID != res.ProjectID || sameRes.ProjectCreated {
			t.Errorf("same folder = %+v, want the existing project %q", sameRes, res.ProjectID)
		}
	})
}

// T26, T27b, T84c against SQLite: the clone and the moved folder are
// resolved through status, confirmed by the person (the agent gets forbidden),
// and both the old and the new folder keep resolving to the same project.
func TestT5CloneAndMovedFolderConfirmedByPersonAgainstSQLite(t *testing.T) {
	h := newT5(t)
	originURL := "https://github.com/org/shared.git"
	repo := h.repo(t, "repo", originURL)
	res, err := h.agentSave(t, completeSave("link-1", "El motor es SQLite.", repo))
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	projectID := res.ProjectID

	t.Run("T26 clone is possible match until the person confirms", func(t *testing.T) {
		clone := filepath.Join(h.base, "clone")
		runGit(t, h.base, "clone", "-q", repo, clone)
		runGit(t, clone, "remote", "set-url", "origin", originURL)

		seen, err := h.agentStatus(t, StatusRequest{Path: clone})
		if err != nil {
			t.Fatalf("Status(clone) = %v", err)
		}
		if seen.Project.State != ProjectStatePossibleMatch {
			t.Fatalf("State = %q, want possible_match", seen.Project.State)
		}
		if len(seen.Project.Candidates) != 1 || seen.Project.Candidates[0].ProjectID != projectID {
			t.Fatalf("Candidates = %+v, want %q", seen.Project.Candidates, projectID)
		}

		// T84c: the agent cannot confirm.
		_, err = h.agent.Status(context.Background(), StatusRequest{
			Actor:              agentActor(),
			Path:               clone,
			ConfirmProjectLink: &ConfirmProjectLinkRequest{Path: clone, MatchToken: seen.Project.MatchToken},
			IdempotencyKey:     "agent-confirm-t84c",
		})
		requireCode(t, err, domain.CodeForbidden, "confirm_project_link")

		// Sending a save for the clone before confirming writes nothing.
		before := tableCounts(t, h.dbPath)
		_, err = h.agentSave(t, completeSave("link-clone-before", "Memoria del clon.", clone))
		requireCode(t, err, domain.CodeInvalidInput, "path")
		if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, before) {
			t.Errorf("a possible_match save wrote: %v -> %v", before, after)
		}

		// The person confirms and a location is added to the same project.
		confirmed, err := h.trusted.Status(context.Background(), StatusRequest{
			Actor:              personActor(),
			Path:               clone,
			ConfirmProjectLink: &ConfirmProjectLinkRequest{Path: clone, MatchToken: seen.Project.MatchToken},
			IdempotencyKey:     "person-confirm-t26",
		})
		if err != nil {
			t.Fatalf("confirm = %v", err)
		}
		if confirmed.Project.ProjectID != projectID || confirmed.Project.State != ProjectStateLinked {
			t.Errorf("confirm = %+v, want linked to %q", confirmed.Project, projectID)
		}
		cloneRes, err := h.agentSave(t, completeSave("link-clone", "Memoria del clon.", clone))
		if err != nil {
			t.Fatalf("Save clone after confirm = %v", err)
		}
		if cloneRes.ProjectID != projectID || cloneRes.ProjectCreated {
			t.Errorf("clone save = %+v, want the existing project %q", cloneRes, projectID)
		}
		// Both the clone and the original resolve to the same project.
		for _, p := range []string{clone, repo} {
			seen, err := h.agentStatus(t, StatusRequest{Path: p})
			if err != nil {
				t.Fatalf("Status(%s) = %v", p, err)
			}
			if seen.Project.State != ProjectStateLinked || seen.Project.ProjectID != projectID {
				t.Errorf("Status(%s) = %+v, want linked to %q", p, seen.Project, projectID)
			}
			saved, err := h.agentSave(t, completeSave("link-"+filepath.Base(p)+"-"+clone, "Otra memoria numero "+p+" del motor.", p))
			if err != nil {
				t.Fatalf("Save(%s) = %v", p, err)
			}
			if saved.ProjectID != projectID {
				t.Errorf("Save(%s) project = %q, want %q", p, saved.ProjectID, projectID)
			}
		}
	})

	t.Run("T27b moved folder keeps the old path resolving", func(t *testing.T) {
		oldPath := h.folder(t, "moved-source")
		oldRes, err := h.agentSave(t, completeSave("move-old", "Memoria antes de mover.", oldPath))
		if err != nil {
			t.Fatalf("Save old = %v", err)
		}
		newPath := filepath.Join(h.base, "moved-target")
		if err := os.Rename(oldPath, newPath); err != nil {
			t.Fatal(err)
		}
		seen, err := h.agentStatus(t, StatusRequest{Path: newPath})
		if err != nil {
			t.Fatalf("Status(new) = %v", err)
		}
		if seen.Project.State != ProjectStateNew {
			t.Fatalf("Status(new) = %+v, want new", seen.Project)
		}
		if _, err := h.trusted.Status(context.Background(), StatusRequest{
			Actor: personActor(),
			Path:  newPath,
			ConfirmProjectLink: &ConfirmProjectLinkRequest{
				Path: newPath, MatchToken: seen.Project.MatchToken, ProjectID: oldRes.ProjectID,
			},
			IdempotencyKey: "person-confirm-t27b",
		}); err != nil {
			t.Fatalf("confirm move = %v", err)
		}
		for _, p := range []string{newPath, oldPath} {
			seen, err := h.agentStatus(t, StatusRequest{Path: p})
			if err != nil {
				t.Fatalf("Status(%s) = %v", p, err)
			}
			if seen.Project.State != ProjectStateLinked || seen.Project.ProjectID != oldRes.ProjectID {
				t.Errorf("Status(%s) = %+v, want linked to %q", p, seen.Project, oldRes.ProjectID)
			}
			saved, err := h.agentSave(t, completeSave("move-after-"+filepath.Base(p)+"-"+newPath, "Memoria despues de mover numero "+p+" del motor.", p))
			if err != nil {
				t.Fatalf("Save(%s) = %v", p, err)
			}
			if saved.ProjectID != oldRes.ProjectID || saved.ProjectCreated {
				t.Errorf("Save(%s) = %+v, want the existing project %q", p, saved, oldRes.ProjectID)
			}
		}
		got := h.get(t, oldRes.MemoryID)
		if len(got.Locations) != 2 {
			t.Errorf("Locations = %+v, want the old and the new location", got.Locations)
		}
	})
}

// Two concurrent first saves in a new folder give one project.
func TestT5ConcurrentFirstSavesInNewFolderGiveOneProject(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "concurrent")
	const workers = 4
	var wg sync.WaitGroup
	results := make([]SaveResult, workers)
	errs := make([]error, workers)
	for i := 0; i < workers; i++ {
		wg.Add(1)
		go func(index int) {
			defer wg.Done()
			req := completeSave("concurrent-"+string(rune('a'+index)), "Memoria concurrente numero "+string(rune('a'+index))+" del motor.", folder)
			results[index], errs[index] = h.agent.Save(context.Background(), SaveRequest{
				Actor: agentActor(), IdempotencyKey: req.IdempotencyKey, Content: req.Content,
				Source: req.Source, Scope: req.Scope, Path: req.Path, MemoryType: req.MemoryType,
				RetrievalCue: req.RetrievalCue, Relevance: req.Relevance, EpistemicStatus: req.EpistemicStatus,
			})
		}(i)
	}
	wg.Wait()
	projectSeen := map[domain.ID]bool{}
	for i := 0; i < workers; i++ {
		if errs[i] != nil {
			t.Fatalf("worker %d: %v", i, errs[i])
		}
		projectSeen[results[i].ProjectID] = true
	}
	if len(projectSeen) != 1 {
		t.Fatalf("concurrent first saves created %d projects, want 1", len(projectSeen))
	}
	assertTables(t, h.dbPath, map[string]int{
		"projects": 1, "project_locations": 1, "memories": workers, "memory_versions": workers,
		"entities": 0, "memory_entities": 0, "user_confirmations": 0, "idempotency_keys": workers,
	})
}

// Two concurrent saves with the same key give one memory and the same result.
func TestT5ConcurrentSavesWithSameKeyGiveOneMemoryAndSameResult(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "idem-concurrent")
	req := completeSave("concurrent-key", "El motor de base de datos es SQLite.", folder)
	const workers = 4
	results := make([]SaveResult, workers)
	errs := make([]error, workers)
	var wg sync.WaitGroup
	for i := 0; i < workers; i++ {
		wg.Add(1)
		go func(index int) {
			defer wg.Done()
			results[index], errs[index] = h.agent.Save(context.Background(), SaveRequest{
				Actor: agentActor(), IdempotencyKey: req.IdempotencyKey, Content: req.Content,
				Source: req.Source, Scope: req.Scope, Path: req.Path, MemoryType: req.MemoryType,
				RetrievalCue: req.RetrievalCue, Relevance: req.Relevance, EpistemicStatus: req.EpistemicStatus,
			})
		}(i)
	}
	wg.Wait()
	for i := 0; i < workers; i++ {
		if errs[i] != nil {
			t.Fatalf("worker %d: %v", i, errs[i])
		}
	}
	for i := 1; i < workers; i++ {
		if !reflect.DeepEqual(results[i], results[0]) {
			t.Errorf("worker %d result = %+v, want the first %+v", i, results[i], results[0])
		}
	}
	assertTables(t, h.dbPath, map[string]int{
		"projects": 1, "project_locations": 1, "memories": 1, "memory_versions": 1,
		"entities": 0, "memory_entities": 0, "user_confirmations": 0, "idempotency_keys": 1,
	})
	// And the idempotency key result matches the answer the caller received.
	var stored string
	db := openRawDB(t, h.dbPath)
	var raw []byte
	if err := db.QueryRow("SELECT result FROM idempotency_keys WHERE key = ?", "concurrent-key").Scan(&raw); err != nil {
		t.Fatalf("read stored result: %v", err)
	}
	stored = string(raw)
	if !strings.Contains(stored, string(results[0].MemoryID)) {
		t.Errorf("stored result %q does not carry memory id %q", stored, results[0].MemoryID)
	}
}
