package app

import (
	"context"
	"os"
	"path/filepath"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// pendingAs lists the open cases through the agent entry point with an empty
// actor filled in.
func (h *t5) agentPending(t *testing.T, req PendingRequest) (PendingResult, error) {
	t.Helper()
	if req.Actor == (domain.Actor{}) {
		req.Actor = agentActor()
	}
	return h.agent.Pending(context.Background(), req)
}

func (h *t5) trustedPending(t *testing.T, req PendingRequest) (PendingResult, error) {
	t.Helper()
	if req.Actor == (domain.Actor{}) {
		req.Actor = personActor()
	}
	return h.trusted.Pending(context.Background(), req)
}

// saveDecision saves one complete decision as the agent and returns it.
func (h *t5) saveDecision(t *testing.T, key, content, folder string) SaveResult {
	t.Helper()
	req := completeSave(key, content, folder)
	req.MemoryType = domain.MemoryTypeDecision
	res, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save decision(%s) = %v", key, err)
	}
	return res
}

// T75 (§5, S1): an agent saves a complete decision with provenance_level
// declared. It is stored decision_confirmation pending with authority
// agent_declared, and opens one approval / unconfirmed_decision case on that
// exact version with proposed_for_memory_id and proposed_for_version set; get,
// search, history and pending all show it.
func TestT75AgentSavesDecisionOpensApprovalCase(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	res := h.saveDecision(t, "t75", "Decidimos usar SQLite como motor.", folder)

	if res.DecisionConfirmation != domain.DecisionPending {
		t.Errorf("DecisionConfirmation = %q, want pending", res.DecisionConfirmation)
	}
	if res.Authority != domain.AuthorityAgentDeclared {
		t.Errorf("Authority = %q, want agent_declared", res.Authority)
	}
	if res.ProvenanceLevel != domain.ProvenanceDeclared {
		t.Errorf("ProvenanceLevel = %q, want declared", res.ProvenanceLevel)
	}
	if res.PendingCaseID.IsEmpty() {
		t.Fatal("PendingCaseID is empty, want the opened approval case")
	}

	// pending lists the case with the fields of §15 and nothing else.
	pending, err := h.agentPending(t, PendingRequest{ProjectID: res.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	if len(pending.Cases) != 1 {
		t.Fatalf("Pending = %+v, want one case", pending.Cases)
	}
	entry := pending.Cases[0]
	if entry.CaseID != res.PendingCaseID {
		t.Errorf("case_id = %q, want %q", entry.CaseID, res.PendingCaseID)
	}
	if entry.Kind != domain.CaseKindApproval || entry.CauseCode != domain.CaseCauseUnconfirmedDecision {
		t.Errorf("kind/cause = %q/%q, want approval/unconfirmed_decision", entry.Kind, entry.CauseCode)
	}
	if entry.MemoryID != res.MemoryID || entry.ProposedForMemoryID != res.MemoryID || entry.ProposedForVersion != 1 {
		t.Errorf("case target = memory %q proposed_for %q v%d, want %q v1",
			entry.MemoryID, entry.ProposedForMemoryID, entry.ProposedForVersion, res.MemoryID)
	}
	if entry.SecondMemoryID != "" || entry.Reason != "" || len(entry.ProposedFields) != 0 || len(entry.MissingFields) != 0 {
		t.Errorf("unexpected case load = %+v", entry)
	}
	if entry.CreatedAt.IsZero() {
		t.Error("case created_at is zero")
	}
	if !entry.NotConfirmed {
		t.Error("pending NotConfirmed = false on an unconfirmed decision case")
	}

	// get shows the pending confirmation, the not-confirmed label and the open
	// case as data; no confirmation row exists yet.
	got := h.get(t, res.MemoryID)
	if got.DecisionConfirmation != domain.DecisionPending {
		t.Errorf("get DecisionConfirmation = %q, want pending", got.DecisionConfirmation)
	}
	if !got.NotConfirmed {
		t.Error("get NotConfirmed = false on a pending decision")
	}
	if got.Authority != domain.AuthorityAgentDeclared || got.ProvenanceLevel != domain.ProvenanceDeclared {
		t.Errorf("get provenance/authority = %q/%q, want declared/agent_declared", got.ProvenanceLevel, got.Authority)
	}
	if len(got.OpenCases) != 1 || got.OpenCases[0].CaseID != res.PendingCaseID {
		t.Errorf("get OpenCases = %+v, want the approval case", got.OpenCases)
	}

	// search carries the not-confirmed data flag and the declared level.
	found, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: res.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	if len(found.Entries) != 1 {
		t.Fatalf("Search entries = %+v, want the decision", found.Entries)
	}
	if !found.Entries[0].NotConfirmed {
		t.Error("search NotConfirmed = false on a pending decision")
	}
	if found.Entries[0].DecisionConfirmation != domain.DecisionPending {
		t.Errorf("search DecisionConfirmation = %q, want pending", found.Entries[0].DecisionConfirmation)
	}
	if found.Entries[0].ProvenanceLevel != domain.ProvenanceDeclared {
		t.Errorf("search ProvenanceLevel = %q, want declared", found.Entries[0].ProvenanceLevel)
	}

	// history lists the case of the memory with its open status.
	hist := h.history(t, res.MemoryID)
	if len(hist.Cases) != 1 || hist.Cases[0].CaseID != res.PendingCaseID || hist.Cases[0].Status != domain.CaseStatusOpen {
		t.Errorf("history Cases = %+v, want the open approval case", hist.Cases)
	}

	// Exactly one case row was written, open, with the target columns.
	db := openRawDB(t, h.dbPath)
	var cases, confirmations int
	if err := db.QueryRow("SELECT count(*) FROM pending_cases WHERE status = 'open'").Scan(&cases); err != nil {
		t.Fatalf("count open cases: %v", err)
	}
	if cases != 1 {
		t.Errorf("open cases = %d, want 1", cases)
	}
	if err := db.QueryRow("SELECT count(*) FROM user_confirmations").Scan(&confirmations); err != nil {
		t.Fatalf("count confirmations: %v", err)
	}
	if confirmations != 0 {
		t.Errorf("user_confirmations = %d, want 0: an agent never confirms", confirmations)
	}
}

// T147 (§5, §4): a decision saved preliminary opens no case until it is
// complete; the agent that completes it with update moves it to active, labels
// it not confirmed and opens its approval case on the new version.
func TestT147PreliminaryDecisionOpensCaseWhenCompleted(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("t147", "Decidimos usar SQLite como motor.", folder)
	req.MemoryType = domain.MemoryTypeDecision
	req.Relevance = ""
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if saved.Status != domain.StatusPreliminary {
		t.Fatalf("saved status = %q, want preliminary", saved.Status)
	}
	if saved.DecisionConfirmation != domain.DecisionPending {
		t.Errorf("DecisionConfirmation = %q, want pending", saved.DecisionConfirmation)
	}
	if !saved.PendingCaseID.IsEmpty() {
		t.Errorf("PendingCaseID = %q, want none for a preliminary decision", saved.PendingCaseID)
	}
	pending, err := h.agentPending(t, PendingRequest{ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	// The only open case of a preliminary decision is the mechanical
	// incomplete_memory case of §13; no approval case is opened until complete.
	if len(pending.Cases) != 1 || pending.Cases[0].Kind != domain.CaseKindMechanical ||
		pending.Cases[0].CauseCode != domain.CaseCauseIncompleteMemory {
		t.Errorf("Pending = %+v, want only the mechanical incomplete_memory case", pending.Cases)
	}

	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t147-complete",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Relevance:       ptr("guia las decisiones del proyecto"),
	})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	if res.Status != domain.StatusActive {
		t.Errorf("Status = %q, want active", res.Status)
	}
	if res.Version != 2 {
		t.Errorf("Version = %d, want 2", res.Version)
	}
	if res.DecisionConfirmation != domain.DecisionPending {
		t.Errorf("DecisionConfirmation = %q, want pending", res.DecisionConfirmation)
	}
	if res.Authority != domain.AuthorityAgentDeclared {
		t.Errorf("Authority = %q, want agent_declared", res.Authority)
	}
	if res.PendingCaseID.IsEmpty() {
		t.Fatal("PendingCaseID is empty, want the case of the new version")
	}
	got := h.get(t, saved.MemoryID)
	if !got.NotConfirmed {
		t.Error("get NotConfirmed = false after completing the decision")
	}
	if len(got.OpenCases) != 1 {
		t.Fatalf("get OpenCases = %+v, want one case", got.OpenCases)
	}
	if got.OpenCases[0].CaseID != res.PendingCaseID ||
		got.OpenCases[0].ProposedForMemoryID != saved.MemoryID ||
		got.OpenCases[0].ProposedForVersion != 2 {
		t.Errorf("open case = %+v, want case %q on version 2", got.OpenCases[0], res.PendingCaseID)
	}
	pending, err = h.agentPending(t, PendingRequest{ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Pending after completion = %v", err)
	}
	if len(pending.Cases) != 1 || pending.Cases[0].CaseID != res.PendingCaseID ||
		pending.Cases[0].CauseCode != domain.CaseCauseUnconfirmedDecision ||
		pending.Cases[0].ProposedForVersion != 2 {
		t.Errorf("Pending after completion = %+v, want one case on version 2", pending.Cases)
	}
}

// pending (§15, S5): every actor lists the open cases with the listed fields;
// project_id and kind filter, a foreign project is never listed, an unknown
// project is not_found, an unknown kind is invalid_input and the read writes
// nothing.
func TestE3PendingFiltersByProjectAndKindAndNeverCrossesProjects(t *testing.T) {
	h := newT5(t)
	folderOne := h.folder(t, "one")
	folderTwo := h.folder(t, "two")
	first := h.saveDecision(t, "pend-1", "Decidimos usar SQLite como motor.", folderOne)
	second := h.saveDecision(t, "pend-2", "Decidimos usar Go para el nucleo.", folderTwo)

	all, err := h.trustedPending(t, PendingRequest{})
	if err != nil {
		t.Fatalf("Pending all = %v", err)
	}
	if len(all.Cases) != 2 {
		t.Fatalf("Pending all = %+v, want the two open cases", all.Cases)
	}
	if all.Cases[0].CaseID != first.PendingCaseID || all.Cases[1].CaseID != second.PendingCaseID {
		t.Errorf("Pending order = %q, %q; want creation order", all.Cases[0].CaseID, all.Cases[1].CaseID)
	}
	before := tableCounts(t, h.dbPath)

	// A project filter lists only that project's cases, for both entry points.
	for _, trusted := range []bool{false, true} {
		var res PendingResult
		if trusted {
			res, err = h.trustedPending(t, PendingRequest{ProjectID: second.ProjectID})
		} else {
			res, err = h.agentPending(t, PendingRequest{ProjectID: second.ProjectID})
		}
		if err != nil {
			t.Fatalf("Pending(project) = %v", err)
		}
		if len(res.Cases) != 1 || res.Cases[0].CaseID != second.PendingCaseID ||
			res.Cases[0].MemoryID != second.MemoryID {
			t.Errorf("Pending(project %q) = %+v, want only that project's case", second.ProjectID, res.Cases)
		}
	}
	// The first project never sees the second project's case.
	onlyOne, err := h.agentPending(t, PendingRequest{ProjectID: first.ProjectID})
	if err != nil {
		t.Fatalf("Pending(first) = %v", err)
	}
	if len(onlyOne.Cases) != 1 || onlyOne.Cases[0].CaseID != first.PendingCaseID {
		t.Errorf("Pending(first) = %+v, want only the first project's case", onlyOne.Cases)
	}

	// A kind filter narrows the list; a kind with no case is an empty list.
	approvals, err := h.trustedPending(t, PendingRequest{Kind: domain.CaseKindApproval})
	if err != nil {
		t.Fatalf("Pending(approval) = %v", err)
	}
	if len(approvals.Cases) != 2 {
		t.Errorf("Pending(approval) = %+v, want both approval cases", approvals.Cases)
	}
	mechanical, err := h.trustedPending(t, PendingRequest{Kind: domain.CaseKindMechanical})
	if err != nil {
		t.Fatalf("Pending(mechanical) = %v", err)
	}
	if len(mechanical.Cases) != 0 {
		t.Errorf("Pending(mechanical) = %+v, want none", mechanical.Cases)
	}

	// Unknown kind is invalid_input naming the field; unknown project not_found.
	_, err = h.trustedPending(t, PendingRequest{Kind: domain.CaseKind("bogus")})
	requireCode(t, err, domain.CodeInvalidInput, "kind")
	_, err = h.agentPending(t, PendingRequest{ProjectID: "no-such-project"})
	requireCode(t, err, domain.CodeNotFound, "project_id")
	// The actor still has to be valid.
	_, err = h.agent.Pending(context.Background(), PendingRequest{Actor: domain.Actor{Kind: domain.ActorAgent, AgentID: "agent-1"}})
	requireCode(t, err, domain.CodeInvalidInput, "device_id")

	if after := tableCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("pending wrote to the store: %v -> %v", before, after)
	}
}

func equalCounts(a, b map[string]int) bool {
	if len(a) != len(b) {
		return false
	}
	for k, v := range a {
		if b[k] != v {
			return false
		}
	}
	return true
}

// T70 (§5, §13, D-E3-12, D-E3-13): while an approval case is open, a later
// write that does not confirm the memory never closes it; the agent update
// that changes the version leaves the case open and still the one listed.
// Only the user's own confirmation of the exact version removes the cause and
// the core absorbs the case with cause_gone (R4-001).
func TestT70LaterWritesNeverCloseAnOpenApprovalCase(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveDecision(t, "t70", "Decidimos usar SQLite como motor.", folder)
	caseID := saved.PendingCaseID

	updated, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t70-agent",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("Decidimos usar SQLite en modo WAL."),
	})
	if err != nil {
		t.Fatalf("agent Update = %v", err)
	}
	if updated.PendingCaseID != caseID {
		t.Errorf("PendingCaseID after update = %q, want the still-open case %q", updated.PendingCaseID, caseID)
	}
	if updated.Version != 2 {
		t.Errorf("Version = %d, want 2", updated.Version)
	}

	got := h.get(t, saved.MemoryID)
	var open int
	for _, c := range got.OpenCases {
		if c.CaseID == caseID {
			open++
			if c.Status != domain.CaseStatusOpen || c.Resolution != "" || c.ResolvedAt != nil {
				t.Errorf("open case = %+v, want it still open and unresolved", c)
			}
		}
	}
	if open != 1 {
		t.Errorf("open cases = %+v, want the original case %q still open", got.OpenCases, caseID)
	}
	pending, err := h.agentPending(t, PendingRequest{ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	if len(pending.Cases) != 1 || pending.Cases[0].CaseID != caseID {
		t.Errorf("Pending = %+v, want only the original open case %q", pending.Cases, caseID)
	}
	// Only one case row exists: no second case was opened for the new version
	// while the first one is still open (§3 uniqueness per cause and memory).
	db := openRawDB(t, h.dbPath)
	var cases int
	if err := db.QueryRow("SELECT count(*) FROM pending_cases").Scan(&cases); err != nil {
		t.Fatalf("count cases: %v", err)
	}
	if cases != 1 {
		t.Errorf("pending_cases rows = %d, want 1", cases)
	}

	// The trusted client's update confirms version 3, so the cause of the
	// unconfirmed_decision case is gone and the core absorbs it (§5, D-E3-13).
	if _, err := h.trustedUpdate(t, UpdateRequest{
		IdempotencyKey:  "t70-person",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 2,
		Relevance:       ptr("guia las decisiones del proyecto"),
	}); err != nil {
		t.Fatalf("trusted Update = %v", err)
	}
	after := h.get(t, saved.MemoryID)
	if after.DecisionConfirmation != domain.DecisionConfirmed || len(after.OpenCases) != 0 {
		t.Errorf("after trusted confirmation = decision %q cases %+v, want confirmed and none open",
			after.DecisionConfirmation, after.OpenCases)
	}
}

// A new version of a decision that is not confirmed opens a case again: after
// the user rejected version 1 and its case is closed, a later update that
// creates version 2 opens a fresh case for version 2 (T77, §5).
func TestE3NewDecisionVersionOpensItsCaseAgain(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveDecision(t, "newver", "Decidimos usar SQLite como motor.", folder)

	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "newver-reject",
		CaseID:           saved.PendingCaseID,
		Resolution:       domain.CaseResolutionRejected,
		ResolutionReason: "todavia no lo decidimos",
	}); err != nil {
		t.Fatalf("Reject = %v", err)
	}
	if pending, err := h.agentPending(t, PendingRequest{ProjectID: saved.ProjectID}); err != nil {
		t.Fatalf("Pending = %v", err)
	} else if len(pending.Cases) != 0 {
		t.Errorf("Pending after reject = %+v, want none", pending.Cases)
	}

	// An unchanged write keeps the declined confirmation and opens nothing.
	unchanged, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "newver-unchanged",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("Decidimos usar SQLite como motor."),
	})
	if err != nil {
		t.Fatalf("unchanged Update = %v", err)
	}
	if !unchanged.UnchangedVersion || unchanged.DecisionConfirmation != domain.DecisionDeclined {
		t.Errorf("unchanged update = %+v, want unchanged_version and declined", unchanged)
	}
	if !unchanged.PendingCaseID.IsEmpty() {
		t.Errorf("unchanged update PendingCaseID = %q, want none for the same version", unchanged.PendingCaseID)
	}
	if pending, err := h.agentPending(t, PendingRequest{ProjectID: saved.ProjectID}); err != nil {
		t.Fatalf("Pending = %v", err)
	} else if len(pending.Cases) != 0 {
		t.Errorf("Pending after rejected version and unchanged write = %+v, want none", pending.Cases)
	}

	// A new version opens a case again, on the new version.
	next, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "newver-agent",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("Decidimos usar SQLite en modo WAL."),
	})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	if next.Version != 2 {
		t.Errorf("Version = %d, want 2", next.Version)
	}
	if next.DecisionConfirmation != domain.DecisionPending {
		t.Errorf("DecisionConfirmation = %q, want pending on the new version", next.DecisionConfirmation)
	}
	if next.PendingCaseID.IsEmpty() || next.PendingCaseID == saved.PendingCaseID {
		t.Errorf("PendingCaseID = %q, want a fresh case for version 2", next.PendingCaseID)
	}
	pending, err := h.agentPending(t, PendingRequest{ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	if len(pending.Cases) != 1 || pending.Cases[0].CaseID != next.PendingCaseID ||
		pending.Cases[0].ProposedForVersion != 2 {
		t.Errorf("Pending = %+v, want one case on version 2", pending.Cases)
	}
}

// A migrated decision (D-E3-1) already carries its open case: saving or
// updating it must not add a second case for the same cause and memory. The
// use case checks for the open case before inserting.
func TestE3ExistingOpenCaseIsReusedNotDuplicated(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveDecision(t, "reuse", "Decidimos usar SQLite como motor.", folder)
	// An update of the unconfirmed decision that changes the version keeps the
	// single open case: one case per cause and memory while it is open (§3).
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "reuse-1",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Relevance:       ptr("guia las decisiones del proyecto"),
	}); err != nil {
		t.Fatalf("Update = %v", err)
	}
	db := openRawDB(t, h.dbPath)
	var cases int
	if err := db.QueryRow("SELECT count(*) FROM pending_cases WHERE status = 'open'").Scan(&cases); err != nil {
		t.Fatalf("count open cases: %v", err)
	}
	if cases != 1 {
		t.Errorf("open cases = %d, want 1", cases)
	}
}

