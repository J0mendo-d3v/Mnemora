package sqlite

import (
	"context"
	"errors"
	"reflect"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

func mustVersion(t *testing.T, in domain.VersionInput) domain.MemoryVersion {
	t.Helper()
	version, err := domain.NewVersion(in)
	if err != nil {
		t.Fatalf("NewVersion(%s): %v", in.ID, err)
	}
	return version
}

// validGlobalMemory is a complete MemoryRecord that needs no project row.
func validGlobalMemory(id domain.ID, at time.Time) port.MemoryRecord {
	return port.MemoryRecord{
		ID:                   id,
		Version:              1,
		Scope:                domain.ScopeGlobal,
		MemoryType:           domain.MemoryTypeSemantic,
		Status:               domain.StatusActive,
		CurrentVersion:       1,
		Authority:            domain.AuthorityAgentDeclared,
		DecisionConfirmation: domain.DecisionNotApplicable,
		ValidFrom:            at,
		UpdatedAt:            at,
	}
}

// validVersionInput builds a complete version for memoryID with number.
func validVersionInput(memoryID, id domain.ID, number int, actor domain.Actor, at time.Time) domain.VersionInput {
	return domain.VersionInput{
		ID:              id,
		Version:         1,
		Actor:           actor,
		CreatedAt:       at,
		MemoryID:        memoryID,
		VersionNumber:   number,
		Content:         "content of " + string(id),
		Source:          "source",
		MemoryType:      domain.MemoryTypeSemantic,
		ProvenanceLevel: domain.ProvenanceDeclared,
		EpistemicStatus: domain.EpistemicObservation,
		RetrievalCue:    "cue",
		Relevance:       "relevance",
	}
}

func seedVersionOnlyMemory(t *testing.T, store *Store, memoryID domain.ID, at time.Time) {
	t.Helper()
	record := validGlobalMemory(memoryID, at)
	version := mustVersion(t, validVersionInput(memoryID, domain.ID(string(memoryID)+"-v1"), 1, actorAgent(), at))
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.PutMemory(ctx, record); err != nil {
			return err
		}
		return tx.InsertVersion(ctx, version)
	})
}

func assertTime(t *testing.T, label string, got, want time.Time) {
	t.Helper()
	if !got.Equal(want) {
		t.Errorf("%s = %s, want %s", label, got.Format(time.RFC3339Nano), want.Format(time.RFC3339Nano))
	}
}

func assertOptionalTime(t *testing.T, label string, got, want *time.Time) {
	t.Helper()
	if (got == nil) != (want == nil) {
		t.Errorf("%s presence = %v, want %v", label, got != nil, want != nil)
		return
	}
	if got != nil && !got.Equal(*want) {
		t.Errorf("%s = %s, want %s", label, got.Format(time.RFC3339Nano), want.Format(time.RFC3339Nano))
	}
}

func assertActor(t *testing.T, got, want domain.Actor) {
	t.Helper()
	if got != want {
		t.Errorf("actor = %+v, want %+v", got, want)
	}
}

