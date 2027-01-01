package app

import (
	"context"
	"os"
	"path/filepath"
	"reflect"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// T95 (§5, S2): approving a new-content replacement makes the candidate
// approved, inserts a NEW version with provenance_level selected and the user
// confirmation, closes the confirmed memory as superseded with valid_until
// fixed and the supersedes relation from the candidate, and keeps both
// histories.
func TestT95ApproveNewContentReplacement(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed, res := h.proposeReplacement(t, folder, "t95", "Decidimos usar PostgreSQL como motor.")
	beforeConfirmed := h.get(t, confirmed.MemoryID)
	beforeCandidate := h.get(t, res.MemoryID)

	approved, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t95-approve",
		CaseID:           res.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba el reemplazo",
		ExpectedVersion:  1,
	})
	if err != nil {
		t.Fatalf("Resolve approved = %v", err)
	}
	if approved.Status != domain.CaseStatusClosed || approved.Resolution != domain.CaseResolutionApproved ||
		approved.MemoryID != res.MemoryID {
		t.Errorf("resolve result = %+v, want closed approved on the candidate %q", approved, res.MemoryID)
	}

	candidate := h.get(t, res.MemoryID)
	if candidate.ProposalState != domain.ProposalApproved {
		t.Errorf("candidate ProposalState = %q, want approved", candidate.ProposalState)
	}
	if candidate.Version != 2 || candidate.Content != beforeCandidate.Content {
		t.Errorf("candidate version/content = %d/%q, want v2 with the proposed content kept", candidate.Version, candidate.Content)
	}
	if candidate.ProvenanceLevel != domain.ProvenanceSelected || candidate.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("candidate provenance/authority = %q/%q, want selected/user_confirmed",
			candidate.ProvenanceLevel, candidate.Authority)
	}
	hist := h.history(t, res.MemoryID)
	if len(hist.Versions) != 2 {
		t.Fatalf("candidate history versions = %d, want 2 (v1 kept, v2 selected)", len(hist.Versions))
	}
	if hist.Versions[0].ProvenanceLevel != domain.ProvenanceDeclared || hist.Versions[0].Confirmed {
		t.Errorf("candidate v1 = %+v, want the proposal origin declared and unconfirmed", hist.Versions[0])
	}
	if hist.Versions[1].ProvenanceLevel != domain.ProvenanceSelected || !hist.Versions[1].Confirmed {
		t.Errorf("candidate v2 = %+v, want selected and confirmed", hist.Versions[1])
	}
	if candidate.ValidFrom.Before(approved.ResolvedAt) && !candidate.ValidFrom.Equal(approved.ResolvedAt) {
		t.Errorf("candidate ValidFrom = %v, want the approval instant %v (no explicit later valid_from)", candidate.ValidFrom, approved.ResolvedAt)
	}

	old := h.get(t, confirmed.MemoryID)
	if old.Status != domain.StatusSuperseded || old.ValidUntil == nil {
		t.Fatalf("confirmed = status %q valid_until %v, want superseded with valid_until", old.Status, old.ValidUntil)
	}
	if !old.ValidUntil.Equal(candidate.ValidFrom) {
		t.Errorf("old ValidUntil = %v, want the candidate start %v", old.ValidUntil, candidate.ValidFrom)
	}
	if old.Version != beforeConfirmed.Version {
		t.Errorf("confirmed version = %d, want %d kept untouched (the version was not rewritten)", old.Version, beforeConfirmed.Version)
	}
	if !hasRelationView(old.Relations, domain.RelationTypeSupersedes, res.MemoryID, confirmed.MemoryID) {
		t.Errorf("old Relations = %+v, want supersedes from the candidate", old.Relations)
	}
	if !hasRelationView(candidate.Relations, domain.RelationTypeSupersedes, res.MemoryID, confirmed.MemoryID) {
		t.Errorf("candidate Relations = %+v, want supersedes to the confirmed memory", candidate.Relations)
	}
	if len(old.OpenCases) != 0 {
		t.Errorf("confirmed OpenCases = %+v, want none after approval", old.OpenCases)
	}
	// The case closes approved in history, once.
	oldHist := h.history(t, confirmed.MemoryID)
	var closed int
	for _, c := range oldHist.Cases {
		if c.CaseID != res.PendingCaseID {
			continue
		}
		closed++
		if c.Status != domain.CaseStatusClosed || c.Resolution != domain.CaseResolutionApproved ||
			c.ResolvedBy != personActor() || c.ResolutionReason != "la persona aprueba el reemplazo" ||
			c.ResolvedAt == nil {
			t.Errorf("closed case = %+v, want approved by the person with reason and date", c)
		}
	}
	if closed != 1 {
		t.Errorf("case %q appears %d times in history, want exactly once", res.PendingCaseID, closed)
	}
	// Search: the old memory is out of the default search, the candidate in.
	found, err := h.search(t, SearchRequest{Query: "motor", ProjectID: confirmed.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	ids := searchEntryIDs(found)
	if containsSearchID(ids, confirmed.MemoryID) || !containsSearchID(ids, res.MemoryID) {
		t.Errorf("search ids = %v, want only the approved candidate %q", ids, res.MemoryID)
	}
	// The response reports the same facts as a direct supersede.
	if approved.ReplacementID != res.MemoryID || approved.RelationID.IsEmpty() ||
		approved.ValidUntil == nil || !approved.ValidUntil.Equal(*old.ValidUntil) {
		t.Errorf("resolve response = %+v, want replacement id, relation id and the closing instant", approved)
	}
}

// T95 guard: the approval instant is the start only when no later valid_from
// was proposed; an explicit later valid_from is kept as the start.
func TestE4ApproveNewContentKeepsLaterExplicitValidFrom(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "later-confirmed", "Decidimos usar SQLite como motor.", folder)
	future := time.Now().UTC().Add(48 * time.Hour)
	req := supersedeNewContent("later-propose", confirmed.MemoryID, 1, "Decidimos usar PostgreSQL como motor.")
	req.MemoryType = domain.MemoryTypeDecision
	req.ValidFrom = &future
	res, err := h.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("agent Supersede proposal = %v", err)
	}
	approved, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "later-approve",
		CaseID:           res.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba",
		ExpectedVersion:  1,
	})
	if err != nil {
		t.Fatalf("Resolve approved = %v", err)
	}
	candidate := h.get(t, res.MemoryID)
	if !candidate.ValidFrom.Equal(future) {
		t.Errorf("candidate ValidFrom = %v, want the explicit later start %v", candidate.ValidFrom, future)
	}
	if approved.ValidUntil == nil || !approved.ValidUntil.Equal(future) {
		t.Errorf("closing instant = %v, want the future start %v", approved.ValidUntil, future)
	}
	old := h.get(t, confirmed.MemoryID)
	if old.ValidUntil == nil || !old.ValidUntil.Equal(future) {
		t.Errorf("old ValidUntil = %v, want %v", old.ValidUntil, future)
	}
	// Before the future start the default search still returns the old memory.
	found, err := h.search(t, SearchRequest{Query: "motor", ProjectID: confirmed.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	ids := searchEntryIDs(found)
	if !containsSearchID(ids, confirmed.MemoryID) || containsSearchID(ids, res.MemoryID) {
		t.Errorf("search ids before start = %v, want the old memory during the scheduled window", ids)
	}
}

// T96 (§5): rejecting a new-content replacement leaves the confirmed memory
// intact, marks the candidate proposal_state='rejected' and
// decision_confirmation='declined', never in force, hidden by default, kept in
// history, and a new proposal is possible afterwards.
func TestT96RejectNewContentReplacement(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed, res := h.proposeReplacement(t, folder, "t96", "Decidimos usar PostgreSQL como motor.")
	beforeConfirmed := h.get(t, confirmed.MemoryID)
	rejected, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t96-reject",
		CaseID:           res.PendingCaseID,
		Resolution:       domain.CaseResolutionRejected,
		ResolutionReason: "la persona rechaza el reemplazo",
	})
	if err != nil {
		t.Fatalf("Resolve rejected = %v", err)
	}
	if rejected.Status != domain.CaseStatusClosed || rejected.Resolution != domain.CaseResolutionRejected ||
		rejected.MemoryID != res.MemoryID {
		t.Errorf("resolve result = %+v, want closed rejected on the candidate %q", rejected, res.MemoryID)
	}
	old := h.get(t, confirmed.MemoryID)
	if old.Version != beforeConfirmed.Version || old.Status != beforeConfirmed.Status ||
		!sameOptionalTime(old.ValidUntil, beforeConfirmed.ValidUntil) || len(old.Relations) != 0 {
		t.Errorf("confirmed memory changed by rejection:\n before %+v\n after  %+v", beforeConfirmed, old)
	}
	if len(old.OpenCases) != 0 {
		t.Errorf("confirmed OpenCases = %+v, want none after rejection", old.OpenCases)
	}
	candidate := h.get(t, res.MemoryID)
	if candidate.ProposalState != domain.ProposalRejected ||
		candidate.DecisionConfirmation != domain.DecisionDeclined {
		t.Errorf("candidate = state %q confirmation %q, want rejected/declined",
			candidate.ProposalState, candidate.DecisionConfirmation)
	}
	// Never in force: not returned by the default search, not a duplicate.
	found, err := h.search(t, SearchRequest{Query: "postgresql", ProjectID: confirmed.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	if containsSearchID(searchEntryIDs(found), res.MemoryID) {
		t.Errorf("search ids = %v, the rejected candidate must be hidden by default", searchEntryIDs(found))
	}
	withProposals, err := h.search(t, SearchRequest{
		Query: "postgresql", ProjectID: confirmed.ProjectID, IncludeProposals: true,
	})
	if err != nil {
		t.Fatalf("Search(include_proposals) = %v", err)
	}
	entry, ok := searchEntryByID(withProposals, res.MemoryID)
	if !ok || entry.ProposalState != domain.ProposalRejected || entry.ProposalForMemoryID != confirmed.MemoryID {
		t.Errorf("include_proposals entry = %+v ok %v, want the rejected proposal labelled", entry, ok)
	}
	// The candidate is kept in history, not deleted.
	if hist := h.history(t, res.MemoryID); len(hist.Versions) != 1 {
		t.Errorf("candidate history versions = %d, want 1 kept", len(hist.Versions))
	}
	// A new proposal is possible after the rejection.
	req := supersedeNewContent("t96-repropose", confirmed.MemoryID, 1, "Decidimos usar MariaDB como motor.")
	req.MemoryType = domain.MemoryTypeDecision
	again, err := h.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("second proposal after rejection = %v", err)
	}
	if again.PendingCaseID.IsEmpty() || again.PendingCaseID == res.PendingCaseID {
		t.Errorf("second proposal = %+v, want a fresh case", again)
	}
}

