package app

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"io"
	"path/filepath"
	"strings"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/app/secretfilter"
	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// EvidenceInput is one piece of evidence a write carries (§3, §6). Origin is
// assigned by the core from the entry point and never read from here: a value
// the client sends is ignored (T62). Kind, fields and closed value sets follow
// S1 and S3; a command_result that does not come from the trusted client is
// stored as uncaptured_command.
type EvidenceInput struct {
	Kind          domain.EvidenceKind
	Origin        domain.EvidenceOrigin
	Command       string
	ExitCode      *int
	Commit        string
	CapturedAt    *time.Time
	FilePath      string
	Fingerprint   string
	Excerpt       string
	URL           string
	SourceName    string
	SourceVersion string
	RetrievedAt   *time.Time
}

// EvidenceView is the stored evidence as get returns it (§15): the added
// fields of §3, the version it was added at, and the origin the core assigned.
type EvidenceView struct {
	ID             domain.ID
	AddedAtVersion int
	Kind           domain.EvidenceKind
	Origin         domain.EvidenceOrigin
	Command        string
	ExitCode       *int
	Commit         string
	CapturedAt     *time.Time
	FilePath       string
	Fingerprint    string
	Excerpt        string
	URL            string
	SourceName     string
	SourceVersion  string
	RetrievedAt    *time.Time
}

// evidenceRow is one evidence item after the core assigned its kind and origin
// and every required field of that kind was checked (§6).
type evidenceRow struct {
	Kind          domain.EvidenceKind
	Origin        domain.EvidenceOrigin
	Command       string
	ExitCode      *int
	Commit        string
	CapturedAt    *time.Time
	FilePath      string
	Fingerprint   string
	Excerpt       string
	URL           string
	SourceName    string
	SourceVersion string
	RetrievedAt   *time.Time
}

// filterEvidence runs the secret filter over the free-text fields of evidence
// (§7): the excerpt, the command and the url text. Markers are reported under
// the input field the client sent, never with the value.
func (d Dependencies) filterEvidence(items []EvidenceInput) ([]EvidenceInput, []secretfilter.Marker) {
	out := make([]EvidenceInput, 0, len(items))
	var markers []secretfilter.Marker
	for _, item := range items {
		result := d.filter(map[string]string{
			"command": item.Command,
			"excerpt": item.Excerpt,
			"url":     item.URL,
		})
		extra := d.filter(map[string]string{
			"source_name": item.SourceName, "source_version": item.SourceVersion,
			"commit": item.Commit, "file_path": item.FilePath, "fingerprint": item.Fingerprint,
		})
		markers = mergeMarkers(markers, renameMarkers(mergeMarkers(result.Markers, extra.Markers), "evidence"))
		filtered := item
		// Origin is assigned by the core from the entry point and never read
		// from the client, so it is dropped here (§6, T62).
		filtered.Origin = ""
		filtered.Command = result.Values["command"]
		filtered.Excerpt = result.Values["excerpt"]
		filtered.URL = result.Values["url"]
		filtered.SourceName, filtered.SourceVersion = extra.Values["source_name"], extra.Values["source_version"]
		filtered.Commit, filtered.FilePath, filtered.Fingerprint = extra.Values["commit"], extra.Values["file_path"], extra.Values["fingerprint"]
		out = append(out, filtered)
	}
	return out, markers
}

// hasReportEvidence reports whether the evidence of a write already brings a
// report, the kind D-E3-4 stores the original message or choice in.
func hasReportEvidence(items []EvidenceInput) bool {
	for _, item := range items {
		if item.Kind == domain.EvidenceReport {
			return true
		}
	}
	return false
}

// citedProofEvidence builds the report evidence that backs a cited memory when
// the client did not send one (D-E3-4): the original message or choice, kept
// as a report from the trusted client and never verifiable. The excerpt is the
// content of the memory itself, which is already secret-filtered.
func citedProofEvidence(content string) EvidenceInput {
	excerpt := content
	return EvidenceInput{
		Kind:    domain.EvidenceReport,
		Excerpt: excerpt,
	}
}

