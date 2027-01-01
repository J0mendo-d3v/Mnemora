package app

import (
	"context"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// trustedDeletePreview runs the read-only preview through the trusted client
// entry point, filling the actor when the caller left it empty.
func (h *t5) trustedDeletePreview(t *testing.T, req DeletePreviewRequest) (DeletePreviewResult, error) {
	t.Helper()
	if req.Actor == (domain.Actor{}) {
		req.Actor = personActor()
	}
	return h.trusted.DeletePreview(context.Background(), req)
}

// previewLinked finds the linked entry of memoryID with the given link.
func previewLinked(res DeletePreviewResult, memoryID domain.ID, link DeleteLink) (LinkedMemory, bool) {
	for _, entry := range res.Linked {
		if entry.MemoryID == memoryID && entry.Link == link {
			return entry, true
		}
	}
	return LinkedMemory{}, false
}

// T169 (§14): delete_preview is read-only and returns what is lost and what is
// kept, the counts, the linked memories (candidate, contradicting memory) with
// their content, a state mark, and it changes no row of the database.
func TestT169DeletePreviewShowsWhatIsLostAndLinked(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "a", "Decidimos usar SQLite como motor.", folder)

	// An agent supersedes the confirmed decision with new content: the
	// candidate memory is left in pending_approval pointing at the decision.
	req := supersedeNewContent("t169-supersede", confirmed.MemoryID, 1,
		"Decidimos usar PostgreSQL como motor.")
	req.MemoryType = domain.MemoryTypeDecision
	candidate, err := h.agentSupersede(t, req)
	if err != nil {
		t.Fatalf("Supersede = %v", err)
	}
	if candidate.MemoryID.IsEmpty() {
		t.Fatal("Supersede returned no candidate memory id")
	}

	// A second memory in the same project linked with contradicts.
	other := h.saveSearch(t, "t169-other", "El motor de base de datos no es SQLite.", folder)
	if _, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t169-link",
		FromMemoryID:   confirmed.MemoryID,
		ToMemoryID:     other.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "la otra memoria contradice la decision",
	}); err != nil {
		t.Fatalf("Link = %v", err)
	}

	before := fullStoreCounts(t, h.dbPath)
	res, err := h.trustedDeletePreview(t, DeletePreviewRequest{MemoryID: confirmed.MemoryID})
	if err != nil {
		t.Fatalf("DeletePreview = %v", err)
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("delete_preview wrote to the store: %v -> %v", before, after)
	}

	// What is lost: the current content and the row facts.
	got := h.get(t, confirmed.MemoryID)
	if res.MemoryID != confirmed.MemoryID {
		t.Errorf("MemoryID = %q, want %q", res.MemoryID, confirmed.MemoryID)
	}
	if res.CurrentVersion != 1 {
		t.Errorf("CurrentVersion = %d, want 1", res.CurrentVersion)
	}
	if res.Content != "Decidimos usar SQLite como motor." || res.Content != got.Content {
		t.Errorf("Content = %q, want the current content %q", res.Content, got.Content)
	}
	if res.MemoryType != domain.MemoryTypeDecision {
		t.Errorf("MemoryType = %q, want decision", res.MemoryType)
	}
	if res.Status != got.Status {
		t.Errorf("Status = %q, want %q", res.Status, got.Status)
	}
	if res.Scope != domain.ScopeProject {
		t.Errorf("Scope = %q, want project", res.Scope)
	}

	// Counts: one version, no evidence, one relation (contradicts), two open
	// cases (the replacement proposal and the contradiction case) and one
	// closed case (the confirmed approval case).
	if res.VersionCount != 1 {
		t.Errorf("VersionCount = %d, want 1", res.VersionCount)
	}
	if res.EvidenceCount != 0 {
		t.Errorf("EvidenceCount = %d, want 0", res.EvidenceCount)
	}
	if res.RelationCount != 1 {
		t.Errorf("RelationCount = %d, want 1", res.RelationCount)
	}
	if res.OpenCaseCount != 2 {
		t.Errorf("OpenCaseCount = %d, want 2", res.OpenCaseCount)
	}
	if res.ClosedCaseCount != 1 {
		t.Errorf("ClosedCaseCount = %d, want 1 (the confirmed approval case)", res.ClosedCaseCount)
	}

	// Linked memories carry their content: the candidate and the contradicting
	// memory, each with its link kind.
	entry, ok := previewLinked(res, candidate.MemoryID, DeleteLinkCandidate)
	if !ok {
		t.Fatalf("Linked = %+v, want the candidate %q with link candidate", res.Linked, candidate.MemoryID)
	}
	if entry.Content != "Decidimos usar PostgreSQL como motor." {
		t.Errorf("candidate Content = %q, want the proposed content", entry.Content)
	}
	if entry.Status != domain.StatusActive || entry.ProposalState != domain.ProposalPendingApproval {
		t.Errorf("candidate entry = %+v, want active pending_approval", entry)
	}
	entry, ok = previewLinked(res, other.MemoryID, DeleteLinkContradiction)
	if !ok {
		t.Fatalf("Linked = %+v, want the contradicting memory %q with link contradiction", res.Linked, other.MemoryID)
	}
	if entry.Content != "El motor de base de datos no es SQLite." {
		t.Errorf("contradicting Content = %q, want the other memory content", entry.Content)
	}
	if entry.ProposalState != domain.ProposalNone {
		t.Errorf("contradicting ProposalState = %q, want none", entry.ProposalState)
	}
	if res.HiddenLinked != 0 {
		t.Errorf("HiddenLinked = %d, want 0", res.HiddenLinked)
	}

	// A state mark, hex sha256 of canonical JSON, never empty and never stored.
	if res.StateMark == "" {
		t.Fatal("StateMark is empty")
	}
	if len(res.StateMark) != 64 || strings.Trim(res.StateMark, "0123456789abcdef") != "" {
		t.Errorf("StateMark = %q, want lowercase hex sha256", res.StateMark)
	}
}

