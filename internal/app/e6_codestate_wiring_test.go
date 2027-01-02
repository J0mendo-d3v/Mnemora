package app

import (
	"bytes"
	"context"
	"database/sql"
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// versionCodeStateColumns reads the informative commit and dirty columns of
// one immutable version straight from the store file.
func versionCodeStateColumns(t *testing.T, dbPath string, memoryID domain.ID, versionNumber int) (string, *bool) {
	t.Helper()
	db := openRawDB(t, dbPath)
	var commit sql.NullString
	var dirty sql.NullInt64
	if err := db.QueryRow(`SELECT "commit", dirty FROM memory_versions
		WHERE memory_id = ? AND version_number = ?`,
		string(memoryID), versionNumber).Scan(&commit, &dirty); err != nil {
		t.Fatalf("read version code state columns: %v", err)
	}
	var dirtyPtr *bool
	if dirty.Valid {
		value := dirty.Int64 != 0
		dirtyPtr = &value
	}
	return commit.String, dirtyPtr
}

// T192 (§6, §9, C9, C6): a file_excerpt saved with an old commit is checked
// against the file in the working folder: the fingerprint is recomputed over
// the current bytes and the evidence is verifiable, while the commit stays
// informative. The version records the worktree commit and dirty flag of the
// write, also informative, and a folder without Git has both absent.
func TestE6T192FileExcerptOldCommitChecksCurrentFile(t *testing.T) {
	h := newT5(t)
	repo := h.repo(t, "repo", "")
	doc := filepath.Join(repo, "doc.txt")
	if err := os.WriteFile(doc, []byte("func old() {}\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	runGit(t, repo, "add", "doc.txt")
	runGit(t, repo, "commit", "-q", "-m", "old doc")
	oldCommit := runGit(t, repo, "rev-parse", "HEAD")
	// The current file moves on with a new commit; the evidence still names
	// the old commit, which never decides.
	if err := os.WriteFile(doc, []byte("func old() {}\nfunc current() {}\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	runGit(t, repo, "add", "doc.txt")
	runGit(t, repo, "commit", "-q", "-m", "current doc")
	head := runGit(t, repo, "rev-parse", "HEAD")
	fingerprint := evidenceFingerprint(t, doc)

	req := completeSave("e6-t192", "La funcion current existe en el archivo.", repo)
	req.EpistemicStatus = domain.EpistemicVerifiedFact
	req.Evidence = []EvidenceInput{fileExcerptEvidence("doc.txt", oldCommit, "func current() {}", fingerprint)}
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if saved.EpistemicStatus != domain.EpistemicVerifiedFact || saved.EpistemicStatusLowered {
		t.Errorf("Save epistemic = %q lowered %v, want verified_fact and not lowered for the current file",
			saved.EpistemicStatus, saved.EpistemicStatusLowered)
	}
	got := h.get(t, saved.MemoryID)
	if got.EpistemicStatus != domain.EpistemicVerifiedFact {
		t.Errorf("get EpistemicStatus = %q, want verified_fact", got.EpistemicStatus)
	}
	if len(got.Evidence) != 1 || got.Evidence[0].Commit != oldCommit ||
		got.Evidence[0].Fingerprint != fingerprint {
		t.Errorf("get Evidence = %+v, want the stored file_excerpt with the old commit %q", got.Evidence, oldCommit)
	}

	commit, dirty := versionCodeStateColumns(t, h.dbPath, saved.MemoryID, 1)
	if commit != head {
		t.Errorf("version commit = %q, want the worktree HEAD %q", commit, head)
	}
	if dirty == nil || *dirty {
		t.Errorf("version dirty = %v, want false on a clean worktree", dirty)
	}

	// An untracked file makes the worktree dirty: the version records it.
	if err := os.WriteFile(filepath.Join(repo, "untracked.txt"), []byte("x\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	dirtyReq := completeSave("e6-t192-dirty", "El motor de base de datos es SQLite.", repo)
	dirtySaved, err := h.agentSave(t, dirtyReq)
	if err != nil {
		t.Fatalf("Save(dirty) = %v", err)
	}
	commit, dirty = versionCodeStateColumns(t, h.dbPath, dirtySaved.MemoryID, 1)
	if commit != head {
		t.Errorf("dirty version commit = %q, want %q", commit, head)
	}
	if dirty == nil || !*dirty {
		t.Errorf("dirty version dirty = %v, want true with an untracked file", dirty)
	}

	// A folder without Git leaves commit and dirty absent.
	plain := h.folder(t, "plain")
	plainSaved, err := h.agentSave(t, completeSave("e6-t192-plain", "El motor de base de datos usa indices.", plain))
	if err != nil {
		t.Fatalf("Save(plain) = %v", err)
	}
	commit, dirty = versionCodeStateColumns(t, h.dbPath, plainSaved.MemoryID, 1)
	if commit != "" || dirty != nil {
		t.Errorf("plain folder version commit/dirty = %q/%v, want both absent", commit, dirty)
	}
}

// codeStateRows reads the code_state_files rows of one version ordered by path.
func codeStateRows(t *testing.T, dbPath string, versionID domain.ID) [][2]string {
	t.Helper()
	db := openRawDB(t, dbPath)
	rows, err := db.Query(`SELECT file_path, fingerprint FROM code_state_files
		WHERE memory_version_id = ? ORDER BY file_path ASC`, string(versionID))
	if err != nil {
		t.Fatalf("read code_state_files: %v", err)
	}
	defer rows.Close()
	var out [][2]string
	for rows.Next() {
		var path, fingerprint string
		if err := rows.Scan(&path, &fingerprint); err != nil {
			t.Fatalf("scan code_state_files: %v", err)
		}
		out = append(out, [2]string{path, fingerprint})
	}
	if err := rows.Err(); err != nil {
		t.Fatalf("iterate code_state_files: %v", err)
	}
	return out
}

// codeStateCount is the number of code_state_files rows of one version.
func codeStateCount(t *testing.T, dbPath string, versionID domain.ID) int {
	t.Helper()
	db := openRawDB(t, dbPath)
	var n int
	if err := db.QueryRow(`SELECT count(*) FROM code_state_files WHERE memory_version_id = ?`,
		string(versionID)).Scan(&n); err != nil {
		t.Fatalf("count code_state_files: %v", err)
	}
	return n
}

// T196 (§9, §7): every rejected code_state path — absolute, escaping the
// worktree, carrying a secret, missing, a directory, a symlink or over 4 MiB —
// gives invalid_input on file_path and writes nothing; a secret also reports
// its markers in secret_markers, never the value; a valid relative path up to
// the 4 MiB limit records its fingerprint.
func TestE6T196CodeStateRejectsEveryInvalidPath(t *testing.T) {
	h := newT5(t)
	repo := h.repo(t, "repo", "")
	base := h.base
	outside := filepath.Join(base, "outside.txt")
	if err := os.WriteFile(outside, []byte("outside\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.MkdirAll(filepath.Join(repo, "dir"), 0o755); err != nil {
		t.Fatal(err)
	}
	okPath := filepath.Join(repo, "ok.go")
	if err := os.WriteFile(okPath, []byte("package ok\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	bigPath := filepath.Join(repo, "big.txt")
	if err := os.WriteFile(bigPath, bytes.Repeat([]byte("a"), evidenceMaxFileBytes+1), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(okPath, filepath.Join(repo, "alias.go")); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(outside, filepath.Join(repo, "escape.txt")); err != nil {
		t.Fatal(err)
	}
	secret := fakeSecrets()[port.SecretPassword]
	secretDir := "password = " + secret
	if err := os.MkdirAll(filepath.Join(repo, secretDir), 0o755); err != nil {
		t.Fatal(err)
	}
	secretPath := secretDir + "/ok.go"
	if err := os.WriteFile(filepath.Join(repo, filepath.FromSlash(secretPath)), []byte("x\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	unreadable := filepath.Join(repo, "locked.txt")
	if err := os.WriteFile(unreadable, []byte("x\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.Chmod(unreadable, 0); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = os.Chmod(unreadable, 0o600) })

	cases := []struct {
		name    string
		path    string
		secret  bool
		skipGod bool
	}{
		{"absolute", okPath, false, false},
		{"escapes worktree", filepath.Join("..", "outside.txt"), false, false},
		{"secret in path", secretPath, true, false},
		{"missing file", "missing.go", false, false},
		{"directory", "dir", false, false},
		{"symlink", "alias.go", false, false},
		{"symlink escaping", "escape.txt", false, false},
		{"over 4 MiB", "big.txt", false, false},
		{"unreadable", "locked.txt", false, true},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if tc.skipGod && os.Geteuid() == 0 {
				t.Skip("root can read a file with no permissions")
			}
			before := fullStoreCounts(t, h.dbPath)
			req := completeSave("e6-t196-"+tc.name, "El motor de base de datos es SQLite.", repo)
			req.CodeState = []CodeStateInput{{FilePath: tc.path}}
			res, err := h.agentSave(t, req)
			requireCode(t, err, domain.CodeInvalidInput, "file_path")
			if res.MemoryID != "" {
				t.Errorf("rejected save returned a memory id %q", res.MemoryID)
			}
			var de *domain.Error
			if !errors.As(err, &de) {
				t.Fatalf("err = %v, want *domain.Error", err)
			}
			if tc.secret {
				markers, ok := de.Data["secret_markers"].([]map[string]string)
				if !ok || len(markers) == 0 {
					t.Fatalf("data[secret_markers] = %#v, want the markers of the refused path", de.Data["secret_markers"])
				}
				if markers[0]["field"] != "file_path" || markers[0]["kind"] != string(port.SecretPassword) {
					t.Errorf("marker = %+v, want field file_path and kind password", markers[0])
				}
				assertSecretAbsentFromValue(t, "error", err, secret)
				assertSecretAbsentFromValue(t, "error data", de.Data, secret)
			} else if de.Data["secret_markers"] != nil {
				t.Errorf("data = %+v, want no secret_markers for a path without a secret", de.Data)
			}
			if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
				t.Errorf("a rejected code_state write changed the store: %v -> %v", before, after)
			}
		})
	}

	// The same refusal holds for update and supersede (§9): a rejected path
	// leaves the stored data unchanged.
	rejects := []struct {
		name string
		path string
	}{
		{"absolute", okPath},
		{"escapes worktree", filepath.Join("..", "outside.txt")},
		{"secret in path", secretPath},
		{"missing file", "missing.go"},
		{"directory", "dir"},
		{"symlink", "alias.go"},
		{"over 4 MiB", "big.txt"},
	}
	seed := func(t *testing.T, key string) SaveResult {
		t.Helper()
		saved, err := h.agentSave(t, completeSave(key, "El motor de base de datos es SQLite y lleva "+key+".", repo))
		if err != nil {
			t.Fatalf("Save(seed) = %v", err)
		}
		if saved.MemoryID.IsEmpty() {
			t.Fatalf("Save(seed %s) created no memory", key)
		}
		return saved
	}
	for _, tc := range rejects {
		t.Run("update "+tc.name, func(t *testing.T) {
			saved := seed(t, "e6-t196-update-seed-"+tc.name)
			before := fullStoreCounts(t, h.dbPath)
			_, err := h.agentUpdate(t, UpdateRequest{
				IdempotencyKey:  "e6-t196-update-" + tc.name,
				MemoryID:        saved.MemoryID,
				ExpectedVersion: 1,
				Relevance:       ptr("otra relevancia"),
				CodeState:       []CodeStateInput{{FilePath: tc.path}},
			})
			requireCode(t, err, domain.CodeInvalidInput, "file_path")
			if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
				t.Errorf("a rejected update changed the store: %v -> %v", before, after)
			}
		})
		t.Run("supersede "+tc.name, func(t *testing.T) {
			saved := seed(t, "e6-t196-supersede-seed-"+tc.name)
			before := fullStoreCounts(t, h.dbPath)
			req := supersedeNewContent("e6-t196-supersede-"+tc.name, saved.MemoryID, 1,
				"El motor de base de datos usa indices.")
			req.CodeState = []CodeStateInput{{FilePath: tc.path}}
			_, err := h.agentSupersede(t, req)
			requireCode(t, err, domain.CodeInvalidInput, "file_path")
			if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
				t.Errorf("a rejected supersede changed the store: %v -> %v", before, after)
			}
		})
	}

	// A valid relative path within the 4 MiB limit records its fingerprint.
	t.Run("valid relative path records the fingerprint", func(t *testing.T) {
		atLimit := filepath.Join(repo, "limit.txt")
		body := bytes.Repeat([]byte("b"), evidenceMaxFileBytes)
		if err := os.WriteFile(atLimit, body, 0o600); err != nil {
			t.Fatal(err)
		}
		req := completeSave("e6-t196-valid", "El motor de base de datos es SQLite.", repo)
		req.CodeState = []CodeStateInput{{FilePath: "ok.go"}, {FilePath: "limit.txt"}}
		saved, err := h.agentSave(t, req)
		if err != nil {
			t.Fatalf("Save(valid code_state) = %v", err)
		}
		versionID := h.get(t, saved.MemoryID).VersionID
		want := [][2]string{
			{"limit.txt", evidenceFingerprint(t, atLimit)},
			{"ok.go", evidenceFingerprint(t, okPath)},
		}
		if got := codeStateRows(t, h.dbPath, versionID); !reflect.DeepEqual(got, want) {
			t.Errorf("code_state_files = %v, want %v", got, want)
		}
	})

	// A valid supersede records the fingerprints of the new version.
	t.Run("valid supersede records the fingerprint", func(t *testing.T) {
		saved := seed(t, "e6-t196-valid-supersede-seed")
		req := supersedeNewContent("e6-t196-valid-supersede", saved.MemoryID, 1,
			"El motor de base de datos usa indices.")
		req.CodeState = []CodeStateInput{{FilePath: "ok.go"}}
		superseded, err := h.agentSupersede(t, req)
		if err != nil {
			t.Fatalf("Supersede(valid code_state) = %v", err)
		}
		versionID := h.get(t, superseded.MemoryID).VersionID
		want := [][2]string{{"ok.go", evidenceFingerprint(t, okPath)}}
		if got := codeStateRows(t, h.dbPath, versionID); !reflect.DeepEqual(got, want) {
			t.Errorf("supersede code_state_files = %v, want %v", got, want)
		}
	})
}

// T197 (§9): the client never supplies the fingerprint; a code_state input
// carrying one is invalid_input on fingerprint and writes nothing, in save and
// update.
func TestE6T197ClientFingerprintInCodeStateIsRefused(t *testing.T) {
	h := newT5(t)
	repo := h.repo(t, "repo", "")
	if err := os.WriteFile(filepath.Join(repo, "ok.go"), []byte("package ok\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	req := completeSave("e6-t197-save", "El motor de base de datos es SQLite.", repo)
	req.CodeState = []CodeStateInput{{FilePath: "ok.go", Fingerprint: strings.Repeat("a", 64)}}
	_, err := h.agentSave(t, req)
	requireCode(t, err, domain.CodeInvalidInput, "fingerprint")
	assertStoreEmpty(t, h.dbPath)

	saved, err := h.agentSave(t, completeSave("e6-t197-base", "El motor de base de datos es SQLite.", repo))
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	before := fullStoreCounts(t, h.dbPath)
	_, err = h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-t197-update",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		CodeState:       []CodeStateInput{{FilePath: "ok.go", Fingerprint: strings.Repeat("b", 64)}},
	})
	requireCode(t, err, domain.CodeInvalidInput, "fingerprint")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("a rejected update with a client fingerprint changed the store: %v -> %v", before, after)
	}
}

// T198 (§9, D-E6-11): an update without code_state keeps the files and
// fingerprints of the previous version unchanged; an update with code_state
// replaces them with the freshly computed ones; an evidence-only update keeps
// them.
func TestE6T198UpdateCarriesOrReplacesCodeState(t *testing.T) {
	h := newT5(t)
	repo := h.repo(t, "repo", "")
	first := filepath.Join(repo, "first.go")
	second := filepath.Join(repo, "second.go")
	if err := os.WriteFile(first, []byte("package first\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(second, []byte("package second\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	req := completeSave("e6-t198-save", "El motor de base de datos es SQLite.", repo)
	req.CodeState = []CodeStateInput{{FilePath: "first.go"}}
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	firstVersion := h.get(t, saved.MemoryID).VersionID
	wantFirst := [][2]string{{"first.go", evidenceFingerprint(t, first)}}
	if got := codeStateRows(t, h.dbPath, firstVersion); !reflect.DeepEqual(got, wantFirst) {
		t.Fatalf("version 1 code_state_files = %v, want %v", got, wantFirst)
	}

	// An update without code_state keeps the previous files and fingerprints.
	carried, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-t198-update-carry",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("El motor de base de datos es SQLite 3."),
	})
	if err != nil {
		t.Fatalf("Update without code_state = %v", err)
	}
	if carried.Version != 2 || carried.UnchangedVersion {
		t.Fatalf("Update without code_state = version %d unchanged %v, want version 2", carried.Version, carried.UnchangedVersion)
	}
	secondVersion := h.get(t, saved.MemoryID).VersionID
	if got := codeStateRows(t, h.dbPath, secondVersion); !reflect.DeepEqual(got, wantFirst) {
		t.Errorf("version 2 without code_state = %v, want the carried over %v", got, wantFirst)
	}
	if got := codeStateRows(t, h.dbPath, firstVersion); !reflect.DeepEqual(got, wantFirst) {
		t.Errorf("version 1 changed after the update = %v, want %v", got, wantFirst)
	}

	// An update with code_state replaces the files with the newly computed ones.
	replaced, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-t198-update-replace",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 2,
		Relevance:       ptr("otra relevancia"),
		CodeState:       []CodeStateInput{{FilePath: "second.go"}},
	})
	if err != nil {
		t.Fatalf("Update with code_state = %v", err)
	}
	if replaced.Version != 3 {
		t.Fatalf("Update with code_state = version %d, want 3", replaced.Version)
	}
	thirdVersion := h.get(t, saved.MemoryID).VersionID
	wantSecond := [][2]string{{"second.go", evidenceFingerprint(t, second)}}
	if got := codeStateRows(t, h.dbPath, thirdVersion); !reflect.DeepEqual(got, wantSecond) {
		t.Errorf("version 3 with code_state = %v, want the replaced %v", got, wantSecond)
	}
	if got := codeStateRows(t, h.dbPath, secondVersion); !reflect.DeepEqual(got, wantFirst) {
		t.Errorf("version 2 changed after the replacing update = %v, want %v", got, wantFirst)
	}

	// An evidence-only update keeps the code state of the current version.
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-t198-update-evidence",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 3,
		Evidence:        []EvidenceInput{reportEvidence("informe que apoya la memoria")},
	}); err != nil {
		t.Fatalf("Update(evidence only) = %v", err)
	}
	afterEvidence := h.get(t, saved.MemoryID)
	if afterEvidence.Version != 3 || afterEvidence.VersionID != thirdVersion {
		t.Errorf("evidence-only update = version %d, want the unchanged version 3", afterEvidence.Version)
	}
	if got := codeStateRows(t, h.dbPath, thirdVersion); !reflect.DeepEqual(got, wantSecond) {
		t.Errorf("code_state after evidence-only update = %v, want the kept %v", got, wantSecond)
	}
	if n := codeStateCount(t, h.dbPath, thirdVersion); n != 1 {
		t.Errorf("code_state_files rows after evidence-only update = %d, want 1", n)
	}
}

// codeStateWriteInspector wraps the real inspector and records whether any Git
// command ran while a write transaction was open.
type codeStateWriteInspector struct {
	port.RepositoryInspector
	deps *Dependencies
	inTx *bool
}

func (i codeStateWriteInspector) HeadCommit(ctx context.Context, path string) (string, error) {
	if *i.inTx {
		return "", errors.New("Git called inside a write transaction")
	}
	return i.RepositoryInspector.HeadCommit(ctx, path)
}

func (i codeStateWriteInspector) WorktreeDirty(ctx context.Context, path string) (bool, error) {
	if *i.inTx {
		return false, errors.New("Git called inside a write transaction")
	}
	return i.RepositoryInspector.WorktreeDirty(ctx, path)
}

// codeStateTxStore marks the write transaction open while it runs, so the
// inspector wrapper can refuse a Git call made inside it.
type codeStateTxStore struct {
	port.MemoryStore
	inTx *bool
}

func (s codeStateTxStore) WithinTx(ctx context.Context, fn func(context.Context, port.MemoryTx) error) error {
	*s.inTx = true
	defer func() { *s.inTx = false }()
	return s.MemoryStore.WithinTx(ctx, fn)
}

// §9: the commit and dirty flag are read before the write transaction opens;
// no write transaction waits on Git. The version still records them.
func TestE6T7CodeStateGitIsReadOutsideTheWriteTransaction(t *testing.T) {
	h := newT5(t)
	repo := h.repo(t, "repo", "")
	if err := os.WriteFile(filepath.Join(repo, "ok.go"), []byte("package ok\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	inTx := false
	deps := h.deps
	deps.Store = codeStateTxStore{MemoryStore: h.store, inTx: &inTx}
	deps.Inspector = codeStateWriteInspector{RepositoryInspector: h.deps.Inspector, deps: &deps, inTx: &inTx}
	agent := NewAgentEntry(deps)

	req := completeSave("e6-git-outside", "El motor de base de datos es SQLite.", repo)
	req.Actor = agentActor()
	req.CodeState = []CodeStateInput{{FilePath: "ok.go"}}
	saved, err := agent.Save(context.Background(), req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	commit, dirty := versionCodeStateColumns(t, h.dbPath, saved.MemoryID, 1)
	if commit == "" || dirty == nil {
		t.Errorf("version commit/dirty = %q/%v, want the worktree state recorded", commit, dirty)
	}
}

// §9: an approval that inserts a version records the code state of the new
// version: the commit and dirty flag of the memory's worktree and the files
// and fingerprints of the version it derives from.
func TestE6T7ApprovalVersionRecordsCodeState(t *testing.T) {
	h := newT5(t)
	repo := h.repo(t, "repo", "")
	okPath := filepath.Join(repo, "ok.go")
	if err := os.WriteFile(okPath, []byte("package ok\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	decision := h.saveDecision(t, "e6-approval", "Decidimos usar SQLite como motor.", repo)
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "e6-approval-confirm",
		CaseID:           decision.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona lo aprueba",
		ExpectedVersion:  1,
	}); err != nil {
		t.Fatalf("confirm decision = %v", err)
	}
	req := supersedeNewContent("e6-approval-supersede", decision.MemoryID, 1,
		"Decidimos usar PostgreSQL como motor.")
	req.MemoryType = domain.MemoryTypeDecision
	req.CodeState = []CodeStateInput{{FilePath: "ok.go"}}
	proposed, err := h.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("Supersede(proposal) = %v", err)
	}
	candidateVersionID := h.get(t, proposed.MemoryID).VersionID
	want := [][2]string{{"ok.go", evidenceFingerprint(t, okPath)}}
	if got := codeStateRows(t, h.dbPath, candidateVersionID); !reflect.DeepEqual(got, want) {
		t.Fatalf("candidate code_state_files = %v, want %v", got, want)
	}

	approved, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "e6-approval-approve",
		CaseID:           proposed.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba el reemplazo",
		ExpectedVersion:  1,
	})
	if err != nil {
		t.Fatalf("Resolve(approve replacement) = %v", err)
	}
	if approved.Version != 2 {
		t.Fatalf("approved Version = %d, want 2", approved.Version)
	}
	approvedVersionID := h.get(t, proposed.MemoryID).VersionID
	if got := codeStateRows(t, h.dbPath, approvedVersionID); !reflect.DeepEqual(got, want) {
		t.Errorf("approved version code_state_files = %v, want the carried over %v", got, want)
	}
	commit, dirty := versionCodeStateColumns(t, h.dbPath, proposed.MemoryID, 2)
	if commit == "" || dirty == nil {
		t.Errorf("approved version commit/dirty = %q/%v, want the worktree state recorded", commit, dirty)
	}
}

// §9, T198: an idempotent replay answers the stored result without recomputing
// the code state, so a file that changed or disappeared after the first call
// never turns the replay into another answer or a refusal, and writes nothing.
func TestE6T7IdempotentReplayDoesNotRecomputeCodeState(t *testing.T) {
	h := newT5(t)
	repo := h.repo(t, "repo", "")
	okPath := filepath.Join(repo, "ok.go")
	if err := os.WriteFile(okPath, []byte("package ok\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	req := completeSave("e6-replay-save", "El motor de base de datos es SQLite.", repo)
	req.CodeState = []CodeStateInput{{FilePath: "ok.go"}}
	first, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("first Save = %v", err)
	}
	before := fullStoreCounts(t, h.dbPath)
	if err := os.Remove(okPath); err != nil {
		t.Fatal(err)
	}
	again, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("replayed Save = %v, want the stored answer", err)
	}
	if !reflect.DeepEqual(again, first) {
		t.Errorf("replayed Save = %+v, want the first %+v", again, first)
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("replayed Save changed the store: %v -> %v", before, after)
	}

	// The same holds for update: the replay answers the stored result even
	// when the file it fingerprinted is gone.
	if err := os.WriteFile(okPath, []byte("package ok\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	upd := UpdateRequest{
		IdempotencyKey:  "e6-replay-update",
		MemoryID:        first.MemoryID,
		ExpectedVersion: 1,
		Relevance:       ptr("otra relevancia"),
		CodeState:       []CodeStateInput{{FilePath: "ok.go"}},
	}
	firstUpdate, err := h.agentUpdate(t, upd)
	if err != nil {
		t.Fatalf("first Update = %v", err)
	}
	beforeUpdate := fullStoreCounts(t, h.dbPath)
	if err := os.Remove(okPath); err != nil {
		t.Fatal(err)
	}
	againUpdate, err := h.agentUpdate(t, upd)
	if err != nil {
		t.Fatalf("replayed Update = %v, want the stored answer", err)
	}
	if !reflect.DeepEqual(againUpdate, firstUpdate) {
		t.Errorf("replayed Update = %+v, want the first %+v", againUpdate, firstUpdate)
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, beforeUpdate) {
		t.Errorf("replayed Update changed the store: %v -> %v", beforeUpdate, after)
	}
}

// §5, T166: code_state is a versioned field, so an agent update that changes
// it on a confirmed decision only proposes the change: the decision keeps its
// version, content, confirmation and code state, and an approval applies a new
// version with the freshly computed fingerprints.
func TestE6T7AgentCodeStateOnConfirmedDecisionOnlyProposes(t *testing.T) {
	h := newT5(t)
	repo := h.repo(t, "repo", "")
	okPath := filepath.Join(repo, "ok.go")
	if err := os.WriteFile(okPath, []byte("package ok\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	saved := h.saveDecision(t, "e6-confirmed-code", "Decidimos usar SQLite como motor.", repo)
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "e6-confirmed-code-confirm",
		CaseID:           saved.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona lo aprueba",
		ExpectedVersion:  1,
	}); err != nil {
		t.Fatalf("confirm decision = %v", err)
	}
	before := h.get(t, saved.MemoryID)
	beforeRows := codeStateRows(t, h.dbPath, before.VersionID)

	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-confirmed-code-update",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		CodeState:       []CodeStateInput{{FilePath: "ok.go"}},
	})
	if err != nil {
		t.Fatalf("Update(code_state on confirmed decision) = %v", err)
	}
	if res.PendingCaseID.IsEmpty() || res.Version != 1 || !res.UnchangedVersion {
		t.Errorf("result = case %q version %d unchanged %v, want the proposal only",
			res.PendingCaseID, res.Version, res.UnchangedVersion)
	}
	after := h.get(t, saved.MemoryID)
	if after.Version != 1 || after.VersionID != before.VersionID ||
		after.Content != before.Content ||
		after.DecisionConfirmation != domain.DecisionConfirmed ||
		after.ProvenanceLevel != domain.ProvenanceSelected ||
		after.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("confirmed decision changed by agent code_state:\n before %+v\n after  %+v", before, after)
	}
	if got := codeStateRows(t, h.dbPath, after.VersionID); !reflect.DeepEqual(got, beforeRows) {
		t.Errorf("confirmed decision code state changed: %v -> %v", beforeRows, got)
	}
	open, ok := openCaseOfCause(t, after, domain.CaseCauseConfirmedDecisionChange)
	if !ok || open.CaseID != res.PendingCaseID || !hasString(open.ProposedFields, "code_state") {
		t.Errorf("open case = %+v ok %v, want one case proposing code_state", open, ok)
	}

	// Approving the proposal applies the new version with the freshly computed
	// fingerprint of the file.
	approved, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "e6-confirmed-code-approve",
		CaseID:           res.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba el estado del codigo",
		ExpectedVersion:  1,
	})
	if err != nil {
		t.Fatalf("Resolve(approve code_state proposal) = %v", err)
	}
	if approved.Version != 2 {
		t.Errorf("approved Version = %d, want 2", approved.Version)
	}
	final := h.get(t, saved.MemoryID)
	if final.Version != 2 || final.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("approved memory = version %d confirmation %q, want 2 confirmed",
			final.Version, final.DecisionConfirmation)
	}
	want := [][2]string{{"ok.go", evidenceFingerprint(t, okPath)}}
	if got := codeStateRows(t, h.dbPath, final.VersionID); !reflect.DeepEqual(got, want) {
		t.Errorf("approved version code_state_files = %v, want %v", got, want)
	}
}
