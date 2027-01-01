package app

import (
	"reflect"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// pendingReplacementDecision creates an existing unconfirmed active decision
// in folder, the way an agent saves one: it carries an open
// unconfirmed_decision case and no confirmed status. It is the replacement_id
// of the proposal tests.
func (h *t5) pendingReplacementDecision(t *testing.T, key, content, folder string) SaveResult {
	t.Helper()
	saved := h.saveDecision(t, key, content, folder)
	if saved.PendingCaseID.IsEmpty() {
		t.Fatalf("fixture %s has no unconfirmed_decision case", key)
	}
	got := h.get(t, saved.MemoryID)
	if got.DecisionConfirmation != domain.DecisionPending {
		t.Fatalf("fixture %s confirmation = %q, want pending", key, got.DecisionConfirmation)
	}
	return saved
}

// T94 (§5, user decision 2027-01-01): an agent supersedes a confirmed decision
// with an existing replacement_id whose unconfirmed_decision case is open. The
// proposal writes ONLY the approval case on the confirmed memory, recording the
// replacement id and its version; the replacement row is untouched and its open
// unconfirmed_decision case stays open (absorption belongs to approval, E4T4).
func TestT94ProposalWithExistingReplacementWritesOnlyTheCase(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "t94-confirmed", "Decidimos usar SQLite como motor.", folder)
	replacement := h.pendingReplacementDecision(t, "t94-replacement", "Decidimos usar PostgreSQL como motor.", folder)
	beforeConfirmed := h.get(t, confirmed.MemoryID)
	beforeReplacement := h.get(t, replacement.MemoryID)
	beforeCounts := fullStoreCounts(t, h.dbPath)

	req := SupersedeRequest{
		IdempotencyKey:  "t94-propose",
		MemoryID:        confirmed.MemoryID,
		ExpectedVersion: 1,
		ReplacementID:   replacement.MemoryID,
	}
	res, err := h.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("agent Supersede with replacement_id = %v", err)
	}
	if res.ProposalState != domain.ProposalPendingApproval || res.PendingCaseID.IsEmpty() {
		t.Fatalf("result = %+v, want pending_approval with the replacement case", res)
	}
	if res.MemoryID != replacement.MemoryID {
		t.Errorf("result MemoryID = %q, want the existing replacement %q", res.MemoryID, replacement.MemoryID)
	}

	// Only the approval case (and the idempotency key) was written: nothing
	// else in the store changed.
	afterCounts := fullStoreCounts(t, h.dbPath)
	for table, n := range beforeCounts {
		want := n
		if table == "pending_cases" || table == "idempotency_keys" {
			want = n + 1
		}
		if afterCounts[table] != want {
			t.Errorf("table %s rows = %d, want %d", table, afterCounts[table], want)
		}
	}

	// The replacement row is untouched: same version, validity, proposal fields
	// and still visible in the default search.
	if got := h.get(t, replacement.MemoryID); !reflect.DeepEqual(got, beforeReplacement) {
		t.Errorf("replacement memory changed by the proposal:\nbefore %+v\nafter  %+v", beforeReplacement, got)
	}
	found, err := h.search(t, SearchRequest{Query: "postgresql", ProjectID: confirmed.ProjectID})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	if ids := searchEntryIDs(found); !containsSearchID(ids, replacement.MemoryID) {
		t.Errorf("default search ids = %v, want the replacement still visible", ids)
	}

	// The one new case is on the confirmed memory and records the replacement
	// id and its current version as data.
	pending, err := h.agentPending(t, PendingRequest{ProjectID: confirmed.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	var replacementCase *PendingCase
	for i := range pending.Cases {
		if pending.Cases[i].CaseID == res.PendingCaseID {
			replacementCase = &pending.Cases[i]
		}
	}
	if replacementCase == nil {
		t.Fatalf("Pending cases = %+v, want the replacement case %q", pending.Cases, res.PendingCaseID)
	}
	if replacementCase.CauseCode != domain.CaseCauseConfirmedDecisionChange ||
		replacementCase.MemoryID != confirmed.MemoryID ||
		replacementCase.ProposedForMemoryID != confirmed.MemoryID ||
		replacementCase.ProposedForVersion != 1 {
		t.Errorf("replacement case = %+v, want confirmed_decision_change on %q v1", *replacementCase, confirmed.MemoryID)
	}
	if replacementCase.ReplacementMemoryID != replacement.MemoryID || replacementCase.ReplacementVersion != 1 ||
		replacementCase.ProposedChange != encodeReplacementProposal(replacement.MemoryID, 1) ||
		!reflect.DeepEqual(replacementCase.ProposedFields, []string{"replacement"}) {
		t.Errorf("replacement case replacement = %q v%d change %q fields %v, want the replacement id and version as data",
			replacementCase.ReplacementMemoryID, replacementCase.ReplacementVersion,
			replacementCase.ProposedChange, replacementCase.ProposedFields)
	}

	// get of the confirmed memory shows the case with the replacement's id.
	gotConfirmed := h.get(t, confirmed.MemoryID)
	if !gotConfirmed.PendingProposal || len(gotConfirmed.OpenCases) != 1 ||
		gotConfirmed.OpenCases[0].CaseID != res.PendingCaseID ||
		gotConfirmed.OpenCases[0].ReplacementMemoryID != replacement.MemoryID {
		t.Errorf("confirmed get = pending_proposal %v cases %+v, want the replacement case naming %q",
			gotConfirmed.PendingProposal, gotConfirmed.OpenCases, replacement.MemoryID)
	}
	if after := stateOf(gotConfirmed); !reflect.DeepEqual(after, stateOf(beforeConfirmed)) || gotConfirmed.ValidUntil != nil {
		t.Errorf("confirmed memory changed by the proposal: %+v -> %+v", stateOf(beforeConfirmed), after)
	}

	// The replacement's own open unconfirmed_decision case stays open: nothing
	// was closed by the proposal.
	db := openRawDB(t, h.dbPath)
	var status string
	if err := db.QueryRow(`SELECT status FROM pending_cases WHERE id = ?`,
		string(replacement.PendingCaseID)).Scan(&status); err != nil {
		t.Fatalf("read unconfirmed_decision case: %v", err)
	}
	if status != "open" {
		t.Errorf("replacement unconfirmed_decision case status = %q, want open: absorption is at approval (E4T4)", status)
	}
}

// T146 (§13, C13): a replacement proposal leaves the replacement's
// unconfirmed_decision case open and records nothing closed; the absorption
// with cause_gone happens at approval (E4T4). At proposal time the replacement
// case carries the replacement id and version and history keeps both cases.
func TestT146ProposalKeepsReplacementCasesOpenUntilApproval(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "t146-confirmed", "Decidimos usar SQLite como motor.", folder)
	replacement := h.pendingReplacementDecision(t, "t146-replacement", "Decidimos usar PostgreSQL como motor.", folder)

	res, err := h.agentSupersede(t, SupersedeRequest{
		IdempotencyKey:  "t146-propose",
		MemoryID:        confirmed.MemoryID,
		ExpectedVersion: 1,
		ReplacementID:   replacement.MemoryID,
	})
	if err != nil {
		t.Fatalf("agent Supersede = %v", err)
	}

	// Three cases, two open: the confirmation case closed, the replacement's
	// unconfirmed_decision case still open, the replacement proposal open.
	total, open := pendingCaseRows(t, h)
	if total != 3 || open != 2 {
		t.Errorf("pending_cases = %d total/%d open, want 3/2 (confirmation closed, unconfirmed_decision open, replacement case open)", total, open)
	}
	hist := h.history(t, replacement.MemoryID)
	var unconfirmed *CaseEntry
	for i := range hist.Cases {
		if hist.Cases[i].CaseID == replacement.PendingCaseID {
			unconfirmed = &hist.Cases[i]
		}
	}
	if unconfirmed == nil {
		t.Fatalf("replacement history cases = %+v, want the unconfirmed_decision case kept", hist.Cases)
	}
	if unconfirmed.Status != domain.CaseStatusOpen || unconfirmed.Resolution != "" ||
		unconfirmed.ResolutionReason != "" || unconfirmed.ResolvedAt != nil {
		t.Errorf("unconfirmed_decision case = %+v, want still open with no closure", *unconfirmed)
	}
	if unconfirmed.ProposedForMemoryID != replacement.MemoryID || unconfirmed.ProposedForVersion != 1 {
		t.Errorf("unconfirmed_decision case proposal fields = %q v%d, want them kept",
			unconfirmed.ProposedForMemoryID, unconfirmed.ProposedForVersion)
	}
	// The replacement case is in the confirmed memory's history and names the
	// replacement id and its current version.
	histConfirmed := h.history(t, confirmed.MemoryID)
	foundReplacement := false
	for _, c := range histConfirmed.Cases {
		if c.CaseID == res.PendingCaseID && c.Status == domain.CaseStatusOpen &&
			c.CauseCode == domain.CaseCauseConfirmedDecisionChange &&
			c.ReplacementMemoryID == replacement.MemoryID && c.ProposedForVersion == 1 {
			foundReplacement = true
		}
	}
	if !foundReplacement {
		t.Errorf("confirmed history cases = %+v, want the open replacement case naming %q v1",
			histConfirmed.Cases, replacement.MemoryID)
	}
}

