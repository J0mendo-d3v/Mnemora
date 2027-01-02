package app

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"path/filepath"
	"strings"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// InterfaceVersion is the version of the common interface this core speaks
// (§12, §15). It grows only for an incompatible change.
const InterfaceVersion = 1

// matchTokenVersion versions the encoded match token so its shape can change
// without silently accepting an old one.
const matchTokenVersion = 1

// Capabilities lists the operations that exist in this slice, in the order of
// §15. Operations of later slices are absent, not returned empty (D2).
var Capabilities = []string{"status", "confirm_project_link", "save", "search", "get", "history", "update", "pending", "resolve"}

// ProjectState is the answer status gives for a path (§8).
type ProjectState string

const (
	ProjectStateLinked        ProjectState = "linked"
	ProjectStateNew           ProjectState = "new"
	ProjectStatePossibleMatch ProjectState = "possible_match"
)

// CandidateReason says why a possible match was offered.
type CandidateReason string

const (
	// CandidateSameRemote means the folder's normalised remote matches a
	// location of an existing project (a clone).
	CandidateSameRemote CandidateReason = "same_remote"
	// CandidateRemoteChanged means the folder is a known Git location whose
	// current remote differs from the one stored for it.
	CandidateRemoteChanged CandidateReason = "remote_changed"
	// CandidateSamePath means the folder path was registered without Git and
	// now holds a repository (or another one), so the project may be the same.
	CandidateSamePath CandidateReason = "same_path"
	// CandidateNoGit means the folder is a known Git location that no longer
	// holds a repository.
	CandidateNoGit CandidateReason = "no_git"
)

// Candidate is an existing project offered for confirmation.
type Candidate struct {
	ProjectID domain.ID
	Location  port.ProjectLocationRecord
	Reason    CandidateReason
}

// StatusRequest is the input of status. Actor kind is fixed by the entry
// point (D8) and never read from here.
type StatusRequest struct {
	Actor domain.Actor
	Path  string
	// ConfirmProjectLink confirms a link of Path; only the trusted client.
	ConfirmProjectLink *ConfirmProjectLinkRequest
	// IdempotencyKey is required when confirming.
	IdempotencyKey string
	// Curate runs the mechanical curation of §13 and returns its open cases
	// and signals; Cleanup runs the physical cleanup of §14.
	Curate  bool
	Cleanup bool
}

// ConfirmProjectLinkRequest confirms that Path belongs to the project the
// match token was built for. ProjectID is needed when the token describes a
// new folder, which names no candidate project, and to choose one candidate
// when several were offered.
type ConfirmProjectLinkRequest struct {
	Path       string
	MatchToken string
	ProjectID  domain.ID
}

// ProjectResult is what status answers for a path. ProjectID and LocationID
// are absent for new and possible_match; Candidates and MatchToken are absent
// for linked.
type ProjectResult struct {
	State      ProjectState
	ProjectID  domain.ID
	LocationID domain.ID
	Path       string
	Candidates []Candidate
	MatchToken string
}

// StatusResult is the answer of status.
type StatusResult struct {
	InterfaceVersion int
	SchemaVersion    int
	Capabilities     []string
	Project          *ProjectResult
	// Cases are the open cases of the curated scope, present only when status
	// was asked to curate (§15).
	Cases []PendingCase
	// Signals are the mechanical curation signals of the curated scope, present
	// only when status was asked to curate (§13).
	Signals *Signals
	// Cleanup is present only when status was asked to clean up (§15): the
	// physical cleanup result, complete or incomplete.
	Cleanup port.PhysicalCleanupResult
}