// prepareEvidence assigns the origin of every item from the entry point and
// validates the fields each kind requires (§3, §6). It runs before the write
// transaction and writes nothing; an item that breaks a rule is invalid_input
// naming the field.
func prepareEvidence(items []EvidenceInput, trusted bool) ([]evidenceRow, error) {
	rows := make([]evidenceRow, 0, len(items))
	for _, item := range items {
		kind, origin, err := domain.AssignEvidenceOrigin(item.Kind, trusted)
		if err != nil {
			return nil, err
		}
		row := evidenceRow{
			Kind:          kind,
			Origin:        origin,
			Command:       strings.TrimSpace(item.Command),
			ExitCode:      item.ExitCode,
			Commit:        strings.TrimSpace(item.Commit),
			CapturedAt:    item.CapturedAt,
			FilePath:      strings.TrimSpace(item.FilePath),
			Fingerprint:   strings.TrimSpace(item.Fingerprint),
			Excerpt:       item.Excerpt,
			URL:           strings.TrimSpace(item.URL),
			SourceName:    strings.TrimSpace(item.SourceName),
			SourceVersion: strings.TrimSpace(item.SourceVersion),
			RetrievedAt:   item.RetrievedAt,
		}
		if err := validateEvidenceFields(row); err != nil {
			return nil, err
		}
		rows = append(rows, row)
	}
	return rows, nil
}

// validateEvidenceFields checks the required fields of the kind (§6): a
// command_result needs command, exit_code, commit and captured_at; a
// file_excerpt needs file_path, commit, excerpt and fingerprint; a url needs
// its url. The other kinds have no required field of their own.
func validateEvidenceFields(row evidenceRow) error {
	switch row.Kind {
	case domain.EvidenceCommandResult:
		if row.Command == "" {
			return domain.NewError(domain.CodeInvalidInput, "command", nil)
		}
		if row.ExitCode == nil {
			return domain.NewError(domain.CodeInvalidInput, "exit_code", nil)
		}
		if row.Commit == "" {
			return domain.NewError(domain.CodeInvalidInput, "commit", nil)
		}
		if row.CapturedAt == nil || row.CapturedAt.IsZero() {
			return domain.NewError(domain.CodeInvalidInput, "captured_at", nil)
		}
	case domain.EvidenceFileExcerpt:
		if row.FilePath == "" {
			return domain.NewError(domain.CodeInvalidInput, "file_path", nil)
		}
		if row.Commit == "" {
			return domain.NewError(domain.CodeInvalidInput, "commit", nil)
		}
		if strings.TrimSpace(row.Excerpt) == "" {
			return domain.NewError(domain.CodeInvalidInput, "excerpt", nil)
		}
		if row.Fingerprint == "" {
			return domain.NewError(domain.CodeInvalidInput, "fingerprint", nil)
		}
	case domain.EvidenceURL:
		if row.URL == "" {
			return domain.NewError(domain.CodeInvalidInput, "url", nil)
		}
	}
	return nil
}

// insertEvidence stores the evidence rows at the given version of the memory
// and returns their assigned ids, in the order of rows. It runs inside the
// caller's write transaction; evidence never creates a version, so
// added_at_version is the version the write is about (§3).
func (d Dependencies) insertEvidence(
	ctx context.Context,
	tx port.MemoryTx,
	rows []evidenceRow,
	memoryID domain.ID,
	addedAtVersion int,
	actor domain.Actor,
	now time.Time,
) ([]domain.ID, error) {
	ids := make([]domain.ID, 0, len(rows))
	for _, row := range rows {
		id := d.IDs.NewID()
		record := port.EvidenceRecord{
			ID:             id,
			Version:        1,
			Actor:          actor,
			CreatedAt:      now,
			MemoryID:       memoryID,
			AddedAtVersion: addedAtVersion,
			Kind:           row.Kind,
			Origin:         row.Origin,
			Command:        row.Command,
			ExitCode:       row.ExitCode,
			Commit:         row.Commit,
			CapturedAt:     row.CapturedAt,
			FilePath:       row.FilePath,
			Fingerprint:    row.Fingerprint,
			Excerpt:        row.Excerpt,
			URL:            row.URL,
			SourceName:     row.SourceName,
			SourceVersion:  row.SourceVersion,
			RetrievedAt:    row.RetrievedAt,
		}
		if err := tx.InsertEvidence(ctx, record); err != nil {
			return nil, err
		}
		ids = append(ids, id)
	}
	return ids, nil
}

