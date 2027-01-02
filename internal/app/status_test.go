package app

import (
	"context"
	"encoding/base64"
	"errors"
	"os"
	"os/exec"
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

func initRepo(t *testing.T, dir string, origin string) string {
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
	if origin != "" {
		runGit(t, dir, "remote", "add", "origin", origin)
	}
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

// harness bundles the in-memory store, the real Git inspector and the two
// entry points of D8.
type harness struct {
	store     *memStore
	inspector port.RepositoryInspector
	clock     *stepClock
	ids       *seqIDGen
	agent     *AgentEntry
	trusted   *TrustedClientEntry
}

func newHarness(t *testing.T) *harness {
	t.Helper()
	inspector, err := gitadapter.NewInspector(10 * time.Second)
	if err != nil {
		t.Fatalf("NewInspector: %v", err)
	}
	store := newMemStore()
	clock := newStepClock()
	ids := &seqIDGen{}
	deps := Dependencies{Store: store, Inspector: inspector, Clock: clock, IDs: ids, Detector: secretdetect.New(), SchemaVersion: 1}
	return &harness{
		store:     store,
		inspector: inspector,
		clock:     clock,
		ids:       ids,
		agent:     NewAgentEntry(deps),
		trusted:   NewTrustedClientEntry(deps),
	}
}

func agentActor() domain.Actor {
	return domain.Actor{Kind: domain.ActorAgent, AgentID: "agent-1", DeviceID: "device-1"}
}

func personActor() domain.Actor {
	return domain.Actor{Kind: domain.ActorPerson, PersonID: "person-1", DeviceID: "device-1"}
}

// createProject stores a project for path the way the first save does: it
// inspects the folder outside the transaction and creates the project with
// its first location inside it.
func (h *harness) createProject(t *testing.T, path string) (port.ProjectRecord, port.ProjectLocationRecord) {
	t.Helper()
	resolved, err := h.agent.deps.inspect(context.Background(), path)
	if err != nil {
		t.Fatalf("Inspect(%s): %v", path, err)
	}
	var project port.ProjectRecord
	var location port.ProjectLocationRecord
	err = h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		project, location, err = createProjectForResolved(ctx, tx, resolved, h.clock.Now().UTC(), h.ids)
		return err
	})
	if err != nil {
		t.Fatalf("CreateProjectForPath(%s): %v", path, err)
	}
	return project, location
}

func (h *harness) agentStatus(t *testing.T, req StatusRequest) (StatusResult, error) {
	t.Helper()
	req.Actor = agentActor()
	return h.agent.Status(context.Background(), req)
}

func requireCode(t *testing.T, err error, code domain.Code, field string) {
	t.Helper()
	if !domain.IsCode(err, code) {
		t.Fatalf("err = %v, want %s", err, code)
	}
	var e *domain.Error
	if !errors.As(err, &e) {
		t.Fatalf("err = %v, want *domain.Error", err)
	}
	if field != "" && e.Field != field {
		t.Errorf("err field = %q, want %q", e.Field, field)
	}
}

func TestStatusReportsVersionsAndCapabilities(t *testing.T) {
	h := newHarness(t)
	result, err := h.agentStatus(t, StatusRequest{})
	if err != nil {
		t.Fatalf("Status = %v", err)
	}
	if result.InterfaceVersion != 1 || InterfaceVersion != 1 {
		t.Errorf("InterfaceVersion = %d (const %d), want 1", result.InterfaceVersion, InterfaceVersion)
	}
	if result.SchemaVersion != 1 {
		t.Errorf("SchemaVersion = %d, want the store schema version 1 from the composition", result.SchemaVersion)
	}
	wantCaps := []string{"status", "confirm_project_link", "save", "search", "get", "history", "update", "pending", "resolve"}
	if !reflect.DeepEqual(result.Capabilities, wantCaps) {
		t.Errorf("Capabilities = %v, want %v", result.Capabilities, wantCaps)
	}
	for _, later := range []string{"link", "supersede", "delete", "curate", "cleanup"} {
		for _, cap := range result.Capabilities {
			if cap == later {
				t.Errorf("Capabilities contains %q which does not exist yet", later)
			}
		}
	}
	if result.Project != nil {
		t.Errorf("Project = %+v, want absent without path", result.Project)
	}
	if h.store.countProjects() != 0 || h.store.countLocations() != 0 {
		t.Error("status without path wrote to the store")
	}
}

func TestStatusReportsStoreSchemaVersion(t *testing.T) {
	h := newHarness(t)
	result, err := h.agentStatus(t, StatusRequest{})
	if err != nil {
		t.Fatalf("Status = %v", err)
	}
	if result.SchemaVersion != 1 {
		t.Errorf("SchemaVersion = %d, want 1 from the composition", result.SchemaVersion)
	}

	// The value comes from the opened store, not from the caller.
	store := newMemStore()
	deps := Dependencies{
		Store: store, Inspector: h.inspector, Clock: newStepClock(), IDs: &seqIDGen{},
		Detector: secretdetect.New(), SchemaVersion: 7,
	}
	other, err := NewAgentEntry(deps).Status(context.Background(), StatusRequest{Actor: agentActor()})
	if err != nil {
		t.Fatalf("Status = %v", err)
	}
	if other.SchemaVersion != 7 {
		t.Errorf("SchemaVersion = %d, want 7 from the composition", other.SchemaVersion)
	}
}

// TestStatusRejectsOutOfScopeInputs: curate is available since E6T5 (§13,
// §15), so an agent without path receives invalid_input on path (D-E6-3);
// cleanup still belongs to a person through the trusted entry, and an
// idempotency key without confirm or cleanup is still refused.
func TestStatusRejectsOutOfScopeInputs(t *testing.T) {
	h := newHarness(t)
	ctx := context.Background()
	_, err := h.agent.Status(ctx, StatusRequest{Actor: agentActor(), Curate: true})
	requireCode(t, err, domain.CodeInvalidInput, "path")
	// E5T4 (D-E5-14, T84b): cleanup belongs to a person through the trusted
	// entry, so an agent gets forbidden instead of the E4 invalid_input that
	// refused the option as unavailable; the refusal comes before any input
	// validation (no idempotency key here on purpose).
	_, err = h.agent.Status(ctx, StatusRequest{Actor: agentActor(), Cleanup: true})
	requireCode(t, err, domain.CodeForbidden, "cleanup")
	_, err = h.agent.Status(ctx, StatusRequest{Actor: agentActor(), IdempotencyKey: "key-without-confirm"})
	requireCode(t, err, domain.CodeInvalidInput, "idempotency_key")
}

func TestFolderWithoutGitIsRegisteredByAbsolutePath(t *testing.T) {
	base := t.TempDir()
	folder := filepath.Join(base, "notes")
	if err := os.MkdirAll(folder, 0o755); err != nil {
		t.Fatal(err)
	}
	h := newHarness(t)

	result, err := h.agentStatus(t, StatusRequest{Path: folder})
	if err != nil {
		t.Fatalf("Status = %v", err)
	}
	if result.Project == nil || result.Project.State != ProjectStateNew {
		t.Fatalf("Project = %+v, want state new", result.Project)
	}
	if result.Project.ProjectID != "" {
		t.Errorf("ProjectID = %q, want empty for a new path", result.Project.ProjectID)
	}
	if result.Project.MatchToken == "" {
		t.Error("MatchToken is empty; confirming a new path needs the token")
	}
	if h.store.countProjects() != 0 || h.store.countLocations() != 0 {
		t.Fatal("status with a new path created the project; only the first save creates it")
	}

	project, location := h.createProject(t, folder)
	if location.Kind != port.ProjectKindPath {
		t.Errorf("Kind = %q, want path", location.Kind)
	}
	if location.Path != realPath(t, folder) {
		t.Errorf("Location path = %q, want absolute resolved %q", location.Path, realPath(t, folder))
	}
	if location.GitCommonDir != "" || location.RemoteHint != "" {
		t.Errorf("Location = %+v, want no common dir or remote hint without Git", location)
	}

	link := filepath.Join(base, "link-to-notes")
	if err := os.Symlink(folder, link); err != nil {
		t.Skipf("symlinks unavailable: %v", err)
	}
	for _, p := range []string{folder, link, filepath.Join(folder, ".")} {
		res, err := h.agentStatus(t, StatusRequest{Path: p})
		if err != nil {
			t.Fatalf("Status(%s) = %v", p, err)
		}
		if res.Project.State != ProjectStateLinked {
			t.Errorf("Status(%s).State = %q, want linked", p, res.Project.State)
		}
		if res.Project.ProjectID != project.ID {
			t.Errorf("Status(%s).ProjectID = %q, want %q", p, res.Project.ProjectID, project.ID)
		}
		if res.Project.LocationID != location.ID {
			t.Errorf("Status(%s).LocationID = %q, want %q", p, res.Project.LocationID, location.ID)
		}
	}
}

