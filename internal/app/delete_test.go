package app

import (
	"context"
	"database/sql"
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// trustedDelete runs the delete use case through the trusted client entry
// point, filling the person actor when the caller left it empty.
func (h *t5) trustedDelete(t *testing.T, req DeleteRequest) (DeleteResult, error) {
	t.Helper()
	if req.Actor == (domain.Actor{}) {
		req.Actor = personActor()
	}
	return h.trusted.Delete(context.Background(), req)
}

// previewFor returns the preview of one memory through the trusted entry.
func (h *t5) previewFor(t *testing.T, id domain.ID) DeletePreviewResult {
	t.Helper()
	res, err := h.trustedDeletePreview(t, DeletePreviewRequest{MemoryID: id})
	if err != nil {
		t.Fatalf("DeletePreview(%q) = %v", id, err)
	}
	return res
}

// deleteFromPreview runs delete with the mark and version the preview gave.
func (h *t5) deleteFromPreview(t *testing.T, p DeletePreviewResult, key string, reason domain.ReasonCode) (DeleteResult, error) {
	t.Helper()
	return h.trustedDelete(t, DeleteRequest{
		MemoryID:        p.MemoryID,
		ExpectedVersion: p.CurrentVersion,
		StateMark:       p.StateMark,
		ReasonCode:      reason,
		IdempotencyKey:  key,
	})
}

// findDeletionMark reads the stored deletion mark through the store.
func (h *t5) findDeletionMark(t *testing.T, id domain.ID) (port.DeletionMark, error) {
	t.Helper()
	var mark port.DeletionMark
	err := h.store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		mark, err = tx.FindDeletionMark(ctx, id)
		return err
	})
	return mark, err
}

// caseRow is the stored state of one pending case as a deletion must leave it.
type caseRow struct {
	Status           string
	Resolution       string
	Reason           string
	ResolutionReason string
	ProposedChange   string
	ResolvedBy       string
	ResolvedAt       string
}

func readCaseRow(t *testing.T, h *t5, caseID domain.ID) caseRow {
	t.Helper()
	db := openRawDB(t, h.dbPath)
	var row caseRow
	if err := db.QueryRow(`SELECT status, COALESCE(resolution, ''), COALESCE(reason, ''),
		COALESCE(resolution_reason, ''), COALESCE(proposed_change, ''),
		COALESCE(resolved_by_person_id, ''), COALESCE(resolved_at, '')
		FROM pending_cases WHERE id = ?`, string(caseID)).Scan(
		&row.Status, &row.Resolution, &row.Reason, &row.ResolutionReason,
		&row.ProposedChange, &row.ResolvedBy, &row.ResolvedAt); err != nil {
		t.Fatalf("read case %q: %v", caseID, err)
	}
	return row
}

// T39 (§14): delete removes the memory and leaves the permanent deletion mark,
// closes its open cases with memory_deleted without text, rejects its pending
// candidate while keeping it, leaves the contradicting memory unchanged, and
// reports a complete physical cleanup.
func TestT39DeleteRemovesMemoryAndLeavesRecord(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "t39-decision", "Decidimos usar SQLite como motor.", folder)

	// An agent supersedes the confirmed decision with new content: a pending
	// candidate and its open approval case are created.
	req := supersedeNewContent("t39-supersede", confirmed.MemoryID, 1,
		"Decidimos usar PostgreSQL como motor.")
	req.MemoryType = domain.MemoryTypeDecision
	candidate, err := h.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	if candidate.MemoryID.IsEmpty() {
		t.Fatal("Supersede returned no candidate memory id")
	}

	// A contradicting memory in the same project, joined by a contradicts link
	// that opens its contradiction case.
	other := h.saveSearch(t, "t39-other", "El motor de base de datos no es SQLite.", folder)
	link, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t39-link",
		FromMemoryID:   confirmed.MemoryID,
		ToMemoryID:     other.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "la otra memoria contradice la decision",
	})
	if err != nil {
		t.Fatalf("Link = %v", err)
	}
	otherBefore := stateOf(h.get(t, other.MemoryID))

	p := h.previewFor(t, confirmed.MemoryID)
	res, err := h.deleteFromPreview(t, p, "d1", domain.ReasonSensitiveData)
	if err != nil {
		t.Fatalf("Delete = %v", err)
	}
	if res.MemoryID != confirmed.MemoryID {
		t.Errorf("MemoryID = %q, want %q", res.MemoryID, confirmed.MemoryID)
	}
	if res.ReasonCode != domain.ReasonSensitiveData {
		t.Errorf("ReasonCode = %q, want sensitive_data", res.ReasonCode)
	}
	if res.DeletedAt.IsZero() {
		t.Error("DeletedAt is zero, want the deletion instant")
	}
	if res.PhysicalCleanup != port.PhysicalCleanupComplete {
		t.Errorf("PhysicalCleanup = %q, want complete", res.PhysicalCleanup)
	}

	// get answers not_found and search no longer finds it.
	if _, err := h.getAs(t, confirmed.MemoryID, false); !domain.IsCode(err, domain.CodeNotFound) {
		t.Errorf("get(deleted) err = %v, want not_found", err)
	}
	searchRes, err := h.search(t, SearchRequest{Query: "Decidimos", ProjectID: confirmed.ProjectID, IncludeProposals: true})
	if err != nil {
		t.Fatalf("Search = %v", err)
	}
	if ids := searchEntryIDs(searchRes); containsSearchID(ids, confirmed.MemoryID) {
		t.Errorf("search ids = %v, deleted memory still found", ids)
	}

	// The deletion mark carries the §3 fields of the deleted memory.
	mark, err := h.findDeletionMark(t, confirmed.MemoryID)
	if err != nil {
		t.Fatalf("FindDeletionMark = %v", err)
	}
	if mark.MemoryID != confirmed.MemoryID || mark.MemoryType != domain.MemoryTypeDecision ||
		mark.Scope != domain.ScopeProject || mark.ProjectID != confirmed.ProjectID || !mark.OriginProjectID.IsEmpty() {
		t.Errorf("mark identity = %+v", mark)
	}
	if mark.LastStatus != domain.StatusActive {
		t.Errorf("mark LastStatus = %q, want active", mark.LastStatus)
	}
	if mark.VersionCount != 1 {
		t.Errorf("mark VersionCount = %d, want 1", mark.VersionCount)
	}
	if mark.ProvenanceLevel != domain.ProvenanceSelected || mark.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("mark provenance/authority = %q/%q, want selected/user_confirmed", mark.ProvenanceLevel, mark.Authority)
	}
	if mark.CreatedBy != agentActor() {
		t.Errorf("mark CreatedBy = %+v, want the version creator agent", mark.CreatedBy)
	}
	if mark.CreatedAt.IsZero() || mark.ValidFrom.IsZero() {
		t.Errorf("mark dates = created %v valid_from %v, want set", mark.CreatedAt, mark.ValidFrom)
	}
	if mark.ValidUntil != nil {
		t.Errorf("mark ValidUntil = %v, want nil", mark.ValidUntil)
	}
	if mark.DeletedByPersonID != personActor().PersonID || mark.DeletedByDeviceID != personActor().DeviceID {
		t.Errorf("mark deleted by = %q/%q, want the person and device", mark.DeletedByPersonID, mark.DeletedByDeviceID)
	}
	if mark.ReasonCode != domain.ReasonSensitiveData {
		t.Errorf("mark ReasonCode = %q, want sensitive_data", mark.ReasonCode)
	}

	// The open cases of the memory are closed with memory_deleted, without
	// text; the earlier closed approval case keeps its closure and loses text.
	for _, caseID := range res.ClosedCaseIDs {
		row := readCaseRow(t, h, caseID)
		if row.Status != "closed" || row.Resolution != "memory_deleted" {
			t.Errorf("case %q = %+v, want closed/memory_deleted", caseID, row)
		}
		if row.Reason != "" || row.ResolutionReason != "" || row.ProposedChange != "" {
			t.Errorf("case %q keeps text after memory_deleted: %+v", caseID, row)
		}
		if row.ResolvedBy != string(personActor().PersonID) || row.ResolvedAt == "" {
			t.Errorf("case %q resolver/date = %q/%q, want the person and instant", caseID, row.ResolvedBy, row.ResolvedAt)
		}
	}
	if !containsID(res.ClosedCaseIDs, link.CaseID) {
		t.Errorf("ClosedCaseIDs = %v, want the contradiction case %q", res.ClosedCaseIDs, link.CaseID)
	}
	if !containsID(res.ClosedCaseIDs, candidate.PendingCaseID) {
		t.Errorf("ClosedCaseIDs = %v, want the proposal case %q", res.ClosedCaseIDs, candidate.PendingCaseID)
	}
	closedApproval := readCaseRow(t, h, confirmed.PendingCaseID)
	if closedApproval.Status != "closed" || closedApproval.Resolution != "approved" {
		t.Errorf("already closed approval case = %+v, want closed/approved kept", closedApproval)
	}
	if closedApproval.Reason != "" || closedApproval.ResolutionReason != "" {
		t.Errorf("already closed approval case keeps text: %+v", closedApproval)
	}
	if closedApproval.ResolvedBy != string(personActor().PersonID) || closedApproval.ResolvedAt == "" {
		t.Errorf("already closed approval case lost resolver/date: %+v", closedApproval)
	}

	// The pending candidate is rejected, declined and still there.
	if !containsID(res.RejectedCandidateIDs, candidate.MemoryID) {
		t.Errorf("RejectedCandidateIDs = %v, want %q", res.RejectedCandidateIDs, candidate.MemoryID)
	}
	cand := h.get(t, candidate.MemoryID)
	if cand.ProposalState != domain.ProposalRejected {
		t.Errorf("candidate ProposalState = %q, want rejected", cand.ProposalState)
	}
	if cand.DecisionConfirmation != domain.DecisionDeclined {
		t.Errorf("candidate DecisionConfirmation = %q, want declined", cand.DecisionConfirmation)
	}
	if cand.Content != "Decidimos usar PostgreSQL como motor." {
		t.Errorf("candidate Content = %q, want its content kept", cand.Content)
	}

	// The contradicting memory is unchanged.
	if after := stateOf(h.get(t, other.MemoryID)); !reflect.DeepEqual(after, otherBefore) {
		t.Errorf("contradicting memory changed: %+v -> %+v", otherBefore, after)
	}
}

