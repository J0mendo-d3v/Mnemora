package app

import (
	"reflect"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// saveCited stores one complete, non-confirmed memory with origin cited
// through the trusted client entry point, which is the only path that can
// create cited provenance (S2, §5, §15).
func (h *t5) saveCited(t *testing.T, key, content, folder string) SaveResult {
	t.Helper()
	req := completeSave(key, content, folder)
	req.ProvenanceLevel = domain.ProvenanceCited
	res, err := h.trustedSave(t, req)
	if err != nil {
		t.Fatalf("trusted Save(cited %s) = %v", key, err)
	}
	return res
}

// T50 (§5, S2): an agent update of the content of a cited memory creates a new
// version born declared with authority agent_declared; the new version never
// inherits cited.
func TestT50AgentContentChangeOnCitedMemoryIsDeclared(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveCited(t, "t50", "El motor de base de datos usa SQLite.", folder)
	if saved.ProvenanceLevel != domain.ProvenanceCited || saved.Authority != domain.AuthorityUserCited {
		t.Fatalf("fixture = provenance %q authority %q, want cited/user_cited", saved.ProvenanceLevel, saved.Authority)
	}

	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t50-update",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("El motor de base de datos usa PostgreSQL."),
	})
	if err != nil {
		t.Fatalf("agent Update(content) = %v", err)
	}
	if res.Version != 2 || res.UnchangedVersion {
		t.Fatalf("Update = version %d unchanged %v, want new version 2", res.Version, res.UnchangedVersion)
	}
	if res.ProvenanceLevel != domain.ProvenanceDeclared || res.Authority != domain.AuthorityAgentDeclared {
		t.Errorf("Update provenance/authority = %q/%q, want declared/agent_declared",
			res.ProvenanceLevel, res.Authority)
	}

	got := h.get(t, saved.MemoryID)
	if got.Version != 2 || got.ProvenanceLevel != domain.ProvenanceDeclared ||
		got.Authority != domain.AuthorityAgentDeclared {
		t.Errorf("get = version %d provenance %q authority %q, want 2/declared/agent_declared",
			got.Version, got.ProvenanceLevel, got.Authority)
	}
	hist := h.history(t, saved.MemoryID)
	if len(hist.Versions) != 2 {
		t.Fatalf("history versions = %d, want 2", len(hist.Versions))
	}
	if hist.Versions[0].ProvenanceLevel != domain.ProvenanceCited {
		t.Errorf("version 1 provenance = %q, want cited untouched", hist.Versions[0].ProvenanceLevel)
	}
	if hist.Versions[1].ProvenanceLevel != domain.ProvenanceDeclared {
		t.Errorf("version 2 provenance = %q, want declared", hist.Versions[1].ProvenanceLevel)
	}
	if !reflect.DeepEqual(hist.Versions[1].ChangedFields, []string{"content", "provenance_level"}) {
		t.Errorf("version 2 ChangedFields = %#v, want [content provenance_level]", hist.Versions[1].ChangedFields)
	}
}

