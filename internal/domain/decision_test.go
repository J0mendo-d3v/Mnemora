package domain

import "testing"

func TestInitialDecisionConfirmation(t *testing.T) {
	cases := []struct {
		name string
		kind MemoryType
		want DecisionConfirmation
	}{
		{"decision starts pending", MemoryTypeDecision, DecisionPending},
		{"episodic is not applicable", MemoryTypeEpisodic, DecisionNotApplicable},
		{"semantic is not applicable", MemoryTypeSemantic, DecisionNotApplicable},
		{"procedural is not applicable", MemoryTypeProcedural, DecisionNotApplicable},
		{"state is not applicable", MemoryTypeState, DecisionNotApplicable},
		{"no memory type yet is not applicable", MemoryType(""), DecisionNotApplicable},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := InitialDecisionConfirmation(tc.kind); got != tc.want {
				t.Errorf("InitialDecisionConfirmation(%q) = %q, want %q", tc.kind, got, tc.want)
			}
		})
	}
}
