package app

import (
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// R3-001 is false: a save with scope='global' has no project by design (§3,
// §15); project_id is only required for a project memory. The trusted global
// save with neither project_id nor path is stored global with no project and
// no origin project, which is not an orphan row. The agent path asking global
// without a project resolves its effective scope to project and is refused
// invalid_input on project_id, writing nothing.
func TestE3T5bGlobalSaveWithoutProjectIsNotOrphan(t *testing.T) {
	t.Run("trusted global without project", func(t *testing.T) {
		h := newT5(t)
		req := completeSave("t5b-global-noproj", "El zafiro de base de datos usa SQLite.", "")
		req.Path = ""
		req.Scope = domain.ScopeGlobal
		res, err := h.trustedSave(t, req)
		if err != nil {
			t.Fatalf("trusted Save(global, no project) = %v", err)
		}
		if !res.ProjectID.IsEmpty() || res.ProjectCreated {
			t.Errorf("result project = %q created %v, want empty and not created", res.ProjectID, res.ProjectCreated)
		}
		got := h.get(t, res.MemoryID)
		if got.Scope != domain.ScopeGlobal || !got.ProjectID.IsEmpty() || !got.OriginProjectID.IsEmpty() {
			t.Errorf("get = scope %q project %q origin %q, want global with no project and no origin",
				got.Scope, got.ProjectID, got.OriginProjectID)
		}
		if got.Locations != nil && len(got.Locations) != 0 {
			t.Errorf("Locations = %+v, want none for a global memory", got.Locations)
		}
		if countRows(t, openRawDB(t, h.dbPath), "memories") != 1 {
			t.Error("memories != 1, want the global memory stored")
		}
	})

	t.Run("agent global without project is refused", func(t *testing.T) {
		h := newT5(t)
		req := completeSave("t5b-agent-global-noproj", "El zafiro de base de datos usa SQLite.", "")
		req.Path = ""
		req.Scope = domain.ScopeGlobal
		_, err := h.agentSave(t, req)
		requireCode(t, err, domain.CodeInvalidInput, "project_id")
		assertStoreEmpty(t, h.dbPath)
		assertNoIdempotencyKey(t, h.dbPath, "t5b-agent-global-noproj")
	})
}

// R3-002 (§5, §3, T08, T141): a direct trusted-client save of a cited decision
// with scope='global' writes confirm_global for the scope alone: the cited
// decision stays pending with its case open and authority user_cited.
func TestE3T5bTrustedCitedGlobalSaveWritesConfirmGlobal(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("t5b-cited-global", "Decidimos usar SQLite como motor.", folder)
	req.MemoryType = domain.MemoryTypeDecision
	req.ProvenanceLevel = domain.ProvenanceCited
	req.Scope = domain.ScopeGlobal
	res, err := h.trustedSave(t, req)
	if err != nil {
		t.Fatalf("trusted Save(cited global decision) = %v", err)
	}
	rows := confirmationsOf(t, h.dbPath, res.MemoryID)
	if len(rows) != 1 || rows[0].Action != port.ActionConfirmGlobal || rows[0].MemoryVersion != 1 ||
		rows[0].PersonID != "person-1" || rows[0].DeviceID != "device-1" {
		t.Fatalf("confirmations = %+v, want one confirm_global on version 1 with person-1 and device-1", rows)
	}
	got := h.get(t, res.MemoryID)
	if got.Scope != domain.ScopeGlobal || !got.ProjectID.IsEmpty() ||
		got.DecisionConfirmation != domain.DecisionPending || got.Authority != domain.AuthorityUserCited {
		t.Errorf("get = scope %q project %q decision %q authority %q, want global/no project/pending/user_cited",
			got.Scope, got.ProjectID, got.DecisionConfirmation, got.Authority)
	}
	if len(got.OpenCases) != 1 || got.OpenCases[0].CauseCode != domain.CaseCauseUnconfirmedDecision {
		t.Errorf("get OpenCases = %+v, want the open unconfirmed_decision case", got.OpenCases)
	}
	if total, open := caseCounts(t, h.dbPath); total != 1 || open != 1 {
		t.Errorf("pending_cases = %d total / %d open, want 1 open", total, open)
	}
	if storedVersionProvenance(t, h.dbPath, res.MemoryID, 1) != domain.ProvenanceCited {
		t.Errorf("stored origin = %q, want cited: the origin level never changes",
			storedVersionProvenance(t, h.dbPath, res.MemoryID, 1))
	}
	if pending, err := h.trustedPending(t, PendingRequest{ProjectID: res.ProjectID}); err != nil {
		t.Fatalf("Pending = %v", err)
	} else if len(pending.Cases) != 1 || pending.Cases[0].CauseCode != domain.CaseCauseUnconfirmedDecision {
		t.Errorf("Pending = %+v, want the open unconfirmed_decision case", pending.Cases)
	}
}

// R3-002 (§5, §3, T08, T141) on update: a trusted update carrying scope='global'
// and cited provenance writes confirm_global for the scope alone; the cited
// decision stays pending on the new version with its case open.
func TestE3T5bTrustedCitedGlobalUpdateWritesConfirmGlobal(t *testing.T) {
	h := newT5(t)
	saved := h.saveDecision(t, "t5b-cited-global-update", "Decidimos usar SQLite como motor.", h.folder(t, "notes"))
	if saved.PendingCaseID.IsEmpty() {
		t.Fatal("fixture PendingCaseID is empty, want the unconfirmed_decision case")
	}
	res, err := h.trustedUpdate(t, UpdateRequest{
		IdempotencyKey:  "t5b-cited-global-update-write",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("Decidimos usar SQLite en modo WAL."),
		ProvenanceLevel: domain.ProvenanceCited,
		Scope:           ptr(domain.ScopeGlobal),
	})
	if err != nil {
		t.Fatalf("trusted Update(cited global) = %v", err)
	}
	if res.Version != 2 || res.UnchangedVersion {
		t.Fatalf("Update = version %d unchanged %v, want new version 2", res.Version, res.UnchangedVersion)
	}
	rows := confirmationsOf(t, h.dbPath, saved.MemoryID)
	if len(rows) != 1 || rows[0].Action != port.ActionConfirmGlobal || rows[0].MemoryVersion != 2 ||
		rows[0].PersonID != "person-1" || rows[0].DeviceID != "device-1" {
		t.Fatalf("confirmations = %+v, want one confirm_global on version 2 with person-1 and device-1", rows)
	}
	got := h.get(t, saved.MemoryID)
	if got.Scope != domain.ScopeGlobal || !got.ProjectID.IsEmpty() ||
		got.DecisionConfirmation != domain.DecisionPending || got.Authority != domain.AuthorityUserCited {
		t.Errorf("get = scope %q project %q decision %q authority %q, want global/no project/pending/user_cited",
			got.Scope, got.ProjectID, got.DecisionConfirmation, got.Authority)
	}
	if storedVersionProvenance(t, h.dbPath, saved.MemoryID, 2) != domain.ProvenanceCited {
		t.Errorf("stored origin = %q, want cited", storedVersionProvenance(t, h.dbPath, saved.MemoryID, 2))
	}
	if len(got.OpenCases) != 1 || got.OpenCases[0].CaseID != saved.PendingCaseID ||
		got.OpenCases[0].ProposedForVersion != 2 {
		t.Errorf("get OpenCases = %+v, want the open unconfirmed_decision case on version 2", got.OpenCases)
	}
	// The open case belongs to the origin project: a later update finds it.
	next, err := h.trustedUpdate(t, UpdateRequest{
		IdempotencyKey: "t5b-cited-global-update-follow", MemoryID: saved.MemoryID,
		ExpectedVersion: 2, Content: ptr("Decidimos usar SQLite en modo WAL y registros."),
		ProvenanceLevel: domain.ProvenanceCited,
	})
	if err != nil || next.Version != 3 || next.PendingCaseID != saved.PendingCaseID {
		t.Fatalf("Update = %+v (err %v), want version 3 with case %q", next, err, saved.PendingCaseID)
	}
}

// R3-003 (§5, §3): a trusted update that only moves a pending decision to
// global confirms the exact version with confirm_global; the confirmed state
// is coherent: decision_confirmation confirmed, authority user_confirmed and
// the open unconfirmed_decision case absorbed by the core (cause_gone).
func TestE3T5bTrustedGlobalMoveConfirmsPendingDecision(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveDecision(t, "t5b-global-pending", "Decidimos usar SQLite como motor.", folder)
	if saved.PendingCaseID.IsEmpty() {
		t.Fatal("fixture PendingCaseID is empty, want the unconfirmed_decision case")
	}
	res, err := h.trustedUpdate(t, UpdateRequest{
		IdempotencyKey:  "t5b-global-pending-move",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Scope:           ptr(domain.ScopeGlobal),
	})
	if err != nil {
		t.Fatalf("trusted Update(global) = %v", err)
	}
	if res.DecisionConfirmation != domain.DecisionConfirmed || res.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("result = decision %q authority %q, want confirmed/user_confirmed",
			res.DecisionConfirmation, res.Authority)
	}
	if !res.PendingCaseID.IsEmpty() {
		t.Errorf("result PendingCaseID = %q, want none", res.PendingCaseID)
	}
	got := h.get(t, saved.MemoryID)
	if got.Scope != domain.ScopeGlobal || !got.ProjectID.IsEmpty() {
		t.Errorf("get = scope %q project %q, want global with no project", got.Scope, got.ProjectID)
	}
	if got.DecisionConfirmation != domain.DecisionConfirmed || got.NotConfirmed {
		t.Errorf("get = decision %q not_confirmed %v, want confirmed", got.DecisionConfirmation, got.NotConfirmed)
	}
	if got.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("get Authority = %q, want user_confirmed", got.Authority)
	}
	if len(got.OpenCases) != 0 {
		t.Errorf("get OpenCases = %+v, want none: the confirmed version absorbs its case", got.OpenCases)
	}
	rows := confirmationsOf(t, h.dbPath, saved.MemoryID)
	if len(rows) != 1 || rows[0].Action != port.ActionConfirmGlobal || rows[0].MemoryVersion != 1 {
		t.Fatalf("confirmations = %+v, want one confirm_global on version 1", rows)
	}
	hist := h.history(t, saved.MemoryID)
	closed, ok := closedHistoryCase(t, hist, domain.CaseCauseUnconfirmedDecision)
	if !ok {
		t.Fatalf("history cases = %+v, want the absorbed unconfirmed_decision case", hist.Cases)
	}
	assertAbsorbedCase(t, closed, saved.PendingCaseID)
	pending, err := h.trustedPending(t, PendingRequest{ProjectID: saved.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	if len(pending.Cases) != 0 {
		t.Errorf("Pending = %+v, want no open case after the absorption", pending.Cases)
	}
}

// R3-006 (§3, §5, T80): the no-op and evidence-only comparison uses the
// stored provenance of the version, so a trusted update that adds only
// evidence or nothing to a selected, confirmed memory creates no version,
// writes no extra confirmation and keeps its state intact.
func TestE3T5bTrustedEvidenceOnlyAndNoOpKeepSelectedState(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("t5b-noop", "Decidimos usar SQLite como motor.", folder)
	req.MemoryType = domain.MemoryTypeDecision
	saved, err := h.trustedSave(t, req)
	if err != nil {
		t.Fatalf("trusted Save = %v", err)
	}
	beforeRows := confirmationsOf(t, h.dbPath, saved.MemoryID)
	if len(beforeRows) != 1 {
		t.Fatalf("fixture confirmations = %+v, want one", beforeRows)
	}

	evidenceOnly, err := h.trustedUpdate(t, UpdateRequest{
		IdempotencyKey:  "t5b-noop-evidence",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Evidence:        []EvidenceInput{reportEvidence("informe adicional de la persona")},
	})
	if err != nil {
		t.Fatalf("trusted Update(evidence only) = %v", err)
	}
	if !evidenceOnly.UnchangedVersion || evidenceOnly.Version != 1 {
		t.Errorf("evidence-only Update = version %d unchanged %v, want unchanged version 1",
			evidenceOnly.Version, evidenceOnly.UnchangedVersion)
	}
	if evidenceOnly.ProvenanceLevel != domain.ProvenanceSelected || evidenceOnly.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("evidence-only Update = provenance %q authority %q, want selected/user_confirmed",
			evidenceOnly.ProvenanceLevel, evidenceOnly.Authority)
	}
	if evidenceOnly.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("evidence-only Update DecisionConfirmation = %q, want confirmed", evidenceOnly.DecisionConfirmation)
	}
	if !evidenceOnly.PendingCaseID.IsEmpty() {
		t.Errorf("evidence-only Update PendingCaseID = %q, want none", evidenceOnly.PendingCaseID)
	}

	noop, err := h.trustedUpdate(t, UpdateRequest{
		IdempotencyKey:  "t5b-noop-empty",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
	})
	if err != nil {
		t.Fatalf("trusted Update(no fields) = %v", err)
	}
	if !noop.UnchangedVersion || noop.Version != 1 {
		t.Errorf("no-op Update = version %d unchanged %v, want unchanged version 1", noop.Version, noop.UnchangedVersion)
	}
	if noop.ProvenanceLevel != domain.ProvenanceSelected || noop.Authority != domain.AuthorityUserConfirmed ||
		noop.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("no-op Update = %q/%q/%q, want selected/user_confirmed/confirmed",
			noop.ProvenanceLevel, noop.Authority, noop.DecisionConfirmation)
	}

	afterRows := confirmationsOf(t, h.dbPath, saved.MemoryID)
	if len(afterRows) != len(beforeRows) {
		t.Errorf("user_confirmations went from %d to %d rows, want unchanged", len(beforeRows), len(afterRows))
	}
	got := h.get(t, saved.MemoryID)
	if got.Version != 1 || got.ProvenanceLevel != domain.ProvenanceSelected ||
		got.Authority != domain.AuthorityUserConfirmed || got.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("get = version %d provenance %q authority %q decision %q, want 1/selected/user_confirmed/confirmed",
			got.Version, got.ProvenanceLevel, got.Authority, got.DecisionConfirmation)
	}
	if len(got.OpenCases) != 0 {
		t.Errorf("get OpenCases = %+v, want none", got.OpenCases)
	}
	if len(got.Evidence) != 1 || got.Evidence[0].Kind != domain.EvidenceReport ||
		got.Evidence[0].Origin != domain.EvidenceOriginTrustedClient {
		t.Errorf("get Evidence = %+v, want the trusted report added at version 1", got.Evidence)
	}
}

