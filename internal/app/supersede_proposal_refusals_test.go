package app

import (
	"reflect"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// D-E4-12: an agent never creates global content. A confirmed GLOBAL decision
// proposed to be replaced with new content would create a global candidate
// memory, so the proposal is refused on scope and writes nothing: the safer
// reading, since no agent write may create global content even as a pending
// candidate.
func TestE4ProposalGlobalConfirmedDecisionNewContentIsForbidden(t *testing.T) {
	h := newT5(t)
	req := completeSave("tglobal-save", "Decidimos usar SQLite como motor.", h.folder(t, "notes"))
	req.Scope = domain.ScopeGlobal
	req.MemoryType = domain.MemoryTypeDecision
	saved, err := h.trustedSave(t, req)
	if err != nil {
		t.Fatalf("trusted Save global decision = %v", err)
	}
	confirmed := h.get(t, saved.MemoryID)
	if confirmed.Scope != domain.ScopeGlobal || confirmed.DecisionConfirmation != domain.DecisionConfirmed {
		t.Fatalf("fixture = scope %q confirmation %q, want global confirmed", confirmed.Scope, confirmed.DecisionConfirmation)
	}
	before := fullStoreCounts(t, h.dbPath)
	proposal := supersedeNewContent("tglobal-propose", saved.MemoryID, 1, "Decidimos usar PostgreSQL como motor.")
	proposal.MemoryType = domain.MemoryTypeDecision
	_, err = h.agentSupersede(t, proposal)
	requireCode(t, err, domain.CodeForbidden, "scope")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("forbidden global proposal wrote to the store: %v -> %v", before, after)
	}
	assertNoIdempotencyKey(t, h.dbPath, "tglobal-propose")
	if got := stateOf(h.get(t, saved.MemoryID)); !reflect.DeepEqual(got, stateOf(confirmed)) {
		t.Errorf("global confirmed decision changed: %+v -> %+v", stateOf(confirmed), got)
	}

	// An existing global replacement_id is allowed by D-E4-12: the agent
	// proposes with a memory that already exists, creating no global content.
	// A global unconfirmed decision (cited trusted save) is an existing global
	// replacement_id the agent may propose with; it is not a confirmed decision.
	replReq := completeSave("tglobal-repl", "Decidimos usar PostgreSQL como motor.", h.folder(t, "notes"))
	replReq.Scope = domain.ScopeGlobal
	replReq.MemoryType = domain.MemoryTypeDecision
	replReq.ProvenanceLevel = domain.ProvenanceCited
	repl, err := h.trustedSave(t, replReq)
	if err != nil {
		t.Fatalf("trusted Save global replacement = %v", err)
	}
	res, err := h.agentSupersede(t, SupersedeRequest{
		IdempotencyKey:  "tglobal-propose-existing",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		ReplacementID:   repl.MemoryID,
	})
	if err != nil {
		t.Fatalf("agent Supersede with existing global replacement_id = %v", err)
	}
	if res.ProposalState != domain.ProposalPendingApproval || res.PendingCaseID.IsEmpty() {
		t.Errorf("result = %+v, want a pending proposal", res)
	}
	if got := h.get(t, saved.MemoryID); got.Status != domain.StatusActive || got.ValidUntil != nil {
		t.Errorf("global confirmed = status %q valid_until %v, want untouched", got.Status, got.ValidUntil)
	}
}

