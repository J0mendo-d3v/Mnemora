package app

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"

	gitadapter "github.com/J0mendo-d3v/Mnemora/internal/adapter/git"
	"github.com/J0mendo-d3v/Mnemora/internal/adapter/secretdetect"
	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// codeStateDeps is the minimal Dependencies the code state computation needs:
// the real secret detector.
func codeStateDeps() Dependencies { return Dependencies{Detector: secretdetect.New()} }

// assertCodeStateInvalid requires invalid_input naming field and returns the
// typed error so callers can inspect its data.
func assertCodeStateInvalid(t *testing.T, err error, field string) *domain.Error {
	t.Helper()
	requireCode(t, err, domain.CodeInvalidInput, field)
	var de *domain.Error
	if !errors.As(err, &de) {
		t.Fatalf("err = %v, want *domain.Error", err)
	}
	return de
}

// S2, §9, T196: relative paths inside the worktree become (file_path,
// fingerprint) pairs with the lowercase hex SHA-256 of the bytes Mnemora
// computes; a relative path that climbs and comes back inside is accepted as
// the cleaned path inside the worktree.
func TestCodeStateComputesFingerprintsOfRelativePaths(t *testing.T) {
	worktree := t.TempDir()
	mainPath := filepath.Join(worktree, "internal", "main.go")
	if err := os.MkdirAll(filepath.Dir(mainPath), 0o755); err != nil {
		t.Fatal(err)
	}
	body := []byte("package main\n\nfunc main() {}\n")
	if err := os.WriteFile(mainPath, body, 0o600); err != nil {
		t.Fatal(err)
	}
	readme := []byte("# docs\n")
	if err := os.WriteFile(filepath.Join(worktree, "README.md"), readme, 0o600); err != nil {
		t.Fatal(err)
	}

	got, err := codeStateDeps().computeCodeState(worktree, []CodeStateInput{
		{FilePath: "internal/main.go"},
		{FilePath: "./README.md"},
	})
	if err != nil {
		t.Fatalf("computeCodeState = %v", err)
	}
	mainSum := sha256.Sum256(body)
	readmeSum := sha256.Sum256(readme)
	want := []CodeStateFile{
		{FilePath: "internal/main.go", Fingerprint: hex.EncodeToString(mainSum[:])},
		{FilePath: "README.md", Fingerprint: hex.EncodeToString(readmeSum[:])},
	}
	if !reflect.DeepEqual(got, want) {
		t.Errorf("computeCodeState = %+v, want %+v", got, want)
	}
}

// codeStateFixture builds a worktree with a valid file, an outside file and
// the refused shapes the path rules name (S2, T196).
type codeStateFixture struct {
	base     string
	worktree string
}

