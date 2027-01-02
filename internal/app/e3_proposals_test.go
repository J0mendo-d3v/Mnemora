package app

import (
	"errors"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// confirmedDecision saves a complete decision as the agent and has the person
// confirm it, leaving a confirmed decision at version 1 with its decision case
// closed.
func (h *t5) confirmedDecision(t *testing.T, key, content, folder string) SaveResult {
	t.Helper()
	saved := h.saveDecision(t, key, content, folder)
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   key + "-confirm",
		CaseID:           saved.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona lo aprueba",
		ExpectedVersion:  1,
	}); err != nil {
		t.Fatalf("confirm decision(%s) = %v", key, err)
	}
	return saved
}

func pendingCaseRows(t *testing.T, h *t5) (total, open int) {
	t.Helper()
	db := openRawDB(t, h.dbPath)
	if err := db.QueryRow("SELECT count(*), COALESCE(sum(status = 'open'), 0) FROM pending_cases").Scan(&total, &open); err != nil {
		t.Fatalf("count pending_cases: %v", err)
	}
	return total, open
}

func openCaseOfCause(t *testing.T, got GetResult, cause domain.CaseCause) (CaseEntry, bool) {
	t.Helper()
	for _, c := range got.OpenCases {
		if c.CauseCode == cause {
			return c, true
		}
	}
	return CaseEntry{}, false
}

func pendingCaseOfCause(t *testing.T, res PendingResult, cause domain.CaseCause) (PendingCase, bool) {
	t.Helper()
	for _, c := range res.Cases {
		if c.CauseCode == cause {
			return c, true
		}
	}
	return PendingCase{}, false
}

// T51 (§5): an agent update that would change memory_type, valid_from,
// valid_until or epistemic_status of a confirmed decision writes nothing,
// opens one approval case with cause confirmed_decision_change on the
// confirmed version, and returns the unchanged memory with the case id.
func TestT51AgentProtectedFieldChangeOnConfirmedDecisionOpensApprovalAndChangesNothing(t *testing.T) {
	cases := []struct {
		name  string
		field string
		apply func(*UpdateRequest)
	}{
		{"memory_type", "memory_type", func(r *UpdateRequest) { r.MemoryType = ptr(domain.MemoryTypeSemantic) }},
		{"valid_from", "valid_from", func(r *UpdateRequest) {
			at := time.Now().UTC().Add(-time.Hour)
			r.ValidFrom = &at
		}},
		{"valid_until", "valid_until", func(r *UpdateRequest) {
			until := time.Now().UTC().Add(72 * time.Hour)
			r.ValidUntil = OptionalTime{Present: true, At: &until}
		}},
		{"epistemic_status", "epistemic_status", func(r *UpdateRequest) {
			r.EpistemicStatus = ptr(domain.EpistemicHypothesis)
		}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			h := newT5(t)
			folder := h.folder(t, "notes")
			saved := h.confirmedDecision(t, "t51-"+tc.name, "Decidimos usar SQLite como motor.", folder)
			before := h.get(t, saved.MemoryID)
			if before.DecisionConfirmation != domain.DecisionConfirmed {
				t.Fatalf("fixture DecisionConfirmation = %q, want confirmed", before.DecisionConfirmation)
			}

			req := UpdateRequest{
				IdempotencyKey:  "t51-update-" + tc.name,
				MemoryID:        saved.MemoryID,
				ExpectedVersion: 1,
			}
			tc.apply(&req)
			res, err := h.agentUpdate(t, req)
			if err != nil {
				t.Fatalf("Update = %v", err)
			}
			if res.PendingCaseID.IsEmpty() {
				t.Fatal("PendingCaseID is empty, want the opened proposal case")
			}
			if res.Version != 1 || !res.UnchangedVersion || len(res.ChangedFields) != 0 {
				t.Errorf("result = version %d unchanged %v changed %v, want unchanged version 1", res.Version, res.UnchangedVersion, res.ChangedFields)
			}

			after := h.get(t, saved.MemoryID)
			if after.Version != 1 || after.Content != before.Content || after.MemoryType != before.MemoryType ||
				!after.ValidFrom.Equal(before.ValidFrom) || !sameOptionalTime(after.ValidUntil, before.ValidUntil) ||
				after.EpistemicStatus != before.EpistemicStatus ||
				after.ScopeComponent != before.ScopeComponent {
				t.Errorf("memory changed after proposal:\n before %+v\n after  %+v", before, after)
			}
			if after.DecisionConfirmation != domain.DecisionConfirmed {
				t.Errorf("DecisionConfirmation = %q, want confirmed", after.DecisionConfirmation)
			}
			open, ok := openCaseOfCause(t, after, domain.CaseCauseConfirmedDecisionChange)
			if !ok {
				t.Fatalf("OpenCases = %+v, want a confirmed_decision_change case", after.OpenCases)
			}
			if open.CaseID != res.PendingCaseID || open.Kind != domain.CaseKindApproval ||
				open.ProposedForMemoryID != saved.MemoryID || open.ProposedForVersion != 1 {
				t.Errorf("open case = %+v, want case %q on the confirmed version 1", open, res.PendingCaseID)
			}
			if !hasString(open.ProposedFields, tc.field) {
				t.Errorf("ProposedFields = %v, want %q", open.ProposedFields, tc.field)
			}

			pending, err := h.trustedPending(t, PendingRequest{ProjectID: saved.ProjectID})
			if err != nil {
				t.Fatalf("Pending = %v", err)
			}
			entry, ok := pendingCaseOfCause(t, pending, domain.CaseCauseConfirmedDecisionChange)
			if !ok {
				t.Fatalf("Pending = %+v, want the proposal case", pending.Cases)
			}
			if entry.CaseID != res.PendingCaseID || !hasString(entry.ProposedFields, tc.field) ||
				strings.TrimSpace(entry.ProposedChange) == "" || entry.ProposedForVersion != 1 {
				t.Errorf("pending entry = %+v, want the proposal with fields, change and version", entry)
			}

			if hist := h.history(t, saved.MemoryID); len(hist.Versions) != 1 {
				t.Errorf("history versions = %d, want 1: the proposal writes no version", len(hist.Versions))
			}
			if versions := countRows(t, openRawDB(t, h.dbPath), "memory_versions"); versions != 1 {
				t.Errorf("memory_versions rows = %d, want 1", versions)
			}
		})
	}
}

