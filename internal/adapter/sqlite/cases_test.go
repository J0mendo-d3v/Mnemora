package sqlite

import (
	"context"
	"errors"
	"fmt"
	"net/url"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

func fixedClock(t time.Time) port.Clock { return staticClock{at: t} }

type staticClock struct{ at time.Time }

func (c staticClock) Now() time.Time { return c.at }

type seqCaseIDs struct{ n int }

func (g *seqCaseIDs) NewID() domain.ID {
	g.n++
	return domain.ID(fmt.Sprintf("01900000-0000-7000-8000-%012d", g.n))
}

func actorMnemora() domain.Actor {
	return domain.Actor{Kind: domain.ActorMnemora, DeviceID: "mnemora"}
}

func newApprovalCase(memoryID domain.ID, projectID domain.ID, at time.Time) port.CaseRecord {
	return port.CaseRecord{
		ID:                  "case-approval-1",
		Version:             1,
		Actor:               actorAgent(),
		CreatedAt:           at,
		Kind:                domain.CaseKindApproval,
		CauseCode:           domain.CaseCauseUnconfirmedDecision,
		ProjectID:           projectID,
		MemoryID:            memoryID,
		ProposedForMemoryID: memoryID,
		ProposedForVersion:  1,
		Status:              domain.CaseStatusOpen,
	}
}

func newContradictionCase(id domain.ID, projectID, first, second domain.ID, at time.Time) port.CaseRecord {
	return port.CaseRecord{
		ID:             id,
		Version:        1,
		Actor:          actorAgent(),
		CreatedAt:      at,
		Kind:           domain.CaseKindContradiction,
		CauseCode:      domain.CaseCauseContradiction,
		ProjectID:      projectID,
		MemoryID:       first,
		SecondMemoryID: second,
		Reason:         "the two memories disagree",
		Status:         domain.CaseStatusOpen,
	}
}

// seedProjectMemory writes a project and an active memory with one version so
// cases, relations and evidence can point at real memory ids.
func seedProjectMemory(t *testing.T, store *Store, projectID, memoryID domain.ID, memoryType domain.MemoryType, status domain.Status, confirmation domain.DecisionConfirmation, at time.Time) {
	t.Helper()
	var exists int
	if err := store.write.QueryRowContext(context.Background(),
		"SELECT count(*) FROM projects WHERE id = ?", string(projectID)).Scan(&exists); err != nil {
		t.Fatalf("check project %q: %v", projectID, err)
	}
	if exists == 0 {
		seedProject(t, store, projectID, "/work/"+string(projectID))
	}
	record := port.MemoryRecord{
		ID:                   memoryID,
		Version:              1,
		ProjectID:            projectID,
		OriginProjectID:      projectID,
		Scope:                domain.ScopeProject,
		MemoryType:           memoryType,
		Status:               status,
		CurrentVersion:       1,
		Authority:            domain.AuthorityAgentDeclared,
		DecisionConfirmation: confirmation,
		ValidFrom:            at,
		UpdatedAt:            at,
	}
	in := validVersionInput(memoryID, domain.ID(string(memoryID)+"-v1"), 1, actorAgent(), at)
	in.MemoryType = memoryType
	version := mustVersion(t, in)
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.PutMemory(ctx, record); err != nil {
			return err
		}
		return tx.InsertVersion(ctx, version)
	})
}

func TestCaseInsertGetListAndClose(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeDecision,
		domain.StatusActive, domain.DecisionPending, at)
	seedProjectMemory(t, store, "p2", "memory-2", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)

	approval := newApprovalCase("memory-1", "p1", at)
	contradiction := newContradictionCase("case-contra-1", "p1", "memory-1", "memory-2", at.Add(time.Second))

	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.InsertCase(ctx, approval); err != nil {
			return err
		}
		return tx.InsertCase(ctx, contradiction)
	})

	var got port.CaseRecord
	var open []port.CaseRecord
	var filtered []port.CaseRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.GetCase(ctx, approval.ID, "p1")
		if err != nil {
			return err
		}
		open, err = tx.ListOpenCases(ctx, "p1", "")
		if err != nil {
			return err
		}
		filtered, err = tx.ListOpenCases(ctx, "p1", domain.CaseKindContradiction)
		return err
	})
	if got.ID != approval.ID || got.Kind != domain.CaseKindApproval || got.CauseCode != domain.CaseCauseUnconfirmedDecision {
		t.Errorf("GetCase = %+v", got)
	}
	if got.ProjectID != "p1" || got.MemoryID != "memory-1" || got.ProposedForMemoryID != "memory-1" || got.ProposedForVersion != 1 {
		t.Errorf("GetCase proposal fields = %+v", got)
	}
	if got.Status != domain.CaseStatusOpen || got.Resolution != "" || got.ResolvedAt != nil {
		t.Errorf("GetCase status fields = %+v", got)
	}
	assertTime(t, "case created_at", got.CreatedAt, at)
	if len(open) != 2 {
		t.Fatalf("ListOpenCases = %d cases, want 2", len(open))
	}
	if open[0].ID != approval.ID || open[1].ID != contradiction.ID {
		t.Errorf("ListOpenCases order = %q, %q; want creation order", open[0].ID, open[1].ID)
	}
	if len(filtered) != 1 || filtered[0].ID != contradiction.ID {
		t.Errorf("ListOpenCases(kind=contradiction) = %+v", filtered)
	}

	resolvedAt := at.Add(time.Hour)
	closure := port.CaseClosure{
		CaseID: approval.ID, Resolution: domain.CaseResolutionApproved,
		ResolutionReason: "the user approved the decision",
		Actor:            actorPerson(), ResolvedAt: resolvedAt,
	}
	var closed port.CaseRecord
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		closed, err = tx.CloseCase(ctx, closure)
		return err
	})
	if closed.ID != approval.ID || closed.Status != domain.CaseStatusClosed ||
		closed.Resolution != domain.CaseResolutionApproved ||
		closed.ResolutionReason != "the user approved the decision" {
		t.Errorf("closed case = %+v", closed)
	}
	if closed.ResolvedBy != actorPerson() {
		t.Errorf("ResolvedBy = %+v, want the person", closed.ResolvedBy)
	}
	if closed.ResolvedAt == nil {
		t.Fatal("ResolvedAt = nil, want the closure instant")
	}
	assertTime(t, "resolved_at", *closed.ResolvedAt, resolvedAt)
	if closed.Version != 2 {
		t.Errorf("closed case version = %d, want 2", closed.Version)
	}

	// The closed case is no longer open, leaving only the contradiction.
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		open, err = tx.ListOpenCases(ctx, "p1", "")
		return err
	})
	if len(open) != 1 || open[0].ID != contradiction.ID {
		t.Errorf("ListOpenCases after closing = %+v", open)
	}

	// A second close is refused and leaves the stored closure untouched.
	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.CloseCase(ctx, closure)
		return err
	})
	wantCode(t, err, domain.CodeInvalidInput, "status")
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		stored, err := tx.GetCase(ctx, approval.ID, "p1")
		if err != nil {
			return err
		}
		if stored.Status != domain.CaseStatusClosed || stored.ResolutionReason != closure.ResolutionReason {
			t.Errorf("stored case changed by a refused close: %+v", stored)
		}
		return nil
	})

	// Closing a missing case is not_found.
	err = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.CloseCase(ctx, port.CaseClosure{
			CaseID: "missing", Resolution: domain.CaseResolutionApproved,
			ResolutionReason: "reason", Actor: actorPerson(), ResolvedAt: resolvedAt,
		})
		return err
	})
	wantCode(t, err, domain.CodeNotFound, "case_id")
}

func TestCaseClosedByDeletionKeepsOnlyEssentialData(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeDecision,
		domain.StatusActive, domain.DecisionPending, at)
	approval := newApprovalCase("memory-1", "p1", at)
	approval.Reason = "a reason that mentions content"
	approval.ProposedChange = "proposed content that mentions content"
	approval.ProposedFields = []string{"content"}
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, approval)
	})

	atDelete := at.Add(time.Hour)
	var closed port.CaseRecord
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		closed, err = tx.CloseCase(ctx, port.CaseClosure{
			CaseID: approval.ID, Resolution: domain.CaseResolutionMemoryDeleted,
			Actor: actorPerson(), ResolvedAt: atDelete,
		})
		return err
	})
	if closed.Status != domain.CaseStatusClosed || closed.Resolution != domain.CaseResolutionMemoryDeleted {
		t.Errorf("deleted closure = %+v", closed)
	}
	if closed.ResolutionReason != "" || closed.Reason != "" || closed.ProposedChange != "" ||
		len(closed.ProposedFields) != 0 || len(closed.MissingFields) != 0 {
		t.Errorf("memory_deleted closure kept the case load: %+v", closed)
	}
	if closed.MemoryID != "memory-1" || closed.Kind != domain.CaseKindApproval ||
		closed.CauseCode != domain.CaseCauseUnconfirmedDecision {
		t.Errorf("memory_deleted closure lost the essential ids: %+v", closed)
	}
	if closed.ResolvedBy != actorPerson() {
		t.Errorf("ResolvedBy = %+v, want the actor that deleted", closed.ResolvedBy)
	}
	var stored port.CaseRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		stored, err = tx.GetCase(ctx, approval.ID, "p1")
		return err
	})
	if stored.ResolutionReason != "" || stored.Reason != "" || stored.ProposedChange != "" || len(stored.ProposedFields) != 0 {
		t.Errorf("stored memory_deleted case kept the case load: %+v", stored)
	}
}

