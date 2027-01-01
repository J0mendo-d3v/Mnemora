package main

import (
	"context"
	"strings"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/adapter/terminal"
	"github.com/J0mendo-d3v/Mnemora/internal/app"
	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// S5/§15 restrict expected_version to approval cases: a succession case that
// names no proposed version must not be refused by the approval gate of the
// pending loop. It is listed, nothing is refused with the approval reason and
// the case stays open for the core to answer.
func TestPendingDoesNotRefuseSuccessionWithoutProposedVersion(t *testing.T) {
	f := newFixture(t)
	saved := f.saveAgent(app.SaveRequest{
		IdempotencyKey:  "succession-seed",
		Content:         "El zafiro de base de datos usa SQLite.",
		Source:          "agent",
		Scope:           domain.ScopeProject,
		Path:            f.folder("notes"),
		MemoryType:      domain.MemoryTypeSemantic,
		RetrievalCue:    "cue",
		Relevance:       "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})
	caseID := domain.ID("succession-without-version")
	if err := f.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, port.CaseRecord{
			ID: caseID, Version: 1,
			Actor:     domain.Actor{Kind: domain.ActorMnemora, DeviceID: "mnemora"},
			CreatedAt: time.Now().UTC(),
			Kind:      domain.CaseKindSuccession, CauseCode: domain.CaseCauseDeletionSuccession,
			ProjectID: saved.ProjectID, MemoryID: saved.MemoryID,
			Status: domain.CaseStatusOpen,
		})
	}); err != nil {
		t.Fatalf("seed succession case without proposed version: %v", err)
	}

	code, out, errOut := f.runCommand("s\n", "pending")
	if code != 0 {
		t.Fatalf("pending listing a succession case exit = %d, want 0; stdout %q stderr %q", code, out, errOut)
	}
	refusal := terminal.CommandText(terminal.Spanish, "refusal_no_proposed_version")
	if strings.Contains(errOut, refusal) {
		t.Errorf("stderr %q carries the approval refusal for a succession case", errOut)
	}
	if !strings.Contains(out, string(caseID)) {
		t.Errorf("stdout %q does not list the succession case", out)
	}
	if status, _ := caseStatus(t, f.dbPath, caseID); status != "open" {
		t.Errorf("case status = %q, want open", status)
	}

	// Resolving it explicitly also reaches the core without the approval
	// refusal: no proposed version is required for a succession case.
	code, out, errOut = f.runCommand("",
		"resolve", "--case", string(caseID),
		"--resolution", "approved", "--reason", "restauro la anterior",
	)
	if code == 0 {
		t.Fatalf("resolve of an unsupported succession case exit = 0, want the core refusal; stdout %q stderr %q", out, errOut)
	}
	if strings.Contains(errOut, refusal) {
		t.Errorf("stderr %q carries the terminal approval refusal instead of the core answer", errOut)
	}
	// The memory is still active, so the core refuses restoring it as
	// version_conflict; the approval gate never answered for the succession
	// case.
	if !strings.Contains(errOut, terminal.ErrorText(terminal.Spanish, "version_conflict")) {
		t.Errorf("stderr %q does not carry the core version_conflict answer", errOut)
	}
}