// T127 (§5): an agent cannot change topic_key or scope_component of a
// confirmed decision: it proposes the change in an approval case and the
// confirmed memory stays as it is.
func TestT127AgentTopicKeyOrScopeComponentChangeOnConfirmedDecisionProposes(t *testing.T) {
	cases := []struct {
		name  string
		field string
		apply func(*UpdateRequest)
	}{
		{"topic_key", "topic_key", func(r *UpdateRequest) { r.TopicKey = ptr("otro/tema") }},
		{"scope_component", "scope_component", func(r *UpdateRequest) { r.ScopeComponent = ptr("motor") }},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			h := newT5(t)
			folder := h.folder(t, "notes")
			save := completeSave("t127-"+tc.name, "Decidimos usar SQLite como motor.", folder)
			save.MemoryType = domain.MemoryTypeDecision
			save.TopicKey = "base-de-datos/motor"
			save.ScopeComponent = "base"
			saved, err := h.agentSave(t, save)
			if err != nil {
				t.Fatalf("Save decision = %v", err)
			}
			if _, err := h.trustedResolve(t, ResolveRequest{
				IdempotencyKey:   "t127-" + tc.name + "-confirm",
				CaseID:           saved.PendingCaseID,
				Resolution:       domain.CaseResolutionApproved,
				ResolutionReason: "la persona lo aprueba",
				ExpectedVersion:  1,
			}); err != nil {
				t.Fatalf("confirm decision = %v", err)
			}
			before := h.get(t, saved.MemoryID)
			beforeVersion := h.history(t, saved.MemoryID).Versions[0]

			req := UpdateRequest{
				IdempotencyKey:  "t127-update-" + tc.name,
				MemoryID:        saved.MemoryID,
				ExpectedVersion: 1,
			}
			tc.apply(&req)
			res, err := h.agentUpdate(t, req)
			if err != nil {
				t.Fatalf("Update = %v", err)
			}
			if res.PendingCaseID.IsEmpty() {
				t.Fatal("PendingCaseID is empty, want the opened proposal case")
			}
			after := h.get(t, saved.MemoryID)
			afterVersion := h.history(t, saved.MemoryID).Versions[0]
			if after.Version != 1 || afterVersion.TopicKey != beforeVersion.TopicKey ||
				afterVersion.ScopeComponent != beforeVersion.ScopeComponent || after.ScopeComponent != before.ScopeComponent {
				t.Errorf("confirmed decision changed: topic_key %q -> %q, scope_component %q -> %q, version %d",
					beforeVersion.TopicKey, afterVersion.TopicKey, beforeVersion.ScopeComponent, afterVersion.ScopeComponent, after.Version)
			}
			if after.DecisionConfirmation != domain.DecisionConfirmed || after.Content != before.Content {
				t.Errorf("confirmed decision state changed: %+v", after)
			}
			open, ok := openCaseOfCause(t, after, domain.CaseCauseConfirmedDecisionChange)
			if !ok {
				t.Fatalf("OpenCases = %+v, want a confirmed_decision_change case", after.OpenCases)
			}
			if !hasString(open.ProposedFields, tc.field) {
				t.Errorf("ProposedFields = %v, want %q", open.ProposedFields, tc.field)
			}
		})
	}
}

// D-E3-6 (§7): the proposed change of a case passes the secret filter; the
// secret value never reaches the case row, the response or the database.
func TestE3ProposedChangePassesSecretFilter(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.confirmedDecision(t, "secret-change", "Decidimos usar SQLite como motor.", folder)
	secret := fakeSecrets()[port.SecretPassword]

	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "secret-change-update",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		ScopeComponent:  ptr("motor password = " + secret),
	})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	if !containsMarker(res.SecretMarkers, "scope_component", port.SecretPassword) {
		t.Errorf("SecretMarkers = %+v, want scope_component/password", res.SecretMarkers)
	}
	if res.PendingCaseID.IsEmpty() {
		t.Fatal("PendingCaseID is empty, want the opened proposal case")
	}
	pending, err := h.trustedPending(t, PendingRequest{ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	entry, ok := pendingCaseOfCause(t, pending, domain.CaseCauseConfirmedDecisionChange)
	if !ok {
		t.Fatalf("Pending = %+v, want the proposal case", pending.Cases)
	}
	if strings.Contains(entry.ProposedChange, secret) {
		t.Errorf("ProposedChange carries the secret value: %q", entry.ProposedChange)
	}
	if !strings.Contains(entry.ProposedChange, "[secret:password]") {
		t.Errorf("ProposedChange = %q, want the typed secret marker", entry.ProposedChange)
	}
	assertSecretAbsentFromValue(t, "UpdateResult", res, secret)
	assertSecretAbsentFromValue(t, "PendingResult", pending, secret)
	assertSecretAbsentFromStore(t, h.dbPath, secret)
}

// T109 (§5): a second proposal of the same cause on the same memory creates
// nothing and returns proposal_exists with the open case id; the rejected
// attempt stores no idempotency key so a retry after the case closes works.
func TestT109SecondProposalReturnsProposalExistsWithOpenCaseID(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.confirmedDecision(t, "t109", "Decidimos usar SQLite como motor.", folder)

	first, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t109-first",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		MemoryType:      ptr(domain.MemoryTypeSemantic),
	})
	if err != nil {
		t.Fatalf("first Update = %v", err)
	}
	if first.PendingCaseID.IsEmpty() {
		t.Fatal("first PendingCaseID is empty, want the opened case")
	}
	totalBefore, openBefore := pendingCaseRows(t, h)
	countsBefore := tableCounts(t, h.dbPath)

	secondReq := UpdateRequest{
		IdempotencyKey:  "t109-second",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		MemoryType:      ptr(domain.MemoryTypeEpisodic),
	}
	_, err = h.agentUpdate(t, secondReq)
	requireCode(t, err, domain.CodeProposalExists, "proposal")
	var de *domain.Error
	if !errors.As(err, &de) {
		t.Fatalf("err = %v, want *domain.Error", err)
	}
	if de.Data["open_case_id"] != first.PendingCaseID {
		t.Errorf("data[open_case_id] = %v, want %q", de.Data["open_case_id"], first.PendingCaseID)
	}
	if totalAfter, openAfter := pendingCaseRows(t, h); totalAfter != totalBefore || openAfter != openBefore {
		t.Errorf("pending_cases = %d total/%d open -> %d/%d: a proposal_exists wrote nothing", totalBefore, openBefore, totalAfter, openAfter)
	}
	if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, countsBefore) {
		t.Errorf("a proposal_exists wrote to the store: %v -> %v", countsBefore, after)
	}
	if got := h.get(t, saved.MemoryID); got.Version != 1 || got.MemoryType != domain.MemoryTypeDecision {
		t.Errorf("memory changed after proposal_exists: version %d type %q", got.Version, got.MemoryType)
	}

	// The rejected attempt stored no key: after the person rejects the open
	// case, retrying the same request with its key is evaluated afresh.
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t109-reject",
		CaseID:           first.PendingCaseID,
		Resolution:       domain.CaseResolutionRejected,
		ResolutionReason: "la persona no lo cambia ahora",
	}); err != nil {
		t.Fatalf("reject first case = %v", err)
	}
	again, err := h.agentUpdate(t, secondReq)
	if err != nil {
		t.Fatalf("retry after rejection = %v", err)
	}
	if again.PendingCaseID.IsEmpty() || again.PendingCaseID == first.PendingCaseID {
		t.Errorf("retry PendingCaseID = %q, want a fresh case after the first closed", again.PendingCaseID)
	}
}