// saveEvidenceBase is the folder a file_excerpt of a save is checked against:
// the worktree when the folder has Git, the resolved folder otherwise.
func saveEvidenceBase(resolved ResolvedPath) string {
	if resolved.Worktree != "" {
		return resolved.Worktree
	}
	return resolved.Path
}

// rowVerifiable reports whether one evidence row can support verified_fact for
// its version (§6): a command_result captured by the trusted client, or a
// file_excerpt whose file exists under baseDir, matches its fingerprint and
// contains the excerpt literally. url, report and uncaptured_command are never
// verifiable.
func rowVerifiable(row evidenceRow, baseDir string) bool {
	return domain.VerifiableEvidence(row.Kind, row.Origin, fileExcerptMatches(row, baseDir))
}

// recordVerifiable re-checks an evidence row already stored against the files
// of the memory, so adding evidence can re-evaluate the verified_fact of the
// current version.
func recordVerifiable(record port.EvidenceRecord, baseDir string) bool {
	row := evidenceRow{
		Kind:        record.Kind,
		Origin:      record.Origin,
		FilePath:    record.FilePath,
		Fingerprint: record.Fingerprint,
		Excerpt:     record.Excerpt,
	}
	return rowVerifiable(row, baseDir)
}

// fileExcerptMatches checks the file_excerpt against the real file: the path
// is resolved inside the memory's folder (an absolute or escaping path, and a
// symlink that leaves the folder, cannot be checked and are not verifiable),
// the target must be a regular file within the evidence size limit, the
// fingerprint is the lowercase hex SHA-256 of the file bytes, and the excerpt
// must appear literally in the file. The commit is required but informational,
// as §9 states for code state. Every refusal means "not verifiable", never an
// error that fails the write.
func fileExcerptMatches(row evidenceRow, baseDir string) bool {
	if row.Kind != domain.EvidenceFileExcerpt {
		return false
	}
	if strings.Contains(row.FilePath, "[secret:") || strings.Contains(row.Fingerprint, "[secret:") {
		return false // a masked path is never read, a masked fingerprint never verifies
	}
	full, ok := resolveEvidenceFile(baseDir, row.FilePath)
	if !ok {
		return false
	}
	base, err := filepath.EvalSymlinks(filepath.Clean(baseDir))
	if err != nil {
		return false
	}
	return fileMatchesExcerpt(base, full, row.Fingerprint, row.Excerpt)
}

// fileMatchesExcerpt opens the resolved target without following a final
// symlink and without blocking, checks the opened descriptor is a regular
// file within the size limit, and only then reads and hashes it. Checking the
// descriptor instead of the path keeps the check and the read on the same
// file.
func fileMatchesExcerpt(base, path, fingerprint, excerpt string) bool {
	excerpt = strings.TrimSuffix(excerpt, "\r\n")
	if excerpt == "" {
		return false
	}
	data, ok := readEvidenceFile(base, path)
	if !ok {
		return false
	}
	sum := sha256.Sum256(data)
	if normalizeFingerprint(fingerprint) != hex.EncodeToString(sum[:]) {
		return false
	}
	return strings.Contains(string(data), excerpt)
}

// readEvidenceFile is the safe read shared by the evidence check and the code
// state fingerprints: it opens the target without following a final symlink
// and without blocking, checks the opened descriptor is a regular file within
// base and within the evidence size limit, and returns its bytes. The caller
// decides what a failure means.
func readEvidenceFile(base, path string) ([]byte, bool) {
	file, err := openEvidenceFile(path)
	if err != nil {
		return nil, false
	}
	defer file.Close()
	info, err := file.Stat()
	if err != nil || !info.Mode().IsRegular() {
		return nil, false
	}
	if !descriptorWithinBase(file, base, path) {
		return nil, false
	}
	if info.Size() > evidenceMaxFileBytes {
		return nil, false
	}
	// LimitReader is the second guard: a file that grows after the size check
	// is read at most one byte past the limit and refused.
	data, err := io.ReadAll(io.LimitReader(file, evidenceMaxFileBytes+1))
	if err != nil || int64(len(data)) > evidenceMaxFileBytes {
		return nil, false
	}
	return data, true
}

