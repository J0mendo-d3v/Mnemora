package app

import (
	"context"
	"reflect"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// limit semantics chosen for search: an absent limit (zero) means the default
// of 20 entries, a negative value or one above the maximum of 100 is
// invalid_input on limit. The default and the maximum are stated here so the
// contract is pinned by a test instead of living only in code.
const (
	searchDefaultLimitForTest = 20
	searchMaxLimitForTest     = 100
)

func (h *t5) search(t *testing.T, req SearchRequest) (SearchResult, error) {
	t.Helper()
	if req.Actor == (domain.Actor{}) {
		req.Actor = agentActor()
	}
	return h.agent.Search(context.Background(), req)
}

func (h *t5) saveSearch(t *testing.T, key, content, path string) SaveResult {
	t.Helper()
	res, err := h.agentSave(t, completeSave(key, content, path))
	if err != nil {
		t.Fatalf("Save(%s) = %v", key, err)
	}
	return res
}

// T12b, T44: the brief index of §12 carries every field and nothing beyond
// it; a preliminary memory is returned labelled as preliminary, and a
// decision whose confirmation is pending carries the not-confirmed data flag.
// The kernel returns data, never prose.
func TestT12bSearchReturnsBriefIndexAndPreliminaryLabel(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("search-brief", "El motor de base de datos usa SQLite en la sesion.", folder)
	req.RetrievalCue = ""
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if saved.Status != domain.StatusPreliminary {
		t.Fatalf("saved status = %q, want preliminary", saved.Status)
	}

	decision := completeSave("search-decision", "Decidimos usar SQLite como motor de la sesion.", folder)
	decision.MemoryType = domain.MemoryTypeDecision
	decisionSaved, err := h.agentSave(t, decision)
	if err != nil {
		t.Fatalf("Save decision = %v", err)
	}

	before := tableCounts(t, h.dbPath)
	res, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, before) {
		t.Errorf("search wrote to the store: %v -> %v", before, after)
	}

	// Only the brief index lives in the result: no content, source or detail.
	for _, typ := range []reflect.Type{reflect.TypeOf(SearchResult{}), reflect.TypeOf(SearchResultEntry{})} {
		for _, forbidden := range []string{"Content", "Source", "Entities", "Evidence"} {
			if _, ok := typ.FieldByName(forbidden); ok {
				t.Errorf("%s carries %s, which is detail and belongs to get", typ.Name(), forbidden)
			}
		}
	}

	var preliminary *SearchResultEntry
	for i := range res.Entries {
		if res.Entries[i].MemoryID == saved.MemoryID {
			preliminary = &res.Entries[i]
		}
	}
	if preliminary == nil {
		t.Fatalf("entries = %+v, want the preliminary memory", res.Entries)
	}
	if preliminary.RetrievalCue != "" || preliminary.MemoryType != domain.MemoryTypeSemantic ||
		preliminary.Status != domain.StatusPreliminary || preliminary.ProvenanceLevel != domain.ProvenanceDeclared {
		t.Errorf("brief entry = %+v, want retrieval_cue empty, semantic, preliminary, declared", *preliminary)
	}
	if !preliminary.Preliminary {
		t.Error("Preliminary = false on a preliminary memory (T12b)")
	}
	if preliminary.NotConfirmed {
		t.Error("NotConfirmed = true on a semantic memory, want false")
	}
	if preliminary.ValidFrom.IsZero() || preliminary.ValidUntil != nil {
		t.Errorf("validity = %v..%v, want valid_from set and valid_until nil", preliminary.ValidFrom, preliminary.ValidUntil)
	}
	if preliminary.TopicKey != "" {
		t.Errorf("TopicKey = %q, want empty when the memory has none", preliminary.TopicKey)
	}

	// The pending decision carries the not-confirmed flag as data.
	if len(res.Entries) != 2 {
		t.Fatalf("entries = %d, want the preliminary memory and the decision", len(res.Entries))
	}
	var foundDecision bool
	for _, entry := range res.Entries {
		if entry.MemoryID != decisionSaved.MemoryID {
			continue
		}
		foundDecision = true
		if entry.Status != domain.StatusActive || entry.Preliminary {
			t.Errorf("decision entry status = %q preliminary = %v, want active and not preliminary", entry.Status, entry.Preliminary)
		}
		if !entry.NotConfirmed {
			t.Error("NotConfirmed = false on a decision with decision_confirmation pending")
		}
		if entry.DecisionConfirmation != domain.DecisionPending {
			t.Errorf("DecisionConfirmation = %q, want pending", entry.DecisionConfirmation)
		}
	}
	if !foundDecision {
		t.Errorf("entries = %+v, want the decision", res.Entries)
	}
}

