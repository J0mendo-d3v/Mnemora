package app

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"os"
	"path/filepath"
	"strings"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// CodeStateInput is one relevant file a write names for the code state (§9).
// Only the path is client data: Mnemora computes the fingerprint, so a
// fingerprint sent by the client is refused (T197).
type CodeStateInput struct {
	FilePath    string
	Fingerprint string
}

// CodeStateFile is one computed row of the code state of a version (§3, §9):
// the file path relative to the worktree_path of the memory and the lowercase
// hex SHA-256 of the file bytes.
type CodeStateFile struct {
	FilePath    string
	Fingerprint string
}

// computeCodeState turns the relevant file paths of a write into the
// (file_path, fingerprint) pairs of the version (§9). Every rule is a refusal
// of the whole set: a client-supplied fingerprint is invalid_input on
// fingerprint, and every rejected path — empty, absolute, escaping the
// worktree, carrying a secret, missing, unreadable, not a regular file, a
// symlink or larger than evidenceMaxFileBytes — is invalid_input on file_path
// and stores nothing. A path carrying a secret reports its markers in
// secret_markers, never the value. It runs before any write transaction, so no
// transaction waits on the file system.
func (d Dependencies) computeCodeState(worktreePath string, inputs []CodeStateInput) ([]CodeStateFile, error) {
	if len(inputs) == 0 {
		return nil, nil
	}
	for _, input := range inputs {
		if strings.TrimSpace(input.Fingerprint) != "" {
			return nil, domain.NewError(domain.CodeInvalidInput, "fingerprint", nil)
		}
	}
	files := make([]CodeStateFile, 0, len(inputs))
	seen := make(map[string]bool, len(inputs))
	for _, input := range inputs {
		path := strings.TrimSpace(input.FilePath)
		if path == "" {
			return nil, domain.NewError(domain.CodeInvalidInput, "file_path", nil)
		}
		// §7, §9: a path is never masked or stored when it carries a secret;
		// the refusal reports the markers, never the value.
		if result := d.filter(map[string]string{"file_path": path}); len(result.Markers) > 0 {
			return nil, domain.NewError(domain.CodeInvalidInput, "file_path", map[string]any{
				"secret_markers": markerData(result.Markers),
			})
		}
		base, full, ok := resolveCodeStateFile(worktreePath, path)
		if !ok {
			return nil, domain.NewError(domain.CodeInvalidInput, "file_path", nil)
		}
		data, ok := readEvidenceFile(base, full)
		if !ok {
			return nil, domain.NewError(domain.CodeInvalidInput, "file_path", nil)
		}
		clean := filepath.ToSlash(filepath.Clean(path))
		if seen[clean] {
			continue
		}
		seen[clean] = true
		sum := sha256.Sum256(data)
		files = append(files, CodeStateFile{FilePath: clean, Fingerprint: hex.EncodeToString(sum[:])})
	}
	return files, nil
}

// resolveCodeStateFile resolves file_path inside worktreePath without
// following any symlink (§9): the path must be relative and stay inside the
// resolved worktree, every intermediate component must be a real directory and
// the final one a real regular file. It returns the resolved base and target
// the safe read needs.
func resolveCodeStateFile(worktreePath, filePath string) (base, full string, ok bool) {
	if strings.TrimSpace(worktreePath) == "" {
		return "", "", false
	}
	if filepath.IsAbs(filePath) {
		return "", "", false
	}
	clean := filepath.Clean(filePath)
	if clean == "." || clean == ".." || strings.HasPrefix(clean, ".."+string(filepath.Separator)) {
		return "", "", false
	}
	resolvedBase, err := filepath.EvalSymlinks(filepath.Clean(worktreePath))
	if err != nil {
		return "", "", false
	}
	full = filepath.Join(resolvedBase, clean)
	if !withinEvidenceBase(resolvedBase, full) {
		return "", "", false
	}
	part := resolvedBase
	components := strings.Split(clean, string(filepath.Separator))
	for i, name := range components {
		part = filepath.Join(part, name)
		info, err := os.Lstat(part)
		if err != nil {
			return "", "", false
		}
		if info.Mode()&os.ModeSymlink != 0 {
			return "", "", false
		}
		if i == len(components)-1 {
			if !info.Mode().IsRegular() {
				return "", "", false
			}
		} else if !info.IsDir() {
			return "", "", false
		}
	}
	return resolvedBase, full, true
}

// worktreeState reads the informative commit and uncommitted-changes flag of
// a worktree through the repository inspector when a version is written (§9).
// A folder without Git has both absent; any other inspector failure is
// returned, never reported as absence.
func (d Dependencies) worktreeState(ctx context.Context, worktreePath string) (string, *bool, error) {
	if strings.TrimSpace(worktreePath) == "" || d.Inspector == nil {
		return "", nil, nil
	}
	commit, err := d.Inspector.HeadCommit(ctx, worktreePath)
	if err != nil {
		if domain.IsCode(err, domain.CodeNotFound) {
			return "", nil, nil
		}
		return "", nil, err
	}
	dirty, err := d.Inspector.WorktreeDirty(ctx, worktreePath)
	if err != nil {
		if domain.IsCode(err, domain.CodeNotFound) {
			return "", nil, nil
		}
		return "", nil, err
	}
	return commit, &dirty, nil
}