func TestSameFolderNameIsNotIdentity(t *testing.T) {
	base := t.TempDir()
	first := initRepo(t, filepath.Join(base, "one", "project"), "")
	second := initRepo(t, filepath.Join(base, "two", "project"), "")
	h := newHarness(t)

	p1, l1 := h.createProject(t, first)
	p2, l2 := h.createProject(t, second)
	if p1.ID == p2.ID {
		t.Fatalf("both folders named project resolved to the same project %q", p1.ID)
	}
	if l1.ID == l2.ID {
		t.Fatal("locations share an id")
	}
	r1, err := h.agentStatus(t, StatusRequest{Path: first})
	if err != nil {
		t.Fatal(err)
	}
	r2, err := h.agentStatus(t, StatusRequest{Path: second})
	if err != nil {
		t.Fatal(err)
	}
	if r1.Project.ProjectID != p1.ID || r2.Project.ProjectID != p2.ID {
		t.Errorf("resolved %q and %q, want %q and %q", r1.Project.ProjectID, r2.Project.ProjectID, p1.ID, p2.ID)
	}
}

func TestWorktreesShareProject(t *testing.T) {
	base := t.TempDir()
	repo := initRepo(t, filepath.Join(base, "repo"), "")
	worktree := filepath.Join(base, "worktree")
	runGit(t, repo, "worktree", "add", "-q", worktree, "-b", "other")
	subdir := filepath.Join(worktree, "nested")
	if err := os.MkdirAll(subdir, 0o755); err != nil {
		t.Fatal(err)
	}
	h := newHarness(t)

	project, location := h.createProject(t, repo)
	if location.Kind != port.ProjectKindGit {
		t.Errorf("Kind = %q, want git", location.Kind)
	}
	if location.Path != realPath(t, repo) {
		t.Errorf("Location path = %q, want main worktree root %q", location.Path, realPath(t, repo))
	}
	if location.GitCommonDir != realPath(t, filepath.Join(repo, ".git")) {
		t.Errorf("GitCommonDir = %q, want %q", location.GitCommonDir, realPath(t, filepath.Join(repo, ".git")))
	}
	for _, p := range []string{repo, worktree, subdir, filepath.Join(repo, "file.txt", "..")} {
		res, err := h.agentStatus(t, StatusRequest{Path: p})
		if err != nil {
			t.Fatalf("Status(%s) = %v", p, err)
		}
		if res.Project.State != ProjectStateLinked {
			t.Errorf("Status(%s).State = %q, want linked", p, res.Project.State)
		}
		if res.Project.ProjectID != project.ID {
			t.Errorf("Status(%s).ProjectID = %q, want %q", p, res.Project.ProjectID, project.ID)
		}
	}
	if h.store.countProjects() != 1 || h.store.countLocations() != 1 {
		t.Errorf("worktrees added rows: projects=%d locations=%d", h.store.countProjects(), h.store.countLocations())
	}
}

func TestFolderInsideRepositoryBelongsToRepository(t *testing.T) {
	base := t.TempDir()
	repo := initRepo(t, filepath.Join(base, "repo"), "")
	subdir := filepath.Join(repo, "pkg", "sub")
	if err := os.MkdirAll(subdir, 0o755); err != nil {
		t.Fatal(err)
	}
	h := newHarness(t)

	res, err := h.agentStatus(t, StatusRequest{Path: subdir})
	if err != nil {
		t.Fatalf("Status(subdir) = %v", err)
	}
	if res.Project.State != ProjectStateNew {
		t.Fatalf("Status(subdir).State = %q, want new before the first save", res.Project.State)
	}

	// Creating from a subdirectory stores the repository root, not the subdir.
	project, location := h.createProject(t, subdir)
	if location.Path != realPath(t, repo) {
		t.Errorf("Location path = %q, want repository root %q", location.Path, realPath(t, repo))
	}
	res, err = h.agentStatus(t, StatusRequest{Path: subdir})
	if err != nil {
		t.Fatal(err)
	}
	if res.Project.State != ProjectStateLinked || res.Project.ProjectID != project.ID {
		t.Errorf("Status(subdir) = %+v, want linked to %q", res.Project, project.ID)
	}
}

func TestCloneIsPossibleMatchUntilPersonConfirms(t *testing.T) {
	base := t.TempDir()
	originURL := "https://github.com/org/shared.git"
	repo := initRepo(t, filepath.Join(base, "repo"), originURL)
	clone := filepath.Join(base, "clone")
	runGit(t, base, "clone", "-q", repo, clone)
	runGit(t, clone, "remote", "set-url", "origin", originURL)

	h := newHarness(t)
	project, originalLocation := h.createProject(t, repo)

	res, err := h.agentStatus(t, StatusRequest{Path: clone})
	if err != nil {
		t.Fatalf("Status(clone) = %v", err)
	}
	if res.Project.State != ProjectStatePossibleMatch {
		t.Fatalf("State = %q, want possible_match", res.Project.State)
	}
	if len(res.Project.Candidates) != 1 || res.Project.Candidates[0].ProjectID != project.ID {
		t.Fatalf("Candidates = %+v, want project %q", res.Project.Candidates, project.ID)
	}
	if res.Project.MatchToken == "" {
		t.Fatal("MatchToken is empty for possible_match")
	}
	if h.store.countLocations() != 1 || h.store.countConfirmations() != 0 {
		t.Fatal("a clone joined automatically without confirmation")
	}

	// Confirming as an agent is forbidden and writes nothing.
	token := res.Project.MatchToken
	_, err = h.agent.Status(context.Background(), StatusRequest{
		Actor:              agentActor(),
		Path:               clone,
		ConfirmProjectLink: &ConfirmProjectLinkRequest{Path: clone, MatchToken: token},
		IdempotencyKey:     "agent-confirm-1",
	})
	requireCode(t, err, domain.CodeForbidden, "confirm_project_link")
	if h.store.countLocations() != 1 || h.store.countConfirmations() != 0 || h.store.countIdempotencyKeys() != 0 {
		t.Fatal("the forbidden confirmation wrote to the store")
	}

	confirmed, err := h.trusted.Status(context.Background(), StatusRequest{
		Actor:              personActor(),
		Path:               clone,
		ConfirmProjectLink: &ConfirmProjectLinkRequest{Path: clone, MatchToken: token},
		IdempotencyKey:     "confirm-clone-1",
	})
	if err != nil {
		t.Fatalf("TrustedClient confirm = %v", err)
	}
	if confirmed.Project == nil || confirmed.Project.State != ProjectStateLinked {
		t.Fatalf("Project = %+v, want linked", confirmed.Project)
	}
	if confirmed.Project.ProjectID != project.ID {
		t.Errorf("ProjectID = %q, want %q", confirmed.Project.ProjectID, project.ID)
	}
	if confirmed.Project.LocationID == "" || confirmed.Project.LocationID == originalLocation.ID {
		t.Errorf("LocationID = %q, want a new location row", confirmed.Project.LocationID)
	}
	if h.store.countProjects() != 1 || h.store.countLocations() != 2 {
		t.Fatalf("confirm added projects=%d locations=%d, want 1 and 2", h.store.countProjects(), h.store.countLocations())
	}
	confirmations := h.store.state.confirmations
	if len(confirmations) != 1 {
		t.Fatalf("confirmations = %d, want 1", len(confirmations))
	}
	c := confirmations[0]
	if c.Action != port.ActionConfirmProjectLink || c.ProjectID != project.ID || c.LocationID != confirmed.Project.LocationID {
		t.Errorf("confirmation = %+v, want confirm_project_link for project %q and the new location", c, project.ID)
	}
	if c.PersonID != domain.ID("person-1") || c.DeviceID != domain.ID("device-1") {
		t.Errorf("confirmation actor = person %q device %q", c.PersonID, c.DeviceID)
	}

	// Both the clone and the original folder keep resolving to the project.
	for _, p := range []string{clone, repo} {
		res, err := h.agentStatus(t, StatusRequest{Path: p})
		if err != nil {
			t.Fatalf("Status(%s) = %v", p, err)
		}
		if res.Project.State != ProjectStateLinked || res.Project.ProjectID != project.ID {
			t.Errorf("Status(%s) = %+v, want linked to %q", p, res.Project, project.ID)
		}
	}
	locations := h.store.state.locations
	if len(locations) != 2 {
		t.Fatalf("locations = %d, want 2", len(locations))
	}
	if locations[0].ID != originalLocation.ID || locations[0].GitCommonDir != originalLocation.GitCommonDir {
		t.Errorf("the original location was rewritten: %+v", locations[0])
	}
	if locations[1].GitCommonDir != realPath(t, filepath.Join(clone, ".git")) || locations[1].Path != realPath(t, clone) {
		t.Errorf("clone location = %+v, want clone root and common dir", locations[1])
	}
	if locations[1].RemoteHint != "github.com/org/shared" {
		t.Errorf("clone RemoteHint = %q, want normalised hint", locations[1].RemoteHint)
	}
}