// seedDeletedReplacement saves A, supersedes it with B and deletes B through
// the trusted entry (preview then delete), leaving the open succession case on
// A. It returns A's memory id and the succession case id.
func seedDeletedReplacement(t *testing.T, f *fixture, folder, key string) (domain.ID, domain.ID) {
	t.Helper()
	a := f.saveAgent(app.SaveRequest{
		IdempotencyKey:  key + "-a",
		Content:         "El motor de base de datos es SQLite.",
		Source:          "agent",
		Scope:           domain.ScopeProject,
		Path:            folder,
		MemoryType:      domain.MemoryTypeSemantic,
		RetrievalCue:    "cue",
		Relevance:       "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})
	b, err := f.agent.Supersede(context.Background(), app.SupersedeRequest{
		Actor:           f.agentActor(),
		IdempotencyKey:  key + "-b",
		MemoryID:        a.MemoryID,
		ExpectedVersion: 1,
		Content:         "El motor de base de datos es PostgreSQL.",
		Source:          "agent",
		MemoryType:      domain.MemoryTypeSemantic,
		RetrievalCue:    "cue",
		Relevance:       "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})
	if err != nil {
		t.Fatalf("agent Supersede = %v", err)
	}
	preview, err := f.trusted.DeletePreview(context.Background(), app.DeletePreviewRequest{
		Actor: f.personActor(), MemoryID: b.MemoryID,
	})
	if err != nil {
		t.Fatalf("trusted DeletePreview = %v", err)
	}
	if _, err := f.trusted.Delete(context.Background(), app.DeleteRequest{
		Actor:           f.personActor(),
		MemoryID:        preview.MemoryID,
		ExpectedVersion: preview.CurrentVersion,
		StateMark:       preview.StateMark,
		ReasonCode:      domain.ReasonOther,
		IdempotencyKey:  key + "-delete-b",
	}); err != nil {
		t.Fatalf("trusted Delete = %v", err)
	}
	for _, c := range f.pendingCases(a.ProjectID) {
		if c.Kind == domain.CaseKindSuccession && c.MemoryID == a.MemoryID {
			return a.MemoryID, c.CaseID
		}
	}
	t.Fatalf("no open succession case on %q after deleting its replacement", a.MemoryID)
	return "", ""
}

// S5, §14: resolving a real succession case through the command restores the
// previous memory when approved (exit 0, case closed, A active again), and
// leaves it superseded when rejected.
func TestResolveSuccessionThroughTheCommand(t *testing.T) {
	t.Run("approved", func(t *testing.T) {
		f := newFixture(t)
		folder := f.folder("notes")
		aID, caseID := seedDeletedReplacement(t, f, folder, "cmd-succ-approve")

		code, out, errOut := f.runCommand("",
			"resolve", "--case", string(caseID),
			"--resolution", "approved", "--reason", "restauro la anterior",
		)
		if code != 0 {
			t.Fatalf("resolve approved exit = %d, want 0; stdout %q stderr %q", code, out, errOut)
		}
		if status, _ := caseStatus(t, f.dbPath, caseID); status != "closed" {
			t.Errorf("case status = %q, want closed", status)
		}
		got := f.get(aID)
		if got.Status != domain.StatusActive {
			t.Errorf("A status = %q, want active after approving succession", got.Status)
		}
	})

	t.Run("rejected", func(t *testing.T) {
		f := newFixture(t)
		folder := f.folder("notes")
		aID, caseID := seedDeletedReplacement(t, f, folder, "cmd-succ-reject")

		code, out, errOut := f.runCommand("",
			"resolve", "--case", string(caseID),
			"--resolution", "rejected", "--reason", "no restauro la anterior",
		)
		if code != 0 {
			t.Fatalf("resolve rejected exit = %d, want 0; stdout %q stderr %q", code, out, errOut)
		}
		if status, _ := caseStatus(t, f.dbPath, caseID); status != "closed" {
			t.Errorf("case status = %q, want closed", status)
		}
		got := f.get(aID)
		if got.Status != domain.StatusSuperseded {
			t.Errorf("A status = %q, want superseded after rejecting succession", got.Status)
		}
	})
}

// S5, E5T5: pending and resolve show the previous memory's full content and
// that approving makes it valid from now on; on version_conflict of a
// succession case the command says the memory was already restored or replaced
// instead of printing the proposal-changed text.
func TestSuccessionDetailInPendingAndResolve(t *testing.T) {
	f := newFixture(t)
	folder := f.folder("notes")
	aID, caseID := seedDeletedReplacement(t, f, folder, "succ-detail")

	code, out, errOut := f.runCommand("", "pending")
	if code != 0 {
		t.Fatalf("pending exit = %d, stderr %q, stdout %q", code, errOut, out)
	}
	assertSafeOutput(t, "stdout", out)
	for _, want := range []string{
		string(caseID),
		"El motor de base de datos es SQLite.",
		terminal.CommandText(terminal.Spanish, "succession_on_approval"),
	} {
		if !strings.Contains(out, want) {
			t.Errorf("pending output does not contain %q:\n%s", want, out)
		}
	}

	code, out, errOut = f.runCommand("", "resolve", "--case", string(caseID),
		"--resolution", "approved", "--reason", "restauro la anterior")
	if code != 0 {
		t.Fatalf("resolve approved exit = %d, stderr %q, stdout %q", code, errOut, out)
	}
	assertSafeOutput(t, "stdout", out)
	for _, want := range []string{
		"El motor de base de datos es SQLite.",
		terminal.CommandText(terminal.Spanish, "succession_on_approval"),
	} {
		if !strings.Contains(out, want) {
			t.Errorf("resolve output does not contain %q:\n%s", want, out)
		}
	}
	if got := f.get(aID); got.Status != domain.StatusActive {
		t.Errorf("A status = %q, want active after approving succession", got.Status)
	}
}

// S5: a succession case whose memory was already restored or replaced is a
// version_conflict; the command says so and never prints the proposal-changed
// text for it.
func TestSuccessionConflictMessage(t *testing.T) {
	f := newFixture(t)
	saved := f.saveAgent(app.SaveRequest{
		IdempotencyKey:  "succ-conflict-seed",
		Content:         "El motor de base de datos es SQLite.",
		Source:          "agent",
		Scope:           domain.ScopeProject,
		Path:            f.folder("notes"),
		MemoryType:      domain.MemoryTypeSemantic,
		RetrievalCue:    "cue",
		Relevance:       "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})
	// A succession case on a memory that is still active: approving it cannot
	// restore it and the core answers version_conflict.
	caseID := domain.ID("succession-conflict-case")
	if err := f.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, port.CaseRecord{
			ID: caseID, Version: 1,
			Actor:     domain.Actor{Kind: domain.ActorMnemora, DeviceID: "mnemora"},
			CreatedAt: time.Now().UTC(),
			Kind:      domain.CaseKindSuccession, CauseCode: domain.CaseCauseDeletionSuccession,
			ProjectID: saved.ProjectID, MemoryID: saved.MemoryID,
			Status: domain.CaseStatusOpen,
		})
	}); err != nil {
		t.Fatalf("seed succession case: %v", err)
	}
	code, out, errOut := f.runCommand("", "resolve", "--case", string(caseID),
		"--resolution", "approved", "--reason", "restauro la anterior")
	if code == 0 {
		t.Fatalf("resolve succession conflict exit = 0, want failure; stdout %q stderr %q", out, errOut)
	}
	if !strings.Contains(errOut, terminal.CommandText(terminal.Spanish, "conflict_succession_closed")) {
		t.Errorf("stderr %q does not say the memory was already restored or replaced", errOut)
	}
	if strings.Contains(errOut, terminal.CommandText(terminal.Spanish, "conflict_proposal_changed")) {
		t.Errorf("stderr %q prints the proposal-changed text for a succession case", errOut)
	}
}
