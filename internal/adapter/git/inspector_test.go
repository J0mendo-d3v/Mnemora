package git

import (
	"context"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// gitEnv is the environment tests use to run Git themselves: a local user and
// no dependency on the developer's global configuration.
func gitEnv() []string {
	return append(os.Environ(),
		"GIT_CONFIG_GLOBAL="+os.DevNull,
		"GIT_CONFIG_NOSYSTEM=1",
		"GIT_AUTHOR_NAME=Test",
		"GIT_AUTHOR_EMAIL=test@example.com",
		"GIT_COMMITTER_NAME=Test",
		"GIT_COMMITTER_EMAIL=test@example.com",
		"LC_ALL=C",
	)
}

func runGit(t *testing.T, dir string, args ...string) string {
	t.Helper()
	cmd := exec.Command("git", args...)
	cmd.Dir = dir
	cmd.Env = gitEnv()
	out, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("git %v in %s: %v\n%s", args, dir, err, out)
	}
	return strings.TrimSpace(string(out))
}

// initRepo creates a real repository with a local user configured for the
// test only.
func initRepo(t *testing.T, dir string) string {
	t.Helper()
	if err := os.MkdirAll(dir, 0o755); err != nil {
		t.Fatalf("mkdir %s: %v", dir, err)
	}
	runGit(t, dir, "init", "-q", "-b", "main")
	runGit(t, dir, "config", "--local", "user.name", "Test")
	runGit(t, dir, "config", "--local", "user.email", "test@example.com")
	if err := os.WriteFile(filepath.Join(dir, "file.txt"), []byte("content\n"), 0o600); err != nil {
		t.Fatalf("write file: %v", err)
	}
	runGit(t, dir, "add", "file.txt")
	runGit(t, dir, "commit", "-q", "-m", "initial")
	return dir
}

func realPath(t *testing.T, path string) string {
	t.Helper()
	resolved, err := filepath.EvalSymlinks(path)
	if err != nil {
		t.Fatalf("eval symlinks %s: %v", path, err)
	}
	return filepath.Clean(resolved)
}

func newTestInspector(t *testing.T) *Inspector {
	t.Helper()
	inspector, err := NewInspector(10 * time.Second)
	if err != nil {
		t.Fatalf("NewInspector: %v", err)
	}
	return inspector
}

func TestCommonDirAndWorktreeRoots(t *testing.T) {
	base := t.TempDir()
	repo := initRepo(t, filepath.Join(base, "repo"))
	sub := filepath.Join(repo, "sub", "dir")
	if err := os.MkdirAll(sub, 0o755); err != nil {
		t.Fatal(err)
	}
	worktree := filepath.Join(base, "worktree")
	runGit(t, repo, "worktree", "add", "-q", worktree, "-b", "other")

	inspector := newTestInspector(t)
	ctx := context.Background()
	wantCommon := realPath(t, filepath.Join(repo, ".git"))
	wantMain := realPath(t, repo)

	for _, tc := range []struct {
		name string
		path string
		root string
	}{
		{"main root", repo, wantMain},
		{"subdirectory", sub, wantMain},
		{"worktree", worktree, realPath(t, worktree)},
	} {
		t.Run(tc.name, func(t *testing.T) {
			common, err := inspector.CommonDir(ctx, tc.path)
			if err != nil {
				t.Fatalf("CommonDir = %v", err)
			}
			if common != wantCommon {
				t.Errorf("CommonDir = %q, want %q", common, wantCommon)
			}
			root, err := inspector.WorktreeRoot(ctx, tc.path)
			if err != nil {
				t.Fatalf("WorktreeRoot = %v", err)
			}
			if root != tc.root {
				t.Errorf("WorktreeRoot = %q, want %q", root, tc.root)
			}
			main, err := inspector.MainWorktreeRoot(ctx, tc.path)
			if err != nil {
				t.Fatalf("MainWorktreeRoot = %v", err)
			}
			if main != wantMain {
				t.Errorf("MainWorktreeRoot = %q, want %q", main, wantMain)
			}
		})
	}
}

