package app

import (
	"context"
	"errors"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// The single open unconfirmed_decision case follows the current unconfirmed
// version (review-5e1ab285ab9d244b): a write moves proposed_for_version to the
// new version in the same transaction, never closes the case (T70) and never
// opens a second one. Approval stays exact: a stale expected_version is
// version_conflict with the case open, the current version confirms.
func TestE3OpenCaseFollowsCurrentVersion(t *testing.T) {
	h := newT5(t)
	saved := h.saveDecision(t, "follow-1", "Decidimos usar SQLite como motor.", h.folder(t, "notes"))
	caseID := saved.PendingCaseID
	for i, v := range []int{1, 2} {
		if _, err := h.agentUpdate(t, UpdateRequest{IdempotencyKey: "f" + string(rune('2'+i)), MemoryID: saved.MemoryID,
			ExpectedVersion: v, Content: ptr("Decidimos usar SQLite en WAL " + string(rune('2'+i)))}); err != nil {
			t.Fatalf("Update = %v", err)
		}
	}
	if p, err := h.agentPending(t, PendingRequest{ProjectID: saved.ProjectID}); err != nil || len(p.Cases) != 1 ||
		p.Cases[0].CaseID != caseID || p.Cases[0].ProposedForVersion != 3 {
		t.Fatalf("Pending = %+v (err %v), want one open case at version 3", p, err)
	}
	var closedByWrite int
	if err := openRawDB(t, h.dbPath).QueryRow("SELECT count(*) FROM pending_cases WHERE status = 'closed'").Scan(&closedByWrite); err != nil || closedByWrite != 0 {
		t.Fatalf("closed cases after writes = %d (err %v), want 0: a write never closes the case (T70)", closedByWrite, err)
	}
	_, err := h.trustedResolve(t, ResolveRequest{IdempotencyKey: "r1", CaseID: caseID,
		Resolution: domain.CaseResolutionApproved, ResolutionReason: "aprueba", ExpectedVersion: 1})
	requireCode(t, err, domain.CodeVersionConflict, "expected_version")
	_, err = h.trustedResolve(t, ResolveRequest{IdempotencyKey: "r2", CaseID: caseID,
		Resolution: domain.CaseResolutionRejected, ResolutionReason: "rechazo", ExpectedVersion: 2})
	requireCode(t, err, domain.CodeVersionConflict, "expected_version")
	if got := h.get(t, saved.MemoryID); got.DecisionConfirmation != domain.DecisionPending ||
		len(got.OpenCases) != 1 || got.OpenCases[0].ProposedForVersion != 3 {
		t.Fatalf("after stale resolve = %q cases %+v, want pending and the case open at 3", got.DecisionConfirmation, got.OpenCases)
	}
	res, err := h.trustedResolve(t, ResolveRequest{IdempotencyKey: "r3", CaseID: caseID,
		Resolution: domain.CaseResolutionApproved, ResolutionReason: "aprueba v3", ExpectedVersion: 3})
	if err != nil || res.Version != 3 || res.DecisionConfirmation != domain.DecisionConfirmed || res.Authority != domain.AuthorityUserConfirmed {
		t.Fatalf("approve v3 = %+v (err %v), want v3 confirmed", res, err)
	}
	db := openRawDB(t, h.dbPath)
	var mv, total, closed int
	if err := db.QueryRow("SELECT memory_version FROM user_confirmations WHERE case_id = ?", string(caseID)).Scan(&mv); err != nil || mv != 3 {
		t.Errorf("confirmation memory_version = %d (err %v), want 3", mv, err)
	}
	if err := db.QueryRow("SELECT count(*), sum(status = 'closed') FROM pending_cases").Scan(&total, &closed); err != nil || total != 1 || closed != 1 {
		t.Errorf("cases = %d total, %d closed, want 1 closed and no second case", total, closed)
	}
}

// The move commits with the new version: a failure after the move rolls the
// new version and the case move back together.
func TestE3CaseMoveIsAtomicWithNewVersion(t *testing.T) {
	h := newT5(t)
	saved := h.saveDecision(t, "move-atomic", "Decidimos usar SQLite como motor.", h.folder(t, "notes"))
	before := tableCounts(t, h.dbPath)
	entry := NewAgentEntry(Dependencies{Store: &sqliteFailingStore{store: h.store, failOn: "InsertIdempotencyKey"},
		Inspector: h.deps.Inspector, Clock: h.deps.Clock, IDs: h.deps.IDs, Detector: h.deps.Detector, SchemaVersion: h.deps.SchemaVersion})
	_, err := entry.Update(context.Background(), UpdateRequest{Actor: agentActor(), IdempotencyKey: "m2", MemoryID: saved.MemoryID,
		ExpectedVersion: 1, Content: ptr("Decidimos usar SQLite en WAL.")})
	if !errors.Is(err, errInjected) {
		t.Fatalf("Update = %v, want the injected failure", err)
	}
	if after := tableCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("failed update changed the store: %v -> %v", before, after)
	}
	if got := h.get(t, saved.MemoryID); got.Version != 1 || len(got.OpenCases) != 1 || got.OpenCases[0].ProposedForVersion != 1 {
		t.Errorf("after failed update = version %d cases %+v, want version 1 and case at 1", got.Version, got.OpenCases)
	}
}