func containsID(ids []domain.ID, want domain.ID) bool {
	for _, id := range ids {
		if id == want {
			return true
		}
	}
	return false
}

// T38c, D-E5-14: an agent, and a person through the agent entry, get forbidden
// on memory_id for delete before any other validation, even with an empty actor
// and an empty memory id; nothing is deleted or written.
func TestDeleteForbiddenForAgentEntryBeforeValidation(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "t38c-delete", "Decidimos usar SQLite como motor.", folder)
	before := fullStoreCounts(t, h.dbPath)

	for _, actor := range []domain.Actor{agentActor(), {}, personActor()} {
		_, err := h.agent.Delete(context.Background(), DeleteRequest{
			Actor: actor, MemoryID: confirmed.MemoryID, ExpectedVersion: 1,
			StateMark: "x", ReasonCode: domain.ReasonOther, IdempotencyKey: "k",
		})
		requireCode(t, err, domain.CodeForbidden, "memory_id")
	}
	_, err := h.agent.Delete(context.Background(), DeleteRequest{Actor: agentActor()})
	requireCode(t, err, domain.CodeForbidden, "memory_id")

	// The trusted entry validates the input as usual.
	_, err = h.trustedDelete(t, DeleteRequest{Actor: personActor()})
	requireCode(t, err, domain.CodeInvalidInput, "memory_id")
	_, err = h.trustedDelete(t, DeleteRequest{
		MemoryID: confirmed.MemoryID, ReasonCode: domain.ReasonOther, IdempotencyKey: "k",
	})
	requireCode(t, err, domain.CodeInvalidInput, "expected_version")
	_, err = h.trustedDelete(t, DeleteRequest{
		MemoryID: confirmed.MemoryID, ExpectedVersion: 1, ReasonCode: domain.ReasonOther, IdempotencyKey: "k",
	})
	requireCode(t, err, domain.CodeInvalidInput, "state_mark")
	_, err = h.trustedDelete(t, DeleteRequest{
		MemoryID: confirmed.MemoryID, ExpectedVersion: 1, StateMark: "x",
		ReasonCode: "free text", IdempotencyKey: "k",
	})
	requireCode(t, err, domain.CodeInvalidInput, "reason_code")
	_, err = h.trustedDelete(t, DeleteRequest{
		MemoryID: confirmed.MemoryID, ExpectedVersion: 1, StateMark: "x",
		ReasonCode: domain.ReasonOther,
	})
	requireCode(t, err, domain.CodeInvalidInput, "idempotency_key")

	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("refused delete wrote to the store: %v -> %v", before, after)
	}
	if _, err := h.getAs(t, confirmed.MemoryID, false); err != nil {
		t.Errorf("refused delete removed the memory: %v", err)
	}
}