func assertMemoryVersion(t *testing.T, got, want domain.MemoryVersion) {
	t.Helper()
	if got.ID() != want.ID() {
		t.Errorf("id = %q, want %q", got.ID(), want.ID())
	}
	if got.Version() != want.Version() {
		t.Errorf("version = %d, want %d", got.Version(), want.Version())
	}
	assertActor(t, got.Actor(), want.Actor())
	assertTime(t, "created_at", got.CreatedAt(), want.CreatedAt())
	if got.MemoryID() != want.MemoryID() {
		t.Errorf("memory_id = %q, want %q", got.MemoryID(), want.MemoryID())
	}
	if got.VersionNumber() != want.VersionNumber() {
		t.Errorf("version_number = %d, want %d", got.VersionNumber(), want.VersionNumber())
	}
	if got.Content() != want.Content() {
		t.Errorf("content = %q, want %q", got.Content(), want.Content())
	}
	if got.Source() != want.Source() {
		t.Errorf("source = %q, want %q", got.Source(), want.Source())
	}
	if got.MemoryType() != want.MemoryType() {
		t.Errorf("memory_type = %q, want %q", got.MemoryType(), want.MemoryType())
	}
	if got.ScopeComponent() != want.ScopeComponent() {
		t.Errorf("scope_component = %q, want %q", got.ScopeComponent(), want.ScopeComponent())
	}
	if got.TopicKey() != want.TopicKey() {
		t.Errorf("topic_key = %q, want %q", got.TopicKey(), want.TopicKey())
	}
	if got.ProvenanceLevel() != want.ProvenanceLevel() {
		t.Errorf("provenance_level = %q, want %q", got.ProvenanceLevel(), want.ProvenanceLevel())
	}
	if got.EpistemicStatus() != want.EpistemicStatus() {
		t.Errorf("epistemic_status = %q, want %q", got.EpistemicStatus(), want.EpistemicStatus())
	}
	if got.RetrievalCue() != want.RetrievalCue() {
		t.Errorf("retrieval_cue = %q, want %q", got.RetrievalCue(), want.RetrievalCue())
	}
	if got.Relevance() != want.Relevance() {
		t.Errorf("relevance = %q, want %q", got.Relevance(), want.Relevance())
	}
	if (got.Confidence() == nil) != (want.Confidence() == nil) {
		t.Errorf("confidence presence = %v, want %v", got.Confidence() != nil, want.Confidence() != nil)
	} else if got.Confidence() != nil && *got.Confidence() != *want.Confidence() {
		t.Errorf("confidence = %q, want %q", *got.Confidence(), *want.Confidence())
	}
	assertTime(t, "valid_from", got.ValidFrom(), want.ValidFrom())
	assertOptionalTime(t, "valid_until", got.ValidUntil(), want.ValidUntil())
	if (got.Dirty() == nil) != (want.Dirty() == nil) {
		t.Errorf("dirty presence = %v, want %v", got.Dirty() != nil, want.Dirty() != nil)
	} else if got.Dirty() != nil && *got.Dirty() != *want.Dirty() {
		t.Errorf("dirty = %v, want %v", *got.Dirty(), *want.Dirty())
	}
}