// D-E5-14, T38c: an agent, and a person through the agent entry, get
// forbidden on memory_id before any other validation, even with an empty actor
// and an empty memory id; nothing is written.
func TestDeletePreviewForbiddenForAgentEntryBeforeValidation(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "t38c", "Decidimos usar SQLite como motor.", folder)
	before := fullStoreCounts(t, h.dbPath)

	// Agent entry with the real agent actor, an empty actor, and a person actor.
	for _, actor := range []domain.Actor{agentActor(), {}, personActor()} {
		_, err := h.agent.DeletePreview(context.Background(), DeletePreviewRequest{
			Actor: actor, MemoryID: confirmed.MemoryID,
		})
		requireCode(t, err, domain.CodeForbidden, "memory_id")
	}
	// The agent entry refuses before validating even an empty id.
	_, err := h.agent.DeletePreview(context.Background(), DeletePreviewRequest{Actor: agentActor()})
	requireCode(t, err, domain.CodeForbidden, "memory_id")

	// A person through the trusted entry is validated as usual.
	_, err = h.trustedDeletePreview(t, DeletePreviewRequest{Actor: personActor()})
	requireCode(t, err, domain.CodeInvalidInput, "memory_id")

	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("refused delete_preview wrote to the store: %v -> %v", before, after)
	}
}

// T169, S4: an unknown memory id is not_found on memory_id.
func TestDeletePreviewUnknownMemoryIsNotFound(t *testing.T) {
	h := newT5(t)
	_, err := h.trustedDeletePreview(t, DeletePreviewRequest{MemoryID: "no-such-memory"})
	requireCode(t, err, domain.CodeNotFound, "memory_id")
}

