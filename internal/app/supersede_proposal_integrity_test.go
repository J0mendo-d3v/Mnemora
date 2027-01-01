package app

import (
	"reflect"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// Bait and switch (§5): the proposal case records the candidate's version for
// BOTH kinds. An existing replacement stays editable, and the case keeps the
// version it proposed for so E4T4 can refuse approval with version_conflict.
func TestE4ProposalRecordsReplacementVersionInCase(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "tver-confirmed", "Decidimos usar SQLite como motor.", folder)
	replacement := h.saveSearch(t, "tver-replacement", "Decidimos usar PostgreSQL como motor.", folder)

	res, err := h.agentSupersede(t, SupersedeRequest{
		IdempotencyKey:  "tver-propose",
		MemoryID:        confirmed.MemoryID,
		ExpectedVersion: 1,
		ReplacementID:   replacement.MemoryID,
	})
	if err != nil {
		t.Fatalf("agent Supersede = %v", err)
	}
	pending, err := h.agentPending(t, PendingRequest{ProjectID: confirmed.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	if len(pending.Cases) != 1 || pending.Cases[0].ReplacementMemoryID != replacement.MemoryID ||
		pending.Cases[0].ReplacementVersion != 1 {
		t.Fatalf("Pending = %+v, want the replacement case naming %q v1", pending.Cases, replacement.MemoryID)
	}
	gotConfirmed := h.get(t, confirmed.MemoryID)
	if len(gotConfirmed.OpenCases) != 1 || gotConfirmed.OpenCases[0].ReplacementVersion != 1 {
		t.Fatalf("confirmed OpenCases = %+v, want ReplacementVersion 1", gotConfirmed.OpenCases)
	}

	// The existing replacement stays editable; the case keeps the version it
	// proposed for (1), so approval can detect the change.
	updated, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "tver-update",
		MemoryID:        replacement.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("Decidimos usar MySQL como motor."),
	})
	if err != nil {
		t.Fatalf("agent Update on existing replacement = %v, want allowed", err)
	}
	if updated.Version != 2 {
		t.Errorf("replacement version = %d, want 2", updated.Version)
	}
	pending, err = h.agentPending(t, PendingRequest{ProjectID: confirmed.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	if pending.Cases[0].ReplacementVersion != 1 || pending.Cases[0].ReplacementMemoryID != replacement.MemoryID {
		t.Errorf("pending case = %+v, want the recorded version 1 kept after the candidate changed", pending.Cases[0])
	}
	if got := h.get(t, confirmed.MemoryID); got.OpenCases[0].ReplacementVersion != 1 {
		t.Errorf("get OpenCases = %+v, want the recorded version 1 kept", got.OpenCases)
	}
	_ = res

	// New content: the candidate records its own version too.
	h2 := newT5(t)
	confirmed2, res2 := h2.proposeReplacement(t, h2.folder(t, "notes"), "tver-new", "Decidimos usar PostgreSQL como motor.")
	pending2, err := h2.agentPending(t, PendingRequest{ProjectID: confirmed2.ProjectID})
	if err != nil {
		t.Fatalf("Pending 2 = %v", err)
	}
	if len(pending2.Cases) != 1 || pending2.Cases[0].ReplacementMemoryID != res2.MemoryID ||
		pending2.Cases[0].ReplacementVersion != 1 {
		t.Errorf("new-content pending case = %+v, want candidate %q v1", pending2.Cases, res2.MemoryID)
	}
	gotConfirmed2 := h2.get(t, confirmed2.MemoryID)
	if gotConfirmed2.OpenCases[0].ReplacementVersion != 1 {
		t.Errorf("new-content get OpenCases = %+v, want ReplacementVersion 1", gotConfirmed2.OpenCases)
	}
}

// A new-content candidate in pending_approval is not editable while pending,
// by either entry point: version_conflict on memory_id and nothing written.
func TestE4NewContentCandidateIsNotEditableWhilePending(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed, res := h.proposeReplacement(t, folder, "tedit", "Decidimos usar PostgreSQL como motor.")
	beforeCounts := fullStoreCounts(t, h.dbPath)
	beforeCandidate := h.get(t, res.MemoryID)

	agentReq := UpdateRequest{
		IdempotencyKey:  "tedit-agent",
		MemoryID:        res.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("Decidimos usar MySQL como motor."),
	}
	_, err := h.agentUpdate(t, agentReq)
	requireCode(t, err, domain.CodeVersionConflict, "memory_id")
	assertNoIdempotencyKey(t, h.dbPath, "tedit-agent")

	_, err = h.trustedUpdate(t, UpdateRequest{
		IdempotencyKey:  "tedit-trusted",
		MemoryID:        res.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("Decidimos usar MySQL como motor."),
	})
	requireCode(t, err, domain.CodeVersionConflict, "memory_id")
	assertNoIdempotencyKey(t, h.dbPath, "tedit-trusted")

	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, beforeCounts) {
		t.Errorf("refused candidate update wrote to the store: %v -> %v", beforeCounts, after)
	}
	if got := h.get(t, res.MemoryID); !reflect.DeepEqual(got, beforeCandidate) {
		t.Errorf("candidate changed by the refused updates: %+v -> %+v", beforeCandidate, got)
	}
	if got := h.get(t, confirmed.MemoryID); got.Version != 1 || got.Status != domain.StatusActive {
		t.Errorf("confirmed = v%d %q, want untouched", got.Version, got.Status)
	}
}

// Marker spoofing: isReplacementProposalCase must require proposed_fields to be
// exactly ["replacement"] plus a strict parse of id and version. An ordinary
// agent update proposal on a confirmed decision whose proposed change text
// happens to be the replacement marker stays an ordinary change: no
// ReplacementMemoryID, and it resolves as before.
func TestE4UpdateProposalCannotSpoofReplacementMarker(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "tspoof-confirmed", "Decidimos usar SQLite como motor.", folder)
	other := h.saveSearch(t, "tspoof-other", "Decidimos usar PostgreSQL como motor.", folder)
	literal := "replacement_memory_id=" + string(other.MemoryID)

	// The agent changes the protected content of the confirmed decision by
	// update, proposing a new content equal to the marker text.
	// updateProposalChanges only lists protected fields; content is not one, so
	// use memory_type change plus content: the case records proposed_change
	// "memory_type=semantic\nnot_applied=content" and never a bare marker. To
	// make the text literally the marker, drive the case through a memory_type
	// change whose proposed change is the literal text via a topic_key change.
	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "tspoof-update",
		MemoryID:        confirmed.MemoryID,
		ExpectedVersion: 1,
		TopicKey:        ptr(literal),
	})
	if err != nil {
		t.Fatalf("agent Update = %v", err)
	}
	if res.PendingCaseID.IsEmpty() {
		t.Fatal("update opened no confirmed_decision_change case")
	}
	pending, err := h.agentPending(t, PendingRequest{ProjectID: confirmed.ProjectID})
	if err != nil {
		t.Fatalf("Pending = %v", err)
	}
	if len(pending.Cases) != 1 {
		t.Fatalf("Pending = %+v, want the one update proposal case", pending.Cases)
	}
	c := pending.Cases[0]
	if c.ReplacementMemoryID != "" || c.ReplacementVersion != 0 {
		t.Errorf("update proposal case = ReplacementMemoryID %q v%d, want none: not a replacement case",
			c.ReplacementMemoryID, c.ReplacementVersion)
	}
	got := h.get(t, confirmed.MemoryID)
	if len(got.OpenCases) != 1 || got.OpenCases[0].ReplacementMemoryID != "" || got.OpenCases[0].ReplacementVersion != 0 {
		t.Errorf("get OpenCases = %+v, want no replacement fields on an ordinary change", got.OpenCases)
	}

	// It resolves as before: approving the update proposal closes the case and
	// changes nothing else.
	closed, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "tspoof-resolve",
		CaseID:           res.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "la persona aprueba el cambio",
		ExpectedVersion:  1,
	})
	if err != nil {
		t.Fatalf("Resolve approved on ordinary change = %v, want the previous behavior", err)
	}
	if closed.Status != domain.CaseStatusClosed || closed.Resolution != domain.CaseResolutionApproved {
		t.Errorf("closed case = %+v, want closed/approved", closed)
	}
	// No update field can be named "replacement": the update proposal fields
	// are the protected ones only.
	fieldNames := map[string]bool{}
	for _, f := range proposalFieldOrder {
		fieldNames[f] = true
	}
	if fieldNames["replacement"] {
		t.Error("proposalFieldOrder contains replacement, an update field may not be named replacement")
	}
	for _, f := range c.ProposedFields {
		if f == "replacement" {
			t.Errorf("update proposal fields = %v, must never contain replacement", c.ProposedFields)
		}
	}
}