func TestMemoryRecordRoundTrip(t *testing.T) {
	store, _ := newStore(t)
	projectID := domain.ID("project-1")
	seedProject(t, store, projectID, "/work/repo")

	from := time.Date(2026, 3, 4, 5, 6, 7, 123456789, time.UTC)
	until := from.Add(48*time.Hour + 7*time.Nanosecond)
	updated := time.Date(2026, 3, 5, 6, 7, 8, 987654321, time.UTC)
	record := port.MemoryRecord{
		ID:                   "memory-1",
		Version:              1,
		ProjectID:            projectID,
		OriginProjectID:      projectID,
		Scope:                domain.ScopeProject,
		ScopeComponent:       "api/auth",
		WorktreePath:         "/work/wt",
		MemoryType:           domain.MemoryTypeDecision,
		Status:               domain.StatusPreliminary,
		CurrentVersion:       1,
		TopicKey:             "base-de-datos/motor",
		Authority:            domain.AuthorityUserConfirmed,
		DecisionConfirmation: domain.DecisionPending,
		ValidFrom:            from,
		ValidUntil:           &until,
		UpdatedAt:            updated,
	}
	version := mustVersion(t, validVersionInput(record.ID, "version-1", 1, actorAgent(), from))
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.PutMemory(ctx, record); err != nil {
			return err
		}
		return tx.InsertVersion(ctx, version)
	})

	var got port.MemoryRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.CurrentMemory(ctx, record.ID)
		return err
	})
	if got.ID != record.ID || got.Version != record.Version {
		t.Errorf("id/version = %q/%d, want %q/%d", got.ID, got.Version, record.ID, record.Version)
	}
	if got.ProjectID != record.ProjectID || got.OriginProjectID != record.OriginProjectID {
		t.Errorf("project ids = %q/%q, want %q/%q", got.ProjectID, got.OriginProjectID, record.ProjectID, record.OriginProjectID)
	}
	if got.Scope != record.Scope || got.ScopeComponent != record.ScopeComponent || got.WorktreePath != record.WorktreePath {
		t.Errorf("scope fields = %q/%q/%q, want %q/%q/%q", got.Scope, got.ScopeComponent, got.WorktreePath,
			record.Scope, record.ScopeComponent, record.WorktreePath)
	}
	if got.MemoryType != record.MemoryType || got.Status != record.Status || got.CurrentVersion != record.CurrentVersion {
		t.Errorf("type/status/current = %q/%q/%d, want %q/%q/%d", got.MemoryType, got.Status, got.CurrentVersion,
			record.MemoryType, record.Status, record.CurrentVersion)
	}
	if got.TopicKey != record.TopicKey || got.Authority != record.Authority || got.DecisionConfirmation != record.DecisionConfirmation {
		t.Errorf("topic/authority/confirmation = %q/%q/%q, want %q/%q/%q", got.TopicKey, got.Authority,
			got.DecisionConfirmation, record.TopicKey, record.Authority, record.DecisionConfirmation)
	}
	assertTime(t, "valid_from", got.ValidFrom, record.ValidFrom)
	if got.ValidFrom.Location() != time.UTC || got.UpdatedAt.Location() != time.UTC {
		t.Errorf("timestamps not returned in UTC: valid_from=%v updated_at=%v", got.ValidFrom, got.UpdatedAt)
	}
	assertOptionalTime(t, "valid_until", got.ValidUntil, record.ValidUntil)
	assertTime(t, "updated_at", got.UpdatedAt, record.UpdatedAt)
}

func TestMemoryRecordRoundTripWithOptionalFieldsAbsent(t *testing.T) {
	store, _ := newStore(t)
	at := time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)
	record := port.MemoryRecord{
		ID:                   "memory-global",
		Version:              1,
		Scope:                domain.ScopeGlobal,
		Status:               domain.StatusPreliminary,
		CurrentVersion:       1,
		Authority:            domain.AuthorityAgentDeclared,
		DecisionConfirmation: domain.DecisionNotApplicable,
		ValidFrom:            at,
		UpdatedAt:            at,
	}
	version := mustVersion(t, domain.VersionInput{
		ID:            "version-global-1",
		Version:       1,
		Actor:         actorAgent(),
		CreatedAt:     at,
		MemoryID:      record.ID,
		VersionNumber: 1,
		Content:       "content",
		Source:        "source",
	})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.PutMemory(ctx, record); err != nil {
			return err
		}
		return tx.InsertVersion(ctx, version)
	})
	var got port.MemoryRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.CurrentMemory(ctx, record.ID)
		return err
	})
	if got.MemoryType != "" || got.ScopeComponent != "" || got.WorktreePath != "" || got.TopicKey != "" {
		t.Errorf("optional strings = %q/%q/%q/%q, want empty", got.MemoryType, got.ScopeComponent, got.WorktreePath, got.TopicKey)
	}
	if got.ProjectID != "" || got.OriginProjectID != "" {
		t.Errorf("project ids = %q/%q, want empty", got.ProjectID, got.OriginProjectID)
	}
	if got.ValidUntil != nil {
		t.Errorf("valid_until = %v, want nil", got.ValidUntil)
	}
}

