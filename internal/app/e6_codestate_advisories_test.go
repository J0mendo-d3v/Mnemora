package app

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// codeStateForbiddenInspector refuses every Git call, so a resolve that never
// inserts a version proves it runs no Git command.
type codeStateForbiddenInspector struct {
	port.RepositoryInspector
}

func (codeStateForbiddenInspector) HeadCommit(context.Context, string) (string, error) {
	return "", errors.New("Git must not run on a rejected resolve")
}

func (codeStateForbiddenInspector) WorktreeDirty(context.Context, string) (bool, error) {
	return false, errors.New("Git must not run on a rejected resolve")
}

// §5, §9: rejecting a confirmed_decision_change proposal that carries
// code_state closes the case without reading the proposed files or running
// Git, even when a proposed file is gone; approving the same proposal still
// fails on the missing file and writes nothing.
func TestE6CodestateResolveRejectionReadsNoFilesOrGit(t *testing.T) {
	h := newT5(t)
	repo := h.repo(t, "repo", "")
	okPath := filepath.Join(repo, "ok.go")
	if err := os.WriteFile(okPath, []byte("package ok\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	saved := h.saveDecision(t, "e6-resolve-reject-code", "Decidimos usar SQLite como motor.", repo)
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "e6-resolve-reject-code-confirm",
		CaseID:           saved.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona lo aprueba",
		ExpectedVersion:  1,
	}); err != nil {
		t.Fatalf("confirm decision = %v", err)
	}
	proposed, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "e6-resolve-reject-code-update",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		CodeState:       []CodeStateInput{{FilePath: "ok.go"}},
	})
	if err != nil {
		t.Fatalf("Update(code_state proposal) = %v", err)
	}
	if proposed.PendingCaseID.IsEmpty() {
		t.Fatalf("Update opened no proposal case: %+v", proposed)
	}
	before := h.get(t, saved.MemoryID)
	beforeRows := codeStateRows(t, h.dbPath, before.VersionID)
	if err := os.Remove(okPath); err != nil {
		t.Fatal(err)
	}

	// Approving still fails on the missing proposed file and writes nothing.
	countsBeforeApprove := fullStoreCounts(t, h.dbPath)
	_, err = h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "e6-resolve-reject-code-approve",
		CaseID:           proposed.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona lo aprueba",
		ExpectedVersion:  1,
	})
	requireCode(t, err, domain.CodeInvalidInput, "file_path")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, countsBeforeApprove) {
		t.Errorf("a failed approval changed the store: %v -> %v", countsBeforeApprove, after)
	}
	if after := h.get(t, saved.MemoryID); after.Version != before.Version || after.VersionID != before.VersionID {
		t.Errorf("a failed approval changed the memory: version %d -> %d", before.Version, after.Version)
	}

	// Rejecting closes the case without reading the missing file or running Git.
	deps := h.deps
	deps.Inspector = codeStateForbiddenInspector{RepositoryInspector: h.deps.Inspector}
	trusted := NewTrustedClientEntry(deps)
	res, err := trusted.Resolve(context.Background(), ResolveRequest{
		Actor:            personActor(),
		IdempotencyKey:   "e6-resolve-reject-code-reject",
		CaseID:           proposed.PendingCaseID,
		Resolution:       domain.CaseResolutionRejected,
		ResolutionReason: "la persona rechaza el estado del codigo",
	})
	if err != nil {
		t.Fatalf("Resolve(reject code_state proposal) = %v", err)
	}
	if res.Status != domain.CaseStatusClosed || res.Resolution != domain.CaseResolutionRejected {
		t.Errorf("rejected resolve = %+v, want closed/rejected", res)
	}
	after := h.get(t, saved.MemoryID)
	if after.Version != before.Version || after.VersionID != before.VersionID {
		t.Errorf("rejection changed the memory: version %d -> %d", before.Version, after.Version)
	}
	if got := codeStateRows(t, h.dbPath, after.VersionID); !reflect.DeepEqual(got, beforeRows) {
		t.Errorf("rejection changed code_state_files: %v -> %v", beforeRows, got)
	}
	if _, open := openCaseOfCause(t, after, domain.CaseCauseConfirmedDecisionChange); open {
		t.Errorf("rejected case is still open: %+v", after.OpenCases)
	}
	closed, ok := closedHistoryCase(t, h.history(t, saved.MemoryID), domain.CaseCauseConfirmedDecisionChange)
	if !ok || closed.CaseID != proposed.PendingCaseID || closed.Resolution != domain.CaseResolutionRejected {
		t.Errorf("closed case = %+v ok %v, want case %q rejected", closed, ok, proposed.PendingCaseID)
	}
}

// codeStateReadFailStore makes every read transaction fail, so the memory
// cannot be read outside the write transaction.
type codeStateReadFailStore struct {
	port.MemoryStore
	err error
}

func (s codeStateReadFailStore) WithinReadTx(context.Context, func(context.Context, port.MemoryTx) error) error {
	return s.err
}