func TestBareRepositoryHasNoWorktree(t *testing.T) {
	bare := filepath.Join(t.TempDir(), "bare.git")
	runGit(t, t.TempDir(), "init", "-q", "--bare", bare)

	inspector := newTestInspector(t)
	ctx := context.Background()
	common, err := inspector.CommonDir(ctx, bare)
	if err != nil {
		t.Fatalf("CommonDir = %v", err)
	}
	if common != realPath(t, bare) {
		t.Errorf("CommonDir = %q, want %q", common, realPath(t, bare))
	}
	if _, err := inspector.WorktreeRoot(ctx, bare); !domain.IsCode(err, domain.CodeNotFound) {
		t.Errorf("WorktreeRoot = %v, want not_found", err)
	}
	if _, err := inspector.MainWorktreeRoot(ctx, bare); !domain.IsCode(err, domain.CodeNotFound) {
		t.Errorf("MainWorktreeRoot = %v, want not_found", err)
	}
}

func TestNotARepositoryIsNotFound(t *testing.T) {
	base := t.TempDir()
	plain := filepath.Join(base, "plain")
	if err := os.MkdirAll(filepath.Join(plain, "nested"), 0o755); err != nil {
		t.Fatal(err)
	}
	inspector := newTestInspector(t)
	ctx := context.Background()

	for _, path := range []string{plain, filepath.Join(plain, "nested"), filepath.Join(base, "missing")} {
		if _, err := inspector.CommonDir(ctx, path); !domain.IsCode(err, domain.CodeNotFound) {
			t.Errorf("CommonDir(%s) = %v, want not_found", path, err)
		}
		if _, err := inspector.WorktreeRoot(ctx, path); !domain.IsCode(err, domain.CodeNotFound) {
			t.Errorf("WorktreeRoot(%s) = %v, want not_found", path, err)
		}
		if _, err := inspector.MainWorktreeRoot(ctx, path); !domain.IsCode(err, domain.CodeNotFound) {
			t.Errorf("MainWorktreeRoot(%s) = %v, want not_found", path, err)
		}
		if _, err := inspector.RemoteHint(ctx, path); !domain.IsCode(err, domain.CodeNotFound) {
			t.Errorf("RemoteHint(%s) = %v, want not_found", path, err)
		}
	}
}

func TestPathsAreResolvedAndNeverOptions(t *testing.T) {
	base := t.TempDir()
	repo := initRepo(t, filepath.Join(base, "repo"))
	sub := filepath.Join(repo, "sub")
	if err := os.MkdirAll(sub, 0o755); err != nil {
		t.Fatal(err)
	}
	link := filepath.Join(base, "link")
	if err := os.Symlink(repo, link); err != nil {
		t.Skipf("symlinks unavailable: %v", err)
	}
	// A folder whose name starts with a dash must never be read as an option.
	dashRepo := initRepo(t, filepath.Join(base, "-dash-repo"))

	inspector := newTestInspector(t)
	ctx := context.Background()
	common, err := inspector.CommonDir(ctx, filepath.Join(link, "sub", ".."))
	if err != nil {
		t.Fatalf("CommonDir through symlink = %v", err)
	}
	if want := realPath(t, filepath.Join(repo, ".git")); common != want {
		t.Errorf("CommonDir = %q, want %q", common, want)
	}
	root, err := inspector.WorktreeRoot(ctx, link)
	if err != nil {
		t.Fatalf("WorktreeRoot through symlink = %v", err)
	}
	if want := realPath(t, repo); root != want {
		t.Errorf("WorktreeRoot = %q, want %q", root, want)
	}
	dashCommon, err := inspector.CommonDir(ctx, dashRepo)
	if err != nil {
		t.Fatalf("CommonDir of dash folder = %v", err)
	}
	if want := realPath(t, filepath.Join(dashRepo, ".git")); dashCommon != want {
		t.Errorf("CommonDir of dash folder = %q, want %q", dashCommon, want)
	}
}

// writeFakeGit creates an executable stand-in for git that runs script.
func writeFakeGit(t *testing.T, script string) string {
	t.Helper()
	path := filepath.Join(t.TempDir(), "git")
	if err := os.WriteFile(path, []byte("#!/bin/sh\n"+script), 0o755); err != nil {
		t.Fatal(err)
	}
	return path
}

