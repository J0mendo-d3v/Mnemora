package app

import (
	"context"
	"reflect"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

func entityNames(entities []domain.Entity) []string {
	out := make([]string, 0, len(entities))
	for _, e := range entities {
		out = append(out, e.Name())
	}
	return out
}

// Every change of a memory leaves a visible trace: an update that changes only
// the entity set creates a version and reports `entities` in changed_fields,
// in the result and in history, and each history version carries its own
// entity set.
func TestT6UpdateEntitiesOnlyCreatesVersionWithChangedEntities(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("ent-only", "El motor de base de datos es SQLite.", folder)
	req.Entities = []EntityInput{{Name: "Go", Kind: "language"}, {Name: "SQLite", Kind: "technology"}}
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}

	// Remove one entity and change nothing else.
	reduced := []EntityInput{{Name: "Go", Kind: "language"}}
	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "ent-only-1",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Entities:        &reduced,
	})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	if res.UnchangedVersion {
		t.Fatal("UnchangedVersion = true: removing an entity is a change and must create a version")
	}
	if res.Version != 2 {
		t.Errorf("Version = %d, want 2", res.Version)
	}
	if !reflect.DeepEqual(res.ChangedFields, []string{"entities"}) {
		t.Errorf("result ChangedFields = %#v, want [entities]", res.ChangedFields)
	}

	hist := h.history(t, saved.MemoryID)
	if len(hist.Versions) != 2 {
		t.Fatalf("history versions = %d, want 2", len(hist.Versions))
	}
	if !reflect.DeepEqual(hist.Versions[1].ChangedFields, []string{"entities"}) {
		t.Errorf("history version 2 ChangedFields = %#v, want [entities]", hist.Versions[1].ChangedFields)
	}
	if got, want := entityNames(hist.Versions[0].Entities), []string{"Go", "SQLite"}; !reflect.DeepEqual(got, want) {
		t.Errorf("history version 1 Entities = %v, want %v", got, want)
	}
	if got, want := entityNames(hist.Versions[1].Entities), []string{"Go"}; !reflect.DeepEqual(got, want) {
		t.Errorf("history version 2 Entities = %v, want %v", got, want)
	}
	// get returns the current entity set too.
	if got, want := entityNames(h.get(t, saved.MemoryID).Entities), []string{"Go"}; !reflect.DeepEqual(got, want) {
		t.Errorf("get Entities = %v, want %v", got, want)
	}
}

