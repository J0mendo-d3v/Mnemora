package domain

import "testing"

// The vocabulary of pending cases, relations and evidence origins from §3 and
// §6, kept so a literal cannot drift from the specification and an unknown
// value cannot slip in.
func TestCaseAndRelationVocabularyLiterals(t *testing.T) {
	t.Run("case kinds", func(t *testing.T) {
		want := map[CaseKind]string{
			CaseKindApproval:      "approval",
			CaseKindContradiction: "contradiction",
			CaseKindMechanical:    "mechanical",
			CaseKindSuccession:    "succession",
		}
		for v, lit := range want {
			if string(v) != lit {
				t.Errorf("case kind = %q, want %q", v, lit)
			}
			if !v.Valid() {
				t.Errorf("case kind %q rejected by Valid", v)
			}
		}
		if CaseKind("bogus").Valid() {
			t.Error("unknown case kind accepted")
		}
	})
	t.Run("case causes", func(t *testing.T) {
		want := map[CaseCause]string{
			CaseCauseDuplicate:               "duplicate",
			CaseCauseBrokenReference:         "broken_reference",
			CaseCauseEntityMissing:           "entity_missing",
			CaseCauseIncompleteMemory:        "incomplete_memory",
			CaseCauseUnconfirmedDecision:     "unconfirmed_decision",
			CaseCauseConfirmedDecisionChange: "confirmed_decision_change",
			CaseCauseGlobalScope:             "global_scope",
			CaseCauseVoluntaryProposal:       "voluntary_proposal",
			CaseCauseDeletionSuccession:      "deletion_succession",
			CaseCauseContradiction:           "contradiction",
		}
		for v, lit := range want {
			if string(v) != lit {
				t.Errorf("case cause = %q, want %q", v, lit)
			}
			if !v.Valid() {
				t.Errorf("case cause %q rejected by Valid", v)
			}
		}
		if CaseCause("bogus").Valid() {
			t.Error("unknown case cause accepted")
		}
	})
	t.Run("case statuses", func(t *testing.T) {
		want := map[CaseStatus]string{
			CaseStatusOpen:   "open",
			CaseStatusClosed: "closed",
		}
		for v, lit := range want {
			if string(v) != lit {
				t.Errorf("case status = %q, want %q", v, lit)
			}
			if !v.Valid() {
				t.Errorf("case status %q rejected by Valid", v)
			}
		}
		if CaseStatus("bogus").Valid() {
			t.Error("unknown case status accepted")
		}
	})
	t.Run("case resolutions", func(t *testing.T) {
		want := map[CaseResolution]string{
			CaseResolutionCauseGone:     "cause_gone",
			CaseResolutionMemoryDeleted: "memory_deleted",
			CaseResolutionApproved:      "approved",
			CaseResolutionRejected:      "rejected",
			CaseResolutionDissolved:     "dissolved",
			CaseResolutionReplaced:      "replaced",
			CaseResolutionCorrected:     "corrected",
		}
		for v, lit := range want {
			if string(v) != lit {
				t.Errorf("case resolution = %q, want %q", v, lit)
			}
			if !v.Valid() {
				t.Errorf("case resolution %q rejected by Valid", v)
			}
		}
		if CaseResolution("bogus").Valid() {
			t.Error("unknown case resolution accepted")
		}
	})
	t.Run("relation types", func(t *testing.T) {
		want := map[RelationType]string{
			RelationTypeSupersedes:  "supersedes",
			RelationTypeRelatesTo:   "relates_to",
			RelationTypeContradicts: "contradicts",
		}
		for v, lit := range want {
			if string(v) != lit {
				t.Errorf("relation type = %q, want %q", v, lit)
			}
			if !v.Valid() {
				t.Errorf("relation type %q rejected by Valid", v)
			}
		}
		if RelationType("bogus").Valid() {
			t.Error("unknown relation type accepted")
		}
	})
	t.Run("evidence origins", func(t *testing.T) {
		want := map[EvidenceOrigin]string{
			EvidenceOriginTrustedClient: "trusted_client",
			EvidenceOriginAgent:         "agent",
		}
		for v, lit := range want {
			if string(v) != lit {
				t.Errorf("evidence origin = %q, want %q", v, lit)
			}
			if !v.Valid() {
				t.Errorf("evidence origin %q rejected by Valid", v)
			}
		}
		if EvidenceOrigin("bogus").Valid() {
			t.Error("unknown evidence origin accepted")
		}
		if EvidenceOrigin("core").Valid() {
			t.Error("core accepted as an evidence origin")
		}
	})
}