// T23 (§6, C6): a person confirms a decision about a technical fact through
// the trusted path. The decision answers effective provenance selected and
// authority user_confirmed, while a user confirmation proves a decision and
// never a technical fact: verified_fact is still lowered to inference without
// evidence and to observation with evidence that does not verify.
func TestT23UserConfirmedDecisionDoesNotEnableVerifiedFact(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")

	t.Run("no evidence lowers verified_fact to inference", func(t *testing.T) {
		req := completeSave("t23-none", "Decidimos usar SQLite como motor.", folder)
		req.MemoryType = domain.MemoryTypeDecision
		req.EpistemicStatus = domain.EpistemicVerifiedFact
		res, err := h.trustedSave(t, req)
		if err != nil {
			t.Fatalf("trusted Save = %v", err)
		}
		if res.ProvenanceLevel != domain.ProvenanceSelected || res.Authority != domain.AuthorityUserConfirmed {
			t.Errorf("provenance/authority = %q/%q, want selected/user_confirmed", res.ProvenanceLevel, res.Authority)
		}
		if res.DecisionConfirmation != domain.DecisionConfirmed {
			t.Errorf("DecisionConfirmation = %q, want confirmed", res.DecisionConfirmation)
		}
		if res.EpistemicStatus != domain.EpistemicInference || !res.EpistemicStatusLowered {
			t.Errorf("epistemic = %q lowered %v, want inference and lowered",
				res.EpistemicStatus, res.EpistemicStatusLowered)
		}
		got := h.get(t, res.MemoryID)
		if got.Authority != domain.AuthorityUserConfirmed || got.DecisionConfirmation != domain.DecisionConfirmed {
			t.Errorf("get authority/decision = %q/%q, want user_confirmed/confirmed",
				got.Authority, got.DecisionConfirmation)
		}
		if got.EpistemicStatus != domain.EpistemicInference {
			t.Errorf("get EpistemicStatus = %q, want inference", got.EpistemicStatus)
		}
	})

	t.Run("unverifiable evidence lowers verified_fact to observation", func(t *testing.T) {
		req := completeSave("t23-report", "Decidimos usar SQLite en modo WAL.", folder)
		req.MemoryType = domain.MemoryTypeDecision
		req.EpistemicStatus = domain.EpistemicVerifiedFact
		req.Evidence = []EvidenceInput{reportEvidence("el agente informa del hecho tecnico")}
		res, err := h.trustedSave(t, req)
		if err != nil {
			t.Fatalf("trusted Save = %v", err)
		}
		if res.Authority != domain.AuthorityUserConfirmed {
			t.Errorf("Authority = %q, want user_confirmed", res.Authority)
		}
		if res.EpistemicStatus != domain.EpistemicObservation || !res.EpistemicStatusLowered {
			t.Errorf("epistemic = %q lowered %v, want observation and lowered",
				res.EpistemicStatus, res.EpistemicStatusLowered)
		}
		got := h.get(t, res.MemoryID)
		if got.EpistemicStatus != domain.EpistemicObservation {
			t.Errorf("get EpistemicStatus = %q, want observation", got.EpistemicStatus)
		}
		if len(got.Evidence) != 1 || got.Evidence[0].Kind != domain.EvidenceReport ||
			got.Evidence[0].Origin != domain.EvidenceOriginTrustedClient {
			t.Errorf("get Evidence = %+v, want one report from the trusted client", got.Evidence)
		}
	})

	t.Run("approving the decision confirms it and still does not verify the fact", func(t *testing.T) {
		req := completeSave("t23-approved", "Decidimos usar SQLite sin ORM.", folder)
		req.MemoryType = domain.MemoryTypeDecision
		req.EpistemicStatus = domain.EpistemicVerifiedFact
		saved, err := h.agentSave(t, req)
		if err != nil {
			t.Fatalf("agent Save = %v", err)
		}
		if saved.EpistemicStatus != domain.EpistemicInference || !saved.EpistemicStatusLowered {
			t.Fatalf("saved epistemic = %q lowered %v, want inference and lowered",
				saved.EpistemicStatus, saved.EpistemicStatusLowered)
		}
		approved, err := h.trustedResolve(t, ResolveRequest{
			IdempotencyKey:   "t23-approve",
			CaseID:           saved.PendingCaseID,
			Resolution:       domain.CaseResolutionApproved,
			ResolutionReason: "confirmo la decision",
			ExpectedVersion:  1,
		})
		if err != nil {
			t.Fatalf("Resolve(approved) = %v", err)
		}
		if approved.Authority != domain.AuthorityUserConfirmed {
			t.Errorf("Resolve Authority = %q, want user_confirmed", approved.Authority)
		}
		got := h.get(t, saved.MemoryID)
		if got.Authority != domain.AuthorityUserConfirmed || got.DecisionConfirmation != domain.DecisionConfirmed {
			t.Errorf("get authority/decision = %q/%q, want user_confirmed/confirmed",
				got.Authority, got.DecisionConfirmation)
		}
		if got.EpistemicStatus != domain.EpistemicInference {
			t.Errorf("get EpistemicStatus = %q, want inference: a confirmation is not technical evidence",
				got.EpistemicStatus)
		}
	})
}

