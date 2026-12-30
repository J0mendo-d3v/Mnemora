package sqlite

import (
	"context"
	"strings"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// Only the version bump of an open proposal passes the open-case trigger; any
// other update of an open case and any update of a closed case is refused.
func TestOpenCaseTriggerAndMoveVersion(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeDecision, domain.StatusActive, domain.DecisionPending, at)
	seedProjectMemory(t, store, "p1", "memory-2", domain.MemoryTypeSemantic, domain.StatusActive, domain.DecisionNotApplicable, at)
	approval := newApprovalCase("memory-1", "p1", at)
	contradiction := newContradictionCase("case-c", "p1", "memory-1", "memory-2", at.Add(time.Second))
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.InsertCase(ctx, approval); err != nil {
			return err
		}
		return tx.InsertCase(ctx, contradiction)
	})
	raw := func(q string, args ...any) error {
		return store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			sqlTx, err := tx.(*msTx).begin()
			if err != nil {
				return err
			}
			_, err = sqlTx.ExecContext(ctx, q, args...)
			return err
		})
	}
	move := func(id domain.ID, v int) (port.CaseRecord, error) {
		var out port.CaseRecord
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			var err error
			out, err = tx.MoveOpenCaseVersion(ctx, id, v)
			return err
		})
		return out, err
	}
	moved, err := move(approval.ID, 2)
	if err != nil || moved.ProposedForVersion != 2 || moved.Version != 2 || moved.Actor != approval.Actor {
		t.Errorf("moved case = %+v (err %v), want open at version 2 with identity unchanged", moved, err)
	}
	for _, q := range []string{
		"UPDATE pending_cases SET memory_id = 'memory-2' WHERE id = ?",
		"UPDATE pending_cases SET cause_code = 'global_scope' WHERE id = ?",
		"UPDATE pending_cases SET version = version + 1, proposed_for_version = 1 WHERE id = ?",
		"UPDATE pending_cases SET version = version + 1, proposed_for_version = 2 WHERE id = ?",
		"UPDATE pending_cases SET version = version + 1, proposed_for_version = 3, reason = 'x' WHERE id = ?",
		"UPDATE pending_cases SET version = version + 1, proposed_for_version = 3, proposed_for_memory_id = 'memory-2' WHERE id = ?",
	} {
		if err := raw(q, string(approval.ID)); err == nil || !strings.Contains(err.Error(), "immutable: pending_cases") {
			t.Errorf("%s = %v, want immutable: pending_cases", q, err)
		}
	}
	for _, tc := range []struct {
		id   domain.ID
		v    int
		code domain.Code
	}{
		{approval.ID, 2, domain.CodeInvalidInput}, {"missing", 2, domain.CodeNotFound}, {contradiction.ID, 2, domain.CodeInvalidInput},
	} {
		if _, err := move(tc.id, tc.v); !domain.IsCode(err, tc.code) {
			t.Errorf("move(%q,%d) = %v, want %s", tc.id, tc.v, err, tc.code)
		}
	}
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.CloseCase(ctx, port.CaseClosure{CaseID: approval.ID, Resolution: domain.CaseResolutionRejected, ResolutionReason: "no", Actor: actorPerson(), ResolvedAt: at.Add(time.Hour)})
		return err
	})
	if _, err := move(approval.ID, 3); !domain.IsCode(err, domain.CodeInvalidInput) {
		t.Errorf("move closed case = %v, want invalid_input", err)
	}
	if err := raw("UPDATE pending_cases SET proposed_for_version = 9 WHERE id = ?", string(approval.ID)); err == nil || !strings.Contains(err.Error(), "immutable: pending_cases") {
		t.Errorf("closed case update = %v, want immutable: pending_cases", err)
	}
}
