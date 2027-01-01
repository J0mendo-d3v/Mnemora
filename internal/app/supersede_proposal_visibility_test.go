package app

import (
	"reflect"
	"strings"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// proposeReplacement is the shared fixture of the replacement proposal tests:
// a confirmed decision in folder and one agent proposal of new content over it.
func (h *t5) proposeReplacement(t *testing.T, folder, key, content string) (SaveResult, SupersedeResult) {
	t.Helper()
	confirmed := h.confirmedDecision(t, key+"-confirmed", "Decidimos usar SQLite como motor.", folder)
	req := supersedeNewContent(key+"-propose", confirmed.MemoryID, 1, content)
	req.MemoryType = domain.MemoryTypeDecision
	res, err := h.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("agent Supersede proposal(%s) = %v", key, err)
	}
	if res.ProposalState != domain.ProposalPendingApproval || res.PendingCaseID.IsEmpty() {
		t.Fatalf("proposal result = %+v, want pending_approval with a case", res)
	}
	return confirmed, res
}

// T05 (§9.2 confirmada, C5): an agent tries to supersede a confirmed decision.
// The answer carries the approval case (confirmed_decision_change) and the
// candidate in pending_approval; pending and get show the proposal pointing at
// the confirmed memory; the confirmed memory stays intact.
func TestT05AgentSupersedeConfirmedDecisionIsProposal(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "t05-confirmed", "Decidimos usar SQLite como motor.", folder)
	before := stateOf(h.get(t, confirmed.MemoryID))

	req := supersedeNewContent("t05-propose", confirmed.MemoryID, 1, "Decidimos usar PostgreSQL como motor.")
	req.MemoryType = domain.MemoryTypeDecision
	res, err := h.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("agent Supersede = %v, want a proposal", err)
	}
	if res.ProposalState != domain.ProposalPendingApproval || res.PendingCaseID.IsEmpty() {
		t.Fatalf("result = %+v, want pending_approval and a pending case id", res)
	}

	pending, err := h.agentPending(t, PendingRequest{ProjectID: confirmed.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	if len(pending.Cases) != 1 {
		t.Fatalf("Pending cases = %+v, want the single proposal case", pending.Cases)
	}
	c := pending.Cases[0]
	if c.CaseID != res.PendingCaseID || c.CauseCode != domain.CaseCauseConfirmedDecisionChange ||
		c.Kind != domain.CaseKindApproval || c.ProposedForMemoryID != confirmed.MemoryID || c.ProposedForVersion != 1 {
		t.Errorf("pending case = %+v, want approval/confirmed_decision_change on %q v1", c, confirmed.MemoryID)
	}

	candidate := h.get(t, res.MemoryID)
	if !candidate.PendingProposal || candidate.ProposalState != domain.ProposalPendingApproval ||
		candidate.ProposalForMemoryID != confirmed.MemoryID || candidate.ProposalForVersion != 1 {
		t.Errorf("candidate get = pending_proposal %v state %q for %q v%d, want the proposal pointing at the confirmed memory",
			candidate.PendingProposal, candidate.ProposalState, candidate.ProposalForMemoryID, candidate.ProposalForVersion)
	}
	if len(candidate.OpenCases) != 0 {
		t.Errorf("candidate OpenCases = %+v, want none: the case belongs to the confirmed memory", candidate.OpenCases)
	}

	gotConfirmed := h.get(t, confirmed.MemoryID)
	if !gotConfirmed.PendingProposal {
		t.Error("confirmed PendingProposal = false, want true")
	}
	if len(gotConfirmed.OpenCases) != 1 || gotConfirmed.OpenCases[0].CaseID != res.PendingCaseID {
		t.Errorf("confirmed OpenCases = %+v, want the proposal case", gotConfirmed.OpenCases)
	}
	if after := stateOf(gotConfirmed); !reflect.DeepEqual(after, before) {
		t.Errorf("confirmed memory changed by the proposal: before %+v after %+v", before, after)
	}
}

// T64 (§5, C5): a replacement proposal pending approval is out of the default
// search; with include_proposals it appears labelled pending_approval with its
// proposal_for_memory_id; get and pending show it as a not-yet-approved
// proposal. The confirmed memory stays findable as before.
func TestT64PendingReplacementProposalVisibility(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed, res := h.proposeReplacement(t, folder, "t64", "Decidimos usar PostgreSQL como motor.")

	defaultSearch, err := h.search(t, SearchRequest{Query: "postgresql", ProjectID: confirmed.ProjectID})
	if err != nil {
		t.Fatalf("Search(default) = %v", err)
	}
	if ids := searchEntryIDs(defaultSearch); containsSearchID(ids, res.MemoryID) {
		t.Errorf("default search ids = %v, a pending proposal must be excluded", ids)
	}
	// The confirmed memory is still found by its own content.
	confirmedSearch, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: confirmed.ProjectID})
	if err != nil {
		t.Fatalf("Search(confirmed) = %v", err)
	}
	if ids := searchEntryIDs(confirmedSearch); !containsSearchID(ids, confirmed.MemoryID) {
		t.Errorf("search ids = %v, want the confirmed memory still found", ids)
	} else if entry := searchEntry(t, confirmedSearch, confirmed.MemoryID); !entry.PendingProposal {
		t.Error("confirmed entry PendingProposal = false, want true while the proposal is open")
	}

	withProposals, err := h.search(t, SearchRequest{Query: "postgresql", ProjectID: confirmed.ProjectID, IncludeProposals: true})
	if err != nil {
		t.Fatalf("Search(include_proposals) = %v", err)
	}
	if len(withProposals.Entries) != 1 {
		t.Fatalf("include_proposals entries = %+v, want the candidate only", withProposals.Entries)
	}
	entry := withProposals.Entries[0]
	if entry.MemoryID != res.MemoryID || entry.ProposalState != domain.ProposalPendingApproval ||
		entry.ProposalForMemoryID != confirmed.MemoryID {
		t.Errorf("include_proposals entry = %+v, want the candidate in pending_approval pointing at %q", entry, confirmed.MemoryID)
	}

	// Duplicates, similar candidates and topic matches never see a proposal.
	dup, err := h.agentSave(t, completeSave("t64-dup", "Decidimos usar PostgreSQL como motor.", folder))
	if err != nil {
		t.Fatalf("Save equal to the candidate = %v", err)
	}
	if !dup.DuplicateOf.IsEmpty() {
		t.Errorf("DuplicateOf = %q, want none: a pending proposal is not a duplicate", dup.DuplicateOf)
	}

	candidate := h.get(t, res.MemoryID)
	if !candidate.PendingProposal || candidate.ProposalState != domain.ProposalPendingApproval {
		t.Errorf("candidate get = pending_proposal %v state %q, want a pending proposal", candidate.PendingProposal, candidate.ProposalState)
	}
	if candidate.ProposalForMemoryID != confirmed.MemoryID || candidate.ProposalForVersion != 1 {
		t.Errorf("candidate get proposal target = %q v%d, want %q v1",
			candidate.ProposalForMemoryID, candidate.ProposalForVersion, confirmed.MemoryID)
	}
	pending, err := h.agentPending(t, PendingRequest{ProjectID: confirmed.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	if len(pending.Cases) != 1 || pending.Cases[0].ProposedForMemoryID != confirmed.MemoryID ||
		pending.Cases[0].ReplacementMemoryID != res.MemoryID {
		t.Errorf("Pending = %+v, want the proposal case on the confirmed memory naming %q", pending.Cases, res.MemoryID)
	}
}

// T145 (§4, C3): a candidate of a proposed replacement has its status computed
// like any memory (preliminary when incomplete), is not in force and never
// appears in the default search, never counts as current, and becomes in force
// when approved — here only the "up to pending" part is checked: while
// pending_approval, search and traversal exclude it and the confirmed memory
// stays the current one.
func TestT145PendingCandidateIsNotInForce(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "t145-confirmed", "Decidimos usar SQLite como motor.", folder)

	// An incomplete candidate (no retrieval_cue) has its status computed as
	// preliminary like any incomplete memory.
	req := supersedeNewContent("t145-propose", confirmed.MemoryID, 1, "Decidimos usar PostgreSQL como motor.")
	req.MemoryType = domain.MemoryTypeDecision
	req.RetrievalCue = ""
	res, err := h.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("agent Supersede = %v", err)
	}
	candidate := h.get(t, res.MemoryID)
	if candidate.Status != domain.StatusPreliminary {
		t.Errorf("candidate Status = %q, want preliminary computed like any memory", candidate.Status)
	}
	if candidate.ProposalState != domain.ProposalPendingApproval {
		t.Errorf("candidate ProposalState = %q, want pending_approval", candidate.ProposalState)
	}
	if len(candidate.MissingFields) == 0 || !strings.Contains(strings.Join(candidate.MissingFields, ","), "retrieval_cue") {
		t.Errorf("candidate MissingFields = %v, want retrieval_cue", candidate.MissingFields)
	}

	// Neither default search nor include_proposals counts it as current: with
	// include_proposals it is listed only as a pending proposal, and a similar
	// lookup never returns it as a candidate.
	found, err := h.search(t, SearchRequest{Query: "postgresql", ProjectID: confirmed.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	if containsSearchID(searchEntryIDs(found), res.MemoryID) {
		t.Errorf("default search ids = %v, want no pending candidate", searchEntryIDs(found))
	}
	if entry := searchEntry(t, func() SearchResult {
		res, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: confirmed.ProjectID})
		if err != nil {
			t.Fatalf("Search(confirmed) = %v", err)
		}
		return res
	}(), confirmed.MemoryID); entry.Status != domain.StatusActive {
		t.Errorf("confirmed entry status = %q, want active: the confirmed memory stays current", entry.Status)
	}

	// Similar candidates exclude a pending proposal.
	similar, err := h.search(t, SearchRequest{Query: "postgresql", ProjectID: confirmed.ProjectID, IncludeProposals: true})
	if err != nil {
		t.Fatalf("Search(include_proposals) = %v", err)
	}
	if len(similar.Entries) != 1 || similar.Entries[0].ProposalState != domain.ProposalPendingApproval {
		t.Errorf("include_proposals = %+v, want the candidate labelled pending_approval only", similar.Entries)
	}

	// The confirmed memory keeps its version, status and confirmation.
	gotConfirmed := h.get(t, confirmed.MemoryID)
	if gotConfirmed.Version != 1 || gotConfirmed.Status != domain.StatusActive ||
		gotConfirmed.DecisionConfirmation != domain.DecisionConfirmed || gotConfirmed.ValidUntil != nil {
		t.Errorf("confirmed = version %d status %q confirmation %q valid_until %v, want untouched v1 active confirmed",
			gotConfirmed.Version, gotConfirmed.Status, gotConfirmed.DecisionConfirmation, gotConfirmed.ValidUntil)
	}
	// Nothing was deleted: both memories and their versions remain.
	if n := countRows(t, openRawDB(t, h.dbPath), "memories"); n != 2 {
		t.Errorf("memories = %d, want 2", n)
	}
}
