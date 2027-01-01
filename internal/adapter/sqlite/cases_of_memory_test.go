package sqlite

import (
	"context"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// CasesOfMemory returns every case of a memory, open and closed, as
// memory_id or as second_memory_id, in creation order; the other memory of a
// contradiction is not returned for the first one's query unless it is named.
func TestCasesOfMemoryReturnsCasesOfEitherSide(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeDecision,
		domain.StatusActive, domain.DecisionPending, at)
	seedProjectMemory(t, store, "p1", "memory-2", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)

	approval := newApprovalCase("memory-1", "p1", at)
	contradiction := newContradictionCase("case-contra-1", "p1", "memory-1", "memory-2", at.Add(time.Second))
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.InsertCase(ctx, approval); err != nil {
			return err
		}
		return tx.InsertCase(ctx, contradiction)
	})
	// Close the approval so the query is shown to return closed cases too.
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.CloseCase(ctx, port.CaseClosure{
			CaseID: approval.ID, Resolution: domain.CaseResolutionApproved,
			ResolutionReason: "the user approved the decision",
			Actor:            actorPerson(), ResolvedAt: at.Add(time.Hour),
		})
		return err
	})

	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		first, err := tx.CasesOfMemory(ctx, "memory-1")
		if err != nil {
			return err
		}
		if len(first) != 2 || first[0].ID != approval.ID || first[1].ID != contradiction.ID {
			t.Errorf("CasesOfMemory(memory-1) = %+v, want the approval and the contradiction in order", first)
		}
		if first[0].Status != domain.CaseStatusClosed || first[0].Resolution != domain.CaseResolutionApproved {
			t.Errorf("closed approval = %+v, want closed approved", first[0])
		}
		second, err := tx.CasesOfMemory(ctx, "memory-2")
		if err != nil {
			return err
		}
		if len(second) != 1 || second[0].ID != contradiction.ID {
			t.Errorf("CasesOfMemory(memory-2) = %+v, want only the contradiction it takes part in", second)
		}
		none, err := tx.CasesOfMemory(ctx, "memory-3")
		if err != nil {
			return err
		}
		if len(none) != 0 {
			t.Errorf("CasesOfMemory(unknown) = %+v, want an empty slice", none)
		}
		return nil
	})

	if err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		if _, err := tx.CasesOfMemory(ctx, ""); !domain.IsCode(err, domain.CodeInvalidInput) {
			t.Errorf("CasesOfMemory(empty) = %v, want invalid_input", err)
		}
		return nil
	}); err != nil {
		t.Fatalf("read tx: %v", err)
	}
}