// T31: an old decision whose valid_until is in the future is returned by
// search; T32: a memory whose valid_until has passed is excluded by default
// without any curation having run, because validity is computed at query
// time.
func TestT31T32SearchComputesValidityAtQueryTime(t *testing.T) {
	h := newT5(t)
	clock := &fixedSearchClock{now: time.Date(2026, 3, 1, 0, 0, 0, 0, time.UTC)}
	deps := h.deps
	deps.Clock = clock
	agent := NewAgentEntry(deps)
	folder := h.folder(t, "notes")

	until := time.Date(2027, 1, 1, 0, 0, 0, 0, time.UTC)
	req := completeSave("search-validity", "El motor de base de datos usa SQLite.", folder)
	req.Actor = agentActor()
	req.MemoryType = domain.MemoryTypeDecision
	req.ValidUntil = &until
	decision, err := agent.Save(context.Background(), req)
	if err != nil {
		t.Fatalf("Save decision = %v", err)
	}

	expiredUntil := time.Date(2026, 2, 1, 0, 0, 0, 0, time.UTC)
	expiredReq := completeSave("search-expired", "El motor de base de datos usa SQLite en la memoria vieja.", folder)
	expiredReq.Actor = agentActor()
	expiredReq.ValidFrom = ptrTime(time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC))
	expiredReq.ValidUntil = &expiredUntil
	expired, err := agent.Save(context.Background(), expiredReq)
	if err != nil {
		t.Fatalf("Save expired = %v", err)
	}

	// No curation runs between the save and the search (T32).
	res, err := agent.Search(context.Background(), SearchRequest{
		Actor: agentActor(), Query: "sqlite", ProjectID: decision.ProjectID,
	})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	ids := searchEntryIDs(res)
	if !containsSearchID(ids, decision.MemoryID) {
		t.Errorf("ids = %v, want the decision with a future valid_until (T31)", ids)
	}
	if containsSearchID(ids, expired.MemoryID) {
		t.Errorf("ids = %v, expired memory must be excluded by default (T32)", ids)
	}
	if len(res.Entries) != 1 {
		t.Fatalf("entries = %d, want only the valid decision", len(res.Entries))
	}
	entry := res.Entries[0]
	if entry.ValidUntil == nil || !entry.ValidUntil.Equal(until) {
		t.Errorf("ValidUntil = %v, want %v reported in the brief index", entry.ValidUntil, until)
	}
	if entry.Status != domain.StatusActive {
		t.Errorf("Status = %q, want active: validity does not depend on curation", entry.Status)
	}
}

