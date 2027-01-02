// Package git implements port.RepositoryInspector with the local git binary.
// Repositories are treated as untrusted input: Git runs with argument lists,
// a controlled environment and read-only commands that never run hooks,
// fsmonitor or a pager.
package git

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

const defaultTimeout = 10 * time.Second

// Inspector asks the local git binary about a path. It keeps no state, so
// several use cases may share one value.
type Inspector struct {
	gitPath string
	timeout time.Duration
}

// NewInspector locates git and fixes the per-command timeout. A missing git
// binary is reported here, never as "not a repository".
func NewInspector(timeout time.Duration) (*Inspector, error) {
	path, err := exec.LookPath("git")
	if err != nil {
		return nil, fmt.Errorf("adapter/git: git binary not found: %w", err)
	}
	if timeout <= 0 {
		timeout = defaultTimeout
	}
	return &Inspector{gitPath: path, timeout: timeout}, nil
}

// CommonDir returns the absolute, symlink-resolved Git common directory of the
// repository containing path (§8), or not_found when path is not a repository.
func (i *Inspector) CommonDir(ctx context.Context, path string) (string, error) {
	dir, err := resolvePath(path)
	if err != nil {
		return "", err
	}
	out, err := i.output(ctx, dir, "rev-parse", "--path-format=absolute", "--git-common-dir")
	if err != nil {
		return "", err
	}
	return canonicalPath(out)
}

// WorktreeRoot returns the absolute root of the worktree containing path, or
// not_found when path is not inside a Git worktree.
func (i *Inspector) WorktreeRoot(ctx context.Context, path string) (string, error) {
	dir, err := resolvePath(path)
	if err != nil {
		return "", err
	}
	out, err := i.output(ctx, dir, "rev-parse", "--path-format=absolute", "--show-toplevel")
	if err != nil {
		return "", err
	}
	return canonicalPath(out)
}

// MainWorktreeRoot returns the main worktree of the repository containing
// path. A bare repository has none; that is not_found, which callers treat as
// "no main worktree known" (§3).
func (i *Inspector) MainWorktreeRoot(ctx context.Context, path string) (string, error) {
	dir, err := resolvePath(path)
	if err != nil {
		return "", err
	}
	out, err := i.output(ctx, dir, "worktree", "list", "--porcelain")
	if err != nil {
		return "", err
	}
	main, bare := parseFirstWorktree(out)
	if bare || main == "" {
		return "", domain.NewError(domain.CodeNotFound, "path", nil)
	}
	// A submodule stores its own git dir inside the parent's .git/modules and
	// its core.worktree is relative, so worktree list reports the git dir as
	// the main worktree. The real working folder comes from the worktree root.
	common, commonErr := i.CommonDir(ctx, dir)
	if commonErr == nil {
		if resolved, err := canonicalPath(main); err == nil && resolved == common {
			return i.WorktreeRoot(ctx, dir)
		}
	}
	// A torn main worktree has no root to return.
	if _, err := os.Stat(main); err != nil {
		return "", domain.NewError(domain.CodeNotFound, "path", nil)
	}
	return canonicalPath(main)
}

// RemoteHint returns the normalised origin hint of the repository at path,
// empty when there is no origin or it is a local path. Includes are not read,
// so a repository cannot point Git at other configuration.
func (i *Inspector) RemoteHint(ctx context.Context, path string) (string, error) {
	dir, err := resolvePath(path)
	if err != nil {
		return "", err
	}
	raw, err := i.configGet(ctx, dir, "remote.origin.url")
	if err != nil {
		return "", err
	}
	if raw == "" {
		return "", nil
	}
	return normalizeRemote(raw)
}

// HeadCommit returns the commit at HEAD of the worktree containing path (§9).
// A repository with no commit yet (unborn HEAD) has no commit: an empty string
// without error. A folder that is not inside a Git worktree is not_found.
func (i *Inspector) HeadCommit(ctx context.Context, path string) (string, error) {
	dir, err := resolvePath(path)
	if err != nil {
		return "", err
	}
	stdout, stderr, err := i.run(ctx, dir, "rev-parse", "--verify", "--quiet", "HEAD")
	if err != nil {
		var exit *exec.ExitError
		// Exit 1 with no stderr is an unborn branch: no commit yet. Inside a
		// worktree only; a folder outside one exits 128 with the discovery
		// message, which classify maps to not_found.
		if errors.As(err, &exit) && exit.ExitCode() == 1 && strings.TrimSpace(stderr) == "" {
			if _, rootErr := i.WorktreeRoot(ctx, dir); rootErr != nil {
				return "", rootErr
			}
			return "", nil
		}
		return "", i.classify(dir, stderr, err)
	}
	return strings.TrimSpace(stdout), nil
}