// T111 (§5, user decision 2027-01-01): a replacement_id that has an open
// contradiction case besides its unconfirmed_decision case. At proposal time
// NOTHING of the replacement is closed: both its cases stay open and keep
// following it, and the proposal case on the confirmed memory names the
// replacement id so the user sees them before approving. Only at approval
// (E4T4) is the unconfirmed_decision case absorbed with cause_gone, leaving
// the contradiction open.
func TestT111ProposalWithContradictionReplacementClosesNothing(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "t111-confirmed", "Decidimos usar SQLite como motor.", folder)
	replacement := h.pendingReplacementDecision(t, "t111-replacement", "Decidimos usar PostgreSQL como motor.", folder)
	other := h.saveSearch(t, "t111-other", "El motor de base de datos no es PostgreSQL.", folder)

	link, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t111-link",
		FromMemoryID:   replacement.MemoryID,
		ToMemoryID:     other.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "una dice que si y la otra que no",
	})
	if err != nil {
		t.Fatalf("Link contradicts = %v", err)
	}
	if link.CaseID.IsEmpty() {
		t.Fatal("contradiction link opened no case")
	}

	res, err := h.agentSupersede(t, SupersedeRequest{
		IdempotencyKey:  "t111-propose",
		MemoryID:        confirmed.MemoryID,
		ExpectedVersion: 1,
		ReplacementID:   replacement.MemoryID,
	})
	if err != nil {
		t.Fatalf("agent Supersede = %v", err)
	}

	// Both of the replacement's open cases stay open and follow it.
	hist := h.history(t, replacement.MemoryID)
	statusByCase := map[domain.ID]CaseEntry{}
	for _, c := range hist.Cases {
		statusByCase[c.CaseID] = c
	}
	if got := statusByCase[replacement.PendingCaseID]; got.Status != domain.CaseStatusOpen ||
		got.Resolution != "" {
		t.Errorf("unconfirmed_decision case = %+v, want still open: nothing closes at proposal time", got)
	}
	if got := statusByCase[link.CaseID]; got.Status != domain.CaseStatusOpen ||
		got.CauseCode != domain.CaseCauseContradiction {
		t.Errorf("contradiction case = %+v, want still open", got)
	}

	pending, err := h.agentPending(t, PendingRequest{ProjectID: confirmed.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	openIDs := map[domain.ID]PendingCase{}
	for _, c := range pending.Cases {
		openIDs[c.CaseID] = c
	}
	replacementCase, ok := openIDs[res.PendingCaseID]
	if !ok || replacementCase.CauseCode != domain.CaseCauseConfirmedDecisionChange {
		t.Errorf("pending cases = %+v, want the replacement proposal case open", pending.Cases)
	}
	if replacementCase.ReplacementMemoryID != replacement.MemoryID {
		t.Errorf("replacement case ReplacementMemoryID = %q, want %q", replacementCase.ReplacementMemoryID, replacement.MemoryID)
	}
	if openIDs[link.CaseID].CauseCode != domain.CaseCauseContradiction {
		t.Errorf("pending cases = %+v, want the contradiction case still open", pending.Cases)
	}
	if _, ok := openIDs[replacement.PendingCaseID]; !ok {
		t.Errorf("pending cases = %+v, want the replacement's unconfirmed_decision case still open", pending.Cases)
	}

	// The candidate get shows the contradiction still following it.
	candidate := h.get(t, replacement.MemoryID)
	if len(candidate.Contradictions) != 1 || candidate.Contradictions[0].CaseID != link.CaseID {
		t.Errorf("candidate Contradictions = %+v, want the open contradiction kept", candidate.Contradictions)
	}
	if candidate.ProposalState != domain.ProposalNone || !candidate.ProposalForMemoryID.IsEmpty() {
		t.Errorf("candidate proposal fields = %q/%q, want untouched", candidate.ProposalState, candidate.ProposalForMemoryID)
	}

	db := openRawDB(t, h.dbPath)
	var openReplacementCases int
	if err := db.QueryRow(`SELECT count(*) FROM pending_cases WHERE memory_id = ? AND status = 'open'`,
		string(replacement.MemoryID)).Scan(&openReplacementCases); err != nil {
		t.Fatalf("count open replacement cases: %v", err)
	}
	if openReplacementCases != 2 {
		t.Errorf("open cases on the replacement = %d, want 2 (unconfirmed_decision and contradiction)", openReplacementCases)
	}
}