// §5 (E4T1c): approving a confirmed_decision_change applies the proposal as
// ONE new version with the proposed values, provenance_level selected and the
// user confirmation of that version, under the expected_version check, through
// the same path a person's trusted update uses. The old version stays
// immutable and the case closes approved in history.
func TestE3ResolveConfirmedDecisionChangeApprovesAndAppliesProposal(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.confirmedDecision(t, "resolve-change", "Decidimos usar SQLite como motor.", folder)
	before := h.get(t, saved.MemoryID)
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "resolve-change-propose",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		MemoryType:      ptr(domain.MemoryTypeSemantic),
	}); err != nil {
		t.Fatalf("proposal Update = %v", err)
	}
	var caseID domain.ID
	proposed := h.get(t, saved.MemoryID)
	open, ok := openCaseOfCause(t, proposed, domain.CaseCauseConfirmedDecisionChange)
	if !ok {
		t.Fatalf("OpenCases = %+v, want the proposal case", proposed.OpenCases)
	}
	caseID = open.CaseID

	res, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "resolve-change-approve",
		CaseID:           caseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba el cambio y lo aplica con update",
		ExpectedVersion:  1,
	})
	if err != nil {
		t.Fatalf("Resolve approved = %v", err)
	}
	if res.Status != domain.CaseStatusClosed || res.Resolution != domain.CaseResolutionApproved ||
		res.ResolvedBy != personActor() || res.ResolvedAt.IsZero() || res.MemoryID != saved.MemoryID || res.Version != 2 {
		t.Errorf("resolve result = %+v, want closed approved case on memory %q v2 by the person", res, saved.MemoryID)
	}
	// The approved memory becomes a semantic memory, so its decision
	// confirmation is not_applicable, exactly as a direct trusted update of
	// memory_type leaves it; provenance and authority are the user's.
	if res.DecisionConfirmation != domain.DecisionNotApplicable ||
		res.ProvenanceLevel != domain.ProvenanceSelected || res.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("resolve effective state = %q/%q/%q, want not_applicable/selected/user_confirmed",
			res.DecisionConfirmation, res.ProvenanceLevel, res.Authority)
	}
	after := h.get(t, saved.MemoryID)
	// The proposed value (memory_type semantic) is applied on the new version;
	// the content the proposal did not carry stays as it was, and the new
	// version carries the user's confirmation and selected provenance.
	if after.Version != 2 || after.MemoryType != domain.MemoryTypeSemantic || after.Content != before.Content ||
		after.DecisionConfirmation != domain.DecisionNotApplicable ||
		after.ProvenanceLevel != domain.ProvenanceSelected || after.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("memory after approval = version %d type %q content %q confirmation %q provenance %q authority %q, want v2 semantic not_applicable/selected/user_confirmed",
			after.Version, after.MemoryType, after.Content, after.DecisionConfirmation, after.ProvenanceLevel, after.Authority)
	}
	if len(after.OpenCases) != 0 {
		t.Errorf("OpenCases = %+v, want none after approval", after.OpenCases)
	}
	db := openRawDB(t, h.dbPath)
	if n := countRows(t, db, "memory_versions"); n != 2 {
		t.Errorf("memory_versions = %d, want 2: approval inserts one new version", n)
	}
	if n := countRows(t, db, "user_confirmations"); n != 2 {
		t.Errorf("user_confirmations = %d, want 2: approval confirms the new version", n)
	}
	hist := h.history(t, saved.MemoryID)
	var found bool
	for _, c := range hist.Cases {
		if c.CaseID == caseID {
			found = true
			if c.Status != domain.CaseStatusClosed || c.Resolution != domain.CaseResolutionApproved ||
				c.ResolvedBy != personActor() || c.ResolutionReason != "la persona aprueba el cambio y lo aplica con update" ||
				c.ResolvedAt == nil {
				t.Errorf("closed case = %+v, want approved by the person with reason and date", c)
			}
		}
	}
	if !found {
		t.Errorf("history cases = %+v, want the proposal case", hist.Cases)
	}
}

