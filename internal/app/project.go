package app

import (
	"context"
	"errors"
	"io/fs"
	"path/filepath"
	"sort"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/app/secretfilter"
	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// ResolvedPath is what Git tells us about a folder: whether it is inside a
// repository, its common directory, the main worktree root and the worktree
// the folder is in, and the hint of its remote. For a folder without Git only
// Path is set.
type ResolvedPath struct {
	Path         string
	CommonDir    string
	MainWorktree string
	Worktree     string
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
	// The worktree the folder is in is recorded by a save (worktree_path) and
	// differs from the location path when several worktrees share a project.
	root, rootErr := inspector.WorktreeRoot(ctx, clean)
	if rootErr != nil && !domain.IsCode(rootErr, domain.CodeNotFound) {
		return ResolvedPath{}, rootErr
	}
	if rootErr == nil {
		out.Worktree = root
	}
	main, err := inspector.MainWorktreeRoot(ctx, clean)
	switch {
	case err == nil:
		out.MainWorktree = main
		// The location of a Git project is the main worktree root when it is
		// known (§3); otherwise the worktree we are in.
		out.Path = main
	case domain.IsCode(err, domain.CodeNotFound):
		if out.Worktree != "" {
			out.Path = out.Worktree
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

// inspect resolves a folder and refuses it when a secret sits in a path that
// is identity (D13): the resolved path, the Git common directory, the remote
// hint or the worktree path. A path is never stored or compared masked, so the
// refusal is invalid_input:path with secret_markers in the data and never the
// value; nothing is written. Git is called here, outside any transaction, so
// no write transaction ever waits on Git.
func (d Dependencies) inspect(ctx context.Context, path string) (ResolvedPath, error) {
	resolved, err := Inspect(ctx, d.Inspector, path)
	if err != nil {
		return ResolvedPath{}, err
	}
	if err := d.refuseSecretPaths(resolved); err != nil {
		return ResolvedPath{}, err
	}
	return resolved, nil
}

// refuseSecretPaths runs the secret filter over the paths of a resolved folder
// and returns the typed refusal when any of them carries a secret.
func (d Dependencies) refuseSecretPaths(resolved ResolvedPath) error {
	fields := map[string]string{}
	if resolved.Path != "" {
		fields["path"] = resolved.Path
	}
	if resolved.CommonDir != "" {
		fields["git_common_dir"] = resolved.CommonDir
	}
	if resolved.RemoteHint != "" {
		fields["remote_hint"] = resolved.RemoteHint
	}
	if resolved.Worktree != "" {
		fields["worktree_path"] = resolved.Worktree
	}
	result := d.filter(fields)
	if len(result.Markers) == 0 {
		return nil
	}
	return domain.NewError(domain.CodeInvalidInput, "path", map[string]any{
		"secret_markers": markerData(result.Markers),
	})
}

// markerData is the secret-free form of the markers reported in error data:
// field and kind, never the value (§7).
func markerData(markers []secretfilter.Marker) []map[string]string {
	out := make([]map[string]string, 0, len(markers))
	for _, m := range markers {
		out = append(out, map[string]string{"field": m.Field, "kind": string(m.Kind)})
	}
	return out
}

// filter runs the secret filter over named text fields. It is the single
// place the use cases apply §7 before anything else uses the text.
func (d Dependencies) filter(fields map[string]string) secretfilter.Result {
	return secretfilter.Filter(d.Detector, fields)
}

// mergeMarkers joins marker lists, dropping duplicates, ordered by field name
// and kind so the answer is deterministic.
func mergeMarkers(lists ...[]secretfilter.Marker) []secretfilter.Marker {
	var out []secretfilter.Marker
	seen := map[secretfilter.Marker]bool{}
	for _, list := range lists {
		for _, m := range list {
			if seen[m] {
				continue
			}
			seen[m] = true
			out = append(out, m)
		}
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].Field != out[j].Field {
			return out[i].Field < out[j].Field
		}
		return out[i].Kind < out[j].Kind
	})
	return out
}

// createProjectForResolved creates a project and its first location for a
// folder that has none yet. It runs inside the caller's transaction, over a
// path already inspected and filtered, so the project, its location and the
// memory commit together and Git is never called inside the transaction. It is
// not called by status, which never creates a project.
func createProjectForResolved(
	ctx context.Context,
	tx port.MemoryTx,
	resolved ResolvedPath,
	now time.Time,
	ids port.IDGenerator,
) (port.ProjectRecord, port.ProjectLocationRecord, error) {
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
