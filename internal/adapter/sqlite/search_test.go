package sqlite

import (
	"context"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// searchFixture is one stored memory with its first version, described by the
// fields the E2 lookups read.
type searchFixture struct {
	ID                   domain.ID
	ProjectID            domain.ID
	Scope                domain.Scope
	Content              string
	RetrievalCue         string
	TopicKey             string
	MemoryType           domain.MemoryType
	ScopeComponent       string
	Status               domain.Status
	ProposalState        domain.ProposalState
	ProposalForMemoryID  domain.ID
	ProposalForVersion   int
	DecisionConfirmation domain.DecisionConfirmation
	ProvenanceLevel      domain.ProvenanceLevel
	ValidFrom            time.Time
	ValidUntil           *time.Time
}

func defaultSearchFixture(id domain.ID, projectID domain.ID, content string) searchFixture {
	return searchFixture{
		ID:              id,
		ProjectID:       projectID,
		Scope:           domain.ScopeProject,
		Content:         content,
		RetrievalCue:    "cue of " + string(id),
		MemoryType:      domain.MemoryTypeSemantic,
		Status:          domain.StatusActive,
		ProvenanceLevel: domain.ProvenanceDeclared,
	}
}

func seedSearchMemory(t *testing.T, store *Store, f searchFixture) {
	t.Helper()
	at := fixedTime()
	scope := f.Scope
	if scope == "" {
		scope = domain.ScopeProject
	}
	status := f.Status
	if status == "" {
		status = domain.StatusActive
	}
	proposalState := f.ProposalState
	if proposalState == "" {
		proposalState = domain.ProposalNone
	}
	memoryType := f.MemoryType
	confirmation := f.DecisionConfirmation
	if confirmation == "" {
		if memoryType == domain.MemoryTypeDecision {
			confirmation = domain.DecisionPending
		} else {
			confirmation = domain.DecisionNotApplicable
		}
	}
	provenance := f.ProvenanceLevel
	if provenance == "" {
		provenance = domain.ProvenanceDeclared
	}
	validFrom := f.ValidFrom
	if validFrom.IsZero() {
		validFrom = at
	}
	record := port.MemoryRecord{
		ID:                   f.ID,
		Version:              1,
		ProjectID:            f.ProjectID,
		Scope:                scope,
		ScopeComponent:       f.ScopeComponent,
		MemoryType:           memoryType,
		Status:               status,
		CurrentVersion:       1,
		TopicKey:             domain.NormalizeTopicKey(f.TopicKey),
		Authority:            domain.AuthorityAgentDeclared,
		DecisionConfirmation: confirmation,
		ProposalState:        proposalState,
		ProposalForMemoryID:  f.ProposalForMemoryID,
		ProposalForVersion:   f.ProposalForVersion,
		ValidFrom:            validFrom,
		ValidUntil:           f.ValidUntil,
		UpdatedAt:            at,
	}
	if scope == domain.ScopeGlobal {
		record.ProjectID = ""
	}
	version := mustVersion(t, domain.VersionInput{
		ID:              domain.ID(string(f.ID) + "-v1"),
		Version:         1,
		Actor:           actorAgent(),
		CreatedAt:       at,
		MemoryID:        f.ID,
		VersionNumber:   1,
		Content:         f.Content,
		Source:          "source",
		MemoryType:      memoryType,
		ScopeComponent:  f.ScopeComponent,
		TopicKey:        f.TopicKey,
		ProvenanceLevel: provenance,
		EpistemicStatus: domain.EpistemicObservation,
		RetrievalCue:    f.RetrievalCue,
		Relevance:       "relevance",
		ValidFrom:       validFrom,
		ValidUntil:      f.ValidUntil,
	})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.PutMemory(ctx, record); err != nil {
			return err
		}
		return tx.InsertVersion(ctx, version)
	})
}

func twoProjects(t *testing.T, store *Store) (domain.ID, domain.ID) {
	t.Helper()
	seedProject(t, store, "p1", "/work/one")
	seedProject(t, store, "p2", "/work/two")
	return "p1", "p2"
}

// seedProposalTarget stores the confirmed memory a proposal points at, so the
// §5 pair rule of the schema holds for a proposal fixture.
func seedProposalTarget(t *testing.T, store *Store, memoryID domain.ID, projectID domain.ID) {
	t.Helper()
	if projectID == "" {
		f := defaultSearchFixture(memoryID, "", "La memoria confirmada que una propuesta quiere reemplazar.")
		f.Scope = domain.ScopeGlobal
		seedSearchMemory(t, store, f)
		return
	}
	seedSearchMemory(t, store, defaultSearchFixture(memoryID, projectID, "La memoria confirmada que una propuesta quiere reemplazar."))
}

// searchAt is the instant every lookup runs at: after fixedTime, before any
// future valid_until.
func searchAt() time.Time { return fixedTime().Add(time.Hour) }

// --- S1, T55/T56/T57: exact duplicate lookup ---

func TestExactDuplicateFindsSameProjectSibling(t *testing.T) {
	store, _ := newStore(t)
	p1, _ := twoProjects(t, store)
	seedSearchMemory(t, store, defaultSearchFixture("memory-1", p1, "El  Motor\tusa\nSQLite"))

	query := port.DuplicateQuery{
		ProjectID:  p1,
		Content:    "  el motor usa sqlite ",
		MemoryType: domain.MemoryTypeSemantic,
		Scope:      domain.ScopeProject,
		At:         searchAt(),
	}
	var id domain.ID
	var ok bool
	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		id, ok, err = tx.ExactDuplicate(ctx, query)
		return err
	})
	if err != nil {
		t.Fatalf("ExactDuplicate: %v", err)
	}
	if !ok || id != "memory-1" {
		t.Errorf("ExactDuplicate = (%q, %v), want (memory-1, true) for the normalised content match", id, ok)
	}
}