func TestMovedProjectIsConfirmedByPerson(t *testing.T) {
	base := t.TempDir()
	oldPath := filepath.Join(base, "old")
	if err := os.MkdirAll(oldPath, 0o755); err != nil {
		t.Fatal(err)
	}
	h := newHarness(t)
	project, _ := h.createProject(t, oldPath)

	newPath := filepath.Join(base, "new")
	if err := os.Rename(oldPath, newPath); err != nil {
		t.Fatal(err)
	}

	// The old location keeps resolving although the folder is gone.
	res, err := h.agentStatus(t, StatusRequest{Path: oldPath})
	if err != nil {
		t.Fatalf("Status(old) = %v, want linked without error", err)
	}
	if res.Project.State != ProjectStateLinked || res.Project.ProjectID != project.ID {
		t.Errorf("Status(old) = %+v, want linked to %q", res.Project, project.ID)
	}

	// The new folder is new; nothing joins automatically.
	res, err = h.agentStatus(t, StatusRequest{Path: newPath})
	if err != nil {
		t.Fatalf("Status(new) = %v", err)
	}
	if res.Project.State != ProjectStateNew || res.Project.MatchToken == "" {
		t.Fatalf("Status(new) = %+v, want new with a match_token", res.Project)
	}
	if h.store.countLocations() != 1 {
		t.Fatal("status joined the moved folder without confirmation")
	}

	// The person chooses the existing project to link the new folder to.
	confirmed, err := h.trusted.Status(context.Background(), StatusRequest{
		Actor: personActor(),
		Path:  newPath,
		ConfirmProjectLink: &ConfirmProjectLinkRequest{
			Path: newPath, MatchToken: res.Project.MatchToken, ProjectID: project.ID,
		},
		IdempotencyKey: "confirm-move-1",
	})
	if err != nil {
		t.Fatalf("confirm move = %v", err)
	}
	if confirmed.Project.ProjectID != project.ID || confirmed.Project.State != ProjectStateLinked {
		t.Errorf("confirm result = %+v, want linked to %q", confirmed.Project, project.ID)
	}
	if h.store.countProjects() != 1 || h.store.countLocations() != 2 {
		t.Fatalf("projects=%d locations=%d, want 1 and 2", h.store.countProjects(), h.store.countLocations())
	}
	for _, p := range []string{newPath, oldPath} {
		res, err := h.agentStatus(t, StatusRequest{Path: p})
		if err != nil {
			t.Fatalf("Status(%s) = %v", p, err)
		}
		if res.Project.State != ProjectStateLinked || res.Project.ProjectID != project.ID {
			t.Errorf("Status(%s) = %+v, want linked to %q", p, res.Project, project.ID)
		}
	}
}

func TestMovedGitRepositoryIsPossibleMatch(t *testing.T) {
	base := t.TempDir()
	oldPath := initRepo(t, filepath.Join(base, "old"), "git@GitHub.com:Org/Repo.git")
	h := newHarness(t)
	project, _ := h.createProject(t, oldPath)

	newPath := filepath.Join(base, "new")
	if err := os.Rename(oldPath, newPath); err != nil {
		t.Fatal(err)
	}

	res, err := h.agentStatus(t, StatusRequest{Path: newPath})
	if err != nil {
		t.Fatalf("Status(new) = %v", err)
	}
	if res.Project.State != ProjectStatePossibleMatch {
		t.Fatalf("State = %q, want possible_match for a moved repository with a known remote", res.Project.State)
	}
	if len(res.Project.Candidates) != 1 || res.Project.Candidates[0].ProjectID != project.ID {
		t.Fatalf("Candidates = %+v, want %q", res.Project.Candidates, project.ID)
	}
	confirmed, err := h.trusted.Status(context.Background(), StatusRequest{
		Actor: personActor(),
		Path:  newPath,
		ConfirmProjectLink: &ConfirmProjectLinkRequest{
			Path: newPath, MatchToken: res.Project.MatchToken,
		},
		IdempotencyKey: "confirm-git-move-1",
	})
	if err != nil {
		t.Fatalf("confirm = %v", err)
	}
	if confirmed.Project.ProjectID != project.ID {
		t.Errorf("ProjectID = %q, want %q", confirmed.Project.ProjectID, project.ID)
	}
	for _, p := range []string{newPath, oldPath} {
		res, err := h.agentStatus(t, StatusRequest{Path: p})
		if err != nil {
			t.Fatalf("Status(%s) = %v", p, err)
		}
		if res.Project.State != ProjectStateLinked || res.Project.ProjectID != project.ID {
			t.Errorf("Status(%s) = %+v, want linked to %q", p, res.Project, project.ID)
		}
	}
}