// A contradiction case carries a reason while open, but closing it by
// deletion clears the reason and the rest of the case load (§14), keeping
// only ids, kind, cause_code, dates and actor. The port must allow it.
func TestContradictionCaseClosesByDeletion(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)
	seedProjectMemory(t, store, "p1", "memory-2", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)
	record := newContradictionCase("case-contra-1", "p1", "memory-1", "memory-2", at)
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, record)
	})
	atDelete := at.Add(time.Hour)
	var closed port.CaseRecord
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		closed, err = tx.CloseCase(ctx, port.CaseClosure{
			CaseID: record.ID, Resolution: domain.CaseResolutionMemoryDeleted,
			Actor: actorPerson(), ResolvedAt: atDelete,
		})
		return err
	})
	if closed.Status != domain.CaseStatusClosed || closed.Resolution != domain.CaseResolutionMemoryDeleted ||
		closed.Reason != "" || closed.ResolutionReason != "" {
		t.Errorf("deleted contradiction closure = %+v", closed)
	}
	if closed.MemoryID != "memory-1" || closed.SecondMemoryID != "memory-2" ||
		closed.Kind != domain.CaseKindContradiction || closed.CauseCode != domain.CaseCauseContradiction ||
		closed.ResolvedBy != actorPerson() || closed.ResolvedAt == nil {
		t.Errorf("deleted contradiction closure lost its essential data: %+v", closed)
	}
	assertTime(t, "resolved_at", *closed.ResolvedAt, atDelete)
	var stored port.CaseRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		stored, err = tx.GetCase(ctx, record.ID, "p1")
		return err
	})
	if stored.Status != domain.CaseStatusClosed || stored.Resolution != domain.CaseResolutionMemoryDeleted ||
		stored.Reason != "" || stored.ResolutionReason != "" || stored.SecondMemoryID != "memory-2" {
		t.Errorf("stored contradiction after deletion = %+v", stored)
	}
}

// Closing an open case of every kind by deletion must work: no kind has a
// validation trap of its own.
func TestEveryKindClosesByDeletion(t *testing.T) {
	seed := func(t *testing.T, store *Store, at time.Time) {
		t.Helper()
		seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeSemantic,
			domain.StatusActive, domain.DecisionNotApplicable, at)
		seedProjectMemory(t, store, "p1", "memory-2", domain.MemoryTypeSemantic,
			domain.StatusActive, domain.DecisionNotApplicable, at)
	}
	makeCase := func(kind domain.CaseKind, at time.Time) port.CaseRecord {
		id := domain.ID("case-" + string(kind))
		switch kind {
		case domain.CaseKindApproval:
			record := newApprovalCase("memory-1", "p1", at)
			record.ID = id
			record.ProposedChange, record.ProposedFields = "new content", []string{"content"}
			return record
		case domain.CaseKindContradiction:
			return newContradictionCase(id, "p1", "memory-1", "memory-2", at)
		case domain.CaseKindMechanical:
			return port.CaseRecord{
				ID: id, Version: 1, Actor: actorMnemora(), CreatedAt: at,
				Kind: domain.CaseKindMechanical, CauseCode: domain.CaseCauseIncompleteMemory,
				ProjectID: "p1", MemoryID: "memory-1", MissingFields: []string{"relevance"},
				Status: domain.CaseStatusOpen,
			}
		}
		return port.CaseRecord{
			ID: id, Version: 1, Actor: actorAgent(), CreatedAt: at,
			Kind: domain.CaseKindSuccession, CauseCode: domain.CaseCauseDeletionSuccession,
			ProjectID: "p1", MemoryID: "memory-1", Reason: "the replacement was deleted",
			Status: domain.CaseStatusOpen,
		}
	}
	for _, kind := range []domain.CaseKind{
		domain.CaseKindApproval, domain.CaseKindContradiction,
		domain.CaseKindMechanical, domain.CaseKindSuccession,
	} {
		t.Run(string(kind), func(t *testing.T) {
			store, _ := newStore(t)
			at := fixedTime()
			seed(t, store, at)
			record := makeCase(kind, at)
			inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
				return tx.InsertCase(ctx, record)
			})
			atDelete := at.Add(time.Hour)
			var closed port.CaseRecord
			inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
				var err error
				closed, err = tx.CloseCase(ctx, port.CaseClosure{
					CaseID: record.ID, Resolution: domain.CaseResolutionMemoryDeleted,
					Actor: actorPerson(), ResolvedAt: atDelete,
				})
				return err
			})
			if closed.Status != domain.CaseStatusClosed || closed.Resolution != domain.CaseResolutionMemoryDeleted ||
				closed.Kind != record.Kind || closed.CauseCode != record.CauseCode || closed.MemoryID != "memory-1" ||
				closed.ResolvedBy != actorPerson() || closed.ResolvedAt == nil {
				t.Errorf("closed %s case = %+v", kind, closed)
			}
			if closed.Reason != "" || closed.ResolutionReason != "" || closed.ProposedChange != "" ||
				len(closed.ProposedFields) != 0 || len(closed.MissingFields) != 0 ||
				closed.ProposedForMemoryID != "" || closed.ProposedForVersion != 0 {
				t.Errorf("closed %s case kept its case load: %+v", kind, closed)
			}
			assertTime(t, "resolved_at", *closed.ResolvedAt, atDelete)
		})
	}
}

func TestCaseUniquenessAndFindOpenCase(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeDecision,
		domain.StatusActive, domain.DecisionPending, at)
	seedProjectMemory(t, store, "p1", "memory-2", domain.MemoryTypeDecision,
		domain.StatusActive, domain.DecisionPending, at)

	first := newApprovalCase("memory-1", "p1", at)
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, first)
	})

	// A second open approval of the same cause over the same memory is refused.
	second := first
	second.ID = "case-approval-2"
	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, second)
	})
	if !domain.IsCode(err, domain.CodeInvalidInput) {
		t.Fatalf("duplicate open case = %v, want invalid_input", err)
	}
	// Closing the first frees the cause for a new open case.
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.CloseCase(ctx, port.CaseClosure{
			CaseID: first.ID, Resolution: domain.CaseResolutionRejected,
			ResolutionReason: "rejected", Actor: actorPerson(), ResolvedAt: at.Add(time.Hour),
		})
		return err
	})
	second.ID = "case-approval-3"
	second.ProposedForMemoryID = "memory-1"
	second.ProposedForVersion = 2
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, second)
	})

	// A different cause over the same memory opens fine.
	global := newApprovalCase("memory-1", "p1", at)
	global.ID = "case-global-1"
	global.CauseCode = domain.CaseCauseGlobalScope
	global.ProposedForMemoryID = ""
	global.ProposedForVersion = 0
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, global)
	})

	var found port.CaseRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		found, err = tx.FindOpenCaseByCause(ctx, "p1", domain.CaseCauseUnconfirmedDecision, "memory-1")
		return err
	})
	if found.ID != second.ID {
		t.Errorf("FindOpenCaseByCause = %q, want %q", found.ID, second.ID)
	}
	err = store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.FindOpenCaseByCause(ctx, "p1", domain.CaseCauseUnconfirmedDecision, "memory-2")
		return err
	})
	wantCode(t, err, domain.CodeNotFound, "")

	// Contradictions: at most one open case per unordered pair.
	contra1 := newContradictionCase("case-contra-1", "p1", "memory-1", "memory-2", at)
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, contra1)
	})
	contraReverse := newContradictionCase("case-contra-2", "p1", "memory-2", "memory-1", at)
	err = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, contraReverse)
	})
	if !domain.IsCode(err, domain.CodeInvalidInput) {
		t.Fatalf("reverse contradiction case = %v, want invalid_input", err)
	}
	var byPair port.CaseRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		byPair, err = tx.FindOpenCaseByPair(ctx, "p1", "memory-2", "memory-1")
		return err
	})
	if byPair.ID != contra1.ID {
		t.Errorf("FindOpenCaseByPair(reversed) = %q, want %q", byPair.ID, contra1.ID)
	}
	err = store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.FindOpenCaseByPair(ctx, "p1", "memory-1", "memory-1")
		return err
	})
	wantCode(t, err, domain.CodeInvalidInput, "second_memory_id")

	// Closing the contradiction frees the unordered pair.
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.CloseCase(ctx, port.CaseClosure{
			CaseID: contra1.ID, Resolution: domain.CaseResolutionDissolved,
			ResolutionReason: "different contexts", Actor: actorAgent(), ResolvedAt: at.Add(time.Hour),
		})
		return err
	})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, contraReverse)
	})
}