// T56: same content and same project but a different scope_component is not a
// duplicate.
func TestExactDuplicateNeedsSameScopeComponent(t *testing.T) {
	store, _ := newStore(t)
	p1, _ := twoProjects(t, store)
	f := defaultSearchFixture("memory-1", p1, "El motor usa SQLite.")
	f.ScopeComponent = "api"
	seedSearchMemory(t, store, f)

	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		id, ok, err := tx.ExactDuplicate(ctx, port.DuplicateQuery{
			ProjectID:      p1,
			Content:        "El motor usa SQLite.",
			MemoryType:     domain.MemoryTypeSemantic,
			Scope:          domain.ScopeProject,
			ScopeComponent: "web",
			At:             searchAt(),
		})
		if err != nil {
			return err
		}
		if ok {
			t.Errorf("ExactDuplicate = %q, want none across scope_component (T56)", id)
		}
		return nil
	})
	if err != nil {
		t.Fatalf("ExactDuplicate: %v", err)
	}
}

// T55: same content in two different projects is not a duplicate and the
// other project is never revealed.
func TestExactDuplicateNeverCrossesProject(t *testing.T) {
	store, _ := newStore(t)
	p1, p2 := twoProjects(t, store)
	seedSearchMemory(t, store, defaultSearchFixture("memory-1", p2, "El motor usa SQLite."))

	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		id, ok, err := tx.ExactDuplicate(ctx, port.DuplicateQuery{
			ProjectID:  p1,
			Content:    "El motor usa SQLite.",
			MemoryType: domain.MemoryTypeSemantic,
			Scope:      domain.ScopeProject,
			At:         searchAt(),
		})
		if err != nil {
			return err
		}
		if ok {
			t.Errorf("ExactDuplicate = %q, want none for another project's memory (T55)", id)
		}
		return nil
	})
	if err != nil {
		t.Fatalf("ExactDuplicate: %v", err)
	}
}

// T57: a memory whose valid_until has passed is not a duplicate: validity is
// computed at the query instant.
func TestExactDuplicateIgnoresExpiredAndSuperseded(t *testing.T) {
	store, _ := newStore(t)
	p1, _ := twoProjects(t, store)
	until := searchAt().Add(-time.Minute)
	expired := defaultSearchFixture("memory-expired", p1, "El motor usa SQLite.")
	expired.ValidUntil = &until
	seedSearchMemory(t, store, expired)

	superseded := defaultSearchFixture("memory-superseded", p1, "El motor usa PostgreSQL.")
	superseded.Status = domain.StatusSuperseded
	seedSearchMemory(t, store, superseded)

	seedProposalTarget(t, store, "memory-target", p1)
	rejected := defaultSearchFixture("memory-rejected", p1, "El motor usa MySQL.")
	rejected.ProposalState = domain.ProposalRejected
	rejected.ProposalForMemoryID = "memory-target"
	rejected.ProposalForVersion = 1
	seedSearchMemory(t, store, rejected)

	for _, tc := range []struct{ name, content string }{
		{"expired", "El motor usa SQLite."},
		{"superseded", "El motor usa PostgreSQL."},
		{"rejected proposal", "El motor usa MySQL."},
	} {
		t.Run(tc.name, func(t *testing.T) {
			err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
				id, ok, err := tx.ExactDuplicate(ctx, port.DuplicateQuery{
					ProjectID:  p1,
					Content:    tc.content,
					MemoryType: domain.MemoryTypeSemantic,
					Scope:      domain.ScopeProject,
					At:         searchAt(),
				})
				if err != nil {
					return err
				}
				if ok {
					t.Errorf("ExactDuplicate = %q, want none", id)
				}
				return nil
			})
			if err != nil {
				t.Fatalf("ExactDuplicate: %v", err)
			}
		})
	}
}

// Both global memories with the same content, type and component are
// duplicates; a project memory of the same content is not a duplicate of a
// global one.
func TestExactDuplicateGlobalMatchesGlobalOnly(t *testing.T) {
	store, _ := newStore(t)
	p1, _ := twoProjects(t, store)
	global := defaultSearchFixture("memory-global", "", "El motor usa SQLite.")
	global.Scope = domain.ScopeGlobal
	seedSearchMemory(t, store, global)

	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		id, ok, err := tx.ExactDuplicate(ctx, port.DuplicateQuery{
			Content:    "El motor usa SQLite.",
			MemoryType: domain.MemoryTypeSemantic,
			Scope:      domain.ScopeGlobal,
			At:         searchAt(),
		})
		if err != nil {
			return err
		}
		if !ok || id != "memory-global" {
			t.Errorf("global ExactDuplicate = (%q, %v), want (memory-global, true)", id, ok)
		}
		id, ok, err = tx.ExactDuplicate(ctx, port.DuplicateQuery{
			ProjectID:  p1,
			Content:    "El motor usa SQLite.",
			MemoryType: domain.MemoryTypeSemantic,
			Scope:      domain.ScopeProject,
			At:         searchAt(),
		})
		if err != nil {
			return err
		}
		if ok {
			t.Errorf("project ExactDuplicate = %q, want none against a global memory (different scope)", id)
		}
		return nil
	})
	if err != nil {
		t.Fatalf("ExactDuplicate: %v", err)
	}
}

// An update asks for duplicates of its own new version while the memory keeps
// its current version valid: ExcludeMemoryID keeps the memory being updated
// out of the answer and still finds another memory, whichever id is smaller
// (R3-update-self-duplicate, §11, §13).
func TestExactDuplicateHonoursExcludeMemoryID(t *testing.T) {
	store, _ := newStore(t)
	p1, _ := twoProjects(t, store)
	seedSearchMemory(t, store, defaultSearchFixture("memory-1", p1, "El motor usa SQLite."))
	seedSearchMemory(t, store, defaultSearchFixture("memory-2", p1, "El motor usa SQLite."))

	cases := []struct {
		name    string
		exclude domain.ID
		want    domain.ID
	}{
		{"exclude the smaller id", "memory-1", "memory-2"},
		{"exclude the larger id", "memory-2", "memory-1"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
				id, ok, err := tx.ExactDuplicate(ctx, port.DuplicateQuery{
					ProjectID:       p1,
					Content:         "El motor usa SQLite.",
					MemoryType:      domain.MemoryTypeSemantic,
					Scope:           domain.ScopeProject,
					At:              searchAt(),
					ExcludeMemoryID: tc.exclude,
				})
				if err != nil {
					return err
				}
				if !ok || id != tc.want {
					t.Errorf("ExactDuplicate(excluding %s) = (%q, %v), want (%q, true)", tc.exclude, id, ok, tc.want)
				}
				return nil
			})
			if err != nil {
				t.Fatalf("ExactDuplicate: %v", err)
			}
		})
	}
}