// status is the use case behind both entry points. trusted says whether the
// caller is the trusted client entry point.
func (d Dependencies) status(ctx context.Context, req StatusRequest, trusted bool) (StatusResult, error) {
	// Physical cleanup is only for a person through the trusted entry: an
	// agent, or a person through the agent entry, gets forbidden before any
	// input validation, including the actor's own (T84b, D-E5-14).
	if req.Cleanup && (!trusted || req.Actor.Kind != domain.ActorPerson) {
		return StatusResult{}, domain.NewError(domain.CodeForbidden, "cleanup", nil)
	}
	// Cleanup is its own request: it cannot be combined with confirming a
	// link, asking about a path or curating (R1-001, §15).
	if req.Cleanup && (req.ConfirmProjectLink != nil || strings.TrimSpace(req.Path) != "" || req.Curate) {
		return StatusResult{}, domain.NewError(domain.CodeInvalidInput, "cleanup", nil)
	}
	if err := req.Actor.Validate(); err != nil {
		return StatusResult{}, err
	}

	result := StatusResult{
		InterfaceVersion: InterfaceVersion,
		SchemaVersion:    d.SchemaVersion,
		Capabilities:     append([]string(nil), Capabilities...),
	}

	if req.Curate {
		return d.statusCurate(ctx, req, result)
	}

	if req.Cleanup {
		cleanup, err := d.statusCleanup(ctx, req)
		if err != nil {
			return StatusResult{}, err
		}
		result.Cleanup = cleanup
		return result, nil
	}

	if req.ConfirmProjectLink != nil {
		if !trusted {
			return StatusResult{}, domain.NewError(domain.CodeForbidden, "confirm_project_link", nil)
		}
		project, err := d.confirmProjectLink(ctx, req)
		if err != nil {
			return StatusResult{}, err
		}
		result.Project = project
		return result, nil
	}

	if strings.TrimSpace(req.Path) == "" {
		if strings.TrimSpace(req.IdempotencyKey) != "" {
			return StatusResult{}, domain.NewError(domain.CodeInvalidInput, "idempotency_key", nil)
		}
		return result, nil
	}

	var project *ProjectResult
	err := d.Store.WithinReadTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		project, err = d.resolvePath(ctx, tx, req.Path)
		return err
	})
	if err != nil {
		return StatusResult{}, err
	}
	result.Project = project
	return result, nil
}

// statusCleanup is the write of status with cleanup: true (§14, §15). It
// retries the pending physical cleanup once and stores the answer under the
// idempotency key. A replay of a key that stored incomplete retries instead of
// returning the stale answer: the retry's result replaces the stored one when
// it completed.
func (d Dependencies) statusCleanup(ctx context.Context, req StatusRequest) (port.PhysicalCleanupResult, error) {
	if strings.TrimSpace(req.IdempotencyKey) == "" {
		return "", domain.NewError(domain.CodeInvalidInput, "idempotency_key", nil)
	}
	fingerprint, err := fingerprintOf("status.cleanup", struct{}{})
	if err != nil {
		return "", err
	}

	// The stored key is read before running the cleanup: a replay that
	// already stored complete answers the stored result without touching the
	// WAL, while a replay of incomplete retries and replaces it (§14).
	var storedResult port.PhysicalCleanupResult
	replay := false
	err = d.Store.WithinReadTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		stored, err := tx.FindIdempotencyKey(ctx, req.IdempotencyKey)
		switch {
		case err == nil:
			if stored.Operation != "status.cleanup" || stored.Fingerprint != fingerprint {
				return domain.NewError(domain.CodeIdempotencyConflict, "idempotency_key", nil)
			}
			if err := json.Unmarshal(stored.Result, &storedResult); err != nil {
				return err
			}
			replay = true
			return nil
		case domain.IsCode(err, domain.CodeNotFound):
			return nil
		default:
			return err
		}
	})
	if err != nil {
		return "", err
	}
	if replay && storedResult == port.PhysicalCleanupComplete {
		return storedResult, nil
	}

	cleanup, err := d.Store.PhysicalCleanup(ctx)
	if err != nil {
		return "", err
	}
	encoded, err := json.Marshal(cleanup)
	if err != nil {
		return "", err
	}
	err = d.Store.WithinTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		if replay {
			return tx.ReplaceIdempotencyResult(ctx, req.IdempotencyKey, encoded)
		}
		return tx.InsertIdempotencyKey(ctx, port.IdempotencyRecord{
			Key: req.IdempotencyKey, Operation: "status.cleanup", Fingerprint: fingerprint,
			Result: encoded, CreatedAt: d.now(),
		})
	})
	if err != nil {
		if replay || !domain.IsCode(err, domain.CodeInvalidInput) {
			return "", err
		}
		// Another concurrent first call with the same key stored it first: read
		// the key again and answer as a replay, never as an invalid key. If the
		// key is not there, the original error stands and is returned as is: a
		// rejected insert is not evidence of a lost race by itself (§14).
		var storedResult port.PhysicalCleanupResult
		found := false
		readErr := d.Store.WithinReadTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
			stored, findErr := tx.FindIdempotencyKey(ctx, req.IdempotencyKey)
			if findErr != nil {
				if domain.IsCode(findErr, domain.CodeNotFound) {
					return nil
				}
				return findErr
			}
			if stored.Operation != "status.cleanup" || stored.Fingerprint != fingerprint {
				return domain.NewError(domain.CodeIdempotencyConflict, "idempotency_key", nil)
			}
			if unmarshalErr := json.Unmarshal(stored.Result, &storedResult); unmarshalErr != nil {
				return unmarshalErr
			}
			found = true
			return nil
		})
		if readErr != nil {
			return "", readErr
		}
		if !found {
			return "", err
		}
		return storedResult, nil
	}
	return cleanup, nil
}