// The database itself enforces the closed value sets, the cause/kind match,
// the contradiction rules and the closure fields, not only the port.
func TestCaseSchemaConstraintsInTheDatabase(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	ts := "2026-01-02T03:04:05.000000000Z"
	seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeDecision,
		domain.StatusActive, domain.DecisionPending, at)

	insert := `INSERT INTO pending_cases
		(id, version, actor_kind, agent_id, device_id, created_at, kind, cause_code, project_id,
		 memory_id, second_memory_id, reason, status, resolution, resolution_reason,
		 resolved_by_actor_kind, resolved_by_person_id, resolved_by_agent_id, resolved_by_device_id, resolved_at)
		VALUES (?, 1, 'agent', 'agent-1', 'device-1', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`

	cases := []struct {
		name  string
		args  []any
		match string
	}{
		{
			name:  "unknown kind",
			args:  []any{"c1", ts, "bogus", "unconfirmed_decision", "p1", "memory-1", nil, nil, "open", nil, nil, nil, nil, nil, nil, nil},
			match: "ck_kind",
		},
		{
			name:  "cause of another kind",
			args:  []any{"c2", ts, "approval", "duplicate", "p1", "memory-1", nil, nil, "open", nil, nil, nil, nil, nil, nil, nil},
			match: "ck_cause_code",
		},
		{
			name:  "unknown status",
			args:  []any{"c3", ts, "approval", "unconfirmed_decision", "p1", "memory-1", nil, nil, "pending", nil, nil, nil, nil, nil, nil, nil},
			match: "ck_status",
		},
		{
			name:  "contradiction without reason",
			args:  []any{"c4", ts, "contradiction", "contradiction", "p1", "memory-1", "memory-2", nil, "open", nil, nil, nil, nil, nil, nil, nil},
			match: "ck_reason",
		},
		{
			name:  "contradiction with the same memory twice",
			args:  []any{"c5", ts, "contradiction", "contradiction", "p1", "memory-1", "memory-1", "reason", "open", nil, nil, nil, nil, nil, nil, nil},
			match: "ck_second_memory_id",
		},
		{
			name:  "contradiction without second memory",
			args:  []any{"c6", ts, "contradiction", "contradiction", "p1", "memory-1", nil, "reason", "open", nil, nil, nil, nil, nil, nil, nil},
			match: "ck_second_memory_id",
		},
		{
			name:  "closed without resolution",
			args:  []any{"c7", ts, "approval", "unconfirmed_decision", "p1", "memory-1", nil, nil, "closed", nil, nil, nil, nil, nil, nil, nil},
			match: "ck_resolution",
		},
		{
			name:  "closed approval with contradiction resolution",
			args:  []any{"c8", ts, "approval", "unconfirmed_decision", "p1", "memory-1", nil, nil, "closed", "dissolved", "reason", "person", "person-1", nil, "device-1", ts},
			match: "ck_resolution",
		},
		{
			name:  "closed without resolution reason",
			args:  []any{"c9", ts, "approval", "unconfirmed_decision", "p1", "memory-1", nil, nil, "closed", "approved", nil, "person", "person-1", nil, "device-1", ts},
			match: "ck_resolution_reason",
		},
		{
			name:  "closed without resolver",
			args:  []any{"c10", ts, "approval", "unconfirmed_decision", "p1", "memory-1", nil, nil, "closed", "approved", "reason", nil, nil, nil, nil, ts},
			match: "ck_resolved_by_actor_kind",
		},
		{
			name:  "closed without resolved_at",
			args:  []any{"c11", ts, "approval", "unconfirmed_decision", "p1", "memory-1", nil, nil, "closed", "approved", "reason", "person", "person-1", nil, "device-1", nil},
			match: "ck_resolved_at",
		},
		{
			name:  "open with resolution",
			args:  []any{"c12", ts, "approval", "unconfirmed_decision", "p1", "memory-1", nil, nil, "open", "approved", nil, nil, nil, nil, nil, nil},
			match: "ck_resolution",
		},
		{
			name:  "person resolver without person_id",
			args:  []any{"c13", ts, "approval", "unconfirmed_decision", "p1", "memory-1", nil, nil, "closed", "approved", "reason", "person", nil, nil, "device-1", ts},
			match: "ck_resolved_by_person_id",
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
				raw := tx.(*msTx)
				sqlTx, err := raw.begin()
				if err != nil {
					return err
				}
				_, err = sqlTx.ExecContext(ctx, insert, tc.args...)
				return err
			})
			if err == nil {
				t.Fatalf("raw insert succeeded; the database does not enforce %s", tc.name)
			}
			if !strings.Contains(err.Error(), tc.match) {
				t.Errorf("constraint failure = %v, want it to name %s", err, tc.match)
			}
		})
	}

	// memory_deleted needs no reason and may clear the case load.
	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		raw := tx.(*msTx)
		sqlTx, err := raw.begin()
		if err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, insert,
			"c14", ts, "approval", "unconfirmed_decision", "p1", "memory-1", nil, nil,
			"closed", "memory_deleted", nil, "person", "person-1", nil, "device-1", ts)
		return err
	})
	if err != nil {
		t.Fatalf("memory_deleted closure insert = %v, want allowed", err)
	}

	// A case is never deleted, not even inside the authorised deletion window.
	err = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		raw := tx.(*msTx)
		sqlTx, err := raw.begin()
		if err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx, "INSERT INTO metadata(key, value) VALUES(?, ?)",
			deletionAuthorizationKey, deletionAuthorizationValue); err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, "DELETE FROM pending_cases WHERE id = 'c14'")
		return err
	})
	if err == nil || !strings.Contains(err.Error(), "immutable: pending_cases") {
		t.Errorf("delete pending_cases = %v, want an unconditional immutability refusal", err)
	}
	var count int
	if err := store.write.QueryRowContext(context.Background(),
		"SELECT count(*) FROM pending_cases WHERE id = 'c14'").Scan(&count); err != nil {
		t.Fatalf("count case: %v", err)
	}
	if count != 1 {
		t.Errorf("case rows after refused delete = %d, want 1", count)
	}
}