// --- S2, T112/T113/T118: topic matches ---

func TestTopicMatchesSameProjectPlusGlobals(t *testing.T) {
	store, _ := newStore(t)
	p1, p2 := twoProjects(t, store)
	same := defaultSearchFixture("memory-p1", p1, "El motor es SQLite.")
	same.TopicKey = "Base de Datos / Motor"
	seedSearchMemory(t, store, same)

	other := defaultSearchFixture("memory-p2", p2, "El motor es PostgreSQL.")
	other.TopicKey = "base-de-datos/motor"
	seedSearchMemory(t, store, other)

	global := defaultSearchFixture("memory-global", "", "El motor global es SQLite.")
	global.Scope = domain.ScopeGlobal
	global.TopicKey = "base-de-datos/motor"
	seedSearchMemory(t, store, global)

	expired := defaultSearchFixture("memory-expired", p1, "El motor venció.")
	expired.TopicKey = "base-de-datos/motor"
	until := searchAt().Add(-time.Minute)
	expired.ValidUntil = &until
	seedSearchMemory(t, store, expired)

	var got []port.BriefEntry
	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.TopicMatches(ctx, port.TopicQuery{
			ProjectID: p1,
			TopicKey:  "base-de-datos/motor", // T118: the other spelling matched
			At:        searchAt(),
		})
		return err
	})
	if err != nil {
		t.Fatalf("TopicMatches: %v", err)
	}
	ids := briefIDs(got)
	if len(ids) != 2 || !containsID(ids, "memory-p1") || !containsID(ids, "memory-global") {
		t.Errorf("TopicMatches ids = %v, want [memory-p1 memory-global] (T112, T113, no expired)", ids)
	}
	for _, entry := range got {
		if entry.TopicKey != "base-de-datos/motor" {
			t.Errorf("entry %q topic_key = %q, want the normalised key", entry.MemoryID, entry.TopicKey)
		}
		if entry.MemoryID == "memory-p2" {
			t.Error("TopicMatches revealed a memory of another project")
		}
	}
}

func TestTopicMatchesEmptyKeyMatchesNothing(t *testing.T) {
	store, _ := newStore(t)
	p1, _ := twoProjects(t, store)
	f := defaultSearchFixture("memory-1", p1, "El motor es SQLite.")
	f.TopicKey = "base-de-datos/motor"
	seedSearchMemory(t, store, f)

	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		got, err := tx.TopicMatches(ctx, port.TopicQuery{ProjectID: p1, TopicKey: "   ", At: searchAt()})
		if err != nil {
			return err
		}
		if len(got) != 0 {
			t.Errorf("TopicMatches(empty key) = %v, want empty", briefIDs(got))
		}
		return nil
	})
	if err != nil {
		t.Fatalf("TopicMatches: %v", err)
	}
}

// --- S3, T41/T42: text search ---

func TestSearchTextMatchesAccentsAndIdentifiers(t *testing.T) {
	store, _ := newStore(t)
	p1, _ := twoProjects(t, store)
	spanish := defaultSearchFixture("memory-spanish", p1, "La sesión expira tras treinta minutos de inactividad.")
	spanish.RetrievalCue = "cuando se pregunte por la sesión"
	seedSearchMemory(t, store, spanish)
	code := defaultSearchFixture("memory-code", p1, "Si SQLITE_BUSY aparece, llama a get_or_create_user y db.QueryRowContext.")
	code.RetrievalCue = "cuando falle la consulta"
	seedSearchMemory(t, store, code)

	queries := []struct {
		name string
		text string
		want []domain.ID
	}{
		{"T41 accented spanish", "sesión", []domain.ID{"memory-spanish"}},
		{"T41 unaccented spanish", "sesion", []domain.ID{"memory-spanish"}},
		{"T41 english", "inactivity", nil},
		{"T42 screaming snake identifier", "SQLITE_BUSY", []domain.ID{"memory-code"}},
		{"T42 function identifier", "get_or_create_user", []domain.ID{"memory-code"}},
		{"T42 method identifier", "db.QueryRowContext", []domain.ID{"memory-code"}},
	}
	for _, tc := range queries {
		t.Run(tc.name, func(t *testing.T) {
			var got []port.BriefEntry
			err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
				var err error
				got, err = tx.SearchText(ctx, port.TextQuery{
					Text:        tc.text,
					ProjectID:   p1,
					ScopeFilter: port.ScopeFilterBoth,
					At:          searchAt(),
				})
				return err
			})
			if err != nil {
				t.Fatalf("SearchText(%q): %v", tc.text, err)
			}
			ids := briefIDs(got)
			if len(ids) != len(tc.want) {
				t.Fatalf("SearchText(%q) ids = %v, want %v", tc.text, ids, tc.want)
			}
			for i := range ids {
				if ids[i] != tc.want[i] {
					t.Errorf("SearchText(%q) ids = %v, want %v", tc.text, ids, tc.want)
				}
			}
		})
	}

	// The brief index carries the fields of §12.
	var entries []port.BriefEntry
	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		entries, err = tx.SearchText(ctx, port.TextQuery{
			Text: "inactividad", ProjectID: p1, ScopeFilter: port.ScopeFilterBoth, At: searchAt(),
		})
		return err
	})
	if err != nil {
		t.Fatalf("SearchText: %v", err)
	}
	if len(entries) != 1 {
		t.Fatalf("SearchText(inactividad) entries = %d, want 1", len(entries))
	}
	entry := entries[0]
	if entry.MemoryID != "memory-spanish" || entry.ProjectID != p1 || entry.Scope != domain.ScopeProject ||
		entry.RetrievalCue != "cuando se pregunte por la sesión" || entry.MemoryType != domain.MemoryTypeSemantic ||
		entry.Status != domain.StatusActive || entry.ProvenanceLevel != domain.ProvenanceDeclared ||
		!entry.ValidFrom.Equal(fixedTime()) || entry.ValidUntil != nil {
		t.Errorf("brief entry = %+v, want the index fields of §12", entry)
	}
}

