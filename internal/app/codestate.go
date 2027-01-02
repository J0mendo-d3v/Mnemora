package app

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"io/fs"
	"os"
	"path/filepath"
	"strings"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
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
		base, full, failure := resolveCodeStateFile(worktreePath, path)
		if failure != "" {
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
// the safe read needs, or the reason the file cannot be checked: a missing
// file is file_missing, any other refusal (invalid path, symlink, non-regular
// file) is file_unreadable.
func resolveCodeStateFile(worktreePath, filePath string) (base, full string, failure CodeStateReason) {
	if strings.TrimSpace(worktreePath) == "" {
		return "", "", CodeStateReasonNoWorktree
	}
	if filepath.IsAbs(filePath) {
		return "", "", CodeStateReasonFileUnreadable
	}
	clean := filepath.Clean(filePath)
	if clean == "." || clean == ".." || strings.HasPrefix(clean, ".."+string(filepath.Separator)) {
		return "", "", CodeStateReasonFileUnreadable
	}
	resolvedBase, err := filepath.EvalSymlinks(filepath.Clean(worktreePath))
	if err != nil {
		if errors.Is(err, fs.ErrNotExist) {
			return "", "", CodeStateReasonFileMissing
		}
		return "", "", CodeStateReasonFileUnreadable
	}
	full = filepath.Join(resolvedBase, clean)
	if !withinEvidenceBase(resolvedBase, full) {
		return "", "", CodeStateReasonFileUnreadable
	}
	part := resolvedBase
	components := strings.Split(clean, string(filepath.Separator))
	for i, name := range components {
		part = filepath.Join(part, name)
		info, err := os.Lstat(part)
		if err != nil {
			if errors.Is(err, fs.ErrNotExist) {
				return "", "", CodeStateReasonFileMissing
			}
			return "", "", CodeStateReasonFileUnreadable
		}
		if info.Mode()&os.ModeSymlink != 0 {
			return "", "", CodeStateReasonFileUnreadable
		}
		if i == len(components)-1 {
			if !info.Mode().IsRegular() {
				return "", "", CodeStateReasonFileUnreadable
			}
		} else if !info.IsDir() {
			return "", "", CodeStateReasonFileMissing
		}
	}
	return resolvedBase, full, ""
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

// codeStateWrite is the code state a write computed before its transaction
// opens (§9): the informative commit and uncommitted-changes flag of the
// version, and the files to record. Files nil means the write carries no
// code_state and the previous version's rows are carried over; a non-nil
// slice (even empty) replaces them with the freshly computed ones.
type codeStateWrite struct {
	Files  []CodeStateFile
	Commit string
	Dirty  *bool
}

// prepareCodeState computes the code state files a write names against the
// worktree and reads the informative commit and dirty flag (§9). It runs
// outside the write transaction, so no transaction waits on the file system or
// Git. A nil inputs slice is an absent code_state: no files are computed.
func (d Dependencies) prepareCodeState(ctx context.Context, worktreePath string, inputs []CodeStateInput) (codeStateWrite, error) {
	var out codeStateWrite
	if inputs != nil {
		files, err := d.computeCodeState(worktreePath, inputs)
		if err != nil {
			return codeStateWrite{}, err
		}
		if files == nil {
			files = []CodeStateFile{}
		}
		out.Files = files
	}
	commit, dirty, err := d.worktreeState(ctx, worktreePath)
	if err != nil {
		return codeStateWrite{}, err
	}
	out.Commit = commit
	out.Dirty = dirty
	return out, nil
}

// insertCodeStateFiles stores the computed files as rows of the immutable
// version just inserted (§3, §9), inside the caller's write transaction.
func (d Dependencies) insertCodeStateFiles(
	ctx context.Context,
	tx port.MemoryTx,
	versionID domain.ID,
	files []CodeStateFile,
) error {
	records := make([]port.CodeStateFileRecord, 0, len(files))
	for _, file := range files {
		records = append(records, port.CodeStateFileRecord{
			MemoryVersionID: versionID,
			FilePath:        file.FilePath,
			Fingerprint:     file.Fingerprint,
		})
	}
	return tx.InsertCodeStateFiles(ctx, versionID, records)
}

// copyCodeStateFiles copies every code_state_files row of one immutable
// version onto another inside the caller's transaction, so an update without
// code_state and an approval that derives a version keep their files and
// fingerprints unchanged (§9, D-E6-11).
func (d Dependencies) copyCodeStateFiles(ctx context.Context, tx port.MemoryTx, fromVersionID, toVersionID domain.ID) error {
	records, err := tx.ListCodeStateFiles(ctx, fromVersionID)
	if err != nil {
		return err
	}
	return d.insertCodeStateFiles(ctx, tx, toVersionID, carryOverCodeState(records))
}

// carryOverCodeState converts the rows of the previous version into the files
// an update without code_state keeps unchanged (§9, D-E6-11).
func carryOverCodeState(records []port.CodeStateFileRecord) []CodeStateFile {
	out := make([]CodeStateFile, 0, len(records))
	for _, record := range records {
		out = append(out, CodeStateFile{FilePath: record.FilePath, Fingerprint: record.Fingerprint})
	}
	return out
}

// sameCodeStateFiles reports whether two sets of files carry the same paths
// and fingerprints, whatever their order.
func sameCodeStateFiles(a, b []CodeStateFile) bool {
	if len(a) != len(b) {
		return false
	}
	index := make(map[string]string, len(a))
	for _, file := range a {
		index[file.FilePath] = file.Fingerprint
	}
	for _, file := range b {
		fingerprint, ok := index[file.FilePath]
		if !ok || fingerprint != file.Fingerprint {
			return false
		}
	}
	return true
}

// hasStoredIdempotencyAnswer reports whether key already has a stored answer
// (§3, §15). It runs before the code state is computed outside the write
// transaction, so an idempotent replay answers the stored result without
// recomputing file fingerprints or Git state (T198, §9).
func (d Dependencies) hasStoredIdempotencyAnswer(ctx context.Context, key string) bool {
	if strings.TrimSpace(key) == "" {
		return false
	}
	found := false
	err := d.Store.WithinReadTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		if _, err := tx.FindIdempotencyKey(ctx, key); err == nil {
			found = true
		}
		return nil
	})
	return err == nil && found
}