// T39c: a reason_code outside the fixed list is invalid_input and nothing is
// deleted.
func TestDeleteReasonCodeOutsideFixedListIsRejected(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "t39c", "Decidimos usar SQLite como motor.", folder)
	p := h.previewFor(t, confirmed.MemoryID)
	before := fullStoreCounts(t, h.dbPath)

	for _, reason := range []domain.ReasonCode{"", "because I said so", "SENSITIVE_DATA"} {
		_, err := h.deleteFromPreview(t, p, "t39c-key", reason)
		requireCode(t, err, domain.CodeInvalidInput, "reason_code")
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("refused delete wrote to the store: %v -> %v", before, after)
	}
	if _, err := h.getAs(t, confirmed.MemoryID, false); err != nil {
		t.Errorf("refused delete removed the memory: %v", err)
	}
}

// S2, D-E5-6: a change between the preview and delete gives version_conflict
// and deletes nothing: adding evidence, opening a case, linking, or updating.
func TestDeleteConflictsWithChangesAfterPreview(t *testing.T) {
	cases := []struct {
		name       string
		change     func(t *testing.T, h *t5, folder string, confirmed SaveResult)
		wantField  string
		wantUpdate bool
	}{
		{
			name: "evidence added",
			change: func(t *testing.T, h *t5, folder string, confirmed SaveResult) {
				if _, err := h.trustedUpdate(t, UpdateRequest{
					IdempotencyKey:  "t39d-evidence",
					MemoryID:        confirmed.MemoryID,
					ExpectedVersion: 1,
					Evidence:        []EvidenceInput{reportEvidence("informe adicional de la persona")},
				}); err != nil {
					t.Fatalf("Update(evidence) = %v", err)
				}
			},
			wantField: "state_mark",
		},
		{
			name: "case opened",
			change: func(t *testing.T, h *t5, folder string, confirmed SaveResult) {
				other := h.saveSearch(t, "t39d-other", "El motor de base de datos no es SQLite.", folder)
				if _, err := h.agentLink(t, LinkRequest{
					IdempotencyKey: "t39d-link",
					FromMemoryID:   confirmed.MemoryID,
					ToMemoryID:     other.MemoryID,
					RelationType:   domain.RelationTypeContradicts,
					Reason:         "se contradicen",
				}); err != nil {
					t.Fatalf("Link = %v", err)
				}
			},
			wantField: "state_mark",
		},
		{
			name: "relation added",
			change: func(t *testing.T, h *t5, folder string, confirmed SaveResult) {
				other := h.saveSearch(t, "t39d-related", "El motor de base de datos esta documentado.", folder)
				if _, err := h.agentLink(t, LinkRequest{
					IdempotencyKey: "t39d-relates",
					FromMemoryID:   confirmed.MemoryID,
					ToMemoryID:     other.MemoryID,
					RelationType:   domain.RelationTypeRelatesTo,
				}); err != nil {
					t.Fatalf("Link = %v", err)
				}
			},
			wantField: "state_mark",
		},
		{
			name: "version updated",
			change: func(t *testing.T, h *t5, folder string, confirmed SaveResult) {
				if _, err := h.trustedUpdate(t, UpdateRequest{
					IdempotencyKey:  "t39d-update",
					MemoryID:        confirmed.MemoryID,
					ExpectedVersion: 1,
					Content:         ptr("Decidimos usar SQLite como motor en produccion."),
				}); err != nil {
					t.Fatalf("Update(content) = %v", err)
				}
			},
			wantField: "expected_version",
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			h := newT5(t)
			folder := h.folder(t, "notes")
			confirmed := h.confirmedDecision(t, "t39d", "Decidimos usar SQLite como motor.", folder)
			p := h.previewFor(t, confirmed.MemoryID)
			tc.change(t, h, folder, confirmed)
			before := fullStoreCounts(t, h.dbPath)

			_, err := h.deleteFromPreview(t, p, "t39d-key", domain.ReasonOther)
			requireCode(t, err, domain.CodeVersionConflict, tc.wantField)
			assertNoIdempotencyKey(t, h.dbPath, "t39d-key")
			if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
				t.Errorf("conflicting delete wrote to the store: %v -> %v", before, after)
			}
			if _, err := h.getAs(t, confirmed.MemoryID, false); err != nil {
				t.Errorf("conflicting delete removed the memory: %v", err)
			}
			if _, err := h.findDeletionMark(t, confirmed.MemoryID); !domain.IsCode(err, domain.CodeNotFound) {
				t.Errorf("conflicting delete wrote a deletion mark: %v", err)
			}
		})
	}
}

// S2, D-E5-7: two concurrent deletes of one memory: one succeeds and the other
// answers not_found or version_conflict; exactly one deletion mark exists.
func TestDeleteConcurrentDeletesOnlyOneSucceeds(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "t39-concurrent", "Decidimos usar SQLite como motor.", folder)
	p := h.previewFor(t, confirmed.MemoryID)

	type outcome struct {
		res DeleteResult
		err error
	}
	results := make(chan outcome, 2)
	start := make(chan struct{})
	for _, key := range []string{"concurrent-a", "concurrent-b"} {
		key := key
		go func() {
			<-start
			res, err := h.trusted.Delete(context.Background(), DeleteRequest{
				Actor:           personActor(),
				MemoryID:        p.MemoryID,
				ExpectedVersion: p.CurrentVersion,
				StateMark:       p.StateMark,
				ReasonCode:      domain.ReasonOther,
				IdempotencyKey:  key,
			})
			results <- outcome{res: res, err: err}
		}()
	}
	close(start)

	successes, failures := 0, 0
	for i := 0; i < 2; i++ {
		o := <-results
		switch {
		case o.err == nil:
			successes++
			if o.res.PhysicalCleanup != port.PhysicalCleanupComplete {
				t.Errorf("winning delete PhysicalCleanup = %q, want complete", o.res.PhysicalCleanup)
			}
		case domain.IsCode(o.err, domain.CodeNotFound) || domain.IsCode(o.err, domain.CodeVersionConflict):
			failures++
		default:
			t.Errorf("concurrent delete err = %v, want nil, not_found or version_conflict", o.err)
		}
	}
	if successes != 1 || failures != 1 {
		t.Fatalf("concurrent deletes: %d succeeded, %d failed, want 1 and 1", successes, failures)
	}
	db := openRawDB(t, h.dbPath)
	if n := countRows(t, db, "deletion_marks"); n != 1 {
		t.Errorf("deletion_marks rows = %d, want 1", n)
	}
}