// §5, T54b: an agent cannot apply global scope or a confirmed-decision change
// directly, even with a person_id in its data, and cannot resolve any of these
// approval cases: it is forbidden and the case stays open.
func TestT54bAgentCannotApplyProposalsOrResolveThem(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "t54b", "Decidimos usar SQLite como motor.", folder)
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t54b-confirmed-propose",
		MemoryID:        confirmed.MemoryID,
		ExpectedVersion: 1,
		MemoryType:      ptr(domain.MemoryTypeSemantic),
	}); err != nil {
		t.Fatalf("confirmed proposal = %v", err)
	}
	gotConfirmed := h.get(t, confirmed.MemoryID)
	if gotConfirmed.MemoryType != domain.MemoryTypeDecision || gotConfirmed.Version != 1 {
		t.Errorf("agent applied the confirmed decision change: type %q version %d", gotConfirmed.MemoryType, gotConfirmed.Version)
	}
	change, _ := openCaseOfCause(t, gotConfirmed, domain.CaseCauseConfirmedDecisionChange)

	project := h.saveOne(t, "t54b-project", "El zafiro de base de datos usa SQLite.")
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t54b-global-propose",
		MemoryID:        project.MemoryID,
		ExpectedVersion: 1,
		Scope:           ptr(domain.ScopeGlobal),
	}); err != nil {
		t.Fatalf("global proposal = %v", err)
	}
	gotProject := h.get(t, project.MemoryID)
	if gotProject.Scope != domain.ScopeProject {
		t.Errorf("agent moved the memory to %q without approval", gotProject.Scope)
	}
	global, _ := openCaseOfCause(t, gotProject, domain.CaseCauseGlobalScope)

	countsBefore := tableCounts(t, h.dbPath)
	totalBefore, openBefore := pendingCaseRows(t, h)
	smuggled := domain.Actor{Kind: domain.ActorPerson, PersonID: "person-1", AgentID: "agent-1", DeviceID: "device-1"}
	for _, tc := range []struct {
		name string
		req  ResolveRequest
	}{
		{"change approved agent", ResolveRequest{Actor: agentActor(), IdempotencyKey: "t54b-r1",
			CaseID: change.CaseID, Resolution: domain.CaseResolutionApproved,
			ResolutionReason: "el agente aprueba", ExpectedVersion: 1}},
		{"change approved smuggled person", ResolveRequest{Actor: smuggled, IdempotencyKey: "t54b-r2",
			CaseID: change.CaseID, Resolution: domain.CaseResolutionApproved,
			ResolutionReason: "el agente se hace pasar por la persona", ExpectedVersion: 1}},
		{"change rejected agent", ResolveRequest{Actor: agentActor(), IdempotencyKey: "t54b-r3",
			CaseID: change.CaseID, Resolution: domain.CaseResolutionRejected,
			ResolutionReason: "el agente rechaza"}},
		{"global approved agent", ResolveRequest{Actor: agentActor(), IdempotencyKey: "t54b-r4",
			CaseID: global.CaseID, Resolution: domain.CaseResolutionApproved,
			ResolutionReason: "el agente aprueba", ExpectedVersion: 1}},
		{"global approved smuggled person", ResolveRequest{Actor: smuggled, IdempotencyKey: "t54b-r5",
			CaseID: global.CaseID, Resolution: domain.CaseResolutionApproved,
			ResolutionReason: "el agente se hace pasar por la persona", ExpectedVersion: 1}},
		{"global rejected agent", ResolveRequest{Actor: agentActor(), IdempotencyKey: "t54b-r6",
			CaseID: global.CaseID, Resolution: domain.CaseResolutionRejected,
			ResolutionReason: "el agente rechaza"}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			_, err := h.agentResolve(t, tc.req)
			requireCode(t, err, domain.CodeForbidden, "case_id")
		})
	}
	stillConfirmed := h.get(t, confirmed.MemoryID)
	if _, ok := openCaseOfCause(t, stillConfirmed, domain.CaseCauseConfirmedDecisionChange); !ok {
		t.Errorf("change case was closed by a forbidden resolve: %+v", stillConfirmed.OpenCases)
	}
	if stillConfirmed.MemoryType != domain.MemoryTypeDecision {
		t.Errorf("MemoryType = %q, want decision after forbidden resolves", stillConfirmed.MemoryType)
	}
	stillProject := h.get(t, project.MemoryID)
	if _, ok := openCaseOfCause(t, stillProject, domain.CaseCauseGlobalScope); !ok {
		t.Errorf("global case was closed by a forbidden resolve: %+v", stillProject.OpenCases)
	}
	if stillProject.Scope != domain.ScopeProject {
		t.Errorf("Scope = %q, want project after forbidden resolves", stillProject.Scope)
	}
	if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, countsBefore) {
		t.Errorf("forbidden resolves wrote to the store: %v -> %v", countsBefore, after)
	}
	if totalAfter, openAfter := pendingCaseRows(t, h); totalAfter != totalBefore || openAfter != openBefore {
		t.Errorf("pending_cases = %d/%d -> %d/%d, want unchanged by forbidden resolves", totalBefore, openBefore, totalAfter, openAfter)
	}
}

// T52 (§5): an agent update asking global scope opens one approval case
// global_scope on the current version, the memory stays in its project with
// no new version, and a repeat returns proposal_exists.
func TestT52AgentUpdateGlobalScopeProposesAndKeepsProject(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved, err := h.agentSave(t, completeSave("t52", "El zafiro de base de datos usa SQLite.", folder))
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	before := h.get(t, saved.MemoryID)

	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t52-global",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Scope:           ptr(domain.ScopeGlobal),
	})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	if res.PendingCaseID.IsEmpty() {
		t.Fatal("PendingCaseID is empty, want the global_scope case")
	}
	if res.Version != 1 || !res.UnchangedVersion {
		t.Errorf("result = version %d unchanged %v, want unchanged version 1", res.Version, res.UnchangedVersion)
	}
	after := h.get(t, saved.MemoryID)
	if after.Scope != domain.ScopeProject || after.ProjectID != before.ProjectID || after.Version != 1 || after.Content != before.Content {
		t.Errorf("memory after global proposal = scope %q project %q version %d content %q, want unchanged project memory",
			after.Scope, after.ProjectID, after.Version, after.Content)
	}
	open, ok := openCaseOfCause(t, after, domain.CaseCauseGlobalScope)
	if !ok {
		t.Fatalf("OpenCases = %+v, want a global_scope case", after.OpenCases)
	}
	if open.CaseID != res.PendingCaseID || open.ProposedForMemoryID != saved.MemoryID || open.ProposedForVersion != 1 ||
		!hasString(open.ProposedFields, "scope") {
		t.Errorf("global case = %+v, want case %q on version 1 proposing scope", open, res.PendingCaseID)
	}

	// The memory is still not visible as a global memory from another project.
	other := h.saveOne(t, "t52-other", "Otra memoria del otro proyecto.")
	search, err := h.search(t, SearchRequest{Query: "zafiro", ProjectID: other.ProjectID, ScopeFilter: port.ScopeFilterGlobal})
	if err != nil {
		t.Fatalf("Search(global) = %v", err)
	}
	if len(search.Entries) != 0 {
		t.Errorf("global search from another project = %+v, want none", search.Entries)
	}

	totalBefore, openBefore := pendingCaseRows(t, h)
	countsBefore := tableCounts(t, h.dbPath)
	_, err = h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t52-global-again",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Scope:           ptr(domain.ScopeGlobal),
	})
	requireCode(t, err, domain.CodeProposalExists, "proposal")
	var de *domain.Error
	if !errors.As(err, &de) {
		t.Fatalf("err = %v, want *domain.Error", err)
	}
	if de.Data["open_case_id"] != res.PendingCaseID {
		t.Errorf("data[open_case_id] = %v, want %q", de.Data["open_case_id"], res.PendingCaseID)
	}
	if totalAfter, openAfter := pendingCaseRows(t, h); totalAfter != totalBefore || openAfter != openBefore {
		t.Errorf("pending_cases = %d/%d -> %d/%d, want unchanged", totalBefore, openBefore, totalAfter, openAfter)
	}
	if afterCounts := tableCounts(t, h.dbPath); !reflect.DeepEqual(afterCounts, countsBefore) {
		t.Errorf("proposal_exists wrote to the store: %v -> %v", countsBefore, afterCounts)
	}

	// The trusted client asking global applies directly with its own
	// confirm_global confirmation and no approval case since E3T5 (T08); that
	// path is covered by TestE3TrustedUpdateGlobalScopeConfirmsAndOpensNoCase.
}