// WorktreeDirty reports whether the worktree containing path has uncommitted
// changes, tracked or untracked (§9). A folder that is not inside a Git
// worktree is not_found.
func (i *Inspector) WorktreeDirty(ctx context.Context, path string) (bool, error) {
	dir, err := resolvePath(path)
	if err != nil {
		return false, err
	}
	stdout, stderr, err := i.run(ctx, dir, "status", "--porcelain", "--untracked-files=normal")
	if err != nil {
		return false, i.classify(dir, stderr, err)
	}
	return strings.TrimSpace(stdout) != "", nil
}

// configGet reads a single local key. Git exits 1 with no output when the key
// is absent, which is not an error here.
func (i *Inspector) configGet(ctx context.Context, dir string, key string) (string, error) {
	stdout, stderr, err := i.run(ctx, dir, "config", "--local", "--no-includes", "--get", key)
	if err != nil {
		var exit *exec.ExitError
		if errors.As(err, &exit) && exit.ExitCode() == 1 && strings.TrimSpace(stderr) == "" {
			return "", nil
		}
		return "", i.classify(dir, stderr, err)
	}
	return strings.TrimSpace(stdout), nil
}

func (i *Inspector) output(ctx context.Context, dir string, args ...string) (string, error) {
	stdout, stderr, err := i.run(ctx, dir, args...)
	if err != nil {
		return "", i.classify(dir, stderr, err)
	}
	out := strings.TrimSpace(stdout)
	if out == "" {
		return "", domain.NewError(domain.CodeNotFound, "path", nil)
	}
	return out, nil
}

// run executes one read-only Git command in dir. The environment is rebuilt
// instead of inherited so GIT_DIR, GIT_WORK_TREE, GIT_CONFIG_* and similar
// variables cannot redirect Git, and repository configuration cannot open a
// pager, start fsmonitor, run hooks or reach the network.
func (i *Inspector) run(ctx context.Context, dir string, args ...string) (string, string, error) {
	runCtx, cancel := context.WithTimeout(ctx, i.timeout)
	defer cancel()

	full := append([]string{
		"--no-pager",
		"-C", dir,
		"-c", "core.fsmonitor=false",
		"-c", "core.hooksPath=" + os.DevNull,
		"-c", "core.pager=cat",
		"-c", "protocol.allow=never",
	}, args...)
	cmd := exec.CommandContext(runCtx, i.gitPath, full...)
	// A child that keeps the pipes open must not extend a timeout.
	cmd.WaitDelay = 100 * time.Millisecond
	cmd.Env = controlledEnv()
	var stdout, stderr bytes.Buffer
	cmd.Stdout = &stdout
	cmd.Stderr = &stderr
	err := cmd.Run()
	if err != nil {
		// Prefer the context error so a timeout or cancellation is matchable.
		if ctxErr := runCtx.Err(); ctxErr != nil {
			return "", "", ctxErr
		}
	}
	return stdout.String(), stderr.String(), err
}

// classify maps a Git failure to a stable error. Only the absence of a
// repository becomes not_found; a missing binary, a timeout, a refusal by
// ownership or permission and any unexpected failure stay distinct so a folder
// is never registered as a new project by mistake.
func (i *Inspector) classify(dir string, stderr string, err error) error {
	if errors.Is(err, context.DeadlineExceeded) || errors.Is(err, context.Canceled) {
		return fmt.Errorf("adapter/git: %s: %w", dir, err)
	}
	if errors.Is(err, exec.ErrNotFound) {
		return fmt.Errorf("adapter/git: git binary not found: %w", err)
	}
	lower := strings.ToLower(stderr)
	if isNotARepository(lower) {
		// Git prints the discovery message both for a folder with no
		// repository and for a broken one (a worktree or submodule whose git
		// dir is gone prints "not a git repository: <gitdir>"). Only a folder
		// with no .git entry in itself or any parent is truly not a
		// repository; anything else is a broken repository and stays a
		// distinct failure.
		if hasGitEntry(dir) {
			return fmt.Errorf("adapter/git: broken repository in %s: %w", dir, err)
		}
		return domain.NewError(domain.CodeNotFound, "path", nil)
	}
	// Git's stderr can echo remote URLs with credentials, so it is not copied
	// into the error; only the failing directory and the exit error survive.
	return fmt.Errorf("adapter/git: git failed in %s: %w", dir, err)
}

// isNotARepository matches the "no repository found" messages Git prints from
// its discovery code. A bare "not a git repository: <gitdir>" is a broken
// repository, not a plain folder, and is deliberately not matched here.
func isNotARepository(stderr string) bool {
	for _, marker := range []string{
		"not a git repository (or any",
		"up to mount point",
		"can only be used inside a git repository",
		"must be run in a work tree",
		"must be performed in a working tree",
		"not a working tree",
	} {
		if strings.Contains(stderr, marker) {
			return true
		}
	}
	return false
}

// hasGitEntry reports whether dir or one of its parents holds a .git entry
// (directory or file). A folder with one belongs to a repository even when
// Git refuses to use it.
func hasGitEntry(dir string) bool {
	for {
		if _, err := os.Lstat(filepath.Join(dir, ".git")); err == nil {
			return true
		}
		parent := filepath.Dir(dir)
		if parent == dir {
			return false
		}
		dir = parent
	}
}