func normalizeFingerprint(value string) string {
	value = strings.ToLower(strings.TrimSpace(value))
	return strings.TrimPrefix(value, "sha256:")
}

// resolveEvidenceFile resolves a file_path inside baseDir and returns the
// symlink-resolved target. Both the base folder and the target are resolved,
// and the resolved target must stay inside the resolved base, so a symlink
// inside the folder cannot turn the check into a confirmation oracle about a
// file outside it. A symlink whose target stays inside the folder is accepted.
// An absolute path is accepted only when it resolves inside the base folder.
func resolveEvidenceFile(baseDir, filePath string) (string, bool) {
	if strings.TrimSpace(baseDir) == "" || strings.TrimSpace(filePath) == "" {
		return "", false
	}
	base, err := filepath.EvalSymlinks(filepath.Clean(baseDir))
	if err != nil {
		return "", false
	}
	full := filePath
	if !filepath.IsAbs(full) {
		full = filepath.Join(base, full)
	}
	full = filepath.Clean(full)
	if !withinEvidenceBase(base, full) {
		return "", false
	}
	resolved, err := filepath.EvalSymlinks(full)
	if err != nil {
		return "", false
	}
	if !withinEvidenceBase(base, resolved) {
		return "", false
	}
	return resolved, true
}

// withinEvidenceBase reports whether candidate is a strict descendant of base.
func withinEvidenceBase(base, candidate string) bool {
	rel, err := filepath.Rel(base, candidate)
	if err != nil {
		return false
	}
	return rel != "." && rel != ".." && !strings.HasPrefix(rel, ".."+string(filepath.Separator))
}

// verifiableFlags checks every evidence row against the files it names and
// reports, in order, which ones are verifiable evidence. It is called before a
// write transaction opens, so no write transaction waits on the file system.
func verifiableFlags(rows []evidenceRow, baseDir string) []bool {
	flags := make([]bool, len(rows))
	for i, row := range rows {
		flags[i] = rowVerifiable(row, baseDir)
	}
	return flags
}

// anyVerifiable reports whether any of the precomputed flags is true.
func anyVerifiable(flags []bool) bool {
	for _, v := range flags {
		if v {
			return true
		}
	}
	return false
}

// evidenceViews converts stored evidence rows into what get returns.
func evidenceViews(records []port.EvidenceRecord) []EvidenceView {
	out := make([]EvidenceView, 0, len(records))
	for _, record := range records {
		out = append(out, EvidenceView{
			ID:             record.ID,
			AddedAtVersion: record.AddedAtVersion,
			Kind:           record.Kind,
			Origin:         record.Origin,
			Command:        record.Command,
			ExitCode:       record.ExitCode,
			Commit:         record.Commit,
			CapturedAt:     record.CapturedAt,
			FilePath:       record.FilePath,
			Fingerprint:    record.Fingerprint,
			Excerpt:        record.Excerpt,
			URL:            record.URL,
			SourceName:     record.SourceName,
			SourceVersion:  record.SourceVersion,
			RetrievedAt:    record.RetrievedAt,
		})
	}
	return out
}

// evidenceVisibilityProject is the project a read of the memory's evidence is
// scoped by: a project memory is read as its project, a global memory as the
// global visibility (empty).
func evidenceVisibilityProject(record port.MemoryRecord) domain.ID {
	if record.Scope == domain.ScopeGlobal {
		return ""
	}
	return record.ProjectID
}