func TestChangedRemoteIsPossibleMatch(t *testing.T) {
	base := t.TempDir()
	repo := initRepo(t, filepath.Join(base, "repo"), "https://github.com/org/one.git")
	h := newHarness(t)
	project, firstLocation := h.createProject(t, repo)

	runGit(t, repo, "remote", "set-url", "origin", "ssh://git@github.com/org/two.git")
	res, err := h.agentStatus(t, StatusRequest{Path: repo})
	if err != nil {
		t.Fatalf("Status = %v", err)
	}
	if res.Project.State != ProjectStatePossibleMatch {
		t.Fatalf("State = %q, want possible_match when the remote changed", res.Project.State)
	}
	if len(res.Project.Candidates) != 1 || res.Project.Candidates[0].ProjectID != project.ID {
		t.Fatalf("Candidates = %+v, want %q", res.Project.Candidates, project.ID)
	}
	if res.Project.Candidates[0].Reason != CandidateRemoteChanged {
		t.Errorf("Candidate reason = %q, want %q", res.Project.Candidates[0].Reason, CandidateRemoteChanged)
	}

	confirmed, err := h.trusted.Status(context.Background(), StatusRequest{
		Actor: personActor(),
		Path:  repo,
		ConfirmProjectLink: &ConfirmProjectLinkRequest{
			Path: repo, MatchToken: res.Project.MatchToken,
		},
		IdempotencyKey: "confirm-remote-1",
	})
	if err != nil {
		t.Fatalf("confirm = %v", err)
	}
	if confirmed.Project.ProjectID != project.ID {
		t.Errorf("ProjectID = %q, want %q", confirmed.Project.ProjectID, project.ID)
	}
	if h.store.countProjects() != 1 || h.store.countLocations() != 2 {
		t.Fatalf("projects=%d locations=%d, want 1 and 2", h.store.countProjects(), h.store.countLocations())
	}
	// The old row keeps the old remote; only the newest row is compared.
	locations := h.store.state.locations
	if locations[0].ID != firstLocation.ID || locations[0].RemoteHint != "github.com/org/one" {
		t.Errorf("old location was rewritten: %+v", locations[0])
	}
	if locations[1].GitCommonDir != firstLocation.GitCommonDir || locations[1].RemoteHint != "github.com/org/two" {
		t.Errorf("new location = %+v, want same common dir with the new remote", locations[1])
	}

	// Now the repository resolves without silence.
	res, err = h.agentStatus(t, StatusRequest{Path: repo})
	if err != nil {
		t.Fatal(err)
	}
	if res.Project.State != ProjectStateLinked || res.Project.ProjectID != project.ID {
		t.Errorf("after confirming: %+v, want linked to %q", res.Project, project.ID)
	}

	// A repository without any remote on either side has nothing to compare.
	noRemote := initRepo(t, filepath.Join(base, "noremote"), "")
	h.createProject(t, noRemote)
	res, err = h.agentStatus(t, StatusRequest{Path: noRemote})
	if err != nil {
		t.Fatal(err)
	}
	if res.Project.State != ProjectStateLinked {
		t.Errorf("without any remote: %q, want linked", res.Project.State)
	}
}

func TestMatchTokenRejections(t *testing.T) {
	base := t.TempDir()
	originURL := "https://github.com/org/shared.git"
	repo := initRepo(t, filepath.Join(base, "repo"), originURL)
	clone := filepath.Join(base, "clone")
	runGit(t, base, "clone", "-q", repo, clone)
	runGit(t, clone, "remote", "set-url", "origin", originURL)
	other := filepath.Join(base, "other")
	if err := os.MkdirAll(other, 0o755); err != nil {
		t.Fatal(err)
	}
	h := newHarness(t)
	project, _ := h.createProject(t, repo)

	res, err := h.agentStatus(t, StatusRequest{Path: clone})
	if err != nil {
		t.Fatal(err)
	}
	token := res.Project.MatchToken

	t.Run("token of another path", func(t *testing.T) {
		_, err := h.trusted.Status(context.Background(), StatusRequest{
			Actor: personActor(),
			Path:  other,
			ConfirmProjectLink: &ConfirmProjectLinkRequest{
				Path: other, MatchToken: token, ProjectID: project.ID,
			},
			IdempotencyKey: "confirm-other-1",
		})
		requireCode(t, err, domain.CodeInvalidInput, "match_token")
	})

	t.Run("request path differs from confirm path", func(t *testing.T) {
		_, err := h.trusted.Status(context.Background(), StatusRequest{
			Actor: personActor(),
			Path:  clone,
			ConfirmProjectLink: &ConfirmProjectLinkRequest{
				Path: other, MatchToken: token,
			},
			IdempotencyKey: "confirm-other-2",
		})
		requireCode(t, err, domain.CodeInvalidInput, "path")
	})

	t.Run("tampered token", func(t *testing.T) {
		raw, err := base64.RawURLEncoding.DecodeString(token)
		if err != nil {
			t.Fatalf("decode token: %v", err)
		}
		raw[len(raw)-1] ^= 0xff
		tampered := base64.RawURLEncoding.EncodeToString(raw)
		_, err = h.trusted.Status(context.Background(), StatusRequest{
			Actor:              personActor(),
			Path:               clone,
			ConfirmProjectLink: &ConfirmProjectLinkRequest{Path: clone, MatchToken: tampered},
			IdempotencyKey:     "confirm-tampered-1",
		})
		requireCode(t, err, domain.CodeInvalidInput, "match_token")
	})

	t.Run("candidate of the token differs from requested project", func(t *testing.T) {
		otherProject, _ := h.createProject(t, other)
		_, err := h.trusted.Status(context.Background(), StatusRequest{
			Actor: personActor(),
			Path:  clone,
			ConfirmProjectLink: &ConfirmProjectLinkRequest{
				Path: clone, MatchToken: token, ProjectID: otherProject.ID,
			},
			IdempotencyKey: "confirm-wrong-project-1",
		})
		requireCode(t, err, domain.CodeInvalidInput, "project_id")
	})

	if h.store.countConfirmations() != 0 || h.store.countLocations() != 2 {
		t.Fatalf("rejected confirmations wrote: confirmations=%d locations=%d", h.store.countConfirmations(), h.store.countLocations())
	}
	if h.store.countIdempotencyKeys() != 0 {
		t.Fatalf("rejected confirmations stored %d idempotency keys, want 0", h.store.countIdempotencyKeys())
	}
}

func TestChangedStateBetweenStatusAndConfirmIsVersionConflict(t *testing.T) {
	base := t.TempDir()
	folder := filepath.Join(base, "notes")
	if err := os.MkdirAll(folder, 0o755); err != nil {
		t.Fatal(err)
	}
	h := newHarness(t)

	res, err := h.agentStatus(t, StatusRequest{Path: folder})
	if err != nil {
		t.Fatal(err)
	}
	// Another writer created the project between the status and the confirm.
	project, _ := h.createProject(t, folder)

	_, err = h.trusted.Status(context.Background(), StatusRequest{
		Actor: personActor(),
		Path:  folder,
		ConfirmProjectLink: &ConfirmProjectLinkRequest{
			Path: folder, MatchToken: res.Project.MatchToken, ProjectID: project.ID,
		},
		IdempotencyKey: "confirm-stale-1",
	})
	requireCode(t, err, domain.CodeVersionConflict, "")
	if h.store.countConfirmations() != 0 || h.store.countLocations() != 1 || h.store.countIdempotencyKeys() != 0 {
		t.Fatalf("a conflicting confirm wrote: confirmations=%d locations=%d keys=%d",
			h.store.countConfirmations(), h.store.countLocations(), h.store.countIdempotencyKeys())
	}

	t.Run("remote changed after status", func(t *testing.T) {
		repo := initRepo(t, filepath.Join(base, "repo"), "https://github.com/org/one.git")
		h.createProject(t, repo)
		runGit(t, repo, "remote", "set-url", "origin", "https://github.com/org/two.git")
		seen, err := h.agentStatus(t, StatusRequest{Path: repo})
		if err != nil {
			t.Fatal(err)
		}
		runGit(t, repo, "remote", "set-url", "origin", "https://github.com/org/three.git")
		before := h.store.countLocations()
		_, err = h.trusted.Status(context.Background(), StatusRequest{
			Actor: personActor(),
			Path:  repo,
			ConfirmProjectLink: &ConfirmProjectLinkRequest{
				Path: repo, MatchToken: seen.Project.MatchToken,
			},
			IdempotencyKey: "confirm-stale-remote",
		})
		requireCode(t, err, domain.CodeVersionConflict, "")
		if h.store.countLocations() != before {
			t.Error("a conflicting confirm added a location")
		}
	})
}