// A project-scoped read never returns another project's case, relation or
// evidence; a case that belongs to no project is invisible to a project read.
func TestCasesRelationsAndEvidenceNeverLeakAcrossProjects(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeDecision,
		domain.StatusActive, domain.DecisionPending, at)
	seedProjectMemory(t, store, "p2", "memory-2", domain.MemoryTypeDecision,
		domain.StatusActive, domain.DecisionPending, at)

	first := newApprovalCase("memory-1", "p1", at)
	second := newApprovalCase("memory-2", "p2", at)
	second.ID = "case-approval-2"
	second.ProposedForMemoryID = "memory-2"
	globalCase := newApprovalCase("memory-1", "", at)
	globalCase.ID = "case-global"
	globalCase.CauseCode = domain.CaseCauseGlobalScope
	globalCase.ProposedForMemoryID = ""
	globalCase.ProposedForVersion = 0
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.InsertCase(ctx, first); err != nil {
			return err
		}
		if err := tx.InsertCase(ctx, second); err != nil {
			return err
		}
		return tx.InsertCase(ctx, globalCase)
	})

	var listed []port.CaseRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		listed, err = tx.ListOpenCases(ctx, "p1", "")
		return err
	})
	if len(listed) != 1 || listed[0].ID != first.ID {
		t.Errorf("ListOpenCases(p1) = %+v, want only p1's case", listed)
	}

	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.GetCase(ctx, second.ID, "p1")
		return err
	})
	wantCode(t, err, domain.CodeNotFound, "case_id")
	err = store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.FindOpenCaseByCause(ctx, "p1", domain.CaseCauseUnconfirmedDecision, "memory-2")
		return err
	})
	wantCode(t, err, domain.CodeNotFound, "")
	err = store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.GetCase(ctx, globalCase.ID, "p1")
		return err
	})
	wantCode(t, err, domain.CodeNotFound, "case_id")

	// Relations: one inside p1, one inside p2.
	rel1 := port.RelationRecord{
		ID: "relation-1", Version: 1, Actor: actorAgent(), CreatedAt: at,
		RelationType: domain.RelationTypeRelatesTo, FromMemoryID: "memory-1", ToMemoryID: "memory-1",
	}
	rel1.RelationType = domain.RelationTypeRelatesTo
	rel1.ToMemoryID = "memory-1"
	// Use a second memory in p1 for a valid relation.
	seedProjectMemory(t, store, "p1", "memory-3", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)
	rel1.ToMemoryID = "memory-3"
	rel2 := port.RelationRecord{
		ID: "relation-2", Version: 1, Actor: actorAgent(), CreatedAt: at,
		RelationType: domain.RelationTypeRelatesTo, FromMemoryID: "memory-2", ToMemoryID: "memory-2",
	}
	// A self relation is refused, so give p2 a second memory.
	seedProjectMemory(t, store, "p2", "memory-4", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)
	rel2.ToMemoryID = "memory-4"
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.InsertRelation(ctx, rel1); err != nil {
			return err
		}
		return tx.InsertRelation(ctx, rel2)
	})
	var relations []port.RelationRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		relations, err = tx.ListRelations(ctx, "memory-1", "p1")
		return err
	})
	if len(relations) != 1 || relations[0].ID != rel1.ID {
		t.Errorf("ListRelations(p1) = %+v, want only p1's relation", relations)
	}
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		relations, err = tx.ListRelations(ctx, "memory-2", "p1")
		return err
	})
	if len(relations) != 0 {
		t.Errorf("ListRelations(p1, memory of p2) = %+v, want nothing", relations)
	}

	// Evidence: one per memory.
	evidence1 := port.EvidenceRecord{
		ID: "evidence-1", Version: 1, Actor: actorAgent(), CreatedAt: at,
		MemoryID: "memory-1", AddedAtVersion: 1,
		Kind: domain.EvidenceReport, Origin: domain.EvidenceOriginAgent, Excerpt: "a report",
	}
	evidence2 := evidence1
	evidence2.ID = "evidence-2"
	evidence2.MemoryID = "memory-2"
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.InsertEvidence(ctx, evidence1); err != nil {
			return err
		}
		return tx.InsertEvidence(ctx, evidence2)
	})
	var evidence []port.EvidenceRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		evidence, err = tx.ListEvidence(ctx, "memory-1", "p1")
		return err
	})
	if len(evidence) != 1 || evidence[0].ID != evidence1.ID {
		t.Errorf("ListEvidence(p1) = %+v, want only p1's evidence", evidence)
	}
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		evidence, err = tx.ListEvidence(ctx, "memory-2", "p1")
		return err
	})
	if len(evidence) != 0 {
		t.Errorf("ListEvidence(p1, memory of p2) = %+v, want nothing", evidence)
	}
}

func TestRelationInsertListAndConstraints(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)
	seedProjectMemory(t, store, "p1", "memory-2", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)

	relates := port.RelationRecord{
		ID: "rel-1", Version: 1, Actor: actorAgent(), CreatedAt: at,
		RelationType: domain.RelationTypeRelatesTo, FromMemoryID: "memory-1", ToMemoryID: "memory-2",
	}
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertRelation(ctx, relates)
	})

	contradicts := port.RelationRecord{
		ID: "rel-2", Version: 1, Actor: actorAgent(), CreatedAt: at.Add(time.Second),
		RelationType: domain.RelationTypeContradicts, FromMemoryID: "memory-2", ToMemoryID: "memory-1",
		Reason: "they disagree",
	}
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.InsertRelation(ctx, contradicts); err != nil {
			return err
		}
		return tx.InsertCase(ctx, newContradictionCase("case-contra-1", "p1", "memory-1", "memory-2", at))
	})

	// A second contradicts for the same unordered pair while the case is open
	// is refused, also in reverse order, and nothing is written.
	again := contradicts
	again.ID = "rel-3"
	again.FromMemoryID, again.ToMemoryID = "memory-1", "memory-2"
	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertRelation(ctx, again)
	})
	wantCode(t, err, domain.CodeInvalidInput, "relation_type")
	var count int
	if err := store.write.QueryRowContext(context.Background(),
		"SELECT count(*) FROM relations").Scan(&count); err != nil {
		t.Fatalf("count relations: %v", err)
	}
	if count != 2 {
		t.Errorf("relations after refused duplicate = %d, want 2", count)
	}

	// Validation refusals name the field and write nothing.
	cases := []struct {
		name      string
		record    port.RelationRecord
		wantCode  domain.Code
		wantField string
	}{
		{
			name: "contradicts without reason",
			record: port.RelationRecord{
				ID: "rel-4", Version: 1, Actor: actorAgent(), CreatedAt: at,
				RelationType: domain.RelationTypeContradicts, FromMemoryID: "memory-1", ToMemoryID: "memory-2",
			},
			wantCode: domain.CodeInvalidInput, wantField: "reason",
		},
		{
			name: "same memory on both sides",
			record: port.RelationRecord{
				ID: "rel-5", Version: 1, Actor: actorAgent(), CreatedAt: at,
				RelationType: domain.RelationTypeRelatesTo, FromMemoryID: "memory-1", ToMemoryID: "memory-1",
			},
			wantCode: domain.CodeInvalidInput, wantField: "to_memory_id",
		},
		{
			name: "missing memory",
			record: port.RelationRecord{
				ID: "rel-6", Version: 1, Actor: actorAgent(), CreatedAt: at,
				RelationType: domain.RelationTypeRelatesTo, FromMemoryID: "missing", ToMemoryID: "memory-2",
			},
			wantCode: domain.CodeNotFound, wantField: "",
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
				return tx.InsertRelation(ctx, tc.record)
			})
			wantCode(t, err, tc.wantCode, tc.wantField)
		})
	}

	// The database enforces the same rules for a raw insert.
	rawInsert := `INSERT INTO relations (id, version, actor_kind, agent_id, device_id, created_at,
		relation_type, from_memory_id, to_memory_id, reason)
		VALUES (?, 1, 'agent', 'agent-1', 'device-1', ?, ?, ?, ?, ?)`
	for _, tc := range []struct {
		name  string
		args  []any
		match string
	}{
		{"from equals to", []any{"r-a", "2026-01-02T03:04:05.000000000Z", "relates_to", "memory-1", "memory-1", nil}, "ck_to_memory_id"},
		{"contradicts without reason", []any{"r-b", "2026-01-02T03:04:05.000000000Z", "contradicts", "memory-1", "memory-2", nil}, "constraint: relation_type"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
				raw := tx.(*msTx)
				sqlTx, err := raw.begin()
				if err != nil {
					return err
				}
				_, err = sqlTx.ExecContext(ctx, rawInsert, tc.args...)
				return err
			})
			if err == nil || !strings.Contains(err.Error(), tc.match) {
				t.Errorf("raw relation insert = %v, want constraint %s", err, tc.match)
			}
		})
	}

	// The list is ordered by creation time and id.
	var listed []port.RelationRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		listed, err = tx.ListRelations(ctx, "memory-1", "p1")
		return err
	})
	if len(listed) != 2 || listed[0].ID != relates.ID || listed[1].ID != contradicts.ID {
		t.Errorf("ListRelations = %+v, want rel-1 then rel-2", listed)
	}
	if listed[1].Reason != "they disagree" || listed[1].RelationType != domain.RelationTypeContradicts {
		t.Errorf("stored contradiction = %+v", listed[1])
	}
}