// controlledEnv is the whole environment Git sees: no inherited variable can
// redirect the repository, change configuration, prompt, take locks or change
// the locale used to classify messages.
func controlledEnv() []string {
	env := []string{
		"LC_ALL=C",
		"LANG=C",
		"GIT_TERMINAL_PROMPT=0",
		"GIT_OPTIONAL_LOCKS=0",
		"GIT_CONFIG_NOSYSTEM=1",
		"GIT_CONFIG_GLOBAL=" + os.DevNull,
		"GIT_DISCOVERY_ACROSS_FILESYSTEM=0",
	}
	if path := os.Getenv("PATH"); path != "" {
		env = append(env, "PATH="+path)
	}
	return env
}

// resolvePath turns a caller path into the absolute, symlink-resolved
// directory Git should receive as -C. A path that does not exist is not a
// repository; other resolution failures (for example a permission refusal)
// stay distinct.
func resolvePath(path string) (string, error) {
	if strings.TrimSpace(path) == "" {
		return "", domain.NewError(domain.CodeInvalidInput, "path", nil)
	}
	absolute, err := filepath.Abs(path)
	if err != nil {
		return "", fmt.Errorf("adapter/git: resolve path: %w", err)
	}
	resolved, err := filepath.EvalSymlinks(absolute)
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			return "", domain.NewError(domain.CodeNotFound, "path", nil)
		}
		return "", fmt.Errorf("adapter/git: resolve path: %w", err)
	}
	return filepath.Clean(resolved), nil
}

func canonicalPath(path string) (string, error) {
	resolved, err := filepath.EvalSymlinks(path)
	if err != nil {
		return "", fmt.Errorf("adapter/git: resolve %s: %w", path, err)
	}
	return filepath.Clean(resolved), nil
}

// parseFirstWorktree reads the first block of `git worktree list --porcelain`.
// The main worktree is listed first; a bare repository marks its block.
func parseFirstWorktree(out string) (root string, bare bool) {
	for _, line := range strings.Split(out, "\n") {
		line = strings.TrimRight(line, "\r")
		if strings.TrimSpace(line) == "" {
			break
		}
		switch {
		case strings.HasPrefix(line, "worktree "):
			if root == "" {
				root = strings.TrimPrefix(line, "worktree ")
			}
		case line == "bare":
			bare = true
		}
	}
	return root, bare
}

// normalizeRemote reduces a remote URL to a hint of the form
// "host[:port]/path" without scheme, credentials, user, query, fragment or a
// .git suffix. https, ssh and scp-like forms of the same remote give the same
// hint. Local paths give an empty hint. Errors never carry the URL because it
// may contain credentials.
func normalizeRemote(raw string) (string, error) {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return "", nil
	}
	var host, path string
	if strings.Contains(raw, "://") {
		parsed, err := url.Parse(raw)
		if err != nil {
			// The parse error embeds the raw URL, which may carry credentials.
			return "", errors.New("adapter/git: unparsable remote URL")
		}
		switch parsed.Scheme {
		case "http", "https", "ssh", "git":
		default:
			return "", nil
		}
		host = strings.ToLower(parsed.Hostname())
		if host == "" {
			return "", errors.New("adapter/git: remote URL has no host")
		}
		if port := parsed.Port(); port != "" && !isDefaultPort(parsed.Scheme, port) {
			host = host + ":" + port
		}
		path = parsed.Path
	} else {
		if isLocalPath(raw) {
			return "", nil
		}
		// scp-like form: [user[:password]@]host:path. Anything before the last
		// '@' is userinfo and is dropped, never part of the hint.
		hostPart := raw
		if at := strings.LastIndex(raw, "@"); at >= 0 {
			hostPart = raw[at+1:]
		}
		colon := strings.Index(hostPart, ":")
		if colon < 0 {
			return "", nil
		}
		userHost, rest := hostPart[:colon], hostPart[colon+1:]
		if strings.Contains(userHost, "/") {
			return "", nil
		}
		host = strings.ToLower(userHost)
		if host == "" {
			return "", errors.New("adapter/git: remote has no host")
		}
		path = rest
	}
	path = strings.Trim(path, "/")
	if lower := strings.ToLower(path); strings.HasSuffix(lower, ".git") {
		path = path[:len(path)-4]
	}
	path = strings.ToLower(strings.Trim(path, "/"))
	if path == "" {
		return host, nil
	}
	return host + "/" + path, nil
}

func isLocalPath(raw string) bool {
	return strings.HasPrefix(raw, "/") || strings.HasPrefix(raw, "./") ||
		strings.HasPrefix(raw, "../") || strings.HasPrefix(raw, "~") ||
		filepath.IsAbs(raw)
}

func isDefaultPort(scheme, port string) bool {
	n, err := strconv.Atoi(port)
	if err != nil {
		return false
	}
	switch scheme {
	case "http":
		return n == 80
	case "https":
		return n == 443
	case "ssh":
		return n == 22
	case "git":
		return n == 9418
	}
	return false
}