// T06 (§5): a proposal on version 1 while the memory moves to version 2 gives
// version_conflict on approval, the case stays open and nothing changes.
func TestT06ApproveReplacementOnChangedVersionConflicts(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed, res := h.proposeReplacement(t, folder, "t06", "Decidimos usar PostgreSQL como motor.")
	// The person edits the confirmed decision, moving it to version 2.
	if _, err := h.trustedUpdate(t, UpdateRequest{
		IdempotencyKey:  "t06-move",
		MemoryID:        confirmed.MemoryID,
		ExpectedVersion: 1,
		Relevance:       ptr("otra relevancia"),
	}); err != nil {
		t.Fatalf("trusted Update = %v", err)
	}
	before := fullStoreCounts(t, h.dbPath)
	_, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t06-approve",
		CaseID:           res.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba",
		ExpectedVersion:  1,
	})
	requireCode(t, err, domain.CodeVersionConflict, "expected_version")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("refused approval wrote to the store: %v -> %v", before, after)
	}
	got := h.get(t, confirmed.MemoryID)
	var open bool
	for _, c := range got.OpenCases {
		if c.CaseID == res.PendingCaseID && c.Status == domain.CaseStatusOpen {
			open = true
		}
	}
	if !open {
		t.Errorf("OpenCases = %+v, want the replacement case still open", got.OpenCases)
	}
	if got.Status != domain.StatusActive || got.Version != 2 {
		t.Errorf("confirmed = status %q version %d, want active v2 untouched", got.Status, got.Version)
	}
}

// T97 (§5): while a replacement proposal is pending, the confirmed decision
// changes version before approval; resolve with approved gives version_conflict
// with the case open and nothing written.
func TestT97ApproveReplacementAfterConfirmedVersionChangeConflicts(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed, res := h.proposeReplacement(t, folder, "t97", "Decidimos usar PostgreSQL como motor.")
	if _, err := h.trustedUpdate(t, UpdateRequest{
		IdempotencyKey:  "t97-move",
		MemoryID:        confirmed.MemoryID,
		ExpectedVersion: 1,
		Relevance:       ptr("relevancia nueva"),
	}); err != nil {
		t.Fatalf("trusted Update = %v", err)
	}
	beforeCounts := fullStoreCounts(t, h.dbPath)
	beforeCandidate := h.get(t, res.MemoryID)
	_, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t97-approve",
		CaseID:           res.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba",
		ExpectedVersion:  2,
	})
	requireCode(t, err, domain.CodeVersionConflict, "expected_version")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, beforeCounts) {
		t.Errorf("refused approval wrote to the store: %v -> %v", beforeCounts, after)
	}
	if got := h.get(t, res.MemoryID); !reflect.DeepEqual(got, beforeCandidate) {
		t.Errorf("candidate changed by refused approval: %+v -> %+v", beforeCandidate, got)
	}
}

// T138 (§5): approving a replacement proposal whose target was already
// replaced gives version_conflict with the case open.
func TestT138ApproveReplacementOnAlreadyReplacedTargetConflicts(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed, res := h.proposeReplacement(t, folder, "t138", "Decidimos usar PostgreSQL como motor.")
	// A person replaces the confirmed decision directly.
	if _, err := h.trustedSupersede(t, supersedeNewContent("t138-direct", confirmed.MemoryID, 1,
		"Decidimos usar MariaDB como motor.")); err != nil {
		t.Fatalf("direct Supersede = %v", err)
	}
	before := fullStoreCounts(t, h.dbPath)
	_, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t138-approve",
		CaseID:           res.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba",
		ExpectedVersion:  1,
	})
	requireCode(t, err, domain.CodeVersionConflict, "memory_id")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("refused approval wrote to the store: %v -> %v", before, after)
	}
	got := h.get(t, confirmed.MemoryID)
	var open bool
	for _, c := range got.OpenCases {
		if c.CaseID == res.PendingCaseID {
			open = true
		}
	}
	if !open {
		t.Errorf("OpenCases = %+v, want the case still open so it can be rejected or redone", got.OpenCases)
	}
}

// T162 (§5): the version of the proposed memory changes before approval, for
// both a new content candidate (impossible to edit, so seeded) and an existing
// replacement_id. resolve with approved gives version_conflict, the case stays
// open and nothing changes.
func TestT162ApproveReplacementWhenProposedVersionChangedConflicts(t *testing.T) {
	// Existing replacement_id that gains a version after the proposal.
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "t162-confirmed", "Decidimos usar SQLite como motor.", folder)
	replacement := h.saveSearch(t, "t162-replacement", "Decidimos usar PostgreSQL como motor.", folder)
	res, err := h.agentSupersede(t, SupersedeRequest{
		IdempotencyKey:  "t162-propose",
		MemoryID:        confirmed.MemoryID,
		ExpectedVersion: 1,
		ReplacementID:   replacement.MemoryID,
	})
	if err != nil {
		t.Fatalf("agent Supersede = %v", err)
	}
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t162-edit",
		MemoryID:        replacement.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("Decidimos usar MySQL como motor."),
	}); err != nil {
		t.Fatalf("Update(replacement) = %v", err)
	}
	before := fullStoreCounts(t, h.dbPath)
	_, err = h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t162-approve",
		CaseID:           res.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba",
		ExpectedVersion:  1,
	})
	requireCode(t, err, domain.CodeVersionConflict, "replacement_id")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("refused approval wrote to the store: %v -> %v", before, after)
	}
	if got := h.get(t, confirmed.MemoryID); got.Status != domain.StatusActive || len(got.Relations) != 0 {
		t.Errorf("confirmed memory changed by refused approval: %+v", got)
	}

	// New content candidate: its proposed version is recorded in the case; a
	// later version makes approval conflict.
	h2 := newT5(t)
	folder2 := h2.folder(t, "notes")
	confirmed2, res2 := h2.proposeReplacement(t, folder2, "t162-new", "Decidimos usar PostgreSQL como motor.")
	// Simulate an out-of-band second version on the candidate (update refuses
	// it while pending), so the recorded version 1 is no longer current.
	if err := h2.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		record, err := tx.CurrentMemory(ctx, res2.MemoryID)
		if err != nil {
			return err
		}
		current, err := tx.Version(ctx, res2.MemoryID, record.CurrentVersion)
		if err != nil {
			return err
		}
		extra, err := domain.NewVersion(domain.VersionInput{
			ID:              h2.deps.IDs.NewID(),
			Version:         1,
			Actor:           agentActor(),
			CreatedAt:       time.Now().UTC(),
			MemoryID:        res2.MemoryID,
			VersionNumber:   record.CurrentVersion + 1,
			Content:         current.Content(),
			Source:          current.Source(),
			MemoryType:      current.MemoryType(),
			ProvenanceLevel: domain.ProvenanceDeclared,
			EpistemicStatus: current.EpistemicStatus(),
			ValidFrom:       current.ValidFrom(),
		})
		if err != nil {
			return err
		}
		if err := tx.InsertVersion(ctx, extra); err != nil {
			return err
		}
		record.CurrentVersion = extra.VersionNumber()
		record.Version++
		return tx.UpdateMemory(ctx, record)
	}); err != nil {
		t.Fatalf("bump candidate version: %v", err)
	}
	_, err = h2.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t162-new-approve",
		CaseID:           res2.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba",
		ExpectedVersion:  1,
	})
	requireCode(t, err, domain.CodeVersionConflict, "replacement_id")
	if got := h2.get(t, confirmed2.MemoryID); got.Status != domain.StatusActive {
		t.Errorf("confirmed2 = status %q, want active untouched", got.Status)
	}
}