// CodeStateResult is the outcome of the file check of §9: the fingerprint
// matches, changed, or could not be checked.
type CodeStateResult string

const (
	CodeStateMatch     CodeStateResult = "match"
	CodeStateChanged   CodeStateResult = "changed"
	CodeStateUnchecked CodeStateResult = "unchecked"
)

// CodeStateReason explains an unchecked result (§9): the version recorded no
// fingerprint, the file is missing, it could not be read (unreadable, not a
// regular file, a symlink or over the size limit), or the memory has no
// folder to check against.
type CodeStateReason string

const (
	CodeStateReasonNoFingerprint  CodeStateReason = "no_fingerprint"
	CodeStateReasonFileMissing    CodeStateReason = "file_missing"
	CodeStateReasonFileUnreadable CodeStateReason = "file_unreadable"
	CodeStateReasonNoWorktree     CodeStateReason = "no_worktree"
)

// CodeStateFileView is one relevant file of the version as get reports it
// (§9): the path and the result of recomputing its fingerprint. It never
// carries file content.
type CodeStateFileView struct {
	FilePath   string
	Result     CodeStateResult
	ReasonCode CodeStateReason
}

// CodeStateView is the code state result get returns for a version (§9): the
// overall result, its reason when unchecked, the result per file, and the
// informative commit and uncommitted-changes flag stored at write time.
// Any incomplete information gives unchecked, never match.
type CodeStateView struct {
	Result     CodeStateResult
	ReasonCode CodeStateReason
	Files      []CodeStateFileView
	Commit     string
	Dirty      *bool
}