func TestPutMemoryBoundaries(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	base := validGlobalMemory("memory-1", at)

	cases := []struct {
		name      string
		mutate    func(*port.MemoryRecord)
		wantField string
		wantCode  domain.Code
	}{
		{"empty id", func(r *port.MemoryRecord) { r.ID = "" }, "id", domain.CodeInvalidInput},
		{"negative version", func(r *port.MemoryRecord) { r.Version = -1 }, "version", domain.CodeInvalidInput},
		{"invalid scope", func(r *port.MemoryRecord) { r.Scope = "local" }, "scope", domain.CodeInvalidInput},
		{"project scope without project", func(r *port.MemoryRecord) { r.Scope = domain.ScopeProject }, "project_id", domain.CodeInvalidInput},
		{"global scope with project", func(r *port.MemoryRecord) { r.ProjectID = "project-1" }, "project_id", domain.CodeInvalidInput},
		{"invalid status", func(r *port.MemoryRecord) { r.Status = "bogus" }, "status", domain.CodeInvalidInput},
		{"invalid memory type", func(r *port.MemoryRecord) { r.MemoryType = "bogus" }, "memory_type", domain.CodeInvalidInput},
		{"zero current version", func(r *port.MemoryRecord) { r.CurrentVersion = 0 }, "current_version", domain.CodeInvalidInput},
		{"invalid authority", func(r *port.MemoryRecord) { r.Authority = "bogus" }, "authority", domain.CodeInvalidInput},
		{"invalid decision confirmation", func(r *port.MemoryRecord) { r.DecisionConfirmation = "bogus" }, "decision_confirmation", domain.CodeInvalidInput},
		{"decision confirmation on non decision", func(r *port.MemoryRecord) {
			r.MemoryType = domain.MemoryTypeSemantic
			r.DecisionConfirmation = domain.DecisionPending
		}, "decision_confirmation", domain.CodeInvalidInput},
		{"decision without confirmation state", func(r *port.MemoryRecord) {
			r.MemoryType = domain.MemoryTypeDecision
			r.DecisionConfirmation = domain.DecisionNotApplicable
		}, "decision_confirmation", domain.CodeInvalidInput},
		{"zero valid_from", func(r *port.MemoryRecord) { r.ValidFrom = time.Time{} }, "valid_from", domain.CodeInvalidInput},
		{"valid_until before valid_from", func(r *port.MemoryRecord) {
			before := at.Add(-time.Nanosecond)
			r.ValidUntil = &before
		}, "valid_until", domain.CodeInvalidInput},
		{"valid_until equal to valid_from", func(r *port.MemoryRecord) { until := at; r.ValidUntil = &until }, "valid_until", domain.CodeInvalidInput},
		{"zero updated_at", func(r *port.MemoryRecord) { r.UpdatedAt = time.Time{} }, "updated_at", domain.CodeInvalidInput},
		{"year out of range updated_at", func(r *port.MemoryRecord) {
			r.UpdatedAt = time.Date(10000, 1, 1, 0, 0, 0, 0, time.UTC)
		}, "updated_at", domain.CodeInvalidInput},
		{"year out of range valid_from", func(r *port.MemoryRecord) {
			r.ValidFrom = time.Date(-1, 1, 1, 0, 0, 0, 0, time.UTC)
		}, "valid_from", domain.CodeInvalidInput},
		{"project does not exist", func(r *port.MemoryRecord) {
			r.Scope = domain.ScopeProject
			r.ProjectID = "missing-project"
		}, "", domain.CodeNotFound},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			record := base
			tc.mutate(&record)
			err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
				return tx.PutMemory(ctx, record)
			})
			if !domain.IsCode(err, tc.wantCode) {
				t.Fatalf("PutMemory = %v, want code %s", err, tc.wantCode)
			}
			if tc.wantField != "" {
				var de *domain.Error
				if !errors.As(err, &de) || de.Field != tc.wantField {
					t.Errorf("error = %v, want field %q", err, tc.wantField)
				}
			}
		})
	}
}

func TestPutMemoryRefusesDuplicateIdentity(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedVersionOnlyMemory(t, store, "memory-1", at)
	err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.PutMemory(ctx, validGlobalMemory("memory-1", at))
	})
	wantCode(t, err, domain.CodeInvalidInput, "id")
}

func TestCurrentMemoryNotFound(t *testing.T) {
	store, _ := newStore(t)
	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, err := tx.CurrentMemory(ctx, "missing")
		return err
	})
	wantCode(t, err, domain.CodeNotFound, "memory_id")
}