// T157 (§10): approving a new-content replacement whose old memory has its own
// earlier end V and a future start F keeps V, never extending it; no memory is
// in force between V and F; the approval inserts a selected version.
func TestT157ApproveNewContentKeepsOldEarlierEnd(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	now := time.Now().UTC()
	until := now.Add(24 * time.Hour)
	future := now.Add(72 * time.Hour)
	decReq := completeSave("t157-confirmed", "Decidimos usar SQLite como motor.", folder)
	decReq.MemoryType = domain.MemoryTypeDecision
	decReq.ValidFrom = ptr(now.Add(-2 * time.Hour))
	decReq.ValidUntil = &until
	saved, err := h.agentSave(t, decReq)
	if err != nil {
		t.Fatalf("Save decision = %v", err)
	}
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey: "t157-confirm", CaseID: saved.PendingCaseID,
		Resolution: domain.CaseResolutionApproved, ResolutionReason: "la persona lo aprueba", ExpectedVersion: 1,
	}); err != nil {
		t.Fatalf("confirm decision = %v", err)
	}
	req := supersedeNewContent("t157-propose", saved.MemoryID, 1, "Decidimos usar PostgreSQL como motor.")
	req.MemoryType = domain.MemoryTypeDecision
	req.ValidFrom = &future
	proposal, err := h.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("agent Supersede proposal = %v", err)
	}
	approved, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t157-approve",
		CaseID:           proposal.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba",
		ExpectedVersion:  1,
	})
	if err != nil {
		t.Fatalf("Resolve approved = %v", err)
	}
	old := h.get(t, saved.MemoryID)
	if old.Status != domain.StatusSuperseded || old.ValidUntil == nil || !old.ValidUntil.Equal(until) {
		t.Errorf("old = status %q valid_until %v, want superseded with its own end V=%v kept, never extended to %v",
			old.Status, old.ValidUntil, until, future)
	}
	if approved.ValidUntil == nil || !approved.ValidUntil.Equal(until) {
		t.Errorf("response closing instant = %v, want V=%v", approved.ValidUntil, until)
	}
	candidate := h.get(t, proposal.MemoryID)
	if !candidate.ValidFrom.Equal(future) {
		t.Errorf("candidate ValidFrom = %v, want the explicit future start %v", candidate.ValidFrom, future)
	}
	// New content always goes through a new version with the explicit future
	// start kept (T157).
	if candidate.Version != 2 || candidate.ProvenanceLevel != domain.ProvenanceSelected ||
		candidate.Authority != domain.AuthorityUserConfirmed || candidate.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("candidate = v%d %q %q/%q, want v2 confirmed selected/user_confirmed",
			candidate.Version, candidate.DecisionConfirmation, candidate.ProvenanceLevel, candidate.Authority)
	}
	// Between V and F no memory is in force: neither the old one nor the new.
	betweenDeps := h.deps
	betweenDeps.Clock = &fixedSearchClock{now: until.Add(time.Hour)}
	betweenEntry := NewAgentEntry(betweenDeps)
	between, err := betweenEntry.Search(context.Background(), SearchRequest{
		Actor: agentActor(), Query: "motor", ProjectID: saved.ProjectID,
	})
	if err != nil {
		t.Fatalf("Search(between V and F) = %v", err)
	}
	if len(between.Entries) != 0 {
		t.Errorf("ids between V and F = %v, want none", searchEntryIDs(between))
	}
}

// T163 (§5): approving a replacement with an existing replacement_id that is
// an unconfirmed decision absorbs its unconfirmed_decision case as cause_gone
// and inserts a new selected version with its confirmation in the same
// transaction; when it was already confirmed, no new version is inserted.
func TestT163ApproveExistingReplacementConfirmsOnlyWhenUnconfirmed(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "t163-confirmed", "Decidimos usar SQLite como motor.", folder)
	unconfirmed := h.pendingReplacementDecision(t, "t163-unconfirmed", "Decidimos usar PostgreSQL como motor.", folder)
	proposal, err := h.agentSupersede(t, SupersedeRequest{
		IdempotencyKey:  "t163-propose",
		MemoryID:        confirmed.MemoryID,
		ExpectedVersion: 1,
		ReplacementID:   unconfirmed.MemoryID,
	})
	if err != nil {
		t.Fatalf("agent Supersede = %v", err)
	}
	approved, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t163-approve",
		CaseID:           proposal.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba el reemplazo",
		ExpectedVersion:  1,
	})
	if err != nil {
		t.Fatalf("Resolve approved = %v", err)
	}
	if approved.ReplacementID != unconfirmed.MemoryID || approved.RelationID.IsEmpty() {
		t.Errorf("response = %+v, want replacement id and relation id", approved)
	}
	// The unconfirmed decision is confirmed on its exact recorded version: no
	// new version is inserted (E4T4 fix 2, §5).
	gotReplacement := h.get(t, unconfirmed.MemoryID)
	if gotReplacement.Version != 1 || gotReplacement.DecisionConfirmation != domain.DecisionConfirmed ||
		gotReplacement.ProvenanceLevel != domain.ProvenanceSelected || gotReplacement.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("replacement = v%d %q %q/%q, want v1 confirmed selected/user_confirmed",
			gotReplacement.Version, gotReplacement.DecisionConfirmation, gotReplacement.ProvenanceLevel, gotReplacement.Authority)
	}
	// Its unconfirmed_decision case is absorbed with cause_gone.
	var absorbed CaseEntry
	var found bool
	for _, c := range h.history(t, unconfirmed.MemoryID).Cases {
		if c.CaseID == unconfirmed.PendingCaseID {
			absorbed, found = c, true
		}
	}
	if !found || absorbed.Status != domain.CaseStatusClosed || absorbed.Resolution != domain.CaseResolutionCauseGone {
		t.Errorf("unconfirmed_decision case = %+v found %v, want closed cause_gone", absorbed, found)
	}
	// The confirmed memory is superseded with the relation from the replacement.
	old := h.get(t, confirmed.MemoryID)
	if old.Status != domain.StatusSuperseded || old.ValidUntil == nil {
		t.Errorf("confirmed = status %q valid_until %v, want superseded", old.Status, old.ValidUntil)
	}
	if !hasRelationView(old.Relations, domain.RelationTypeSupersedes, unconfirmed.MemoryID, confirmed.MemoryID) {
		t.Errorf("old Relations = %+v, want supersedes from the replacement", old.Relations)
	}

	// Already confirmed replacement: no new version is inserted.
	h2 := newT5(t)
	folder2 := h2.folder(t, "notes")
	confirmed2 := h2.confirmedDecision(t, "t163-confirmed2", "Decidimos usar SQLite como motor.", folder2)
	already := h2.confirmedDecision(t, "t163-already", "Decidimos usar PostgreSQL como motor.", folder2)
	proposal2, err := h2.agentSupersede(t, SupersedeRequest{
		IdempotencyKey:  "t163-propose2",
		MemoryID:        confirmed2.MemoryID,
		ExpectedVersion: 1,
		ReplacementID:   already.MemoryID,
	})
	if err != nil {
		t.Fatalf("agent Supersede 2 = %v", err)
	}
	if _, err := h2.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t163-approve2",
		CaseID:           proposal2.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba el reemplazo",
		ExpectedVersion:  1,
	}); err != nil {
		t.Fatalf("Resolve approved 2 = %v", err)
	}
	gotAlready := h2.get(t, already.MemoryID)
	if gotAlready.Version != 1 || gotAlready.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("already confirmed replacement = v%d %q, want v1 confirmed (no new version)",
			gotAlready.Version, gotAlready.DecisionConfirmation)
	}
	old2 := h2.get(t, confirmed2.MemoryID)
	if old2.Status != domain.StatusSuperseded {
		t.Errorf("confirmed2 = status %q, want superseded", old2.Status)
	}
}

// T65 (§5): approval and rejection of a replacement proposal; T145: the
// candidate is not in force until approved, and becomes in force at approval.
func TestT65AndT145ApproveAndRejectReplacementProposal(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed, res := h.proposeReplacement(t, folder, "t65", "Decidimos usar PostgreSQL como motor.")
	// Before approval the candidate is not returned by the default search.
	before, err := h.search(t, SearchRequest{Query: "postgresql", ProjectID: confirmed.ProjectID})
	if err != nil {
		t.Fatalf("Search(before) = %v", err)
	}
	if containsSearchID(searchEntryIDs(before), res.MemoryID) {
		t.Errorf("search ids before approval = %v, the pending candidate must not be in force", searchEntryIDs(before))
	}
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t65-approve",
		CaseID:           res.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba",
		ExpectedVersion:  1,
	}); err != nil {
		t.Fatalf("Resolve approved = %v", err)
	}
	candidate := h.get(t, res.MemoryID)
	if candidate.ProposalState != domain.ProposalApproved || candidate.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("candidate = %q/%q, want approved/confirmed", candidate.ProposalState, candidate.DecisionConfirmation)
	}
	old := h.get(t, confirmed.MemoryID)
	if old.Status != domain.StatusSuperseded || old.ValidUntil == nil {
		t.Errorf("confirmed = status %q valid_until %v, want superseded", old.Status, old.ValidUntil)
	}
	after, err := h.search(t, SearchRequest{Query: "postgresql", ProjectID: confirmed.ProjectID})
	if err != nil {
		t.Fatalf("Search(after) = %v", err)
	}
	if !containsSearchID(searchEntryIDs(after), res.MemoryID) {
		t.Errorf("search ids after approval = %v, want the approved candidate in force", searchEntryIDs(after))
	}
}

// T94, T111, T146 at approval: the unconfirmed_decision case of the existing
// replacement is absorbed with cause_gone and ONLY that one; a contradiction
// or other open case stays open and keeps following the memory.
func TestT94T111T146ApprovalAbsorbsOnlyUnconfirmedDecisionCase(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "t111-confirmed", "Decidimos usar SQLite como motor.", folder)
	replacement := h.pendingReplacementDecision(t, "t111-replacement", "Decidimos usar PostgreSQL como motor.", folder)
	// Open a contradiction case on the replacement before the proposal.
	other := h.saveSearch(t, "t111-other", "Decidimos usar MySQL como motor.", folder)
	linked, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t111-link",
		FromMemoryID:   other.MemoryID,
		ToMemoryID:     replacement.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "el reemplazo contradice otra nota",
	})
	if err != nil {
		t.Fatalf("Link contradicts = %v", err)
	}
	proposal, err := h.agentSupersede(t, SupersedeRequest{
		IdempotencyKey:  "t111-propose",
		MemoryID:        confirmed.MemoryID,
		ExpectedVersion: 1,
		ReplacementID:   replacement.MemoryID,
	})
	if err != nil {
		t.Fatalf("agent Supersede = %v", err)
	}
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t111-approve",
		CaseID:           proposal.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba",
		ExpectedVersion:  1,
	}); err != nil {
		t.Fatalf("Resolve approved = %v", err)
	}
	var absorbed, contradiction CaseEntry
	for _, c := range h.history(t, replacement.MemoryID).Cases {
		switch c.CaseID {
		case replacement.PendingCaseID:
			absorbed = c
		case linked.CaseID:
			contradiction = c
		}
	}
	if absorbed.Status != domain.CaseStatusClosed || absorbed.Resolution != domain.CaseResolutionCauseGone {
		t.Errorf("unconfirmed_decision case = %+v, want closed cause_gone", absorbed)
	}
	if contradiction.Status != domain.CaseStatusOpen {
		t.Errorf("contradiction case = %+v, want still open (never absorbed)", contradiction)
	}
	// The contradiction stays visible on the confirmed memory's history and
	// on the replacement's open cases.
	gotReplacement := h.get(t, replacement.MemoryID)
	if len(gotReplacement.Contradictions) != 1 || gotReplacement.Contradictions[0].CaseID != linked.CaseID {
		t.Errorf("replacement contradictions = %+v, want the open contradiction %q", gotReplacement.Contradictions, linked.CaseID)
	}
	if len(gotReplacement.OpenCases) != 1 || gotReplacement.OpenCases[0].CaseID != linked.CaseID {
		t.Errorf("replacement open cases = %+v, want only the contradiction %q", gotReplacement.OpenCases, linked.CaseID)
	}
}