// T07 (§9.2, §5): an agent save asking global scope stores the memory in its
// project and opens an approval case global_scope; it does not appear in a
// global search from another project.
func TestT07AgentSaveGlobalScopeStaysProjectAndOpensCase(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("t07", "El zafiro de base de datos usa SQLite.", folder)
	req.Scope = domain.ScopeGlobal
	res, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if res.MemoryID.IsEmpty() || res.PendingCaseID.IsEmpty() {
		t.Fatalf("result = %+v, want a memory and its global_scope case", res)
	}
	got := h.get(t, res.MemoryID)
	if got.Scope != domain.ScopeProject || got.ProjectID.IsEmpty() {
		t.Errorf("saved memory = scope %q project %q, want project scope in its project", got.Scope, got.ProjectID)
	}
	open, ok := openCaseOfCause(t, got, domain.CaseCauseGlobalScope)
	if !ok {
		t.Fatalf("OpenCases = %+v, want the global_scope case", got.OpenCases)
	}
	if open.CaseID != res.PendingCaseID || open.ProposedForMemoryID != res.MemoryID || open.ProposedForVersion != 1 ||
		!hasString(open.ProposedFields, "scope") {
		t.Errorf("global case = %+v, want case %q on version 1 proposing scope", open, res.PendingCaseID)
	}
	pending, err := h.trustedPending(t, PendingRequest{ProjectID: res.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	if _, ok := pendingCaseOfCause(t, pending, domain.CaseCauseGlobalScope); !ok {
		t.Errorf("Pending = %+v, want the global_scope case", pending.Cases)
	}

	// Another project neither sees it as global nor finds it in a global search.
	other := h.saveOne(t, "t07-other", "Otra memoria del otro proyecto sobre girasoles.")
	found, err := h.search(t, SearchRequest{Query: "zafiro", ProjectID: other.ProjectID, ScopeFilter: port.ScopeFilterGlobal})
	if err != nil {
		t.Fatalf("Search(global) = %v", err)
	}
	if len(found.Entries) != 0 {
		t.Errorf("global search from another project = %+v, want none", found.Entries)
	}

	// The trusted client asking global applies directly since E3T5 (T08); the
	// agent path keeps the memory in its project and opens the case.
}

// T100, T126 (§5, §17, D-E3-2): the person approves a global_scope case. The
// same memory_id becomes global with project_id null and origin_project_id
// kept, no new version is created, its entity links gain global entities by
// name and kind while the project links remain as history, and the change is
// traced by the approval case and a confirm_global confirmation visible in
// history.
func TestT100ApproveGlobalScopeMovesSameMemoryKeepsOriginAndGlobalEntities(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("t100", "El zafiro de base de datos usa SQLite.", folder)
	req.Entities = []EntityInput{{Name: "Motor", Kind: "component"}}
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	projectID := saved.ProjectID
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t100-propose",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Scope:           ptr(domain.ScopeGlobal),
	}); err != nil {
		t.Fatalf("global proposal = %v", err)
	}
	got := h.get(t, saved.MemoryID)
	open, ok := openCaseOfCause(t, got, domain.CaseCauseGlobalScope)
	if !ok {
		t.Fatalf("OpenCases = %+v, want the global_scope case", got.OpenCases)
	}

	res, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t100-approve",
		CaseID:           open.CaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba el ambito global",
		ExpectedVersion:  1,
	})
	if err != nil {
		t.Fatalf("Resolve approved = %v", err)
	}
	if res.Status != domain.CaseStatusClosed || res.Resolution != domain.CaseResolutionApproved ||
		res.ResolvedBy != personActor() || res.ResolvedAt.IsZero() || res.MemoryID != saved.MemoryID {
		t.Errorf("resolve result = %+v, want closed approved case for the same memory", res)
	}

	after := h.get(t, saved.MemoryID)
	if after.MemoryID != saved.MemoryID || after.Scope != domain.ScopeGlobal || !after.ProjectID.IsEmpty() {
		t.Errorf("memory after approval = id %q scope %q project %q, want same id, global and no project",
			after.MemoryID, after.Scope, after.ProjectID)
	}
	if after.OriginProjectID != projectID {
		t.Errorf("OriginProjectID = %q, want the source project %q", after.OriginProjectID, projectID)
	}
	if after.Version != 1 {
		t.Errorf("Version = %d, want 1: scope is not versioned", after.Version)
	}
	if len(after.Entities) != 1 || after.Entities[0].Name() != "Motor" || after.Entities[0].Kind() != "component" ||
		after.Entities[0].Scope() != domain.ScopeGlobal || !after.Entities[0].ProjectID().IsEmpty() {
		t.Errorf("get Entities = %+v, want the global Motor/component entity", after.Entities)
	}
	if len(after.OpenCases) != 0 {
		t.Errorf("OpenCases = %+v, want none after approval", after.OpenCases)
	}

	// Approving global_scope writes no duplicate and no extra confirmation
	// beyond confirm_global.
	if !res.DuplicateOf.IsEmpty() {
		t.Errorf("Resolve DuplicateOf = %q, want none when no global duplicate exists", res.DuplicateOf)
	}
	// The project link row is not rewritten or deleted: version 1 now has both
	// the project link (history) and the added global link.
	db := openRawDB(t, h.dbPath)
	var links, entities int
	if err := db.QueryRow("SELECT count(*) FROM memory_entities WHERE memory_id = ? AND version_number = 1",
		string(saved.MemoryID)).Scan(&links); err != nil {
		t.Fatalf("count memory_entities: %v", err)
	}
	if links != 2 {
		t.Errorf("memory_entities links = %d, want 2 (project history link plus global link)", links)
	}
	if err := db.QueryRow("SELECT count(*) FROM entities").Scan(&entities); err != nil {
		t.Fatalf("count entities: %v", err)
	}
	if entities != 2 {
		t.Errorf("entities = %d, want 2 (project entity kept plus global entity)", entities)
	}
	if n := countRows(t, db, "memory_versions"); n != 1 {
		t.Errorf("memory_versions = %d, want 1: approving global_scope creates no version", n)
	}

	// T126: the confirmation confirm_global names the exact memory and version
	// with person and device, and history shows the approved case and the
	// confirmation of the version.
	var action, personID, deviceID, confirmedCase string
	var memoryVersion int
	if err := db.QueryRow(`SELECT action, person_id, device_id, case_id, memory_version
		FROM user_confirmations WHERE memory_id = ?`, string(saved.MemoryID)).
		Scan(&action, &personID, &deviceID, &confirmedCase, &memoryVersion); err != nil {
		t.Fatalf("read confirm_global row: %v", err)
	}
	if action != string(port.ActionConfirmGlobal) || personID != "person-1" || deviceID != "device-1" ||
		confirmedCase != string(open.CaseID) || memoryVersion != 1 {
		t.Errorf("confirmation = %s %s %s case %s v%d, want confirm_global person-1 device-1 case %q v1",
			action, personID, deviceID, confirmedCase, memoryVersion, open.CaseID)
	}
	hist := h.history(t, saved.MemoryID)
	if len(hist.Versions) != 1 || !hist.Versions[0].Confirmed || hist.Versions[0].ProvenanceLevel != domain.ProvenanceDeclared {
		t.Errorf("history versions = %+v, want one version with origin declared and confirmed", hist.Versions)
	}
	var foundCase bool
	for _, c := range hist.Cases {
		if c.CaseID == open.CaseID {
			foundCase = true
			if c.Status != domain.CaseStatusClosed || c.Resolution != domain.CaseResolutionApproved ||
				c.ResolvedBy != personActor() || c.ResolutionReason != "la persona aprueba el ambito global" {
				t.Errorf("history case = %+v, want approved by the person with reason", c)
			}
		}
	}
	if !foundCase {
		t.Errorf("history cases = %+v, want the global_scope case", hist.Cases)
	}

	// Another project sees the memory as global.
	other := h.saveOne(t, "t100-other", "Otra memoria del otro proyecto sobre girasoles.")
	found, err := h.search(t, SearchRequest{Query: "zafiro", ProjectID: other.ProjectID, ScopeFilter: port.ScopeFilterGlobal})
	if err != nil {
		t.Fatalf("Search(global) = %v", err)
	}
	if len(found.Entries) != 1 || found.Entries[0].MemoryID != saved.MemoryID {
		t.Errorf("global search from another project = %+v, want the promoted memory", found.Entries)
	}
}