func TestUpdateMemory(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedVersionOnlyMemory(t, store, "memory-1", at)
	projectID := domain.ID("project-1")
	seedProject(t, store, projectID, "/work/repo")
	until := at.Add(time.Hour)
	updated := port.MemoryRecord{
		ID:                   "memory-1",
		Version:              2,
		ProjectID:            projectID,
		OriginProjectID:      projectID,
		Scope:                domain.ScopeProject,
		ScopeComponent:       "comp",
		WorktreePath:         "/work/wt",
		MemoryType:           domain.MemoryTypeDecision,
		Status:               domain.StatusActive,
		CurrentVersion:       1,
		TopicKey:             "topic",
		Authority:            domain.AuthorityAgentDeclared,
		DecisionConfirmation: domain.DecisionPending,
		ValidFrom:            at,
		ValidUntil:           &until,
		UpdatedAt:            updated2Time(),
	}
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.UpdateMemory(ctx, updated)
	})
	var got port.MemoryRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.CurrentMemory(ctx, updated.ID)
		return err
	})
	if got.Version != 2 || got.ProjectID != projectID || got.Scope != domain.ScopeProject || got.ScopeComponent != "comp" {
		t.Errorf("updated memory = %+v", got)
	}
	if got.Status != domain.StatusActive || got.DecisionConfirmation != domain.DecisionPending || got.TopicKey != "topic" {
		t.Errorf("updated fields = %q/%q/%q", got.Status, got.DecisionConfirmation, got.TopicKey)
	}
	assertOptionalTime(t, "valid_until", got.ValidUntil, updated.ValidUntil)
	assertTime(t, "updated_at", got.UpdatedAt, updated.UpdatedAt)
}

func updated2Time() time.Time {
	return time.Date(2026, 6, 7, 8, 9, 10, 111222333, time.UTC)
}

func TestUpdateMemoryNeverLowersVersion(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	record := validGlobalMemory("memory-1", at)
	record.Version = 3
	version := mustVersion(t, validVersionInput(record.ID, "version-1", 1, actorAgent(), at))
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.PutMemory(ctx, record); err != nil {
			return err
		}
		return tx.InsertVersion(ctx, version)
	})

	lowered := record
	lowered.Version = 1
	lowered.Status = domain.StatusPreliminary
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.UpdateMemory(ctx, lowered)
	})
	var got port.MemoryRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.CurrentMemory(ctx, record.ID)
		return err
	})
	if got.Version != 3 {
		t.Errorf("stored version = %d, want 3; UpdateMemory lowered it", got.Version)
	}
	if got.Status != domain.StatusPreliminary {
		t.Errorf("status = %q, want the new status preliminary", got.Status)
	}
}

func TestUpdateMemoryBoundaries(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedVersionOnlyMemory(t, store, "memory-1", at)

	t.Run("missing memory", func(t *testing.T) {
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			return tx.UpdateMemory(ctx, validGlobalMemory("missing", at))
		})
		wantCode(t, err, domain.CodeNotFound, "memory_id")
	})
	t.Run("invalid record", func(t *testing.T) {
		record := validGlobalMemory("memory-1", at)
		record.Status = "bogus"
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			return tx.UpdateMemory(ctx, record)
		})
		wantCode(t, err, domain.CodeInvalidInput, "status")
	})
	t.Run("missing project", func(t *testing.T) {
		record := validGlobalMemory("memory-1", at)
		record.Scope = domain.ScopeProject
		record.ProjectID = "missing-project"
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			return tx.UpdateMemory(ctx, record)
		})
		wantCode(t, err, domain.CodeNotFound, "")
	})
}

