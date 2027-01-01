package sqlite

import (
	"context"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// AllRelationsOf returns every relation touching the memory, whatever project
// the other memory belongs to, unlike ListRelations which filters by project
// visibility.
func TestAllRelationsOfIgnoresProjectVisibility(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)
	seedProjectMemory(t, store, "p2", "memory-2", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)

	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertRelation(ctx, port.RelationRecord{
			ID: "rel-cross", Version: 1, Actor: actorAgent(), CreatedAt: at,
			RelationType: domain.RelationTypeRelatesTo,
			FromMemoryID: "memory-2", ToMemoryID: "memory-1",
		})
	})

	// ListRelations from the empty project sees only global memories, so the
	// cross-project relation is invisible to it.
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		visible, err := tx.ListRelations(ctx, "memory-1", "")
		if err != nil {
			return err
		}
		if len(visible) != 0 {
			t.Fatalf("ListRelations(empty project) = %+v, want none", visible)
		}
		return nil
	})

	var got []port.RelationRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.AllRelationsOf(ctx, "memory-1")
		return err
	})
	if len(got) != 1 || got[0].ID != "rel-cross" || got[0].ToMemoryID != "memory-1" {
		t.Fatalf("AllRelationsOf = %+v, want the cross-project relation", got)
	}

	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		none, err := tx.AllRelationsOf(ctx, "memory-3")
		if err != nil {
			return err
		}
		if len(none) != 0 {
			t.Errorf("AllRelationsOf(unknown) = %+v, want empty", none)
		}
		return nil
	})
}

// AllEvidenceIDsOf returns the ids of every evidence row of the memory whatever
// project visibility says, sorted by id.
func TestAllEvidenceIDsOfIgnoresProjectVisibility(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedProjectMemory(t, store, "p1", "memory-1", domain.MemoryTypeSemantic,
		domain.StatusActive, domain.DecisionNotApplicable, at)

	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		for _, id := range []domain.ID{"ev-b", "ev-a"} {
			if err := tx.InsertEvidence(ctx, port.EvidenceRecord{
				ID: id, Version: 1, Actor: actorAgent(), CreatedAt: at,
				MemoryID: "memory-1", AddedAtVersion: 1, Kind: domain.EvidenceReport,
				Origin: domain.EvidenceOriginAgent, Excerpt: "report",
			}); err != nil {
				return err
			}
		}
		return nil
	})

	// ListEvidence from the empty project sees only a global memory, so the
	// project memory's evidence is invisible to it.
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		visible, err := tx.ListEvidence(ctx, "memory-1", "")
		if err != nil {
			return err
		}
		if len(visible) != 0 {
			t.Fatalf("ListEvidence(empty project) = %+v, want none", visible)
		}
		return nil
	})

	var got []domain.ID
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.AllEvidenceIDsOf(ctx, "memory-1")
		return err
	})
	if len(got) != 2 || got[0] != "ev-a" || got[1] != "ev-b" {
		t.Fatalf("AllEvidenceIDsOf = %v, want [ev-a ev-b]", got)
	}

	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		none, err := tx.AllEvidenceIDsOf(ctx, "memory-2")
		if err != nil {
			return err
		}
		if len(none) != 0 {
			t.Errorf("AllEvidenceIDsOf(no evidence) = %v, want empty", none)
		}
		return nil
	})
}