// checkCodeState recomputes the fingerprint of every file the version recorded
// and reports match, changed or unchecked with its reason_code (§9). It runs
// outside the store transaction, never runs Git and never returns file
// content. A memory with no folder to check against is unchecked/no_worktree;
// a version that recorded no fingerprint is unchecked/no_fingerprint.
func checkCodeState(baseDir string, files []port.CodeStateFileRecord, commit string, dirty *bool) CodeStateView {
	view := CodeStateView{
		Files:  make([]CodeStateFileView, 0, len(files)),
		Commit: commit,
		Dirty:  dirty,
	}
	if strings.TrimSpace(baseDir) == "" {
		view.Result = CodeStateUnchecked
		view.ReasonCode = CodeStateReasonNoWorktree
		for _, file := range files {
			view.Files = append(view.Files, CodeStateFileView{
				FilePath:   file.FilePath,
				Result:     CodeStateUnchecked,
				ReasonCode: CodeStateReasonNoWorktree,
			})
		}
		return view
	}
	if len(files) == 0 {
		view.Result = CodeStateUnchecked
		view.ReasonCode = CodeStateReasonNoFingerprint
		return view
	}
	anyUnchecked, anyChanged := false, false
	var firstReason CodeStateReason
	for _, file := range files {
		result, reason := checkCodeStateFile(baseDir, file.FilePath, file.Fingerprint)
		view.Files = append(view.Files, CodeStateFileView{
			FilePath:   file.FilePath,
			Result:     result,
			ReasonCode: reason,
		})
		switch result {
		case CodeStateUnchecked:
			if !anyUnchecked {
				firstReason = reason
			}
			anyUnchecked = true
		case CodeStateChanged:
			anyChanged = true
		}
	}
	switch {
	case anyUnchecked:
		view.Result = CodeStateUnchecked
		view.ReasonCode = firstReason
	case anyChanged:
		view.Result = CodeStateChanged
	default:
		view.Result = CodeStateMatch
	}
	return view
}

// checkCodeStateFile checks one recorded file against the base folder without
// following symlinks and within the evidence size limit, reusing the same
// resolution and safe read as the write side (§9).
func checkCodeStateFile(baseDir, filePath, fingerprint string) (CodeStateResult, CodeStateReason) {
	base, full, failure := resolveCodeStateFile(baseDir, filePath)
	if failure != "" {
		return CodeStateUnchecked, failure
	}
	data, ok := readEvidenceFile(base, full)
	if !ok {
		return CodeStateUnchecked, CodeStateReasonFileUnreadable
	}
	sum := sha256.Sum256(data)
	if normalizeFingerprint(fingerprint) == hex.EncodeToString(sum[:]) {
		return CodeStateMatch, ""
	}
	return CodeStateChanged, ""
}

// worktreePathOutsideTxErr reads the folder of a memory before the write
// transaction opens (§9) and returns the read error unchanged, so a write that
// carries code_state can surface it instead of dropping the option. The base
// folder follows the same rule as the evidence check: the memory's
// worktree_path, else its project location, so a folder without Git still
// records fingerprints.
func (d Dependencies) worktreePathOutsideTxErr(ctx context.Context, memoryID domain.ID) (string, error) {
	if memoryID.IsEmpty() {
		return "", domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	var path string
	err := d.Store.WithinReadTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		record, err := tx.CurrentMemory(ctx, memoryID)
		if err != nil {
			return err
		}
		path, err = memoryEvidenceBaseDir(ctx, tx, record)
		return err
	})
	if err != nil {
		return "", err
	}
	return path, nil
}

// worktreePathOutsideTx reads the worktree_path of a memory before the write
// transaction opens (§9). It reports false when the memory cannot be read, so
// the write transaction itself produces the refusal over fresh reads.
func (d Dependencies) worktreePathOutsideTx(ctx context.Context, memoryID domain.ID) (string, bool) {
	path, err := d.worktreePathOutsideTxErr(ctx, memoryID)
	return path, err == nil
}