// T123 (§5, S2): an agent changing only scope_component or only topic_key of a
// cited non-confirmed memory creates a new version that keeps origin cited and
// authority user_cited, and history shows the change.
func TestT123AgentKeyOnlyChangeOnCitedMemoryKeepsCited(t *testing.T) {
	cases := []struct {
		name  string
		apply func(*UpdateRequest)
		field string
	}{
		{"scope_component", func(r *UpdateRequest) { r.ScopeComponent = ptr("motor") }, "scope_component"},
		{"topic_key", func(r *UpdateRequest) { r.TopicKey = ptr("base-de-datos/motor") }, "topic_key"},
		{"both", func(r *UpdateRequest) {
			r.TopicKey = ptr("base-de-datos/motor")
			r.ScopeComponent = ptr("motor")
		}, ""},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			h := newT5(t)
			folder := h.folder(t, "notes")
			req := completeSave("t123-"+tc.name, "El motor de base de datos usa SQLite.", folder)
			req.ProvenanceLevel = domain.ProvenanceCited
			req.ScopeComponent = "base"
			saved, err := h.trustedSave(t, req)
			if err != nil {
				t.Fatalf("trusted Save(cited) = %v", err)
			}

			update := UpdateRequest{
				IdempotencyKey:  "t123-update-" + tc.name,
				MemoryID:        saved.MemoryID,
				ExpectedVersion: 1,
			}
			tc.apply(&update)
			res, err := h.agentUpdate(t, update)
			if err != nil {
				t.Fatalf("agent Update(%s) = %v", tc.name, err)
			}
			if res.Version != 2 || res.UnchangedVersion {
				t.Fatalf("Update = version %d unchanged %v, want new version 2", res.Version, res.UnchangedVersion)
			}
			if res.ProvenanceLevel != domain.ProvenanceCited || res.Authority != domain.AuthorityUserCited {
				t.Errorf("Update provenance/authority = %q/%q, want cited/user_cited",
					res.ProvenanceLevel, res.Authority)
			}

			got := h.get(t, saved.MemoryID)
			if got.Version != 2 || got.ProvenanceLevel != domain.ProvenanceCited ||
				got.Authority != domain.AuthorityUserCited {
				t.Errorf("get = version %d provenance %q authority %q, want 2/cited/user_cited",
					got.Version, got.ProvenanceLevel, got.Authority)
			}
			hist := h.history(t, saved.MemoryID)
			if len(hist.Versions) != 2 {
				t.Fatalf("history versions = %d, want 2", len(hist.Versions))
			}
			v2 := hist.Versions[1]
			if v2.ProvenanceLevel != domain.ProvenanceCited {
				t.Errorf("version 2 provenance = %q, want cited", v2.ProvenanceLevel)
			}
			if tc.field != "" && !reflect.DeepEqual(v2.ChangedFields, []string{tc.field}) {
				t.Errorf("version 2 ChangedFields = %#v, want [%s]", v2.ChangedFields, tc.field)
			}
			if tc.name == "scope_component" && v2.ScopeComponent != "motor" {
				t.Errorf("version 2 ScopeComponent = %q, want motor", v2.ScopeComponent)
			}
			if tc.name == "topic_key" && v2.TopicKey != "base-de-datos/motor" {
				t.Errorf("version 2 TopicKey = %q, want base-de-datos/motor", v2.TopicKey)
			}
		})
	}
}

// T124 (§5, S2): an agent changing the content of a cited non-confirmed
// decision creates a new version born declared; the key-only exception does
// not apply and the pending approval case follows the new version.
func TestT124AgentContentChangeOnCitedUnconfirmedDecisionIsDeclared(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("t124", "Decidimos usar SQLite como motor.", folder)
	req.MemoryType = domain.MemoryTypeDecision
	req.ProvenanceLevel = domain.ProvenanceCited
	saved, err := h.trustedSave(t, req)
	if err != nil {
		t.Fatalf("trusted Save(cited decision) = %v", err)
	}
	if saved.PendingCaseID.IsEmpty() {
		t.Fatal("fixture PendingCaseID is empty, want the unconfirmed_decision case")
	}

	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t124-update",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("Decidimos usar PostgreSQL como motor."),
		TopicKey:        ptr("base-de-datos/motor"),
	})
	if err != nil {
		t.Fatalf("agent Update(content and topic_key) = %v", err)
	}
	if res.Version != 2 || res.UnchangedVersion {
		t.Fatalf("Update = version %d unchanged %v, want new version 2", res.Version, res.UnchangedVersion)
	}
	if res.ProvenanceLevel != domain.ProvenanceDeclared || res.Authority != domain.AuthorityAgentDeclared {
		t.Errorf("Update provenance/authority = %q/%q, want declared/agent_declared",
			res.ProvenanceLevel, res.Authority)
	}
	if res.PendingCaseID != saved.PendingCaseID {
		t.Errorf("PendingCaseID = %q, want the pending approval case %q", res.PendingCaseID, saved.PendingCaseID)
	}
	got := h.get(t, saved.MemoryID)
	if got.Version != 2 || got.ProvenanceLevel != domain.ProvenanceDeclared ||
		got.Authority != domain.AuthorityAgentDeclared {
		t.Errorf("get = version %d provenance %q authority %q, want 2/declared/agent_declared",
			got.Version, got.ProvenanceLevel, got.Authority)
	}
	if len(got.OpenCases) != 1 || got.OpenCases[0].CaseID != saved.PendingCaseID ||
		got.OpenCases[0].ProposedForVersion != 2 {
		t.Errorf("get OpenCases = %+v, want the open case on version 2", got.OpenCases)
	}
	hist := h.history(t, saved.MemoryID)
	if len(hist.Versions) != 2 || hist.Versions[0].ProvenanceLevel != domain.ProvenanceCited ||
		hist.Versions[1].ProvenanceLevel != domain.ProvenanceDeclared {
		t.Errorf("history versions = %+v, want v1 cited and v2 declared", hist.Versions)
	}
}

