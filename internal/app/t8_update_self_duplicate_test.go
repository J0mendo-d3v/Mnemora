package app

import (
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// R3-update-self-duplicate: an update that only changes the case or the
// whitespace of the content normalises to the same value, so the duplicate
// lookup runs against a memory whose own current version still matches. The
// memory being updated is never its own duplicate: duplicate_of stays empty
// and the update still writes its new version (S1, §11, §13).
func TestUpdateContentVaryingOnlyCaseAndWhitespaceIsNotItsOwnDuplicate(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved, err := h.agentSave(t, completeSave("selfdup-1", "El motor de base de datos usa SQLite.", folder))
	if err != nil {
		t.Fatalf("Save = %v", err)
	}

	updated := "  el MOTOR de base de datos usa sqlite. "
	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "selfdup-2",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr(updated),
	})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	if res.UnchangedVersion || res.Version != 2 {
		t.Fatalf("Update = %+v, want a new version 2", res)
	}
	if !res.DuplicateOf.IsEmpty() {
		t.Errorf("DuplicateOf = %q, want none: the memory is not its own duplicate", res.DuplicateOf)
	}
	hist := h.history(t, saved.MemoryID)
	if len(hist.Versions) != 2 {
		t.Fatalf("history versions = %d, want 2", len(hist.Versions))
	}
	if got := hist.Versions[1].Content; got != updated {
		t.Errorf("stored version 2 content = %q, want %q", got, updated)
	}
	if got := h.get(t, saved.MemoryID); got.Content != updated {
		t.Errorf("get Content = %q, want %q", got.Content, updated)
	}
}

// R3-update-self-duplicate: when another currently valid memory really has
// the same normalised content, duplicate_of names that other memory and never
// the memory being updated, whichever id is smaller (S1, §11).
func TestUpdateReportsTheOtherExactDuplicateNeverItself(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved, err := h.agentSave(t, completeSave("selfdup-other-1", "La memoria original del proyecto.", folder))
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	// save refuses an exact duplicate, so the second currently valid memory
	// with the same normalised content is seeded the way E3 will leave it.
	content := "El motor de base de datos usa SQLite."
	first := seedSearchMemory(t, h, saved.ProjectID, domain.ScopeProject, content)
	second := seedSearchMemory(t, h, saved.ProjectID, domain.ScopeProject, content)
	if first == second {
		t.Fatal("the seeded memories share an id")
	}

	cases := []struct {
		name     string
		self     domain.ID
		wantPeer domain.ID
		key      string
		raw      string
	}{
		{"first id updated", first, second, "selfdup-other-2", "  EL MOTOR de base de datos usa SQLite. "},
		{"second id updated", second, first, "selfdup-other-3", "el motor de base de datos usa  sqlite."},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			res, err := h.agentUpdate(t, UpdateRequest{
				IdempotencyKey:  tc.key,
				MemoryID:        tc.self,
				ExpectedVersion: 1,
				Content:         ptr(tc.raw),
			})
			if err != nil {
				t.Fatalf("Update = %v", err)
			}
			if res.UnchangedVersion || res.Version != 2 {
				t.Fatalf("Update = %+v, want a new version 2", res)
			}
			if res.DuplicateOf == tc.self {
				t.Errorf("DuplicateOf = %q, want the other memory, never the updated one itself", res.DuplicateOf)
			}
			if res.DuplicateOf != tc.wantPeer {
				t.Errorf("DuplicateOf = %q, want %q", res.DuplicateOf, tc.wantPeer)
			}
			hist := h.history(t, tc.self)
			if len(hist.Versions) != 2 {
				t.Fatalf("history versions = %d, want 2: the write is still a version", len(hist.Versions))
			}
			if got := hist.Versions[1].Content; got != tc.raw {
				t.Errorf("stored version 2 content = %q, want %q", got, tc.raw)
			}
		})
	}
}