func TestFailuresOtherThanNotARepositoryAreDistinct(t *testing.T) {
	ctx := context.Background()
	dir := t.TempDir()

	t.Run("git missing", func(t *testing.T) {
		inspector := &Inspector{gitPath: filepath.Join(dir, "no-such-git"), timeout: time.Second}
		_, err := inspector.CommonDir(ctx, dir)
		if err == nil {
			t.Fatal("CommonDir with missing git succeeded")
		}
		if domain.IsCode(err, domain.CodeNotFound) {
			t.Fatalf("missing git reported as not_found: %v", err)
		}
	})

	t.Run("timeout", func(t *testing.T) {
		fake := writeFakeGit(t, "sleep 5\n")
		inspector := &Inspector{gitPath: fake, timeout: 100 * time.Millisecond}
		_, err := inspector.CommonDir(ctx, dir)
		if err == nil {
			t.Fatal("CommonDir with hanging git succeeded")
		}
		if domain.IsCode(err, domain.CodeNotFound) {
			t.Fatalf("timeout reported as not_found: %v", err)
		}
		if !errors.Is(err, context.DeadlineExceeded) {
			t.Errorf("err = %v, want it to wrap context.DeadlineExceeded", err)
		}
	})

	t.Run("cancelled context", func(t *testing.T) {
		fake := writeFakeGit(t, "sleep 5\n")
		inspector := &Inspector{gitPath: fake, timeout: time.Second}
		cancelled, cancel := context.WithCancel(ctx)
		cancel()
		_, err := inspector.CommonDir(cancelled, dir)
		if err == nil || domain.IsCode(err, domain.CodeNotFound) {
			t.Fatalf("cancelled CommonDir = %v, want a non-not_found error", err)
		}
	})

	for _, tc := range []struct {
		name   string
		stderr string
	}{
		{"permission denied", "fatal: cannot change to '/x': Permission denied"},
		{"dubious ownership", "fatal: detected dubious ownership in repository at '/x'"},
		{"unexpected failure", "fatal: something else went wrong"},
		{"exit 128 with no message", ""},
	} {
		t.Run(tc.name, func(t *testing.T) {
			fake := writeFakeGit(t, "echo \""+tc.stderr+"\" >&2\nexit 128\n")
			inspector := &Inspector{gitPath: fake, timeout: time.Second}
			_, err := inspector.CommonDir(ctx, dir)
			if err == nil {
				t.Fatal("CommonDir succeeded")
			}
			if domain.IsCode(err, domain.CodeNotFound) {
				t.Fatalf("%s reported as not_found: %v", tc.name, err)
			}
		})
	}
}

