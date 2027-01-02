package app

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

func (h *t5) trustedResolve(t *testing.T, req ResolveRequest) (ResolveResult, error) {
	t.Helper()
	if req.Actor == (domain.Actor{}) {
		req.Actor = personActor()
	}
	return h.trusted.Resolve(context.Background(), req)
}

func (h *t5) agentResolve(t *testing.T, req ResolveRequest) (ResolveResult, error) {
	t.Helper()
	if req.Actor == (domain.Actor{}) {
		req.Actor = agentActor()
	}
	return h.agent.Resolve(context.Background(), req)
}

// T76 (§5): the user approves the decision proposed by the case. The version
// keeps its stored origin level declared, the operations return the effective
// level selected and authority user_confirmed, decision_confirmation becomes
// confirmed, a user confirmation row records action approve_decision with the
// exact memory version, person and device, and the case closes approved with
// the resolver recorded. No new version is created and the stored origin level
// never changes.
func TestT76UserApprovesDecisionConfirmsVersionAndClosesCase(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveDecision(t, "t76", "Decidimos usar SQLite como motor.", folder)

	res, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t76-approve",
		CaseID:           saved.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona lo aprueba",
		ExpectedVersion:  1,
	})
	if err != nil {
		t.Fatalf("Resolve approved = %v", err)
	}
	if res.CaseID != saved.PendingCaseID || res.Status != domain.CaseStatusClosed ||
		res.Resolution != domain.CaseResolutionApproved {
		t.Errorf("closed case = %+v", res)
	}
	if res.ResolvedBy != personActor() || res.ResolvedAt.IsZero() {
		t.Errorf("resolver = %+v resolved_at %v, want the person and now", res.ResolvedBy, res.ResolvedAt)
	}
	if res.ResolutionReason != "la persona lo aprueba" {
		t.Errorf("resolution_reason = %q", res.ResolutionReason)
	}
	if res.ProvenanceLevel != domain.ProvenanceSelected || res.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("result effective provenance/authority = %q/%q, want selected/user_confirmed",
			res.ProvenanceLevel, res.Authority)
	}
	if res.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("DecisionConfirmation = %q, want confirmed", res.DecisionConfirmation)
	}

	// get returns the effective level selected and authority user_confirmed,
	// the confirmed decision and no open case; no new version was created.
	got := h.get(t, saved.MemoryID)
	if got.Version != 1 {
		t.Errorf("get Version = %d, want 1: approving never creates a version", got.Version)
	}
	if got.ProvenanceLevel != domain.ProvenanceSelected || got.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("get effective provenance/authority = %q/%q, want selected/user_confirmed",
			got.ProvenanceLevel, got.Authority)
	}
	if got.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("get DecisionConfirmation = %q, want confirmed", got.DecisionConfirmation)
	}
	if got.NotConfirmed {
		t.Error("get NotConfirmed = true after approval")
	}
	if len(got.OpenCases) != 0 {
		t.Errorf("get OpenCases = %+v, want none after approval", got.OpenCases)
	}

	// history shows the stored origin level declared and the confirmation of the
	// exact version.
	hist := h.history(t, saved.MemoryID)
	if len(hist.Versions) != 1 {
		t.Fatalf("history versions = %d, want 1", len(hist.Versions))
	}
	if hist.Versions[0].ProvenanceLevel != domain.ProvenanceDeclared {
		t.Errorf("history origin provenance = %q, want declared: the stored origin never changes",
			hist.Versions[0].ProvenanceLevel)
	}
	if !hist.Versions[0].Confirmed {
		t.Error("history Confirmed = false on the confirmed version")
	}
	if len(hist.Cases) != 1 || hist.Cases[0].Status != domain.CaseStatusClosed ||
		hist.Cases[0].Resolution != domain.CaseResolutionApproved ||
		hist.Cases[0].ResolvedBy != personActor() || hist.Cases[0].ResolutionReason != "la persona lo aprueba" {
		t.Errorf("history Cases = %+v, want the closed approved case with its resolver", hist.Cases)
	}

	// search returns the effective level selected and the confirmed decision.
	found, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	if len(found.Entries) != 1 {
		t.Fatalf("Search entries = %+v, want the decision", found.Entries)
	}
	if found.Entries[0].ProvenanceLevel != domain.ProvenanceSelected {
		t.Errorf("search ProvenanceLevel = %q, want selected", found.Entries[0].ProvenanceLevel)
	}
	if found.Entries[0].NotConfirmed {
		t.Error("search NotConfirmed = true after approval")
	}

	// The stored version row still carries its origin level declared: approval
	// never rewrites the immutable version.
	db := openRawDB(t, h.dbPath)
	var storedOrigin string
	var versions int
	if err := db.QueryRow("SELECT provenance_level FROM memory_versions WHERE memory_id = ? AND version_number = 1",
		string(saved.MemoryID)).Scan(&storedOrigin); err != nil {
		t.Fatalf("read stored version provenance: %v", err)
	}
	if storedOrigin != string(domain.ProvenanceDeclared) {
		t.Errorf("stored version provenance_level = %q, want declared: approval never rewrites the version", storedOrigin)
	}
	if err := db.QueryRow("SELECT count(*) FROM memory_versions WHERE memory_id = ?", string(saved.MemoryID)).Scan(&versions); err != nil {
		t.Fatalf("count versions: %v", err)
	}
	if versions != 1 {
		t.Errorf("memory_versions rows = %d, want 1: no new version is created", versions)
	}

	// The confirmation row records approve_decision on the exact version with
	// person and device.
	var action, person, device string
	var memoryVersion int
	if err := db.QueryRow(`SELECT action, person_id, device_id, memory_version
		FROM user_confirmations WHERE case_id = ? AND memory_id = ?`,
		string(saved.PendingCaseID), string(saved.MemoryID)).Scan(&action, &person, &device, &memoryVersion); err != nil {
		t.Fatalf("read confirmation row: %v", err)
	}
	if action != string(port.ActionApproveDecision) || person != "person-1" ||
		device != "device-1" || memoryVersion != 1 {
		t.Errorf("confirmation = %s %s %s v%d, want approve_decision person-1 device-1 v1", action, person, device, memoryVersion)
	}

	// The case is closed with resolution approved and the resolver recorded.
	var status, resolution, resolvedKind, resolvedPerson string
	if err := db.QueryRow(`SELECT status, resolution, resolved_by_actor_kind, resolved_by_person_id
		FROM pending_cases WHERE id = ?`, string(saved.PendingCaseID)).Scan(&status, &resolution, &resolvedKind, &resolvedPerson); err != nil {
		t.Fatalf("read closed case: %v", err)
	}
	if status != string(domain.CaseStatusClosed) || resolution != string(domain.CaseResolutionApproved) ||
		resolvedKind != string(domain.ActorPerson) || resolvedPerson != "person-1" {
		t.Errorf("stored case closure = %s %s %s %s", status, resolution, resolvedKind, resolvedPerson)
	}
	if pending, err := h.agentPending(t, PendingRequest{ProjectID: saved.ProjectID}); err != nil {
		t.Fatalf("Pending = %v", err)
	} else if len(pending.Cases) != 0 {
		t.Errorf("Pending after approval = %+v, want none", pending.Cases)
	}
}

