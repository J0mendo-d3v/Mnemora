package app

import (
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// R3-004 (§5): a preliminary decision cannot be confirmed before it is
// complete. A trusted duplicate save of one registers no confirmation, leaves
// decision_confirmation pending and opens no case; the trusted save of a
// preliminary decision likewise stays pending with no confirmation and no case.
func TestE3T5bPreliminaryDecisionIsNeverConfirmedByTrustedWrite(t *testing.T) {
	t.Run("duplicate save", func(t *testing.T) {
		h := newT5(t)
		folder := h.folder(t, "notes")
		req := completeSave("t5b-prelim-dup", "Decidimos usar SQLite como motor.", folder)
		req.MemoryType = domain.MemoryTypeDecision
		req.Relevance = ""
		saved, err := h.agentSave(t, req)
		if err != nil {
			t.Fatalf("agent Save(preliminary decision) = %v", err)
		}
		if saved.Status != domain.StatusPreliminary {
			t.Fatalf("saved Status = %q, want preliminary", saved.Status)
		}
		dupReq := completeSave("t5b-prelim-dup-again", "  decidimos USAR sqlite como motor. ", folder)
		dupReq.MemoryType = domain.MemoryTypeDecision
		dup, err := h.trustedSave(t, dupReq)
		if err != nil {
			t.Fatalf("trusted Save(duplicate) = %v", err)
		}
		if dup.DuplicateOf != saved.MemoryID || !dup.MemoryID.IsEmpty() {
			t.Errorf("duplicate = %+v, want duplicate_of %q and no new memory", dup, saved.MemoryID)
		}
		if rows := confirmationsOf(t, h.dbPath, saved.MemoryID); len(rows) != 0 {
			t.Errorf("confirmations = %+v, want none: a preliminary decision cannot be confirmed", rows)
		}
		got := h.get(t, saved.MemoryID)
		if got.Status != domain.StatusPreliminary || got.DecisionConfirmation != domain.DecisionPending || !got.NotConfirmed {
			t.Errorf("get = status %q decision %q not_confirmed %v, want preliminary/pending/true",
				got.Status, got.DecisionConfirmation, got.NotConfirmed)
		}
		if got.Authority != domain.AuthorityAgentDeclared || got.ProvenanceLevel != domain.ProvenanceDeclared {
			t.Errorf("get = provenance %q authority %q, want declared/agent_declared",
				got.ProvenanceLevel, got.Authority)
		}
		// The preliminary memory carries only its mechanical incomplete_memory
		// case (§13): never an approval unconfirmed_decision case.
		if len(got.OpenCases) != 1 || got.OpenCases[0].CauseCode != domain.CaseCauseIncompleteMemory ||
			got.OpenCases[0].Kind != domain.CaseKindMechanical {
			t.Errorf("get OpenCases = %+v, want only the mechanical incomplete_memory case", got.OpenCases)
		}
		if total, open := caseCounts(t, h.dbPath); total != 1 || open != 1 {
			t.Errorf("pending_cases = %d total / %d open, want only the mechanical incomplete_memory case", total, open)
		}
	})

	t.Run("trusted save", func(t *testing.T) {
		h := newT5(t)
		folder := h.folder(t, "notes")
		req := completeSave("t5b-prelim-trusted", "Decidimos usar SQLite como motor.", folder)
		req.MemoryType = domain.MemoryTypeDecision
		req.Relevance = ""
		res, err := h.trustedSave(t, req)
		if err != nil {
			t.Fatalf("trusted Save(preliminary decision) = %v", err)
		}
		if res.Status != domain.StatusPreliminary || res.DecisionConfirmation != domain.DecisionPending {
			t.Errorf("result = status %q decision %q, want preliminary/pending", res.Status, res.DecisionConfirmation)
		}
		if !res.PendingCaseID.IsEmpty() {
			t.Errorf("PendingCaseID = %q, want none for a preliminary decision", res.PendingCaseID)
		}
		if rows := confirmationsOf(t, h.dbPath, res.MemoryID); len(rows) != 0 {
			t.Errorf("confirmations = %+v, want none for a preliminary decision", rows)
		}
		got := h.get(t, res.MemoryID)
		if got.Status != domain.StatusPreliminary || got.DecisionConfirmation != domain.DecisionPending || !got.NotConfirmed {
			t.Errorf("get = status %q decision %q not_confirmed %v, want preliminary/pending/true",
				got.Status, got.DecisionConfirmation, got.NotConfirmed)
		}
		// The trusted path stores origin selected (D-E3-14) and §5's table
		// derives user_confirmed from it, but the preliminary decision is not
		// confirmed yet: no confirmation row was written for it.
		if got.ProvenanceLevel != domain.ProvenanceSelected || got.Authority != domain.AuthorityUserConfirmed {
			t.Errorf("get = provenance %q authority %q, want selected/user_confirmed from the stored origin",
				got.ProvenanceLevel, got.Authority)
		}
		if total, open := caseCounts(t, h.dbPath); total != 1 || open != 1 {
			t.Errorf("pending_cases = %d total / %d open, want only the mechanical incomplete_memory case", total, open)
		}
	})

	t.Run("non-decision duplicate still confirms", func(t *testing.T) {
		h := newT5(t)
		folder := h.folder(t, "notes")
		first, err := h.agentSave(t, completeSave("t5b-nondecision", "El motor de base de datos usa SQLite.", folder))
		if err != nil {
			t.Fatalf("agent Save = %v", err)
		}
		dup, err := h.trustedSave(t, completeSave("t5b-nondecision-dup", "El motor de base de datos usa SQLite.", folder))
		if err != nil {
			t.Fatalf("trusted Save(duplicate) = %v", err)
		}
		if dup.DuplicateOf != first.MemoryID {
			t.Errorf("DuplicateOf = %q, want %q", dup.DuplicateOf, first.MemoryID)
		}
		rows := confirmationsOf(t, h.dbPath, first.MemoryID)
		if len(rows) != 1 || rows[0].Action != port.ActionApproveMemory {
			t.Errorf("confirmations = %+v, want one approve_memory", rows)
		}
	})
}