func TestEvidenceInsertListAndConstraints(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)
	exitCode := 0
	captured := at
	report := port.EvidenceRecord{
		ID: "ev-1", Version: 1, Actor: actorAgent(), CreatedAt: at,
		MemoryID: "memory-1", AddedAtVersion: 1,
		Kind: domain.EvidenceReport, Origin: domain.EvidenceOriginAgent, Excerpt: "the report",
	}
	command := port.EvidenceRecord{
		ID: "ev-2", Version: 1, Actor: actorPerson(), CreatedAt: at.Add(time.Second),
		MemoryID: "memory-1", AddedAtVersion: 1,
		Kind: domain.EvidenceCommandResult, Origin: domain.EvidenceOriginTrustedClient,
		Command: "go test ./...", ExitCode: &exitCode, Commit: "abc123", CapturedAt: &captured,
	}
	urlEvidence := port.EvidenceRecord{
		ID: "ev-3", Version: 1, Actor: actorAgent(), CreatedAt: at.Add(2 * time.Second),
		MemoryID: "memory-1", AddedAtVersion: 1,
		Kind: domain.EvidenceURL, Origin: domain.EvidenceOriginAgent,
		URL: "https://example.invalid/docs", SourceName: "go", SourceVersion: "1.27", RetrievedAt: &captured,
	}
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		for _, record := range []port.EvidenceRecord{report, command, urlEvidence} {
			if err := tx.InsertEvidence(ctx, record); err != nil {
				return err
			}
		}
		return nil
	})

	var listed []port.EvidenceRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		listed, err = tx.ListEvidence(ctx, "memory-1", "p1")
		return err
	})
	if len(listed) != 3 {
		t.Fatalf("ListEvidence = %d rows, want 3", len(listed))
	}
	if listed[0].ID != report.ID || listed[1].ID != command.ID || listed[2].ID != urlEvidence.ID {
		t.Errorf("ListEvidence order = %q, %q, %q", listed[0].ID, listed[1].ID, listed[2].ID)
	}
	if listed[0].Excerpt != "the report" || listed[0].Origin != domain.EvidenceOriginAgent {
		t.Errorf("report evidence = %+v", listed[0])
	}
	gotCommand := listed[1]
	if gotCommand.Command != "go test ./..." || gotCommand.ExitCode == nil || *gotCommand.ExitCode != 0 ||
		gotCommand.Commit != "abc123" || gotCommand.CapturedAt == nil {
		t.Errorf("command evidence = %+v", gotCommand)
	}
	assertTime(t, "captured_at", *gotCommand.CapturedAt, captured)
	gotURL := listed[2]
	if gotURL.URL != "https://example.invalid/docs" || gotURL.SourceName != "go" ||
		gotURL.SourceVersion != "1.27" || gotURL.RetrievedAt == nil {
		t.Errorf("url evidence = %+v", gotURL)
	}

	cases := []struct {
		name      string
		record    port.EvidenceRecord
		wantCode  domain.Code
		wantField string
	}{
		{
			name: "command_result without command",
			record: port.EvidenceRecord{
				ID: "ev-4", Version: 1, Actor: actorPerson(), CreatedAt: at,
				MemoryID: "memory-1", AddedAtVersion: 1,
				Kind: domain.EvidenceCommandResult, Origin: domain.EvidenceOriginTrustedClient,
				ExitCode: &exitCode, Commit: "abc", CapturedAt: &captured,
			},
			wantCode: domain.CodeInvalidInput, wantField: "command",
		},
		{
			name: "command_result with agent origin",
			record: port.EvidenceRecord{
				ID: "ev-5", Version: 1, Actor: actorAgent(), CreatedAt: at,
				MemoryID: "memory-1", AddedAtVersion: 1,
				Kind: domain.EvidenceCommandResult, Origin: domain.EvidenceOriginAgent,
				Command: "ls", ExitCode: &exitCode, Commit: "abc", CapturedAt: &captured,
			},
			wantCode: domain.CodeInvalidInput, wantField: "origin",
		},
		{
			name: "file_excerpt without fingerprint",
			record: port.EvidenceRecord{
				ID: "ev-6", Version: 1, Actor: actorAgent(), CreatedAt: at,
				MemoryID: "memory-1", AddedAtVersion: 1,
				Kind: domain.EvidenceFileExcerpt, Origin: domain.EvidenceOriginAgent,
				FilePath: "/work/a.go", Commit: "abc", Excerpt: "func f() {}",
			},
			wantCode: domain.CodeInvalidInput, wantField: "fingerprint",
		},
		{
			name: "missing memory",
			record: port.EvidenceRecord{
				ID: "ev-7", Version: 1, Actor: actorAgent(), CreatedAt: at,
				MemoryID: "missing", AddedAtVersion: 1,
				Kind: domain.EvidenceReport, Origin: domain.EvidenceOriginAgent, Excerpt: "report",
			},
			wantCode: domain.CodeNotFound, wantField: "",
		},
		{
			name: "missing version",
			record: port.EvidenceRecord{
				ID: "ev-8", Version: 1, Actor: actorAgent(), CreatedAt: at,
				MemoryID: "memory-1", AddedAtVersion: 4,
				Kind: domain.EvidenceReport, Origin: domain.EvidenceOriginAgent, Excerpt: "report",
			},
			wantCode: domain.CodeNotFound, wantField: "",
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
				return tx.InsertEvidence(ctx, tc.record)
			})
			wantCode(t, err, tc.wantCode, tc.wantField)
		})
	}

	// The database enforces origin by kind and the required fields of the
	// verifiable kinds.
	rawInsert := `INSERT INTO evidence (id, version, actor_kind, agent_id, device_id, created_at,
		memory_id, added_at_version, kind, origin, command, exit_code, "commit", captured_at)
		VALUES (?, 1, 'agent', 'agent-1', 'device-1', ?, 'memory-1', 1, ?, ?, ?, ?, ?, ?)`
	for _, tc := range []struct {
		name  string
		args  []any
		match string
	}{
		{"command_result from agent", []any{"e-a", "2026-01-02T03:04:05.000000000Z", "command_result", "agent", "ls", 0, "abc", "2026-01-02T03:04:05.000000000Z"}, "ck_origin"},
		{"command_result without exit_code", []any{"e-b", "2026-01-02T03:04:05.000000000Z", "command_result", "trusted_client", "ls", nil, "abc", "2026-01-02T03:04:05.000000000Z"}, "ck_exit_code"},
		{"unknown kind", []any{"e-c", "2026-01-02T03:04:05.000000000Z", "log", "agent", nil, nil, nil, nil}, "ck_kind"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
				raw := tx.(*msTx)
				sqlTx, err := raw.begin()
				if err != nil {
					return err
				}
				_, err = sqlTx.ExecContext(ctx, rawInsert, tc.args...)
				return err
			})
			if err == nil || !strings.Contains(err.Error(), tc.match) {
				t.Errorf("raw evidence insert = %v, want constraint %s", err, tc.match)
			}
		})
	}
}

// E5 deletes the evidence and relations of a memory inside its authorised
// window; an ordinary DELETE is refused.
func TestEvidenceAndRelationsDeletionIsGuarded(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)
	seedProjectMemory(t, store, "p1", "memory-2", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.InsertEvidence(ctx, port.EvidenceRecord{
			ID: "ev-1", Version: 1, Actor: actorAgent(), CreatedAt: at,
			MemoryID: "memory-1", AddedAtVersion: 1,
			Kind: domain.EvidenceReport, Origin: domain.EvidenceOriginAgent, Excerpt: "report",
		}); err != nil {
			return err
		}
		return tx.InsertRelation(ctx, port.RelationRecord{
			ID: "rel-1", Version: 1, Actor: actorAgent(), CreatedAt: at,
			RelationType: domain.RelationTypeRelatesTo, FromMemoryID: "memory-1", ToMemoryID: "memory-2",
		})
	})

	for _, statement := range []string{"DELETE FROM evidence WHERE id = 'ev-1'", "DELETE FROM relations WHERE id = 'rel-1'"} {
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			raw := tx.(*msTx)
			sqlTx, err := raw.begin()
			if err != nil {
				return err
			}
			_, err = sqlTx.ExecContext(ctx, statement)
			return err
		})
		if err == nil || !strings.Contains(err.Error(), "immutable:") {
			t.Errorf("%s = %v, want an immutability refusal", statement, err)
		}
	}

	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		raw := tx.(*msTx)
		sqlTx, err := raw.begin()
		if err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx, "INSERT INTO metadata(key, value) VALUES(?, ?)",
			deletionAuthorizationKey, deletionAuthorizationValue); err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx, "DELETE FROM evidence WHERE id = 'ev-1'"); err != nil {
			return err
		}
		if _, err := sqlTx.ExecContext(ctx, "DELETE FROM relations WHERE id = 'rel-1'"); err != nil {
			return err
		}
		_, err = sqlTx.ExecContext(ctx, "DELETE FROM metadata WHERE key = ?", deletionAuthorizationKey)
		return err
	})
	if err != nil {
		t.Fatalf("authorised deletion of evidence and relations = %v, want success", err)
	}
	for _, table := range []string{"evidence", "relations"} {
		var count int
		if err := store.write.QueryRowContext(context.Background(), "SELECT count(*) FROM "+table).Scan(&count); err != nil {
			t.Fatalf("count %s: %v", table, err)
		}
		if count != 0 {
			t.Errorf("rows in %s after authorised deletion = %d, want 0", table, count)
		}
	}
}