// User decision (2027-01-01): an existing confirmed decision as replacement_id
// is allowed as a proposal, since nothing about it changes: it stays visible
// and untouched and only the approval case is opened on the confirmed target.
func TestE4ProposalReplacementIsConfirmedDecisionIsAllowedUntouched(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "trepl-target", "Decidimos usar SQLite como motor.", folder)
	replacement := h.confirmedDecision(t, "trepl-source", "Decidimos usar PostgreSQL como motor.", folder)
	beforeConfirmed := h.get(t, confirmed.MemoryID)
	beforeReplacement := h.get(t, replacement.MemoryID)

	res, err := h.agentSupersede(t, SupersedeRequest{
		IdempotencyKey:  "trepl-propose",
		MemoryID:        confirmed.MemoryID,
		ExpectedVersion: 1,
		ReplacementID:   replacement.MemoryID,
	})
	if err != nil {
		t.Fatalf("agent Supersede with confirmed replacement_id = %v, want a proposal", err)
	}
	if res.ProposalState != domain.ProposalPendingApproval || res.PendingCaseID.IsEmpty() {
		t.Errorf("result = %+v, want pending_approval with the replacement case", res)
	}
	if got := h.get(t, replacement.MemoryID); !reflect.DeepEqual(got, beforeReplacement) {
		t.Errorf("confirmed replacement changed by the proposal: %+v -> %+v", beforeReplacement, got)
	}
	gotTarget := h.get(t, confirmed.MemoryID)
	if !reflect.DeepEqual(stateOf(gotTarget), stateOf(beforeConfirmed)) || gotTarget.ValidUntil != nil {
		t.Errorf("confirmed target changed by the proposal: %+v -> %+v", stateOf(beforeConfirmed), stateOf(gotTarget))
	}
	found, err := h.search(t, SearchRequest{Query: "postgresql", ProjectID: confirmed.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	if !containsSearchID(searchEntryIDs(found), replacement.MemoryID) {
		t.Errorf("search ids = %v, want the confirmed replacement still visible", searchEntryIDs(found))
	}
}

// §5, user decision (2027-01-01): with an existing replacement_id the proposal
// writes ONLY the approval case on the confirmed memory: the replacement row is
// untouched (no proposal_state, same version and validity) and it stays visible
// in default search, duplicates and similar candidates. "La propuesta vive
// aparte, en el caso pendiente".
func TestE4ExistingReplacementCandidateStaysVisibleAndUntouched(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "tleave-confirmed", "Decidimos usar SQLite como motor.", folder)
	replacement := h.saveSearch(t, "tleave-replacement", "Decidimos usar PostgreSQL como motor.", folder)
	beforeReplacement := h.get(t, replacement.MemoryID)
	beforeRow := fullStoreCounts(t, h.dbPath)

	if _, err := h.agentSupersede(t, SupersedeRequest{
		IdempotencyKey:  "tleave-propose",
		MemoryID:        confirmed.MemoryID,
		ExpectedVersion: 1,
		ReplacementID:   replacement.MemoryID,
	}); err != nil {
		t.Fatalf("agent Supersede = %v", err)
	}
	afterReplacement := h.get(t, replacement.MemoryID)
	if !reflect.DeepEqual(afterReplacement, beforeReplacement) {
		t.Errorf("replacement memory changed by the proposal:\nbefore %+v\nafter  %+v", beforeReplacement, afterReplacement)
	}
	if afterReplacement.ProposalState != domain.ProposalNone ||
		!afterReplacement.ProposalForMemoryID.IsEmpty() || afterReplacement.ProposalForVersion != 0 {
		t.Errorf("replacement proposal fields = %q/%q/%d, want untouched none",
			afterReplacement.ProposalState, afterReplacement.ProposalForMemoryID, afterReplacement.ProposalForVersion)
	}
	// Only the approval case was written: one new pending_cases row, nothing
	// else in the store.
	afterRow := fullStoreCounts(t, h.dbPath)
	if afterRow["pending_cases"] != beforeRow["pending_cases"]+1 {
		t.Errorf("pending_cases = %d -> %d, want exactly one new row", beforeRow["pending_cases"], afterRow["pending_cases"])
	}
	for table, n := range beforeRow {
		want := n
		if table == "pending_cases" || table == "idempotency_keys" {
			want = n + 1
		}
		if afterRow[table] != want {
			t.Errorf("table %s rows = %d, want %d", table, afterRow[table], want)
		}
	}

	// It stays in the default search, as a duplicate candidate and similar.
	after, err := h.search(t, SearchRequest{Query: "postgresql", ProjectID: confirmed.ProjectID})
	if err != nil {
		t.Fatalf("Search after = %v", err)
	}
	if ids := searchEntryIDs(after); !containsSearchID(ids, replacement.MemoryID) {
		t.Errorf("default search ids = %v, want the replacement still visible", ids)
	} else if entry := searchEntry(t, after, replacement.MemoryID); entry.ProposalState != domain.ProposalNone {
		t.Errorf("replacement entry proposal_state = %q, want none", entry.ProposalState)
	}
	dup, err := h.agentSave(t, completeSave("tleave-dup", "Decidimos usar PostgreSQL como motor.", folder))
	if err != nil {
		t.Fatalf("Save equal to replacement = %v", err)
	}
	if dup.DuplicateOf != replacement.MemoryID {
		t.Errorf("DuplicateOf = %q, want the replacement %q still a duplicate", dup.DuplicateOf, replacement.MemoryID)
	}
}

// E4T4 handoff safety: today's resolve must not close a replacement proposal
// case as approved or rejected without applying the replacement. It refuses
// with invalid_input naming the cause as not available yet and changes
// nothing, leaving the case open. Update-based confirmed_decision_change cases
// keep resolving as before (T109).
func TestE4ResolveReplacementProposalCaseRefusedSafely(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed, res := h.proposeReplacement(t, folder, "tresolve", "Decidimos usar PostgreSQL como motor.")
	beforeCounts := fullStoreCounts(t, h.dbPath)
	beforeConfirmed := h.get(t, confirmed.MemoryID)
	beforeCandidate := h.get(t, res.MemoryID)

	for _, resolution := range []domain.CaseResolution{domain.CaseResolutionApproved, domain.CaseResolutionRejected} {
		req := ResolveRequest{
			IdempotencyKey:   "tresolve-" + string(resolution),
			CaseID:           res.PendingCaseID,
			Resolution:       resolution,
			ResolutionReason: "intento de resolver el reemplazo",
		}
		if resolution == domain.CaseResolutionApproved {
			req.ExpectedVersion = 1
		}
		_, err := h.trustedResolve(t, req)
		requireCode(t, err, domain.CodeInvalidInput, "cause_code")
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, beforeCounts) {
		t.Errorf("refused resolve wrote to the store: %v -> %v", beforeCounts, after)
	}
	assertNoIdempotencyKey(t, h.dbPath, "tresolve-approved")
	assertNoIdempotencyKey(t, h.dbPath, "tresolve-rejected")
	if got := h.get(t, confirmed.MemoryID); !reflect.DeepEqual(stateOf(got), stateOf(beforeConfirmed)) ||
		got.PendingProposal != beforeConfirmed.PendingProposal {
		t.Errorf("confirmed changed by refused resolve: %+v -> %+v", stateOf(beforeConfirmed), stateOf(got))
	}
	if got := h.get(t, res.MemoryID); got.ProposalState != domain.ProposalPendingApproval ||
		got.Content != beforeCandidate.Content || got.Version != beforeCandidate.Version {
		t.Errorf("candidate changed by refused resolve: %+v", got)
	}
	pending, err := h.agentPending(t, PendingRequest{ProjectID: confirmed.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	if len(pending.Cases) != 1 || pending.Cases[0].CaseID != res.PendingCaseID {
		t.Errorf("Pending = %+v, want the replacement case still open", pending.Cases)
	}
}
