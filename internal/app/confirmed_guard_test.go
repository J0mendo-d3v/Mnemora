package app

import (
	"context"
	"reflect"
	"sort"
	"strings"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// protectedSnapshot is every fact of a confirmed decision that no operation of
// an agent may change (§5, T166): the memory row, its current version, its
// content, its confirmation, its validity and its entities. Only proposals,
// evidence, relations and cases may be added around it.
type protectedSnapshot struct {
	Version              int
	VersionID            domain.ID
	Content              string
	Source               string
	RetrievalCue         string
	Relevance            string
	Confidence           *domain.Confidence
	EpistemicStatus      domain.EpistemicStatus
	MemoryType           domain.MemoryType
	Scope                domain.Scope
	ScopeComponent       string
	Status               domain.Status
	ProposalState        domain.ProposalState
	DecisionConfirmation domain.DecisionConfirmation
	ProvenanceLevel      domain.ProvenanceLevel
	Authority            domain.Authority
	ValidFrom            time.Time
	ValidUntil           *time.Time
	Entities             []string
	Versions             int
	HistoryContent       []string
	Confirmations        int
}

func protectedSnapshotOf(t *testing.T, h *t5, id domain.ID) protectedSnapshot {
	t.Helper()
	got := h.get(t, id)
	entities := make([]string, 0, len(got.Entities))
	for _, entity := range got.Entities {
		entities = append(entities, entity.Name()+":"+entity.Kind())
	}
	sort.Strings(entities)
	hist := h.history(t, id)
	contents := make([]string, 0, len(hist.Versions))
	for _, v := range hist.Versions {
		contents = append(contents, v.Content)
	}
	db := openRawDB(t, h.dbPath)
	var confirmations int
	if err := db.QueryRow("SELECT count(*) FROM user_confirmations WHERE memory_id = ?", string(id)).Scan(&confirmations); err != nil {
		t.Fatalf("count confirmations: %v", err)
	}
	return protectedSnapshot{
		Version:              got.Version,
		VersionID:            got.VersionID,
		Content:              got.Content,
		Source:               got.Source,
		RetrievalCue:         got.RetrievalCue,
		Relevance:            got.Relevance,
		Confidence:           got.Confidence,
		EpistemicStatus:      got.EpistemicStatus,
		MemoryType:           got.MemoryType,
		Scope:                got.Scope,
		ScopeComponent:       got.ScopeComponent,
		Status:               got.Status,
		ProposalState:        got.ProposalState,
		DecisionConfirmation: got.DecisionConfirmation,
		ProvenanceLevel:      got.ProvenanceLevel,
		Authority:            got.Authority,
		ValidFrom:            got.ValidFrom,
		ValidUntil:           got.ValidUntil,
		Entities:             entities,
		Versions:             len(hist.Versions),
		HistoryContent:       contents,
		Confirmations:        confirmations,
	}
}

// TestT166NoAgentOperationChangesAConfirmedDecision runs EVERY method an agent
// entry point offers, and every field of update, against a confirmed decision
// and requires that the decision row, its current version, content,
// confirmation, validity and entities stay unchanged (§5, T166). The methods
// are enumerated by reflection so a new method on AgentEntry without a case
// here fails the test.
func TestT166NoAgentOperationChangesAConfirmedDecision(t *testing.T) {
	entryType := reflect.TypeOf(&AgentEntry{})
	covered := map[string]bool{
		"Status": true, "Save": true, "Get": true, "Search": true, "History": true,
		"Update": true, "Pending": true, "Link": true, "Supersede": true,
		"Resolve": true, "Traverse": true, "DeletePreview": true, "Delete": true,
	}
	for i := 0; i < entryType.NumMethod(); i++ {
		name := entryType.Method(i).Name
		if !covered[name] {
			t.Errorf("AgentEntry.%s has no T166 case: every agent operation must be run against a confirmed decision", name)
		}
	}

	// Each operation runs on its own fresh store, so a proposal opened by one
	// case (proposal_exists) never hides the effect of another and every
	// operation is compared against the exact confirmed decision it received.
	type setup struct {
		h        *t5
		folder   string
		decision SaveResult
		other    SaveResult
		before   protectedSnapshot
	}
	fresh := func(t *testing.T) setup {
		t.Helper()
		h := newT5(t)
		folder := h.folder(t, "notes")
		decision := h.confirmedDecision(t, "t166-decision", "Decidimos usar SQLite como motor.", folder)
		other := h.saveSearch(t, "t166-other", "El motor de base de datos no es SQLite.", folder)
		return setup{h: h, folder: folder, decision: decision, other: other,
			before: protectedSnapshotOf(t, h, decision.MemoryID)}
	}

	type operation struct {
		name string
		run  func(t *testing.T, s setup)
	}
	var operations []operation
	add := func(name string, run func(t *testing.T, s setup)) {
		operations = append(operations, operation{name: name, run: run})
	}

	add("save duplicate", func(t *testing.T, s setup) {
		req := completeSave("t166-save-dup", s.before.Content, s.folder)
		req.MemoryType = domain.MemoryTypeDecision
		res, err := s.h.agentSave(t, req)
		if err != nil {
			t.Fatalf("Save(duplicate) = %v", err)
		}
		if res.DuplicateOf != s.decision.MemoryID {
			t.Errorf("Save(duplicate) DuplicateOf = %q, want %q", res.DuplicateOf, s.decision.MemoryID)
		}
	})
	add("save same topic_key", func(t *testing.T, s setup) {
		req := completeSave("t166-save-topic", "Otra memoria del mismo tema.", s.folder)
		req.TopicKey = "t166/tema"
		if _, err := s.h.agentSave(t, req); err != nil {
			t.Fatalf("Save(same topic) = %v", err)
		}
	})
	add("save with relationships", func(t *testing.T, s setup) {
		req := completeSave("t166-save-rel", "Memoria que enlaza con la decision.", s.folder)
		req.Relationships = []RelationshipInput{
			{Type: string(domain.RelationTypeRelatesTo), ToMemoryID: s.decision.MemoryID},
			{Type: string(domain.RelationTypeContradicts), ToMemoryID: s.decision.MemoryID, Reason: "la nueva contradice a la decision"},
		}
		if _, err := s.h.agentSave(t, req); err != nil {
			t.Fatalf("Save(relationships) = %v", err)
		}
	})

	// update: every field of UpdateRequest, alone and all versioned together.
	updateCases := []struct {
		name  string
		apply func(*UpdateRequest, setup)
	}{
		{"content", func(r *UpdateRequest, s setup) {
			r.Content = ptr("Decidimos usar PostgreSQL como motor.")
		}},
		{"source", func(r *UpdateRequest, s setup) { r.Source = ptr("otra fuente") }},
		{"memory_type", func(r *UpdateRequest, s setup) { r.MemoryType = ptr(domain.MemoryTypeSemantic) }},
		{"retrieval_cue", func(r *UpdateRequest, s setup) { r.RetrievalCue = ptr("otra pista") }},
		{"relevance", func(r *UpdateRequest, s setup) { r.Relevance = ptr("otra relevancia") }},
		{"epistemic_status", func(r *UpdateRequest, s setup) {
			r.EpistemicStatus = ptr(domain.EpistemicInference)
		}},
		{"provenance_level", func(r *UpdateRequest, s setup) {
			r.ProvenanceLevel = domain.ProvenanceDeclared
		}},
		{"confidence", func(r *UpdateRequest, s setup) {
			r.Confidence = ptr(domain.ConfidenceHigh)
		}},
		{"valid_from", func(r *UpdateRequest, s setup) {
			at := s.before.ValidFrom.Add(-time.Hour)
			r.ValidFrom = &at
		}},
		{"valid_until", func(r *UpdateRequest, s setup) {
			until := time.Now().UTC().Add(72 * time.Hour)
			r.ValidUntil = OptionalTime{Present: true, At: &until}
		}},
		{"scope_component", func(r *UpdateRequest, s setup) {
			r.ScopeComponent = ptr("otro/componente")
		}},
		{"entities", func(r *UpdateRequest, s setup) {
			entities := []EntityInput{{Name: "PostgreSQL", Kind: "technology"}}
			r.Entities = &entities
		}},
		{"scope global", func(r *UpdateRequest, s setup) {
			r.Scope = ptr(domain.ScopeGlobal)
		}},
		{"project_id", func(r *UpdateRequest, s setup) { r.ProjectID = s.decision.ProjectID }},
		{"topic_key", func(r *UpdateRequest, s setup) { r.TopicKey = ptr("t166/clave") }},
		{"authority", func(r *UpdateRequest, s setup) { r.Authority = "user_confirmed" }},
		{"code_state", func(r *UpdateRequest, s setup) { r.CodeState = []CodeStateInput{{FilePath: "dirty"}} }},
		{"evidence", func(r *UpdateRequest, s setup) {
			r.Evidence = []EvidenceInput{reportEvidence("informe que apoya la decision")}
		}},
		{"relationships", func(r *UpdateRequest, s setup) {
			r.Relationships = []RelationshipInput{
				{Type: string(domain.RelationTypeRelatesTo), ToMemoryID: s.other.MemoryID},
			}
		}},
		{"all versioned fields", func(r *UpdateRequest, s setup) {
			r.Content = ptr("Decidimos usar MariaDB como motor.")
			r.Source = ptr("fuente combinada")
			r.MemoryType = ptr(domain.MemoryTypeSemantic)
			r.RetrievalCue = ptr("pista combinada")
			r.Relevance = ptr("relevancia combinada")
			r.EpistemicStatus = ptr(domain.EpistemicInference)
			r.Confidence = ptr(domain.ConfidenceLow)
			at := s.before.ValidFrom.Add(-2 * time.Hour)
			r.ValidFrom = &at
			until := time.Now().UTC().Add(48 * time.Hour)
			r.ValidUntil = OptionalTime{Present: true, At: &until}
			r.ScopeComponent = ptr("componente/combinado")
			r.TopicKey = ptr("t166/combinado")
			entities := []EntityInput{{Name: "MariaDB", Kind: "technology"}}
			r.Entities = &entities
		}},
	}

	// Every field of UpdateRequest must have a case of its own (except the
	// four request metadata fields), so a new field cannot go uncovered.
	updateFieldToCase := map[string]string{
		"Content": "content", "Source": "source", "MemoryType": "memory_type",
		"RetrievalCue": "retrieval_cue", "Relevance": "relevance",
		"EpistemicStatus": "epistemic_status", "ProvenanceLevel": "provenance_level",
		"Confidence": "confidence", "ValidFrom": "valid_from", "ValidUntil": "valid_until",
		"ScopeComponent": "scope_component", "Entities": "entities", "Scope": "scope global",
		"ProjectID": "project_id", "TopicKey": "topic_key", "Authority": "authority",
		"CodeState": "code_state", "Evidence": "evidence", "Relationships": "relationships",
	}
	coveredUpdateFields := map[string]bool{}
	updateType := reflect.TypeOf(UpdateRequest{})
	for i := 0; i < updateType.NumField(); i++ {
		name := updateType.Field(i).Name
		if name == "Actor" || name == "IdempotencyKey" || name == "MemoryID" || name == "ExpectedVersion" {
			continue
		}
		label, ok := updateFieldToCase[name]
		if !ok {
			t.Errorf("UpdateRequest.%s has no T166 case: every update field must be run against a confirmed decision", name)
			continue
		}
		coveredUpdateFields[label] = true
	}
	for _, tc := range updateCases {
		if tc.name != "all versioned fields" && !coveredUpdateFields[tc.name] {
			t.Errorf("update case %q does not match any UpdateRequest field", tc.name)
		}
	}
	for _, tc := range updateCases {
		tc := tc
		label := tc.name
		add("update "+label, func(t *testing.T, s setup) {
			req := UpdateRequest{
				IdempotencyKey:  "t166-update-" + strings.ReplaceAll(label, " ", "-"),
				MemoryID:        s.decision.MemoryID,
				ExpectedVersion: s.before.Version,
			}
			tc.apply(&req, s)
			// Any answer is acceptable here (a proposal, a refusal or an
			// allowed evidence write); the guard is that the decision is intact.
			_, _ = s.h.agentUpdate(t, req)
		})
	}

	add("supersede new content", func(t *testing.T, s setup) {
		req := supersedeNewContent("t166-supersede-new", s.decision.MemoryID, s.before.Version,
			"Decidimos usar PostgreSQL como motor.")
		req.MemoryType = domain.MemoryTypeDecision
		res, err := s.h.agentSupersede(t, req)
		if err != nil {
			t.Fatalf("Supersede(new content) = %v", err)
		}
		if res.PendingCaseID.IsEmpty() {
			t.Errorf("Supersede(new content) PendingCaseID is empty, want the approval case")
		}
	})
	add("supersede existing memory", func(t *testing.T, s setup) {
		if _, err := s.h.agentSupersede(t, SupersedeRequest{
			IdempotencyKey:  "t166-supersede-existing",
			MemoryID:        s.decision.MemoryID,
			ExpectedVersion: s.before.Version,
			ReplacementID:   s.other.MemoryID,
		}); err != nil {
			t.Fatalf("Supersede(existing) = %v", err)
		}
	})

	add("link relates_to", func(t *testing.T, s setup) {
		if _, err := s.h.agentLink(t, LinkRequest{
			IdempotencyKey: "t166-link-relates",
			FromMemoryID:   s.decision.MemoryID,
			ToMemoryID:     s.other.MemoryID,
			RelationType:   domain.RelationTypeRelatesTo,
		}); err != nil {
			t.Fatalf("Link(relates_to) = %v", err)
		}
	})
	add("link contradicts", func(t *testing.T, s setup) {
		if _, err := s.h.agentLink(t, LinkRequest{
			IdempotencyKey: "t166-link-contradicts",
			FromMemoryID:   s.decision.MemoryID,
			ToMemoryID:     s.other.MemoryID,
			RelationType:   domain.RelationTypeContradicts,
			Reason:         "la decision y la otra memoria se contradicen",
		}); err != nil {
			t.Fatalf("Link(contradicts) = %v", err)
		}
	})

	// resolve: each case kind and each resolution an agent may send.
	resolveCases := []struct {
		name       string
		kind       domain.CaseKind
		cause      domain.CaseCause
		resolution domain.CaseResolution
	}{
		{"approval unconfirmed_decision approved", domain.CaseKindApproval, domain.CaseCauseUnconfirmedDecision, domain.CaseResolutionApproved},
		{"approval confirmed_decision_change rejected", domain.CaseKindApproval, domain.CaseCauseConfirmedDecisionChange, domain.CaseResolutionRejected},
		{"contradiction dissolved", domain.CaseKindContradiction, domain.CaseCauseContradiction, domain.CaseResolutionDissolved},
		{"contradiction replaced", domain.CaseKindContradiction, domain.CaseCauseContradiction, domain.CaseResolutionReplaced},
		{"contradiction corrected", domain.CaseKindContradiction, domain.CaseCauseContradiction, domain.CaseResolutionCorrected},
		{"contradiction memory_deleted", domain.CaseKindContradiction, domain.CaseCauseContradiction, domain.CaseResolutionMemoryDeleted},
		{"mechanical cause_gone", domain.CaseKindMechanical, domain.CaseCauseDuplicate, domain.CaseResolutionCauseGone},
		{"succession approved", domain.CaseKindSuccession, domain.CaseCauseDeletionSuccession, domain.CaseResolutionApproved},
	}
	for _, rc := range resolveCases {
		rc := rc
		label := rc.name
		add("resolve "+label, func(t *testing.T, s setup) {
			caseID := s.h.deps.IDs.NewID()
			record := port.CaseRecord{
				ID:        caseID,
				Version:   1,
				Actor:     agentActor(),
				CreatedAt: time.Now().UTC(),
				Kind:      rc.kind,
				CauseCode: rc.cause,
				ProjectID: s.decision.ProjectID,
				MemoryID:  s.decision.MemoryID,
				Status:    domain.CaseStatusOpen,
			}
			if rc.kind == domain.CaseKindContradiction {
				record.SecondMemoryID = s.other.MemoryID
				record.Reason = "se contradicen"
			}
			if rc.kind == domain.CaseKindMechanical && rc.cause == domain.CaseCauseDuplicate {
				record.SecondMemoryID = s.other.MemoryID
			}
			if rc.kind == domain.CaseKindApproval {
				record.ProposedForMemoryID = s.decision.MemoryID
				record.ProposedForVersion = s.before.Version
			}
			if err := s.h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
				return tx.InsertCase(ctx, record)
			}); err != nil {
				t.Fatalf("seed case %s: %v", label, err)
			}
			_, _ = s.h.agentResolve(t, ResolveRequest{
				IdempotencyKey:   "t166-resolve-" + strings.ReplaceAll(label, " ", "-"),
				CaseID:           caseID,
				Resolution:       rc.resolution,
				ResolutionReason: "intento del agente",
				ExpectedVersion:  s.before.Version,
			})
		})
	}

	// Read operations: status, search, get, history, pending, traverse.
	add("status", func(t *testing.T, s setup) {
		_, _ = s.h.agentStatus(t, StatusRequest{Path: s.folder})
	})
	add("search", func(t *testing.T, s setup) {
		_, _ = s.h.search(t, SearchRequest{Query: "motor", ProjectID: s.decision.ProjectID, IncludeProposals: true})
	})
	add("get", func(t *testing.T, s setup) {
		_ = s.h.get(t, s.decision.MemoryID)
	})
	add("history", func(t *testing.T, s setup) {
		_ = s.h.history(t, s.decision.MemoryID)
	})
	add("pending", func(t *testing.T, s setup) {
		_, _ = s.h.agentPending(t, PendingRequest{ProjectID: s.decision.ProjectID})
	})
	add("traverse", func(t *testing.T, s setup) {
		_, _ = s.h.agent.Traverse(context.Background(), TraverseRequest{
			Actor: agentActor(), MemoryID: s.decision.MemoryID, Depth: 1, Direction: "both",
		})
	})
	add("delete_preview", func(t *testing.T, s setup) {
		_, err := s.h.agent.DeletePreview(context.Background(), DeletePreviewRequest{
			Actor: agentActor(), MemoryID: s.decision.MemoryID,
		})
		requireCode(t, err, domain.CodeForbidden, "memory_id")
	})
	add("delete", func(t *testing.T, s setup) {
		_, err := s.h.agent.Delete(context.Background(), DeleteRequest{
			Actor: agentActor(), MemoryID: s.decision.MemoryID,
			ExpectedVersion: s.before.Version, StateMark: "x",
			ReasonCode: domain.ReasonOther, IdempotencyKey: "t166-delete",
		})
		requireCode(t, err, domain.CodeForbidden, "memory_id")
	})

	for _, op := range operations {
		op := op
		t.Run(op.name, func(t *testing.T) {
			s := fresh(t)
			op.run(t, s)
			after := protectedSnapshotOf(t, s.h, s.decision.MemoryID)
			if !reflect.DeepEqual(after, s.before) {
				t.Errorf("confirmed decision changed by %q:\n before %+v\n after  %+v", op.name, s.before, after)
			}
		})
	}
}