// T80 (§5, §6, C5, C6): an agent adds evidence to a confirmed decision. No new
// version is created (current_version unchanged), the version's confirmation
// is preserved, verified_fact is re-evaluated against the verifiable evidence
// of that version, and authority stays the same.
func TestT80AgentEvidenceOnConfirmedDecisionKeepsVersionAndConfirmation(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")

	t.Run("confirmed verified fact is lowered when its evidence no longer verifies", func(t *testing.T) {
		file := filepath.Join(folder, "doc.txt")
		if err := os.WriteFile(file, []byte("func f() {}\n"), 0o600); err != nil {
			t.Fatal(err)
		}
		req := completeSave("t80-reeval", "Decidimos usar la funcion f.", folder)
		req.MemoryType = domain.MemoryTypeDecision
		req.EpistemicStatus = domain.EpistemicVerifiedFact
		req.Evidence = []EvidenceInput{
			fileExcerptEvidence("doc.txt", "abc123", "func f() {}", evidenceFingerprint(t, file)),
		}
		saved, err := h.trustedSave(t, req)
		if err != nil {
			t.Fatalf("trusted Save = %v", err)
		}
		if saved.EpistemicStatus != domain.EpistemicVerifiedFact || saved.EpistemicStatusLowered {
			t.Fatalf("saved epistemic = %q lowered %v, want verified_fact and not lowered",
				saved.EpistemicStatus, saved.EpistemicStatusLowered)
		}
		if saved.Authority != domain.AuthorityUserConfirmed || saved.DecisionConfirmation != domain.DecisionConfirmed {
			t.Fatalf("saved authority/decision = %q/%q, want user_confirmed/confirmed",
				saved.Authority, saved.DecisionConfirmation)
		}
		confirmationsBefore := len(confirmationsOf(t, h.dbPath, saved.MemoryID))
		totalCasesBefore, openCasesBefore := caseCounts(t, h.dbPath)

		// The file changes, so the excerpt stored for version 1 no longer
		// verifies. Adding evidence re-evaluates verified_fact.
		if err := os.WriteFile(file, []byte("func f() { changed() }\n"), 0o600); err != nil {
			t.Fatal(err)
		}
		res, err := h.agentUpdate(t, UpdateRequest{
			IdempotencyKey:  "t80-add-reeval",
			MemoryID:        saved.MemoryID,
			ExpectedVersion: 1,
			Evidence:        []EvidenceInput{reportEvidence("informe adicional del agente")},
		})
		if err != nil {
			t.Fatalf("agent Update(evidence only) = %v", err)
		}
		if !res.UnchangedVersion || res.Version != 1 {
			t.Errorf("Update = version %d unchanged %v, want unchanged version 1",
				res.Version, res.UnchangedVersion)
		}
		if res.Authority != domain.AuthorityUserConfirmed || res.ProvenanceLevel != domain.ProvenanceSelected {
			t.Errorf("Update provenance/authority = %q/%q, want selected/user_confirmed",
				res.ProvenanceLevel, res.Authority)
		}
		if res.DecisionConfirmation != domain.DecisionConfirmed {
			t.Errorf("Update DecisionConfirmation = %q, want confirmed", res.DecisionConfirmation)
		}
		if res.EpistemicStatus != domain.EpistemicObservation || !res.EpistemicStatusLowered {
			t.Errorf("Update epistemic = %q lowered %v, want observation and lowered",
				res.EpistemicStatus, res.EpistemicStatusLowered)
		}

		got := h.get(t, saved.MemoryID)
		if got.Version != 1 {
			t.Errorf("get Version = %d, want 1: evidence creates no version", got.Version)
		}
		if got.Authority != domain.AuthorityUserConfirmed || got.ProvenanceLevel != domain.ProvenanceSelected {
			t.Errorf("get provenance/authority = %q/%q, want selected/user_confirmed",
				got.ProvenanceLevel, got.Authority)
		}
		if got.DecisionConfirmation != domain.DecisionConfirmed || got.NotConfirmed {
			t.Errorf("get DecisionConfirmation = %q not_confirmed %v, want confirmed",
				got.DecisionConfirmation, got.NotConfirmed)
		}
		if got.EpistemicStatus != domain.EpistemicObservation {
			t.Errorf("get EpistemicStatus = %q, want observation", got.EpistemicStatus)
		}
		if len(got.Evidence) != 2 || got.Evidence[1].AddedAtVersion != 1 ||
			got.Evidence[1].Origin != domain.EvidenceOriginAgent {
			t.Errorf("get Evidence = %+v, want the agent report added at version 1", got.Evidence)
		}
		if len(got.OpenCases) != 0 {
			t.Errorf("get OpenCases = %+v, want none", got.OpenCases)
		}
		if after := len(confirmationsOf(t, h.dbPath, saved.MemoryID)); after != confirmationsBefore {
			t.Errorf("user_confirmations = %d rows, want %d unchanged", after, confirmationsBefore)
		}
		if total, open := caseCounts(t, h.dbPath); total != totalCasesBefore || open != openCasesBefore {
			t.Errorf("pending_cases = %d total / %d open, want %d/%d unchanged",
				total, open, totalCasesBefore, openCasesBefore)
		}
		if origin := storedVersionProvenance(t, h.dbPath, saved.MemoryID, 1); origin != domain.ProvenanceSelected {
			t.Errorf("stored origin = %q, want selected", origin)
		}
		hist := h.history(t, saved.MemoryID)
		if len(hist.Versions) != 1 || hist.Versions[0].ProvenanceLevel != domain.ProvenanceSelected ||
			!hist.Versions[0].Confirmed {
			t.Errorf("history = %+v, want one version with origin selected and confirmed", hist.Versions)
		}
	})

	t.Run("confirmed verified fact stays verified when its evidence still verifies", func(t *testing.T) {
		file := filepath.Join(folder, "keep.txt")
		if err := os.WriteFile(file, []byte("func g() {}\n"), 0o600); err != nil {
			t.Fatal(err)
		}
		req := completeSave("t80-keep", "Decidimos usar la funcion g.", folder)
		req.MemoryType = domain.MemoryTypeDecision
		req.EpistemicStatus = domain.EpistemicVerifiedFact
		req.Evidence = []EvidenceInput{
			fileExcerptEvidence("keep.txt", "abc123", "func g() {}", evidenceFingerprint(t, file)),
		}
		saved, err := h.trustedSave(t, req)
		if err != nil {
			t.Fatalf("trusted Save = %v", err)
		}
		res, err := h.agentUpdate(t, UpdateRequest{
			IdempotencyKey:  "t80-add-keep",
			MemoryID:        saved.MemoryID,
			ExpectedVersion: 1,
			Evidence:        []EvidenceInput{reportEvidence("informe adicional del agente")},
		})
		if err != nil {
			t.Fatalf("agent Update(evidence only) = %v", err)
		}
		if !res.UnchangedVersion || res.Version != 1 {
			t.Errorf("Update = version %d unchanged %v, want unchanged version 1",
				res.Version, res.UnchangedVersion)
		}
		if res.EpistemicStatus != domain.EpistemicVerifiedFact || res.EpistemicStatusLowered {
			t.Errorf("Update epistemic = %q lowered %v, want verified_fact and not lowered",
				res.EpistemicStatus, res.EpistemicStatusLowered)
		}
		if res.Authority != domain.AuthorityUserConfirmed || res.DecisionConfirmation != domain.DecisionConfirmed {
			t.Errorf("Update authority/decision = %q/%q, want user_confirmed/confirmed",
				res.Authority, res.DecisionConfirmation)
		}
		got := h.get(t, saved.MemoryID)
		if got.Version != 1 || got.EpistemicStatus != domain.EpistemicVerifiedFact ||
			got.Authority != domain.AuthorityUserConfirmed || len(got.Evidence) != 2 {
			t.Errorf("get = version %d epistemic %q authority %q evidence %d, want 1/verified_fact/user_confirmed/2",
				got.Version, got.EpistemicStatus, got.Authority, len(got.Evidence))
		}
	})
}