func TestConfirmValidationAndIdempotency(t *testing.T) {
	base := t.TempDir()
	repo := initRepo(t, filepath.Join(base, "repo"), "https://github.com/Org/Repo.git")
	h := newHarness(t)
	project, _ := h.createProject(t, repo)

	// The clone has no common directory of its own, so it is only a candidate.
	clone := initRepo(t, filepath.Join(base, "clone"), "git@github.com:Org/Repo")
	seen, err := h.agentStatus(t, StatusRequest{Path: clone})
	if err != nil {
		t.Fatal(err)
	}
	if seen.Project.State != ProjectStatePossibleMatch {
		t.Fatalf("State = %q, want possible_match", seen.Project.State)
	}
	token := seen.Project.MatchToken

	t.Run("missing idempotency key", func(t *testing.T) {
		_, err := h.trusted.Status(context.Background(), StatusRequest{
			Actor: personActor(),
			Path:  clone,
			ConfirmProjectLink: &ConfirmProjectLinkRequest{
				Path: clone, MatchToken: token,
			},
		})
		requireCode(t, err, domain.CodeInvalidInput, "idempotency_key")
	})

	t.Run("missing match token", func(t *testing.T) {
		_, err := h.trusted.Status(context.Background(), StatusRequest{
			Actor: personActor(),
			Path:  clone,
			ConfirmProjectLink: &ConfirmProjectLinkRequest{
				Path: clone, ProjectID: project.ID,
			},
			IdempotencyKey: "confirm-no-token",
		})
		requireCode(t, err, domain.CodeInvalidInput, "match_token")
	})

	t.Run("new path needs a project to link to", func(t *testing.T) {
		folder := filepath.Join(base, "newfolder")
		if err := os.MkdirAll(folder, 0o755); err != nil {
			t.Fatal(err)
		}
		seen, err := h.agentStatus(t, StatusRequest{Path: folder})
		if err != nil {
			t.Fatal(err)
		}
		_, err = h.trusted.Status(context.Background(), StatusRequest{
			Actor: personActor(),
			Path:  folder,
			ConfirmProjectLink: &ConfirmProjectLinkRequest{
				Path: folder, MatchToken: seen.Project.MatchToken,
			},
			IdempotencyKey: "confirm-no-project",
		})
		requireCode(t, err, domain.CodeInvalidInput, "project_id")

		_, err = h.trusted.Status(context.Background(), StatusRequest{
			Actor: personActor(),
			Path:  folder,
			ConfirmProjectLink: &ConfirmProjectLinkRequest{
				Path: folder, MatchToken: seen.Project.MatchToken, ProjectID: "no-such-project",
			},
			IdempotencyKey: "confirm-unknown-project",
		})
		requireCode(t, err, domain.CodeNotFound, "project_id")
	})

	// A rejected write stores no key: the same key is evaluated again.
	_, err = h.trusted.Status(context.Background(), StatusRequest{
		Actor: personActor(),
		Path:  clone,
		ConfirmProjectLink: &ConfirmProjectLinkRequest{
			Path: clone, MatchToken: "not-a-token", ProjectID: project.ID,
		},
		IdempotencyKey: "confirm-reused-key",
	})
	requireCode(t, err, domain.CodeInvalidInput, "match_token")
	if h.store.countIdempotencyKeys() != 0 {
		t.Fatal("a rejected write stored an idempotency key")
	}

	request := StatusRequest{
		Actor: personActor(),
		Path:  clone,
		ConfirmProjectLink: &ConfirmProjectLinkRequest{
			Path: clone, MatchToken: token,
		},
		IdempotencyKey: "confirm-reused-key",
	}
	first, err := h.trusted.Status(context.Background(), request)
	if err != nil {
		t.Fatalf("first confirm = %v", err)
	}
	firstLocations := h.store.countLocations()
	firstConfirmations := h.store.countConfirmations()

	again, err := h.trusted.Status(context.Background(), request)
	if err != nil {
		t.Fatalf("retry confirm = %v", err)
	}
	if again.Project.ProjectID != first.Project.ProjectID || again.Project.LocationID != first.Project.LocationID {
		t.Errorf("retry result = %+v, want the first %+v", again.Project, first.Project)
	}
	if h.store.countLocations() != firstLocations || h.store.countConfirmations() != firstConfirmations {
		t.Errorf("retry duplicated the write: locations %d->%d confirmations %d->%d",
			firstLocations, h.store.countLocations(), firstConfirmations, h.store.countConfirmations())
	}
	if h.store.countIdempotencyKeys() != 1 {
		t.Errorf("idempotency keys = %d, want 1", h.store.countIdempotencyKeys())
	}

	// Same key with a different request is a conflict and writes nothing.
	other := filepath.Join(base, "other")
	if err := os.MkdirAll(other, 0o755); err != nil {
		t.Fatal(err)
	}
	otherSeen, err := h.agentStatus(t, StatusRequest{Path: other})
	if err != nil {
		t.Fatal(err)
	}
	_, err = h.trusted.Status(context.Background(), StatusRequest{
		Actor: personActor(),
		Path:  other,
		ConfirmProjectLink: &ConfirmProjectLinkRequest{
			Path: other, MatchToken: otherSeen.Project.MatchToken, ProjectID: project.ID,
		},
		IdempotencyKey: "confirm-reused-key",
	})
	requireCode(t, err, domain.CodeIdempotencyConflict, "")
	if h.store.countLocations() != firstLocations || h.store.countConfirmations() != firstConfirmations {
		t.Error("an idempotency conflict wrote to the store")
	}
}

func TestRemovedFolderIsNotAnErrorForExistingProject(t *testing.T) {
	base := t.TempDir()
	folder := filepath.Join(base, "gone")
	if err := os.MkdirAll(folder, 0o755); err != nil {
		t.Fatal(err)
	}
	h := newHarness(t)
	project, _ := h.createProject(t, folder)
	moved := filepath.Join(base, "moved-away")
	if err := os.Rename(folder, moved); err != nil {
		t.Fatal(err)
	}
	res, err := h.agentStatus(t, StatusRequest{Path: folder})
	if err != nil {
		t.Fatalf("Status(removed folder) = %v, want linked without error", err)
	}
	if res.Project.State != ProjectStateLinked || res.Project.ProjectID != project.ID {
		t.Errorf("Status(removed folder) = %+v, want linked to %q", res.Project, project.ID)
	}

	// An unknown missing folder is not_found, not a new project.
	_, err = h.agentStatus(t, StatusRequest{Path: filepath.Join(base, "never-existed")})
	requireCode(t, err, domain.CodeNotFound, "path")
}

type errInspector struct {
	port.RepositoryInspector
	err error
}

func (e errInspector) CommonDir(context.Context, string) (string, error) { return "", e.err }
func (e errInspector) WorktreeRoot(context.Context, string) (string, error) {
	return "", e.err
}
func (e errInspector) MainWorktreeRoot(context.Context, string) (string, error) {
	return "", e.err
}
func (e errInspector) RemoteHint(context.Context, string) (string, error) { return "", e.err }

func TestInspectorFailureIsNotReportedAsNotARepository(t *testing.T) {
	folder := filepath.Join(t.TempDir(), "repo")
	if err := os.MkdirAll(folder, 0o755); err != nil {
		t.Fatal(err)
	}
	refusal := errors.New("git refused: dubious ownership")
	store := newMemStore()
	deps := Dependencies{
		Store:     store,
		Inspector: errInspector{RepositoryInspector: nil, err: refusal},
		Clock:     newStepClock(),
		IDs:       &seqIDGen{},
		Detector:  secretdetect.New(),
	}
	entry := NewAgentEntry(deps)
	_, err := entry.Status(context.Background(), StatusRequest{Actor: agentActor(), Path: folder})
	if !errors.Is(err, refusal) {
		t.Fatalf("Status = %v, want the inspector failure", err)
	}
	if domain.IsCode(err, domain.CodeNotFound) {
		t.Fatal("an inspector failure was reported as not_found")
	}
}