func TestVersionConfirmationIsExactAndOnlyForVersionActions(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeDecision,
		domain.StatusActive, domain.DecisionPending, at)
	seedProjectMemory(t, store, "p1", "memory-2", domain.MemoryTypeDecision,
		domain.StatusActive, domain.DecisionPending, at)

	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.PutConfirmation(ctx, port.ConfirmationRecord{
			ID: "conf-1", Version: 1, MemoryID: "memory-1", MemoryVersion: 1,
			Action: port.ActionApproveDecision, PersonID: "person-1", DeviceID: "device-1",
			CapturedAt: at, CreatedAt: at,
		}); err != nil {
			return err
		}
		// A confirmation that does not confirm a memory version.
		if err := tx.PutConfirmation(ctx, port.ConfirmationRecord{
			ID: "conf-2", Version: 1, ProjectID: "p1", LocationID: "p1-loc",
			Action: port.ActionConfirmProjectLink, PersonID: "person-1", DeviceID: "device-1",
			CapturedAt: at, CreatedAt: at,
		}); err != nil {
			return err
		}
		// A resolve action naming the version is not a content confirmation.
		return tx.PutConfirmation(ctx, port.ConfirmationRecord{
			ID: "conf-3", Version: 1, MemoryID: "memory-2", MemoryVersion: 1,
			Action: port.ActionResolve, PersonID: "person-1", DeviceID: "device-1",
			CapturedAt: at, CreatedAt: at,
		})
	})

	cases := []struct {
		memoryID domain.ID
		version  int
		want     bool
	}{
		{"memory-1", 1, true},
		{"memory-1", 2, false},
		{"memory-2", 1, false},
		{"missing", 1, false},
	}
	for _, tc := range cases {
		var got bool
		inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
			var err error
			got, err = tx.VersionConfirmed(ctx, tc.memoryID, tc.version)
			return err
		})
		if got != tc.want {
			t.Errorf("VersionConfirmed(%q, %d) = %v, want %v", tc.memoryID, tc.version, got, tc.want)
		}
	}
}

// The v2->v3 migration opens one approval/unconfirmed_decision case for each
// active decision with a pending confirmation, on its current version
// (D-E3-1). Preliminary decisions, confirmed or declined ones and non-decisions
// get none; every stored row survives.
func TestSchemaMigratesFromV2ToV3AndOpensPendingDecisionCases(t *testing.T) {
	path := filepath.Join(t.TempDir(), "mnemora.db")
	buildV2File(t, path)

	clockAt := time.Date(2026, 2, 3, 4, 5, 6, 7, time.UTC)
	ids := &seqCaseIDs{}
	store := openStoreAt(t, path, Options{BusyTimeout: testOptions().BusyTimeout, Clock: fixedClock(clockAt), IDs: ids})

	var version string
	if err := store.write.QueryRowContext(context.Background(),
		"SELECT value FROM metadata WHERE key = 'schema_version'").Scan(&version); err != nil {
		t.Fatalf("read schema_version: %v", err)
	}
	if version != fmt.Sprint(SchemaVersion) {
		t.Errorf("schema_version after migration = %q, want %d", version, SchemaVersion)
	}

	// Every v2 row survives: memories, versions, the search index and the
	// normalised content.
	for _, want := range []struct {
		table string
		count int
	}{
		{"projects", 1}, {"memories", 5}, {"memory_versions", 6},
		{"memory_search", 6}, {"pending_cases", 2},
	} {
		var got int
		if err := store.write.QueryRowContext(context.Background(),
			"SELECT count(*) FROM "+want.table).Scan(&got); err != nil {
			t.Fatalf("count %s: %v", want.table, err)
		}
		if got != want.count {
			t.Errorf("rows in %s after migration = %d, want %d", want.table, got, want.count)
		}
	}
	var normalized string
	if err := store.write.QueryRowContext(context.Background(),
		"SELECT normalized_content FROM memory_versions WHERE id = 'decision-active-v1'").Scan(&normalized); err != nil {
		t.Fatalf("read normalized_content: %v", err)
	}
	if normalized != "decidimos usar sqlite." {
		t.Errorf("normalized_content after migration = %q", normalized)
	}

	// The two active pending decisions opened one case each, on their current
	// version, with proposed_for_memory_id and proposed_for_version, no reason
	// and no case load, stamped by the injected clock and generator.
	var cases []port.CaseRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		cases, err = tx.ListOpenCases(ctx, "", "")
		return err
	})
	if len(cases) != 2 {
		t.Fatalf("open cases after migration = %d, want 2", len(cases))
	}
	byMemory := map[domain.ID]port.CaseRecord{}
	for _, c := range cases {
		byMemory[c.MemoryID] = c
	}
	for _, tc := range []struct {
		memoryID domain.ID
		version  int
	}{
		{"decision-active", 2},
		{"decision-global", 1},
	} {
		c, ok := byMemory[tc.memoryID]
		if !ok {
			t.Errorf("no case opened for %s", tc.memoryID)
			continue
		}
		if c.Kind != domain.CaseKindApproval || c.CauseCode != domain.CaseCauseUnconfirmedDecision {
			t.Errorf("case for %s = %s/%s, want approval/unconfirmed_decision", tc.memoryID, c.Kind, c.CauseCode)
		}
		if c.Status != domain.CaseStatusOpen {
			t.Errorf("case for %s status = %q, want open", tc.memoryID, c.Status)
		}
		if c.ProposedForMemoryID != tc.memoryID || c.ProposedForVersion != tc.version {
			t.Errorf("case for %s proposed for = %q/%d, want %q/%d", tc.memoryID,
				c.ProposedForMemoryID, c.ProposedForVersion, tc.memoryID, tc.version)
		}
		if c.MemoryID != tc.memoryID {
			t.Errorf("case for %s memory_id = %q, want the decision", tc.memoryID, c.MemoryID)
		}
		if c.Reason != "" || c.ProposedChange != "" || len(c.ProposedFields) != 0 || len(c.MissingFields) != 0 {
			t.Errorf("migrated case for %s carries an unexpected load: %+v", tc.memoryID, c)
		}
		if c.Actor.Kind != domain.ActorMnemora {
			t.Errorf("migrated case actor = %q, want mnemora", c.Actor.Kind)
		}
		if !strings.HasPrefix(string(c.ID), "01900000-0000-7000-8000-") {
			t.Errorf("migrated case id = %q, want the injected generator's id", c.ID)
		}
		assertTime(t, "migrated case created_at", c.CreatedAt, clockAt)
	}
	// The project of each case follows the memory: the project decision has
	// p1, the global decision has no project.
	if got := byMemory["decision-active"].ProjectID; got != "p1" {
		t.Errorf("project case project_id = %q, want p1", got)
	}
	if got := byMemory["decision-global"].ProjectID; got != "" {
		t.Errorf("global decision case project_id = %q, want empty", got)
	}

	// Reopening must not duplicate the cases.
	if err := store.Close(); err != nil {
		t.Fatalf("close: %v", err)
	}
	reopened := openStoreAt(t, path, Options{BusyTimeout: testOptions().BusyTimeout, Clock: fixedClock(clockAt), IDs: &seqCaseIDs{}})
	var caseCount int
	if err := reopened.write.QueryRowContext(context.Background(),
		"SELECT count(*) FROM pending_cases").Scan(&caseCount); err != nil {
		t.Fatalf("count cases after reopen: %v", err)
	}
	if caseCount != 2 {
		t.Errorf("cases after reopening = %d, want 2", caseCount)
	}
}

// The same migration also runs from a real v1 file, through v2: the E2 index
// and the E3 cases are both created in the single transaction and the v1 rows
// survive.
func TestSchemaMigratesFromV1ToV3ThroughV2(t *testing.T) {
	path := filepath.Join(t.TempDir(), "mnemora.db")
	buildV1File(t, path)

	clockAt := time.Date(2026, 2, 3, 4, 5, 6, 7, time.UTC)
	store := openStoreAt(t, path, Options{BusyTimeout: testOptions().BusyTimeout, Clock: fixedClock(clockAt), IDs: &seqCaseIDs{}})

	var version string
	if err := store.write.QueryRowContext(context.Background(),
		"SELECT value FROM metadata WHERE key = 'schema_version'").Scan(&version); err != nil {
		t.Fatalf("read schema_version: %v", err)
	}
	if version != fmt.Sprint(SchemaVersion) {
		t.Errorf("schema_version after migration = %q, want %d", version, SchemaVersion)
	}
	var memories, versions, cases, indexed int
	for _, q := range []struct {
		query string
		out   *int
	}{
		{"SELECT count(*) FROM memories", &memories},
		{"SELECT count(*) FROM memory_versions", &versions},
		{"SELECT count(*) FROM pending_cases", &cases},
		{"SELECT count(*) FROM memory_search", &indexed},
	} {
		if err := store.write.QueryRowContext(context.Background(), q.query).Scan(q.out); err != nil {
			t.Fatalf("%s: %v", q.query, err)
		}
	}
	if memories != 2 || versions != 2 || cases != 1 || indexed != 2 {
		t.Errorf("counts after v1->v3 migration = memories %d, versions %d, cases %d, indexed %d; want 2, 2, 1, 2",
			memories, versions, cases, indexed)
	}
	var got port.CaseRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		cases, err := tx.ListOpenCases(ctx, "p1", domain.CaseKindApproval)
		if err != nil {
			return err
		}
		if len(cases) == 1 {
			got = cases[0]
		}
		return nil
	})
	if got.MemoryID != "decision-active" || got.CauseCode != domain.CaseCauseUnconfirmedDecision || got.ProposedForVersion != 1 {
		t.Errorf("v1 migrated case = %+v", got)
	}
}