// E4T4: only a person resolves a replacement proposal; an agent gets forbidden
// and nothing is written, and an idempotent replay returns the same result.
func TestE4ResolveReplacementOnlyPersonAndIdempotentReplay(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed, res := h.proposeReplacement(t, folder, "t4person", "Decidimos usar PostgreSQL como motor.")
	before := fullStoreCounts(t, h.dbPath)
	_, err := h.agentResolve(t, ResolveRequest{
		IdempotencyKey:   "t4person-agent",
		CaseID:           res.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "el agente intenta aprobar",
		ExpectedVersion:  1,
	})
	requireCode(t, err, domain.CodeForbidden, "case_id")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("refused agent resolve wrote to the store: %v -> %v", before, after)
	}
	req := ResolveRequest{
		IdempotencyKey:   "t4person-approve",
		CaseID:           res.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba",
		ExpectedVersion:  1,
	}
	first, err := h.trustedResolve(t, req)
	if err != nil {
		t.Fatalf("Resolve approved = %v", err)
	}
	countsAfter := fullStoreCounts(t, h.dbPath)
	replay, err := h.trustedResolve(t, req)
	if err != nil {
		t.Fatalf("Resolve replay = %v", err)
	}
	if !reflect.DeepEqual(first, replay) {
		t.Errorf("replay = %+v, want the original result %+v", replay, first)
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, countsAfter) {
		t.Errorf("replay wrote to the store: %v -> %v", countsAfter, after)
	}
	_ = confirmed
}

// E4T4: two concurrent approvals of the same replacement proposal: exactly one
// wins, the other gets version_conflict or invalid_input on the closed case,
// and the store ends consistent. Run with -race.
func TestE4ConcurrentApprovalsOfReplacementOneWins(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	_, res := h.proposeReplacement(t, folder, "t4race", "Decidimos usar PostgreSQL como motor.")
	results := make(chan error, 2)
	start := make(chan struct{})
	for i, key := range []string{"t4race-a", "t4race-b"} {
		go func(i int, key string) {
			<-start
			_, err := h.trusted.Resolve(context.Background(), ResolveRequest{
				Actor:            personActor(),
				IdempotencyKey:   key,
				CaseID:           res.PendingCaseID,
				Resolution:       domain.CaseResolutionApproved,
				ResolutionReason: "la persona aprueba",
				ExpectedVersion:  1,
			})
			results <- err
		}(i, key)
	}
	close(start)
	var wins, losses int
	for i := 0; i < 2; i++ {
		err := <-results
		switch {
		case err == nil:
			wins++
		case domain.IsCode(err, domain.CodeVersionConflict) || domain.IsCode(err, domain.CodeInvalidInput):
			losses++
		default:
			t.Errorf("concurrent approval error = %v, want nil, version_conflict or invalid_input", err)
		}
	}
	if wins != 1 || losses != 1 {
		t.Errorf("wins = %d losses = %d, want exactly one winner and one refusal", wins, losses)
	}
	// The replacement was applied once: one version added, one relation.
	db := openRawDB(t, h.dbPath)
	var supersedes int
	if err := db.QueryRow(`SELECT count(*) FROM relations WHERE relation_type = 'supersedes'`).Scan(&supersedes); err != nil {
		t.Fatalf("count relations: %v", err)
	}
	if supersedes != 1 {
		t.Errorf("supersedes relations = %d, want exactly 1", supersedes)
	}
}

// Review notices: the refusals of a replacement proposal and the strict parse
// of the replacement marker.
func TestE4ReplacementProposalRefusalsAndStrictParse(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "ref-confirmed", "Decidimos usar SQLite como motor.", folder)
	other := h.folder(t, "other")
	foreign := h.saveSearch(t, "ref-foreign", "Decidimos usar PostgreSQL como motor.", other)
	if confirmed.ProjectID == foreign.ProjectID {
		t.Fatal("two folders must resolve to two project ids")
	}
	// Foreign project replacement: not_found, exactly like a missing id.
	_, err := h.agentSupersede(t, SupersedeRequest{
		IdempotencyKey: "ref-foreign-propose", MemoryID: confirmed.MemoryID, ExpectedVersion: 1,
		ReplacementID: foreign.MemoryID,
	})
	requireCode(t, err, domain.CodeNotFound, "replacement_id")
	_, err = h.agentSupersede(t, SupersedeRequest{
		IdempotencyKey: "ref-missing-propose", MemoryID: confirmed.MemoryID, ExpectedVersion: 1,
		ReplacementID: "no-such-memory",
	})
	requireCode(t, err, domain.CodeNotFound, "replacement_id")
	// Project against global: invalid_input.
	global := h.saveSearch(t, "ref-global", "Decidimos usar MariaDB como motor.", folder)
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		record, err := tx.CurrentMemory(ctx, global.MemoryID)
		if err != nil {
			return err
		}
		record.Scope = domain.ScopeGlobal
		record.ProjectID = ""
		record.Version++
		return tx.UpdateMemory(ctx, record)
	}); err != nil {
		t.Fatalf("make global: %v", err)
	}
	_, err = h.agentSupersede(t, SupersedeRequest{
		IdempotencyKey: "ref-global-propose", MemoryID: confirmed.MemoryID, ExpectedVersion: 1,
		ReplacementID: global.MemoryID,
	})
	requireCode(t, err, domain.CodeInvalidInput, "replacement_id")
	// A replacement that is no longer in force: version_conflict.
	now := time.Now().UTC()
	endedReq := completeSave("ref-ended", "Decidimos usar MySQL como motor.", folder)
	endedReq.ValidFrom = ptr(now.Add(-2 * time.Hour))
	endedReq.ValidUntil = ptr(now.Add(-time.Hour))
	ended, err := h.agentSave(t, endedReq)
	if err != nil {
		t.Fatalf("Save ended = %v", err)
	}
	before := fullStoreCounts(t, h.dbPath)
	_, err = h.agentSupersede(t, SupersedeRequest{
		IdempotencyKey: "ref-ended-propose", MemoryID: confirmed.MemoryID, ExpectedVersion: 1,
		ReplacementID: ended.MemoryID,
	})
	requireCode(t, err, domain.CodeVersionConflict, "replacement_id")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("refused proposals wrote to the store: %v -> %v", before, after)
	}
	if got := h.get(t, confirmed.MemoryID); got.Status != domain.StatusActive || got.Version != 1 {
		t.Errorf("confirmed changed by refused proposals: %+v", got)
	}

	// Strict parse edge cases: the replacement target must parse exactly.
	cases := []struct {
		name    string
		fields  []string
		change  string
		wantID  domain.ID
		wantVer int
	}{
		{"valid", []string{"replacement"}, encodeReplacementProposal("cand-1", 1), "cand-1", 1},
		{"leading zero", []string{"replacement"}, "replacement_memory_id=cand-1\nreplacement_version=01", "", 0},
		{"spaces in id", []string{"replacement"}, "replacement_memory_id=cand 1\nreplacement_version=1", "", 0},
		{"trailing space in version", []string{"replacement"}, "replacement_memory_id=cand-1\nreplacement_version=1 ", "", 0},
		{"three lines", []string{"replacement"}, "replacement_memory_id=cand-1\nreplacement_version=1\nextra=1", "", 0},
		{"several tokens", []string{"replacement"}, "replacement_memory_id=cand-1 extra\nreplacement_version=1", "", 0},
		{"two fields", []string{"replacement", "content"}, encodeReplacementProposal("cand-1", 1), "", 0},
		{"wrong field name", []string{"other"}, encodeReplacementProposal("cand-1", 1), "", 0},
		{"empty id", []string{"replacement"}, "replacement_memory_id=\nreplacement_version=1", "", 0},
		{"zero version", []string{"replacement"}, "replacement_memory_id=cand-1\nreplacement_version=0", "", 0},
		{"reversed lines", []string{"replacement"}, "replacement_version=1\nreplacement_memory_id=cand-1", "", 0},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			record := port.CaseRecord{
				ID: "case-1", Version: 1, Kind: domain.CaseKindApproval,
				CauseCode:      domain.CaseCauseConfirmedDecisionChange,
				ProposedFields: tc.fields, ProposedChange: tc.change,
			}
			id, version := replacementProposalTarget(record)
			if id != tc.wantID || version != tc.wantVer {
				t.Errorf("replacementProposalTarget = (%q, %d), want (%q, %d)", id, version, tc.wantID, tc.wantVer)
			}
			if isReplacementProposalCase(record) != !tc.wantID.IsEmpty() {
				t.Errorf("isReplacementProposalCase = %v, want %v", isReplacementProposalCase(record), !tc.wantID.IsEmpty())
			}
		})
	}
}

