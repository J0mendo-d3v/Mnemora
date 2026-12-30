package app

import (
	"context"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// T14b, D-E2-3: the text index is fed the already secret-filtered text, so a
// secret saved in a memory never reaches the index and cannot be found by a
// search for its value. The saved memory stays searchable by its other words.
func TestT7SecretValueNeverEntersTheTextIndex(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	secret := fakeSecrets()[port.SecretPassword]
	req := completeSave("save-secret-index",
		"Para autenticar usa password = "+secret+" y revisa la sesion del motor.", folder)
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}

	err = h.store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		found, err := tx.SearchText(ctx, port.TextQuery{
			Text: secret, ProjectID: saved.ProjectID,
			ScopeFilter: port.ScopeFilterBoth, At: time.Now().UTC().Add(time.Minute),
		})
		if err != nil {
			return err
		}
		if len(found) != 0 {
			t.Errorf("SearchText(secret value) found %d memories; the secret value must never enter the index", len(found))
		}
		found, err = tx.SearchText(ctx, port.TextQuery{
			Text: "sesion", ProjectID: saved.ProjectID,
			ScopeFilter: port.ScopeFilterBoth, At: time.Now().UTC().Add(time.Minute),
		})
		if err != nil {
			return err
		}
		if len(found) != 1 || found[0].MemoryID != saved.MemoryID {
			t.Errorf("SearchText(sesion) = %d entries, want the saved memory searchable", len(found))
		}
		return nil
	})
	if err != nil {
		t.Fatalf("read transaction: %v", err)
	}
	assertSecretAbsentFromStore(t, h.dbPath, secret)
}

// The normalised content stored for exact-duplicate detection is the
// normalisation of §11 of the filtered content the memory holds: trimmed,
// collapsed whitespace, lowercase and NFC (S1).
func TestT7StoredNormalizedContentFollowsTheSpecification(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("save-normalized", "  El\tMotor  usa\nSQLite en la SESIÓN. ", folder)
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}

	err = h.store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		// An exact duplicate written with a different whitespace and case
		// layout of the same content must be found.
		id, ok, err := tx.ExactDuplicate(ctx, port.DuplicateQuery{
			ProjectID:  saved.ProjectID,
			Content:    "el motor usa sqlite en la sesión.",
			MemoryType: domain.MemoryTypeSemantic,
			Scope:      domain.ScopeProject,
			At:         time.Now().UTC().Add(time.Minute),
		})
		if err != nil {
			return err
		}
		if !ok || id != saved.MemoryID {
			t.Errorf("ExactDuplicate = (%q, %v), want (%q, true)", id, ok, saved.MemoryID)
		}
		return nil
	})
	if err != nil {
		t.Fatalf("read transaction: %v", err)
	}
}

// A topic key typed with different case, accents and separators is stored
// normalised on the version and mirrored on the memory, and a save with the
// other spelling finds it (T118).
func TestT7TopicKeyNormalizationReachesStorage(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved, err := h.agentSave(t, completeSave("save-topic-a", "El motor de base de datos es SQLite.", folder))
	if err != nil {
		t.Fatalf("Save = %v", err)
	}

	// Store a second version with the normalised key of the other spelling.
	err = h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		current, err := tx.Version(ctx, saved.MemoryID, 1)
		if err != nil {
			return err
		}
		next, err := domain.NewVersion(domain.VersionInput{
			ID:              h.deps.IDs.NewID(),
			Version:         1,
			Actor:           agentActor(),
			CreatedAt:       current.CreatedAt(),
			MemoryID:        saved.MemoryID,
			VersionNumber:   2,
			Content:         current.Content(),
			Source:          current.Source(),
			MemoryType:      current.MemoryType(),
			TopicKey:        "Base de Datos / Motor",
			ProvenanceLevel: domain.ProvenanceDeclared,
			EpistemicStatus: current.EpistemicStatus(),
			RetrievalCue:    current.RetrievalCue(),
			Relevance:       current.Relevance(),
			ValidFrom:       current.ValidFrom(),
		})
		if err != nil {
			return err
		}
		if err := tx.InsertVersion(ctx, next); err != nil {
			return err
		}
		record, err := tx.CurrentMemory(ctx, saved.MemoryID)
		if err != nil {
			return err
		}
		record.CurrentVersion = 2
		record.Version = 2
		record.TopicKey = next.TopicKey()
		return tx.UpdateMemory(ctx, record)
	})
	if err != nil {
		t.Fatalf("insert version 2: %v", err)
	}

	hist := h.history(t, saved.MemoryID)
	if len(hist.Versions) != 2 || hist.Versions[1].TopicKey != "base-de-datos/motor" {
		t.Errorf("history topic_key = %+v, want the normalised key on the newest version", hist.Versions)
	}
	var record port.MemoryRecord
	err = h.store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		record, err = tx.CurrentMemory(ctx, saved.MemoryID)
		return err
	})
	if err != nil {
		t.Fatalf("read memory: %v", err)
	}
	if record.TopicKey != "base-de-datos/motor" {
		t.Errorf("stored memory topic_key = %q, want the normalised key mirrored", record.TopicKey)
	}

	err = h.store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		matches, err := tx.TopicMatches(ctx, port.TopicQuery{
			ProjectID: saved.ProjectID,
			TopicKey:  "base-de-datos/motor",
			At:        time.Now().UTC().Add(time.Minute),
		})
		if err != nil {
			return err
		}
		if len(matches) != 1 || matches[0].MemoryID != saved.MemoryID {
			t.Errorf("TopicMatches = %d entries, want the memory under the normalised key", len(matches))
		}
		return nil
	})
	if err != nil {
		t.Fatalf("read transaction: %v", err)
	}
}