// T82, T150, T48, D-E5-5: a late retry of the original save returns
// memory_deleted and creates nothing; the same text with a new key is saved as
// a new memory; the same delete key with another memory is
// idempotency_conflict; a delete replay returns the same answer.
func TestDeleteIdempotencyAndMemoryDeleted(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "t82-save", "Decidimos usar SQLite como motor.", folder)
	other := h.saveSearch(t, "t82-other", "El motor de base de datos no es SQLite.", folder)

	p := h.previewFor(t, confirmed.MemoryID)
	first, err := h.deleteFromPreview(t, p, "d1", domain.ReasonIncorrect)
	if err != nil {
		t.Fatalf("Delete = %v", err)
	}

	// A delete replay with the same key returns the same answer and runs the
	// physical cleanup again.
	replay, err := h.deleteFromPreview(t, p, "d1", domain.ReasonIncorrect)
	if err != nil {
		t.Fatalf("Delete replay = %v", err)
	}
	if !reflect.DeepEqual(replay, first) {
		t.Errorf("delete replay = %+v, want %+v", replay, first)
	}
	db := openRawDB(t, h.dbPath)
	if n := countRows(t, db, "deletion_marks"); n != 1 {
		t.Errorf("deletion_marks rows after replay = %d, want 1", n)
	}

	// The same delete key with another memory is idempotency_conflict.
	otherPreview := h.previewFor(t, other.MemoryID)
	_, err = h.deleteFromPreview(t, otherPreview, "d1", domain.ReasonIncorrect)
	requireCode(t, err, domain.CodeIdempotencyConflict, "idempotency_key")
	if _, err := h.getAs(t, other.MemoryID, false); err != nil {
		t.Errorf("conflicting delete key removed the other memory: %v", err)
	}

	// A late retry of the original save with its key returns memory_deleted
	// and creates nothing.
	before := fullStoreCounts(t, h.dbPath)
	_, err = h.agentSave(t, completeSave("t82-save", "Decidimos usar SQLite como motor.", folder))
	requireCode(t, err, domain.CodeMemoryDeleted, "idempotency_key")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("late save retry wrote to the store: %v -> %v", before, after)
	}

	// The same text with a new key is saved as a new memory.
	resaved, err := h.agentSave(t, completeSave("t82-save-new", "Decidimos usar SQLite como motor.", folder))
	if err != nil {
		t.Fatalf("Save(new key) = %v", err)
	}
	if resaved.MemoryID.IsEmpty() || resaved.MemoryID == confirmed.MemoryID {
		t.Errorf("Save(new key) MemoryID = %q, want a new memory id", resaved.MemoryID)
	}
	if got := h.get(t, resaved.MemoryID); got.Content != "Decidimos usar SQLite como motor." {
		t.Errorf("new memory Content = %q", got.Content)
	}
}

// T38d: delete without the state mark, or with a mark that belongs to another
// state, is version_conflict and deletes nothing.
func TestDeleteRejectsWrongStateMark(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "t38d", "Decidimos usar SQLite como motor.", folder)
	p := h.previewFor(t, confirmed.MemoryID)
	before := fullStoreCounts(t, h.dbPath)

	_, err := h.trustedDelete(t, DeleteRequest{
		MemoryID:        p.MemoryID,
		ExpectedVersion: p.CurrentVersion,
		StateMark:       strings.Repeat("0", 64),
		ReasonCode:      domain.ReasonOther,
		IdempotencyKey:  "t38d-key",
	})
	requireCode(t, err, domain.CodeVersionConflict, "state_mark")
	assertNoIdempotencyKey(t, h.dbPath, "t38d-key")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("refused delete wrote to the store: %v -> %v", before, after)
	}
}

// T178 (§14): a marker word placed in every place that can hold content is
// absent from the bytes of the database, -wal and -shm after delete.
func TestT178DeletedMarkerLeavesNoBytes(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	const marker = "quetzalcoatlxmarker"

	// An evidence file whose path and excerpt carry the marker.
	evidencePath := filepath.Join(h.base, marker+"-evidence.txt")
	if err := os.WriteFile(evidencePath, []byte("file body "+marker+"\n"), 0o644); err != nil {
		t.Fatalf("write evidence file: %v", err)
	}
	fingerprint := evidenceFingerprint(t, evidencePath)

	// Save the memory to delete with the marker in every free-text place.
	req := completeSave("t178-marker", "Decidimos usar "+marker+" como motor.", folder)
	req.RetrievalCue = "pista " + marker
	req.Source = "fuente " + marker
	req.Relevance = "relevancia " + marker
	req.TopicKey = "tema/" + marker
	req.MemoryType = domain.MemoryTypeDecision
	req.Entities = []EntityInput{{Name: "Entidad " + marker, Kind: "component"}}
	req.Evidence = []EvidenceInput{
		reportEvidence("informe " + marker),
		fileExcerptEvidence(evidencePath, "abc123", "extracto "+marker, fingerprint),
	}
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save(marker) = %v", err)
	}

	// Confirm the decision so it is active and confirmed, and close a case with
	// the marker as its resolution reason.
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t178-confirm",
		CaseID:           saved.PendingCaseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "confirmado con " + marker,
		ExpectedVersion:  1,
	}); err != nil {
		t.Fatalf("Resolve(confirm) = %v", err)
	}

	// A second memory contradicting the first: the contradiction reason carries
	// the marker and the case is left open.
	otherReq := completeSave("t178-other", "El motor de base de datos no es SQLite.", folder)
	other, err := h.agentSave(t, otherReq)
	if err != nil {
		t.Fatalf("Save(other) = %v", err)
	}
	if _, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t178-contradiction",
		FromMemoryID:   saved.MemoryID,
		ToMemoryID:     other.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "contradice por " + marker,
	}); err != nil {
		t.Fatalf("Link = %v", err)
	}

	// A third memory saved after the first so its stored save answer lists the
	// deleted memory as a candidate: the candidate entry carries the deleted
	// memory's retrieval cue with the marker.
	candidateReq := completeSave("t178-candidate", "Decidimos usar como motor.", folder)
	candidateReq.RetrievalCue = "otra pista"
	candidateReq.Relevance = "otra relevancia"
	if _, err := h.agentSave(t, candidateReq); err != nil {
		t.Fatalf("Save(candidate) = %v", err)
	}

	// A pending candidate proposed for the deleted memory must not carry the
	// marker: it survives the deletion.
	sup := supersedeNewContent("t178-proposal", saved.MemoryID, 1,
		"Decidimos usar PostgreSQL como motor.")
	sup.MemoryType = domain.MemoryTypeDecision
	prop, err := h.agentSupersede(t, sup)
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	if strings.Contains(strings.ToLower(h.get(t, prop.MemoryID).Content), marker) {
		t.Fatal("the pending candidate must not contain the marker word")
	}

	// Close the contradiction case with a resolution reason carrying the marker
	// and then delete the first memory.
	p := h.previewFor(t, saved.MemoryID)
	if _, err := h.deleteFromPreview(t, p, "t178-delete", domain.ReasonSensitiveData); err != nil {
		t.Fatalf("Delete = %v", err)
	}

	// The marker is absent from the database, -wal and -shm bytes, case
	// insensitive.
	for _, path := range []string{h.dbPath, h.dbPath + "-wal", h.dbPath + "-shm"} {
		data, err := os.ReadFile(path)
		if os.IsNotExist(err) {
			continue
		}
		if err != nil {
			t.Fatalf("read %s: %v", path, err)
		}
		if strings.Contains(strings.ToLower(string(data)), marker) {
			t.Errorf("%s still contains the marker word %q", filepath.Base(path), marker)
		}
	}
}