// Review notice: updating a replacement memory with the same valid_from is
// accepted (only a change is refused), and a replacement label appears only
// when the stored status is superseded.
func TestE4UpdateReplacementWithSameValidFromIsAccepted(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	old, err := h.agentSave(t, completeSave("same-from-old", "El motor de base de datos es SQLite.", folder))
	if err != nil {
		t.Fatalf("Save old = %v", err)
	}
	res, err := h.agentSupersede(t, supersedeNewContent("same-from-sup", old.MemoryID, 1,
		"El motor de base de datos es PostgreSQL."))
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	replacement := h.get(t, res.MemoryID)
	same := replacement.ValidFrom
	updated, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "same-from-update",
		MemoryID:        res.MemoryID,
		ExpectedVersion: replacement.Version,
		ValidFrom:       &same,
		RetrievalCue:    ptr("nueva pista"),
	})
	if err != nil {
		t.Fatalf("Update with the same valid_from = %v, want accepted", err)
	}
	if updated.Version != replacement.Version+1 {
		t.Errorf("update version = %d, want %d", updated.Version, replacement.Version+1)
	}
	got := h.get(t, res.MemoryID)
	if !got.ValidFrom.Equal(same) {
		t.Errorf("ValidFrom = %v, want %v kept", got.ValidFrom, same)
	}
}

// Review notice: a replacement label appears only on a memory whose stored
// status is superseded; an active memory with an outgoing supersedes relation
// carries no label.
func TestE4ReplacementLabelOnlyOnSupersededMemory(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	old, err := h.agentSave(t, completeSave("label-old", "El motor de base de datos es SQLite.", folder))
	if err != nil {
		t.Fatalf("Save old = %v", err)
	}
	res, err := h.agentSupersede(t, supersedeNewContent("label-sup", old.MemoryID, 1,
		"El motor de base de datos es PostgreSQL."))
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	found, err := h.search(t, SearchRequest{Query: "motor", ProjectID: old.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	entry, ok := searchEntryByID(found, res.MemoryID)
	if !ok {
		t.Fatalf("ids = %v, want the active replacement %q", searchEntryIDs(found), res.MemoryID)
	}
	if entry.ReplacementLabel != domain.ReplacementNone {
		t.Errorf("active replacement ReplacementLabel = %q, want none", entry.ReplacementLabel)
	}
	// The old superseded memory listed under as_of inside its validity carries
	// the superseded label.
	oldGot := h.get(t, old.MemoryID)
	if oldGot.ValidUntil == nil {
		t.Fatal("old ValidUntil = nil, want the closing instant")
	}
	at := oldGot.ValidUntil.Add(-time.Nanosecond)
	asOf, err := h.search(t, SearchRequest{Query: "motor", ProjectID: old.ProjectID, AsOf: &at})
	if err != nil {
		t.Fatalf("Search(as_of) = %v", err)
	}
	oldEntry, ok := searchEntryByID(asOf, old.MemoryID)
	if !ok || oldEntry.ReplacementLabel != domain.ReplacementSuperseded {
		t.Errorf("old entry = %+v ok %v, want superseded label", oldEntry, ok)
	}
}

// E4T4 fix item 1: on approval the closing instant is max(replacement start,
// approval instant) for both kinds, so the confirmed memory is never closed
// retroactively. A later unconfirmed existing replacement B (its valid_from
// before the approval) closes A at the approval instant.
func TestE4ApprovalNeverClosesConfirmedMemoryRetroactively(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "retro-confirmed", "Decidimos usar SQLite como motor.", folder)
	// B was saved earlier than the approval instant.
	earlier := time.Now().UTC().Add(-48 * time.Hour)
	replReq := completeSave("retro-repl", "Decidimos usar PostgreSQL como motor.", folder)
	replReq.MemoryType = domain.MemoryTypeDecision
	replReq.ValidFrom = &earlier
	b, err := h.agentSave(t, replReq)
	if err != nil {
		t.Fatalf("Save replacement = %v", err)
	}
	proposal, err := h.agentSupersede(t, SupersedeRequest{
		IdempotencyKey:  "retro-propose",
		MemoryID:        confirmed.MemoryID,
		ExpectedVersion: 1,
		ReplacementID:   b.MemoryID,
	})
	if err != nil {
		t.Fatalf("agent Supersede = %v", err)
	}
	approved, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "retro-approve",
		CaseID:           proposal.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba",
		ExpectedVersion:  1,
	})
	if err != nil {
		t.Fatalf("Resolve approved = %v", err)
	}
	old := h.get(t, confirmed.MemoryID)
	if old.ValidUntil == nil {
		t.Fatal("old ValidUntil = nil, want the closing instant")
	}
	if old.ValidUntil.Before(approved.ResolvedAt) {
		t.Errorf("old ValidUntil = %v, before the approval instant %v: the confirmed memory was closed retroactively",
			old.ValidUntil, approved.ResolvedAt)
	}
	if !old.ValidUntil.Equal(approved.ResolvedAt) {
		t.Errorf("old ValidUntil = %v, want the approval instant %v", old.ValidUntil, approved.ResolvedAt)
	}
	if approved.ValidUntil == nil || !approved.ValidUntil.Equal(*old.ValidUntil) {
		t.Errorf("response closing instant = %v, want %v", approved.ValidUntil, old.ValidUntil)
	}

	// A new-content candidate with an explicit valid_from that was future when
	// proposed but past when approved also closes at the approval instant.
	h2 := newT5(t)
	folder2 := h2.folder(t, "notes")
	confirmed2 := h2.confirmedDecision(t, "retro2-confirmed", "Decidimos usar SQLite como motor.", folder2)
	future := time.Now().UTC().Add(24 * time.Hour)
	req := supersedeNewContent("retro2-propose", confirmed2.MemoryID, 1, "Decidimos usar PostgreSQL como motor.")
	req.MemoryType = domain.MemoryTypeDecision
	req.ValidFrom = &future
	proposal2, err := h2.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("agent Supersede proposal 2 = %v", err)
	}
	laterDeps := h2.deps
	approvalInstant := future.Add(72 * time.Hour)
	laterDeps.Clock = &fixedSearchClock{now: approvalInstant}
	laterEntry := NewTrustedClientEntry(laterDeps)
	approved2, err := laterEntry.Resolve(context.Background(), ResolveRequest{
		Actor:            personActor(),
		IdempotencyKey:   "retro2-approve",
		CaseID:           proposal2.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba tarde",
		ExpectedVersion:  1,
	})
	if err != nil {
		t.Fatalf("Resolve approved 2 = %v", err)
	}
	old2 := h2.get(t, confirmed2.MemoryID)
	if old2.ValidUntil == nil || !old2.ValidUntil.Equal(approvalInstant) {
		t.Errorf("old2 ValidUntil = %v, want the approval instant %v (never the past start %v)",
			old2.ValidUntil, approvalInstant, future)
	}
	if approved2.ValidUntil == nil || !approved2.ValidUntil.Equal(approvalInstant) {
		t.Errorf("response closing instant 2 = %v, want %v", approved2.ValidUntil, approvalInstant)
	}
}

// E4T4 fix item 2: approving an existing unconfirmed-decision replacement
// confirms THAT version through the same path as resolve approved of an
// unconfirmed_decision case: no new version, the exact recorded version
// confirmed, its unconfirmed_decision case closed once with cause_gone.
func TestE4ApproveExistingUnconfirmedReplacementConfirmsRecordedVersionNoNewVersion(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "fix2-confirmed", "Decidimos usar SQLite como motor.", folder)
	unconfirmed := h.pendingReplacementDecision(t, "fix2-unconfirmed", "Decidimos usar PostgreSQL como motor.", folder)
	beforeReplacement := h.get(t, unconfirmed.MemoryID)
	evidenceCountBefore := len(beforeReplacement.Evidence)
	proposal, err := h.agentSupersede(t, SupersedeRequest{
		IdempotencyKey:  "fix2-propose",
		MemoryID:        confirmed.MemoryID,
		ExpectedVersion: 1,
		ReplacementID:   unconfirmed.MemoryID,
	})
	if err != nil {
		t.Fatalf("agent Supersede = %v", err)
	}
	approved, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "fix2-approve",
		CaseID:           proposal.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba el reemplazo",
		ExpectedVersion:  1,
	})
	if err != nil {
		t.Fatalf("Resolve approved = %v", err)
	}
	got := h.get(t, unconfirmed.MemoryID)
	if got.Version != beforeReplacement.Version {
		t.Errorf("replacement version = %d, want %d kept: confirming the recorded version inserts no new version",
			got.Version, beforeReplacement.Version)
	}
	if got.Content != beforeReplacement.Content || len(got.Evidence) != evidenceCountBefore {
		t.Errorf("replacement content/evidence changed: %q / %d evidence, want untouched",
			got.Content, len(got.Evidence))
	}
	if got.DecisionConfirmation != domain.DecisionConfirmed ||
		got.ProvenanceLevel != domain.ProvenanceSelected || got.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("replacement = %q %q/%q, want confirmed selected/user_confirmed",
			got.DecisionConfirmation, got.ProvenanceLevel, got.Authority)
	}
	if approved.Version != beforeReplacement.Version {
		t.Errorf("response version = %d, want the recorded version %d", approved.Version, beforeReplacement.Version)
	}
	hist := h.history(t, unconfirmed.MemoryID)
	var closed int
	for _, c := range hist.Cases {
		if c.CaseID == unconfirmed.PendingCaseID {
			closed++
			if c.Status != domain.CaseStatusClosed || c.Resolution != domain.CaseResolutionCauseGone {
				t.Errorf("unconfirmed_decision case = %+v, want closed cause_gone", c)
			}
		}
	}
	if closed != 1 {
		t.Errorf("unconfirmed_decision case appears %d times, want exactly once", closed)
	}
	// The confirmed memory is superseded with the relation from the replacement.
	old := h.get(t, confirmed.MemoryID)
	if old.Status != domain.StatusSuperseded || old.ValidUntil == nil {
		t.Errorf("confirmed = %q %v, want superseded", old.Status, old.ValidUntil)
	}
	// No new version was inserted anywhere for the replacement: one version row.
	db := openRawDB(t, h.dbPath)
	var versions int
	if err := db.QueryRow(`SELECT count(*) FROM memory_versions WHERE memory_id = ?`,
		string(unconfirmed.MemoryID)).Scan(&versions); err != nil {
		t.Fatalf("count versions: %v", err)
	}
	if versions != 1 {
		t.Errorf("replacement memory_versions = %d, want 1", versions)
	}
}