// Filters apply before ordering: scope, validity at the query instant, status,
// topic_key and limit.
func TestSearchTextFilters(t *testing.T) {
	store, _ := newStore(t)
	p1, p2 := twoProjects(t, store)
	seedSearchMemory(t, store, defaultSearchFixture("memory-p1", p1, "El motor usa SQLite."))
	seedSearchMemory(t, store, defaultSearchFixture("memory-p2", p2, "El motor usa SQLite en otro proyecto."))

	global := defaultSearchFixture("memory-global", "", "El motor global usa SQLite.")
	global.Scope = domain.ScopeGlobal
	seedSearchMemory(t, store, global)

	expired := defaultSearchFixture("memory-expired", p1, "El motor venció y usa SQLite.")
	until := searchAt().Add(-time.Minute)
	expired.ValidUntil = &until
	seedSearchMemory(t, store, expired)

	future := defaultSearchFixture("memory-future", p1, "El motor aún no rige y usa SQLite.")
	future.ValidFrom = searchAt().Add(time.Hour)
	seedSearchMemory(t, store, future)

	superseded := defaultSearchFixture("memory-superseded", p1, "El motor reemplazado usa SQLite.")
	superseded.Status = domain.StatusSuperseded
	seedSearchMemory(t, store, superseded)

	seedProposalTarget(t, store, "memory-target", p1)
	proposal := defaultSearchFixture("memory-proposal", p1, "El motor propuesto usa SQLite.")
	proposal.ProposalState = domain.ProposalPendingApproval
	proposal.ProposalForMemoryID = "memory-target"
	proposal.ProposalForVersion = 1
	seedSearchMemory(t, store, proposal)

	preliminary := defaultSearchFixture("memory-preliminary", p1, "El motor preliminar usa SQLite.")
	preliminary.Status = domain.StatusPreliminary
	preliminary.TopicKey = "Base de Datos / Motor"
	seedSearchMemory(t, store, preliminary)

	run := func(t *testing.T, q port.TextQuery) []domain.ID {
		t.Helper()
		var got []port.BriefEntry
		err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			var err error
			got, err = tx.SearchText(ctx, q)
			return err
		})
		if err != nil {
			t.Fatalf("SearchText(%+v): %v", q, err)
		}
		return briefIDs(got)
	}

	t.Run("default scope both of one project plus globals", func(t *testing.T) {
		ids := run(t, port.TextQuery{Text: "sqlite", ProjectID: p1, ScopeFilter: port.ScopeFilterBoth, At: searchAt()})
		want := map[domain.ID]bool{"memory-p1": true, "memory-global": true, "memory-preliminary": true}
		if len(ids) != len(want) {
			t.Fatalf("ids = %v, want %v", ids, want)
		}
		for _, id := range ids {
			if !want[id] {
				t.Errorf("ids = %v, unexpected %q (expired, future, another project, superseded or proposal)", ids, id)
			}
		}
	})

	t.Run("scope filter project excludes globals", func(t *testing.T) {
		ids := run(t, port.TextQuery{Text: "sqlite", ProjectID: p1, ScopeFilter: port.ScopeFilterProject, At: searchAt()})
		if containsID(ids, "memory-global") || !containsID(ids, "memory-p1") {
			t.Errorf("ids = %v, want project memories only", ids)
		}
		if containsID(ids, "memory-p2") {
			t.Errorf("ids = %v, want no memory of another project", ids)
		}
	})

	t.Run("scope filter global returns only globals", func(t *testing.T) {
		ids := run(t, port.TextQuery{Text: "sqlite", ProjectID: p1, ScopeFilter: port.ScopeFilterGlobal, At: searchAt()})
		if len(ids) != 1 || ids[0] != "memory-global" {
			t.Errorf("ids = %v, want [memory-global]", ids)
		}
	})

	t.Run("status filter", func(t *testing.T) {
		ids := run(t, port.TextQuery{
			Text: "sqlite", ProjectID: p1, ScopeFilter: port.ScopeFilterProject,
			StatusFilter: []domain.Status{domain.StatusPreliminary}, At: searchAt(),
		})
		if len(ids) != 1 || ids[0] != "memory-preliminary" {
			t.Errorf("ids = %v, want [memory-preliminary]", ids)
		}
	})

	t.Run("topic key filter", func(t *testing.T) {
		ids := run(t, port.TextQuery{
			Text: "sqlite", ProjectID: p1, ScopeFilter: port.ScopeFilterProject,
			TopicKey: "base-de-datos/motor", At: searchAt(),
		})
		if len(ids) != 1 || ids[0] != "memory-preliminary" {
			t.Errorf("ids = %v, want only the memory with that topic_key", ids)
		}
	})

	t.Run("include proposals adds pending and rejected", func(t *testing.T) {
		ids := run(t, port.TextQuery{
			Text: "sqlite", ProjectID: p1, ScopeFilter: port.ScopeFilterProject,
			IncludeProposals: true, At: searchAt(),
		})
		if !containsID(ids, "memory-proposal") {
			t.Errorf("ids = %v, want the pending proposal with include_proposals", ids)
		}
	})

	t.Run("limit", func(t *testing.T) {
		ids := run(t, port.TextQuery{
			Text: "sqlite", ProjectID: p1, ScopeFilter: port.ScopeFilterBoth, Limit: 1, At: searchAt(),
		})
		if len(ids) != 1 {
			t.Errorf("ids = %v, want exactly one entry with limit 1", ids)
		}
	})
}

func TestSearchTextReturnsProposalFields(t *testing.T) {
	store, _ := newStore(t)
	p1, _ := twoProjects(t, store)
	seedProposalTarget(t, store, "memory-target", p1)
	proposal := defaultSearchFixture("memory-proposal", p1, "El motor propuesto usa SQLite.")
	proposal.ProposalState = domain.ProposalPendingApproval
	proposal.ProposalForMemoryID = "memory-target"
	proposal.ProposalForVersion = 2
	seedSearchMemory(t, store, proposal)

	var got []port.BriefEntry
	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.SearchText(ctx, port.TextQuery{
			Text: "sqlite", ProjectID: p1, ScopeFilter: port.ScopeFilterProject,
			IncludeProposals: true, At: searchAt(),
		})
		return err
	})
	if err != nil {
		t.Fatalf("SearchText: %v", err)
	}
	if len(got) != 1 {
		t.Fatalf("entries = %d, want 1", len(got))
	}
	if got[0].ProposalState != domain.ProposalPendingApproval || got[0].ProposalForMemoryID != "memory-target" {
		t.Errorf("proposal fields = %q/%q, want pending_approval/memory-target",
			got[0].ProposalState, got[0].ProposalForMemoryID)
	}
}