// T101 (§5, §11): when an exact global duplicate exists, the user sees it in
// pending before approving; approving still applies global scope, reports the
// duplicate and never merges or changes the existing global memory.
func TestT101ApproveGlobalScopeReportsExistingGlobalDuplicateAndNeverMerges(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved, err := h.agentSave(t, completeSave("t101", "El zafiro de base de datos usa SQLite.", folder))
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	existing := seedSearchMemory(t, h, "", domain.ScopeGlobal, "  el ZAFIRO de base de datos usa sqlite. ")
	existingBefore := h.get(t, existing)

	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t101-propose",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Scope:           ptr(domain.ScopeGlobal),
	}); err != nil {
		t.Fatalf("global proposal = %v", err)
	}
	got := h.get(t, saved.MemoryID)
	open, ok := openCaseOfCause(t, got, domain.CaseCauseGlobalScope)
	if !ok {
		t.Fatalf("OpenCases = %+v, want the global_scope case", got.OpenCases)
	}

	pending, err := h.trustedPending(t, PendingRequest{ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	entry, ok := pendingCaseOfCause(t, pending, domain.CaseCauseGlobalScope)
	if !ok {
		t.Fatalf("Pending = %+v, want the global_scope case", pending.Cases)
	}
	if entry.DuplicateOf != existing {
		t.Errorf("pending DuplicateOf = %q, want the existing global duplicate %q before approving", entry.DuplicateOf, existing)
	}

	res, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t101-approve",
		CaseID:           open.CaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba sabiendo del duplicado",
		ExpectedVersion:  1,
	})
	if err != nil {
		t.Fatalf("Resolve approved = %v", err)
	}
	if res.DuplicateOf != existing {
		t.Errorf("Resolve DuplicateOf = %q, want the existing global duplicate %q", res.DuplicateOf, existing)
	}
	after := h.get(t, saved.MemoryID)
	if after.Scope != domain.ScopeGlobal || !after.ProjectID.IsEmpty() || after.OriginProjectID != saved.ProjectID {
		t.Errorf("approved memory = scope %q project %q origin %q, want global with origin %q",
			after.Scope, after.ProjectID, after.OriginProjectID, saved.ProjectID)
	}
	existingAfter := h.get(t, existing)
	// Every other field of the existing global duplicate is unchanged: content,
	// versions, scope, authority, confirmations and evidence stay exactly as
	// they were, never merged or rewritten.
	beforeOther, afterOther := existingBefore, existingAfter
	beforeOther.OpenCases, afterOther.OpenCases = nil, nil
	if !reflect.DeepEqual(afterOther, beforeOther) {
		t.Errorf("existing global duplicate changed:\n before %+v\n after  %+v", existingBefore, existingAfter)
	}
	// Its open cases differ exactly by the one mechanical duplicate case between
	// the two global memories that the curation after the approval opened
	// (§13, T101b).
	if len(existingBefore.OpenCases) != 0 {
		t.Errorf("existing global duplicate OpenCases before approval = %+v, want none", existingBefore.OpenCases)
	}
	if len(existingAfter.OpenCases) != 1 {
		t.Fatalf("existing global duplicate OpenCases after approval = %+v, want exactly the open duplicate case", existingAfter.OpenCases)
	}
	dupCase := existingAfter.OpenCases[0]
	if dupCase.Kind != domain.CaseKindMechanical || dupCase.CauseCode != domain.CaseCauseDuplicate ||
		dupCase.Status != domain.CaseStatusOpen {
		t.Errorf("open case of the existing global duplicate = %+v, want an open mechanical duplicate case", dupCase)
	}
	if !((dupCase.MemoryID == existing && dupCase.SecondMemoryID == saved.MemoryID) ||
		(dupCase.MemoryID == saved.MemoryID && dupCase.SecondMemoryID == existing)) {
		t.Errorf("duplicate case pair = (%q, %q), want the two global memories %q and %q in either order",
			dupCase.MemoryID, dupCase.SecondMemoryID, existing, saved.MemoryID)
	}
	if !dupCase.ProjectID.IsEmpty() {
		t.Errorf("duplicate case ProjectID = %q, want empty for two global memories", dupCase.ProjectID)
	}
	if n := countRows(t, openRawDB(t, h.dbPath), "memories"); n != 2 {
		t.Errorf("memories = %d, want 2: the duplicate is reported, never merged", n)
	}
	if versions := countRows(t, openRawDB(t, h.dbPath), "memory_versions"); versions != 2 {
		t.Errorf("memory_versions = %d, want 2 (one per memory, no merge, no new version)", versions)
	}
}

// T114 (§11.1, §5): a save whose topic_key matches a confirmed decision shows
// it in topic_matches; the agent can only propose a change to the confirmed
// decision through an approval case, and the confirmed decision stays intact.
func TestT114SaveTopicKeyMatchingConfirmedDecisionOnlyAllowsProposal(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	decisionReq := completeSave("t114-decision", "Decidimos usar SQLite como motor.", folder)
	decisionReq.MemoryType = domain.MemoryTypeDecision
	decisionReq.TopicKey = "base-de-datos/motor"
	saved, err := h.agentSave(t, decisionReq)
	if err != nil {
		t.Fatalf("Save decision = %v", err)
	}
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t114-confirm",
		CaseID:           saved.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona lo aprueba",
		ExpectedVersion:  1,
	}); err != nil {
		t.Fatalf("confirm decision = %v", err)
	}
	before := h.get(t, saved.MemoryID)

	other, err := h.agentSave(t, saveWithTopic("t114-other", "El motor de reservas usa SQLite con indices.", folder, "Base de Datos / Motor"))
	if err != nil {
		t.Fatalf("Save other = %v", err)
	}
	if len(other.TopicMatches) == 0 {
		t.Fatalf("TopicMatches = %+v, want the confirmed decision sharing the topic", other.TopicMatches)
	}
	found := false
	for _, m := range other.TopicMatches {
		if m.MemoryID == saved.MemoryID {
			found = true
		}
	}
	if !found {
		t.Errorf("TopicMatches = %+v, want the confirmed decision %q", other.TopicMatches, saved.MemoryID)
	}
	unchanged := h.get(t, saved.MemoryID)
	if unchanged.Version != 1 || h.history(t, saved.MemoryID).Versions[0].TopicKey != "base-de-datos/motor" ||
		unchanged.Content != before.Content || unchanged.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("confirmed decision changed by the topic match: %+v", unchanged)
	}

	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t114-propose",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		TopicKey:        ptr("otro/tema"),
	})
	if err != nil {
		t.Fatalf("agent Update on confirmed decision = %v", err)
	}
	if res.PendingCaseID.IsEmpty() {
		t.Fatal("PendingCaseID is empty, want the proposal case")
	}
	after := h.get(t, saved.MemoryID)
	if h.history(t, saved.MemoryID).Versions[0].TopicKey != "base-de-datos/motor" || after.Content != before.Content ||
		after.Version != 1 || after.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("confirmed decision changed by the proposal: %+v", after)
	}
	hist := h.history(t, saved.MemoryID)
	if len(hist.Versions) != 1 || !hist.Versions[0].Confirmed {
		t.Errorf("history versions = %+v, want one confirmed version unchanged", hist.Versions)
	}
}

