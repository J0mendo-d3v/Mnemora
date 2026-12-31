package app

import (
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// R4-001 (§5, §13, D-E3-12, D-E3-13): a trusted update that confirms a new
// version removes the cause of the previous version's open unconfirmed_decision
// case: the core absorbs it with resolution='cause_gone' and the stable reason
// confirmed_by_user, and no open case remains for the memory.
func TestE3T5bTrustedUpdateAbsorbsPreviousUnconfirmedCase(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveDecision(t, "t5b-absorb-v2", "Decidimos usar SQLite como motor.", folder)
	if saved.PendingCaseID.IsEmpty() {
		t.Fatal("fixture PendingCaseID is empty, want the unconfirmed_decision case")
	}
	res, err := h.trustedUpdate(t, UpdateRequest{
		IdempotencyKey:  "t5b-absorb-v2-update",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("Decidimos usar SQLite en modo WAL."),
	})
	if err != nil {
		t.Fatalf("trusted Update = %v", err)
	}
	if res.Version != 2 || res.DecisionConfirmation != domain.DecisionConfirmed ||
		res.Authority != domain.AuthorityUserConfirmed || !res.PendingCaseID.IsEmpty() {
		t.Errorf("result = version %d decision %q authority %q pending %q, want version 2 confirmed and no case",
			res.Version, res.DecisionConfirmation, res.Authority, res.PendingCaseID)
	}
	got := h.get(t, saved.MemoryID)
	if got.Version != 2 || got.DecisionConfirmation != domain.DecisionConfirmed || got.NotConfirmed {
		t.Errorf("get = version %d decision %q not_confirmed %v, want version 2 confirmed",
			got.Version, got.DecisionConfirmation, got.NotConfirmed)
	}
	if len(got.OpenCases) != 0 {
		t.Errorf("get OpenCases = %+v, want none after the confirmation", got.OpenCases)
	}
	hist := h.history(t, saved.MemoryID)
	closed, ok := closedHistoryCase(t, hist, domain.CaseCauseUnconfirmedDecision)
	if !ok {
		t.Fatalf("history cases = %+v, want the absorbed unconfirmed_decision case", hist.Cases)
	}
	assertAbsorbedCase(t, closed, saved.PendingCaseID)
	if total, open := caseCounts(t, h.dbPath); total != 1 || open != 0 {
		t.Errorf("pending_cases = %d total / %d open, want 1 closed and none open", total, open)
	}
	pending, err := h.trustedPending(t, PendingRequest{ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	if len(pending.Cases) != 0 {
		t.Errorf("Pending = %+v, want no open case", pending.Cases)
	}
}

// R4-001 (§5, §13): an agent's open global_scope proposal is answered by the
// trusted client moving the same memory to global with its own confirm_global;
// the core absorbs the proposal case with cause_gone, and the move applies.
func TestE3T5bTrustedGlobalMoveAbsorbsAgentGlobalScopeCase(t *testing.T) {
	t.Run("no-op move", func(t *testing.T) {
		h := newT5(t)
		folder := h.folder(t, "notes")
		saved, err := h.agentSave(t, completeSave("t5b-absorb-global", "El zafiro de base de datos usa SQLite.", folder))
		if err != nil {
			t.Fatalf("agent Save = %v", err)
		}
		proposed, err := h.agentUpdate(t, UpdateRequest{
			IdempotencyKey:  "t5b-absorb-global-propose",
			MemoryID:        saved.MemoryID,
			ExpectedVersion: 1,
			Scope:           ptr(domain.ScopeGlobal),
		})
		if err != nil {
			t.Fatalf("agent Update(global) = %v", err)
		}
		if proposed.PendingCaseID.IsEmpty() {
			t.Fatal("fixture PendingCaseID is empty, want the global_scope case")
		}

		res, err := h.trustedUpdate(t, UpdateRequest{
			IdempotencyKey:  "t5b-absorb-global-trusted",
			MemoryID:        saved.MemoryID,
			ExpectedVersion: 1,
			Scope:           ptr(domain.ScopeGlobal),
		})
		if err != nil {
			t.Fatalf("trusted Update(global) = %v", err)
		}
		if res.PendingCaseID != "" {
			t.Errorf("result PendingCaseID = %q, want none", res.PendingCaseID)
		}
		got := h.get(t, saved.MemoryID)
		if got.Scope != domain.ScopeGlobal || !got.ProjectID.IsEmpty() {
			t.Errorf("get = scope %q project %q, want global with no project", got.Scope, got.ProjectID)
		}
		if len(got.OpenCases) != 0 {
			t.Errorf("get OpenCases = %+v, want none: the trusted move answers the proposal", got.OpenCases)
		}
		hist := h.history(t, saved.MemoryID)
		closed, ok := closedHistoryCase(t, hist, domain.CaseCauseGlobalScope)
		if !ok {
			t.Fatalf("history cases = %+v, want the absorbed global_scope case", hist.Cases)
		}
		assertAbsorbedCase(t, closed, proposed.PendingCaseID)
		if total, open := caseCounts(t, h.dbPath); total != 1 || open != 0 {
			t.Errorf("pending_cases = %d total / %d open, want 1 closed and none open", total, open)
		}
	})

	t.Run("version and move together", func(t *testing.T) {
		h := newT5(t)
		folder := h.folder(t, "notes")
		saved := h.saveDecision(t, "t5b-absorb-both", "Decidimos usar SQLite como motor.", folder)
		if _, err := h.agentUpdate(t, UpdateRequest{
			IdempotencyKey:  "t5b-absorb-both-propose",
			MemoryID:        saved.MemoryID,
			ExpectedVersion: 1,
			Scope:           ptr(domain.ScopeGlobal),
		}); err != nil {
			t.Fatalf("agent Update(global) = %v", err)
		}
		before := h.get(t, saved.MemoryID)
		openGlobal, ok := openCaseOfCause(t, before, domain.CaseCauseGlobalScope)
		if !ok {
			t.Fatalf("fixture OpenCases = %+v, want a global_scope case", before.OpenCases)
		}
		res, err := h.trustedUpdate(t, UpdateRequest{
			IdempotencyKey:  "t5b-absorb-both-trusted",
			MemoryID:        saved.MemoryID,
			ExpectedVersion: 1,
			Scope:           ptr(domain.ScopeGlobal),
			Content:         ptr("Decidimos usar SQLite en modo WAL."),
		})
		if err != nil {
			t.Fatalf("trusted Update(global content) = %v", err)
		}
		if res.Version != 2 || res.DecisionConfirmation != domain.DecisionConfirmed {
			t.Errorf("result = version %d decision %q, want version 2 confirmed", res.Version, res.DecisionConfirmation)
		}
		got := h.get(t, saved.MemoryID)
		if got.Scope != domain.ScopeGlobal || got.Version != 2 || got.DecisionConfirmation != domain.DecisionConfirmed {
			t.Errorf("get = scope %q version %d decision %q, want global/2/confirmed",
				got.Scope, got.Version, got.DecisionConfirmation)
		}
		if len(got.OpenCases) != 0 {
			t.Errorf("get OpenCases = %+v, want none after the trusted confirmation and move", got.OpenCases)
		}
		hist := h.history(t, saved.MemoryID)
		closedUnconfirmed, ok := closedHistoryCase(t, hist, domain.CaseCauseUnconfirmedDecision)
		if !ok {
			t.Fatalf("history cases = %+v, want the absorbed unconfirmed_decision case", hist.Cases)
		}
		assertAbsorbedCase(t, closedUnconfirmed, saved.PendingCaseID)
		closedGlobal, ok := closedHistoryCase(t, hist, domain.CaseCauseGlobalScope)
		if !ok {
			t.Fatalf("history cases = %+v, want the absorbed global_scope case", hist.Cases)
		}
		assertAbsorbedCase(t, closedGlobal, openGlobal.CaseID)
		if total, open := caseCounts(t, h.dbPath); total != 2 || open != 0 {
			t.Errorf("pending_cases = %d total / %d open, want 2 closed and none open", total, open)
		}
	})
}

// D-E3-12, T70 (§5, §13): a case opened by an agent's own write is never closed
// by another agent write; only a confirmation by the trusted path removes its
// cause. The agent's update of a pending decision keeps the case open and
// moves it to the new version.
func TestE3T5bAgentWritesStillNeverCloseApprovalCases(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveDecision(t, "t5b-agent-open", "Decidimos usar SQLite como motor.", folder)
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t5b-agent-open-update",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("Decidimos usar SQLite en modo WAL."),
	}); err != nil {
		t.Fatalf("agent Update = %v", err)
	}
	got := h.get(t, saved.MemoryID)
	if got.DecisionConfirmation != domain.DecisionPending || len(got.OpenCases) != 1 ||
		got.OpenCases[0].CaseID != saved.PendingCaseID || got.OpenCases[0].ProposedForVersion != 2 {
		t.Errorf("get = decision %q openCases %+v, want pending with the case open at version 2",
			got.DecisionConfirmation, got.OpenCases)
	}
	if total, open := caseCounts(t, h.dbPath); total != 1 || open != 1 {
		t.Errorf("pending_cases = %d total / %d open, want 1 open", total, open)
	}
}
