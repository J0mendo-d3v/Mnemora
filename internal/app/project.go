package app

import (
	"context"
	"errors"
	"io/fs"
	"path/filepath"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// ResolvedPath is what Git tells us about a folder: whether it is inside a
// repository, its common directory and main worktree root, and the hint of its
// remote. For a folder without Git only Path is set.
type ResolvedPath struct {
	Path         string
	CommonDir    string
	MainWorktree string
	RemoteHint   string
}

// Kind reports how the folder is identified: by its Git common directory when
// it belongs to a repository, by its absolute path otherwise (§8).
func (r ResolvedPath) Kind() port.ProjectKind {
	if r.CommonDir != "" {
		return port.ProjectKindGit
	}
	return port.ProjectKindPath
}

// Inspect resolves a folder into the facts a project location is built from.
// It never mutates the repository. Any failure other than "not a repository"
// (Git missing, a timeout, a permission or ownership refusal) is returned
// as-is: it must never be mistaken for a folder without Git, or the folder
// would be registered as a new project by mistake.
func Inspect(ctx context.Context, inspector port.RepositoryInspector, path string) (ResolvedPath, error) {
	if path == "" {
		return ResolvedPath{}, domain.NewError(domain.CodeInvalidInput, "path", nil)
	}
	absolute, err := filepath.Abs(path)
	if err != nil {
		return ResolvedPath{}, domain.NewError(domain.CodeInvalidInput, "path", nil)
	}
	absolute = filepath.Clean(absolute)
	resolved, err := filepath.EvalSymlinks(absolute)
	if err != nil {
		if errors.Is(err, fs.ErrNotExist) {
			return ResolvedPath{}, domain.NewError(domain.CodeNotFound, "path", nil)
		}
		return ResolvedPath{}, err
	}
	clean := filepath.Clean(resolved)

	common, err := inspector.CommonDir(ctx, clean)
	if err != nil {
		if domain.IsCode(err, domain.CodeNotFound) {
			return ResolvedPath{Path: clean}, nil
		}
		return ResolvedPath{}, err
	}
	out := ResolvedPath{Path: clean, CommonDir: common}
	main, err := inspector.MainWorktreeRoot(ctx, clean)
	switch {
	case err == nil:
		out.MainWorktree = main
		// The location of a Git project is the main worktree root when it is
		// known (§3); otherwise the worktree we are in.
		out.Path = main
	case domain.IsCode(err, domain.CodeNotFound):
		root, rootErr := inspector.WorktreeRoot(ctx, clean)
		if rootErr != nil && !domain.IsCode(rootErr, domain.CodeNotFound) {
			return ResolvedPath{}, rootErr
		}
		if rootErr == nil {
			out.Path = root
		}
	default:
		return ResolvedPath{}, err
	}
	hint, err := inspector.RemoteHint(ctx, clean)
	if err != nil {
		if domain.IsCode(err, domain.CodeNotFound) {
			hint = ""
		} else {
			return ResolvedPath{}, err
		}
	}
	out.RemoteHint = hint
	return out, nil
}

// CreateProjectForPath creates a project and its first location for a folder
// that has none yet. It runs inside the caller's transaction: the first save
// (T5) calls it so the project, its location and the memory commit together.
// It is not called by status, which never creates a project.
func CreateProjectForPath(
	ctx context.Context,
	tx port.MemoryTx,
	inspector port.RepositoryInspector,
	clock port.Clock,
	ids port.IDGenerator,
	path string,
) (port.ProjectRecord, port.ProjectLocationRecord, error) {
	resolved, err := Inspect(ctx, inspector, path)
	if err != nil {
		return port.ProjectRecord{}, port.ProjectLocationRecord{}, err
	}
	now := clock.Now().UTC()
	project := port.ProjectRecord{ID: ids.NewID(), Version: 1, CreatedAt: now, UpdatedAt: now}
	location := port.ProjectLocationRecord{
		ID:           ids.NewID(),
		Version:      1,
		Kind:         resolved.Kind(),
		Path:         resolved.Path,
		GitCommonDir: resolved.CommonDir,
		RemoteHint:   resolved.RemoteHint,
		CreatedAt:    now,
	}
	if err := location.Validate(); err != nil {
		return port.ProjectRecord{}, port.ProjectLocationRecord{}, err
	}
	return tx.InsertProject(ctx, project, location)
}