func TestVersionRoundTripAllFields(t *testing.T) {
	store, _ := newStore(t)
	at := time.Date(2026, 2, 3, 4, 5, 6, 123456789, time.UTC)
	seedVersionOnlyMemory(t, store, "memory-r1", at)

	from := time.Date(2026, 2, 3, 4, 5, 6, 111222333, time.UTC)
	until := time.Date(2026, 2, 4, 4, 5, 6, 444555666, time.UTC)
	confidence := domain.ConfidenceHigh
	dirty := true
	versionID := domain.ID("version-r1-2")
	want := mustVersion(t, domain.VersionInput{
		ID:              versionID,
		Version:         1,
		Actor:           actorPerson(),
		CreatedAt:       at,
		MemoryID:        "memory-r1",
		VersionNumber:   2,
		Content:         "contenido con ñ y saltos\nde línea",
		Source:          "terminal",
		MemoryType:      domain.MemoryTypeProcedural,
		ScopeComponent:  "api/auth",
		TopicKey:        "base-de-datos/motor",
		ProvenanceLevel: domain.ProvenanceCited,
		EpistemicStatus: domain.EpistemicHypothesis,
		RetrievalCue:    "cue de recuperación",
		Relevance:       "relevance text",
		Confidence:      &confidence,
		ValidFrom:       from,
		ValidUntil:      &until,
		Dirty:           &dirty,
	})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertVersion(ctx, want)
	})
	var current domain.MemoryVersion
	var byNumber domain.MemoryVersion
	var all []domain.MemoryVersion
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		current, err = tx.CurrentVersion(ctx, "memory-r1")
		if err != nil {
			return err
		}
		byNumber, err = tx.Version(ctx, "memory-r1", 2)
		if err != nil {
			return err
		}
		all, err = tx.Versions(ctx, "memory-r1")
		return err
	})
	assertMemoryVersion(t, byNumber, want)
	// CurrentVersion reads the memory's current_version (still 1): it returns
	// version 1, while Version(2) returns the new one.
	if current.VersionNumber() != 1 {
		t.Errorf("CurrentVersion number = %d, want 1 before the memory advances", current.VersionNumber())
	}
	assertMemoryVersion(t, all[1], want)
	if len(all) != 2 {
		t.Fatalf("Versions len = %d, want 2", len(all))
	}
	if all[0].VersionNumber() != 1 || all[1].VersionNumber() != 2 {
		t.Errorf("version order = %d,%d, want 1,2", all[0].VersionNumber(), all[1].VersionNumber())
	}
}

func TestVersionOptionalFieldsAndActorKindsRoundTrip(t *testing.T) {
	store, _ := newStore(t)
	at := time.Date(2026, 2, 3, 4, 5, 6, 777888999, time.UTC)
	seedVersionOnlyMemory(t, store, "memory-o1", at)

	dirtyFalse := false
	actors := []domain.Actor{
		actorAgent(),
		actorPerson(),
		{Kind: domain.ActorMnemora, DeviceID: "device-core"},
	}
	for i, actor := range actors {
		number := i + 2
		in := validVersionInput("memory-o1", domain.ID("version-o-"+string(rune('a'+i))), number, actor, at.Add(time.Duration(i+1)*time.Nanosecond))
		in.MemoryType = ""
		in.EpistemicStatus = ""
		in.RetrievalCue = ""
		in.Relevance = ""
		in.Dirty = &dirtyFalse
		want := mustVersion(t, in)
		inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
			return tx.InsertVersion(ctx, want)
		})
		var got domain.MemoryVersion
		inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
			var err error
			got, err = tx.Version(ctx, "memory-o1", number)
			return err
		})
		assertMemoryVersion(t, got, want)
	}
}