// A superseded memory is excluded by default and a preliminary memory is
// returned; a status_filter narrows the result.
func TestSearchExcludesSupersededAndFiltersByStatus(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	preliminary := completeSave("search-preliminary", "El motor de base de datos usa SQLite.", folder)
	preliminary.RetrievalCue = ""
	prelim, err := h.agentSave(t, preliminary)
	if err != nil {
		t.Fatalf("Save preliminary = %v", err)
	}
	active := h.saveSearch(t, "search-active", "El motor de base de datos usa SQLite en produccion.", folder)
	superseded := h.saveSearch(t, "search-superseded", "El motor de base de datos usaba SQLite antiguo.", folder)

	// Mark one memory superseded directly through the store: supersede arrives
	// in E4, so the state is seeded the way the future slice will leave it.
	if err := setSearchStatus(t, h, superseded.MemoryID, domain.StatusSuperseded); err != nil {
		t.Fatalf("mark superseded: %v", err)
	}

	defaultRes, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: active.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	ids := searchEntryIDs(defaultRes)
	if containsSearchID(ids, superseded.MemoryID) {
		t.Errorf("ids = %v, superseded memory must be excluded by default", ids)
	}
	if !containsSearchID(ids, prelim.MemoryID) || !containsSearchID(ids, active.MemoryID) {
		t.Errorf("ids = %v, want the preliminary and the active memory", ids)
	}

	filtered, err := h.search(t, SearchRequest{
		Query: "sqlite", ProjectID: active.ProjectID,
		StatusFilter: []domain.Status{domain.StatusPreliminary},
	})
	if err != nil {
		t.Fatalf("Search(status_filter) = %v", err)
	}
	ids = searchEntryIDs(filtered)
	if len(ids) != 1 || ids[0] != prelim.MemoryID {
		t.Errorf("ids = %v, want only the preliminary memory with the status_filter", ids)
	}
}

// T43: another project's memory never appears; the global memory appears
// according to scope_filter.
func TestT43SearchIsolatesProjectsAndAppliesScopeFilter(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "one")
	other := h.folder(t, "two")
	own := h.saveSearch(t, "search-own", "El motor de base de datos usa SQLite en el proyecto.", folder)
	foreign := h.saveSearch(t, "search-foreign", "El motor de base de datos usa SQLite en otro proyecto.", other)
	if own.ProjectID == foreign.ProjectID {
		t.Fatal("two folders must resolve to two project ids")
	}
	globalID := seedSearchMemory(t, h, "", domain.ScopeGlobal, "El motor de base de datos global usa SQLite.")

	cases := []struct {
		name       string
		scope      port.ScopeFilter
		wantOwn    bool
		wantGlobal bool
	}{
		{"default is both", "", true, true},
		{"both", port.ScopeFilterBoth, true, true},
		{"project", port.ScopeFilterProject, true, false},
		{"global", port.ScopeFilterGlobal, false, true},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			res, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: own.ProjectID, ScopeFilter: tc.scope})
			if err != nil {
				t.Fatalf("Search = %v", err)
			}
			ids := searchEntryIDs(res)
			if containsSearchID(ids, foreign.MemoryID) {
				t.Errorf("ids = %v, another project's memory was revealed", ids)
			}
			if got := containsSearchID(ids, own.MemoryID); got != tc.wantOwn {
				t.Errorf("contains own = %v, want %v (ids = %v)", got, tc.wantOwn, ids)
			}
			if got := containsSearchID(ids, globalID); got != tc.wantGlobal {
				t.Errorf("contains global = %v, want %v (ids = %v)", got, tc.wantGlobal, ids)
			}
		})
	}
}