// §5: rejecting either proposal cause closes the case, records who resolved it
// and changes nothing in the memory or its versions and confirmations.
func TestE3RejectingProposalCasesChangesNothingAndRecordsResolver(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "reject-change", "Decidimos usar SQLite como motor.", folder)
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "reject-change-propose",
		MemoryID:        confirmed.MemoryID,
		ExpectedVersion: 1,
		MemoryType:      ptr(domain.MemoryTypeSemantic),
	}); err != nil {
		t.Fatalf("change proposal = %v", err)
	}
	confirmedBefore := h.get(t, confirmed.MemoryID)
	changeCase, ok := openCaseOfCause(t, confirmedBefore, domain.CaseCauseConfirmedDecisionChange)
	if !ok {
		t.Fatalf("OpenCases = %+v, want the change case", confirmedBefore.OpenCases)
	}

	project := h.saveOne(t, "reject-global", "El zafiro de base de datos usa SQLite.")
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "reject-global-propose",
		MemoryID:        project.MemoryID,
		ExpectedVersion: 1,
		Scope:           ptr(domain.ScopeGlobal),
	}); err != nil {
		t.Fatalf("global proposal = %v", err)
	}
	projectBefore := h.get(t, project.MemoryID)
	globalCase, ok := openCaseOfCause(t, projectBefore, domain.CaseCauseGlobalScope)
	if !ok {
		t.Fatalf("OpenCases = %+v, want the global case", projectBefore.OpenCases)
	}
	confirmationsBefore := countRows(t, openRawDB(t, h.dbPath), "user_confirmations")

	for _, tc := range []struct {
		name   string
		caseID domain.ID
		key    string
		reason string
	}{
		{"confirmed_decision_change", changeCase.CaseID, "reject-change-resolve", "la persona rechaza el cambio"},
		{"global_scope", globalCase.CaseID, "reject-global-resolve", "la persona rechaza el ambito global"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			res, err := h.trustedResolve(t, ResolveRequest{
				IdempotencyKey:   tc.key,
				CaseID:           tc.caseID,
				Resolution:       domain.CaseResolutionRejected,
				ResolutionReason: tc.reason,
				ExpectedVersion:  1,
			})
			if err != nil {
				t.Fatalf("Resolve rejected = %v", err)
			}
			if res.Status != domain.CaseStatusClosed || res.Resolution != domain.CaseResolutionRejected ||
				res.ResolvedBy != personActor() || res.ResolvedAt.IsZero() || res.ResolutionReason != tc.reason {
				t.Errorf("resolve result = %+v, want closed rejected case with resolver, reason and date", res)
			}
		})
	}

	confirmedAfter := h.get(t, confirmed.MemoryID)
	if confirmedAfter.Version != 1 || confirmedAfter.MemoryType != domain.MemoryTypeDecision ||
		confirmedAfter.Content != confirmedBefore.Content ||
		confirmedAfter.DecisionConfirmation != confirmedBefore.DecisionConfirmation {
		t.Errorf("confirmed decision changed by rejection: %+v", confirmedAfter)
	}
	if _, ok := openCaseOfCause(t, confirmedAfter, domain.CaseCauseConfirmedDecisionChange); ok {
		t.Errorf("change case still open after rejection: %+v", confirmedAfter.OpenCases)
	}
	projectAfter := h.get(t, project.MemoryID)
	if projectAfter.Scope != domain.ScopeProject || projectAfter.ProjectID != projectBefore.ProjectID ||
		projectAfter.Version != 1 || projectAfter.Content != projectBefore.Content {
		t.Errorf("project memory changed by rejection: %+v", projectAfter)
	}
	if _, ok := openCaseOfCause(t, projectAfter, domain.CaseCauseGlobalScope); ok {
		t.Errorf("global case still open after rejection: %+v", projectAfter.OpenCases)
	}
	db := openRawDB(t, h.dbPath)
	if n := countRows(t, db, "user_confirmations"); n != confirmationsBefore {
		t.Errorf("user_confirmations = %d, want %d: a rejection writes no confirmation", n, confirmationsBefore)
	}
	if n := countRows(t, db, "memory_versions"); n != 2 {
		t.Errorf("memory_versions = %d, want 2 (one per memory)", n)
	}
	// Both closed cases keep the resolver in history.
	for _, memoryID := range []domain.ID{confirmed.MemoryID, project.MemoryID} {
		var found bool
		for _, c := range h.history(t, memoryID).Cases {
			if c.Resolution == domain.CaseResolutionRejected && c.ResolvedBy == personActor() {
				found = true
			}
		}
		if !found {
			t.Errorf("history of %q lacks the rejected case with its resolver", memoryID)
		}
	}
}