// T77 (§5): the user rejects a decision that is not confirmed. It becomes
// decision_confirmation declined, stays labelled not confirmed in get, search
// and pending, its authority follows its stored provenance level, the case is
// closed rejected, no confirmation row is written and no new case is opened
// for that same version.
func TestT77UserRejectsDecisionLeavesNotConfirmedLabel(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveDecision(t, "t77", "Decidimos usar SQLite como motor.", folder)

	res, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t77-reject",
		CaseID:           saved.PendingCaseID,
		Resolution:       domain.CaseResolutionRejected,
		ResolutionReason: "la persona no lo decide ahora",
	})
	if err != nil {
		t.Fatalf("Resolve rejected = %v", err)
	}
	if res.DecisionConfirmation != domain.DecisionDeclined {
		t.Errorf("DecisionConfirmation = %q, want declined", res.DecisionConfirmation)
	}
	if res.Authority != domain.AuthorityAgentDeclared || res.ProvenanceLevel != domain.ProvenanceDeclared {
		t.Errorf("authority/provenance = %q/%q, want agent_declared/declared from the stored level",
			res.Authority, res.ProvenanceLevel)
	}
	if res.Resolution != domain.CaseResolutionRejected || res.ResolvedBy != personActor() {
		t.Errorf("closed case = %+v, want rejected by the person", res)
	}

	got := h.get(t, saved.MemoryID)
	if got.DecisionConfirmation != domain.DecisionDeclined {
		t.Errorf("get DecisionConfirmation = %q, want declined", got.DecisionConfirmation)
	}
	if !got.NotConfirmed {
		t.Error("get NotConfirmed = false after rejection: the label stays")
	}
	if got.Authority != domain.AuthorityAgentDeclared || got.ProvenanceLevel != domain.ProvenanceDeclared {
		t.Errorf("get authority/provenance = %q/%q, want agent_declared/declared", got.Authority, got.ProvenanceLevel)
	}
	if len(got.OpenCases) != 0 {
		t.Errorf("get OpenCases = %+v, want none after rejection", got.OpenCases)
	}

	found, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	if len(found.Entries) != 1 {
		t.Fatalf("Search entries = %+v, want the decision", found.Entries)
	}
	if !found.Entries[0].NotConfirmed {
		t.Error("search NotConfirmed = false after rejection: the label stays")
	}
	if found.Entries[0].DecisionConfirmation != domain.DecisionDeclined {
		t.Errorf("search DecisionConfirmation = %q, want declined", found.Entries[0].DecisionConfirmation)
	}

	// pending lists no case for it, and no new case was opened for that version.
	pending, err := h.agentPending(t, PendingRequest{ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	if len(pending.Cases) != 0 {
		t.Errorf("Pending = %+v, want no case for the rejected version", pending.Cases)
	}
	db := openRawDB(t, h.dbPath)
	var cases, confirmations int
	if err := db.QueryRow("SELECT count(*) FROM pending_cases").Scan(&cases); err != nil {
		t.Fatalf("count cases: %v", err)
	}
	if cases != 1 {
		t.Errorf("pending_cases rows = %d, want 1: no new case for that version", cases)
	}
	if err := db.QueryRow("SELECT count(*) FROM user_confirmations").Scan(&confirmations); err != nil {
		t.Fatalf("count confirmations: %v", err)
	}
	if confirmations != 0 {
		t.Errorf("user_confirmations = %d, want 0: a rejection is not a confirmation", confirmations)
	}
	// The version's origin provenance never changes, and no version was added.
	var storedOrigin string
	if err := db.QueryRow("SELECT provenance_level FROM memory_versions WHERE memory_id = ?",
		string(saved.MemoryID)).Scan(&storedOrigin); err != nil {
		t.Fatalf("read stored origin: %v", err)
	}
	if storedOrigin != string(domain.ProvenanceDeclared) {
		t.Errorf("stored version provenance = %q, want declared", storedOrigin)
	}
}

// T49 (§5, §15): an agent cannot close an approval case; it gets forbidden, the
// case stays open, and nothing else is written. Even an actor carrying a
// person_id in its data cannot grant an agent the person's authority: the
// entry point fixes the actor kind to agent and clears person_id, and the
// trusted entry point always acts as a person, whatever an agent sends.
func TestT49AgentCannotResolveApprovalCase(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveDecision(t, "t49", "Decidimos usar SQLite como motor.", folder)
	before := tableCounts(t, h.dbPath)

	for _, tc := range []struct {
		name string
		req  ResolveRequest
	}{
		{
			name: "plain agent",
			req: ResolveRequest{
				Actor: agentActor(), IdempotencyKey: "t49-agent",
				CaseID: saved.PendingCaseID, Resolution: domain.CaseResolutionApproved,
				ResolutionReason: "el agente lo aprueba", ExpectedVersion: 1,
			},
		},
		{
			name: "agent smuggling a person_id",
			req: ResolveRequest{
				Actor: domain.Actor{
					Kind: domain.ActorPerson, PersonID: "person-1", AgentID: "agent-1", DeviceID: "device-1",
				},
				IdempotencyKey: "t49-smuggle", CaseID: saved.PendingCaseID,
				Resolution:       domain.CaseResolutionApproved,
				ResolutionReason: "el agente se hace pasar por la persona", ExpectedVersion: 1,
			},
		},
		{
			name: "agent rejecting",
			req: ResolveRequest{
				Actor: agentActor(), IdempotencyKey: "t49-reject",
				CaseID: saved.PendingCaseID, Resolution: domain.CaseResolutionRejected,
				ResolutionReason: "el agente lo rechaza",
			},
		},
	} {
		t.Run(tc.name, func(t *testing.T) {
			_, err := h.agentResolve(t, tc.req)
			requireCode(t, err, domain.CodeForbidden, "case_id")
		})
	}

	if after := tableCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("a forbidden resolve wrote to the store: %v -> %v", before, after)
	}
	got := h.get(t, saved.MemoryID)
	if got.DecisionConfirmation != domain.DecisionPending {
		t.Errorf("DecisionConfirmation = %q, want pending: the case is still open", got.DecisionConfirmation)
	}
	if got.Authority != domain.AuthorityAgentDeclared || got.ProvenanceLevel != domain.ProvenanceDeclared {
		t.Errorf("authority/provenance = %q/%q, want agent_declared/declared", got.Authority, got.ProvenanceLevel)
	}
	if len(got.OpenCases) != 1 || got.OpenCases[0].CaseID != saved.PendingCaseID {
		t.Errorf("open cases = %+v, want the approval case still open", got.OpenCases)
	}
	// The forbidden attempt stored no idempotency key: a retry as the person
	// with the same key is evaluated afresh and succeeds.
	if _, err := h.trustedResolve(t, ResolveRequest{
		Actor: personActor(), IdempotencyKey: "t49-agent",
		CaseID: saved.PendingCaseID, Resolution: domain.CaseResolutionApproved,
		ResolutionReason: "la persona lo aprueba", ExpectedVersion: 1,
	}); err != nil {
		t.Fatalf("trusted resolve with the reused key = %v, want success after the forbidden attempt stored no key", err)
	}
}