func TestControlledEnvironmentAndArguments(t *testing.T) {
	base := t.TempDir()
	other := initRepo(t, filepath.Join(base, "other"))
	dir := filepath.Join(base, "work")
	if err := os.MkdirAll(dir, 0o755); err != nil {
		t.Fatal(err)
	}

	// Variables an untrusted caller could set to redirect Git elsewhere.
	t.Setenv("GIT_DIR", filepath.Join(other, ".git"))
	t.Setenv("GIT_WORK_TREE", other)
	t.Setenv("GIT_INDEX_FILE", filepath.Join(other, "index"))
	t.Setenv("GIT_CONFIG_COUNT", "1")
	t.Setenv("GIT_CONFIG_KEY_0", "core.pager")
	t.Setenv("GIT_CONFIG_VALUE_0", "touch should-not-run")

	out := t.TempDir()
	argsFile := filepath.Join(out, "args.txt")
	envFile := filepath.Join(out, "env.txt")
	fake := writeFakeGit(t, "printf '%s\\n' \"$@\" > "+argsFile+"\nenv > "+envFile+"\nexit 128\n")
	inspector := &Inspector{gitPath: fake, timeout: time.Second}
	if _, err := inspector.CommonDir(context.Background(), dir); err == nil {
		t.Fatal("CommonDir with failing fake git succeeded")
	}

	rawArgs, err := os.ReadFile(argsFile)
	if err != nil {
		t.Fatal(err)
	}
	args := strings.Split(strings.TrimSpace(string(rawArgs)), "\n")
	if len(args) == 0 || args[0] != "--no-pager" {
		t.Errorf("args = %v, want --no-pager first", args)
	}
	joined := " " + strings.Join(args, " ") + " "
	for _, want := range []string{
		" -C " + dir + " ",
		"-c core.fsmonitor=false",
		"-c core.hooksPath=" + os.DevNull,
		"-c protocol.allow=never",
		"rev-parse",
	} {
		if !strings.Contains(joined, want) {
			t.Errorf("args = %v, missing %q", args, want)
		}
	}

	rawEnv, err := os.ReadFile(envFile)
	if err != nil {
		t.Fatal(err)
	}
	env := "\n" + string(rawEnv) + "\n"
	for _, forbidden := range []string{"\nGIT_DIR=", "\nGIT_WORK_TREE=", "\nGIT_INDEX_FILE=", "\nGIT_CONFIG_COUNT=", "\nGIT_CONFIG_KEY_0="} {
		if strings.Contains(env, forbidden) {
			t.Errorf("git inherited %s", strings.TrimSpace(forbidden))
		}
	}
	for _, want := range []string{
		"\nGIT_TERMINAL_PROMPT=0\n",
		"\nGIT_OPTIONAL_LOCKS=0\n",
		"\nLC_ALL=C\n",
		"\nGIT_CONFIG_NOSYSTEM=1\n",
		"\nGIT_CONFIG_GLOBAL=" + os.DevNull + "\n",
		"\nGIT_DISCOVERY_ACROSS_FILESYSTEM=0\n",
	} {
		if !strings.Contains(env, want) {
			t.Errorf("git environment missing %s", strings.TrimSpace(want))
		}
	}
}