// T146b: a case closed by deletion keeps the resolution it had and only loses
// its text, while an open case is closed with memory_deleted.
func TestDeleteClosesOpenCaseAndKeepsEarlierClosedCaseResolution(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "t146b", "Decidimos usar SQLite como motor.", folder)
	other := h.saveSearch(t, "t146b-other", "El motor de base de datos no es SQLite.", folder)
	link, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t146b-link",
		FromMemoryID:   confirmed.MemoryID,
		ToMemoryID:     other.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "se contradicen",
	})
	if err != nil {
		t.Fatalf("Link = %v", err)
	}
	if _, err := h.trustedResolve(t, ResolveRequest{
		IdempotencyKey:   "t146b-resolve",
		CaseID:           link.CaseID,
		Resolution:       domain.CaseResolutionDissolved,
		ResolutionReason: "son contextos distintos",
		ExpectedVersion:  1,
	}); err != nil {
		t.Fatalf("Resolve = %v", err)
	}
	closedBefore := readCaseRow(t, h, link.CaseID)

	p := h.previewFor(t, confirmed.MemoryID)
	if _, err := h.deleteFromPreview(t, p, "t146b-delete", domain.ReasonOther); err != nil {
		t.Fatalf("Delete = %v", err)
	}
	after := readCaseRow(t, h, link.CaseID)
	if after.Status != "closed" || after.Resolution != string(domain.CaseResolutionDissolved) {
		t.Errorf("already closed case after delete = %+v, want closed/dissolved", after)
	}
	if after.ResolvedBy != closedBefore.ResolvedBy || after.ResolvedAt != closedBefore.ResolvedAt {
		t.Errorf("already closed case resolver/date changed: %+v -> %+v", closedBefore, after)
	}
	if after.Reason != "" || after.ResolutionReason != "" {
		t.Errorf("already closed case keeps text: %+v", after)
	}
}

// T172: a memory named by the proposal of another memory's open case closes
// that case with memory_deleted and leaves the other memory unchanged.
func TestDeleteClosesCaseOfOtherMemoryNamingIt(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "t172", "Decidimos usar SQLite como motor.", folder)
	other := h.saveSearch(t, "t172-other", "El motor de base de datos no es SQLite.", folder)

	// An open approval case on the other memory whose proposed change names the
	// memory being deleted as a replacement.
	caseID := h.deps.IDs.NewID()
	record := port.CaseRecord{
		ID:                  caseID,
		Version:             1,
		Actor:               agentActor(),
		CreatedAt:           time.Now().UTC(),
		Kind:                domain.CaseKindApproval,
		CauseCode:           domain.CaseCauseConfirmedDecisionChange,
		ProjectID:           other.ProjectID,
		MemoryID:            other.MemoryID,
		ProposedFields:      []string{"replacement"},
		ProposedChange:      encodeReplacementProposal(confirmed.MemoryID, 1),
		ProposedForMemoryID: other.MemoryID,
		ProposedForVersion:  1,
		Status:              domain.CaseStatusOpen,
	}
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, record)
	}); err != nil {
		t.Fatalf("seed naming case: %v", err)
	}
	otherBefore := stateOf(h.get(t, other.MemoryID))

	p := h.previewFor(t, confirmed.MemoryID)
	res, err := h.deleteFromPreview(t, p, "t172-delete", domain.ReasonOther)
	if err != nil {
		t.Fatalf("Delete = %v", err)
	}
	if !containsID(res.ClosedCaseIDs, caseID) {
		t.Errorf("ClosedCaseIDs = %v, want the naming case %q", res.ClosedCaseIDs, caseID)
	}
	row := readCaseRow(t, h, caseID)
	if row.Status != "closed" || row.Resolution != "memory_deleted" {
		t.Errorf("naming case = %+v, want closed/memory_deleted", row)
	}
	if row.ProposedChange != "" || row.Reason != "" || row.ResolutionReason != "" {
		t.Errorf("naming case keeps text: %+v", row)
	}
	if after := stateOf(h.get(t, other.MemoryID)); !reflect.DeepEqual(after, otherBefore) {
		t.Errorf("other memory changed: %+v -> %+v", otherBefore, after)
	}
}

// alsoTarget builds one Also target from a preview.
func alsoTarget(p DeletePreviewResult) DeleteTarget {
	return DeleteTarget{MemoryID: p.MemoryID, ExpectedVersion: p.CurrentVersion, StateMark: p.StateMark}
}