// E4T4 fix item 2: an existing replacement that is NOT a decision is confirmed
// the way a trusted duplicate save does (approve_memory), with its version
// untouched.
func TestE4ApproveExistingNonDecisionReplacementIsConfirmedWithoutNewVersion(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "fix2b-confirmed", "Decidimos usar SQLite como motor.", folder)
	note := h.saveSearch(t, "fix2b-note", "Decidimos usar PostgreSQL como motor.", folder)
	proposal, err := h.agentSupersede(t, SupersedeRequest{
		IdempotencyKey:  "fix2b-propose",
		MemoryID:        confirmed.MemoryID,
		ExpectedVersion: 1,
		ReplacementID:   note.MemoryID,
	})
	if err != nil {
		t.Fatalf("agent Supersede = %v", err)
	}
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "fix2b-approve",
		CaseID:           proposal.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba el reemplazo",
		ExpectedVersion:  1,
	}); err != nil {
		t.Fatalf("Resolve approved = %v", err)
	}
	got := h.get(t, note.MemoryID)
	if got.Version != 1 {
		t.Errorf("replacement version = %d, want 1 unchanged", got.Version)
	}
	if got.ProvenanceLevel != domain.ProvenanceSelected || got.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("replacement = %q/%q, want selected/user_confirmed after the user confirmation",
			got.ProvenanceLevel, got.Authority)
	}
	if old := h.get(t, confirmed.MemoryID); old.Status != domain.StatusSuperseded {
		t.Errorf("confirmed = %q, want superseded", old.Status)
	}
}

// E4T4 fix item 3: a new-content candidate proposed WITH evidence keeps it
// after approval and its epistemic_status stays justified.
func TestE4ApproveNewContentCandidateKeepsEvidenceAndEpistemic(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "fix3-confirmed", "Decidimos usar SQLite como motor.", folder)
	// A file_excerpt inside the memory's folder is verifiable, so a
	// verified_fact candidate is justified before and after approval.
	doc := filepath.Join(folder, "decision.txt")
	if err := os.WriteFile(doc, []byte("decidimos usar PostgreSQL como motor\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	req := supersedeNewContent("fix3-propose", confirmed.MemoryID, 1, "Decidimos usar PostgreSQL como motor.")
	req.MemoryType = domain.MemoryTypeDecision
	req.EpistemicStatus = domain.EpistemicVerifiedFact
	req.Evidence = []EvidenceInput{fileExcerptEvidence("decision.txt", "abc123",
		"decidimos usar PostgreSQL como motor", evidenceFingerprint(t, doc))}
	proposal, err := h.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("agent Supersede = %v", err)
	}
	before := h.get(t, proposal.MemoryID)
	if len(before.Evidence) != 1 || before.EpistemicStatus != domain.EpistemicVerifiedFact {
		t.Fatalf("candidate before approval = %d evidence %q, want 1 verified_fact",
			len(before.Evidence), before.EpistemicStatus)
	}
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "fix3-approve",
		CaseID:           proposal.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba el reemplazo",
		ExpectedVersion:  1,
	}); err != nil {
		t.Fatalf("Resolve approved = %v", err)
	}
	after := h.get(t, proposal.MemoryID)
	if len(after.Evidence) == 0 {
		t.Fatal("approved candidate evidence = none, want the proposed evidence kept for the new version")
	}
	var forNewVersion bool
	for _, ev := range after.Evidence {
		if ev.FilePath == "decision.txt" && ev.AddedAtVersion == after.Version {
			forNewVersion = true
		}
	}
	if !forNewVersion {
		t.Errorf("approved candidate evidence = %+v, want the proposed evidence attached to the new version %d",
			after.Evidence, after.Version)
	}
	if after.EpistemicStatus != domain.EpistemicVerifiedFact {
		t.Errorf("approved candidate epistemic_status = %q, want verified_fact kept justified", after.EpistemicStatus)
	}
}

// E4T4 fix item 4: a new-content candidate whose own valid_until already
// passed at approval is version_conflict, the case stays open and nothing is
// written.
func TestE4ApproveExpiredCandidateConflicts(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "fix4-confirmed", "Decidimos usar SQLite como motor.", folder)
	until := time.Now().UTC().Add(24 * time.Hour)
	req := supersedeNewContent("fix4-propose", confirmed.MemoryID, 1, "Decidimos usar PostgreSQL como motor.")
	req.MemoryType = domain.MemoryTypeDecision
	req.ValidFrom = ptr(time.Now().UTC().Add(2 * time.Hour))
	req.ValidUntil = &until
	proposal, err := h.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("agent Supersede = %v", err)
	}
	afterEnd := until.Add(time.Hour)
	laterDeps := h.deps
	laterDeps.Clock = &fixedSearchClock{now: afterEnd}
	laterEntry := NewTrustedClientEntry(laterDeps)
	beforeCounts := fullStoreCounts(t, h.dbPath)
	beforeCandidate := h.get(t, proposal.MemoryID)
	_, err = laterEntry.Resolve(context.Background(), ResolveRequest{
		Actor:            personActor(),
		IdempotencyKey:   "fix4-approve",
		CaseID:           proposal.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba tarde",
		ExpectedVersion:  1,
	})
	requireCode(t, err, domain.CodeVersionConflict, "replacement_id")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, beforeCounts) {
		t.Errorf("refused approval wrote to the store: %v -> %v", beforeCounts, after)
	}
	if got := h.get(t, proposal.MemoryID); !reflect.DeepEqual(got, beforeCandidate) {
		t.Errorf("candidate changed by refused approval: %+v -> %+v", beforeCandidate, got)
	}
	gotConfirmed := h.get(t, confirmed.MemoryID)
	var open bool
	for _, c := range gotConfirmed.OpenCases {
		if c.CaseID == proposal.PendingCaseID {
			open = true
		}
	}
	if !open {
		t.Errorf("OpenCases = %+v, want the case still open", gotConfirmed.OpenCases)
	}
}

// E4T4 fix item 5: a rejected replacement reports ReplacementID too.
func TestE4RejectionReportsReplacementID(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	_, res := h.proposeReplacement(t, folder, "fix5", "Decidimos usar PostgreSQL como motor.")
	rejected, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "fix5-reject",
		CaseID:           res.PendingCaseID,
		Resolution:       domain.CaseResolutionRejected,
		ResolutionReason: "la persona rechaza el reemplazo",
	})
	if err != nil {
		t.Fatalf("Resolve rejected = %v", err)
	}
	if rejected.ReplacementID != res.MemoryID || rejected.MemoryID != res.MemoryID {
		t.Errorf("rejected result = MemoryID %q ReplacementID %q, want both the candidate %q",
			rejected.MemoryID, rejected.ReplacementID, res.MemoryID)
	}
}

// E4T4 defect 1: new content with an explicit future valid_from must always
// get a new selected version, and the stored row and response must say
// confirmed, not pending (the in-place confirmation branch wrote the
// confirmation and then overwrote the row from a stale copy).
func TestE4ApproveNewContentExplicitFutureStartInsertsConfirmedVersion(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "def1-confirmed", "Decidimos usar SQLite como motor.", folder)
	future := time.Now().UTC().Add(48 * time.Hour)
	req := supersedeNewContent("def1-propose", confirmed.MemoryID, 1, "Decidimos usar PostgreSQL como motor.")
	req.MemoryType = domain.MemoryTypeDecision
	req.ValidFrom = &future
	proposal, err := h.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("agent Supersede = %v", err)
	}
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "def1-approve",
		CaseID:           proposal.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba",
		ExpectedVersion:  1,
	}); err != nil {
		t.Fatalf("Resolve approved = %v", err)
	}
	got := h.get(t, proposal.MemoryID)
	if got.Version != 2 {
		t.Errorf("candidate version = %d, want 2: new content always gets a new version", got.Version)
	}
	if got.ProposalState != domain.ProposalApproved || got.DecisionConfirmation != domain.DecisionConfirmed ||
		got.NotConfirmed {
		t.Errorf("stored row = state %q confirmation %q not_confirmed %v, want approved/confirmed/false",
			got.ProposalState, got.DecisionConfirmation, got.NotConfirmed)
	}
	if !got.ValidFrom.Equal(future) {
		t.Errorf("candidate ValidFrom = %v, want the explicit future start %v", got.ValidFrom, future)
	}

	// An explicit start that already passed at approval becomes the approval
	// instant, never earlier.
	h2 := newT5(t)
	folder2 := h2.folder(t, "notes")
	confirmed2 := h2.confirmedDecision(t, "def1b-confirmed", "Decidimos usar SQLite como motor.", folder2)
	nearFuture := time.Now().UTC().Add(24 * time.Hour)
	req2 := supersedeNewContent("def1b-propose", confirmed2.MemoryID, 1, "Decidimos usar PostgreSQL como motor.")
	req2.MemoryType = domain.MemoryTypeDecision
	req2.ValidFrom = &nearFuture
	proposal2, err := h2.agentSupersede(t, req2)
	if err != nil {
		t.Fatalf("agent Supersede 2 = %v", err)
	}
	approvalInstant := nearFuture.Add(72 * time.Hour)
	laterDeps := h2.deps
	laterDeps.Clock = &fixedSearchClock{now: approvalInstant}
	laterEntry := NewTrustedClientEntry(laterDeps)
	if _, err := laterEntry.Resolve(context.Background(), ResolveRequest{
		Actor:            personActor(),
		IdempotencyKey:   "def1b-approve",
		CaseID:           proposal2.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba tarde",
		ExpectedVersion:  1,
	}); err != nil {
		t.Fatalf("Resolve approved 2 = %v", err)
	}
	got2 := h2.get(t, proposal2.MemoryID)
	if !got2.ValidFrom.Equal(approvalInstant) {
		t.Errorf("candidate ValidFrom = %v, want the approval instant %v (never the past start %v)",
			got2.ValidFrom, approvalInstant, nearFuture)
	}
	if got2.DecisionConfirmation != domain.DecisionConfirmed || got2.NotConfirmed {
		t.Errorf("candidate = confirmation %q not_confirmed %v, want confirmed/false", got2.DecisionConfirmation, got2.NotConfirmed)
	}
}