// T41: search matches Spanish and English text with and without accents
// through its use case; T42: an exact code identifier in the content is found.
func TestT41T42SearchMatchesAccentsInBothLanguagesAndCodeIdentifiers(t *testing.T) {
	h := newT5(t)

	spanishFolder := h.folder(t, "spanish")
	spanish := h.saveSearch(t, "search-t41-spanish", "La sesión expira tras treinta minutos de inactividad.", spanishFolder)
	if spanish.Status != domain.StatusActive {
		t.Fatalf("Spanish save status = %q, want active", spanish.Status)
	}
	unaccentedFolder := h.folder(t, "unaccented")
	unaccented := h.saveSearch(t, "search-t41-unaccented", "La sesion expira tras treinta minutos de inactividad.", unaccentedFolder)
	englishFolder := h.folder(t, "english")
	english := h.saveSearch(t, "search-t41-english", "The naïve session expires after thirty minutes of inactivity.", englishFolder)
	codeFolder := h.folder(t, "code")
	code := h.saveSearch(t, "search-t42-code", "Si SQLITE_BUSY aparece, llama a get_or_create_user y db.QueryRowContext.", codeFolder)

	cases := []struct {
		name    string
		query   string
		project domain.ID
		want    domain.ID
	}{
		{"T41 accented query on accented Spanish memory", "sesión", spanish.ProjectID, spanish.MemoryID},
		{"T41 unaccented query on accented Spanish memory", "sesion", spanish.ProjectID, spanish.MemoryID},
		{"T41 accented query on unaccented Spanish memory", "sesión", unaccented.ProjectID, unaccented.MemoryID},
		{"T41 unaccented query on unaccented Spanish memory", "sesion", unaccented.ProjectID, unaccented.MemoryID},
		{"T41 Spanish word without accents", "inactividad", spanish.ProjectID, spanish.MemoryID},
		{"T41 English accented query", "naïve", english.ProjectID, english.MemoryID},
		{"T41 English unaccented query", "naive", english.ProjectID, english.MemoryID},
		{"T41 English word", "inactivity", english.ProjectID, english.MemoryID},
		{"T42 screaming snake identifier", "SQLITE_BUSY", code.ProjectID, code.MemoryID},
		{"T42 function identifier", "get_or_create_user", code.ProjectID, code.MemoryID},
		{"T42 method identifier", "db.QueryRowContext", code.ProjectID, code.MemoryID},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			res, err := h.search(t, SearchRequest{
				Query: tc.query, ProjectID: tc.project, ScopeFilter: port.ScopeFilterProject,
			})
			if err != nil {
				t.Fatalf("Search(%q) = %v", tc.query, err)
			}
			ids := searchEntryIDs(res)
			if len(ids) != 1 || ids[0] != tc.want {
				t.Errorf("Search(%q) ids = %v, want [%s]", tc.query, ids, tc.want)
			}
		})
	}
}

// Search matches any term of the query: a paraphrase with one absent word
// still returns the memory sharing the other words, ordered by relevance.
func TestSearchMatchesAnyQueryTermOrderedByRelevance(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	both := h.saveSearch(t, "search-both", "El motor de base de datos usa SQLite con transacciones.", folder)
	motor := h.saveSearch(t, "search-motor", "El motor usa PostgreSQL.", folder)

	res, err := h.search(t, SearchRequest{
		Query: "sqlite transacciones motor ausente", ProjectID: both.ProjectID, ScopeFilter: port.ScopeFilterProject,
	})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	ids := searchEntryIDs(res)
	if len(ids) != 2 || ids[0] != both.MemoryID || ids[1] != motor.MemoryID {
		t.Errorf("Search ids = %v, want [%s %s]: in this fixture the memory matching two terms ranks first", ids, both.MemoryID, motor.MemoryID)
	}
}

// T74, D-E2-4: include_proposals is accepted and, before proposals exist, it
// does not change the result: a normal memory saved with proposal_state none
// appears without it, and asking for proposals still returns the same memory.
func TestT74IncludeProposalsIsAcceptedAndInert(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveSearch(t, "search-normal", "El motor de base de datos usa SQLite con propuestas.", folder)

	plain, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	if ids := searchEntryIDs(plain); len(ids) != 1 || ids[0] != saved.MemoryID {
		t.Fatalf("ids = %v, want [%s]: proposal_state none is not excluded (T74)", ids, saved.MemoryID)
	}

	withProposals, err := h.search(t, SearchRequest{
		Query: "sqlite", ProjectID: saved.ProjectID, IncludeProposals: true,
	})
	if err != nil {
		t.Fatalf("Search(include_proposals) = %v", err)
	}
	if !reflect.DeepEqual(searchEntryIDs(withProposals), searchEntryIDs(plain)) {
		t.Errorf("include_proposals changed the result before proposals exist: %v vs %v",
			searchEntryIDs(withProposals), searchEntryIDs(plain))
	}
	if plain.Entries[0].ProposalState != domain.ProposalNone {
		t.Errorf("ProposalState = %q, want none", plain.Entries[0].ProposalState)
	}
}