func TestUntrustedRepositoryConfigRunsNothing(t *testing.T) {
	base := t.TempDir()
	repo := initRepo(t, filepath.Join(base, "repo"))
	marker := filepath.Join(base, "marker")
	runGit(t, repo, "config", "--local", "core.fsmonitor", "touch "+marker)
	runGit(t, repo, "config", "--local", "core.pager", "touch "+marker)
	runGit(t, repo, "config", "--local", "core.sshCommand", "touch "+marker)
	runGit(t, repo, "config", "--local", "core.hooksPath", base)
	runGit(t, repo, "config", "--local", "alias.status", "!touch "+marker)

	// A remote defined only in an included file is ignored: includes are not
	// read, so a repository cannot point Git at other configuration.
	included := filepath.Join(base, "extra.cfg")
	if err := os.WriteFile(included, []byte("[remote \"origin\"]\n\turl = https://github.com/org/included.git\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	runGit(t, repo, "config", "--local", "include.path", included)

	inspector := newTestInspector(t)
	ctx := context.Background()
	if _, err := inspector.CommonDir(ctx, repo); err != nil {
		t.Fatalf("CommonDir = %v", err)
	}
	if _, err := inspector.WorktreeRoot(ctx, repo); err != nil {
		t.Fatalf("WorktreeRoot = %v", err)
	}
	if _, err := inspector.MainWorktreeRoot(ctx, repo); err != nil {
		t.Fatalf("MainWorktreeRoot = %v", err)
	}
	hint, err := inspector.RemoteHint(ctx, repo)
	if err != nil {
		t.Fatalf("RemoteHint = %v", err)
	}
	if hint != "" {
		t.Errorf("RemoteHint = %q, want empty: includes must not be read", hint)
	}
	if _, err := os.Stat(marker); !os.IsNotExist(err) {
		t.Fatalf("repository configuration ran a command (marker exists: %v)", err)
	}
}

func TestRemoteHintNormalisation(t *testing.T) {
	repo := initRepo(t, filepath.Join(t.TempDir(), "repo"))
	inspector := newTestInspector(t)
	ctx := context.Background()

	cases := []struct {
		name string
		url  string
		want string
	}{
		{"https with credentials", "https://user:supersecret@GitHub.com/Org/Repo.git", "github.com/org/repo"},
		{"https with token only", "https://token@github.com/Org/Repo", "github.com/org/repo"},
		{"http", "http://github.com/Org/Repo.git", "github.com/org/repo"},
		{"https default port", "https://github.com:443/Org/Repo.git", "github.com/org/repo"},
		{"https custom port", "https://github.com:8443/Org/Repo.git", "github.com:8443/org/repo"},
		{"query dropped", "https://github.com/Org/Repo.git?token=supersecret", "github.com/org/repo"},
		{"fragment dropped", "https://user:supersecret@github.com/Org/Repo.git#frag", "github.com/org/repo"},
		{"trailing slash", "https://github.com/Org/Repo/", "github.com/org/repo"},
		{"upper case suffix", "https://github.com/Org/Repo.GIT", "github.com/org/repo"},
		{"ssh", "ssh://git@github.com/Org/Repo.git", "github.com/org/repo"},
		{"ssh default port", "ssh://git@github.com:22/Org/Repo.git", "github.com/org/repo"},
		{"ssh custom port", "ssh://git@github.com:2222/Org/Repo.git", "github.com:2222/org/repo"},
		{"scp like with .git", "git@github.com:Org/Repo.git", "github.com/org/repo"},
		{"scp like without .git", "git@github.com:Org/Repo", "github.com/org/repo"},
		{"scp like mixed case host", "git@GitHub.com:Org/Repo.git", "github.com/org/repo"},
		{"scp like with password", "user:supersecret@github.com:Org/Repo.git", "github.com/org/repo"},
		{"local absolute path", "/srv/git/repo", ""},
		{"local relative path", "../repo", ""},
		{"file url", "file:///srv/git/repo", ""},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			runGit(t, repo, "config", "--local", "remote.origin.url", tc.url)
			hint, err := inspector.RemoteHint(ctx, repo)
			if err != nil {
				t.Fatalf("RemoteHint = %v", err)
			}
			if hint != tc.want {
				t.Errorf("RemoteHint(%q) = %q, want %q", tc.url, hint, tc.want)
			}
			if strings.Contains(hint, "supersecret") || strings.Contains(hint, "token") {
				t.Errorf("RemoteHint(%q) leaked a credential: %q", tc.url, hint)
			}
		})
	}

	t.Run("no remote", func(t *testing.T) {
		fresh := initRepo(t, filepath.Join(t.TempDir(), "fresh"))
		hint, err := inspector.RemoteHint(ctx, fresh)
		if err != nil || hint != "" {
			t.Fatalf("RemoteHint = %q, %v; want empty, nil", hint, err)
		}
	})

	t.Run("only origin is the hint", func(t *testing.T) {
		other := initRepo(t, filepath.Join(t.TempDir(), "other"))
		runGit(t, other, "remote", "add", "upstream", "https://github.com/org/upstream.git")
		hint, err := inspector.RemoteHint(ctx, other)
		if err != nil || hint != "" {
			t.Fatalf("RemoteHint = %q, %v; want empty, nil without origin", hint, err)
		}
	})
}

func TestRemoteHintErrorsNeverCarryCredentials(t *testing.T) {
	repo := initRepo(t, filepath.Join(t.TempDir(), "repo"))
	inspector := newTestInspector(t)
	ctx := context.Background()

	for _, url := range []string{
		"https://user:supersecret@[::1/repo",
		"https://user:supersecret@host:notaport/repo",
	} {
		t.Run(url, func(t *testing.T) {
			runGit(t, repo, "config", "--local", "remote.origin.url", url)
			hint, err := inspector.RemoteHint(ctx, repo)
			if err == nil {
				t.Fatalf("RemoteHint(%q) = %q, want an error", url, hint)
			}
			if domain.IsCode(err, domain.CodeNotFound) {
				t.Errorf("unparsable remote reported as not_found: %v", err)
			}
			if strings.Contains(err.Error(), "supersecret") || strings.Contains(err.Error(), "user:") {
				t.Errorf("error leaked the remote: %v", err)
			}
		})
	}

	t.Run("git stderr is not copied into the error", func(t *testing.T) {
		fake := writeFakeGit(t, "echo \"fatal: cannot access https://user:supersecret@host/repo\" >&2\nexit 128\n")
		bad := &Inspector{gitPath: fake, timeout: time.Second}
		_, err := bad.CommonDir(ctx, t.TempDir())
		if err == nil {
			t.Fatal("CommonDir succeeded")
		}
		if strings.Contains(err.Error(), "supersecret") {
			t.Errorf("error leaked git stderr: %v", err)
		}
	})
}