// A failed v2->v3 migration leaves the file as it was: the conflict aborts the
// transaction, schema_version stays 2 and every v2 row is intact.
func TestFailedV3MigrationLeavesFileUnchanged(t *testing.T) {
	path := filepath.Join(t.TempDir(), "mnemora.db")
	buildV2File(t, path)
	raw := rawOpen(t, path, url.Values{"_pragma": {"busy_timeout(1000)"}})
	// A conflicting table makes CREATE TABLE pending_cases fail half way.
	execRaw(t, raw, "CREATE TABLE pending_cases (unexpected TEXT) STRICT")
	execRaw(t, raw, "INSERT INTO pending_cases(unexpected) VALUES('kept')")
	if err := raw.Close(); err != nil {
		t.Fatalf("close raw: %v", err)
	}

	if _, err := Open(context.Background(), path, Options{
		BusyTimeout: testOptions().BusyTimeout, Clock: fixedClock(fixedTime()), IDs: &seqCaseIDs{},
	}); err == nil {
		t.Fatal("Open succeeded over a conflicting v2 database")
	}

	check := rawOpen(t, path, url.Values{"mode": {"ro"}, "immutable": {"1"}, "_pragma": {"busy_timeout(1000)"}})
	var version string
	if err := check.QueryRow("SELECT value FROM metadata WHERE key = 'schema_version'").Scan(&version); err != nil {
		t.Fatalf("read schema_version after failed migration: %v", err)
	}
	if version != "2" {
		t.Errorf("schema_version after failed migration = %q, want 2", version)
	}
	var memories, kept, relations int
	if err := check.QueryRow("SELECT count(*) FROM memories").Scan(&memories); err != nil {
		t.Fatalf("count memories: %v", err)
	}
	if memories != 5 {
		t.Errorf("memories after failed migration = %d, want 5", memories)
	}
	if err := check.QueryRow("SELECT count(*) FROM pending_cases").Scan(&kept); err != nil {
		t.Fatalf("count pending_cases: %v", err)
	}
	if kept != 1 {
		t.Errorf("conflicting pending_cases rows = %d, want 1", kept)
	}
	if err := check.QueryRow("SELECT count(*) FROM sqlite_schema WHERE name = 'relations'").Scan(&relations); err != nil {
		t.Fatalf("count relations table: %v", err)
	}
	if relations != 0 {
		t.Error("a v3 table survived the failed migration")
	}
}

// buildV1File writes a real schema_version 1 file with two memories: an active
// decision with a pending confirmation and a semantic memory.
func buildV1File(t *testing.T, path string) {
	t.Helper()
	raw := rawOpen(t, path, url.Values{"_pragma": {"busy_timeout(1000)"}})
	for _, statement := range schemaV1 {
		execRaw(t, raw, statement)
	}
	execRaw(t, raw, fmt.Sprintf("PRAGMA application_id = %d", applicationID))
	execRaw(t, raw, "INSERT INTO metadata(key, value) VALUES('schema_version', '1')")
	execRaw(t, raw, `INSERT INTO projects(id, version, created_at, updated_at)
		VALUES('p1', 1, '2026-01-02T03:04:05.000000000Z', '2026-01-02T03:04:05.000000000Z')`)
	execRaw(t, raw, `INSERT INTO memories(id, version, project_id, scope, memory_type, status,
		current_version, authority, decision_confirmation, proposal_state,
		valid_from, updated_at)
		VALUES('decision-active', 1, 'p1', 'project', 'decision', 'active', 1,
			'agent_declared', 'pending', 'none',
			'2026-01-02T03:04:05.000000000Z', '2026-01-02T03:04:05.000000000Z')`)
	execRaw(t, raw, `INSERT INTO memory_versions(id, version, actor_kind, agent_id, device_id, created_at,
		memory_id, version_number, content, source, memory_type, provenance_level,
		epistemic_status, retrieval_cue, relevance, valid_from)
		VALUES('decision-active-v1', 1, 'agent', 'agent-1', 'device-1', '2026-01-02T03:04:05.000000000Z',
			'decision-active', 1, 'Decidimos usar SQLite.', 'agent', 'decision', 'declared',
			'observation', 'motor', 'relevance', '2026-01-02T03:04:05.000000000Z')`)
	execRaw(t, raw, `INSERT INTO memories(id, version, project_id, scope, memory_type, status,
		current_version, authority, decision_confirmation, proposal_state,
		valid_from, updated_at)
		VALUES('note-1', 1, 'p1', 'project', 'semantic', 'active', 1,
			'agent_declared', 'not_applicable', 'none',
			'2026-01-02T03:04:05.000000000Z', '2026-01-02T03:04:05.000000000Z')`)
	execRaw(t, raw, `INSERT INTO memory_versions(id, version, actor_kind, agent_id, device_id, created_at,
		memory_id, version_number, content, source, memory_type, provenance_level,
		epistemic_status, retrieval_cue, relevance, valid_from)
		VALUES('note-1-v1', 1, 'agent', 'agent-1', 'device-1', '2026-01-02T03:04:05.000000000Z',
			'note-1', 1, 'El motor es SQLite.', 'agent', 'semantic', 'declared',
			'observation', 'motor', 'relevance', '2026-01-02T03:04:05.000000000Z')`)
	if err := raw.Close(); err != nil {
		t.Fatalf("close v1 file: %v", err)
	}
}

// buildV2File writes a real schema_version 2 file with data left by E2:
// projects, memories with two versions for the active decision (current
// version 2), a preliminary decision, a confirmed decision, a declined
// decision and a semantic memory, plus the normalised content and full-text
// index rows E2 filled.
func buildV2File(t *testing.T, path string) {
	t.Helper()
	buildV1File(t, path)
	raw := rawOpen(t, path, url.Values{"_pragma": {"busy_timeout(1000)"}})
	execRaw(t, raw, "DROP TRIGGER memory_versions_immutable_update")
	for _, statement := range schemaV2 {
		gap := strings.Index(statement, " memory_versions_immutable_update")
		if gap > 0 && strings.HasPrefix(statement, "DROP TRIGGER ") {
			// The v1 file already carries the trigger; only the column, the
			// index and the text index of E2 need adding here.
			continue
		}
		execRaw(t, raw, statement)
	}
	execRaw(t, raw, "UPDATE metadata SET value = '2' WHERE key = 'schema_version'")

	// Give decision-active a second version (current_version 2) and add the
	// other memory cases.
	execRaw(t, raw, `UPDATE memories SET current_version = 2 WHERE id = 'decision-active'`)
	execRaw(t, raw, `INSERT INTO memory_versions(id, version, actor_kind, agent_id, device_id, created_at,
		memory_id, version_number, content, source, memory_type, provenance_level,
		epistemic_status, retrieval_cue, relevance, valid_from)
		VALUES('decision-active-v2', 1, 'agent', 'agent-1', 'device-1', '2026-01-03T03:04:05.000000000Z',
			'decision-active', 2, 'Decidimos usar SQLite y FTS5.', 'agent', 'decision', 'declared',
			'observation', 'motor', 'relevance', '2026-01-03T03:04:05.000000000Z')`)
	execRaw(t, raw, `INSERT INTO memories(id, version, project_id, scope, memory_type, status,
		current_version, authority, decision_confirmation, proposal_state,
		valid_from, updated_at)
		VALUES('decision-preliminary', 1, 'p1', 'project', 'decision', 'preliminary', 1,
			'agent_declared', 'pending', 'none',
			'2026-01-02T03:04:05.000000000Z', '2026-01-02T03:04:05.000000000Z')`)
	execRaw(t, raw, `INSERT INTO memory_versions(id, version, actor_kind, agent_id, device_id, created_at,
		memory_id, version_number, content, source, memory_type, provenance_level,
		epistemic_status, retrieval_cue, relevance, valid_from)
		VALUES('decision-preliminary-v1', 1, 'agent', 'agent-1', 'device-1', '2026-01-02T03:04:05.000000000Z',
			'decision-preliminary', 1, 'Decisión todavía incompleta.', 'agent', 'decision', 'declared',
			'observation', NULL, NULL, '2026-01-02T03:04:05.000000000Z')`)
	execRaw(t, raw, `INSERT INTO memories(id, version, project_id, scope, memory_type, status,
		current_version, authority, decision_confirmation, proposal_state,
		valid_from, updated_at)
		VALUES('decision-confirmed', 1, 'p1', 'project', 'decision', 'active', 1,
			'user_confirmed', 'confirmed', 'none',
			'2026-01-02T03:04:05.000000000Z', '2026-01-02T03:04:05.000000000Z')`)
	execRaw(t, raw, `INSERT INTO memory_versions(id, version, actor_kind, person_id, agent_id, device_id, created_at,
		memory_id, version_number, content, source, memory_type, provenance_level,
		epistemic_status, retrieval_cue, relevance, valid_from)
		VALUES('decision-confirmed-v1', 1, 'person', 'person-1', NULL, 'device-1', '2026-01-02T03:04:05.000000000Z',
			'decision-confirmed', 1, 'Decisión ya confirmada.', 'terminal', 'decision', 'declared',
			'observation', 'motor', 'relevance', '2026-01-02T03:04:05.000000000Z')`)
	execRaw(t, raw, `INSERT INTO memories(id, version, scope, memory_type, status,
		current_version, authority, decision_confirmation, proposal_state,
		valid_from, updated_at)
		VALUES('decision-global', 1, 'global', 'decision', 'active', 1,
			'agent_declared', 'pending', 'none',
			'2026-01-02T03:04:05.000000000Z', '2026-01-02T03:04:05.000000000Z')`)
	execRaw(t, raw, `INSERT INTO memory_versions(id, version, actor_kind, agent_id, device_id, created_at,
		memory_id, version_number, content, source, memory_type, provenance_level,
		epistemic_status, retrieval_cue, relevance, valid_from)
		VALUES('decision-global-v1', 1, 'agent', 'agent-1', 'device-1', '2026-01-02T03:04:05.000000000Z',
			'decision-global', 1, 'Decisión global pendiente.', 'agent', 'decision', 'declared',
			'observation', 'motor', 'relevance', '2026-01-02T03:04:05.000000000Z')`)

	// Fill the E2 derived columns and index exactly as E2 left them.
	rows, err := raw.Query(`SELECT id, memory_id, version_number, content, COALESCE(retrieval_cue, '') FROM memory_versions`)
	if err != nil {
		t.Fatalf("read v2 versions: %v", err)
	}
	type versionText struct {
		id, memoryID, content, cue string
		number                     int
	}
	var stored []versionText
	for rows.Next() {
		var v versionText
		if err := rows.Scan(&v.id, &v.memoryID, &v.number, &v.content, &v.cue); err != nil {
			rows.Close()
			t.Fatalf("scan v2 version: %v", err)
		}
		stored = append(stored, v)
	}
	rows.Close()
	for _, v := range stored {
		execRaw(t, raw, "UPDATE memory_versions SET normalized_content = ? WHERE id = ?",
			strings.ToLower(strings.TrimSpace(v.content)), v.id)
		execRaw(t, raw, `INSERT INTO memory_search(memory_id, version_number, content, retrieval_cue)
			VALUES (?, ?, ?, ?)`, v.memoryID, v.number, v.content, v.cue)
	}
	execRaw(t, raw, memoryVersionsImmutableUpdate)
	if err := raw.Close(); err != nil {
		t.Fatalf("close v2 file: %v", err)
	}
}