// T120: search filtered by topic_key returns only memories with that key and
// the brief index shows the key.
func TestT120SearchFiltersByTopicKeyAndShowsIt(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	// Save through save, which rejects topic_key in this slice (D1). The key
	// is stored the way a later slice stores it, on the memory mirror through
	// the store, so the filter and the brief index can be exercised now.
	withKey := h.saveSearch(t, "search-topic", "El motor de base de datos usa SQLite con tema.", folder)
	withoutKey := h.saveSearch(t, "search-notopic", "El motor de base de datos usa SQLite sin tema.", folder)
	if err := setSearchTopicKey(t, h, withKey.MemoryID, "Base de Datos / Motor"); err != nil {
		t.Fatalf("set topic_key: %v", err)
	}

	// Both spellings filter the same memory (T118) and show the normalised key.
	for _, key := range []string{"Base de Datos / Motor", "base-de-datos/motor"} {
		res, err := h.search(t, SearchRequest{
			Query: "sqlite", ProjectID: withKey.ProjectID, ScopeFilter: port.ScopeFilterProject, TopicKey: key,
		})
		if err != nil {
			t.Fatalf("Search(topic_key=%q) = %v", key, err)
		}
		ids := searchEntryIDs(res)
		if len(ids) != 1 || ids[0] != withKey.MemoryID {
			t.Errorf("Search(topic_key=%q) = %v, want [%s]", key, ids, withKey.MemoryID)
		}
		if len(res.Entries) == 1 && res.Entries[0].TopicKey != "base-de-datos/motor" {
			t.Errorf("TopicKey = %q, want the normalised key in the brief index", res.Entries[0].TopicKey)
		}
	}

	// A memory without the key is never returned by the filter, and another
	// key returns nothing.
	for _, key := range []string{"otro/tema", "base-de-datos/motor/extra"} {
		res, err := h.search(t, SearchRequest{
			Query: "sqlite", ProjectID: withKey.ProjectID, ScopeFilter: port.ScopeFilterProject, TopicKey: key,
		})
		if err != nil {
			t.Fatalf("Search(topic_key=%q) = %v", key, err)
		}
		if len(res.Entries) != 0 {
			t.Errorf("Search(topic_key=%q) = %v, want none", key, searchEntryIDs(res))
		}
	}

	// Without the filter both memories of the project are returned, so the
	// filter really narrowed the result.
	unfiltered, err := h.search(t, SearchRequest{
		Query: "sqlite", ProjectID: withKey.ProjectID, ScopeFilter: port.ScopeFilterProject,
	})
	if err != nil {
		t.Fatalf("Search(no topic_key) = %v", err)
	}
	ids := searchEntryIDs(unfiltered)
	if len(ids) != 2 || !containsSearchID(ids, withKey.MemoryID) || !containsSearchID(ids, withoutKey.MemoryID) {
		t.Errorf("Search(no topic_key) = %v, want both project memories", ids)
	}
}

// limit: absent (zero) means the default of 20 entries, a value narrows the
// result, and a negative value or one above the maximum of 100 is
// invalid_input on limit.
func TestSearchLimitSemantics(t *testing.T) {
	h := newT5(t)
	// Seed 25 project memories in one project so the default limit is visible.
	projectID := seedProjectForSearch(t, h, "limit-project")
	for i := 0; i < 25; i++ {
		seedSearchMemory(t, h, projectID, domain.ScopeProject, "El motor de base de datos usa SQLite.")
	}

	all, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: projectID, ScopeFilter: port.ScopeFilterProject})
	if err != nil {
		t.Fatalf("Search(default limit) = %v", err)
	}
	if len(all.Entries) != searchDefaultLimitForTest {
		t.Errorf("entries with the default limit = %d, want %d", len(all.Entries), searchDefaultLimitForTest)
	}

	limited, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: projectID, ScopeFilter: port.ScopeFilterProject, Limit: 5})
	if err != nil {
		t.Fatalf("Search(limit 5) = %v", err)
	}
	if len(limited.Entries) != 5 {
		t.Errorf("entries with limit 5 = %d, want 5", len(limited.Entries))
	}

	atMax, err := h.search(t, SearchRequest{
		Query: "sqlite", ProjectID: projectID, ScopeFilter: port.ScopeFilterProject, Limit: searchMaxLimitForTest,
	})
	if err != nil {
		t.Fatalf("Search(limit max) = %v", err)
	}
	if len(atMax.Entries) != 25 {
		t.Errorf("entries with the maximum limit = %d, want all 25", len(atMax.Entries))
	}

	_, err = h.search(t, SearchRequest{
		Query: "sqlite", ProjectID: projectID, ScopeFilter: port.ScopeFilterProject, Limit: searchMaxLimitForTest + 1,
	})
	requireCode(t, err, domain.CodeInvalidInput, "limit")

	_, err = h.search(t, SearchRequest{
		Query: "sqlite", ProjectID: projectID, ScopeFilter: port.ScopeFilterProject, Limit: -1,
	})
	requireCode(t, err, domain.CodeInvalidInput, "limit")
}

