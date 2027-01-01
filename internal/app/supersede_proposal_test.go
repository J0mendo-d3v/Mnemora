package app

import (
	"reflect"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// T93 (§5, C5): an agent supersedes a confirmed decision with the content of a
// new memory. In one transaction it creates the candidate memory in
// pending_approval pointing at the confirmed memory and its version, and ONE
// approval case of cause confirmed_decision_change (the replacement); no
// unconfirmed_decision case is opened for the candidate. The confirmed memory
// stays untouched: same version, status, confirmation, no valid_until and no
// supersedes relation. pending shows the case with the proposal.
func TestT93AgentSupersedeConfirmedDecisionProposesNewContentCandidate(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "t93-confirmed", "Decidimos usar SQLite como motor.", folder)
	before := h.get(t, confirmed.MemoryID)
	beforeHistory := h.history(t, confirmed.MemoryID)

	req := supersedeNewContent("t93-propose", confirmed.MemoryID, 1, "Decidimos usar PostgreSQL como motor.")
	req.MemoryType = domain.MemoryTypeDecision
	res, err := h.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("agent Supersede on confirmed decision = %v, want a proposal", err)
	}
	if res.ProposalState != domain.ProposalPendingApproval {
		t.Errorf("result ProposalState = %q, want pending_approval", res.ProposalState)
	}
	if res.PendingCaseID.IsEmpty() {
		t.Error("result PendingCaseID is empty, want the one replacement case")
	}
	if res.MemoryID.IsEmpty() || res.MemoryID == confirmed.MemoryID {
		t.Fatalf("result MemoryID = %q, want a new candidate memory id", res.MemoryID)
	}
	if !res.RelationID.IsEmpty() {
		t.Errorf("result RelationID = %q, want none before approval", res.RelationID)
	}
	if res.ValidUntil != nil {
		t.Errorf("result ValidUntil = %v, want nil: the confirmed memory is untouched", res.ValidUntil)
	}

	// The candidate exists in pending_approval pointing at the confirmed
	// memory and its confirmed version, with its status computed as any memory
	// (active: complete decision) but not in force.
	candidate := h.get(t, res.MemoryID)
	if candidate.Content != req.Content {
		t.Errorf("candidate Content = %q, want the new content", candidate.Content)
	}
	if candidate.Status != domain.StatusActive {
		t.Errorf("candidate Status = %q, want active computed like any complete memory", candidate.Status)
	}
	if candidate.Version != 1 {
		t.Errorf("candidate Version = %d, want 1", candidate.Version)
	}
	if candidate.ProjectID != confirmed.ProjectID {
		t.Errorf("candidate ProjectID = %q, want the confirmed project %q", candidate.ProjectID, confirmed.ProjectID)
	}
	if candidate.ProposalState != domain.ProposalPendingApproval {
		t.Errorf("candidate ProposalState = %q, want pending_approval", candidate.ProposalState)
	}
	if candidate.ProposalForMemoryID != confirmed.MemoryID || candidate.ProposalForVersion != 1 {
		t.Errorf("candidate proposal target = %q v%d, want %q v1",
			candidate.ProposalForMemoryID, candidate.ProposalForVersion, confirmed.MemoryID)
	}

	// The confirmed memory keeps its version, status, confirmation, validity
	// and relations: only the open proposal case is now shown on it.
	if got := stateOf(h.get(t, confirmed.MemoryID)); !reflect.DeepEqual(got, stateOf(before)) {
		t.Errorf("confirmed memory changed by the proposal:\nbefore %+v\nafter  %+v", stateOf(before), got)
	}
	if got := h.history(t, confirmed.MemoryID); !reflect.DeepEqual(got.Versions, beforeHistory.Versions) {
		t.Errorf("confirmed versions changed by the proposal:\nbefore %+v\nafter  %+v", beforeHistory.Versions, got.Versions)
	}
	if got := h.get(t, confirmed.MemoryID); got.ValidUntil != nil || len(got.Relations) != 0 {
		t.Errorf("confirmed memory = valid_until %v relations %+v, want untouched", got.ValidUntil, got.Relations)
	}

	// Exactly ONE open approval case, the replacement, of cause
	// confirmed_decision_change on the confirmed memory. No unconfirmed_decision
	// case is open for the candidate.
	total, open := pendingCaseRows(t, h)
	if total != 2 || open != 1 {
		t.Errorf("pending_cases = %d total/%d open, want 2/1 (the confirmation case closed, one replacement case)", total, open)
	}
	db := openRawDB(t, h.dbPath)
	var unconfirmedOpen int
	if err := db.QueryRow(`SELECT count(*) FROM pending_cases WHERE cause_code = 'unconfirmed_decision' AND status = 'open'`).Scan(&unconfirmedOpen); err != nil {
		t.Fatalf("count open unconfirmed_decision cases: %v", err)
	}
	if unconfirmedOpen != 0 {
		t.Errorf("open unconfirmed_decision cases = %d, want 0: the candidate opens none", unconfirmedOpen)
	}
	var candidateCases int
	if err := db.QueryRow(`SELECT count(*) FROM pending_cases WHERE memory_id = ?`, string(res.MemoryID)).Scan(&candidateCases); err != nil {
		t.Fatalf("count candidate cases: %v", err)
	}
	if candidateCases != 0 {
		t.Errorf("candidate cases = %d, want 0: the one case belongs to the confirmed memory", candidateCases)
	}

	pending, err := h.agentPending(t, PendingRequest{ProjectID: confirmed.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	if len(pending.Cases) != 1 {
		t.Fatalf("Pending cases = %+v, want one replacement case", pending.Cases)
	}
	pc := pending.Cases[0]
	if pc.CaseID != res.PendingCaseID || pc.Kind != domain.CaseKindApproval ||
		pc.CauseCode != domain.CaseCauseConfirmedDecisionChange {
		t.Errorf("pending case = %+v, want approval/confirmed_decision_change %q", pc, res.PendingCaseID)
	}
	if pc.MemoryID != confirmed.MemoryID || pc.ProposedForMemoryID != confirmed.MemoryID || pc.ProposedForVersion != 1 {
		t.Errorf("pending case target = memory %q proposed_for %q v%d, want the confirmed memory v1",
			pc.MemoryID, pc.ProposedForMemoryID, pc.ProposedForVersion)
	}
	if pc.ReplacementMemoryID != res.MemoryID || pc.ReplacementVersion != 1 ||
		pc.ProposedChange != encodeReplacementProposal(res.MemoryID, 1) {
		t.Errorf("pending proposal = ReplacementMemoryID %q v%d ProposedChange %q, want the candidate %q v1",
			pc.ReplacementMemoryID, pc.ReplacementVersion, pc.ProposedChange, res.MemoryID)
	}
	if !reflect.DeepEqual(pc.ProposedFields, []string{"replacement"}) {
		t.Errorf("pending ProposedFields = %v, want [replacement]", pc.ProposedFields)
	}

	// The confirmed memory's get shows the open proposal case; the candidate's
	// get shows it as a pending proposal.
	gotConfirmed := h.get(t, confirmed.MemoryID)
	if len(gotConfirmed.OpenCases) != 1 || gotConfirmed.OpenCases[0].CaseID != res.PendingCaseID ||
		gotConfirmed.OpenCases[0].ReplacementMemoryID != res.MemoryID {
		t.Errorf("confirmed OpenCases = %+v, want the replacement case naming %q", gotConfirmed.OpenCases, res.MemoryID)
	}
	if !gotConfirmed.PendingProposal {
		t.Error("confirmed PendingProposal = false, want true while the replacement is open")
	}
}