// memoryEvidenceBaseDir reads the folder a file_excerpt of the memory is
// checked against: the worktree path of the memory, else the project's
// location path.
func memoryEvidenceBaseDir(ctx context.Context, tx port.MemoryTx, record port.MemoryRecord) (string, error) {
	if strings.TrimSpace(record.WorktreePath) != "" {
		return record.WorktreePath, nil
	}
	if record.ProjectID.IsEmpty() {
		return "", nil
	}
	locations, err := tx.ProjectLocations(ctx, record.ProjectID)
	if err != nil {
		return "", err
	}
	for _, loc := range locations {
		if loc.Kind == port.ProjectKindGit {
			return loc.Path, nil
		}
	}
	if len(locations) > 0 {
		return locations[0].Path, nil
	}
	return "", nil
}

// hasEvidenceAtVersion reports whether the memory has any evidence row for the
// given version.
func hasEvidenceAtVersion(records []port.EvidenceRecord, version int) bool {
	for _, record := range records {
		if record.AddedAtVersion == version {
			return true
		}
	}
	return false
}

// effectiveEpistemicStatus applies §6 to a version whose stored status is
// verified_fact: the fact is kept only while the version has verifiable
// evidence. If the evidence of the version is no longer verifiable, the
// operations return observation when some evidence exists and inference when
// none does, and declare the lowering; the immutable version keeps what it
// stored. known carries the verifiability already checked outside the
// transaction; a row absent from it that this caller did not add is still
// checked here, so a concurrent writer's evidence is never assumed.
func effectiveEpistemicStatus(
	stored domain.EpistemicStatus,
	records []port.EvidenceRecord,
	version int,
	baseDir string,
	known map[domain.ID]bool,
) (domain.EpistemicStatus, bool) {
	if stored != domain.EpistemicVerifiedFact {
		return stored, false
	}
	for _, record := range records {
		if record.AddedAtVersion != version {
			continue
		}
		verifiable, ok := known[record.ID]
		if !ok {
			verifiable = recordVerifiable(record, baseDir)
		}
		if verifiable {
			return stored, false
		}
	}
	if hasEvidenceAtVersion(records, version) {
		return domain.EpistemicObservation, true
	}
	return domain.EpistemicInference, true
}

// evidenceMaxFileBytes is the size a file_excerpt may reach for its file to be
// verified: 4 MiB. A larger file is never read, so a file_excerpt can never
// make a save read an unbounded file; the evidence is stored and simply not
// verifiable.
const evidenceMaxFileBytes = 4 << 20

// evidenceChecksOutsideTx checks the files named by the evidence of an update
// before the write transaction opens: the flags of the rows the update adds,
// and the verifiability of the evidence already stored for the current version
// (needed when the update is evidence-only and re-evaluates verified_fact).
// Only a read transaction runs here to learn the memory folder and the current
// version's evidence ids; the write transaction still reads the state again
// and refuses a stale expected version before deciding. A file that cannot be
// checked is simply not verifiable, never an error.
func (d Dependencies) evidenceChecksOutsideTx(
	ctx context.Context,
	memoryID domain.ID,
	rows []evidenceRow,
) ([]bool, map[domain.ID]bool, error) {
	existing := map[domain.ID]bool{}
	if len(rows) == 0 && !needsFileCheck(rows) {
		return verifiableFlags(rows, ""), existing, nil
	}
	var baseDir string
	var records []port.EvidenceRecord
	err := d.Store.WithinReadTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		record, err := tx.CurrentMemory(ctx, memoryID)
		if err != nil {
			return err
		}
		baseDir, err = memoryEvidenceBaseDir(ctx, tx, record)
		if err != nil {
			return err
		}
		records, err = tx.ListEvidence(ctx, memoryID, evidenceVisibilityProject(record))
		return err
	})
	if err != nil {
		// A missing memory or folder is decided by the transaction, not here:
		// with no base directory a file_excerpt is simply not verifiable.
		return verifiableFlags(rows, ""), existing, nil
	}
	flags := verifiableFlags(rows, baseDir)
	for _, record := range records {
		existing[record.ID] = recordVerifiable(record, baseDir)
	}
	return flags, existing, nil
}

// needsFileCheck reports whether any evidence row is a file_excerpt, the only
// kind whose verifiability reads a file.
func needsFileCheck(rows []evidenceRow) bool {
	for _, row := range rows {
		if row.Kind == domain.EvidenceFileExcerpt {
			return true
		}
	}
	return false
}