// Contract validation: mandatory query and project_id, degraded inputs,
// as_of accepted from E4 (§10, §15), the other filters validated, an unknown
// project not_found and actor fields enforced the same way as the other use
// cases.
func TestSearchValidatesInputsAndActor(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveSearch(t, "search-contract", "El motor de base de datos usa SQLite.", folder)

	t.Run("mandatory fields", func(t *testing.T) {
		_, err := h.search(t, SearchRequest{Query: "   ", ProjectID: saved.ProjectID})
		requireCode(t, err, domain.CodeInvalidInput, "query")
		_, err = h.search(t, SearchRequest{Query: "sqlite", ProjectID: "   "})
		requireCode(t, err, domain.CodeInvalidInput, "project_id")
	})

	// as_of is accepted from E4 (§10, §15): a query at an instant before the
	// memory existed returns nothing instead of refusing the field. The
	// replacement labels of as_of are covered by search_as_of_test.go (T63,
	// T153, T152, T32b).
	t.Run("as_of is accepted", func(t *testing.T) {
		at := time.Date(2020, 1, 1, 0, 0, 0, 0, time.UTC)
		res, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: saved.ProjectID, AsOf: &at})
		if err != nil {
			t.Fatalf("Search(as_of in the past) = %v, want no error", err)
		}
		if len(res.Entries) != 0 {
			t.Errorf("entries = %v, want none before the memory existed", searchEntryIDs(res))
		}
	})

	t.Run("filters validated", func(t *testing.T) {
		_, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: saved.ProjectID, ScopeFilter: "everywhere"})
		requireCode(t, err, domain.CodeInvalidInput, "scope_filter")
		_, err = h.search(t, SearchRequest{
			Query: "sqlite", ProjectID: saved.ProjectID, StatusFilter: []domain.Status{"bogus"},
		})
		requireCode(t, err, domain.CodeInvalidInput, "status_filter")
		for _, key := range []string{"-", "///", " / "} {
			_, err = h.search(t, SearchRequest{Query: "sqlite", ProjectID: saved.ProjectID, TopicKey: key})
			requireCode(t, err, domain.CodeInvalidInput, "topic_key")
		}
	})

	t.Run("unknown project is not_found", func(t *testing.T) {
		_, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: "no-such-project"})
		requireCode(t, err, domain.CodeNotFound, "")
	})

	t.Run("actor rules apply to every entry point", func(t *testing.T) {
		before := tableCounts(t, h.dbPath)
		// The agent entry point forces actor_kind agent and never trusts a
		// person id from the data; it still requires an agent_id and device_id.
		_, err := h.agent.Search(context.Background(), SearchRequest{
			Actor: domain.Actor{Kind: domain.ActorPerson, PersonID: "person-1", DeviceID: "device-1"},
			Query: "sqlite", ProjectID: saved.ProjectID,
		})
		requireCode(t, err, domain.CodeInvalidInput, "agent_id")
		agentRes, err := h.agent.Search(context.Background(), SearchRequest{
			Actor: domain.Actor{Kind: domain.ActorPerson, PersonID: "person-1", AgentID: "agent-1", DeviceID: "device-1"},
			Query: "sqlite", ProjectID: saved.ProjectID,
		})
		if err != nil {
			t.Fatalf("agent entry with agent_id = %v", err)
		}
		if len(agentRes.Entries) != 1 || agentRes.Entries[0].MemoryID != saved.MemoryID {
			t.Fatalf("agent entry result = %v, want [%s]", searchEntryIDs(agentRes), saved.MemoryID)
		}
		entry := agentRes.Entries[0]
		if entry.MemoryType != domain.MemoryTypeSemantic || entry.Status != domain.StatusActive ||
			entry.ProvenanceLevel != domain.ProvenanceDeclared || entry.Preliminary || entry.NotConfirmed {
			t.Errorf("agent entry = %+v, want the active declared semantic memory with both flags false", entry)
		}
		_, err = h.trusted.Search(context.Background(), SearchRequest{
			Actor: domain.Actor{Kind: domain.ActorAgent, AgentID: "agent-1", DeviceID: "device-1"},
			Query: "sqlite", ProjectID: saved.ProjectID,
		})
		requireCode(t, err, domain.CodeInvalidInput, "person_id")
		trustedRes, err := h.trusted.Search(context.Background(), SearchRequest{
			Actor: domain.Actor{Kind: domain.ActorAgent, PersonID: "person-1", AgentID: "agent-1", DeviceID: "device-1"},
			Query: "sqlite", ProjectID: saved.ProjectID,
		})
		if err != nil {
			t.Fatalf("trusted entry with person_id = %v", err)
		}
		if len(trustedRes.Entries) != 1 || trustedRes.Entries[0].MemoryID != saved.MemoryID {
			t.Errorf("trusted entry result = %v, want [%s]", searchEntryIDs(trustedRes), saved.MemoryID)
		}
		if !reflect.DeepEqual(trustedRes, agentRes) {
			t.Errorf("trusted entry result = %+v, want the same result as the agent entry %+v", trustedRes, agentRes)
		}
		_, err = h.agent.Search(context.Background(), SearchRequest{
			Actor: domain.Actor{AgentID: "agent-1"},
			Query: "sqlite", ProjectID: saved.ProjectID,
		})
		requireCode(t, err, domain.CodeInvalidInput, "device_id")
		if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, before) {
			t.Errorf("search wrote to the store: %v -> %v", before, after)
		}
	})
}