// T125 (§5, S1, S2): changing scope_component of a cited non-confirmed memory
// inserts a new version; history keeps the previous component immutable in its
// version while the current one shows the new value.
func TestT125ScopeComponentChangeKeepsPreviousComponentInHistory(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("t125", "El motor de base de datos usa SQLite.", folder)
	req.ProvenanceLevel = domain.ProvenanceCited
	req.ScopeComponent = "base"
	saved, err := h.trustedSave(t, req)
	if err != nil {
		t.Fatalf("trusted Save(cited) = %v", err)
	}

	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t125-update",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		ScopeComponent:  ptr("motor"),
	}); err != nil {
		t.Fatalf("agent Update(scope_component) = %v", err)
	}

	got := h.get(t, saved.MemoryID)
	if got.Version != 2 || got.ScopeComponent != "motor" {
		t.Errorf("get = version %d scope_component %q, want 2/motor", got.Version, got.ScopeComponent)
	}
	hist := h.history(t, saved.MemoryID)
	if len(hist.Versions) != 2 {
		t.Fatalf("history versions = %d, want 2", len(hist.Versions))
	}
	if hist.Versions[0].ScopeComponent != "base" {
		t.Errorf("version 1 ScopeComponent = %q, want base preserved immutable", hist.Versions[0].ScopeComponent)
	}
	if hist.Versions[1].ScopeComponent != "motor" {
		t.Errorf("version 2 ScopeComponent = %q, want motor", hist.Versions[1].ScopeComponent)
	}
	if hist.Versions[0].ProvenanceLevel != domain.ProvenanceCited ||
		hist.Versions[1].ProvenanceLevel != domain.ProvenanceCited {
		t.Errorf("history provenance = v1 %q v2 %q, want cited on both",
			hist.Versions[0].ProvenanceLevel, hist.Versions[1].ProvenanceLevel)
	}
}

// PRESERVE (§5, S2): the provenance rule of E3T6 changes nothing for a memory
// the agent itself declared: a key-only change still creates a new declared
// version, and the memory's content change still applies to the same field set.
func TestE3T6AgentKeyOnlyChangeOnDeclaredMemoryStaysDeclared(t *testing.T) {
	h := newT5(t)
	saved := h.saveOne(t, "t6-declared", "El motor de base de datos usa SQLite.")
	if saved.ProvenanceLevel != domain.ProvenanceDeclared {
		t.Fatalf("fixture provenance = %q, want declared", saved.ProvenanceLevel)
	}
	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t6-declared-update",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		ScopeComponent:  ptr("motor"),
		TopicKey:        ptr("base-de-datos/motor"),
	})
	if err != nil {
		t.Fatalf("agent Update(key only) = %v", err)
	}
	if res.Version != 2 || res.UnchangedVersion {
		t.Fatalf("Update = version %d unchanged %v, want new version 2", res.Version, res.UnchangedVersion)
	}
	if res.ProvenanceLevel != domain.ProvenanceDeclared || res.Authority != domain.AuthorityAgentDeclared {
		t.Errorf("Update provenance/authority = %q/%q, want declared/agent_declared", res.ProvenanceLevel, res.Authority)
	}
	if !reflect.DeepEqual(res.ChangedFields, []string{"topic_key", "scope_component"}) {
		t.Errorf("ChangedFields = %#v, want [topic_key scope_component]", res.ChangedFields)
	}
	if got := h.get(t, saved.MemoryID); got.Version != 2 ||
		got.ProvenanceLevel != domain.ProvenanceDeclared || got.Authority != domain.AuthorityAgentDeclared {
		t.Errorf("get = version %d provenance %q authority %q, want 2/declared/agent_declared",
			got.Version, got.ProvenanceLevel, got.Authority)
	}
}

