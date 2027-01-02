package app

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// T28 (§10.5 confirmada, C9, S2): get checks the relevant file of a version
// by fingerprint and reports match when the file is unchanged.
func TestE6T28GetCodeStateMatchUnchangedFile(t *testing.T) {
	h := newT5(t)
	repo := h.repo(t, "repo", "")
	okPath := filepath.Join(repo, "ok.go")
	if err := os.WriteFile(okPath, []byte("package ok\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	req := completeSave("e6-t28", "El motor de base de datos es SQLite.", repo)
	req.CodeState = []CodeStateInput{{FilePath: "ok.go"}}
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	before := fullStoreCounts(t, h.dbPath)
	got := h.get(t, saved.MemoryID)
	if got.CodeState.Result != CodeStateMatch {
		t.Fatalf("CodeState.Result = %q, want match (files %+v)", got.CodeState.Result, got.CodeState.Files)
	}
	if got.CodeState.ReasonCode != "" {
		t.Errorf("CodeState.ReasonCode = %q, want empty on match", got.CodeState.ReasonCode)
	}
	if len(got.CodeState.Files) != 1 || got.CodeState.Files[0].FilePath != "ok.go" ||
		got.CodeState.Files[0].Result != CodeStateMatch {
		t.Errorf("CodeState.Files = %+v, want one match for ok.go", got.CodeState.Files)
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("get changed the store: %v -> %v", before, after)
	}
}

// T29 (§10.5 confirmada, C9, S2): a modified relevant file reports changed.
func TestE6T29GetCodeStateChangedAfterFileModified(t *testing.T) {
	h := newT5(t)
	repo := h.repo(t, "repo", "")
	okPath := filepath.Join(repo, "ok.go")
	if err := os.WriteFile(okPath, []byte("package ok\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	req := completeSave("e6-t29", "El motor de base de datos es SQLite.", repo)
	req.CodeState = []CodeStateInput{{FilePath: "ok.go"}}
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if err := os.WriteFile(okPath, []byte("package ok\n\nfunc changed() {}\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	got := h.get(t, saved.MemoryID)
	if got.CodeState.Result != CodeStateChanged {
		t.Fatalf("CodeState.Result = %q, want changed (files %+v)", got.CodeState.Result, got.CodeState.Files)
	}
	if got.CodeState.ReasonCode != "" {
		t.Errorf("CodeState.ReasonCode = %q, want empty on changed", got.CodeState.ReasonCode)
	}
	if len(got.CodeState.Files) != 1 || got.CodeState.Files[0].FilePath != "ok.go" ||
		got.CodeState.Files[0].Result != CodeStateChanged {
		t.Errorf("CodeState.Files = %+v, want one changed for ok.go", got.CodeState.Files)
	}
}

// T30 (§10.5 confirmada, C9, S2): missing fingerprint or missing file gives
// unchecked.
func TestE6T30GetCodeStateUncheckedWhenFingerprintOrFileMissing(t *testing.T) {
	h := newT5(t)
	repo := h.repo(t, "repo", "")

	// No fingerprint: the version recorded no code_state_files row.
	plain, err := h.agentSave(t, completeSave("e6-t30-none", "El motor de base de datos es SQLite.", repo))
	if err != nil {
		t.Fatalf("Save(no code_state) = %v", err)
	}
	got := h.get(t, plain.MemoryID)
	if got.CodeState.Result != CodeStateUnchecked {
		t.Fatalf("CodeState.Result without fingerprint = %q, want unchecked", got.CodeState.Result)
	}
	if len(got.CodeState.Files) != 0 {
		t.Errorf("CodeState.Files without fingerprint = %+v, want empty", got.CodeState.Files)
	}

	// File missing after the write.
	okPath := filepath.Join(repo, "ok.go")
	if err := os.WriteFile(okPath, []byte("package ok\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	req := completeSave("e6-t30-file", "El motor de base de datos es SQLite y usa indices.", repo)
	req.CodeState = []CodeStateInput{{FilePath: "ok.go"}}
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save(code_state) = %v", err)
	}
	if err := os.Remove(okPath); err != nil {
		t.Fatal(err)
	}
	got = h.get(t, saved.MemoryID)
	if got.CodeState.Result != CodeStateUnchecked {
		t.Fatalf("CodeState.Result with missing file = %q, want unchecked (files %+v)", got.CodeState.Result, got.CodeState.Files)
	}
	if len(got.CodeState.Files) != 1 || got.CodeState.Files[0].Result != CodeStateUnchecked {
		t.Errorf("CodeState.Files = %+v, want one unchecked for the missing file", got.CodeState.Files)
	}
}

// T59 (C9, S2): another commit with the same fingerprint still reports match;
// the commit is only informed.
func TestE6T59GetCodeStateDifferentCommitSameFingerprintIsMatch(t *testing.T) {
	h := newT5(t)
	repo := h.repo(t, "repo", "")
	okPath := filepath.Join(repo, "ok.go")
	if err := os.WriteFile(okPath, []byte("package ok\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	runGit(t, repo, "add", "ok.go")
	runGit(t, repo, "commit", "-q", "-m", "add ok")
	commitAtSave := runGit(t, repo, "rev-parse", "HEAD")

	req := completeSave("e6-t59", "El motor de base de datos es SQLite.", repo)
	req.CodeState = []CodeStateInput{{FilePath: "ok.go"}}
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	// Move HEAD with another commit without touching ok.go.
	other := filepath.Join(repo, "other.txt")
	if err := os.WriteFile(other, []byte("otro\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	runGit(t, repo, "add", "other.txt")
	runGit(t, repo, "commit", "-q", "-m", "other")
	if head := runGit(t, repo, "rev-parse", "HEAD"); head == commitAtSave {
		t.Fatalf("HEAD did not move from %q", commitAtSave)
	}
	got := h.get(t, saved.MemoryID)
	if got.CodeState.Result != CodeStateMatch {
		t.Fatalf("CodeState.Result with another commit = %q, want match", got.CodeState.Result)
	}
	if got.CodeState.Commit != commitAtSave {
		t.Errorf("CodeState.Commit = %q, want the informative commit stored at write %q", got.CodeState.Commit, commitAtSave)
	}
}

// T194 (C9, S2): every unchecked result of get carries its reason_code.
func TestE6T194GetCodeStateUncheckedReasonCodes(t *testing.T) {
	t.Run("no_fingerprint", func(t *testing.T) {
		h := newT5(t)
		repo := h.repo(t, "repo", "")
		saved, err := h.agentSave(t, completeSave("e6-t194-nofp", "El motor de base de datos es SQLite.", repo))
		if err != nil {
			t.Fatalf("Save = %v", err)
		}
		got := h.get(t, saved.MemoryID)
		if got.CodeState.Result != CodeStateUnchecked || got.CodeState.ReasonCode != CodeStateReasonNoFingerprint {
			t.Errorf("CodeState = %q/%q, want unchecked/no_fingerprint", got.CodeState.Result, got.CodeState.ReasonCode)
		}
	})

	t.Run("file_missing", func(t *testing.T) {
		h := newT5(t)
		repo := h.repo(t, "repo", "")
		okPath := filepath.Join(repo, "ok.go")
		if err := os.WriteFile(okPath, []byte("package ok\n"), 0o600); err != nil {
			t.Fatal(err)
		}
		req := completeSave("e6-t194-missing", "El motor de base de datos es SQLite.", repo)
		req.CodeState = []CodeStateInput{{FilePath: "ok.go"}}
		saved, err := h.agentSave(t, req)
		if err != nil {
			t.Fatalf("Save = %v", err)
		}
		if err := os.Remove(okPath); err != nil {
			t.Fatal(err)
		}
		got := h.get(t, saved.MemoryID)
		if got.CodeState.Result != CodeStateUnchecked || got.CodeState.ReasonCode != CodeStateReasonFileMissing {
			t.Errorf("CodeState = %q/%q, want unchecked/file_missing", got.CodeState.Result, got.CodeState.ReasonCode)
		}
	})

	t.Run("file_unreadable", func(t *testing.T) {
		cases := []struct {
			name    string
			mutate  func(t *testing.T, repo, path string)
			skipGod bool
		}{
			{"symlink", func(t *testing.T, repo, path string) {
				t.Helper()
				if err := os.Remove(path); err != nil {
					t.Fatal(err)
				}
				alias := filepath.Join(repo, "alias.go")
				if err := os.WriteFile(alias, []byte("package alias\n"), 0o600); err != nil {
					t.Fatal(err)
				}
				if err := os.Symlink(alias, path); err != nil {
					t.Fatal(err)
				}
			}, false},
			{"directory", func(t *testing.T, repo, path string) {
				t.Helper()
				if err := os.Remove(path); err != nil {
					t.Fatal(err)
				}
				if err := os.Mkdir(path, 0o755); err != nil {
					t.Fatal(err)
				}
			}, false},
			{"too large", func(t *testing.T, repo, path string) {
				t.Helper()
				big := make([]byte, evidenceMaxFileBytes+1)
				if err := os.WriteFile(path, big, 0o600); err != nil {
					t.Fatal(err)
				}
			}, false},
			{"unreadable permissions", func(t *testing.T, repo, path string) {
				t.Helper()
				if err := os.Chmod(path, 0); err != nil {
					t.Fatal(err)
				}
				t.Cleanup(func() { _ = os.Chmod(path, 0o600) })
			}, true},
		}
		for _, tc := range cases {
			t.Run(tc.name, func(t *testing.T) {
				if tc.skipGod && os.Geteuid() == 0 {
					t.Skip("root can read a file with no permissions")
				}
				h := newT5(t)
				repo := h.repo(t, "repo", "")
				okPath := filepath.Join(repo, "ok.go")
				if err := os.WriteFile(okPath, []byte("package ok\n"), 0o600); err != nil {
					t.Fatal(err)
				}
				req := completeSave("e6-t194-unreadable", "El motor de base de datos es SQLite.", repo)
				req.CodeState = []CodeStateInput{{FilePath: "ok.go"}}
				saved, err := h.agentSave(t, req)
				if err != nil {
					t.Fatalf("Save = %v", err)
				}
				tc.mutate(t, repo, okPath)
				got := h.get(t, saved.MemoryID)
				if got.CodeState.Result != CodeStateUnchecked || got.CodeState.ReasonCode != CodeStateReasonFileUnreadable {
					t.Errorf("CodeState = %q/%q, want unchecked/file_unreadable", got.CodeState.Result, got.CodeState.ReasonCode)
				}
				if len(got.CodeState.Files) != 1 || got.CodeState.Files[0].ReasonCode != CodeStateReasonFileUnreadable {
					t.Errorf("CodeState.Files = %+v, want one file_unreadable", got.CodeState.Files)
				}
			})
		}
	})

	t.Run("no_worktree", func(t *testing.T) {
		h := newT5(t)
		req := completeSave("e6-t194-nowt", "El motor de base de datos es SQLite.", "")
		req.Path = ""
		req.Scope = domain.ScopeGlobal
		saved, err := h.trustedSave(t, req)
		if err != nil {
			t.Fatalf("trusted Save(global no path) = %v", err)
		}
		got := h.get(t, saved.MemoryID)
		if got.WorktreePath != "" {
			t.Fatalf("WorktreePath = %q, want empty for a memory without a folder", got.WorktreePath)
		}
		if got.CodeState.Result != CodeStateUnchecked || got.CodeState.ReasonCode != CodeStateReasonNoWorktree {
			t.Errorf("CodeState = %q/%q, want unchecked/no_worktree", got.CodeState.Result, got.CodeState.ReasonCode)
		}
	})
}

// T195 (C9, S2): a memory in a folder without Git still reports match or
// changed by fingerprint; commit and uncommitted-changes flag are absent. The
// same holds for a version recorded by update and by supersede in a folder
// without Git.
func TestE6T195GetCodeStateInFolderWithoutGit(t *testing.T) {
	h := newT5(t)
	plain := h.folder(t, "plain")
	okPath := filepath.Join(plain, "ok.go")
	if err := os.WriteFile(okPath, []byte("package ok\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	req := completeSave("e6-t195", "El motor de base de datos es SQLite.", plain)
	req.CodeState = []CodeStateInput{{FilePath: "ok.go"}}
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save in a folder without Git = %v", err)
	}
	got := h.get(t, saved.MemoryID)
	if got.CodeState.Result != CodeStateMatch {
		t.Fatalf("CodeState.Result in a folder without Git = %q, want match (files %+v)", got.CodeState.Result, got.CodeState.Files)
	}
	if got.CodeState.Commit != "" || got.CodeState.Dirty != nil {
		t.Errorf("CodeState commit/dirty = %q/%v, want both absent without Git", got.CodeState.Commit, got.CodeState.Dirty)
	}
	if err := os.WriteFile(okPath, []byte("package ok\n\nfunc changed() {}\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	got = h.get(t, saved.MemoryID)
	if got.CodeState.Result != CodeStateChanged {
		t.Errorf("CodeState.Result after modifying the file = %q, want changed", got.CodeState.Result)
	}

	// An update with code_state in a folder without Git records the freshly
	// computed fingerprint and get checks it by fingerprint.
	otherPath := filepath.Join(plain, "other.go")
	if err := os.WriteFile(otherPath, []byte("package other\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	updated, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-t195-update",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Relevance:       ptr("otra relevancia"),
		CodeState:       []CodeStateInput{{FilePath: "other.go"}},
	})
	if err != nil {
		t.Fatalf("Update with code_state in a folder without Git = %v", err)
	}
	if updated.Version != 2 {
		t.Fatalf("Update version = %d, want 2", updated.Version)
	}
	got = h.get(t, saved.MemoryID)
	if got.CodeState.Result != CodeStateMatch {
		t.Fatalf("CodeState.Result after update = %q, want match (files %+v)", got.CodeState.Result, got.CodeState.Files)
	}
	if len(got.CodeState.Files) != 1 || got.CodeState.Files[0].FilePath != "other.go" {
		t.Errorf("CodeState.Files after update = %+v, want one file other.go", got.CodeState.Files)
	}
	if got.CodeState.Commit != "" || got.CodeState.Dirty != nil {
		t.Errorf("CodeState commit/dirty after update = %q/%v, want both absent without Git", got.CodeState.Commit, got.CodeState.Dirty)
	}

	// A supersede with code_state in a folder without Git records the new
	// version's fingerprint and get checks it by fingerprint.
	supReq := supersedeNewContent("e6-t195-supersede", saved.MemoryID, 2,
		"El motor de base de datos usa indices.")
	supReq.CodeState = []CodeStateInput{{FilePath: "other.go"}}
	superseded, err := h.agentSupersede(t, supReq)
	if err != nil {
		t.Fatalf("Supersede with code_state in a folder without Git = %v", err)
	}
	got = h.get(t, superseded.MemoryID)
	if got.CodeState.Result != CodeStateMatch {
		t.Fatalf("CodeState.Result after supersede = %q, want match (files %+v)", got.CodeState.Result, got.CodeState.Files)
	}
	if len(got.CodeState.Files) != 1 || got.CodeState.Files[0].FilePath != "other.go" {
		t.Errorf("CodeState.Files after supersede = %+v, want one file other.go", got.CodeState.Files)
	}
	if got.CodeState.Commit != "" || got.CodeState.Dirty != nil {
		t.Errorf("CodeState commit/dirty after supersede = %q/%v, want both absent without Git", got.CodeState.Commit, got.CodeState.Dirty)
	}
	if err := os.WriteFile(otherPath, []byte("package other\n\nfunc changed() {}\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	got = h.get(t, superseded.MemoryID)
	if got.CodeState.Result != CodeStateChanged {
		t.Errorf("CodeState.Result after modifying the superseded file = %q, want changed", got.CodeState.Result)
	}
}

// T202 (C9, S2): get never runs Git; it checks the fingerprint even when the
// repository inspector is unavailable.
func TestE6T202GetCodeStateNeverRunsGit(t *testing.T) {
	h := newT5(t)
	repo := h.repo(t, "repo", "")
	okPath := filepath.Join(repo, "ok.go")
	if err := os.WriteFile(okPath, []byte("package ok\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	req := completeSave("e6-t202", "El motor de base de datos es SQLite.", repo)
	req.CodeState = []CodeStateInput{{FilePath: "ok.go"}}
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}

	deps := h.deps
	deps.Inspector = codeStateForbiddenOnReadInspector{RepositoryInspector: h.deps.Inspector}
	agent := NewAgentEntry(deps)
	before := fullStoreCounts(t, h.dbPath)
	got, err := agent.Get(context.Background(), GetRequest{Actor: agentActor(), MemoryID: saved.MemoryID})
	if err != nil {
		t.Fatalf("Get with an unavailable Git = %v", err)
	}
	if got.CodeState.Result != CodeStateMatch {
		t.Errorf("CodeState.Result with an unavailable Git = %q, want match", got.CodeState.Result)
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("get changed the store: %v -> %v", before, after)
	}
	if err := os.WriteFile(okPath, []byte("package ok\n\nfunc changed() {}\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	got, err = agent.Get(context.Background(), GetRequest{Actor: agentActor(), MemoryID: saved.MemoryID})
	if err != nil {
		t.Fatalf("Get(modified) with an unavailable Git = %v", err)
	}
	if got.CodeState.Result != CodeStateChanged {
		t.Errorf("CodeState.Result after modification with an unavailable Git = %q, want changed", got.CodeState.Result)
	}
}

// codeStateForbiddenOnReadInspector fails on any Git call, proving get never
// runs Git (§9).
type codeStateForbiddenOnReadInspector struct {
	port.RepositoryInspector
}

func (codeStateForbiddenOnReadInspector) CommonDir(context.Context, string) (string, error) {
	return "", errors.New("Git must not run on get")
}

func (codeStateForbiddenOnReadInspector) WorktreeRoot(context.Context, string) (string, error) {
	return "", errors.New("Git must not run on get")
}

func (codeStateForbiddenOnReadInspector) MainWorktreeRoot(context.Context, string) (string, error) {
	return "", errors.New("Git must not run on get")
}

func (codeStateForbiddenOnReadInspector) RemoteHint(context.Context, string) (string, error) {
	return "", errors.New("Git must not run on get")
}

func (codeStateForbiddenOnReadInspector) HeadCommit(context.Context, string) (string, error) {
	return "", errors.New("Git must not run on get")
}

func (codeStateForbiddenOnReadInspector) WorktreeDirty(context.Context, string) (bool, error) {
	return false, errors.New("Git must not run on get")
}