// A stale expected_version is version_conflict and the case stays open: the
// approval must name both the version the case proposed for and the memory's
// current version (§5, §15).
func TestE3ResolveApprovedRejectsStaleExpectedVersionAndKeepsCaseOpen(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveDecision(t, "stale", "Decidimos usar SQLite como motor.", folder)

	// A second version is created by an agent update while the case stays open
	// (T70); the single open case follows the current version 2.
	updated, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "stale-update",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("Decidimos usar SQLite en modo WAL."),
	})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	if updated.Version != 2 {
		t.Fatalf("Version = %d, want 2", updated.Version)
	}
	before := tableCounts(t, h.dbPath)

	for _, tc := range []struct {
		name     string
		expected int
	}{
		{"stale version one", 1},
		{"future version three", 3},
	} {
		t.Run(tc.name, func(t *testing.T) {
			_, err := h.trustedResolve(t, ResolveRequest{
				IdempotencyKey:   "stale-" + tc.name,
				CaseID:           saved.PendingCaseID,
				Resolution:       domain.CaseResolutionApproved,
				ResolutionReason: "la persona lo aprueba",
				ExpectedVersion:  tc.expected,
			})
			requireCode(t, err, domain.CodeVersionConflict, "expected_version")
		})
	}
	// A missing expected_version on approved is invalid_input.
	_, err = h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "stale-missing",
		CaseID:           saved.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona lo aprueba",
	})
	requireCode(t, err, domain.CodeInvalidInput, "expected_version")

	if after := tableCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("a rejected resolve wrote to the store: %v -> %v", before, after)
	}
	got := h.get(t, saved.MemoryID)
	if len(got.OpenCases) != 1 || got.OpenCases[0].CaseID != saved.PendingCaseID {
		t.Errorf("open cases = %+v, want the case still open after version_conflict", got.OpenCases)
	}
	if got.DecisionConfirmation != domain.DecisionPending {
		t.Errorf("DecisionConfirmation = %q, want pending", got.DecisionConfirmation)
	}
	if got.Authority != domain.AuthorityAgentDeclared || got.ProvenanceLevel != domain.ProvenanceDeclared {
		t.Errorf("authority/provenance = %q/%q, want declared before any approval", got.ProvenanceLevel, got.Authority)
	}

	// Neither version_conflict stored its key: a retry is evaluated again. The
	// case follows the current version 2, so approving at 2 succeeds.
	res, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "stale-stale version one",
		CaseID:           saved.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona lo aprueba",
		ExpectedVersion:  2,
	})
	if err != nil || res.Version != 2 || res.DecisionConfirmation != domain.DecisionConfirmed {
		t.Fatalf("approve at the current version 2 = %+v, %v; want version 2 confirmed", res, err)
	}
}