// §12: the brief index marks pending_proposal while a memory has an open
// proposal, get returns the open cases and pending lists the proposal, and the
// label disappears once the case is resolved.
func TestE3SearchAndGetShowPendingProposal(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.confirmedDecision(t, "label", "Decidimos usar SQLite como motor.", folder)

	beforeSearch, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	if len(beforeSearch.Entries) != 1 || beforeSearch.Entries[0].PendingProposal {
		t.Errorf("search before proposal = %+v, want PendingProposal false", beforeSearch.Entries)
	}
	beforeGet := h.get(t, saved.MemoryID)
	if beforeGet.PendingProposal || len(beforeGet.OpenCases) != 0 {
		t.Errorf("get before proposal = pending_proposal %v cases %+v, want false/none", beforeGet.PendingProposal, beforeGet.OpenCases)
	}

	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "label-propose",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		MemoryType:      ptr(domain.MemoryTypeSemantic),
	}); err != nil {
		t.Fatalf("proposal Update = %v", err)
	}
	duringSearch, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	if len(duringSearch.Entries) != 1 || !duringSearch.Entries[0].PendingProposal {
		t.Errorf("search with open proposal = %+v, want PendingProposal true", duringSearch.Entries)
	}
	duringGet := h.get(t, saved.MemoryID)
	if !duringGet.PendingProposal {
		t.Error("get PendingProposal = false, want true while a proposal is open")
	}
	open, ok := openCaseOfCause(t, duringGet, domain.CaseCauseConfirmedDecisionChange)
	if !ok {
		t.Fatalf("get OpenCases = %+v, want the proposal case", duringGet.OpenCases)
	}
	pending, err := h.trustedPending(t, PendingRequest{ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	entry, ok := pendingCaseOfCause(t, pending, domain.CaseCauseConfirmedDecisionChange)
	if !ok || entry.CaseID != open.CaseID || strings.TrimSpace(entry.ProposedChange) == "" ||
		len(entry.ProposedFields) == 0 {
		t.Errorf("Pending = %+v, want the proposal case with its change and fields", pending.Cases)
	}

	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "label-reject",
		CaseID:           open.CaseID,
		Resolution:       domain.CaseResolutionRejected,
		ResolutionReason: "la persona lo rechaza",
	}); err != nil {
		t.Fatalf("reject = %v", err)
	}
	afterSearch, err := h.search(t, SearchRequest{Query: "sqlite", ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	if len(afterSearch.Entries) != 1 || afterSearch.Entries[0].PendingProposal {
		t.Errorf("search after rejection = %+v, want PendingProposal false", afterSearch.Entries)
	}
	if afterGet := h.get(t, saved.MemoryID); afterGet.PendingProposal {
		t.Error("get PendingProposal = true after the case closed")
	}
}

// T66 (§15): rejected writes of save (invalid_input, forbidden, secret_rejected)
// and update (version_conflict, proposal_exists) leave pending_cases exactly as
// it was: no case row is attributable to the refused attempt.
func TestT66RejectedWritesLeaveNoPendingCaseRows(t *testing.T) {
	t.Run("save", func(t *testing.T) {
		h := newT5(t)
		folder := h.folder(t, "notes")
		totalBefore, openBefore := pendingCaseRows(t, h)

		invalid := completeSave("t66-invalid", "Contenido valido.", folder)
		invalid.Source = ""
		_, err := h.agentSave(t, invalid)
		requireCode(t, err, domain.CodeInvalidInput, "source")

		forbidden := completeSave("t66-forbidden", "Contenido valido.", folder)
		forbidden.ProvenanceLevel = domain.ProvenanceCited
		_, err = h.agentSave(t, forbidden)
		requireCode(t, err, domain.CodeForbidden, "provenance_level")

		secret := completeSave("t66-secret", "password = "+fakeSecrets()[port.SecretPassword], folder)
		_, err = h.agentSave(t, secret)
		requireCode(t, err, domain.CodeSecretRejected, "content")

		if totalAfter, openAfter := pendingCaseRows(t, h); totalAfter != totalBefore || openAfter != openBefore {
			t.Errorf("rejected saves left pending_cases = %d total/%d open, want %d/%d", totalAfter, openAfter, totalBefore, openBefore)
		}
	})

	t.Run("update version_conflict", func(t *testing.T) {
		h := newT5(t)
		saved := h.saveOne(t, "t66-update", "El motor de base de datos es SQLite.")
		totalBefore, openBefore := pendingCaseRows(t, h)

		_, err := h.agentUpdate(t, UpdateRequest{
			IdempotencyKey:  "t66-conflict",
			MemoryID:        saved.MemoryID,
			ExpectedVersion: 9,
			Content:         ptr("Contenido que no debe guardarse."),
		})
		requireCode(t, err, domain.CodeVersionConflict, "expected_version")

		if totalAfter, openAfter := pendingCaseRows(t, h); totalAfter != totalBefore || openAfter != openBefore {
			t.Errorf("version_conflict left pending_cases = %d total/%d open, want %d/%d", totalAfter, openAfter, totalBefore, openBefore)
		}
	})

	t.Run("update proposal_exists", func(t *testing.T) {
		h := newT5(t)
		folder := h.folder(t, "notes")
		saved := h.confirmedDecision(t, "t66-proposal", "Decidimos usar SQLite como motor.", folder)
		if _, err := h.agentUpdate(t, UpdateRequest{
			IdempotencyKey:  "t66-proposal-first",
			MemoryID:        saved.MemoryID,
			ExpectedVersion: 1,
			MemoryType:      ptr(domain.MemoryTypeSemantic),
		}); err != nil {
			t.Fatalf("first proposal = %v", err)
		}
		totalBefore, openBefore := pendingCaseRows(t, h)

		_, err := h.agentUpdate(t, UpdateRequest{
			IdempotencyKey:  "t66-proposal-second",
			MemoryID:        saved.MemoryID,
			ExpectedVersion: 1,
			MemoryType:      ptr(domain.MemoryTypeEpisodic),
		})
		requireCode(t, err, domain.CodeProposalExists, "proposal")

		if totalAfter, openAfter := pendingCaseRows(t, h); totalAfter != totalBefore || openAfter != openBefore {
			t.Errorf("proposal_exists left pending_cases = %d total/%d open, want %d/%d", totalAfter, openAfter, totalBefore, openBefore)
		}
	})
}

// Pending marks an exact global duplicate before approval is attempted only
// through the read path: pending itself writes nothing.
func TestE3PendingGlobalScopeDuplicateReadIsReadOnly(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved, err := h.agentSave(t, completeSave("pending-dup", "El zafiro de base de datos usa SQLite.", folder))
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	existing := seedSearchMemory(t, h, "", domain.ScopeGlobal, "el zafiro de base de datos usa sqlite.")
	if _, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "pending-dup-propose",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Scope:           ptr(domain.ScopeGlobal),
	}); err != nil {
		t.Fatalf("global proposal = %v", err)
	}
	before := tableCounts(t, h.dbPath)
	totalBefore, openBefore := pendingCaseRows(t, h)

	pending, err := h.agentPending(t, PendingRequest{ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	entry, ok := pendingCaseOfCause(t, pending, domain.CaseCauseGlobalScope)
	if !ok || entry.DuplicateOf != existing {
		t.Errorf("pending entry = %+v (ok %v), want DuplicateOf %q", entry, ok, existing)
	}
	if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, before) {
		t.Errorf("pending wrote to the store: %v -> %v", before, after)
	}
	if totalAfter, openAfter := pendingCaseRows(t, h); totalAfter != totalBefore || openAfter != openBefore {
		t.Errorf("pending changed pending_cases: %d/%d -> %d/%d", totalBefore, openBefore, totalAfter, openAfter)
	}
}