// resolvePath answers linked, new or possible_match for a folder (§8). A
// known location keeps resolving even when its folder is gone: the location
// rows only grow and the old folder still names the project (D9).
func (d Dependencies) resolvePath(ctx context.Context, tx port.MemoryTx, path string) (*ProjectResult, error) {
	resolved, err := d.inspect(ctx, path)
	return d.resolvePathResolved(ctx, tx, path, resolved, err)
}

// resolvePathResolved answers linked, new or possible_match from an already
// inspected folder, so a write transaction never waits on Git for the path.
func (d Dependencies) resolvePathResolved(ctx context.Context, tx port.MemoryTx, path string, resolved ResolvedPath, err error) (*ProjectResult, error) {
	if err != nil {
		if !domain.IsCode(err, domain.CodeNotFound) {
			return nil, err
		}
		linked, result, lookupErr := d.knownLocation(ctx, tx, path)
		if lookupErr != nil {
			return nil, lookupErr
		}
		if linked {
			return result, nil
		}
		return nil, err
	}

	state, candidates, err := d.classify(ctx, tx, resolved)
	if err != nil {
		return nil, err
	}
	switch state {
	case ProjectStateLinked:
		location := candidates[0].Location
		return &ProjectResult{
			State:      ProjectStateLinked,
			ProjectID:  location.ProjectID,
			LocationID: location.ID,
			Path:       resolved.Path,
		}, nil
	case ProjectStatePossibleMatch:
		token, err := d.matchToken(resolved, state, candidates)
		if err != nil {
			return nil, err
		}
		return &ProjectResult{
			State:      ProjectStatePossibleMatch,
			Path:       resolved.Path,
			Candidates: candidates,
			MatchToken: token,
		}, nil
	default:
		token, err := d.matchToken(resolved, state, nil)
		if err != nil {
			return nil, err
		}
		return &ProjectResult{State: ProjectStateNew, Path: resolved.Path, MatchToken: token}, nil
	}
}