// A change of each versioned field alone, through update, reports exactly that
// field name in the result and in history. Confidence, valid_from, valid_until
// and scope_component are compared too, so no change is invisible.
func TestT6UpdateChangedFieldsTable(t *testing.T) {
	from := time.Date(2025, 3, 4, 5, 6, 7, 0, time.UTC)
	until := from.Add(365 * 24 * time.Hour)
	confidence := domain.ConfidenceHigh

	cases := []struct {
		name  string
		shape func(*SaveRequest)
		apply func(*UpdateRequest)
		field string
	}{
		{"content", nil, func(r *UpdateRequest) { r.Content = ptr("Otro contenido del motor.") }, "content"},
		{"retrieval_cue", nil, func(r *UpdateRequest) { r.RetrievalCue = ptr("otra pista") }, "retrieval_cue"},
		{"relevance", nil, func(r *UpdateRequest) { r.Relevance = ptr("otra relevancia") }, "relevance"},
		{"memory_type", nil, func(r *UpdateRequest) { r.MemoryType = ptr(domain.MemoryTypeProcedural) }, "memory_type"},
		{"source", nil, func(r *UpdateRequest) { r.Source = ptr("otra fuente") }, "source"},
		{"epistemic_status", nil, func(r *UpdateRequest) {
			r.EpistemicStatus = ptr(domain.EpistemicHypothesis)
		}, "epistemic_status"},
		{"confidence", func(r *SaveRequest) { r.Confidence = &confidence }, func(r *UpdateRequest) {
			r.Confidence = ptr(domain.ConfidenceLow)
		}, "confidence"},
		{"valid_from", func(r *SaveRequest) { r.ValidFrom = &from }, func(r *UpdateRequest) {
			moved := from.Add(-time.Hour)
			r.ValidFrom = &moved
		}, "valid_from"},
		{"valid_until set", func(r *SaveRequest) { r.ValidFrom = &from }, func(r *UpdateRequest) {
			r.ValidUntil = OptionalTime{Present: true, At: &until}
		}, "valid_until"},
		{"valid_until moved", func(r *SaveRequest) {
			r.ValidFrom = &from
			r.ValidUntil = &until
		}, func(r *UpdateRequest) {
			later := until.Add(24 * time.Hour)
			r.ValidUntil = OptionalTime{Present: true, At: &later}
		}, "valid_until"},
		{"valid_until cleared", func(r *SaveRequest) {
			r.ValidFrom = &from
			r.ValidUntil = &until
		}, func(r *UpdateRequest) {
			r.ValidUntil = OptionalTime{Present: true}
		}, "valid_until"},
		{"scope_component", func(r *SaveRequest) { r.ScopeComponent = "motor" }, func(r *UpdateRequest) {
			r.ScopeComponent = ptr("motor/sqlite")
		}, "scope_component"},
		{"entities", func(r *SaveRequest) {
			r.Entities = []EntityInput{{Name: "Go", Kind: "language"}, {Name: "SQLite", Kind: "technology"}}
		}, func(r *UpdateRequest) {
			only := []EntityInput{{Name: "Go", Kind: "language"}}
			r.Entities = &only
		}, "entities"},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			h := newT5(t)
			folder := h.folder(t, "notes")
			req := completeSave("table-"+tc.name, "El motor de base de datos es SQLite.", folder)
			if tc.shape != nil {
				tc.shape(&req)
			}
			saved, err := h.agentSave(t, req)
			if err != nil {
				t.Fatalf("Save = %v", err)
			}
			update := UpdateRequest{
				IdempotencyKey:  "table-update-" + tc.name,
				MemoryID:        saved.MemoryID,
				ExpectedVersion: 1,
			}
			tc.apply(&update)

			res, err := h.agentUpdate(t, update)
			if err != nil {
				t.Fatalf("Update = %v", err)
			}
			if res.UnchangedVersion || res.Version != 2 {
				t.Fatalf("Update = version %d unchanged %v, want a new version 2", res.Version, res.UnchangedVersion)
			}
			if !reflect.DeepEqual(res.ChangedFields, []string{tc.field}) {
				t.Errorf("result ChangedFields = %#v, want [%s]", res.ChangedFields, tc.field)
			}
			hist := h.history(t, saved.MemoryID)
			if len(hist.Versions) != 2 {
				t.Fatalf("history versions = %d, want 2", len(hist.Versions))
			}
			if !reflect.DeepEqual(hist.Versions[1].ChangedFields, []string{tc.field}) {
				t.Errorf("history version 2 ChangedFields = %#v, want [%s]", hist.Versions[1].ChangedFields, tc.field)
			}
			// The history carries the entity set of each version, and the
			// first version still lists nothing changed.
			wantEntities := 0
			if tc.field == "entities" {
				wantEntities = 1
			}
			if len(hist.Versions[1].Entities) != wantEntities {
				t.Errorf("history version 2 Entities = %v, want %d entities", entityNames(hist.Versions[1].Entities), wantEntities)
			}
			if len(hist.Versions[0].ChangedFields) != 0 {
				t.Errorf("history version 1 ChangedFields = %v, want empty", hist.Versions[0].ChangedFields)
			}
		})
	}
}

// provenance_level and topic_key cannot change through update in E1 (D1, D4),
// but history still has to name them when two stored versions differ, so the
// comparison covers every versioned field.
func TestT6HistoryNamesProvenanceAndTopicKeyWhenVersionsDiffer(t *testing.T) {
	h := newT5(t)
	saved := h.saveOne(t, "prov", "El motor de base de datos es SQLite.")
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		previous, err := tx.Version(ctx, saved.MemoryID, 1)
		if err != nil {
			return err
		}
		record, err := tx.CurrentMemory(ctx, saved.MemoryID)
		if err != nil {
			return err
		}
		next, err := domain.NewVersion(domain.VersionInput{
			ID:              h.deps.IDs.NewID(),
			Version:         1,
			Actor:           personActor(),
			CreatedAt:       time.Now().UTC(),
			MemoryID:        saved.MemoryID,
			VersionNumber:   2,
			Content:         previous.Content(),
			Source:          previous.Source(),
			MemoryType:      previous.MemoryType(),
			TopicKey:        "base-de-datos/motor",
			ProvenanceLevel: domain.ProvenanceCited,
			EpistemicStatus: previous.EpistemicStatus(),
			RetrievalCue:    previous.RetrievalCue(),
			Relevance:       previous.Relevance(),
			ValidFrom:       previous.ValidFrom(),
		})
		if err != nil {
			return err
		}
		if err := tx.InsertVersion(ctx, next); err != nil {
			return err
		}
		record.CurrentVersion = 2
		record.Version = 2
		record.TopicKey = next.TopicKey()
		record.UpdatedAt = next.CreatedAt()
		return tx.UpdateMemory(ctx, record)
	}); err != nil {
		t.Fatalf("insert version 2: %v", err)
	}

	hist := h.history(t, saved.MemoryID)
	if len(hist.Versions) != 2 {
		t.Fatalf("history versions = %d, want 2", len(hist.Versions))
	}
	want := []string{"provenance_level", "topic_key"}
	if !reflect.DeepEqual(hist.Versions[1].ChangedFields, want) {
		t.Errorf("ChangedFields = %#v, want %#v", hist.Versions[1].ChangedFields, want)
	}
	if hist.Versions[1].ProvenanceLevel != domain.ProvenanceCited {
		t.Errorf("history origin provenance = %q, want cited", hist.Versions[1].ProvenanceLevel)
	}
}