func TestVersionBoundariesAndErrors(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedVersionOnlyMemory(t, store, "memory-e1", at)

	t.Run("zero version", func(t *testing.T) {
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			return tx.InsertVersion(ctx, domain.MemoryVersion{})
		})
		wantCode(t, err, domain.CodeInvalidInput, "version")
	})
	t.Run("first version must be 1", func(t *testing.T) {
		record := validGlobalMemory("memory-e2", at)
		version := mustVersion(t, validVersionInput("memory-e2", "version-e2-2", 2, actorAgent(), at))
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			if err := tx.PutMemory(ctx, record); err != nil {
				return err
			}
			return tx.InsertVersion(ctx, version)
		})
		wantCode(t, err, domain.CodeInvalidInput, "version_number")
	})
	t.Run("gap in version numbers", func(t *testing.T) {
		seedVersionOnlyMemory(t, store, "memory-e3", at)
		third := mustVersion(t, validVersionInput("memory-e3", "version-e3-3", 3, actorAgent(), at))
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			return tx.InsertVersion(ctx, third)
		})
		wantCode(t, err, domain.CodeInvalidInput, "version_number")
	})
	t.Run("duplicate identity", func(t *testing.T) {
		seedVersionOnlyMemory(t, store, "memory-e4", at)
		again := mustVersion(t, validVersionInput("memory-e4", "memory-e4-v1", 2, actorAgent(), at))
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			return tx.InsertVersion(ctx, again)
		})
		wantCode(t, err, domain.CodeInvalidInput, "id")
	})
	t.Run("duplicate version number", func(t *testing.T) {
		seedVersionOnlyMemory(t, store, "memory-e5", at)
		clash := mustVersion(t, validVersionInput("memory-e5", "version-e5-other", 1, actorAgent(), at))
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			return tx.InsertVersion(ctx, clash)
		})
		wantCode(t, err, domain.CodeInvalidInput, "version_number")
	})
	t.Run("memory does not exist", func(t *testing.T) {
		version := mustVersion(t, validVersionInput("missing-memory", "version-missing", 1, actorAgent(), at))
		err := store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			return tx.InsertVersion(ctx, version)
		})
		wantCode(t, err, domain.CodeNotFound, "")
	})
	t.Run("not found reads", func(t *testing.T) {
		err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			_, err := tx.CurrentVersion(ctx, "missing")
			return err
		})
		wantCode(t, err, domain.CodeNotFound, "memory_id")
		err = store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			_, err := tx.Version(ctx, "missing", 1)
			return err
		})
		wantCode(t, err, domain.CodeNotFound, "version_number")
		var versions []domain.MemoryVersion
		err = store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			var err error
			versions, err = tx.Versions(ctx, "missing")
			return err
		})
		if err != nil {
			t.Fatalf("Versions(missing) = %v, want empty", err)
		}
		if versions == nil || len(versions) != 0 {
			t.Errorf("Versions(missing) = %#v, want empty non-nil slice", versions)
		}
	})
}

func TestVersionOrderAndCurrentVersion(t *testing.T) {
	store, _ := newStore(t)
	at := fixedTime()
	seedVersionOnlyMemory(t, store, "memory-order", at)
	for number := 2; number <= 3; number++ {
		version := mustVersion(t, validVersionInput("memory-order",
			domain.ID("version-order-"+string(rune('0'+number))), number, actorAgent(), at))
		inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
			return tx.InsertVersion(ctx, version)
		})
	}
	record := validGlobalMemory("memory-order", at)
	record.CurrentVersion = 3
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.UpdateMemory(ctx, record)
	})
	var got []domain.MemoryVersion
	var current domain.MemoryVersion
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.Versions(ctx, "memory-order")
		if err != nil {
			return err
		}
		current, err = tx.CurrentVersion(ctx, "memory-order")
		return err
	})
	if len(got) != 3 {
		t.Fatalf("Versions len = %d, want 3", len(got))
	}
	for i, version := range got {
		if version.VersionNumber() != i+1 {
			t.Errorf("version[%d] number = %d, want %d", i, version.VersionNumber(), i+1)
		}
	}
	if current.VersionNumber() != 3 {
		t.Errorf("CurrentVersion number = %d, want 3", current.VersionNumber())
	}
}