func TestEntryPointsFixActorKind(t *testing.T) {
	base := t.TempDir()
	folder := filepath.Join(base, "notes")
	if err := os.MkdirAll(folder, 0o755); err != nil {
		t.Fatal(err)
	}
	h := newHarness(t)

	// An agent that claims to be a person is still an agent: without an
	// agent_id the request is invalid.
	_, err := h.agent.Status(context.Background(), StatusRequest{
		Actor: domain.Actor{Kind: domain.ActorPerson, PersonID: "person-1", DeviceID: "device-1"},
	})
	requireCode(t, err, domain.CodeInvalidInput, "agent_id")

	// With an agent_id, the same claimed person actor succeeds as an agent.
	if _, err := h.agent.Status(context.Background(), StatusRequest{
		Actor: domain.Actor{Kind: domain.ActorPerson, PersonID: "person-1", AgentID: "agent-1", DeviceID: "device-1"},
	}); err != nil {
		t.Fatalf("agent entry with agent_id = %v", err)
	}

	// The trusted client always acts as a person: without person_id it fails,
	// even if it claims to be an agent.
	_, err = h.trusted.Status(context.Background(), StatusRequest{
		Actor: domain.Actor{Kind: domain.ActorAgent, AgentID: "agent-1", DeviceID: "device-1"},
	})
	requireCode(t, err, domain.CodeInvalidInput, "person_id")

	if _, err := h.trusted.Status(context.Background(), StatusRequest{
		Actor: domain.Actor{Kind: domain.ActorAgent, PersonID: "person-1", AgentID: "agent-1", DeviceID: "device-1"},
		Path:  folder,
	}); err != nil {
		t.Fatalf("trusted entry with person_id = %v", err)
	}

	// Missing device_id fails on both entry points.
	_, err = h.agent.Status(context.Background(), StatusRequest{
		Actor: domain.Actor{AgentID: "agent-1"},
	})
	requireCode(t, err, domain.CodeInvalidInput, "device_id")
	_, err = h.trusted.Status(context.Background(), StatusRequest{
		Actor: domain.Actor{PersonID: "person-1"},
	})
	requireCode(t, err, domain.CodeInvalidInput, "device_id")
}

func TestAgentEntryForbidsConfirmProjectLink(t *testing.T) {
	base := t.TempDir()
	folder := filepath.Join(base, "notes")
	if err := os.MkdirAll(folder, 0o755); err != nil {
		t.Fatal(err)
	}
	h := newHarness(t)
	seen, err := h.agentStatus(t, StatusRequest{Path: folder})
	if err != nil {
		t.Fatal(err)
	}
	_, err = h.agent.Status(context.Background(), StatusRequest{
		Actor: agentActor(),
		Path:  folder,
		ConfirmProjectLink: &ConfirmProjectLinkRequest{
			Path: folder, MatchToken: seen.Project.MatchToken,
		},
		IdempotencyKey: "agent-confirm",
	})
	requireCode(t, err, domain.CodeForbidden, "confirm_project_link")
	if h.store.countProjects() != 0 || h.store.countLocations() != 0 ||
		h.store.countConfirmations() != 0 || h.store.countIdempotencyKeys() != 0 {
		t.Fatal("an agent confirmation wrote to the store")
	}
}

// status in one process and confirm in another: the token carries no key, so
// two independently built Dependencies over the same store agree.
func TestMatchTokenSurvivesProcessChange(t *testing.T) {
	base := t.TempDir()
	originURL := "https://github.com/org/shared.git"
	repo := initRepo(t, filepath.Join(base, "repo"), originURL)
	clone := filepath.Join(base, "clone")
	runGit(t, base, "clone", "-q", repo, clone)
	runGit(t, clone, "remote", "set-url", "origin", originURL)
	h := newHarness(t)
	project, _ := h.createProject(t, repo)

	seen, err := h.agentStatus(t, StatusRequest{Path: clone})
	if err != nil {
		t.Fatal(err)
	}
	if seen.Project.State != ProjectStatePossibleMatch {
		t.Fatalf("State = %q, want possible_match", seen.Project.State)
	}

	// Another process: fresh entry points over the same store and a fresh
	// inspector, with nothing shared in memory.
	inspector, err := gitadapter.NewInspector(10 * time.Second)
	if err != nil {
		t.Fatal(err)
	}
	otherProcess := NewTrustedClientEntry(Dependencies{
		Store: h.store, Inspector: inspector, Clock: newStepClock(), IDs: &seqIDGen{},
		Detector: secretdetect.New(), SchemaVersion: 1,
	})
	confirmed, err := otherProcess.Status(context.Background(), StatusRequest{
		Actor: personActor(),
		Path:  clone,
		ConfirmProjectLink: &ConfirmProjectLinkRequest{
			Path: clone, MatchToken: seen.Project.MatchToken,
		},
		IdempotencyKey: "cross-process-1",
	})
	if err != nil {
		t.Fatalf("confirm in another process = %v", err)
	}
	if confirmed.Project.ProjectID != project.ID || confirmed.Project.State != ProjectStateLinked {
		t.Errorf("confirm result = %+v, want linked to %q", confirmed.Project, project.ID)
	}

	t.Run("malformed token", func(t *testing.T) {
		other := filepath.Join(base, "other")
		if err := os.MkdirAll(other, 0o755); err != nil {
			t.Fatal(err)
		}
		seen, err := h.agentStatus(t, StatusRequest{Path: other})
		if err != nil {
			t.Fatal(err)
		}
		for _, bad := range []string{"not-base64!!", "e30", "{}", seen.Project.MatchToken + "AAAA"} {
			_, err = h.trusted.Status(context.Background(), StatusRequest{
				Actor: personActor(),
				Path:  other,
				ConfirmProjectLink: &ConfirmProjectLinkRequest{
					Path: other, MatchToken: bad, ProjectID: project.ID,
				},
				IdempotencyKey: "malformed-" + bad,
			})
			requireCode(t, err, domain.CodeInvalidInput, "match_token")
		}
	})

	t.Run("token of another path", func(t *testing.T) {
		other := filepath.Join(base, "other-token")
		if err := os.MkdirAll(other, 0o755); err != nil {
			t.Fatal(err)
		}
		_, err := h.trusted.Status(context.Background(), StatusRequest{
			Actor: personActor(),
			Path:  other,
			ConfirmProjectLink: &ConfirmProjectLinkRequest{
				Path: other, MatchToken: seen.Project.MatchToken, ProjectID: project.ID,
			},
			IdempotencyKey: "other-path-token",
		})
		requireCode(t, err, domain.CodeInvalidInput, "match_token")
	})
}

func TestFolderWithoutGitThatGetsGitIsPossibleMatch(t *testing.T) {
	base := t.TempDir()
	folder := filepath.Join(base, "notes")
	if err := os.MkdirAll(folder, 0o755); err != nil {
		t.Fatal(err)
	}
	h := newHarness(t)
	project, _ := h.createProject(t, folder)

	runGit(t, folder, "init", "-q", "-b", "main")

	res, err := h.agentStatus(t, StatusRequest{Path: folder})
	if err != nil {
		t.Fatalf("Status = %v", err)
	}
	if res.Project.State != ProjectStatePossibleMatch {
		t.Fatalf("State = %q, want possible_match: the folder has a known path location but now is a repository", res.Project.State)
	}
	if len(res.Project.Candidates) != 1 || res.Project.Candidates[0].ProjectID != project.ID {
		t.Fatalf("Candidates = %+v, want %q", res.Project.Candidates, project.ID)
	}
	if res.Project.Candidates[0].Reason != CandidateSamePath {
		t.Errorf("Reason = %q, want %q", res.Project.Candidates[0].Reason, CandidateSamePath)
	}
	if res.Project.MatchToken == "" {
		t.Fatal("MatchToken is empty")
	}

	confirmed, err := h.trusted.Status(context.Background(), StatusRequest{
		Actor: personActor(),
		Path:  folder,
		ConfirmProjectLink: &ConfirmProjectLinkRequest{
			Path: folder, MatchToken: res.Project.MatchToken,
		},
		IdempotencyKey: "confirm-git-init-1",
	})
	if err != nil {
		t.Fatalf("confirm = %v", err)
	}
	if confirmed.Project.ProjectID != project.ID || confirmed.Project.State != ProjectStateLinked {
		t.Errorf("confirm result = %+v, want linked to %q", confirmed.Project, project.ID)
	}
	if h.store.countProjects() != 1 || h.store.countLocations() != 2 {
		t.Fatalf("projects=%d locations=%d, want 1 and 2", h.store.countProjects(), h.store.countLocations())
	}
	locations := h.store.state.locations
	if locations[0].Kind != port.ProjectKindPath {
		t.Errorf("old location kind = %q, want path", locations[0].Kind)
	}
	if locations[1].Kind != port.ProjectKindGit || locations[1].GitCommonDir != realPath(t, filepath.Join(folder, ".git")) {
		t.Errorf("new location = %+v, want git location with the new common dir", locations[1])
	}
	// Both resolve to the same project.
	res, err = h.agentStatus(t, StatusRequest{Path: folder})
	if err != nil {
		t.Fatal(err)
	}
	if res.Project.State != ProjectStateLinked || res.Project.ProjectID != project.ID {
		t.Errorf("after confirm: %+v, want linked to %q", res.Project, project.ID)
	}
	// If the repository goes away the newest row for the path is the Git one,
	// so status offers the same project again instead of hiding the change.
	if err := os.RemoveAll(filepath.Join(folder, ".git")); err != nil {
		t.Fatal(err)
	}
	res, err = h.agentStatus(t, StatusRequest{Path: folder})
	if err != nil {
		t.Fatal(err)
	}
	if res.Project.State != ProjectStatePossibleMatch ||
		len(res.Project.Candidates) != 1 || res.Project.Candidates[0].ProjectID != project.ID ||
		res.Project.Candidates[0].Reason != CandidateNoGit {
		t.Errorf("after removing .git: %+v, want possible_match of %q with reason %q", res.Project, project.ID, CandidateNoGit)
	}
}