func closedHistoryCase(t *testing.T, hist HistoryResult, cause domain.CaseCause) (CaseEntry, bool) {
	t.Helper()
	for _, c := range hist.Cases {
		if c.CauseCode == cause && c.Status == domain.CaseStatusClosed {
			return c, true
		}
	}
	return CaseEntry{}, false
}

func assertAbsorbedCase(t *testing.T, closed CaseEntry, wantCaseID domain.ID) {
	t.Helper()
	if closed.CaseID != wantCaseID {
		t.Errorf("closed case = %q, want %q", closed.CaseID, wantCaseID)
	}
	if closed.Resolution != domain.CaseResolutionCauseGone {
		t.Errorf("closed case resolution = %q, want cause_gone", closed.Resolution)
	}
	if closed.ResolutionReason != "confirmed_by_user" {
		t.Errorf("closed case resolution_reason = %q, want confirmed_by_user", closed.ResolutionReason)
	}
	if closed.ResolvedBy.Kind != domain.ActorMnemora || closed.ResolvedBy.DeviceID == "" {
		t.Errorf("closed case ResolvedBy = %+v, want the core actor mnemora with its device", closed.ResolvedBy)
	}
	if closed.ResolvedAt == nil || closed.ResolvedAt.IsZero() {
		t.Error("closed case ResolvedAt is missing")
	}
}