// A worktree whose main repository was moved or deleted prints "not a git
// repository: <gitdir>" or "gitfile does not point to a valid repository".
// That is a broken repository, not a folder without Git, and must never become
// not_found or the folder would be registered as a new project by mistake.
func TestBrokenRepositoryIsNotReportedAsPlainFolder(t *testing.T) {
	base := t.TempDir()
	repo := initRepo(t, filepath.Join(base, "repo"))
	worktree := filepath.Join(base, "worktree")
	runGit(t, repo, "worktree", "add", "-q", worktree, "-b", "other")
	if err := os.RemoveAll(repo); err != nil {
		t.Fatalf("remove main repository: %v", err)
	}

	inspector := newTestInspector(t)
	ctx := context.Background()
	for _, call := range []struct {
		name string
		fn   func(context.Context, string) (string, error)
	}{
		{"CommonDir", inspector.CommonDir},
		{"WorktreeRoot", inspector.WorktreeRoot},
		{"MainWorktreeRoot", inspector.MainWorktreeRoot},
		{"RemoteHint", inspector.RemoteHint},
	} {
		t.Run(call.name+" of broken worktree", func(t *testing.T) {
			_, err := call.fn(ctx, worktree)
			if err == nil {
				t.Fatal("call succeeded on a broken worktree")
			}
			if domain.IsCode(err, domain.CodeNotFound) {
				t.Fatalf("broken worktree reported as not_found: %v", err)
			}
		})
	}

	// A folder with a .git entry Git cannot use is not a folder without Git.
	fake := filepath.Join(base, "fake")
	if err := os.MkdirAll(filepath.Join(fake, ".git"), 0o755); err != nil {
		t.Fatal(err)
	}
	for _, call := range []struct {
		name string
		fn   func(context.Context, string) (string, error)
	}{
		{"CommonDir", inspector.CommonDir},
		{"WorktreeRoot", inspector.WorktreeRoot},
		{"MainWorktreeRoot", inspector.MainWorktreeRoot},
		{"RemoteHint", inspector.RemoteHint},
	} {
		t.Run(call.name+" of empty .git directory", func(t *testing.T) {
			_, err := call.fn(ctx, fake)
			if err == nil {
				t.Fatal("call succeeded on an unusable .git directory")
			}
			if domain.IsCode(err, domain.CodeNotFound) {
				t.Fatalf("unusable .git directory reported as not_found: %v", err)
			}
		})
	}

	// A plain folder with no .git entry anywhere above it is still not a
	// repository.
	plain := filepath.Join(base, "plain")
	if err := os.MkdirAll(filepath.Join(plain, "nested"), 0o755); err != nil {
		t.Fatal(err)
	}
	if _, err := inspector.CommonDir(ctx, filepath.Join(plain, "nested")); !domain.IsCode(err, domain.CodeNotFound) {
		t.Errorf("plain nested folder = %v, want not_found", err)
	}
}

func TestSubmoduleReturnsWorkingFolderAndOwnCommonDir(t *testing.T) {
	base := t.TempDir()
	child := initRepo(t, filepath.Join(base, "child"))
	parent := initRepo(t, filepath.Join(base, "parent"))
	runGit(t, parent, "-c", "protocol.file.allow=always", "submodule", "add", "-q", child, "sub")
	sub := filepath.Join(parent, "sub")
	runGit(t, sub, "remote", "set-url", "origin", "https://github.com/Org/Child.git")

	inspector := newTestInspector(t)
	ctx := context.Background()
	common, err := inspector.CommonDir(ctx, sub)
	if err != nil {
		t.Fatalf("CommonDir = %v", err)
	}
	wantCommon := realPath(t, filepath.Join(parent, ".git", "modules", "sub"))
	if common != wantCommon {
		t.Errorf("CommonDir = %q, want %q", common, wantCommon)
	}
	root, err := inspector.WorktreeRoot(ctx, sub)
	if err != nil {
		t.Fatalf("WorktreeRoot = %v", err)
	}
	if root != realPath(t, sub) {
		t.Errorf("WorktreeRoot = %q, want the submodule working folder %q", root, realPath(t, sub))
	}
	main, err := inspector.MainWorktreeRoot(ctx, sub)
	if err != nil {
		t.Fatalf("MainWorktreeRoot = %v", err)
	}
	if main != realPath(t, sub) {
		t.Errorf("MainWorktreeRoot = %q, want the submodule working folder %q", main, realPath(t, sub))
	}
	if strings.Contains(main, string(filepath.Separator)+".git"+string(filepath.Separator)) {
		t.Errorf("MainWorktreeRoot = %q, want a real working folder, not one inside .git/modules", main)
	}
	hint, err := inspector.RemoteHint(ctx, sub)
	if err != nil {
		t.Fatalf("RemoteHint = %v", err)
	}
	if hint != "github.com/org/child" {
		t.Errorf("RemoteHint = %q, want normalised hint of the submodule origin", hint)
	}
}