// A global memory is visible from any project, so its relations, evidence and
// cases are reached from a project too; another project's memory is never
// reached from a project that does not own it.
func TestGlobalMemoryRowsAreVisibleFromAnyProject(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)
	// A global memory with one version.
	memory := validGlobalMemory("global-1", at)
	version := mustVersion(t, validVersionInput("global-1", "global-1-v1", 1, actorAgent(), at))
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.PutMemory(ctx, memory); err != nil {
			return err
		}
		return tx.InsertVersion(ctx, version)
	})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertEvidence(ctx, port.EvidenceRecord{
			ID: "ev-global", Version: 1, Actor: actorAgent(), CreatedAt: at,
			MemoryID: "global-1", AddedAtVersion: 1,
			Kind: domain.EvidenceReport, Origin: domain.EvidenceOriginAgent, Excerpt: "report",
		})
	})
	var fromP1, fromP2, fromNoProject []port.EvidenceRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		if fromP1, err = tx.ListEvidence(ctx, "global-1", "p1"); err != nil {
			return err
		}
		if fromP2, err = tx.ListEvidence(ctx, "global-1", "p2"); err != nil {
			return err
		}
		fromNoProject, err = tx.ListEvidence(ctx, "global-1", "")
		return err
	})
	if len(fromP1) != 1 || len(fromP2) != 1 || len(fromNoProject) != 1 {
		t.Errorf("global evidence visible from p1/p2/none = %d/%d/%d, want 1/1/1",
			len(fromP1), len(fromP2), len(fromNoProject))
	}
	// p1's memory is not visible from p2 nor with no project filter.
	var p1Evidence []port.EvidenceRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		p1Evidence, err = tx.ListEvidence(ctx, "memory-1", "p2")
		return err
	})
	if len(p1Evidence) != 0 {
		t.Errorf("ListEvidence(p2, memory of p1) = %+v, want nothing", p1Evidence)
	}
}

func TestMissingCaseAndClosedCaseLookup(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeDecision,
		domain.StatusActive, domain.DecisionPending, at)
	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.GetCase(ctx, "missing", "")
		return err
	})
	wantCode(t, err, domain.CodeNotFound, "case_id")

	approval := newApprovalCase("memory-1", "p1", at)
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, approval)
	})
	// Invalid case records are refused before reaching the database.
	bad := approval
	bad.ID = "case-bad"
	bad.CauseCode = domain.CaseCauseDuplicate
	err = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, bad)
	})
	wantCode(t, err, domain.CodeInvalidInput, "cause_code")

	// ListOpenCases with an unknown kind is invalid input.
	err = store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.ListOpenCases(ctx, "p1", domain.CaseKind("bogus"))
		return err
	})
	wantCode(t, err, domain.CodeInvalidInput, "kind")

	// Closing an approval with a contradiction resolution is refused.
	err = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.CloseCase(ctx, port.CaseClosure{
			CaseID: approval.ID, Resolution: domain.CaseResolutionDissolved,
			ResolutionReason: "dissolved", Actor: actorPerson(), ResolvedAt: at.Add(time.Hour),
		})
		return err
	})
	wantCode(t, err, domain.CodeInvalidInput, "resolution")

	// CloseCase with missing fields is invalid input before touching the row.
	err = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.CloseCase(ctx, port.CaseClosure{
			CaseID: approval.ID, Resolution: domain.CaseResolutionApproved,
			Actor: actorPerson(), ResolvedAt: at.Add(time.Hour),
		})
		return err
	})
	wantCode(t, err, domain.CodeInvalidInput, "resolution_reason")
	err = store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.CloseCase(ctx, port.CaseClosure{
			CaseID: approval.ID, Resolution: domain.CaseResolutionApproved,
			ResolutionReason: "approved", Actor: actorPerson(),
		})
		return err
	})
	wantCode(t, err, domain.CodeInvalidInput, "resolved_at")

	// The case is still open and untouched.
	var got port.CaseRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.GetCase(ctx, approval.ID, "p1")
		return err
	})
	if got.Status != domain.CaseStatusOpen || got.Version != 1 {
		t.Errorf("case after refused closures = %+v", got)
	}
}

// Evidence with an absent optional value and a URL with only source_name
// round trips; the JSON list columns survive empty and non-empty.
func TestCaseFieldListsAndEvidenceOptionalsRoundTrip(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)

	load := newApprovalCase("memory-1", "p1", at)
	load.CauseCode = domain.CaseCauseGlobalScope
	load.ProposedForMemoryID = ""
	load.ProposedForVersion = 0
	load.Reason = "the user proposed a global scope"
	load.ProposedChange = "new content"
	load.ProposedFields = []string{"content", "scope"}
	load.MissingFields = []string{"relevance"}
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, load)
	})
	var got port.CaseRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.GetCase(ctx, load.ID, "p1")
		return err
	})
	if !reflect.DeepEqual(got.ProposedFields, []string{"content", "scope"}) ||
		!reflect.DeepEqual(got.MissingFields, []string{"relevance"}) {
		t.Errorf("case lists after round trip = %v / %v", got.ProposedFields, got.MissingFields)
	}
	if got.Reason != load.Reason || got.ProposedChange != load.ProposedChange {
		t.Errorf("case text after round trip = %q / %q", got.Reason, got.ProposedChange)
	}

	urlEvidence := port.EvidenceRecord{
		ID: "ev-url", Version: 1, Actor: actorAgent(), CreatedAt: at,
		MemoryID: "memory-1", AddedAtVersion: 1,
		Kind: domain.EvidenceURL, Origin: domain.EvidenceOriginAgent,
		URL: "https://example.invalid/ref", SourceName: "stdlib",
	}
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertEvidence(ctx, urlEvidence)
	})
	var evidence []port.EvidenceRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		evidence, err = tx.ListEvidence(ctx, "memory-1", "p1")
		return err
	})
	if len(evidence) != 1 || evidence[0].SourceName != "stdlib" ||
		evidence[0].SourceVersion != "" || evidence[0].RetrievedAt != nil {
		t.Errorf("url evidence optionals = %+v", evidence)
	}
}

// A claim about an error code that is still wrapped keeps the helpers honest.
var _ = errors.Is