// Only approval cases with cause unconfirmed_decision are resolvable in this
// slice; every other kind or cause answers invalid_input naming the field and
// saying it is not available yet (D1). An agent asking to close a mechanical
// case is forbidden (T73b).
func TestE3ResolveRefusesLaterKindsAndCausesNamingTheField(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveDecision(t, "later", "Decidimos usar SQLite como motor.", folder)
	// A second memory to build a contradiction pair.
	other := h.saveOne(t, "later-other", "El motor de base de datos usa SQLite.")

	contradictionID := domain.ID("contradiction-case")
	mechanicalID := domain.ID("mechanical-case")
	proposalCaseID := domain.ID("proposal-case")
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.InsertCase(ctx, port.CaseRecord{
			ID: contradictionID, Version: 1, Actor: agentActor(), CreatedAt: time.Now().UTC(),
			Kind: domain.CaseKindContradiction, CauseCode: domain.CaseCauseContradiction,
			ProjectID: saved.ProjectID, MemoryID: saved.MemoryID, SecondMemoryID: other.MemoryID,
			Reason: "se contradicen", Status: domain.CaseStatusOpen,
		}); err != nil {
			return err
		}
		if err := tx.InsertCase(ctx, port.CaseRecord{
			ID: mechanicalID, Version: 1, Actor: domain.Actor{Kind: domain.ActorMnemora, DeviceID: "mnemora"},
			CreatedAt: time.Now().UTC(), Kind: domain.CaseKindMechanical,
			CauseCode: domain.CaseCauseIncompleteMemory, ProjectID: saved.ProjectID,
			MemoryID: other.MemoryID, MissingFields: []string{"retrieval_cue"},
			Status: domain.CaseStatusOpen,
		}); err != nil {
			return err
		}
		return tx.InsertCase(ctx, port.CaseRecord{
			ID: proposalCaseID, Version: 1, Actor: agentActor(), CreatedAt: time.Now().UTC(),
			Kind: domain.CaseKindApproval, CauseCode: domain.CaseCauseVoluntaryProposal,
			ProjectID: saved.ProjectID, MemoryID: saved.MemoryID,
			ProposedChange: "replacement proposal", ProposedFields: []string{"content"},
			ProposedForMemoryID: saved.MemoryID, ProposedForVersion: 1,
			Status: domain.CaseStatusOpen,
		})
	}); err != nil {
		t.Fatalf("seed cases: %v", err)
	}

	// Resolving a contradiction and a global_scope case is admitted since E3T4
	// and E3T7 (covered by T85-T90 and the proposal tests). The voluntary
	// proposal cause is still a later-slice input: invalid_input naming the
	// field, and the case stays open.
	_, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey: "later-voluntary", CaseID: proposalCaseID,
		Resolution: domain.CaseResolutionApproved, ResolutionReason: "aprobado",
		ExpectedVersion: 1,
	})
	requireCode(t, err, domain.CodeInvalidInput, "cause_code")

	// An agent closing a mechanical case is forbidden (T73b); the person asking
	// is told the kind is not available yet.
	_, err = h.agentResolve(t, ResolveRequest{
		Actor: agentActor(), IdempotencyKey: "later-mechanical-agent", CaseID: mechanicalID,
		Resolution: domain.CaseResolutionCauseGone, ResolutionReason: "ya no aplica",
	})
	requireCode(t, err, domain.CodeForbidden, "case_id")
	_, err = h.trustedResolve(t, ResolveRequest{
		IdempotencyKey: "later-mechanical-person", CaseID: mechanicalID,
		Resolution: domain.CaseResolutionCauseGone, ResolutionReason: "ya no aplica",
	})
	requireCode(t, err, domain.CodeInvalidInput, "kind")

	// Every refused case is still open.
	pending, err := h.agentPending(t, PendingRequest{ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	open := map[domain.ID]bool{}
	for _, c := range pending.Cases {
		open[c.CaseID] = true
	}
	for _, id := range []domain.ID{contradictionID, mechanicalID, proposalCaseID, saved.PendingCaseID} {
		if !open[id] {
			t.Errorf("case %q was closed by a refused resolve", id)
		}
	}
}

// resolve input rules (§15): case_id, resolution, resolution_reason and
// idempotency_key are mandatory; the resolution must be a known value; the
// reason passes the secret filter (a reason that is only a secret is
// secret_rejected and never stored), and a rejected resolve stores no
// idempotency key so the retry is evaluated again.
func TestE3ResolveInputValidationSecretsAndIdempotency(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveDecision(t, "resolve-input", "Decidimos usar SQLite como motor.", folder)
	secret := fakeSecrets()[port.SecretToken]

	cases := []struct {
		name  string
		req   ResolveRequest
		code  domain.Code
		field string
	}{
		{
			name: "missing case_id",
			req: ResolveRequest{IdempotencyKey: "in-1", Resolution: domain.CaseResolutionApproved,
				ResolutionReason: "motivo", ExpectedVersion: 1},
			code: domain.CodeInvalidInput, field: "case_id",
		},
		{
			name: "missing idempotency key",
			req: ResolveRequest{CaseID: saved.PendingCaseID, Resolution: domain.CaseResolutionApproved,
				ResolutionReason: "motivo", ExpectedVersion: 1},
			code: domain.CodeInvalidInput, field: "idempotency_key",
		},
		{
			name: "unknown resolution",
			req: ResolveRequest{IdempotencyKey: "in-2", CaseID: saved.PendingCaseID,
				Resolution: domain.CaseResolution("bogus"), ResolutionReason: "motivo", ExpectedVersion: 1},
			code: domain.CodeInvalidInput, field: "resolution",
		},
		{
			name: "empty reason",
			req: ResolveRequest{IdempotencyKey: "in-3", CaseID: saved.PendingCaseID,
				Resolution: domain.CaseResolutionApproved, ResolutionReason: "   ", ExpectedVersion: 1},
			code: domain.CodeInvalidInput, field: "resolution_reason",
		},
		{
			name: "reason of only a secret",
			req: ResolveRequest{IdempotencyKey: "in-4", CaseID: saved.PendingCaseID,
				Resolution: domain.CaseResolutionApproved, ResolutionReason: secret, ExpectedVersion: 1},
			code: domain.CodeSecretRejected, field: "resolution_reason",
		},
		{
			name: "resolution not valid for the kind",
			req: ResolveRequest{IdempotencyKey: "in-5", CaseID: saved.PendingCaseID,
				Resolution: domain.CaseResolutionDissolved, ResolutionReason: "motivo", ExpectedVersion: 1},
			code: domain.CodeInvalidInput, field: "resolution",
		},
	}
	before := tableCounts(t, h.dbPath)
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			_, err := h.trustedResolve(t, tc.req)
			requireCode(t, err, tc.code, tc.field)
		})
	}
	if after := tableCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("a rejected resolve changed the store: %v -> %v", before, after)
	}

	// A secret inside a reason is masked, the rest kept, the marker reported,
	// the case closed and the secret absent from store and answer.
	ok, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "in-4",
		CaseID:           saved.PendingCaseID,
		Resolution:       domain.CaseResolutionRejected,
		ResolutionReason: "rechazado por password = " + secret,
	})
	if err != nil {
		t.Fatalf("Resolve with a secret in the reason = %v", err)
	}
	if !containsMarker(ok.SecretMarkers, "resolution_reason", port.SecretToken) {
		t.Errorf("SecretMarkers = %+v, want resolution_reason/token", ok.SecretMarkers)
	}
	assertSecretAbsentFromValue(t, "ResolveResult", ok, secret)
	assertSecretAbsentFromStore(t, h.dbPath, secret)

	// The rejected attempts stored no idempotency key: retrying the secret-only
	// key in-4 above succeeded, and a case_id-less retry is still invalid_input.
	_, err = h.trustedResolve(t, ResolveRequest{
		IdempotencyKey: "in-1", CaseID: saved.PendingCaseID,
		Resolution: domain.CaseResolutionRejected, ResolutionReason: "motivo",
	})
	requireCode(t, err, domain.CodeInvalidInput, "status")

	// A known case id that does not exist is not_found.
	_, err = h.trustedResolve(t, ResolveRequest{
		IdempotencyKey: "in-missing", CaseID: "no-such-case",
		Resolution: domain.CaseResolutionRejected, ResolutionReason: "motivo",
	})
	requireCode(t, err, domain.CodeNotFound, "case_id")
}