// E4T4 defect 2 and 3: the response of every approval and rejection branch
// equals what get returns afterwards; after approval of a decision, get shows
// it confirmed, not not_confirmed, with no open unconfirmed_decision case, and
// an agent update of it only proposes.
func TestE4ResolveResponseMatchesStoredStateForEveryBranch(t *testing.T) {
	now := time.Now().UTC()
	type branch struct {
		name          string
		setup         func(t *testing.T, h *t5, folder string) (confirmed SaveResult, proposal SupersedeResult)
		resolution    domain.CaseResolution
		approvalClock *time.Time
		wantApproved  bool
		wantDecision  bool
	}
	branches := []branch{
		{
			name: "new content default start",
			setup: func(t *testing.T, h *t5, folder string) (SaveResult, SupersedeResult) {
				confirmed, res := h.proposeReplacement(t, folder, "br1", "Decidimos usar PostgreSQL como motor.")
				return confirmed, res
			},
			resolution:   domain.CaseResolutionApproved,
			wantApproved: true,
			wantDecision: true,
		},
		{
			name: "new content explicit future start",
			setup: func(t *testing.T, h *t5, folder string) (SaveResult, SupersedeResult) {
				confirmed := h.confirmedDecision(t, "br2-c", "Decidimos usar SQLite como motor.", folder)
				future := now.Add(48 * time.Hour)
				req := supersedeNewContent("br2-p", confirmed.MemoryID, 1, "Decidimos usar PostgreSQL como motor.")
				req.MemoryType = domain.MemoryTypeDecision
				req.ValidFrom = &future
				res, err := h.agentSupersede(t, req)
				if err != nil {
					t.Fatalf("propose = %v", err)
				}
				return confirmed, res
			},
			resolution:   domain.CaseResolutionApproved,
			wantApproved: true,
			wantDecision: true,
		},
		{
			name: "new content explicit start already passed",
			setup: func(t *testing.T, h *t5, folder string) (SaveResult, SupersedeResult) {
				confirmed := h.confirmedDecision(t, "br3-c", "Decidimos usar SQLite como motor.", folder)
				soon := now.Add(2 * time.Hour)
				req := supersedeNewContent("br3-p", confirmed.MemoryID, 1, "Decidimos usar PostgreSQL como motor.")
				req.MemoryType = domain.MemoryTypeDecision
				req.ValidFrom = &soon
				res, err := h.agentSupersede(t, req)
				if err != nil {
					t.Fatalf("propose = %v", err)
				}
				return confirmed, res
			},
			resolution:    domain.CaseResolutionApproved,
			approvalClock: ptr(now.Add(72 * time.Hour)),
			wantApproved:  true,
			wantDecision:  true,
		},
		{
			name: "existing unconfirmed decision",
			setup: func(t *testing.T, h *t5, folder string) (SaveResult, SupersedeResult) {
				confirmed := h.confirmedDecision(t, "br4-c", "Decidimos usar SQLite como motor.", folder)
				other := h.pendingReplacementDecision(t, "br4-r", "Decidimos usar PostgreSQL como motor.", folder)
				res, err := h.agentSupersede(t, SupersedeRequest{
					IdempotencyKey: "br4-p", MemoryID: confirmed.MemoryID, ExpectedVersion: 1, ReplacementID: other.MemoryID,
				})
				if err != nil {
					t.Fatalf("propose = %v", err)
				}
				return confirmed, res
			},
			resolution:   domain.CaseResolutionApproved,
			wantApproved: true,
			wantDecision: true,
		},
		{
			name: "existing confirmed decision",
			setup: func(t *testing.T, h *t5, folder string) (SaveResult, SupersedeResult) {
				confirmed := h.confirmedDecision(t, "br5-c", "Decidimos usar SQLite como motor.", folder)
				other := h.confirmedDecision(t, "br5-r", "Decidimos usar PostgreSQL como motor.", folder)
				res, err := h.agentSupersede(t, SupersedeRequest{
					IdempotencyKey: "br5-p", MemoryID: confirmed.MemoryID, ExpectedVersion: 1, ReplacementID: other.MemoryID,
				})
				if err != nil {
					t.Fatalf("propose = %v", err)
				}
				return confirmed, res
			},
			resolution:   domain.CaseResolutionApproved,
			wantApproved: true,
			wantDecision: true,
		},
		{
			name: "existing non-decision",
			setup: func(t *testing.T, h *t5, folder string) (SaveResult, SupersedeResult) {
				confirmed := h.confirmedDecision(t, "br6-c", "Decidimos usar SQLite como motor.", folder)
				other := h.saveSearch(t, "br6-r", "Nota sobre el motor PostgreSQL.", folder)
				res, err := h.agentSupersede(t, SupersedeRequest{
					IdempotencyKey: "br6-p", MemoryID: confirmed.MemoryID, ExpectedVersion: 1, ReplacementID: other.MemoryID,
				})
				if err != nil {
					t.Fatalf("propose = %v", err)
				}
				return confirmed, res
			},
			resolution:   domain.CaseResolutionApproved,
			wantApproved: true,
			wantDecision: false,
		},
		{
			name: "reject new content",
			setup: func(t *testing.T, h *t5, folder string) (SaveResult, SupersedeResult) {
				return h.proposeReplacement(t, folder, "br7", "Decidimos usar PostgreSQL como motor.")
			},
			resolution: domain.CaseResolutionRejected,
		},
		{
			name: "reject existing memory",
			setup: func(t *testing.T, h *t5, folder string) (SaveResult, SupersedeResult) {
				confirmed := h.confirmedDecision(t, "br8-c", "Decidimos usar SQLite como motor.", folder)
				other := h.saveSearch(t, "br8-r", "Nota sobre el motor PostgreSQL.", folder)
				res, err := h.agentSupersede(t, SupersedeRequest{
					IdempotencyKey: "br8-p", MemoryID: confirmed.MemoryID, ExpectedVersion: 1, ReplacementID: other.MemoryID,
				})
				if err != nil {
					t.Fatalf("propose = %v", err)
				}
				return confirmed, res
			},
			resolution: domain.CaseResolutionRejected,
		},
	}
	for _, tc := range branches {
		t.Run(tc.name, func(t *testing.T) {
			h := newT5(t)
			folder := h.folder(t, "notes")
			confirmed, proposal := tc.setup(t, h, folder)
			entry := h.trusted
			clockNow := now
			if tc.approvalClock != nil {
				clockNow = *tc.approvalClock
				deps := h.deps
				deps.Clock = &fixedSearchClock{now: clockNow}
				entry = NewTrustedClientEntry(deps)
			}
			req := ResolveRequest{
				Actor:            personActor(),
				IdempotencyKey:   "branch-" + tc.name,
				CaseID:           proposal.PendingCaseID,
				Resolution:       tc.resolution,
				ResolutionReason: "la persona decide",
			}
			if tc.resolution == domain.CaseResolutionApproved {
				req.ExpectedVersion = 1
			}
			res, err := entry.Resolve(context.Background(), req)
			if err != nil {
				t.Fatalf("Resolve = %v", err)
			}
			_ = clockNow
			got := h.get(t, proposal.MemoryID)
			if res.Version != got.Version || res.DecisionConfirmation != got.DecisionConfirmation ||
				res.ProvenanceLevel != got.ProvenanceLevel || res.Authority != got.Authority {
				t.Errorf("response = v%d %q %q/%q, get = v%d %q %q/%q: the response must equal the stored state",
					res.Version, res.DecisionConfirmation, res.ProvenanceLevel, res.Authority,
					got.Version, got.DecisionConfirmation, got.ProvenanceLevel, got.Authority)
			}
			if res.MemoryID != proposal.MemoryID || res.ReplacementID != proposal.MemoryID {
				t.Errorf("response MemoryID/ReplacementID = %q/%q, want %q", res.MemoryID, res.ReplacementID, proposal.MemoryID)
			}
			if !tc.wantApproved {
				if got.ProposalState != domain.ProposalRejected && got.ProposalState != domain.ProposalNone {
					t.Errorf("rejected branch candidate state = %q, want rejected or unchanged", got.ProposalState)
				}
				return
			}
			if tc.wantDecision {
				if got.DecisionConfirmation != domain.DecisionConfirmed || got.NotConfirmed {
					t.Errorf("approved decision = confirmation %q not_confirmed %v, want confirmed/false",
						got.DecisionConfirmation, got.NotConfirmed)
				}
				for _, c := range got.OpenCases {
					if c.CauseCode == domain.CaseCauseUnconfirmedDecision {
						t.Errorf("OpenCases = %+v, want no open unconfirmed_decision case", got.OpenCases)
					}
				}
				// An agent update of the approved decision only proposes.
				agentRes, err := h.agentUpdate(t, UpdateRequest{
					IdempotencyKey:  "branch-update-" + tc.name,
					MemoryID:        proposal.MemoryID,
					ExpectedVersion: got.Version,
					Content:         ptr("Decidimos usar MariaDB como motor."),
				})
				if err != nil {
					t.Fatalf("agent Update on approved replacement = %v", err)
				}
				if agentRes.PendingCaseID.IsEmpty() || agentRes.Version != got.Version || !agentRes.UnchangedVersion {
					t.Errorf("agent update = case %q v%d unchanged %v, want only a proposal at v%d",
						agentRes.PendingCaseID, agentRes.Version, agentRes.UnchangedVersion, got.Version)
				}
				afterUpdate := h.get(t, proposal.MemoryID)
				if afterUpdate.Content != got.Content || afterUpdate.DecisionConfirmation != got.DecisionConfirmation {
					t.Errorf("agent update applied directly: %+v, want unchanged %+v", afterUpdate, got)
				}
			}
			if old := h.get(t, confirmed.MemoryID); old.Status != domain.StatusSuperseded || old.ValidUntil == nil {
				t.Errorf("confirmed = %q %v, want superseded with valid_until", old.Status, old.ValidUntil)
			}
		})
	}
}