// classify decides how a resolved folder relates to the stored projects. It
// is shared by status and confirmation so both always agree. It returns the
// linked location as a one-element slice, the candidates for a possible match
// (most recent first, one per project), or nothing for a new path.
//
// A Git folder is identified by its common directory (T24, T25) and the most
// recent row of that common directory is the one compared. A different remote
// means another thing may live here now, so it is only a candidate. The remote
// alone is never an identity: a match is a candidate the user must confirm,
// never an automatic join (T26). A folder without Git is identified by its
// absolute path, and a change of kind (a path location that gains a repository,
// or a Git location that loses it) is a candidate too, never a new project.
func (d Dependencies) classify(ctx context.Context, tx port.MemoryTx, resolved ResolvedPath) (ProjectState, []Candidate, error) {
	if resolved.CommonDir != "" {
		stored, err := tx.ProjectLocationByCommonDir(ctx, resolved.CommonDir)
		switch {
		case err == nil:
			if stored.RemoteHint != "" && resolved.RemoteHint != "" && stored.RemoteHint != resolved.RemoteHint {
				return ProjectStatePossibleMatch, []Candidate{{
					ProjectID: stored.ProjectID, Location: stored, Reason: CandidateRemoteChanged,
				}}, nil
			}
			return ProjectStateLinked, []Candidate{{ProjectID: stored.ProjectID, Location: stored}}, nil
		case !domain.IsCode(err, domain.CodeNotFound):
			return "", nil, err
		}

		// A location registered by path at this folder may now be a
		// repository; its old memories must not be lost behind a new project.
		byPath, err := tx.ProjectLocationByPath(ctx, resolved.Path)
		switch {
		case err == nil && byPath.ProjectID != "":
			reason := CandidateSamePath
			if byPath.Kind == port.ProjectKindGit {
				reason = CandidateRemoteChanged
			}
			return ProjectStatePossibleMatch, []Candidate{{
				ProjectID: byPath.ProjectID, Location: byPath, Reason: reason,
			}}, nil
		case err != nil && !domain.IsCode(err, domain.CodeNotFound):
			return "", nil, err
		}

		if resolved.RemoteHint != "" {
			matches, err := tx.ProjectLocationsByRemoteHint(ctx, resolved.RemoteHint)
			if err != nil {
				return "", nil, err
			}
			candidates := newestFirstPerProject(matches, CandidateSameRemote)
			if len(candidates) > 0 {
				return ProjectStatePossibleMatch, candidates, nil
			}
		}
		return ProjectStateNew, nil, nil
	}

	// No repository now: a known location of any kind decides.
	stored, err := tx.ProjectLocationByPath(ctx, resolved.Path)
	switch {
	case err == nil:
		if stored.Kind == port.ProjectKindGit {
			return ProjectStatePossibleMatch, []Candidate{{
				ProjectID: stored.ProjectID, Location: stored, Reason: CandidateNoGit,
			}}, nil
		}
		return ProjectStateLinked, []Candidate{{ProjectID: stored.ProjectID, Location: stored}}, nil
	case domain.IsCode(err, domain.CodeNotFound):
		return ProjectStateNew, nil, nil
	default:
		return "", nil, err
	}
}

// newestFirstPerProject turns location rows (oldest first) into candidates,
// most recent first, keeping one row per project.
func newestFirstPerProject(rows []port.ProjectLocationRecord, reason CandidateReason) []Candidate {
	seen := map[domain.ID]bool{}
	var out []Candidate
	for i := len(rows) - 1; i >= 0; i-- {
		row := rows[i]
		if seen[row.ProjectID] {
			continue
		}
		seen[row.ProjectID] = true
		out = append(out, Candidate{ProjectID: row.ProjectID, Location: row, Reason: reason})
	}
	return out
}

// knownLocation answers from the stored locations before touching Git, so a
// folder that no longer exists still resolves to its project.
func (d Dependencies) knownLocation(ctx context.Context, tx port.MemoryTx, path string) (bool, *ProjectResult, error) {
	forms, err := absoluteForms(path)
	if err != nil {
		return false, nil, err
	}
	for _, form := range forms {
		stored, err := tx.ProjectLocationByPath(ctx, form)
		switch {
		case err == nil:
			return true, &ProjectResult{
				State:      ProjectStateLinked,
				ProjectID:  stored.ProjectID,
				LocationID: stored.ID,
				Path:       stored.Path,
			}, nil
		case domain.IsCode(err, domain.CodeNotFound):
		default:
			return false, nil, err
		}
	}
	return false, nil, nil
}