// The same key and request return the first result without resolving twice;
// the same key with a different request is idempotency_conflict; a second
// resolve of an already closed case is invalid_input on status and never
// rewrites its closure.
func TestE3ResolveIsIdempotentAndClosesOnce(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveDecision(t, "idem", "Decidimos usar SQLite como motor.", folder)
	req := ResolveRequest{
		IdempotencyKey:   "idem-approve",
		CaseID:           saved.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona lo aprueba",
		ExpectedVersion:  1,
	}
	first, err := h.trustedResolve(t, req)
	if err != nil {
		t.Fatalf("first Resolve = %v", err)
	}
	before := tableCounts(t, h.dbPath)

	// Retrying with the same key and request answers the first result and
	// writes nothing new.
	again, err := h.trustedResolve(t, req)
	if err != nil {
		t.Fatalf("retry Resolve = %v", err)
	}
	if again.CaseID != first.CaseID || again.Resolution != first.Resolution ||
		again.Authority != first.Authority || again.DecisionConfirmation != first.DecisionConfirmation {
		t.Errorf("retry result = %+v, want the first result %+v", again, first)
	}
	if after := tableCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("a retry of a stored key wrote to the store: %v -> %v", before, after)
	}

	// The same key with a different request is idempotency_conflict.
	conflicting := req
	conflicting.ResolutionReason = "otro motivo"
	_, err = h.trustedResolve(t, conflicting)
	requireCode(t, err, domain.CodeIdempotencyConflict, "idempotency_key")

	// A second resolve of the closed case with a fresh key is invalid_input on
	// status and leaves the stored closure untouched.
	second := req
	second.IdempotencyKey = "idem-approve-2"
	second.Resolution = domain.CaseResolutionRejected
	_, err = h.trustedResolve(t, second)
	requireCode(t, err, domain.CodeInvalidInput, "status")

	hist := h.history(t, saved.MemoryID)
	if len(hist.Cases) != 1 || hist.Cases[0].Resolution != domain.CaseResolutionApproved ||
		hist.Cases[0].ResolutionReason != "la persona lo aprueba" {
		t.Errorf("stored case = %+v, want the first closure unchanged", hist.Cases)
	}
}

