package app

import (
	"context"
	"errors"
	"reflect"
	"sync"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// T109b (§5, C5): two agents propose at the same time a replacement of one
// confirmed decision. The first case is created; the second answers
// proposal_exists with open_case_id and writes nothing. In the end exactly one
// approval case and one candidate memory exist.
func TestT109bConcurrentReplacementProposalsLeaveOneCaseAndOneCandidate(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "t109b-confirmed", "Decidimos usar SQLite como motor.", folder)

	const workers = 3
	type outcome struct {
		res SupersedeResult
		err error
	}
	outcomes := make([]outcome, workers)
	var wg sync.WaitGroup
	for i := 0; i < workers; i++ {
		wg.Add(1)
		go func(index int) {
			defer wg.Done()
			key := "t109b-" + string(rune('a'+index))
			req := supersedeNewContent(key, confirmed.MemoryID, 1,
				"Decidimos usar PostgreSQL como motor "+key+".")
			req.MemoryType = domain.MemoryTypeDecision
			req.Actor = agentActor()
			outcomes[index].res, outcomes[index].err = h.agent.Supersede(context.Background(), req)
		}(i)
	}
	wg.Wait()

	var winners []SupersedeResult
	var winnerCase domain.ID
	for i, o := range outcomes {
		switch {
		case o.err == nil:
			winners = append(winners, o.res)
			winnerCase = o.res.PendingCaseID
		case domain.IsCode(o.err, domain.CodeProposalExists):
			var de *domain.Error
			if !errors.As(o.err, &de) {
				t.Fatalf("worker %d err = %v, want *domain.Error", i, o.err)
			}
			if de.Field != "proposal" {
				t.Errorf("worker %d err field = %q, want proposal", i, de.Field)
			}
		default:
			t.Errorf("worker %d unexpected err = %v", i, o.err)
		}
	}
	if len(winners) != 1 {
		t.Fatalf("winners = %d, want exactly 1 (outcomes %+v)", len(winners), outcomes)
	}
	// Every loser reports the winner's open case id.
	for i, o := range outcomes {
		if o.err == nil {
			continue
		}
		var de *domain.Error
		if !errors.As(o.err, &de) {
			continue
		}
		if de.Data["open_case_id"] != winnerCase {
			t.Errorf("worker %d open_case_id = %v, want %q", i, de.Data["open_case_id"], winnerCase)
		}
	}

	total, open := pendingCaseRows(t, h)
	if total != 2 || open != 1 {
		t.Errorf("pending_cases = %d total/%d open, want 2/1 (one closed confirmation, one proposal case)", total, open)
	}
	db := openRawDB(t, h.dbPath)
	// The confirmed memory plus the one winning candidate.
	if n := countRows(t, db, "memories"); n != 2 {
		t.Errorf("memories = %d, want 2 (confirmed plus one candidate)", n)
	}
	var candidates int
	if err := db.QueryRow(`SELECT count(*) FROM memories WHERE proposal_state = 'pending_approval'`).Scan(&candidates); err != nil {
		t.Fatalf("count candidates: %v", err)
	}
	if candidates != 1 {
		t.Errorf("pending_approval candidates = %d, want 1", candidates)
	}
	// Losers stored no idempotency key: a retry of a losing agent is evaluated
	// afresh and answers proposal_exists again, not a replay.
	if got := h.get(t, confirmed.MemoryID); got.Version != 1 || got.Status != domain.StatusActive ||
		got.DecisionConfirmation != domain.DecisionConfirmed || got.ValidUntil != nil {
		t.Errorf("confirmed = version %d status %q confirmation %q valid_until %v, want untouched",
			got.Version, got.Status, got.DecisionConfirmation, got.ValidUntil)
	}
}

// T109b (sequential part): an open approval case of the same cause on the same
// memory blocks a second supersede, whether the first came from update or from
// supersede, and the refused attempt writes nothing and stores no idempotency
// key.
func TestT109bSecondReplacementProposalReturnsProposalExists(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed, res := h.proposeReplacement(t, folder, "t109b-seq", "Decidimos usar PostgreSQL como motor.")

	beforeCounts := fullStoreCounts(t, h.dbPath)
	beforeGet := h.get(t, confirmed.MemoryID)
	beforeCandidate := h.get(t, res.MemoryID)

	req := supersedeNewContent("t109b-second", confirmed.MemoryID, 1, "Decidimos usar MySQL como motor.")
	req.MemoryType = domain.MemoryTypeDecision
	_, err := h.agentSupersede(t, req)
	requireCode(t, err, domain.CodeProposalExists, "proposal")
	var de *domain.Error
	if !errors.As(err, &de) {
		t.Fatalf("err = %v, want *domain.Error", err)
	}
	if de.Data["open_case_id"] != res.PendingCaseID {
		t.Errorf("open_case_id = %v, want %q", de.Data["open_case_id"], res.PendingCaseID)
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, beforeCounts) {
		t.Errorf("refused proposal wrote to the store: %v -> %v", beforeCounts, after)
	}
	assertNoIdempotencyKey(t, h.dbPath, "t109b-second")
	if got := h.get(t, confirmed.MemoryID); !reflect.DeepEqual(got.OpenCases, beforeGet.OpenCases) {
		t.Errorf("confirmed OpenCases = %+v, want unchanged %+v", got.OpenCases, beforeGet.OpenCases)
	}
	if got := h.get(t, res.MemoryID); got.Content != beforeCandidate.Content || got.ProposalState != domain.ProposalPendingApproval {
		t.Errorf("candidate changed by the refused attempt: %+v", got)
	}

	// A replacement proposal also collides with an open confirmed_decision_change
	// case opened by update on the same memory: the cause is the same.
	h2 := newT5(t)
	saved := h2.confirmedDecision(t, "t109b-upd", "Decidimos usar SQLite como motor.", h2.folder(t, "notes"))
	first, err := h2.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t109b-upd-first",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		MemoryType:      ptr(domain.MemoryTypeSemantic),
	})
	if err != nil {
		t.Fatalf("agent Update proposal = %v", err)
	}
	if first.PendingCaseID.IsEmpty() {
		t.Fatal("update proposal has no PendingCaseID")
	}
	before2 := fullStoreCounts(t, h2.dbPath)
	req2 := supersedeNewContent("t109b-after-update", saved.MemoryID, 1, "Decidimos usar PostgreSQL como motor.")
	req2.MemoryType = domain.MemoryTypeDecision
	_, err = h2.agentSupersede(t, req2)
	requireCode(t, err, domain.CodeProposalExists, "proposal")
	if !errors.As(err, &de) || de.Data["open_case_id"] != first.PendingCaseID {
		t.Errorf("err = %v, want proposal_exists with open_case_id %q", err, first.PendingCaseID)
	}
	if after := fullStoreCounts(t, h2.dbPath); !equalCounts(after, before2) {
		t.Errorf("refused supersede after update proposal wrote: %v -> %v", before2, after)
	}
	// No candidate memory was created by the refused supersede.
	var n int
	if err := openRawDB(t, h2.dbPath).QueryRow(`SELECT count(*) FROM memories WHERE proposal_state = 'pending_approval'`).Scan(&n); err != nil {
		t.Fatalf("count candidates: %v", err)
	}
	if n != 0 {
		t.Errorf("pending_approval candidates = %d, want 0: the refused supersede wrote none", n)
	}
}