// T14b: a secret saved in content never appears in the search result and its
// value cannot be found by searching for it; the other words still find it.
func TestT14bSearchNeverRevealsASecretValue(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	secret := fakeSecrets()[port.SecretPassword]
	req := completeSave("search-secret",
		"Para autenticar usa password = "+secret+" y revisa la sesion del motor.", folder)
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}

	hit, err := h.search(t, SearchRequest{Query: secret, ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Search(secret value) = %v", err)
	}
	if len(hit.Entries) != 0 {
		t.Errorf("Search(secret value) = %v, want none: the secret value must never enter the index", searchEntryIDs(hit))
	}

	found, err := h.search(t, SearchRequest{Query: "sesion", ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Search(sesion) = %v", err)
	}
	if ids := searchEntryIDs(found); len(ids) != 1 || ids[0] != saved.MemoryID {
		t.Errorf("Search(sesion) = %v, want [%s]", ids, saved.MemoryID)
	}
	assertSecretAbsentFromValue(t, "search result", found, secret)
}

// seedSearchMemory stores one memory with its first version directly through
// the store: save cannot create global memories or topic keys until E3/E2T3,
// so this slice seeds them the way those paths will leave them. projectID is
// ignored for a global memory.
func seedSearchMemory(t *testing.T, h *t5, projectID domain.ID, scope domain.Scope, content string) domain.ID {
	t.Helper()
	id := h.deps.IDs.NewID()
	now := h.deps.Clock.Now().UTC()
	if scope == domain.ScopeGlobal {
		projectID = ""
	}
	version, err := domain.NewVersion(domain.VersionInput{
		ID:              h.deps.IDs.NewID(),
		Version:         1,
		Actor:           agentActor(),
		CreatedAt:       now,
		MemoryID:        id,
		VersionNumber:   1,
		Content:         content,
		Source:          "agent",
		MemoryType:      domain.MemoryTypeSemantic,
		ProvenanceLevel: domain.ProvenanceDeclared,
		EpistemicStatus: domain.EpistemicObservation,
		RetrievalCue:    "cuando se pregunte por el tema",
		Relevance:       "evita repetir la investigacion",
		ValidFrom:       now,
	})
	if err != nil {
		t.Fatalf("NewVersion(seed): %v", err)
	}
	record := port.MemoryRecord{
		ID:                   id,
		Version:              1,
		ProjectID:            projectID,
		Scope:                scope,
		MemoryType:           domain.MemoryTypeSemantic,
		Status:               domain.StatusActive,
		CurrentVersion:       1,
		Authority:            domain.AuthorityAgentDeclared,
		DecisionConfirmation: domain.DecisionNotApplicable,
		ValidFrom:            now,
		UpdatedAt:            now,
	}
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.PutMemory(ctx, record); err != nil {
			return err
		}
		return tx.InsertVersion(ctx, version)
	}); err != nil {
		t.Fatalf("seed memory: %v", err)
	}
	return id
}