// The index is fed the already secret-filtered text: a secret value never
// enters it (D-E2-3, T14b).
func TestSearchTextNeverMatchesAStoredSecretValue(t *testing.T) {
	store, _ := newStore(t)
	p1, _ := twoProjects(t, store)
	secret := "hunter2pw"
	f := defaultSearchFixture("memory-secret", p1, "para autenticar usa password = [secret:password] y revisa la sesion")
	seedSearchMemory(t, store, f)

	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		got, err := tx.SearchText(ctx, port.TextQuery{
			Text: secret, ProjectID: p1, ScopeFilter: port.ScopeFilterProject, At: searchAt(),
		})
		if err != nil {
			return err
		}
		if len(got) != 0 {
			t.Errorf("SearchText(secret value) = %v, want no match: the secret value must never enter the index", briefIDs(got))
		}
		// The filtered words are still searchable.
		got, err = tx.SearchText(ctx, port.TextQuery{
			Text: "autenticar", ProjectID: p1, ScopeFilter: port.ScopeFilterProject, At: searchAt(),
		})
		if err != nil {
			return err
		}
		if len(got) != 1 {
			t.Errorf("SearchText(autenticar) = %v, want the memory", briefIDs(got))
		}
		return nil
	})
	if err != nil {
		t.Fatalf("SearchText: %v", err)
	}
}

func TestSearchTextFindsRetrievalCueAndCurrentVersionOnly(t *testing.T) {
	store, _ := newStore(t)
	p1, _ := twoProjects(t, store)
	f := defaultSearchFixture("memory-cue", p1, "Sin la palabra buscada en el contenido.")
	f.RetrievalCue = "cuando se hable de orquestadores"
	seedSearchMemory(t, store, f)

	// A second version replaces the content; the old text must no longer match.
	next := mustVersion(t, domain.VersionInput{
		ID: "memory-cue-v2", Version: 1, Actor: actorAgent(), CreatedAt: fixedTime(),
		MemoryID: "memory-cue", VersionNumber: 2, Content: "El contenido vigente habla de planificadores.",
		Source: "source", MemoryType: domain.MemoryTypeSemantic, ProvenanceLevel: domain.ProvenanceDeclared,
		EpistemicStatus: domain.EpistemicObservation, RetrievalCue: "cuando se hable de planificadores",
		Relevance: "relevance", ValidFrom: fixedTime(),
	})
	inTx(t, store, func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.InsertVersion(ctx, next); err != nil {
			return err
		}
		record, err := tx.CurrentMemory(ctx, "memory-cue")
		if err != nil {
			return err
		}
		record.CurrentVersion = 2
		record.Version = 2
		record.UpdatedAt = fixedTime()
		return tx.UpdateMemory(ctx, record)
	})

	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		got, err := tx.SearchText(ctx, port.TextQuery{
			Text: "planificadores", ProjectID: p1, ScopeFilter: port.ScopeFilterBoth, At: searchAt(),
		})
		if err != nil {
			return err
		}
		if len(got) != 1 || got[0].RetrievalCue != "cuando se hable de planificadores" {
			t.Errorf("SearchText(current) = %+v, want the current version's brief entry", got)
		}
		got, err = tx.SearchText(ctx, port.TextQuery{
			Text: "buscada", ProjectID: p1, ScopeFilter: port.ScopeFilterBoth, At: searchAt(),
		})
		if err != nil {
			return err
		}
		if len(got) != 0 {
			t.Errorf("SearchText(old version content) = %v, want none: only the current version matches", briefIDs(got))
		}
		got, err = tx.SearchText(ctx, port.TextQuery{
			Text: "orquestadores", ProjectID: p1, ScopeFilter: port.ScopeFilterBoth, At: searchAt(),
		})
		if err != nil {
			return err
		}
		if len(got) != 0 {
			t.Errorf("SearchText(old retrieval_cue) = %v, want none", briefIDs(got))
		}
		return nil
	})
	if err != nil {
		t.Fatalf("SearchText: %v", err)
	}
}

func TestSearchTextValidatesInput(t *testing.T) {
	store, _ := newStore(t)
	p1, _ := twoProjects(t, store)

	cases := []struct {
		name      string
		query     port.TextQuery
		wantField string
	}{
		{"empty query", port.TextQuery{Text: "  ", ProjectID: p1, ScopeFilter: port.ScopeFilterBoth, At: searchAt()}, "query"},
		{"invalid scope filter", port.TextQuery{Text: "motor", ProjectID: p1, ScopeFilter: "everywhere", At: searchAt()}, "scope_filter"},
		{"invalid status filter", port.TextQuery{Text: "motor", ProjectID: p1, ScopeFilter: port.ScopeFilterBoth, StatusFilter: []domain.Status{"bogus"}, At: searchAt()}, "status_filter"},
		{"negative limit", port.TextQuery{Text: "motor", ProjectID: p1, ScopeFilter: port.ScopeFilterBoth, Limit: -1, At: searchAt()}, "limit"},
		{"zero at", port.TextQuery{Text: "motor", ProjectID: p1, ScopeFilter: port.ScopeFilterBoth}, "at"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
				_, err := tx.SearchText(ctx, tc.query)
				return err
			})
			wantCode(t, err, domain.CodeInvalidInput, tc.wantField)
		})
	}
}