// T170, user decision 2027-01-01 (all or nothing in one operation): deletion of
// several memories is one atomic operation: every mark and version is checked
// together, all are deleted together, each keeps its own record, and any change
// refuses the whole call.
func TestDeleteSeveralIsAllOrNothing(t *testing.T) {
	t.Run("both deleted together", func(t *testing.T) {
		h := newT5(t)
		folder := h.folder(t, "notes")
		a := h.saveSearch(t, "several-a", "El motor de base de datos es SQLite.", folder)
		b, err := h.agentSupersede(t, supersedeNewContent("several-b", a.MemoryID, 1,
			"El motor de base de datos es PostgreSQL."))
		if err != nil {
			t.Fatalf("Supersede = %v", err)
		}
		pMain := h.previewFor(t, b.MemoryID)
		pAlso := h.previewFor(t, a.MemoryID)

		res, err := h.trustedDelete(t, DeleteRequest{
			MemoryID:        pMain.MemoryID,
			ExpectedVersion: pMain.CurrentVersion,
			StateMark:       pMain.StateMark,
			ReasonCode:      domain.ReasonOther,
			IdempotencyKey:  "several-1",
			Also:            []DeleteTarget{alsoTarget(pAlso)},
		})
		if err != nil {
			t.Fatalf("Delete(main + also) = %v", err)
		}
		// Both are gone, each with its own record.
		for _, id := range []domain.ID{a.MemoryID, b.MemoryID} {
			if _, err := h.getAs(t, id, false); !domain.IsCode(err, domain.CodeNotFound) {
				t.Errorf("get(%q) err = %v, want not_found", id, err)
			}
			if _, err := h.findDeletionMark(t, id); err != nil {
				t.Errorf("FindDeletionMark(%q) = %v, want a record", id, err)
			}
		}
		// No succession case: the previous memory was deleted too.
		if cases := h.openSuccessionCases(t, a.MemoryID); len(cases) != 0 {
			t.Errorf("succession cases = %+v, want none when both memories are deleted", cases)
		}
		// The result lists both memories.
		if res.MemoryID != b.MemoryID || len(res.Also) != 1 || res.Also[0].MemoryID != a.MemoryID {
			t.Errorf("Delete result = %q also %+v, want the main %q and the also %q",
				res.MemoryID, res.Also, b.MemoryID, a.MemoryID)
		}
	})

	t.Run("change before delete refuses everything", func(t *testing.T) {
		h := newT5(t)
		folder := h.folder(t, "notes")
		a := h.saveSearch(t, "several-chg-a", "El motor de base de datos es SQLite.", folder)
		b, err := h.agentSupersede(t, supersedeNewContent("several-chg-b", a.MemoryID, 1,
			"El motor de base de datos es PostgreSQL."))
		if err != nil {
			t.Fatalf("Supersede = %v", err)
		}
		pMain := h.previewFor(t, b.MemoryID)
		pAlso := h.previewFor(t, a.MemoryID)
		// The main memory changes after its preview: evidence is added.
		if _, err := h.trustedUpdate(t, UpdateRequest{
			IdempotencyKey:  "several-chg-evidence",
			MemoryID:        b.MemoryID,
			ExpectedVersion: 1,
			Evidence:        []EvidenceInput{reportEvidence("informe adicional")},
		}); err != nil {
			t.Fatalf("trusted Update(evidence) = %v", err)
		}
		before := fullStoreCounts(t, h.dbPath)
		_, err = h.trustedDelete(t, DeleteRequest{
			MemoryID:        pMain.MemoryID,
			ExpectedVersion: pMain.CurrentVersion,
			StateMark:       pMain.StateMark,
			ReasonCode:      domain.ReasonOther,
			IdempotencyKey:  "several-chg-key",
			Also:            []DeleteTarget{alsoTarget(pAlso)},
		})
		requireCode(t, err, domain.CodeVersionConflict, "state_mark")
		var de *domain.Error
		if !errors.As(err, &de) || de.Data["memory_id"] != b.MemoryID {
			t.Errorf("conflict error data = %v, want the memory id %q", de, b.MemoryID)
		}
		assertNoIdempotencyKey(t, h.dbPath, "several-chg-key")
		if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
			t.Errorf("refused several delete wrote to the store: %v -> %v", before, after)
		}
		for _, id := range []domain.ID{a.MemoryID, b.MemoryID} {
			if _, err := h.getAs(t, id, false); err != nil {
				t.Errorf("refused several delete removed %q: %v", id, err)
			}
			if _, err := h.findDeletionMark(t, id); !domain.IsCode(err, domain.CodeNotFound) {
				t.Errorf("refused several delete wrote a record for %q: %v", id, err)
			}
		}
		if cases := h.openSuccessionCases(t, a.MemoryID); len(cases) != 0 {
			t.Errorf("refused several delete opened succession cases: %+v", cases)
		}
	})

	t.Run("linked change before delete refuses everything", func(t *testing.T) {
		h := newT5(t)
		folder := h.folder(t, "notes")
		a := h.saveSearch(t, "several-lnk-a", "El motor de base de datos es SQLite.", folder)
		b, err := h.agentSupersede(t, supersedeNewContent("several-lnk-b", a.MemoryID, 1,
			"El motor de base de datos es PostgreSQL."))
		if err != nil {
			t.Fatalf("Supersede = %v", err)
		}
		pMain := h.previewFor(t, b.MemoryID)
		pAlso := h.previewFor(t, a.MemoryID)
		// A new memory is linked to the also one after its preview.
		other := h.saveSearch(t, "several-lnk-other", "El motor de base de datos es MySQL.", folder)
		if _, err := h.agentLink(t, LinkRequest{
			IdempotencyKey: "several-lnk-rel",
			FromMemoryID:   a.MemoryID,
			ToMemoryID:     other.MemoryID,
			RelationType:   domain.RelationTypeRelatesTo,
		}); err != nil {
			t.Fatalf("Link = %v", err)
		}
		before := fullStoreCounts(t, h.dbPath)
		_, err = h.trustedDelete(t, DeleteRequest{
			MemoryID:        pMain.MemoryID,
			ExpectedVersion: pMain.CurrentVersion,
			StateMark:       pMain.StateMark,
			ReasonCode:      domain.ReasonOther,
			IdempotencyKey:  "several-lnk-key",
			Also:            []DeleteTarget{alsoTarget(pAlso)},
		})
		requireCode(t, err, domain.CodeVersionConflict, "state_mark")
		var de *domain.Error
		if !errors.As(err, &de) || de.Data["memory_id"] != a.MemoryID {
			t.Errorf("conflict error data = %v, want the memory id %q", de, a.MemoryID)
		}
		assertNoIdempotencyKey(t, h.dbPath, "several-lnk-key")
		if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
			t.Errorf("refused several delete wrote to the store: %v -> %v", before, after)
		}
		for _, id := range []domain.ID{a.MemoryID, b.MemoryID} {
			if _, err := h.getAs(t, id, false); err != nil {
				t.Errorf("refused several delete removed %q: %v", id, err)
			}
		}
	})
}

// openWriteDB opens a writable connection to the test database so a test can
// install an abort trigger or read raw rows.
func openWriteDB(t *testing.T, dbPath string) *sql.DB {
	t.Helper()
	db, err := sql.Open("sqlite", "file:"+dbPath+"?_busy_timeout=5000")
	if err != nil {
		t.Fatalf("open writable %s: %v", dbPath, err)
	}
	t.Cleanup(func() { _ = db.Close() })
	return db
}