func TestGitLocationThatLosesItsRepositoryIsPossibleMatch(t *testing.T) {
	base := t.TempDir()
	repo := initRepo(t, filepath.Join(base, "repo"), "")
	h := newHarness(t)
	project, _ := h.createProject(t, repo)

	if err := os.RemoveAll(filepath.Join(repo, ".git")); err != nil {
		t.Fatal(err)
	}

	res, err := h.agentStatus(t, StatusRequest{Path: repo})
	if err != nil {
		t.Fatalf("Status = %v", err)
	}
	if res.Project.State != ProjectStatePossibleMatch {
		t.Fatalf("State = %q, want possible_match: a known Git location whose folder is no longer a repository", res.Project.State)
	}
	if len(res.Project.Candidates) != 1 || res.Project.Candidates[0].ProjectID != project.ID {
		t.Fatalf("Candidates = %+v, want %q", res.Project.Candidates, project.ID)
	}
	if res.Project.Candidates[0].Reason != CandidateNoGit {
		t.Errorf("Reason = %q, want %q", res.Project.Candidates[0].Reason, CandidateNoGit)
	}
	if h.store.countLocations() != 1 || h.store.countConfirmations() != 0 {
		t.Fatal("status joined the folder without confirmation")
	}
}

func TestSeveralCandidatesAreAllOfferedAndTokenBindsTheList(t *testing.T) {
	base := t.TempDir()
	originURL := "https://github.com/org/shared.git"
	first := initRepo(t, filepath.Join(base, "first"), originURL)
	second := initRepo(t, filepath.Join(base, "second"), originURL)
	clone := filepath.Join(base, "clone")
	runGit(t, base, "clone", "-q", first, clone)
	runGit(t, clone, "remote", "set-url", "origin", originURL)
	h := newHarness(t)
	p1, _ := h.createProject(t, first)
	p2, _ := h.createProject(t, second)

	res, err := h.agentStatus(t, StatusRequest{Path: clone})
	if err != nil {
		t.Fatal(err)
	}
	if res.Project.State != ProjectStatePossibleMatch {
		t.Fatalf("State = %q, want possible_match", res.Project.State)
	}
	if len(res.Project.Candidates) != 2 {
		t.Fatalf("Candidates = %+v, want both projects sharing the remote", res.Project.Candidates)
	}
	if res.Project.Candidates[0].ProjectID != p2.ID || res.Project.Candidates[1].ProjectID != p1.ID {
		t.Errorf("Candidates = %q, %q; want most recent first: %q, %q",
			res.Project.Candidates[0].ProjectID, res.Project.Candidates[1].ProjectID, p2.ID, p1.ID)
	}
	for _, c := range res.Project.Candidates {
		if c.Reason != CandidateSameRemote {
			t.Errorf("Reason = %q, want %q", c.Reason, CandidateSameRemote)
		}
	}
	if res.Project.MatchToken == "" {
		t.Fatal("MatchToken is empty")
	}

	// The person picks the older project, which is not the first candidate.
	confirmed, err := h.trusted.Status(context.Background(), StatusRequest{
		Actor: personActor(),
		Path:  clone,
		ConfirmProjectLink: &ConfirmProjectLinkRequest{
			Path: clone, MatchToken: res.Project.MatchToken, ProjectID: p1.ID,
		},
		IdempotencyKey: "confirm-among-several-1",
	})
	if err != nil {
		t.Fatalf("confirm = %v", err)
	}
	if confirmed.Project.ProjectID != p1.ID {
		t.Errorf("ProjectID = %q, want the chosen %q", confirmed.Project.ProjectID, p1.ID)
	}

	t.Run("a project outside the offered list is rejected", func(t *testing.T) {
		other := initRepo(t, filepath.Join(base, "other"), "")
		otherProject, _ := h.createProject(t, other)
		clone2 := filepath.Join(base, "clone2")
		runGit(t, base, "clone", "-q", first, clone2)
		runGit(t, clone2, "remote", "set-url", "origin", originURL)
		seen, err := h.agentStatus(t, StatusRequest{Path: clone2})
		if err != nil {
			t.Fatal(err)
		}
		_, err = h.trusted.Status(context.Background(), StatusRequest{
			Actor: personActor(),
			Path:  clone2,
			ConfirmProjectLink: &ConfirmProjectLinkRequest{
				Path: clone2, MatchToken: seen.Project.MatchToken, ProjectID: otherProject.ID,
			},
			IdempotencyKey: "confirm-outside-list",
		})
		requireCode(t, err, domain.CodeInvalidInput, "project_id")
	})

	t.Run("a candidate appearing after status is a version conflict", func(t *testing.T) {
		clone3 := filepath.Join(base, "clone3")
		runGit(t, base, "clone", "-q", first, clone3)
		runGit(t, clone3, "remote", "set-url", "origin", originURL)
		seen, err := h.agentStatus(t, StatusRequest{Path: clone3})
		if err != nil {
			t.Fatal(err)
		}
		third := initRepo(t, filepath.Join(base, "third"), originURL)
		h.createProject(t, third)
		before := h.store.countLocations()
		_, err = h.trusted.Status(context.Background(), StatusRequest{
			Actor: personActor(),
			Path:  clone3,
			ConfirmProjectLink: &ConfirmProjectLinkRequest{
				Path: clone3, MatchToken: seen.Project.MatchToken, ProjectID: p1.ID,
			},
			IdempotencyKey: "confirm-new-candidate",
		})
		requireCode(t, err, domain.CodeVersionConflict, "match_token")
		if h.store.countLocations() != before {
			t.Error("a conflicting confirm added a location")
		}
	})
}