// §9: the informative commit and the uncommitted-changes flag are read through
// the inspector from the worktree; a folder that is not a repository is
// not_found, and a repository with no commit yet has no commit.
func TestHeadCommitAndWorktreeDirty(t *testing.T) {
	base := t.TempDir()
	repo := initRepo(t, filepath.Join(base, "repo"))
	inspector := newTestInspector(t)
	ctx := context.Background()
	wantHead := runGit(t, repo, "rev-parse", "HEAD")

	commit, err := inspector.HeadCommit(ctx, repo)
	if err != nil {
		t.Fatalf("HeadCommit = %v", err)
	}
	if commit != wantHead {
		t.Errorf("HeadCommit = %q, want %q", commit, wantHead)
	}
	dirty, err := inspector.WorktreeDirty(ctx, repo)
	if err != nil {
		t.Fatalf("WorktreeDirty(clean) = %v", err)
	}
	if dirty {
		t.Error("WorktreeDirty(clean) = true, want false")
	}

	if err := os.WriteFile(filepath.Join(repo, "file.txt"), []byte("changed\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	dirty, err = inspector.WorktreeDirty(ctx, repo)
	if err != nil {
		t.Fatalf("WorktreeDirty(modified) = %v", err)
	}
	if !dirty {
		t.Error("WorktreeDirty(modified) = false, want true")
	}

	if err := os.WriteFile(filepath.Join(repo, "new.txt"), []byte("new\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	dirty, err = inspector.WorktreeDirty(ctx, repo)
	if err != nil || !dirty {
		t.Errorf("WorktreeDirty(untracked) = %v, %v, want true", dirty, err)
	}

	// A worktree of the repository reads its own HEAD and its own status.
	worktree := filepath.Join(base, "worktree")
	runGit(t, repo, "worktree", "add", "-q", worktree, "-b", "other")
	wtCommit, err := inspector.HeadCommit(ctx, worktree)
	if err != nil {
		t.Fatalf("HeadCommit(worktree) = %v", err)
	}
	if wtCommit != wantHead {
		t.Errorf("HeadCommit(worktree) = %q, want %q", wtCommit, wantHead)
	}

	plain := t.TempDir()
	if _, err := inspector.HeadCommit(ctx, plain); !domain.IsCode(err, domain.CodeNotFound) {
		t.Errorf("HeadCommit(plain) = %v, want not_found", err)
	}
	if _, err := inspector.WorktreeDirty(ctx, plain); !domain.IsCode(err, domain.CodeNotFound) {
		t.Errorf("WorktreeDirty(plain) = %v, want not_found", err)
	}

	// An empty repository has a worktree root but no commit yet.
	fresh := filepath.Join(base, "fresh")
	if err := os.MkdirAll(fresh, 0o755); err != nil {
		t.Fatal(err)
	}
	runGit(t, fresh, "init", "-q", "-b", "main")
	commit, err = inspector.HeadCommit(ctx, fresh)
	if err != nil {
		t.Fatalf("HeadCommit(unborn) = %v", err)
	}
	if commit != "" {
		t.Errorf("HeadCommit(unborn) = %q, want no commit", commit)
	}
}