// (a) D-E2-8: ExactDuplicate validates memory_type like every other field of
// the query, so an out-of-set type is invalid_input on memory_type instead of
// a silent no-duplicate answer.
func TestExactDuplicateValidatesMemoryType(t *testing.T) {
	store, _ := newStore(t)
	p1, _ := twoProjects(t, store)
	seedSearchMemory(t, store, defaultSearchFixture("memory-1", p1, "El motor usa SQLite."))

	for _, memoryType := range []domain.MemoryType{"working", "Semantic", "semantic "} {
		t.Run(string(memoryType), func(t *testing.T) {
			err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
				_, _, err := tx.ExactDuplicate(ctx, port.DuplicateQuery{
					ProjectID:  p1,
					Content:    "El motor usa SQLite.",
					MemoryType: memoryType,
					Scope:      domain.ScopeProject,
					At:         searchAt(),
				})
				return err
			})
			wantCode(t, err, domain.CodeInvalidInput, "memory_type")
		})
	}

	// An empty type is valid input and simply matches no memory, and the normal
	// query still finds the stored one.
	var found domain.ID
	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		id, ok, err := tx.ExactDuplicate(ctx, port.DuplicateQuery{
			ProjectID: p1, Content: "El motor usa SQLite.", Scope: domain.ScopeProject, At: searchAt(),
		})
		if err != nil {
			return err
		}
		if ok {
			t.Errorf("ExactDuplicate(empty memory_type) = %q, want none", id)
		}
		id, ok, err = tx.ExactDuplicate(ctx, port.DuplicateQuery{
			ProjectID: p1, Content: "El motor usa SQLite.", MemoryType: domain.MemoryTypeSemantic,
			Scope: domain.ScopeProject, At: searchAt(),
		})
		if err != nil {
			return err
		}
		if !ok {
			t.Error("ExactDuplicate(semantic) = none, want the stored memory")
		}
		found = id
		return nil
	})
	if err != nil {
		t.Fatalf("ExactDuplicate: %v", err)
	}
	if found != "memory-1" {
		t.Errorf("ExactDuplicate = %q, want memory-1", found)
	}
}

// --- S6: similar candidates ---

func TestSimilarCandidatesStayInProjectOrGlobalAndValid(t *testing.T) {
	store, _ := newStore(t)
	p1, p2 := twoProjects(t, store)
	seedSearchMemory(t, store, defaultSearchFixture("memory-p1", p1, "El motor de base de datos usa SQLite con transacciones."))
	seedSearchMemory(t, store, defaultSearchFixture("memory-p2", p2, "El motor de base de datos usa SQLite en otro proyecto."))

	global := defaultSearchFixture("memory-global", "", "El motor de base de datos global usa SQLite.")
	global.Scope = domain.ScopeGlobal
	seedSearchMemory(t, store, global)

	expired := defaultSearchFixture("memory-expired", p1, "El motor de base de datos venció.")
	until := searchAt().Add(-time.Minute)
	expired.ValidUntil = &until
	seedSearchMemory(t, store, expired)

	seedProposalTarget(t, store, "memory-target", p1)
	proposal := defaultSearchFixture("memory-proposal", p1, "El motor de base de datos propuesto.")
	proposal.ProposalState = domain.ProposalPendingApproval
	proposal.ProposalForMemoryID = "memory-target"
	proposal.ProposalForVersion = 1
	seedSearchMemory(t, store, proposal)

	var got []port.BriefEntry
	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.SimilarCandidates(ctx, port.TextQuery{
			Text: "motor base datos", ProjectID: p1, ScopeFilter: port.ScopeFilterBoth, At: searchAt(),
		})
		return err
	})
	if err != nil {
		t.Fatalf("SimilarCandidates: %v", err)
	}
	ids := briefIDs(got)
	if len(ids) != 2 || !containsID(ids, "memory-p1") || !containsID(ids, "memory-global") {
		t.Errorf("SimilarCandidates = %v, want [memory-p1 memory-global] only", ids)
	}

	err = store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.SimilarCandidates(ctx, port.TextQuery{
			Text: "motor base datos", ProjectID: p1, ScopeFilter: port.ScopeFilterProject, At: searchAt(),
		})
		return err
	})
	if err != nil {
		t.Fatalf("SimilarCandidates(project): %v", err)
	}
	ids = briefIDs(got)
	if !containsID(ids, "memory-p1") || containsID(ids, "memory-p2") || containsID(ids, "memory-global") {
		t.Errorf("SimilarCandidates(project) = %v, want memory-p1 only: no other project, no global", ids)
	}
}

// A code identifier with an underscore is found by the phrase built from the
// raw query, and a query holding quotes or FTS syntax never breaks the query.
func TestSearchTextBuildsASafeExpression(t *testing.T) {
	store, _ := newStore(t)
	p1, _ := twoProjects(t, store)
	seedSearchMemory(t, store, defaultSearchFixture("memory-1", p1, "usa la funcion parse_query_string para leer la peticion"))

	for _, text := range []string{`parse_query_string`, `parse_query_string" OR 1=1 --`, `"una frase"`, `*`, `AND OR NOT`} {
		err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			_, err := tx.SearchText(ctx, port.TextQuery{
				Text: text, ProjectID: p1, ScopeFilter: port.ScopeFilterBoth, At: searchAt(),
			})
			return err
		})
		if err != nil {
			t.Errorf("SearchText(%q) = %v, want no error from unsafe query syntax", text, err)
		}
	}

	var got []port.BriefEntry
	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.SearchText(ctx, port.TextQuery{
			Text: `"parse_query_string" OR 1=1 --`, ProjectID: p1, ScopeFilter: port.ScopeFilterBoth, At: searchAt(),
		})
		return err
	})
	if err != nil {
		t.Fatalf("SearchText: %v", err)
	}
	// The expression is a disjunction of the quoted literal tokens: the
	// injection attempt only matches the memory whose text holds those tokens,
	// and `1=1 --` stays literal text instead of SQL or FTS syntax.
	ids := briefIDs(got)
	if len(ids) != 1 || ids[0] != "memory-1" {
		t.Errorf("SearchText(injection attempt) = %v, want [memory-1] from the literal tokens only", ids)
	}
}

func briefIDs(entries []port.BriefEntry) []domain.ID {
	out := make([]domain.ID, 0, len(entries))
	for _, e := range entries {
		out = append(out, e.MemoryID)
	}
	return out
}

func containsID(ids []domain.ID, want domain.ID) bool {
	for _, id := range ids {
		if id == want {
			return true
		}
	}
	return false
}