// Everything one resolve changes commits together or not at all: the case
// closure, the memory confirmation and the confirmation row roll back as one
// with the idempotency key. The failure is injected around the real SQLite
// store at each write step.
func TestE3ResolveIsAtomicAtEachWriteStep(t *testing.T) {
	for _, step := range []string{"PutConfirmation", "UpdateMemory", "CloseCase", "InsertIdempotencyKey"} {
		t.Run(step, func(t *testing.T) {
			h := newT5(t)
			folder := h.folder(t, "notes")
			saved := h.saveDecision(t, "atomic-"+step, "Decidimos usar SQLite como motor.", folder)
			before := tableCounts(t, h.dbPath)

			store := &sqliteFailingStore{store: h.store, failOn: step}
			entry := NewTrustedClientEntry(Dependencies{
				Store: store, Inspector: h.deps.Inspector, Clock: h.deps.Clock, IDs: h.deps.IDs,
				Detector: h.deps.Detector, SchemaVersion: h.deps.SchemaVersion,
			})
			_, err := entry.Resolve(context.Background(), ResolveRequest{
				Actor: personActor(), IdempotencyKey: "atomic-resolve-" + step,
				CaseID: saved.PendingCaseID, Resolution: domain.CaseResolutionApproved,
				ResolutionReason: "la persona lo aprueba", ExpectedVersion: 1,
			})
			if !errors.Is(err, errInjected) {
				t.Fatalf("Resolve = %v, want the injected failure", err)
			}
			if after := tableCounts(t, h.dbPath); !equalCounts(after, before) {
				t.Errorf("failed resolve at %s changed the store: %v -> %v", step, before, after)
			}
			got := h.get(t, saved.MemoryID)
			if got.DecisionConfirmation != domain.DecisionPending {
				t.Errorf("DecisionConfirmation = %q, want pending after the failed resolve", got.DecisionConfirmation)
			}
			if len(got.OpenCases) != 1 || got.OpenCases[0].CaseID != saved.PendingCaseID {
				t.Errorf("open cases = %+v, want the case still open", got.OpenCases)
			}
		})
	}
}