// S2, D-E5-6: adding evidence, opening a case, adding a relation, a new
// candidate or a naming case each change the state mark; nothing changed gives
// the same mark.
func TestDeletePreviewStateMarkChangesWithEveryLinkedInput(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "t169-mark", "Decidimos usar SQLite como motor.", folder)

	mark := func(t *testing.T) string {
		t.Helper()
		res, err := h.trustedDeletePreview(t, DeletePreviewRequest{MemoryID: confirmed.MemoryID})
		if err != nil {
			t.Fatalf("DeletePreview = %v", err)
		}
		return res.StateMark
	}

	base := mark(t)
	if again := mark(t); again != base {
		t.Fatalf("StateMark changed with nothing changed: %q -> %q", base, again)
	}

	// Adding evidence changes the mark.
	if _, err := h.trustedUpdate(t, UpdateRequest{
		IdempotencyKey:  "t169-mark-evidence",
		MemoryID:        confirmed.MemoryID,
		ExpectedVersion: 1,
		Evidence:        []EvidenceInput{reportEvidence("informe adicional de la persona")},
	}); err != nil {
		t.Fatalf("trusted Update(evidence) = %v", err)
	}
	afterEvidence := mark(t)
	if afterEvidence == base {
		t.Error("adding evidence did not change the state mark")
	}
	base = afterEvidence

	// Opening a case changes the mark.
	contradicting := h.saveSearch(t, "t169-mark-other", "El motor de base de datos no es SQLite.", folder)
	if _, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t169-mark-contradiction",
		FromMemoryID:   confirmed.MemoryID,
		ToMemoryID:     contradicting.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "se contradicen",
	}); err != nil {
		t.Fatalf("Link(contradicts) = %v", err)
	}
	afterCase := mark(t)
	if afterCase == base {
		t.Error("opening a case did not change the state mark")
	}
	base = afterCase

	// Adding a relation changes the mark.
	related := h.saveSearch(t, "t169-mark-related", "El motor de base de datos esta documentado.", folder)
	if _, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t169-mark-relates",
		FromMemoryID:   confirmed.MemoryID,
		ToMemoryID:     related.MemoryID,
		RelationType:   domain.RelationTypeRelatesTo,
	}); err != nil {
		t.Fatalf("Link(relates_to) = %v", err)
	}
	afterRelation := mark(t)
	if afterRelation == base {
		t.Error("adding a relation did not change the state mark")
	}
	base = afterRelation

	// A new candidate changes the mark.
	req := supersedeNewContent("t169-mark-candidate", confirmed.MemoryID, 1,
		"Decidimos usar PostgreSQL como motor.")
	req.MemoryType = domain.MemoryTypeDecision
	if _, err := h.agentSupersede(t, req); err != nil {
		t.Fatalf("Supersede(candidate) = %v", err)
	}
	afterCandidate := mark(t)
	if afterCandidate == base {
		t.Error("a new candidate did not change the state mark")
	}
	base = afterCandidate

	// A naming case (an open replacement case naming the memory) changes the
	// mark; it is seeded directly because no use case of this slice opens one.
	caseID := h.deps.IDs.NewID()
	record := port.CaseRecord{
		ID:                  caseID,
		Version:             1,
		Actor:               agentActor(),
		CreatedAt:           time.Now().UTC(),
		Kind:                domain.CaseKindApproval,
		CauseCode:           domain.CaseCauseConfirmedDecisionChange,
		ProjectID:           confirmed.ProjectID,
		MemoryID:            related.MemoryID,
		ProposedFields:      []string{"replacement"},
		ProposedChange:      encodeReplacementProposal(confirmed.MemoryID, 1),
		ProposedForMemoryID: related.MemoryID,
		ProposedForVersion:  1,
		Status:              domain.CaseStatusOpen,
	}
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, record)
	}); err != nil {
		t.Fatalf("seed naming case: %v", err)
	}
	afterNaming := mark(t)
	if afterNaming == base {
		t.Error("a naming case did not change the state mark")
	}

	// The mark is not stored: nothing in the preview persists it.
	before := fullStoreCounts(t, h.dbPath)
	if _, err := h.trustedDeletePreview(t, DeletePreviewRequest{MemoryID: confirmed.MemoryID}); err != nil {
		t.Fatalf("DeletePreview = %v", err)
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("delete_preview wrote to the store: %v -> %v", before, after)
	}
}

