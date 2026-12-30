package app

import (
	"context"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// T148 review: missing and foreign memories answer the same not_found.
func TestT148LinkNotFoundIsIndistinguishable(t *testing.T) {
	h := newT5(t)
	own := h.saveSearch(t, "r148-own", "El motor de base de datos es SQLite.", h.folder(t, "one"))
	foreign := h.saveSearch(t, "r148-foreign", "El motor de base de datos no es SQLite.", h.folder(t, "two"))
	if own.ProjectID == foreign.ProjectID {
		t.Fatal("the two folders must resolve to two projects")
	}
	before := fullStoreCounts(t, h.dbPath)
	pairs := [][2]domain.ID{
		{"no-such-memory", own.MemoryID}, {foreign.MemoryID, own.MemoryID},
		{own.MemoryID, "no-such-memory"}, {own.MemoryID, foreign.MemoryID},
	}
	for i, pair := range pairs {
		_, err := h.agentLink(t, LinkRequest{
			IdempotencyKey: "r148-" + string(rune('a'+i)), FromMemoryID: pair[0], ToMemoryID: pair[1],
			RelationType: domain.RelationTypeRelatesTo,
		})
		requireCode(t, err, domain.CodeNotFound, "to_memory_id")
		if err.Error() != "not_found:to_memory_id" {
			t.Errorf("pair %d answer = %q, want not_found:to_memory_id", i, err.Error())
		}
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("a refused link changed the store: %v -> %v", before, after)
	}
}

// T148 review: get never lists a relation from another project.
func TestT148GetNeverListsAnotherProjectsRelation(t *testing.T) {
	h := newT5(t)
	own := h.saveSearch(t, "r148-get-own", "El motor de base de datos es SQLite.", h.folder(t, "one"))
	foreign := h.saveSearch(t, "r148-get-foreign", "El motor de base de datos no es SQLite.", h.folder(t, "two"))
	if own.ProjectID == foreign.ProjectID {
		t.Fatal("the two folders must resolve to two projects")
	}
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertRelation(ctx, port.RelationRecord{
			ID: "r148-cross-relation", Version: 1, Actor: agentActor(), CreatedAt: h.deps.Clock.Now().UTC(),
			RelationType: domain.RelationTypeRelatesTo, FromMemoryID: own.MemoryID, ToMemoryID: foreign.MemoryID,
		})
	}); err != nil {
		t.Fatalf("seed cross-project relation: %v", err)
	}
	for _, id := range []domain.ID{own.MemoryID, foreign.MemoryID} {
		if got := h.get(t, id); len(got.Relations) != 0 {
			t.Errorf("get(%q) Relations = %+v, want none", id, got.Relations)
		}
	}
}

// R3-001: a padded relationship type in save is trimmed like link.
func TestE3SaveRelationshipTypeIsTrimmedLikeLink(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	target := h.saveSearch(t, "r3-target", "El motor de base de datos es SQLite.", folder)
	secret := fakeSecrets()[port.SecretToken]
	before := fullStoreCounts(t, h.dbPath)
	empty := completeSave("r3-empty", "El motor de base de datos usa WAL.", folder)
	empty.Relationships = []RelationshipInput{{Type: " contradicts ", ToMemoryID: target.MemoryID}}
	_, err := h.agentSave(t, empty)
	requireCode(t, err, domain.CodeInvalidInput, "reason")
	onlySecret := empty
	onlySecret.IdempotencyKey = "r3-secret"
	onlySecret.Relationships = []RelationshipInput{{Type: " contradicts ", ToMemoryID: target.MemoryID, Reason: secret}}
	_, err = h.agentSave(t, onlySecret)
	requireCode(t, err, domain.CodeSecretRejected, "reason")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("refused padded save changed the store: %v -> %v", before, after)
	}
	masked := completeSave("r3-masked", "El motor de base de datos usa WAL.", folder)
	masked.Relationships = []RelationshipInput{
		{Type: " contradicts ", ToMemoryID: target.MemoryID, Reason: "motivo con password = " + secret},
	}
	saved, err := h.agentSave(t, masked)
	if err != nil {
		t.Fatalf("Save with padded contradicts = %v", err)
	}
	if !containsMarker(saved.SecretMarkers, "relationships", port.SecretToken) {
		t.Errorf("SecretMarkers = %+v, want relationships/token", saved.SecretMarkers)
	}
	assertSecretAbsentFromStore(t, h.dbPath, secret)
	got := h.get(t, saved.MemoryID)
	if len(got.Contradictions) != 1 || got.Contradictions[0].Reason != "motivo con password = [secret:token]" ||
		!hasRelationView(got.Relations, domain.RelationTypeContradicts, saved.MemoryID, target.MemoryID) {
		t.Errorf("get = contradictions %+v relations %+v, want the filtered label and relation", got.Contradictions, got.Relations)
	}
	if got := contradictionOpenCount(t, h.dbPath); got != 1 {
		t.Errorf("open contradiction cases = %d, want 1", got)
	}
}