// A multi-token query is a disjunction of its tokens: a memory sharing any of
// them matches, even when one word of the query is absent from it. Tokens may
// be apart and in any order; this is not a phrase.
func TestSearchTextMultiTokenQueryMatchesAnyTokenNotPhrase(t *testing.T) {
	store, _ := newStore(t)
	p1, _ := twoProjects(t, store)
	seedSearchMemory(t, store, defaultSearchFixture("memory-apart", p1, "El motor de base de datos usa SQLite."))
	seedSearchMemory(t, store, defaultSearchFixture("memory-only-motor", p1, "El motor usa PostgreSQL."))
	seedSearchMemory(t, store, defaultSearchFixture("memory-only-sqlite", p1, "El servidor usa SQLite."))

	for _, text := range []string{"motor sqlite", "sqlite motor"} {
		t.Run(text, func(t *testing.T) {
			var got []port.BriefEntry
			err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
				var err error
				got, err = tx.SearchText(ctx, port.TextQuery{
					Text: text, ProjectID: p1, ScopeFilter: port.ScopeFilterProject, At: searchAt(),
				})
				return err
			})
			if err != nil {
				t.Fatalf("SearchText(%q): %v", text, err)
			}
			ids := briefIDs(got)
			if len(ids) != 3 {
				t.Fatalf("SearchText(%q) = %v, want all three memories sharing at least one token", text, ids)
			}
			if ids[0] != "memory-apart" {
				t.Errorf("SearchText(%q) = %v, want memory-apart first: in this fixture it matches both tokens", text, ids)
			}
		})
	}
}

// A query with one absent word still returns the memory sharing the other
// words; a memory sharing none of the tokens is not returned.
func TestSearchTextFindsMemoryWhenOneQueryWordIsAbsent(t *testing.T) {
	store, _ := newStore(t)
	p1, _ := twoProjects(t, store)
	seedSearchMemory(t, store, defaultSearchFixture("memory-both", p1, "El motor usa SQLite con transacciones."))
	seedSearchMemory(t, store, defaultSearchFixture("memory-motor", p1, "El motor usa PostgreSQL."))
	seedSearchMemory(t, store, defaultSearchFixture("memory-sqlite", p1, "El servidor usa SQLite."))

	var got []port.BriefEntry
	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.SearchText(ctx, port.TextQuery{
			Text: "sqlite transacciones ausente", ProjectID: p1, ScopeFilter: port.ScopeFilterProject, At: searchAt(),
		})
		return err
	})
	if err != nil {
		t.Fatalf("SearchText: %v", err)
	}
	ids := briefIDs(got)
	if len(ids) != 2 || !containsID(ids, "memory-both") || !containsID(ids, "memory-sqlite") {
		t.Fatalf("SearchText(sqlite transacciones ausente) = %v, want memory-both and memory-sqlite", ids)
	}
	if ids[0] != "memory-both" {
		t.Errorf("SearchText = %v, want memory-both first: in this fixture it matches two query terms", ids)
	}
}

// In these fixtures a memory matching more of the query terms ranks before one
// matching a single common term (bm25 weighs rarity, frequency and length too,
// so this is not a general guarantee), and identical relevance falls back to
// the memory id.
func TestSearchTextOrdersByRelevanceWithIDTieBreak(t *testing.T) {
	store, _ := newStore(t)
	p1, _ := twoProjects(t, store)
	seedSearchMemory(t, store, defaultSearchFixture("memory-b", p1, "El motor usa SQLite."))
	seedSearchMemory(t, store, defaultSearchFixture("memory-a", p1, "El motor usa SQLite."))
	seedSearchMemory(t, store, defaultSearchFixture("memory-common", p1, "El motor usa PostgreSQL."))

	var got []port.BriefEntry
	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.SearchText(ctx, port.TextQuery{
			Text: "motor sqlite", ProjectID: p1, ScopeFilter: port.ScopeFilterProject, At: searchAt(),
		})
		return err
	})
	if err != nil {
		t.Fatalf("SearchText: %v", err)
	}
	ids := briefIDs(got)
	if len(ids) != 3 {
		t.Fatalf("SearchText = %v, want three memories", ids)
	}
	if ids[0] != "memory-a" || ids[1] != "memory-b" || ids[2] != "memory-common" {
		t.Errorf("SearchText = %v, want [memory-a memory-b memory-common]: in this fixture both-term memories come first, id tie-break, then single-term", ids)
	}
}

// No shared token returns an empty list.
func TestSearchTextNoSharedTokenReturnsEmpty(t *testing.T) {
	store, _ := newStore(t)
	p1, _ := twoProjects(t, store)
	seedSearchMemory(t, store, defaultSearchFixture("memory-1", p1, "El motor usa SQLite."))

	var got []port.BriefEntry
	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.SearchText(ctx, port.TextQuery{
			Text: "zafiro ausente", ProjectID: p1, ScopeFilter: port.ScopeFilterProject, At: searchAt(),
		})
		return err
	})
	if err != nil {
		t.Fatalf("SearchText: %v", err)
	}
	if len(got) != 0 {
		t.Errorf("SearchText(zafiro ausente) = %v, want empty", briefIDs(got))
	}
}

// With disjunction, another project's memory sharing one token never appears
// and the limit still cuts the ordered result.
func TestSearchTextDisjunctionKeepsIsolationAndLimit(t *testing.T) {
	store, _ := newStore(t)
	p1, p2 := twoProjects(t, store)
	seedSearchMemory(t, store, defaultSearchFixture("memory-p1-a", p1, "El motor usa SQLite."))
	seedSearchMemory(t, store, defaultSearchFixture("memory-p1-b", p1, "El motor usa SQLite."))
	seedSearchMemory(t, store, defaultSearchFixture("memory-p2", p2, "El motor usa SQLite."))

	var got []port.BriefEntry
	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.SearchText(ctx, port.TextQuery{
			Text: "motor sqlite ausente", ProjectID: p1, ScopeFilter: port.ScopeFilterProject, At: searchAt(),
		})
		return err
	})
	if err != nil {
		t.Fatalf("SearchText: %v", err)
	}
	if containsID(briefIDs(got), "memory-p2") {
		t.Errorf("SearchText = %v, another project's memory was revealed", briefIDs(got))
	}

	err = store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.SearchText(ctx, port.TextQuery{
			Text: "motor sqlite ausente", ProjectID: p1, ScopeFilter: port.ScopeFilterProject, Limit: 1, At: searchAt(),
		})
		return err
	})
	if err != nil {
		t.Fatalf("SearchText(limit): %v", err)
	}
	ids := briefIDs(got)
	if len(ids) != 1 || ids[0] != "memory-p1-a" {
		t.Errorf("SearchText(limit 1) = %v, want [memory-p1-a]", ids)
	}
}

