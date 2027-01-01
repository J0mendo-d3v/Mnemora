package app

import (
	"strings"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// R1-001 (§5 actor matrix): a person modifies a confirmed decision directly.
// The protected-field change applies as a new version instead of being
// answered as an unchanged version with a proposal. Since E3T5 the trusted
// client's update carries its own confirmation of the new version (§5, §16,
// T54), so version 2 is born selected and confirmed and opens no
// unconfirmed_decision case. A person type change applies with no case.
func TestE3PersonUpdateConfirmedDecisionAppliesDirectly(t *testing.T) {
	h := newT5(t)
	saved := h.confirmedDecision(t, "person-topic", "Decidimos usar SQLite como motor.", h.folder(t, "notes"))
	res, err := h.trustedUpdate(t, UpdateRequest{IdempotencyKey: "person-topic-update",
		MemoryID: saved.MemoryID, ExpectedVersion: 1, TopicKey: ptr("base-de-datos/motor")})
	if err != nil {
		t.Fatalf("trusted Update = %v", err)
	}
	if res.UnchangedVersion || res.Version != 2 || !hasString(res.ChangedFields, "topic_key") {
		t.Errorf("result = version %d unchanged %v changed %v, want new version 2 changing topic_key",
			res.Version, res.UnchangedVersion, res.ChangedFields)
	}
	hist := h.history(t, saved.MemoryID)
	if len(hist.Versions) != 2 {
		t.Fatalf("history versions = %d, want 2", len(hist.Versions))
	}
	v2 := hist.Versions[1]
	if v2.TopicKey != "base-de-datos/motor" || v2.ActorKind != domain.ActorPerson ||
		!v2.Confirmed || !hist.Versions[0].Confirmed {
		t.Errorf("history v2 = %+v, v1 confirmed %v; want a person v2 with the new topic_key and its own confirmation",
			v2, hist.Versions[0].Confirmed)
	}
	got := h.get(t, saved.MemoryID)
	if got.Version != 2 || got.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("get = version %d confirmation %q, want version 2 confirmed", got.Version, got.DecisionConfirmation)
	}
	if _, ok := openCaseOfCause(t, got, domain.CaseCauseConfirmedDecisionChange); ok {
		t.Errorf("OpenCases = %+v, want no confirmed_decision_change proposal for a person update", got.OpenCases)
	}
	if _, ok := openCaseOfCause(t, got, domain.CaseCauseUnconfirmedDecision); ok {
		t.Errorf("OpenCases = %+v, want no unconfirmed_decision case: the trusted path confirms the new version", got.OpenCases)
	}
	if !res.PendingCaseID.IsEmpty() {
		t.Errorf("PendingCaseID = %q, want none for a trusted update", res.PendingCaseID)
	}

	h2 := newT5(t)
	saved2 := h2.confirmedDecision(t, "person-type", "Decidimos usar SQLite como motor.", h2.folder(t, "notes"))
	res2, err := h2.trustedUpdate(t, UpdateRequest{IdempotencyKey: "person-type-update",
		MemoryID: saved2.MemoryID, ExpectedVersion: 1, MemoryType: ptr(domain.MemoryTypeSemantic)})
	if err != nil {
		t.Fatalf("trusted Update type = %v", err)
	}
	got2 := h2.get(t, saved2.MemoryID)
	if res2.Version != 2 || got2.MemoryType != domain.MemoryTypeSemantic ||
		len(got2.OpenCases) != 0 || !res2.PendingCaseID.IsEmpty() {
		t.Errorf("type update = version %d type %q cases %+v pending %q, want version 2 semantic with no case",
			res2.Version, got2.MemoryType, got2.OpenCases, res2.PendingCaseID)
	}
}

// R3-001 (§5): an agent mixing an ordinary edit with a proposal-triggering
// field applies nothing and the case notes in proposed_change that the
// ordinary edit was not applied.
func TestE3AgentProposalNotesUnappliedOrdinaryEdits(t *testing.T) {
	h := newT5(t)
	saved := h.saveOne(t, "mixed-global", "El zafiro de base de datos usa SQLite.")
	res, err := h.agentUpdate(t, UpdateRequest{IdempotencyKey: "mixed-global-update",
		MemoryID: saved.MemoryID, ExpectedVersion: 1,
		Content: ptr("El zafiro de base de datos usa SQLite en WAL."), Scope: ptr(domain.ScopeGlobal)})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	got := h.get(t, saved.MemoryID)
	if got.Content != "El zafiro de base de datos usa SQLite." || got.Version != 1 {
		t.Errorf("memory changed by the proposal: version %d content %q", got.Version, got.Content)
	}
	if open, ok := openCaseOfCause(t, got, domain.CaseCauseGlobalScope); !ok || open.CaseID != res.PendingCaseID {
		t.Fatalf("OpenCases = %+v, want the global_scope case %q", got.OpenCases, res.PendingCaseID)
	}
	pending, err := h.trustedPending(t, PendingRequest{ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	entry, ok := pendingCaseOfCause(t, pending, domain.CaseCauseGlobalScope)
	if !ok || !strings.Contains(entry.ProposedChange, "scope=global") ||
		!strings.Contains(entry.ProposedChange, "not_applied=content") {
		t.Errorf("proposed_change = %q, want scope=global and not_applied=content", entry.ProposedChange)
	}
}