func TestE3ResolveIsAtomicOnSQLite(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveDecision(t, "atomic-sqlite", "Decidimos usar SQLite como motor.", folder)
	before := tableCounts(t, h.dbPath)

	// A rejected resolve (stale expected_version) leaves the real store as it
	// was: no confirmation row, no closure, no memory change, no key.
	_, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "atomic-sqlite-stale",
		CaseID:           saved.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona lo aprueba",
		ExpectedVersion:  9,
	})
	requireCode(t, err, domain.CodeVersionConflict, "expected_version")
	if after := tableCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("a version_conflict resolve changed the store: %v -> %v", before, after)
	}
}

// Opening the approval case is part of the same atomic write as the memory:
// a failure after the memory is stored rolls the memory, its version, its case
// and the key back, so no decision is left without its case or the other way
// around. Covered on save and update against the real SQLite store.
func TestE3DecisionCaseOpeningIsAtomicWithTheMemoryWrite(t *testing.T) {
	t.Run("save", func(t *testing.T) {
		h := newT5(t)
		folder := h.folder(t, "notes")
		store := &sqliteFailingStore{store: h.store, failOn: "InsertCase"}
		entry := NewAgentEntry(Dependencies{
			Store: store, Inspector: h.deps.Inspector, Clock: h.deps.Clock, IDs: h.deps.IDs,
			Detector: h.deps.Detector, SchemaVersion: h.deps.SchemaVersion,
		})
		req := completeSave("atomic-save-decision", "Decidimos usar SQLite como motor.", folder)
		req.MemoryType = domain.MemoryTypeDecision
		req.Actor = agentActor()
		_, err := entry.Save(context.Background(), req)
		if !errors.Is(err, errInjected) {
			t.Fatalf("Save = %v, want the injected failure opening the case", err)
		}
		assertStoreEmpty(t, h.dbPath)
	})

	t.Run("update", func(t *testing.T) {
		h := newT5(t)
		folder := h.folder(t, "notes")
		req := completeSave("atomic-update-decision", "Decidimos usar SQLite como motor.", folder)
		req.Relevance = ""
		req.Actor = agentActor()
		saved, err := h.agent.Save(context.Background(), req)
		if err != nil {
			t.Fatalf("Save preliminary = %v", err)
		}
		before := tableCounts(t, h.dbPath)

		store := &sqliteFailingStore{store: h.store, failOn: "InsertCase"}
		entry := NewAgentEntry(Dependencies{
			Store: store, Inspector: h.deps.Inspector, Clock: h.deps.Clock, IDs: h.deps.IDs,
			Detector: h.deps.Detector, SchemaVersion: h.deps.SchemaVersion,
		})
		_, err = entry.Update(context.Background(), UpdateRequest{
			Actor: agentActor(), IdempotencyKey: "atomic-update-decision-complete",
			MemoryID: saved.MemoryID, ExpectedVersion: 1,
			MemoryType: ptr(domain.MemoryTypeDecision),
			Relevance:  ptr("guia las decisiones del proyecto"),
		})
		if !errors.Is(err, errInjected) {
			t.Fatalf("Update = %v, want the injected failure opening the case", err)
		}
		if after := tableCounts(t, h.dbPath); !equalCounts(after, before) {
			t.Errorf("failed update left rows: %v -> %v", before, after)
		}
		got := h.get(t, saved.MemoryID)
		if got.Version != 1 || got.Status != domain.StatusPreliminary {
			t.Errorf("memory after failed update = version %d status %q, want version 1 preliminary", got.Version, got.Status)
		}
		// The failed update opened no approval case: only the mechanical
		// incomplete_memory case of the preliminary memory remains.
		if len(got.OpenCases) != 1 || got.OpenCases[0].Kind != domain.CaseKindMechanical ||
			got.OpenCases[0].CauseCode != domain.CaseCauseIncompleteMemory {
			t.Errorf("open cases after failed update = %+v, want only the mechanical incomplete_memory case", got.OpenCases)
		}
	})
}