// S2, D-E5-3: a linked memory of another project is hidden when the memory is
// global, counted in HiddenLinked and never listed.
func TestDeletePreviewHidesLinkedMemoryOfAnotherProject(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	global := h.saveGlobalConfirmedDecision(t, "t169-global", "Decidimos usar SQLite en todos los proyectos.")

	// A memory of the project linked to the global memory with relates_to: the
	// global memory is visible from the project, so the relation can be made.
	other := h.saveSearch(t, "t169-other-project", "El motor de base de datos del proyecto.", folder)
	if _, err := h.trustedLink(t, LinkRequest{
		IdempotencyKey: "t169-global-link",
		FromMemoryID:   global.MemoryID,
		ToMemoryID:     other.MemoryID,
		RelationType:   domain.RelationTypeRelatesTo,
	}); err != nil {
		t.Fatalf("Link = %v", err)
	}

	res, err := h.trustedDeletePreview(t, DeletePreviewRequest{MemoryID: global.MemoryID})
	if err != nil {
		t.Fatalf("DeletePreview = %v", err)
	}
	if len(res.Linked) != 0 {
		t.Errorf("Linked = %+v, want no linked memory of another project listed", res.Linked)
	}
	if res.HiddenLinked != 1 {
		t.Errorf("HiddenLinked = %d, want 1", res.HiddenLinked)
	}
	if res.RelationCount != 1 {
		t.Errorf("RelationCount = %d, want 1", res.RelationCount)
	}
}

// S2: the linked list has one entry per (memory, link), no duplicates, ordered
// by link then id; a memory linked twice appears once per link kind.
func TestDeletePreviewLinkedOrderedAndUnique(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "t169-order", "Decidimos usar SQLite como motor.", folder)
	first := h.saveSearch(t, "t169-order-a", "El motor de base de datos usa indices.", folder)
	second := h.saveSearch(t, "t169-order-b", "El motor de base de datos es PostgreSQL.", folder)

	if _, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t169-order-rel-1",
		FromMemoryID:   confirmed.MemoryID,
		ToMemoryID:     second.MemoryID,
		RelationType:   domain.RelationTypeRelatesTo,
	}); err != nil {
		t.Fatalf("Link relates_to = %v", err)
	}
	if _, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "t169-order-rel-2",
		FromMemoryID:   confirmed.MemoryID,
		ToMemoryID:     first.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "se contradicen",
	}); err != nil {
		t.Fatalf("Link contradicts = %v", err)
	}

	res, err := h.trustedDeletePreview(t, DeletePreviewRequest{MemoryID: confirmed.MemoryID})
	if err != nil {
		t.Fatalf("DeletePreview = %v", err)
	}
	if len(res.Linked) != 2 {
		t.Fatalf("Linked = %+v, want exactly 2 entries", res.Linked)
	}
	if res.Linked[0].Link != DeleteLinkContradiction || res.Linked[0].MemoryID != first.MemoryID {
		t.Errorf("Linked[0] = %+v, want contradiction then %q", res.Linked[0], first.MemoryID)
	}
	if res.Linked[1].Link != DeleteLinkRelated || res.Linked[1].MemoryID != second.MemoryID {
		t.Errorf("Linked[1] = %+v, want related then %q", res.Linked[1], second.MemoryID)
	}
}

// The result shape is part of the contract: the fields of DeletePreviewResult
// and LinkedMemory exist with the expected types.
func TestDeletePreviewResultShape(t *testing.T) {
	typ := reflect.TypeOf(DeletePreviewResult{})
	for _, name := range []string{
		"MemoryID", "CurrentVersion", "Content", "MemoryType", "Status", "Scope",
		"VersionCount", "EvidenceCount", "RelationCount", "OpenCaseCount",
		"ClosedCaseCount", "Linked", "HiddenLinked", "StateMark",
	} {
		if _, ok := typ.FieldByName(name); !ok {
			t.Errorf("DeletePreviewResult has no field %s", name)
		}
	}
	linked := reflect.TypeOf(LinkedMemory{})
	for _, name := range []string{"MemoryID", "Link", "Content", "Status", "ProposalState"} {
		if _, ok := linked.FieldByName(name); !ok {
			t.Errorf("LinkedMemory has no field %s", name)
		}
	}
	for link, want := range map[DeleteLink]string{
		DeleteLinkReplaced:      "replaced",
		DeleteLinkReplacement:   "replacement",
		DeleteLinkCandidate:     "candidate",
		DeleteLinkProposedFor:   "proposed_for",
		DeleteLinkContradiction: "contradiction",
		DeleteLinkRelated:       "related",
	} {
		if string(link) != want {
			t.Errorf("DeleteLink value = %q, want %q", link, want)
		}
	}
}