// seedProjectForSearch creates a project with one path location through the
// real store and returns its id, so seeded memories have a valid project.
func seedProjectForSearch(t *testing.T, h *t5, folderName string) domain.ID {
	t.Helper()
	now := h.deps.Clock.Now().UTC()
	projectID := h.deps.IDs.NewID()
	location := port.ProjectLocationRecord{
		ID:        h.deps.IDs.NewID(),
		Version:   1,
		Kind:      port.ProjectKindPath,
		Path:      h.folder(t, folderName),
		CreatedAt: now,
	}
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		_, _, err := tx.InsertProject(ctx, port.ProjectRecord{
			ID: projectID, Version: 1, CreatedAt: now, UpdatedAt: now,
		}, location)
		return err
	}); err != nil {
		t.Fatalf("seed project: %v", err)
	}
	return projectID
}

// setSearchStatus updates the lifecycle status of a memory directly, standing
// in for the supersede operation of E4.
func setSearchStatus(t *testing.T, h *t5, id domain.ID, status domain.Status) error {
	t.Helper()
	return h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		record, err := tx.CurrentMemory(ctx, id)
		if err != nil {
			return err
		}
		record.Status = status
		record.Version++
		record.UpdatedAt = h.deps.Clock.Now().UTC()
		return tx.UpdateMemory(ctx, record)
	})
}

// setSearchTopicKey stores a normalised topic key on the memory mirror,
// standing in for the update path of E2T3.
func setSearchTopicKey(t *testing.T, h *t5, id domain.ID, topicKey string) error {
	t.Helper()
	return h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		record, err := tx.CurrentMemory(ctx, id)
		if err != nil {
			return err
		}
		record.TopicKey = domain.NormalizeTopicKey(topicKey)
		record.Version++
		record.UpdatedAt = h.deps.Clock.Now().UTC()
		return tx.UpdateMemory(ctx, record)
	})
}

func ptrTime(t time.Time) *time.Time { return &t }

// fixedSearchClock is a clock pinned to an instant, so T31/T32 pin the query
// time instead of depending on the wall clock.
type fixedSearchClock struct{ now time.Time }

func (c *fixedSearchClock) Now() time.Time { return c.now }

func searchEntryIDs(res SearchResult) []domain.ID {
	out := make([]domain.ID, 0, len(res.Entries))
	for _, e := range res.Entries {
		out = append(out, e.MemoryID)
	}
	return out
}

func containsSearchID(ids []domain.ID, want domain.ID) bool {
	for _, id := range ids {
		if id == want {
			return true
		}
	}
	return false
}