// An agent cannot confirm a decision by any route: save and update through the
// agent entry point never write a confirmation row and never mark the decision
// confirmed, even when the request data claims a person actor or asks for
// provenance_level selected; the stored version stays declared and the
// approval case stays open (§5, §16).
func TestE3AgentCannotConfirmBySaveOrUpdate(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveDecision(t, "agent-confirm", "Decidimos usar SQLite como motor.", folder)

	// Save of a decision with a person actor smuggled in through the agent
	// entry point: the actor is fixed to agent and no confirmation is written.
	smuggled := completeSave("agent-confirm-save", "Decidimos usar Go para el nucleo.", folder)
	smuggled.MemoryType = domain.MemoryTypeDecision
	smuggled.Actor = domain.Actor{Kind: domain.ActorPerson, PersonID: "person-1", AgentID: "agent-1", DeviceID: "device-1"}
	res, err := h.agentSave(t, smuggled)
	if err != nil {
		t.Fatalf("agent Save with a person actor = %v", err)
	}
	if res.DecisionConfirmation != domain.DecisionPending {
		t.Errorf("DecisionConfirmation = %q, want pending: an agent never confirms", res.DecisionConfirmation)
	}
	if res.Authority != domain.AuthorityAgentDeclared || res.ProvenanceLevel != domain.ProvenanceDeclared {
		t.Errorf("authority/provenance = %q/%q, want agent_declared/declared", res.Authority, res.ProvenanceLevel)
	}
	// The recorded actor is the agent, never the person the data claimed.
	v := h.history(t, res.MemoryID).Versions[0]
	if v.ActorKind != domain.ActorAgent || v.PersonID != "" || v.AgentID != "agent-1" {
		t.Errorf("recorded actor = %q person %q agent %q, want the agent", v.ActorKind, v.PersonID, v.AgentID)
	}

	// Update through the agent entry point asking for selected provenance is
	// forbidden and leaves the memory and its case untouched.
	before := tableCounts(t, h.dbPath)
	_, err = h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "agent-confirm-update-selected",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		ProvenanceLevel: domain.ProvenanceSelected,
	})
	requireCode(t, err, domain.CodeForbidden, "provenance_level")
	if after := tableCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("a forbidden update changed the store: %v -> %v", before, after)
	}

	// An ordinary agent update with a person actor smuggled in still leaves the
	// decision pending with an open case and never writes a confirmation row.
	if _, err := h.agentUpdate(t, UpdateRequest{
		Actor:           domain.Actor{Kind: domain.ActorPerson, PersonID: "person-1", AgentID: "agent-1", DeviceID: "device-1"},
		IdempotencyKey:  "agent-confirm-update",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("Decidimos usar SQLite en modo WAL."),
	}); err != nil {
		t.Fatalf("agent Update with a person actor = %v", err)
	}
	got := h.get(t, saved.MemoryID)
	if got.DecisionConfirmation != domain.DecisionPending {
		t.Errorf("DecisionConfirmation = %q, want pending after an agent update", got.DecisionConfirmation)
	}
	if got.Authority != domain.AuthorityAgentDeclared || got.ProvenanceLevel != domain.ProvenanceDeclared {
		t.Errorf("authority/provenance = %q/%q, want agent_declared/declared", got.Authority, got.ProvenanceLevel)
	}
	hist := h.history(t, saved.MemoryID)
	if hist.Versions[1].ActorKind != domain.ActorAgent || hist.Versions[1].PersonID != "" {
		t.Errorf("version 2 actor = %q person %q, want the agent", hist.Versions[1].ActorKind, hist.Versions[1].PersonID)
	}
	for _, version := range hist.Versions {
		if version.Confirmed {
			t.Errorf("version %d Confirmed = true after agent writes, want false", version.Number)
		}
	}
	db := openRawDB(t, h.dbPath)
	var confirmations int
	if err := db.QueryRow("SELECT count(*) FROM user_confirmations").Scan(&confirmations); err != nil {
		t.Fatalf("count confirmations: %v", err)
	}
	if confirmations != 0 {
		t.Errorf("user_confirmations = %d, want 0: an agent never writes a confirmation", confirmations)
	}
}