// A cause belongs to exactly one case kind, and so does a resolution (§3).
func TestCaseCauseAndResolutionBelongToTheirKind(t *testing.T) {
	causes := []struct {
		cause CaseCause
		kind  CaseKind
	}{
		{CaseCauseDuplicate, CaseKindMechanical},
		{CaseCauseBrokenReference, CaseKindMechanical},
		{CaseCauseEntityMissing, CaseKindMechanical},
		{CaseCauseIncompleteMemory, CaseKindMechanical},
		{CaseCauseUnconfirmedDecision, CaseKindApproval},
		{CaseCauseConfirmedDecisionChange, CaseKindApproval},
		{CaseCauseGlobalScope, CaseKindApproval},
		{CaseCauseVoluntaryProposal, CaseKindApproval},
		{CaseCauseDeletionSuccession, CaseKindSuccession},
		{CaseCauseContradiction, CaseKindContradiction},
	}
	for _, tc := range causes {
		if !tc.cause.ValidFor(tc.kind) {
			t.Errorf("cause %q rejected for kind %q", tc.cause, tc.kind)
		}
		for kind := range map[CaseKind]bool{
			CaseKindApproval: true, CaseKindContradiction: true,
			CaseKindMechanical: true, CaseKindSuccession: true,
		} {
			if kind != tc.kind && tc.cause.ValidFor(kind) {
				t.Errorf("cause %q accepted for kind %q", tc.cause, kind)
			}
		}
	}

	resolutions := []struct {
		resolution CaseResolution
		kinds      []CaseKind
	}{
		{CaseResolutionCauseGone, []CaseKind{CaseKindMechanical, CaseKindApproval}},
		{CaseResolutionMemoryDeleted, []CaseKind{CaseKindMechanical, CaseKindApproval, CaseKindSuccession, CaseKindContradiction}},
		{CaseResolutionApproved, []CaseKind{CaseKindApproval, CaseKindSuccession}},
		{CaseResolutionRejected, []CaseKind{CaseKindApproval, CaseKindSuccession}},
		{CaseResolutionDissolved, []CaseKind{CaseKindContradiction}},
		{CaseResolutionReplaced, []CaseKind{CaseKindContradiction}},
		{CaseResolutionCorrected, []CaseKind{CaseKindContradiction}},
	}
	allKinds := []CaseKind{CaseKindApproval, CaseKindContradiction, CaseKindMechanical, CaseKindSuccession}
	for _, tc := range resolutions {
		for _, kind := range allKinds {
			want := false
			for _, allowed := range tc.kinds {
				if kind == allowed {
					want = true
				}
			}
			if got := tc.resolution.ValidFor(kind); got != want {
				t.Errorf("resolution %q for kind %q = %v, want %v", tc.resolution, kind, got, want)
			}
		}
	}
}

// The origin a core assigns depends on the evidence kind (§6, D-E3-4).
func TestEvidenceKindOriginPairs(t *testing.T) {
	cases := []struct {
		kind   EvidenceKind
		origin EvidenceOrigin
		want   bool
	}{
		{EvidenceCommandResult, EvidenceOriginTrustedClient, true},
		{EvidenceCommandResult, EvidenceOriginAgent, false},
		{EvidenceFileExcerpt, EvidenceOriginTrustedClient, true},
		{EvidenceFileExcerpt, EvidenceOriginAgent, true},
		{EvidenceURL, EvidenceOriginTrustedClient, true},
		{EvidenceURL, EvidenceOriginAgent, true},
		{EvidenceReport, EvidenceOriginAgent, true},
		// D-E3-4: the original message or choice backing a cited memory is
		// stored as report evidence with origin trusted_client.
		{EvidenceReport, EvidenceOriginTrustedClient, true},
		{EvidenceUncapturedCommand, EvidenceOriginAgent, true},
		{EvidenceUncapturedCommand, EvidenceOriginTrustedClient, false},
	}
	for _, tc := range cases {
		if got := tc.kind.AllowsOrigin(tc.origin); got != tc.want {
			t.Errorf("kind %q allows origin %q = %v, want %v", tc.kind, tc.origin, got, tc.want)
		}
	}
	if EvidenceKind("bogus").AllowsOrigin(EvidenceOriginAgent) {
		t.Error("unknown evidence kind accepted an origin")
	}
}