// candidateTypes is every memory_type a new-content candidate can carry,
// including the empty type of a preliminary memory.
var candidateTypes = []struct {
	name string
	kind domain.MemoryType
}{
	{"decision", domain.MemoryTypeDecision},
	{"semantic", domain.MemoryTypeSemantic},
	{"procedural", domain.MemoryTypeProcedural},
	{"episodic", domain.MemoryTypeEpisodic},
	{"state", domain.MemoryTypeState},
	{"empty", ""},
}

// proposeCandidateOfType saves a confirmed decision and makes the agent
// propose new content over it with the given memory_type. It returns the
// confirmed decision, the supersede result and the candidate's get view.
func proposeCandidateOfType(t *testing.T, h *t5, folder, key, proposed string, kind domain.MemoryType) (SaveResult, SupersedeResult, GetResult) {
	t.Helper()
	confirmed := h.confirmedDecision(t, key+"-confirmed", "Decidimos usar SQLite como motor.", folder)
	req := supersedeNewContent(key+"-propose", confirmed.MemoryID, 1, proposed)
	req.MemoryType = kind
	res, err := h.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("agent Supersede(memory_type=%q) = %v", kind, err)
	}
	if res.MemoryID.IsEmpty() || res.PendingCaseID.IsEmpty() {
		t.Fatalf("proposal result = %+v, want a candidate and its case", res)
	}
	return confirmed, res, h.get(t, res.MemoryID)
}

// assertCandidateMatchesGet checks that the resolution response reports the
// candidate facts that get returns for it.
func assertCandidateMatchesGet(t *testing.T, res ResolveResult, got GetResult) {
	t.Helper()
	if res.MemoryID != got.MemoryID || res.Version != got.Version ||
		res.DecisionConfirmation != got.DecisionConfirmation ||
		res.ProvenanceLevel != got.ProvenanceLevel || res.Authority != got.Authority {
		t.Errorf("resolve response = memory %q v%d confirmation %q provenance %q authority %q,\n want get = memory %q v%d confirmation %q provenance %q authority %q",
			res.MemoryID, res.Version, res.DecisionConfirmation, res.ProvenanceLevel, res.Authority,
			got.MemoryID, got.Version, got.DecisionConfirmation, got.ProvenanceLevel, got.Authority)
	}
}

func expectedDeclinedConfirmation(kind domain.MemoryType) domain.DecisionConfirmation {
	if kind == domain.MemoryTypeDecision {
		return domain.DecisionDeclined
	}
	return domain.DecisionNotApplicable
}

// E4 (§5): a new-content candidate of ANY memory_type can be rejected by the
// person: proposal_state rejected, decision_confirmation declined only for a
// decision and not_applicable otherwise, response equal to get, the confirmed
// decision unchanged, and a new proposal possible.
func TestE4RejectCandidateOfAnyType(t *testing.T) {
	for _, tc := range candidateTypes {
		t.Run(tc.name, func(t *testing.T) {
			h := newT5(t)
			folder := h.folder(t, "notes")
			confirmed, res, _ := proposeCandidateOfType(t, h, folder, "tany-reject-"+tc.name,
				"Decidimos usar PostgreSQL como motor.", tc.kind)
			beforeConfirmed := h.get(t, confirmed.MemoryID)

			rejected, err := h.trustedResolve(t, ResolveRequest{
				IdempotencyKey:   "tany-reject-resolve-" + tc.name,
				CaseID:           res.PendingCaseID,
				Resolution:       domain.CaseResolutionRejected,
				ResolutionReason: "la persona rechaza el reemplazo",
			})
			if err != nil {
				t.Fatalf("Resolve rejected(memory_type=%q) = %v, want no error", tc.kind, err)
			}
			if rejected.Status != domain.CaseStatusClosed || rejected.Resolution != domain.CaseResolutionRejected ||
				rejected.MemoryID != res.MemoryID {
				t.Errorf("resolve result = %+v, want closed rejected on the candidate %q", rejected, res.MemoryID)
			}
			candidate := h.get(t, res.MemoryID)
			if candidate.ProposalState != domain.ProposalRejected {
				t.Errorf("candidate ProposalState = %q, want rejected", candidate.ProposalState)
			}
			if want := expectedDeclinedConfirmation(tc.kind); candidate.DecisionConfirmation != want {
				t.Errorf("candidate DecisionConfirmation = %q, want %q for memory_type %q",
					candidate.DecisionConfirmation, want, tc.kind)
			}
			assertCandidateMatchesGet(t, rejected, candidate)
			afterConfirmed := h.get(t, confirmed.MemoryID)
			if !reflect.DeepEqual(stateOf(afterConfirmed), stateOf(beforeConfirmed)) ||
				len(afterConfirmed.Relations) != 0 || len(afterConfirmed.OpenCases) != 0 {
				t.Errorf("confirmed decision changed by rejection:\n before %+v\n after  %+v", beforeConfirmed, afterConfirmed)
			}

			// A new proposal is possible after the rejection.
			req := supersedeNewContent("tany-reject-again-"+tc.name, confirmed.MemoryID, 1, "Decidimos usar MariaDB como motor.")
			req.MemoryType = tc.kind
			again, err := h.agentSupersede(t, req)
			if err != nil {
				t.Fatalf("second proposal after rejection = %v", err)
			}
			if again.PendingCaseID.IsEmpty() || again.PendingCaseID == res.PendingCaseID {
				t.Errorf("second proposal = %+v, want a fresh case", again)
			}
		})
	}
}

// E4, §14: deleting the target of a pending candidate of ANY memory_type
// rejects the candidate without error, with the confirmation state its type
// allows.
func TestE4DeleteTargetOfCandidateOfAnyType(t *testing.T) {
	for _, tc := range candidateTypes {
		t.Run(tc.name, func(t *testing.T) {
			h := newT5(t)
			folder := h.folder(t, "notes")
			confirmed, res, _ := proposeCandidateOfType(t, h, folder, "tany-delete-"+tc.name,
				"Decidimos usar PostgreSQL como motor.", tc.kind)

			p := h.previewFor(t, confirmed.MemoryID)
			deleted, err := h.deleteFromPreview(t, p, "tany-delete-key-"+tc.name, domain.ReasonOther)
			if err != nil {
				t.Fatalf("Delete(memory_type=%q candidate target) = %v, want no error", tc.kind, err)
			}
			if !containsID(deleted.RejectedCandidateIDs, res.MemoryID) {
				t.Errorf("RejectedCandidateIDs = %v, want %q", deleted.RejectedCandidateIDs, res.MemoryID)
			}
			candidate := h.get(t, res.MemoryID)
			if candidate.ProposalState != domain.ProposalRejected {
				t.Errorf("candidate ProposalState = %q, want rejected", candidate.ProposalState)
			}
			if want := expectedDeclinedConfirmation(tc.kind); candidate.DecisionConfirmation != want {
				t.Errorf("candidate DecisionConfirmation = %q, want %q for memory_type %q",
					candidate.DecisionConfirmation, want, tc.kind)
			}
		})
	}
}

// E4 (§5): a new-content candidate of ANY memory_type can be approved by the
// person: no error and the response equals what get returns for the candidate.
func TestE4ApproveCandidateOfAnyType(t *testing.T) {
	for _, tc := range candidateTypes {
		t.Run(tc.name, func(t *testing.T) {
			h := newT5(t)
			folder := h.folder(t, "notes")
			confirmed, res, before := proposeCandidateOfType(t, h, folder, "tany-approve-"+tc.name,
				"Decidimos usar PostgreSQL como motor.", tc.kind)

			approved, err := h.trustedResolve(t, ResolveRequest{
				IdempotencyKey:   "tany-approve-resolve-" + tc.name,
				CaseID:           res.PendingCaseID,
				Resolution:       domain.CaseResolutionApproved,
				ResolutionReason: "la persona aprueba el reemplazo",
				ExpectedVersion:  before.Version,
			})
			if err != nil {
				t.Fatalf("Resolve approved(memory_type=%q) = %v, want no error", tc.kind, err)
			}
			if approved.Status != domain.CaseStatusClosed || approved.Resolution != domain.CaseResolutionApproved ||
				approved.MemoryID != res.MemoryID {
				t.Errorf("resolve result = %+v, want closed approved on the candidate %q", approved, res.MemoryID)
			}
			candidate := h.get(t, res.MemoryID)
			assertCandidateMatchesGet(t, approved, candidate)
			if candidate.ProposalState != domain.ProposalApproved {
				t.Errorf("candidate ProposalState = %q, want approved", candidate.ProposalState)
			}
			if tc.kind == domain.MemoryTypeDecision && candidate.DecisionConfirmation != domain.DecisionConfirmed {
				t.Errorf("decision candidate DecisionConfirmation = %q, want confirmed", candidate.DecisionConfirmation)
			}
			if tc.kind != domain.MemoryTypeDecision && candidate.DecisionConfirmation != domain.DecisionNotApplicable {
				t.Errorf("candidate DecisionConfirmation = %q, want not_applicable for memory_type %q",
					candidate.DecisionConfirmation, tc.kind)
			}
			if old := h.get(t, confirmed.MemoryID); old.Status != domain.StatusSuperseded || old.ValidUntil == nil {
				t.Errorf("confirmed = %q %v, want superseded with valid_until", old.Status, old.ValidUntil)
			}
		})
	}
}
