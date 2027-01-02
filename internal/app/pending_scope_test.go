package app

import (
	"fmt"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// pendingCaseSnapshot reads every pending_cases row's stored state so a test
// can prove that pending, and a rejected pending, writes nothing.
func pendingCaseSnapshot(t *testing.T, dbPath string) []string {
	t.Helper()
	db := openRawDB(t, dbPath)
	rows, err := db.Query(`SELECT id, version, status, COALESCE(resolution, ''), COALESCE(resolution_reason, ''), COALESCE(resolved_at, '') FROM pending_cases ORDER BY id`)
	if err != nil {
		t.Fatalf("query pending_cases: %v", err)
	}
	defer rows.Close()
	var out []string
	for rows.Next() {
		var id, status, resolution, reason, resolvedAt string
		var version int
		if err := rows.Scan(&id, &version, &status, &resolution, &reason, &resolvedAt); err != nil {
			t.Fatalf("scan pending_cases: %v", err)
		}
		out = append(out, fmt.Sprintf("%s|%d|%s|%s|%s|%s", id, version, status, resolution, reason, resolvedAt))
	}
	if err := rows.Err(); err != nil {
		t.Fatalf("iterate pending_cases: %v", err)
	}
	return out
}

func sameRows(a, b []string) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

// T186 (§15, §16, S5, S6, D-E6-1): with no project_id, a person sees the open
// cases of every project; an agent receives invalid_input on project_id and
// sees nothing; pending never writes, and a rejected request leaves stored
// data unchanged.
func TestT186PendingWithoutProjectByActor(t *testing.T) {
	h := newT5(t)
	folderOne := h.folder(t, "one")
	folderTwo := h.folder(t, "two")
	first := h.saveDecision(t, "t186-1", "Decidimos usar SQLite como motor.", folderOne)
	second := h.saveDecision(t, "t186-2", "Decidimos usar Go para el nucleo.", folderTwo)
	if first.ProjectID == second.ProjectID {
		t.Fatalf("both decisions landed in the same project %q", first.ProjectID)
	}
	beforeCounts := tableCounts(t, h.dbPath)
	beforeRows := pendingCaseSnapshot(t, h.dbPath)

	// An agent without project_id is refused with invalid_input on project_id
	// and sees no case; nothing is written.
	res, err := h.agentPending(t, PendingRequest{})
	requireCode(t, err, domain.CodeInvalidInput, "project_id")
	if len(res.Cases) != 0 {
		t.Errorf("Pending as agent = %+v, want no cases", res.Cases)
	}
	if after := tableCounts(t, h.dbPath); !equalCounts(after, beforeCounts) {
		t.Errorf("rejected pending wrote to the store: %v -> %v", beforeCounts, after)
	}
	if after := pendingCaseSnapshot(t, h.dbPath); !sameRows(after, beforeRows) {
		t.Errorf("rejected pending changed pending_cases:\n before %v\n after  %v", beforeRows, after)
	}

	// A kind filter never opens the door: the agent still needs project_id.
	_, err = h.agentPending(t, PendingRequest{Kind: domain.CaseKindApproval})
	requireCode(t, err, domain.CodeInvalidInput, "project_id")

	// A person without project_id sees the open cases of every project, in
	// creation order, from both projects.
	all, err := h.trustedPending(t, PendingRequest{})
	if err != nil {
		t.Fatalf("Pending as person = %v", err)
	}
	if len(all.Cases) != 2 {
		t.Fatalf("Pending as person = %+v, want the two open cases", all.Cases)
	}
	if all.Cases[0].CaseID != first.PendingCaseID || all.Cases[1].CaseID != second.PendingCaseID {
		t.Errorf("Pending order = %q, %q; want creation order", all.Cases[0].CaseID, all.Cases[1].CaseID)
	}
	if all.Cases[0].MemoryID != first.MemoryID || all.Cases[1].MemoryID != second.MemoryID {
		t.Errorf("Pending memories = %q, %q; want %q, %q",
			all.Cases[0].MemoryID, all.Cases[1].MemoryID, first.MemoryID, second.MemoryID)
	}

	// The kind filter also works with no project_id for a person.
	approvals, err := h.trustedPending(t, PendingRequest{Kind: domain.CaseKindApproval})
	if err != nil {
		t.Fatalf("Pending(approval) as person = %v", err)
	}
	if len(approvals.Cases) != 2 {
		t.Errorf("Pending(approval) as person = %+v, want both approval cases", approvals.Cases)
	}
	mechanical, err := h.trustedPending(t, PendingRequest{Kind: domain.CaseKindMechanical})
	if err != nil {
		t.Fatalf("Pending(mechanical) as person = %v", err)
	}
	if len(mechanical.Cases) != 0 {
		t.Errorf("Pending(mechanical) as person = %+v, want none", mechanical.Cases)
	}

	// Reading never writes, whichever actor reads.
	if after := tableCounts(t, h.dbPath); !equalCounts(after, beforeCounts) {
		t.Errorf("pending wrote to the store: %v -> %v", beforeCounts, after)
	}
	if after := pendingCaseSnapshot(t, h.dbPath); !sameRows(after, beforeRows) {
		t.Errorf("pending changed pending_cases:\n before %v\n after  %v", beforeRows, after)
	}

	// The project filter still narrows the list for both actors (preserve).
	agentOne, err := h.agentPending(t, PendingRequest{ProjectID: first.ProjectID})
	if err != nil {
		t.Fatalf("Pending as agent with project = %v", err)
	}
	if len(agentOne.Cases) != 1 || agentOne.Cases[0].CaseID != first.PendingCaseID {
		t.Errorf("Pending as agent with project = %+v, want only the first project's case", agentOne.Cases)
	}
	personTwo, err := h.trustedPending(t, PendingRequest{ProjectID: second.ProjectID})
	if err != nil {
		t.Fatalf("Pending as person with project = %v", err)
	}
	if len(personTwo.Cases) != 1 || personTwo.Cases[0].CaseID != second.PendingCaseID {
		t.Errorf("Pending as person with project = %+v, want only the second project's case", personTwo.Cases)
	}
	// An unknown project is still not_found, not an empty list.
	_, err = h.agentPending(t, PendingRequest{ProjectID: "no-such-project"})
	requireCode(t, err, domain.CodeNotFound, "project_id")
}