// absoluteForms returns the symlink-resolved form of path when it exists and
// the cleaned absolute form, so a link matches the location it points to.
func absoluteForms(path string) ([]string, error) {
	if strings.TrimSpace(path) == "" {
		return nil, domain.NewError(domain.CodeInvalidInput, "path", nil)
	}
	absolute, err := filepath.Abs(path)
	if err != nil {
		return nil, domain.NewError(domain.CodeInvalidInput, "path", nil)
	}
	absolute = filepath.Clean(absolute)
	var forms []string
	if resolved, err := filepath.EvalSymlinks(absolute); err == nil {
		forms = append(forms, filepath.Clean(resolved))
	}
	if len(forms) == 0 || forms[0] != absolute {
		forms = append(forms, absolute)
	}
	return forms, nil
}

// shownContent is exactly what the user was shown: the path, the common
// directory, the remote hint, the state and every candidate project offered.
// Confirming recomputes it and compares; if anything changed in between,
// confirming fails with version_conflict and writes nothing.
type shownContent struct {
	Version    int          `json:"v"`
	Path       string       `json:"path"`
	CommonDir  string       `json:"common_dir"`
	RemoteHint string       `json:"remote_hint"`
	State      ProjectState `json:"state"`
	Candidates []domain.ID  `json:"candidates"`
}

// matchToken encodes the shown content without any key. It is not a
// credential: confirming still requires the trusted client entry point, and
// the content is readable by the caller. It can be read in another process
// because it is derived from what status showed, not from process memory.
func (d Dependencies) matchToken(resolved ResolvedPath, state ProjectState, candidates []Candidate) (string, error) {
	ids := make([]domain.ID, 0, len(candidates))
	for _, c := range candidates {
		ids = append(ids, c.ProjectID)
	}
	payload, err := json.Marshal(shownContent{
		Version:    matchTokenVersion,
		Path:       resolved.Path,
		CommonDir:  resolved.CommonDir,
		RemoteHint: resolved.RemoteHint,
		State:      state,
		Candidates: ids,
	})
	if err != nil {
		return "", err
	}
	return base64.RawURLEncoding.EncodeToString(payload), nil
}

// decodeMatchToken reads a token. Anything that is not a well-formed token of
// this version is invalid input.
func decodeMatchToken(token string) (shownContent, error) {
	invalid := domain.NewError(domain.CodeInvalidInput, "match_token", nil)
	raw, err := base64.RawURLEncoding.DecodeString(token)
	if err != nil {
		return shownContent{}, invalid
	}
	var content shownContent
	if err := json.Unmarshal(raw, &content); err != nil {
		return shownContent{}, invalid
	}
	if content.Version != matchTokenVersion || content.State == "" {
		return shownContent{}, invalid
	}
	return content, nil
}

func sameIDs(a, b []domain.ID) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

// confirmProjectLink is the write of status. It runs keyed by the idempotency
// key: the same key and request returns the first result, another request is
// idempotency_conflict, and a rejected write stores no key.
func (d Dependencies) confirmProjectLink(ctx context.Context, req StatusRequest) (*ProjectResult, error) {
	confirm := req.ConfirmProjectLink
	if confirm == nil {
		return nil, domain.NewError(domain.CodeInvalidInput, "confirm_project_link", nil)
	}
	if err := req.Actor.Validate(); err != nil {
		return nil, err
	}
	if strings.TrimSpace(req.IdempotencyKey) == "" {
		return nil, domain.NewError(domain.CodeInvalidInput, "idempotency_key", nil)
	}
	if strings.TrimSpace(confirm.MatchToken) == "" {
		return nil, domain.NewError(domain.CodeInvalidInput, "match_token", nil)
	}
	if strings.TrimSpace(confirm.Path) == "" {
		return nil, domain.NewError(domain.CodeInvalidInput, "path", nil)
	}
	if strings.TrimSpace(req.Path) != "" && req.Path != confirm.Path {
		return nil, domain.NewError(domain.CodeInvalidInput, "path", nil)
	}

	// The folder is inspected before the key is read: Git is never called
	// while the write transaction is open (D12), and a path carrying a secret
	// is refused before the key is touched (D13).
	resolved, err := d.inspect(ctx, confirm.Path)
	if err != nil {
		return nil, err
	}

	// The request is validated before the key is read, so an invalid request
	// never consumes the key even if the same key was stored before.
	return withIdempotency(ctx, d, "status.confirm_project_link", req.IdempotencyKey, req,
		func(ctx context.Context, tx port.MemoryTx) (*ProjectResult, error) {
			return d.applyConfirm(ctx, tx, req, confirm, resolved)
		})
}

