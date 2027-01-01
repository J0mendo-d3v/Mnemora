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
	if !strings.Contains(errOut, terminal.ErrorText(terminal.Spanish, "invalid_input")) {
		t.Errorf("stderr %q does not carry the core invalid_input answer", errOut)
	}
}