func TestEntryPointsClearTheOtherIdentity(t *testing.T) {
	h := newHarness(t)
	ctx := context.Background()

	// Agent entry: whatever the caller says, the stored actor is an agent
	// with no person id.
	_, err := h.agent.Status(ctx, StatusRequest{
		Actor: domain.Actor{Kind: domain.ActorPerson, PersonID: "person-1", AgentID: "agent-1", DeviceID: "device-1"},
	})
	if err != nil {
		t.Fatalf("agent Status = %v", err)
	}

	base := t.TempDir()
	originURL := "https://github.com/org/shared.git"
	repo := initRepo(t, filepath.Join(base, "repo"), originURL)
	clone := filepath.Join(base, "clone")
	runGit(t, base, "clone", "-q", repo, clone)
	runGit(t, clone, "remote", "set-url", "origin", originURL)
	h.createProject(t, repo)

	seen, err := h.agentStatus(t, StatusRequest{Path: clone})
	if err != nil {
		t.Fatal(err)
	}
	_, err = h.agent.Status(ctx, StatusRequest{
		Actor:              domain.Actor{Kind: domain.ActorPerson, PersonID: "person-1", AgentID: "agent-1", DeviceID: "device-1"},
		Path:               clone,
		ConfirmProjectLink: &ConfirmProjectLinkRequest{Path: clone, MatchToken: seen.Project.MatchToken},
		IdempotencyKey:     "agent-attempt",
	})
	requireCode(t, err, domain.CodeForbidden, "confirm_project_link")

	// Trusted entry: stored confirmation carries the person and no agent id.
	confirmed, err := h.trusted.Status(ctx, StatusRequest{
		Actor:              domain.Actor{Kind: domain.ActorAgent, PersonID: "person-1", AgentID: "agent-1", DeviceID: "device-1"},
		Path:               clone,
		ConfirmProjectLink: &ConfirmProjectLinkRequest{Path: clone, MatchToken: seen.Project.MatchToken},
		IdempotencyKey:     "person-confirm",
	})
	if err != nil {
		t.Fatalf("trusted confirm = %v", err)
	}
	if confirmed.Project.State != ProjectStateLinked {
		t.Fatalf("confirm result = %+v, want linked", confirmed.Project)
	}
	if len(h.store.state.confirmations) != 1 {
		t.Fatalf("confirmations = %d, want 1", len(h.store.state.confirmations))
	}
	c := h.store.state.confirmations[0]
	if c.PersonID != domain.ID("person-1") || c.DeviceID != domain.ID("device-1") {
		t.Errorf("stored confirmation person=%q device=%q, want person-1 and device-1", c.PersonID, c.DeviceID)
	}

	// The trusted entry always acts as a person, even if the caller claims to
	// be an agent without a person id.
	_, err = h.trusted.Status(ctx, StatusRequest{
		Actor: domain.Actor{Kind: domain.ActorAgent, AgentID: "agent-1", DeviceID: "device-1"},
	})
	requireCode(t, err, domain.CodeInvalidInput, "person_id")
}

// A failing key insert after the write must roll everything back: the write
// effect of run is not committed and the error is returned.
type failingKeyStore struct {
	*memStore
}

type failingKeyTx struct {
	port.MemoryTx
}

func (t failingKeyTx) InsertIdempotencyKey(ctx context.Context, record port.IdempotencyRecord) error {
	return domain.NewError(domain.CodeInvalidInput, "idempotency_key", nil)
}

func (s failingKeyStore) WithinTx(ctx context.Context, fn func(context.Context, port.MemoryTx) error) error {
	return s.memStore.WithinTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		return fn(ctx, failingKeyTx{MemoryTx: tx})
	})
}

func TestIdempotencyInsertFailureRollsBackTheWrite(t *testing.T) {
	base := t.TempDir()
	originURL := "https://github.com/org/shared.git"
	repo := initRepo(t, filepath.Join(base, "repo"), originURL)
	clone := filepath.Join(base, "clone")
	runGit(t, base, "clone", "-q", repo, clone)
	runGit(t, clone, "remote", "set-url", "origin", originURL)
	h := newHarness(t)
	project, _ := h.createProject(t, repo)

	seen, err := h.agentStatus(t, StatusRequest{Path: clone})
	if err != nil {
		t.Fatal(err)
	}
	store := failingKeyStore{memStore: h.store}
	entry := NewTrustedClientEntry(Dependencies{
		Store: store, Inspector: h.inspector, Clock: newStepClock(), IDs: &seqIDGen{},
		Detector: secretdetect.New(), SchemaVersion: 1,
	})
	before := h.store.countLocations()
	_, err = entry.Status(context.Background(), StatusRequest{
		Actor: personActor(),
		Path:  clone,
		ConfirmProjectLink: &ConfirmProjectLinkRequest{
			Path: clone, MatchToken: seen.Project.MatchToken, ProjectID: project.ID,
		},
		IdempotencyKey: "key-insert-fails",
	})
	if err == nil {
		t.Fatal("confirm succeeded although the key could not be stored")
	}
	if h.store.countLocations() != before || h.store.countConfirmations() != 0 {
		t.Errorf("the write committed without its key: locations %d->%d confirmations=%d",
			before, h.store.countLocations(), h.store.countConfirmations())
	}
}

// A submodule is its own repository: a distinct common directory inside the
// parent's .git/modules, and a location path that is the submodule's working
// folder, never one inside .git/modules.
func TestSubmoduleIsItsOwnProjectWithRealWorkingFolder(t *testing.T) {
	base := t.TempDir()
	child := initRepo(t, filepath.Join(base, "child"), "")
	parent := initRepo(t, filepath.Join(base, "parent"), "")
	runGit(t, parent, "-c", "protocol.file.allow=always", "submodule", "add", "-q", child, "sub")
	sub := filepath.Join(parent, "sub")

	h := newHarness(t)
	parentProject, parentLocation := h.createProject(t, parent)
	subProject, subLocation := h.createProject(t, sub)

	if subProject.ID == parentProject.ID {
		t.Fatal("a submodule resolved to the parent project")
	}
	if subLocation.GitCommonDir == parentLocation.GitCommonDir {
		t.Fatalf("submodule shares the parent common directory %q", parentLocation.GitCommonDir)
	}
	if want := realPath(t, filepath.Join(parent, ".git", "modules", "sub")); subLocation.GitCommonDir != want {
		t.Errorf("GitCommonDir = %q, want %q", subLocation.GitCommonDir, want)
	}
	if subLocation.Path != realPath(t, sub) {
		t.Errorf("Location path = %q, want the submodule working folder %q", subLocation.Path, realPath(t, sub))
	}
	if subLocation.RemoteHint != "" {
		t.Errorf("RemoteHint = %q, want empty for a local-path origin", subLocation.RemoteHint)
	}

	// A folder inside the submodule belongs to the submodule.
	inner := filepath.Join(sub, "inner")
	if err := os.MkdirAll(inner, 0o755); err != nil {
		t.Fatal(err)
	}
	res, err := h.agentStatus(t, StatusRequest{Path: inner})
	if err != nil {
		t.Fatal(err)
	}
	if res.Project.State != ProjectStateLinked || res.Project.ProjectID != subProject.ID {
		t.Errorf("inner folder = %+v, want linked to submodule project %q", res.Project, subProject.ID)
	}

	// And the parent still resolves to the parent project.
	res, err = h.agentStatus(t, StatusRequest{Path: parent})
	if err != nil {
		t.Fatal(err)
	}
	if res.Project.State != ProjectStateLinked || res.Project.ProjectID != parentProject.ID {
		t.Errorf("parent folder = %+v, want linked to parent project %q", res.Project, parentProject.ID)
	}
}

// A folder with a broken repository is not a plain folder: status must not
// offer it as new, or a first save would start a second project.
func TestBrokenRepositoryIsNotOfferedAsNew(t *testing.T) {
	base := t.TempDir()
	repo := initRepo(t, filepath.Join(base, "repo"), "")
	worktree := filepath.Join(base, "worktree")
	runGit(t, repo, "worktree", "add", "-q", worktree, "-b", "other")
	h := newHarness(t)
	h.createProject(t, repo)
	if err := os.RemoveAll(repo); err != nil {
		t.Fatal(err)
	}

	_, err := h.agentStatus(t, StatusRequest{Path: worktree})
	if err == nil {
		t.Fatal("Status on a broken worktree succeeded")
	}
	if domain.IsCode(err, domain.CodeNotFound) {
		t.Fatalf("broken worktree reported as not_found/new: %v", err)
	}
	if h.store.countProjects() != 1 || h.store.countLocations() != 1 {
		t.Fatal("status wrote to the store for a broken repository")
	}
}