func (d Dependencies) applyConfirm(ctx context.Context, tx port.MemoryTx, req StatusRequest, confirm *ConfirmProjectLinkRequest, resolved ResolvedPath) (*ProjectResult, error) {
	shown, err := decodeMatchToken(confirm.MatchToken)
	if err != nil {
		return nil, err
	}

	// Require the current state of the path to be exactly what the token was
	// built for. A valid token for another path is invalid input; the same
	// path whose state changed is a version conflict.
	if resolved.Path != shown.Path {
		return nil, domain.NewError(domain.CodeInvalidInput, "match_token", nil)
	}
	state, candidates, err := d.classify(ctx, tx, resolved)
	if err != nil {
		return nil, err
	}
	current := make([]domain.ID, 0, len(candidates))
	for _, c := range candidates {
		current = append(current, c.ProjectID)
	}
	if resolved.CommonDir != shown.CommonDir || resolved.RemoteHint != shown.RemoteHint ||
		state != shown.State || !sameIDs(current, shown.Candidates) {
		return nil, domain.NewError(domain.CodeVersionConflict, "match_token", nil)
	}

	target := confirm.ProjectID
	switch state {
	case ProjectStatePossibleMatch:
		if target == "" {
			// Without a choice only a single candidate is unambiguous.
			if len(candidates) != 1 {
				return nil, domain.NewError(domain.CodeInvalidInput, "project_id", nil)
			}
			target = candidates[0].ProjectID
		} else if !containsCandidate(candidates, target) {
			return nil, domain.NewError(domain.CodeInvalidInput, "project_id", nil)
		}
	case ProjectStateNew:
		if target == "" {
			return nil, domain.NewError(domain.CodeInvalidInput, "project_id", nil)
		}
		if _, err := tx.ProjectByID(ctx, target); err != nil {
			return nil, err
		}
	case ProjectStateLinked:
		// The folder already belongs to a project; confirming it adds nothing.
		location := candidates[0].Location
		return &ProjectResult{
			State:      ProjectStateLinked,
			ProjectID:  location.ProjectID,
			LocationID: location.ID,
			Path:       resolved.Path,
		}, nil
	}

	now := d.now()
	added, err := tx.AddProjectLocation(ctx, port.ProjectLocationRecord{
		ID:           d.IDs.NewID(),
		Version:      1,
		ProjectID:    target,
		Kind:         resolved.Kind(),
		Path:         resolved.Path,
		GitCommonDir: resolved.CommonDir,
		RemoteHint:   resolved.RemoteHint,
		CreatedAt:    now,
	})
	if err != nil {
		return nil, err
	}
	if err := tx.PutConfirmation(ctx, port.ConfirmationRecord{
		ID:         d.IDs.NewID(),
		Version:    1,
		ProjectID:  target,
		LocationID: added.ID,
		Action:     port.ActionConfirmProjectLink,
		PersonID:   req.Actor.PersonID,
		DeviceID:   req.Actor.DeviceID,
		CapturedAt: now,
		CreatedAt:  now,
	}); err != nil {
		return nil, err
	}
	return &ProjectResult{
		State:      ProjectStateLinked,
		ProjectID:  target,
		LocationID: added.ID,
		Path:       resolved.Path,
	}, nil
}

func containsCandidate(candidates []Candidate, id domain.ID) bool {
	for _, c := range candidates {
		if c.ProjectID == id {
			return true
		}
	}
	return false
}