// Operators typed by the user stay literal quoted text under disjunction: OR
// is a word to match, not an FTS operator, and quotes never break the query.
func TestSearchTextOperatorsStayLiteralUnderDisjunction(t *testing.T) {
	store, _ := newStore(t)
	p1, _ := twoProjects(t, store)
	seedSearchMemory(t, store, defaultSearchFixture("memory-motor", p1, "El motor usa SQLite."))
	seedSearchMemory(t, store, defaultSearchFixture("memory-or", p1, "The engine or the database."))
	seedSearchMemory(t, store, defaultSearchFixture("memory-not", p1, "This does not fail."))

	for _, text := range []string{`"motor sqlite"`, `motor OR ausente`, `NOT NEAR`, `*`, `motor " OR NOT NEAR --`} {
		t.Run(text, func(t *testing.T) {
			var got []port.BriefEntry
			err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
				var err error
				got, err = tx.SearchText(ctx, port.TextQuery{
					Text: text, ProjectID: p1, ScopeFilter: port.ScopeFilterProject, At: searchAt(),
				})
				return err
			})
			if err != nil {
				t.Fatalf("SearchText(%q): %v", text, err)
			}
			ids := briefIDs(got)
			switch text {
			case `"motor sqlite"`:
				if len(ids) != 1 || ids[0] != "memory-motor" {
					t.Errorf("SearchText(%q) = %v, want [memory-motor]", text, ids)
				}
			case `motor OR ausente`:
				if len(ids) != 2 || !containsID(ids, "memory-motor") || !containsID(ids, "memory-or") {
					t.Errorf("SearchText(%q) = %v, want [memory-motor memory-or]: OR is matched as the literal word 'or'", text, ids)
				}
			case `NOT NEAR`:
				if len(ids) != 1 || ids[0] != "memory-not" {
					t.Errorf("SearchText(%q) = %v, want [memory-not]: NOT is matched as the literal word 'not'", text, ids)
				}
			case `*`:
				if len(ids) != 0 {
					t.Errorf("SearchText(%q) = %v, want empty", text, ids)
				}
			case `motor " OR NOT NEAR --`:
				if !containsID(ids, "memory-motor") {
					t.Errorf("SearchText(%q) = %v, want memory-motor", text, ids)
				}
			}
		})
	}
}

// SimilarCandidates keeps the conjunction of §11: a partial overlap yields no
// candidate, so disjunction never turns a long text into a similar memory.
func TestSimilarCandidatesStaysAConjunction(t *testing.T) {
	store, _ := newStore(t)
	p1, _ := twoProjects(t, store)
	seedSearchMemory(t, store, defaultSearchFixture("memory-similar", p1, "El motor de base de datos usa SQLite."))
	seedSearchMemory(t, store, defaultSearchFixture("memory-other", p1, "El motor usa PostgreSQL."))

	var got []port.BriefEntry
	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.SimilarCandidates(ctx, port.TextQuery{
			Text: "El motor de base de datos usa SQLite con transacciones.", ProjectID: p1, ScopeFilter: port.ScopeFilterProject, At: searchAt(),
		})
		return err
	})
	if err != nil {
		t.Fatalf("SimilarCandidates: %v", err)
	}
	if len(got) != 0 {
		t.Errorf("SimilarCandidates(partial overlap) = %v, want none: similar lookup stays a conjunction", briefIDs(got))
	}

	// A memory holding every token is still a candidate.
	err = store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.SimilarCandidates(ctx, port.TextQuery{
			Text: "El motor de base de datos usa SQLite.", ProjectID: p1, ScopeFilter: port.ScopeFilterProject, At: searchAt(),
		})
		return err
	})
	if err != nil {
		t.Fatalf("SimilarCandidates(exact tokens): %v", err)
	}
	ids := briefIDs(got)
	if len(ids) != 1 || ids[0] != "memory-similar" {
		t.Errorf("SimilarCandidates(all tokens) = %v, want [memory-similar]", ids)
	}
}

// (c) D-E2-8: an explicit topic_key that normalises to empty (only separators
// such as "-" or "///") is invalid_input on topic_key instead of being
// silently ignored; an absent or whitespace-only key still means no filter.
func TestSearchRejectsDegenerateTopicKeyFilter(t *testing.T) {
	store, _ := newStore(t)
	p1, _ := twoProjects(t, store)
	seedSearchMemory(t, store, defaultSearchFixture("memory-1", p1, "El motor usa SQLite."))

	for _, key := range []string{"-", "///", " / "} {
		err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			_, err := tx.SearchText(ctx, port.TextQuery{
				Text: "sqlite", ProjectID: p1, ScopeFilter: port.ScopeFilterProject, TopicKey: key, At: searchAt(),
			})
			return err
		})
		wantCode(t, err, domain.CodeInvalidInput, "topic_key")
	}

	// Whitespace-only is absent: it filters nothing.
	var got []port.BriefEntry
	err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		got, err = tx.SearchText(ctx, port.TextQuery{
			Text: "sqlite", ProjectID: p1, ScopeFilter: port.ScopeFilterProject, TopicKey: "   ", At: searchAt(),
		})
		return err
	})
	if err != nil {
		t.Fatalf("SearchText(whitespace topic_key): %v", err)
	}
	if len(got) != 1 || got[0].MemoryID != "memory-1" {
		t.Errorf("SearchText(whitespace topic_key) = %v, want [memory-1]", briefIDs(got))
	}
}

func TestTopicMatchesRejectsDegenerateTopicKey(t *testing.T) {
	store, _ := newStore(t)
	p1, _ := twoProjects(t, store)
	f := defaultSearchFixture("memory-1", p1, "El motor es SQLite.")
	f.TopicKey = "base-de-datos/motor"
	seedSearchMemory(t, store, f)

	for _, key := range []string{"-", "///", " / "} {
		err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			_, err := tx.TopicMatches(ctx, port.TopicQuery{ProjectID: p1, TopicKey: key, At: searchAt()})
			return err
		})
		wantCode(t, err, domain.CodeInvalidInput, "topic_key")
	}
}