// §9, D-E6-11: an update that carries code_state fails without writing when the
// memory cannot be read outside the transaction, instead of recording a
// version with no code_state_files rows.
func TestE6CodestateUpdateFailsWhenCodeStateCannotBeComputed(t *testing.T) {
	h := newT5(t)
	repo := h.repo(t, "repo", "")
	okPath := filepath.Join(repo, "ok.go")
	if err := os.WriteFile(okPath, []byte("package ok\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	req := completeSave("e6-update-read-fail", "El motor de base de datos es SQLite.", repo)
	req.CodeState = []CodeStateInput{{FilePath: "ok.go"}}
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	before := h.get(t, saved.MemoryID)
	beforeRows := codeStateRows(t, h.dbPath, before.VersionID)
	beforeCounts := fullStoreCounts(t, h.dbPath)

	readErr := errors.New("read outside transaction failed")
	deps := h.deps
	deps.Store = codeStateReadFailStore{MemoryStore: h.store, err: readErr}
	agent := NewAgentEntry(deps)
	_, err = agent.Update(context.Background(), UpdateRequest{
		Actor:           agentActor(),
		IdempotencyKey:  "e6-update-read-fail-update",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Relevance:       ptr("otra relevancia"),
		CodeState:       []CodeStateInput{{FilePath: "ok.go"}},
	})
	if !errors.Is(err, readErr) {
		t.Fatalf("Update(code_state, unreadable memory) = %v, want the read error", err)
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, beforeCounts) {
		t.Errorf("a failed update changed the store: %v -> %v", beforeCounts, after)
	}
	after := h.get(t, saved.MemoryID)
	if after.Version != before.Version || after.VersionID != before.VersionID || after.Content != before.Content {
		t.Errorf("a failed update changed the memory: version %d -> %d", before.Version, after.Version)
	}
	if got := codeStateRows(t, h.dbPath, after.VersionID); !reflect.DeepEqual(got, beforeRows) {
		t.Errorf("a failed update changed code_state_files: %v -> %v", beforeRows, got)
	}
}

// §9, D-E6-11: the same rule holds for supersede: a request that carries
// code_state never succeeds with the option dropped when the memory cannot be
// read outside the transaction; a request without code_state keeps today's
// behaviour.
func TestE6CodestateSupersedeFailsWhenCodeStateCannotBeComputed(t *testing.T) {
	h := newT5(t)
	repo := h.repo(t, "repo", "")
	okPath := filepath.Join(repo, "ok.go")
	if err := os.WriteFile(okPath, []byte("package ok\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	seedReq := completeSave("e6-supersede-read-fail", "El motor de base de datos es SQLite.", repo)
	seedReq.CodeState = []CodeStateInput{{FilePath: "ok.go"}}
	saved, err := h.agentSave(t, seedReq)
	if err != nil {
		t.Fatalf("Save(seed) = %v", err)
	}
	before := h.get(t, saved.MemoryID)
	beforeRows := codeStateRows(t, h.dbPath, before.VersionID)
	beforeCounts := fullStoreCounts(t, h.dbPath)

	readErr := errors.New("read outside transaction failed")
	deps := h.deps
	deps.Store = codeStateReadFailStore{MemoryStore: h.store, err: readErr}
	agent := NewAgentEntry(deps)

	req := supersedeNewContent("e6-supersede-read-fail-code", saved.MemoryID, 1,
		"El motor de base de datos usa indices.")
	req.Actor = agentActor()
	req.CodeState = []CodeStateInput{{FilePath: "ok.go"}}
	if _, err := agent.Supersede(context.Background(), req); !errors.Is(err, readErr) {
		t.Fatalf("Supersede(code_state, unreadable memory) = %v, want the read error", err)
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, beforeCounts) {
		t.Errorf("a failed supersede changed the store: %v -> %v", beforeCounts, after)
	}
	after := h.get(t, saved.MemoryID)
	if after.Version != before.Version || after.VersionID != before.VersionID || after.Content != before.Content {
		t.Errorf("a failed supersede changed the memory: version %d -> %d", before.Version, after.Version)
	}
	if got := codeStateRows(t, h.dbPath, after.VersionID); !reflect.DeepEqual(got, beforeRows) {
		t.Errorf("a failed supersede changed code_state_files: %v -> %v", beforeRows, got)
	}

	// A supersede without code_state keeps today's behaviour: the unreadable
	// memory outside the transaction is decided by the write transaction over
	// fresh reads, so the supersede succeeds and records no code_state rows.
	plain := supersedeNewContent("e6-supersede-read-fail-plain", saved.MemoryID, 1,
		"El motor de base de datos usa indices.")
	plain.Actor = agentActor()
	if _, err := agent.Supersede(context.Background(), plain); err != nil {
		t.Fatalf("Supersede(no code_state, unreadable outside tx) = %v, want success", err)
	}
}