func newCodeStateFixture(t *testing.T) codeStateFixture {
	t.Helper()
	base := t.TempDir()
	worktree := filepath.Join(base, "worktree")
	if err := os.MkdirAll(filepath.Join(worktree, "dir"), 0o755); err != nil {
		t.Fatal(err)
	}
	write := func(path string, size int) {
		t.Helper()
		if err := os.WriteFile(path, bytes.Repeat([]byte("a"), size), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	write(filepath.Join(worktree, "ok.go"), 6)
	write(filepath.Join(worktree, "big.txt"), evidenceMaxFileBytes+1)
	write(filepath.Join(base, "outside.txt"), 6)
	outsideDir := filepath.Join(base, "outside-dir")
	if err := os.MkdirAll(outsideDir, 0o755); err != nil {
		t.Fatal(err)
	}
	write(filepath.Join(outsideDir, "escape.go"), 6)
	if err := os.Symlink(filepath.Join(base, "outside.txt"), filepath.Join(worktree, "escape-link.txt")); err != nil {
		t.Fatalf("symlink escape: %v", err)
	}
	if err := os.Symlink("ok.go", filepath.Join(worktree, "alias.go")); err != nil {
		t.Fatalf("symlink inside: %v", err)
	}
	if err := os.Symlink(outsideDir, filepath.Join(worktree, "escape-dir")); err != nil {
		t.Fatalf("symlink dir escape: %v", err)
	}
	return codeStateFixture{base: base, worktree: worktree}
}

// S2, §9, T196: every rejected path gives invalid_input on file_path and no
// pairs at all; absolute paths, paths escaping the worktree, missing files,
// non-regular files, symlinks (final or intermediate, even pointing inside)
// and files over 4 MiB are refused.
func TestCodeStateRejectsEveryInvalidPath(t *testing.T) {
	fx := newCodeStateFixture(t)
	oversize := int64(evidenceMaxFileBytes + 1)
	cases := []struct {
		name string
		path string
	}{
		{"empty", ""},
		{"whitespace", " \t "},
		{"absolute inside worktree", filepath.Join(fx.worktree, "ok.go")},
		{"parent escape", filepath.Join("..", "outside.txt")},
		{"missing file", "missing.go"},
		{"directory", "dir"},
		{"symlink escaping worktree", "escape-link.txt"},
		{"symlink inside worktree", "alias.go"},
		{"symlinked folder escaping worktree", filepath.Join("escape-dir", "escape.go")},
		{"over 4 MiB", "big.txt"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			files, err := codeStateDeps().computeCodeState(fx.worktree, []CodeStateInput{{FilePath: tc.path}})
			assertCodeStateInvalid(t, err, "file_path")
			if files != nil {
				t.Errorf("computeCodeState = %+v, want nothing for %q (%d bytes over the limit test)",
					files, tc.path, oversize)
			}
		})
	}
}

// S2, T196: a file exactly at the 4 MiB limit is accepted and hashed.
func TestCodeStateAcceptsFileAtTheSizeLimit(t *testing.T) {
	worktree := t.TempDir()
	body := bytes.Repeat([]byte("a"), evidenceMaxFileBytes)
	if err := os.WriteFile(filepath.Join(worktree, "limit.txt"), body, 0o600); err != nil {
		t.Fatal(err)
	}
	files, err := codeStateDeps().computeCodeState(worktree, []CodeStateInput{{FilePath: "limit.txt"}})
	if err != nil {
		t.Fatalf("computeCodeState at the limit = %v", err)
	}
	sum := sha256.Sum256(body)
	want := []CodeStateFile{{FilePath: "limit.txt", Fingerprint: hex.EncodeToString(sum[:])}}
	if !reflect.DeepEqual(files, want) {
		t.Errorf("computeCodeState = %+v, want %+v", files, want)
	}
}

// S2, T196: an unreadable file gives invalid_input on file_path.
func TestCodeStateRejectsUnreadableFile(t *testing.T) {
	if os.Geteuid() == 0 {
		t.Skip("root can read a file with no permissions")
	}
	worktree := t.TempDir()
	path := filepath.Join(worktree, "locked.txt")
	if err := os.WriteFile(path, []byte("x\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.Chmod(path, 0); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = os.Chmod(path, 0o600) })

	files, err := codeStateDeps().computeCodeState(worktree, []CodeStateInput{{FilePath: "locked.txt"}})
	assertCodeStateInvalid(t, err, "file_path")
	if files != nil {
		t.Errorf("computeCodeState = %+v, want nothing", files)
	}
}

// S2, §7, T196: a secret in a path is refused with invalid_input on file_path
// and its markers in secret_markers, never the value.
func TestCodeStateSecretInPathIsRefusedWithMarkersAndNeverTheValue(t *testing.T) {
	worktree := t.TempDir()
	secret := fakeSecrets()[port.SecretPassword]
	dir := "password = " + secret
	if err := os.MkdirAll(filepath.Join(worktree, dir), 0o755); err != nil {
		t.Fatal(err)
	}
	name := dir + "/ok.go"
	if err := os.WriteFile(filepath.Join(worktree, filepath.FromSlash(name)), []byte("x\n"), 0o600); err != nil {
		t.Fatal(err)
	}

	files, err := codeStateDeps().computeCodeState(worktree, []CodeStateInput{{FilePath: name}})
	de := assertCodeStateInvalid(t, err, "file_path")
	if files != nil {
		t.Errorf("computeCodeState = %+v, want nothing for a refused path", files)
	}
	markers, ok := de.Data["secret_markers"].([]map[string]string)
	if !ok || len(markers) == 0 {
		t.Fatalf("data[secret_markers] = %#v, want the markers of the refused path", de.Data["secret_markers"])
	}
	if markers[0]["field"] != "file_path" || markers[0]["kind"] != string(port.SecretPassword) {
		t.Errorf("marker = %+v, want field file_path and kind password", markers[0])
	}
	assertSecretAbsentFromValue(t, "error", err, secret)
	assertSecretAbsentFromValue(t, "error data", de.Data, secret)
}

// S2, §9: a rejected path rejects the whole set; a valid path listed before it
// is not stored.
func TestCodeStateRejectedPathRejectsTheWholeSet(t *testing.T) {
	fx := newCodeStateFixture(t)
	files, err := codeStateDeps().computeCodeState(fx.worktree, []CodeStateInput{
		{FilePath: "ok.go"},
		{FilePath: "missing.go"},
	})
	assertCodeStateInvalid(t, err, "file_path")
	if files != nil {
		t.Errorf("computeCodeState = %+v, want nil when any path is rejected", files)
	}
}

// S2, §9: a worktree_path that does not exist leaves no base to resolve a
// relative path against, so every path is refused on file_path; no paths at
// all need no base.
func TestCodeStateWithoutWorktreeRefusesPaths(t *testing.T) {
	deps := codeStateDeps()
	files, err := deps.computeCodeState("", []CodeStateInput{{FilePath: "ok.go"}})
	assertCodeStateInvalid(t, err, "file_path")
	if files != nil {
		t.Errorf("computeCodeState without a worktree = %+v, want nothing", files)
	}
	empty, err := deps.computeCodeState("", nil)
	if err != nil || empty != nil {
		t.Errorf("computeCodeState(nil paths) = %+v, %v, want nothing and no error", empty, err)
	}
}

// T197, §9: the client never supplies the fingerprint; a fingerprint in
// code_state is invalid_input and nothing is computed.
func TestCodeStateRefusesClientSuppliedFingerprint(t *testing.T) {
	worktree := t.TempDir()
	if err := os.WriteFile(filepath.Join(worktree, "ok.go"), []byte("x\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	files, err := codeStateDeps().computeCodeState(worktree, []CodeStateInput{
		{FilePath: "ok.go", Fingerprint: strings.Repeat("a", 64)},
	})
	assertCodeStateInvalid(t, err, "fingerprint")
	if files != nil {
		t.Errorf("computeCodeState = %+v, want nothing when the client sends a fingerprint", files)
	}
}

func testInspector(t *testing.T) port.RepositoryInspector {
	t.Helper()
	inspector, err := gitadapter.NewInspector(10 * time.Second)
	if err != nil {
		t.Fatalf("NewInspector: %v", err)
	}
	return inspector
}

// §9: the commit and the uncommitted-changes flag are read through the
// repository inspector when a version is written; a folder without Git has
// both absent.
func TestCodeStateWorktreeReadsCommitAndDirtyFromGit(t *testing.T) {
	deps := Dependencies{Inspector: testInspector(t)}
	repo := initRepo(t, filepath.Join(t.TempDir(), "repo"), "")
	head := runGit(t, repo, "rev-parse", "HEAD")

	commit, dirty, err := deps.worktreeState(context.Background(), repo)
	if err != nil {
		t.Fatalf("worktreeState(repo) = %v", err)
	}
	if commit != head {
		t.Errorf("commit = %q, want %q", commit, head)
	}
	if dirty == nil || *dirty {
		t.Errorf("dirty on a clean repository = %v, want false", dirty)
	}

	if err := os.WriteFile(filepath.Join(repo, "untracked.txt"), []byte("x\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	_, dirty, err = deps.worktreeState(context.Background(), repo)
	if err != nil {
		t.Fatalf("worktreeState(dirty) = %v", err)
	}
	if dirty == nil || !*dirty {
		t.Errorf("dirty with an untracked file = %v, want true", dirty)
	}

	plain := t.TempDir()
	commit, dirty, err = deps.worktreeState(context.Background(), plain)
	if err != nil {
		t.Fatalf("worktreeState(plain) = %v, want absence", err)
	}
	if commit != "" || dirty != nil {
		t.Errorf("plain folder state = %q/%v, want absent commit and dirty", commit, dirty)
	}

	commit, dirty, err = deps.worktreeState(context.Background(), "")
	if err != nil || commit != "" || dirty != nil {
		t.Errorf("empty worktree state = %q/%v/%v, want absent and no error", commit, dirty, err)
	}
}

type failingHeadInspector struct {
	port.RepositoryInspector
	err error
}

func (f failingHeadInspector) HeadCommit(context.Context, string) (string, error) {
	return "", f.err
}

// §9: an inspector failure other than a folder without Git is never reported
// as absence.
func TestCodeStateWorktreeInspectorFailureIsNotAbsence(t *testing.T) {
	refusal := errors.New("git refused")
	deps := Dependencies{Inspector: failingHeadInspector{err: refusal}}
	_, _, err := deps.worktreeState(context.Background(), t.TempDir())
	if !errors.Is(err, refusal) {
		t.Errorf("worktreeState = %v, want the inspector failure", err)
	}
}