// Several targets: a foreign or unlinked id, duplicates and the main id are
// invalid_input on also and delete nothing.
func TestDeleteSeveralValidationRefusesAlso(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "val-a", "El motor de base de datos es SQLite.", folder)
	b, err := h.agentSupersede(t, supersedeNewContent("val-b", a.MemoryID, 1,
		"El motor de base de datos es PostgreSQL."))
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	pMain := h.previewFor(t, b.MemoryID)
	pAlso := h.previewFor(t, a.MemoryID)
	unlinked := h.saveSearch(t, "val-unlinked", "El motor de base de datos es MySQL.", folder)
	pUnlinked := h.previewFor(t, unlinked.MemoryID)

	cases := []struct {
		name string
		also []DeleteTarget
	}{
		{"foreign id", []DeleteTarget{alsoTarget(pUnlinked)}},
		{"duplicate", []DeleteTarget{alsoTarget(pAlso), alsoTarget(pAlso)}},
		{"main id", []DeleteTarget{alsoTarget(pAlso), alsoTarget(pMain)}},
		{"incomplete", []DeleteTarget{{MemoryID: a.MemoryID, ExpectedVersion: 1}}},
		{"empty id", []DeleteTarget{{MemoryID: "", ExpectedVersion: 1, StateMark: "x"}}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			before := fullStoreCounts(t, h.dbPath)
			_, err := h.trustedDelete(t, DeleteRequest{
				MemoryID:        pMain.MemoryID,
				ExpectedVersion: pMain.CurrentVersion,
				StateMark:       pMain.StateMark,
				ReasonCode:      domain.ReasonOther,
				IdempotencyKey:  "val-key-" + tc.name,
				Also:            tc.also,
			})
			requireCode(t, err, domain.CodeInvalidInput, "also")
			assertNoIdempotencyKey(t, h.dbPath, "val-key-"+tc.name)
			if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
				t.Errorf("refused several delete wrote to the store: %v -> %v", before, after)
			}
			if _, err := h.getAs(t, b.MemoryID, false); err != nil {
				t.Errorf("refused several delete removed the main memory: %v", err)
			}
		})
	}
}

// A failure during the second deletion rolls back everything: nothing deleted,
// no record, no closed case.
func TestDeleteSeveralRollsBackOnFailureInsideTransaction(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "rb-a", "El motor de base de datos es SQLite.", folder)
	b, err := h.agentSupersede(t, supersedeNewContent("rb-b", a.MemoryID, 1,
		"El motor de base de datos es PostgreSQL."))
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	pMain := h.previewFor(t, b.MemoryID)
	pAlso := h.previewFor(t, a.MemoryID)

	// The abort trigger on memory_versions for the main memory fires while the
	// transaction is deleting the main memory, after the also memory's rows
	// were already touched: the whole transaction must roll back.
	raw := openWriteDB(t, h.dbPath)
	if _, err := raw.Exec(`CREATE TRIGGER fail_main_versions
		BEFORE DELETE ON memory_versions
		WHEN OLD.memory_id = '` + string(b.MemoryID) + `'
		BEGIN SELECT RAISE(ABORT, 'blocked main versions'); END`); err != nil {
		t.Fatalf("create trigger: %v", err)
	}
	before := fullStoreCounts(t, h.dbPath)
	_, err = h.trustedDelete(t, DeleteRequest{
		MemoryID:        pMain.MemoryID,
		ExpectedVersion: pMain.CurrentVersion,
		StateMark:       pMain.StateMark,
		ReasonCode:      domain.ReasonOther,
		IdempotencyKey:  "rb-key",
		Also:            []DeleteTarget{alsoTarget(pAlso)},
	})
	if err == nil {
		t.Fatal("Delete with a failing trigger = nil, want the trigger abort")
	}
	assertNoIdempotencyKey(t, h.dbPath, "rb-key")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("rolled back several delete wrote to the store: %v -> %v", before, after)
	}
	for _, id := range []domain.ID{a.MemoryID, b.MemoryID} {
		if _, err := h.getAs(t, id, false); err != nil {
			t.Errorf("rolled back several delete removed %q: %v", id, err)
		}
		if _, err := h.findDeletionMark(t, id); !domain.IsCode(err, domain.CodeNotFound) {
			t.Errorf("rolled back several delete wrote a record for %q: %v", id, err)
		}
	}
	if cases := h.openSuccessionCases(t, a.MemoryID); len(cases) != 0 {
		t.Errorf("rolled back several delete opened succession cases: %+v", cases)
	}
}

// The same key replays the same answer; the same key with another Also set is
// idempotency_conflict.
func TestDeleteSeveralIdempotency(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "idem-a", "El motor de base de datos es SQLite.", folder)
	b, err := h.agentSupersede(t, supersedeNewContent("idem-b", a.MemoryID, 1,
		"El motor de base de datos es PostgreSQL."))
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	c := h.saveSearch(t, "idem-c", "El motor de base de datos es MySQL.", folder)
	pMain := h.previewFor(t, b.MemoryID)
	pAlso := h.previewFor(t, a.MemoryID)
	pOther := h.previewFor(t, c.MemoryID)
	req := DeleteRequest{
		MemoryID:        pMain.MemoryID,
		ExpectedVersion: pMain.CurrentVersion,
		StateMark:       pMain.StateMark,
		ReasonCode:      domain.ReasonOther,
		IdempotencyKey:  "idem-key",
		Also:            []DeleteTarget{alsoTarget(pAlso)},
	}
	first, err := h.trustedDelete(t, req)
	if err != nil {
		t.Fatalf("Delete = %v", err)
	}
	replay, err := h.trustedDelete(t, req)
	if err != nil {
		t.Fatalf("Delete replay = %v", err)
	}
	if !reflect.DeepEqual(replay, first) {
		t.Errorf("replay = %+v, want %+v", replay, first)
	}
	// The same key with another Also set is idempotency_conflict.
	other := req
	other.Also = []DeleteTarget{alsoTarget(pOther)}
	_, err = h.trustedDelete(t, other)
	requireCode(t, err, domain.CodeIdempotencyConflict, "idempotency_key")
	if _, err := h.getAs(t, c.MemoryID, false); err != nil {
		t.Errorf("conflicting key removed the other memory: %v", err)
	}
}

// Chain A0←A←B deleting A and B together: one succession case for A0, reported
// in the Effects of the result.
func TestDeleteSeveralChainOpensOneSuccessionForA0(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a0 := h.saveSearch(t, "ch-a0", "El motor de base de datos es SQLite.", folder)
	a, err := h.agentSupersede(t, supersedeNewContent("ch-a", a0.MemoryID, 1, "El motor de base de datos es PostgreSQL."))
	if err != nil {
		t.Fatalf("Supersede A = %v", err)
	}
	b, err := h.agentSupersede(t, supersedeNewContent("ch-b", a.MemoryID, 1, "El motor de base de datos es MySQL."))
	if err != nil {
		t.Fatalf("Supersede B = %v", err)
	}
	pB := h.previewFor(t, b.MemoryID)
	pA := h.previewFor(t, a.MemoryID)

	res, err := h.trustedDelete(t, DeleteRequest{
		MemoryID:        pB.MemoryID,
		ExpectedVersion: pB.CurrentVersion,
		StateMark:       pB.StateMark,
		ReasonCode:      domain.ReasonOther,
		IdempotencyKey:  "ch-key",
		Also:            []DeleteTarget{alsoTarget(pA)},
	})
	if err != nil {
		t.Fatalf("Delete(A + B) = %v", err)
	}
	cases := h.openSuccessionCases(t, a0.MemoryID)
	if len(cases) != 1 {
		t.Fatalf("succession cases for A0 = %+v, want exactly one", cases)
	}
	// The effect on A0 is reported: in the main result or in the Also entry.
	var reported bool
	for _, e := range res.Effects {
		if e.MemoryID == a0.MemoryID && e.Effect == "succession" {
			reported = true
		}
	}
	for _, one := range res.Also {
		for _, e := range one.Effects {
			if e.MemoryID == a0.MemoryID && e.Effect == "succession" {
				reported = true
			}
		}
	}
	if !reported {
		t.Errorf("result Effects = %+v also %+v, want succession on A0 %q", res.Effects, res.Also, a0.MemoryID)
	}
}