// T137 (§5, S2): an agent changing only topic_key or scope_component of a
// selected memory that is not a confirmed decision creates a new version with
// origin selected and authority user_confirmed; history shows the change.
func TestT137AgentKeyOnlyChangeOnSelectedNonDecisionKeepsSelected(t *testing.T) {
	cases := []struct {
		name  string
		apply func(*UpdateRequest)
		field string
	}{
		{"topic_key", func(r *UpdateRequest) { r.TopicKey = ptr("base-de-datos/motor") }, "topic_key"},
		{"scope_component", func(r *UpdateRequest) { r.ScopeComponent = ptr("motor") }, "scope_component"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			h := newT5(t)
			folder := h.folder(t, "notes")
			saved, err := h.trustedSave(t, completeSave("t137-"+tc.name, "El motor de base de datos usa SQLite.", folder))
			if err != nil {
				t.Fatalf("trusted Save(selected) = %v", err)
			}
			if saved.ProvenanceLevel != domain.ProvenanceSelected || saved.Authority != domain.AuthorityUserConfirmed {
				t.Fatalf("fixture = provenance %q authority %q, want selected/user_confirmed",
					saved.ProvenanceLevel, saved.Authority)
			}

			update := UpdateRequest{
				IdempotencyKey:  "t137-update-" + tc.name,
				MemoryID:        saved.MemoryID,
				ExpectedVersion: 1,
			}
			tc.apply(&update)
			res, err := h.agentUpdate(t, update)
			if err != nil {
				t.Fatalf("agent Update(%s) = %v", tc.name, err)
			}
			if res.Version != 2 || res.UnchangedVersion {
				t.Fatalf("Update = version %d unchanged %v, want new version 2", res.Version, res.UnchangedVersion)
			}
			if res.ProvenanceLevel != domain.ProvenanceSelected || res.Authority != domain.AuthorityUserConfirmed {
				t.Errorf("Update provenance/authority = %q/%q, want selected/user_confirmed",
					res.ProvenanceLevel, res.Authority)
			}

			got := h.get(t, saved.MemoryID)
			if got.Version != 2 || got.ProvenanceLevel != domain.ProvenanceSelected ||
				got.Authority != domain.AuthorityUserConfirmed {
				t.Errorf("get = version %d provenance %q authority %q, want 2/selected/user_confirmed",
					got.Version, got.ProvenanceLevel, got.Authority)
			}
			hist := h.history(t, saved.MemoryID)
			if len(hist.Versions) != 2 {
				t.Fatalf("history versions = %d, want 2", len(hist.Versions))
			}
			v2 := hist.Versions[1]
			if v2.ProvenanceLevel != domain.ProvenanceSelected {
				t.Errorf("version 2 provenance = %q, want selected", v2.ProvenanceLevel)
			}
			if !reflect.DeepEqual(v2.ChangedFields, []string{tc.field}) {
				t.Errorf("version 2 ChangedFields = %#v, want [%s]", v2.ChangedFields, tc.field)
			}
			// A new version never inherits the confirmation of the previous one:
			// no confirmation names version 2, and the selected origin alone
			// derives user_confirmed.
			if v2.Confirmed {
				t.Error("version 2 Confirmed = true, want false: the confirmation of version 1 never moves")
			}
			if !hist.Versions[0].Confirmed {
				t.Error("version 1 Confirmed = false, want true: version 1 keeps its confirmation")
			}
		})
	}
}
