package app

import (
	"context"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// steppingClock returns the given instants one after another, repeating the
// last one, so a test can tell two clock reads apart.
type steppingClock struct {
	instants []time.Time
	calls    int
}

func (c *steppingClock) Now() time.Time {
	if c.calls < len(c.instants) {
		now := c.instants[c.calls]
		c.calls++
		return now
	}
	return c.instants[len(c.instants)-1]
}

// E4T5 review notice: rejecting a replacement proposal must record the
// transaction's own instant (the one resolve also puts in resolved_at), not a
// fresh clock read, so the case and the candidate never disagree on the date.
func TestE4RejectReplacementProposalUsesResolveInstant(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	confirmed := h.confirmedDecision(t, "reject-now", "Decidimos usar SQLite como motor.", folder)
	proposalReq := supersedeNewContent("reject-now-propose",
		confirmed.MemoryID, 1, "Decidimos usar PostgreSQL como motor.")
	proposalReq.MemoryType = domain.MemoryTypeDecision
	proposal, err := h.agentSupersede(t, proposalReq)
	if err != nil {
		t.Fatalf("propose replacement = %v", err)
	}

	first := time.Date(2030, 5, 1, 10, 0, 0, 0, time.UTC)
	second := first.Add(30 * time.Second)
	clock := &steppingClock{instants: []time.Time{first, second, second, second}}
	deps := h.deps
	deps.Clock = clock
	trusted := NewTrustedClientEntry(deps)

	res, err := trusted.Resolve(context.Background(), ResolveRequest{
		Actor:            personActor(),
		IdempotencyKey:   "reject-now-resolve",
		CaseID:           proposal.PendingCaseID,
		Resolution:       domain.CaseResolutionRejected,
		ResolutionReason: "la persona rechaza el reemplazo",
	})
	if err != nil {
		t.Fatalf("Resolve rejected = %v", err)
	}
	if !res.ResolvedAt.Equal(first) {
		t.Fatalf("ResolvedAt = %v, want the transaction instant %v", res.ResolvedAt, first)
	}
	candidate := h.get(t, proposal.MemoryID)
	if !candidate.UpdatedAt.Equal(first) {
		t.Errorf("rejected candidate UpdatedAt = %v, want the same transaction instant %v",
			candidate.UpdatedAt, first)
	}
	if candidate.ProposalState != domain.ProposalRejected ||
		candidate.DecisionConfirmation != domain.DecisionDeclined {
		t.Errorf("candidate = state %q confirmation %q, want rejected/declined",
			candidate.ProposalState, candidate.DecisionConfirmation)
	}
}

// E4T5 review notice: a proposed_fields entry outside the allowed set, a
// duplicated entry or one missing from the proposed_change payload is
// refused with invalid_input naming proposed_fields or proposed_change, nothing
// is written and the case stays open.
func TestE4ProposedFieldsValidationRefusesInvalidCases(t *testing.T) {
	cases := []struct {
		name   string
		fields []string
		change string
		field  string
	}{
		{
			name:   "field outside the allowed set",
			fields: []string{"memory_type", "replacement"},
			change: `{"memory_type":"semantic","replacement":"x"}`,
			field:  "proposed_fields",
		},
		{
			name:   "duplicated field entry",
			fields: []string{"content", "content"},
			change: `{"content":"Decidimos usar MariaDB como motor."}`,
			field:  "proposed_fields",
		},
		{
			name:   "field missing from payload",
			fields: []string{"content", "source"},
			change: `{"content":"Decidimos usar MariaDB como motor."}`,
			field:  "proposed_change",
		},
		{
			name:   "empty proposed_fields",
			fields: nil,
			change: `{"content":"Decidimos usar MariaDB como motor."}`,
			field:  "proposed_fields",
		},
	}
	for _, tc := range cases {
		tc := tc
		t.Run(tc.name, func(t *testing.T) {
			h := newT5(t)
			folder := h.folder(t, "notes")
			confirmed := h.confirmedDecision(t, "fields-"+tc.field, "Decidimos usar SQLite como motor.", folder)
			caseID := h.deps.IDs.NewID()
			now := time.Now().UTC()
			if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
				return tx.InsertCase(ctx, port.CaseRecord{
					ID:                  caseID,
					Version:             1,
					Actor:               agentActor(),
					CreatedAt:           now,
					Kind:                domain.CaseKindApproval,
					CauseCode:           domain.CaseCauseConfirmedDecisionChange,
					ProjectID:           confirmed.ProjectID,
					MemoryID:            confirmed.MemoryID,
					ProposedChange:      tc.change,
					ProposedFields:      tc.fields,
					ProposedForMemoryID: confirmed.MemoryID,
					ProposedForVersion:  1,
					Status:              domain.CaseStatusOpen,
				})
			}); err != nil {
				t.Fatalf("seed case: %v", err)
			}
			before := fullStoreCounts(t, h.dbPath)
			_, err := h.trustedResolve(t, ResolveRequest{
				IdempotencyKey:   "fields-approve-" + tc.name,
				CaseID:           caseID,
				Resolution:       domain.CaseResolutionApproved,
				ResolutionReason: "la persona aprueba",
				ExpectedVersion:  1,
			})
			requireCode(t, err, domain.CodeInvalidInput, tc.field)
			if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
				t.Errorf("refused approval changed the store: %v -> %v", before, after)
			}
			got := h.get(t, confirmed.MemoryID)
			if got.Version != 1 || got.Content != "Decidimos usar SQLite como motor." {
				t.Errorf("confirmed memory changed by refused approval: %+v", got)
			}
			if len(got.OpenCases) != 1 || got.OpenCases[0].CaseID != caseID {
				t.Errorf("OpenCases = %+v, want the case %q still open", got.OpenCases, caseID)
			}
		})
	}
}