// Contradiction partners deleted together: the contradiction case is closed
// once with memory_deleted, not left half-referencing a deleted memory.
func TestDeleteSeveralContradictionPartnersTogether(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	first := h.saveSearch(t, "con-a", "El motor de base de datos es SQLite.", folder)
	second := h.saveSearch(t, "con-b", "El motor de base de datos no es SQLite.", folder)
	link, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "con-link",
		FromMemoryID:   first.MemoryID,
		ToMemoryID:     second.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "se contradicen",
	})
	if err != nil {
		t.Fatalf("Link = %v", err)
	}
	pMain := h.previewFor(t, first.MemoryID)
	pAlso := h.previewFor(t, second.MemoryID)

	res, err := h.trustedDelete(t, DeleteRequest{
		MemoryID:        pMain.MemoryID,
		ExpectedVersion: pMain.CurrentVersion,
		StateMark:       pMain.StateMark,
		ReasonCode:      domain.ReasonOther,
		IdempotencyKey:  "con-key",
		Also:            []DeleteTarget{alsoTarget(pAlso)},
	})
	if err != nil {
		t.Fatalf("Delete(both) = %v", err)
	}
	row := readCaseRow(t, h, link.CaseID)
	if row.Status != "closed" || row.Resolution != "memory_deleted" {
		t.Errorf("contradiction case = %+v, want closed/memory_deleted", row)
	}
	// The case is reported closed once, in one of the two results.
	closedOnce := 0
	for _, id := range res.ClosedCaseIDs {
		if id == link.CaseID {
			closedOnce++
		}
	}
	for _, one := range res.Also {
		for _, id := range one.ClosedCaseIDs {
			if id == link.CaseID {
				closedOnce++
			}
		}
	}
	if closedOnce != 1 {
		t.Errorf("contradiction case %q reported closed %d times, want once", link.CaseID, closedOnce)
	}
}

// T178 repeated with two memories deleted together: the marker word in both
// leaves no bytes in the database, -wal or -shm.
func TestT178TwoMemoriesDeletedTogetherLeaveNoBytes(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	const marker = "quetzalcoatlxmarker"
	first := h.saveSearch(t, "t178-two-a", "Decidimos usar "+marker+" como motor.", folder)
	second := h.saveSearch(t, "t178-two-b", "El motor de base de datos usa "+marker+".", folder)
	if _, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t178-two-link",
		FromMemoryID:   first.MemoryID,
		ToMemoryID:     second.MemoryID,
		RelationType:   domain.RelationTypeRelatesTo,
	}); err != nil {
		t.Fatalf("Link = %v", err)
	}
	pMain := h.previewFor(t, first.MemoryID)
	pAlso := h.previewFor(t, second.MemoryID)
	if _, err := h.trustedDelete(t, DeleteRequest{
		MemoryID:        pMain.MemoryID,
		ExpectedVersion: pMain.CurrentVersion,
		StateMark:       pMain.StateMark,
		ReasonCode:      domain.ReasonSensitiveData,
		IdempotencyKey:  "t178-two-key",
		Also:            []DeleteTarget{alsoTarget(pAlso)},
	}); err != nil {
		t.Fatalf("Delete(two) = %v", err)
	}
	for _, path := range []string{h.dbPath, h.dbPath + "-wal", h.dbPath + "-shm"} {
		data, err := os.ReadFile(path)
		if os.IsNotExist(err) {
			continue
		}
		if err != nil {
			t.Fatalf("read %s: %v", path, err)
		}
		if strings.Contains(strings.ToLower(string(data)), marker) {
			t.Errorf("%s still contains the marker word %q", filepath.Base(path), marker)
		}
	}
}

// T201 (§9, §14, S1): delete removes the code_state_files rows of every version
// of the deleted memory, leaving the rows of another memory untouched.
func TestT201DeleteRemovesCodeStateFilesOfTheMemory(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	doomed := h.saveSearch(t, "t201-doomed", "El motor de base de datos es SQLite.", folder)
	kept := h.saveSearch(t, "t201-kept", "El motor de base de datos es PostgreSQL.", folder)

	doomedVersion := h.get(t, doomed.MemoryID).VersionID
	keptVersion := h.get(t, kept.MemoryID).VersionID
	addFiles := func(versionID domain.ID, filePath string) {
		t.Helper()
		db := openWriteDB(t, h.dbPath)
		if _, err := db.Exec(`INSERT INTO code_state_files(memory_version_id, file_path, fingerprint)
			VALUES(?, ?, ?)`, string(versionID), filePath, strings.Repeat("a", 64)); err != nil {
			t.Fatalf("seed code_state_files for %s: %v", versionID, err)
		}
	}
	addFiles(doomedVersion, "internal/main.go")
	addFiles(doomedVersion, "internal/other.go")
	addFiles(keptVersion, "internal/kept.go")

	p := h.previewFor(t, doomed.MemoryID)
	if _, err := h.deleteFromPreview(t, p, "t201-key", domain.ReasonNoLongerUseful); err != nil {
		t.Fatalf("Delete = %v", err)
	}

	db := openRawDB(t, h.dbPath)
	var doomedRows int
	if err := db.QueryRow(`SELECT count(*) FROM code_state_files WHERE memory_version_id = ?`,
		string(doomedVersion)).Scan(&doomedRows); err != nil {
		t.Fatalf("count code_state_files of deleted memory: %v", err)
	}
	if doomedRows != 0 {
		t.Errorf("code_state_files rows of the deleted memory = %d, want 0", doomedRows)
	}
	var keptRows int
	if err := db.QueryRow(`SELECT count(*) FROM code_state_files WHERE memory_version_id = ?`,
		string(keptVersion)).Scan(&keptRows); err != nil {
		t.Fatalf("count code_state_files of kept memory: %v", err)
	}
	if keptRows != 1 {
		t.Errorf("code_state_files rows of the kept memory = %d, want 1", keptRows)
	}
}