// Timestamps round trip with nanoseconds and their text order is time order.
func TestTimestampsRoundTripWithNanosecondsAndOrder(t *testing.T) {
	store, _ := newStore(t)
	at := time.Date(2026, 1, 2, 3, 4, 5, 1, time.UTC)
	record := validGlobalMemory("memory-time", at)
	record.ValidFrom = time.Date(2026, 1, 2, 3, 4, 5, 123456789, time.UTC)
	record.UpdatedAt = time.Date(2026, 1, 2, 3, 4, 5, 987654321, time.UTC)
	record.Version = 1
	version := mustVersion(t, domain.VersionInput{
		ID:            "version-time-1",
		Version:       1,
		Actor:         actorAgent(),
		CreatedAt:     time.Date(2026, 1, 2, 3, 4, 5, 222333444, time.FixedZone("offset", 3600)),
		MemoryID:      record.ID,
		VersionNumber: 1,
		Content:       "content",
		Source:        "source",
		ValidFrom:     time.Date(2026, 1, 2, 3, 4, 5, 555666777, time.UTC),
	})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.PutMemory(ctx, record); err != nil {
			return err
		}
		return tx.InsertVersion(ctx, version)
	})
	var gotRecord port.MemoryRecord
	var gotVersion domain.MemoryVersion
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		gotRecord, err = tx.CurrentMemory(ctx, record.ID)
		if err != nil {
			return err
		}
		gotVersion, err = tx.Version(ctx, record.ID, 1)
		return err
	})
	assertTime(t, "valid_from", gotRecord.ValidFrom, record.ValidFrom)
	assertTime(t, "updated_at", gotRecord.UpdatedAt, record.UpdatedAt)
	assertTime(t, "created_at", gotVersion.CreatedAt(), version.CreatedAt())
	assertTime(t, "version valid_from", gotVersion.ValidFrom(), version.ValidFrom())
	if gotRecord.ValidFrom.Format(time.RFC3339Nano) != "2026-01-02T03:04:05.123456789Z" {
		t.Errorf("stored valid_from lost precision: %s", gotRecord.ValidFrom.Format(time.RFC3339Nano))
	}

	// Text order of the stored timestamps must be time order for times one
	// nanosecond apart.
	projectID := domain.ID("project-time")
	base := time.Date(2026, 1, 2, 3, 4, 5, 111111111, time.UTC)
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		_, _, err := tx.InsertProject(ctx,
			port.ProjectRecord{ID: projectID, Version: 1, CreatedAt: base, UpdatedAt: base},
			port.ProjectLocationRecord{ID: "loc-time-first", Version: 1, Kind: port.ProjectKindPath, Path: "/tmp/one", CreatedAt: base})
		return err
	})
	type loc struct {
		id  domain.ID
		at  time.Time
		dir string
	}
	locs := []loc{
		{"loc-time-3", base.Add(3 * time.Nanosecond), "/repo/c"},
		{"loc-time-1", base.Add(1 * time.Nanosecond), "/repo/a"},
		{"loc-time-2", base.Add(2 * time.Nanosecond), "/repo/b"},
	}
	for _, l := range locs {
		inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
			_, err := tx.AddProjectLocation(ctx, port.ProjectLocationRecord{
				ID: l.id, Version: 1, ProjectID: projectID, Kind: port.ProjectKindGit,
				Path: l.dir, GitCommonDir: "/repo/.git", RemoteHint: "github.com/org/repo", CreatedAt: l.at,
			})
			return err
		})
	}
	var ordered []port.ProjectLocationRecord
	inReadTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		ordered, err = tx.ProjectLocationsByRemoteHint(ctx, "github.com/org/repo")
		return err
	})
	if len(ordered) != 3 {
		t.Fatalf("ordered len = %d, want 3", len(ordered))
	}
	wantIDs := []domain.ID{"loc-time-1", "loc-time-2", "loc-time-3"}
	gotIDs := []domain.ID{ordered[0].ID, ordered[1].ID, ordered[2].ID}
	if !reflect.DeepEqual(gotIDs, wantIDs) {
		t.Errorf("time order = %v, want %v", gotIDs, wantIDs)
	}
	assertTime(t, "location created_at", ordered[0].CreatedAt, base.Add(time.Nanosecond))
}
