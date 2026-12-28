package domain

import (
	"reflect"
	"testing"
)

func TestCompletenessMissingFields(t *testing.T) {
	cases := []struct {
		name      string
		shape     func(*VersionInput)
		wantMiss  []string
		wantEmpty []string
		wantState Status
	}{
		{
			name:      "complete with no entities and no evidence",
			shape:     nil,
			wantMiss:  nil,
			wantEmpty: []string{"entities", "evidence"},
			wantState: StatusActive,
		},
		{
			name:      "missing memory_type alone",
			shape:     func(in *VersionInput) { in.MemoryType = "" },
			wantMiss:  []string{"memory_type"},
			wantEmpty: []string{"entities", "evidence"},
			wantState: StatusPreliminary,
		},
		{
			name:      "missing retrieval_cue alone",
			shape:     func(in *VersionInput) { in.RetrievalCue = "" },
			wantMiss:  []string{"retrieval_cue"},
			wantEmpty: []string{"entities", "evidence"},
			wantState: StatusPreliminary,
		},
		{
			name:      "missing epistemic_status alone",
			shape:     func(in *VersionInput) { in.EpistemicStatus = "" },
			wantMiss:  []string{"epistemic_status"},
			wantEmpty: []string{"entities", "evidence"},
			wantState: StatusPreliminary,
		},
		{
			name:      "missing relevance alone",
			shape:     func(in *VersionInput) { in.Relevance = "" },
			wantMiss:  []string{"relevance"},
			wantEmpty: []string{"entities", "evidence"},
			wantState: StatusPreliminary,
		},
		{
			name: "all four expected fields missing together",
			shape: func(in *VersionInput) {
				in.MemoryType = ""
				in.RetrievalCue = ""
				in.EpistemicStatus = ""
				in.Relevance = ""
			},
			wantMiss:  []string{"memory_type", "retrieval_cue", "epistemic_status", "relevance"},
			wantEmpty: []string{"entities", "evidence"},
			wantState: StatusPreliminary,
		},
		{
			name: "whitespace-only values count as absent",
			shape: func(in *VersionInput) {
				in.RetrievalCue = "   "
				in.Relevance = "\t\n"
				in.MemoryType = "  "
				in.EpistemicStatus = " \t "
			},
			wantMiss:  []string{"memory_type", "retrieval_cue", "epistemic_status", "relevance"},
			wantEmpty: []string{"entities", "evidence"},
			wantState: StatusPreliminary,
		},
		{
			name:      "confidence is not an expected field",
			shape:     func(in *VersionInput) { in.Confidence = nil },
			wantMiss:  nil,
			wantEmpty: []string{"entities", "evidence"},
			wantState: StatusActive,
		},
		{
			name: "entities present and evidence empty",
			shape: func(in *VersionInput) {
				in.Entities = []Entity{mustEntity(t, "Motor", "component", ScopeProject)}
			},
			wantMiss:  nil,
			wantEmpty: []string{"evidence"},
			wantState: StatusActive,
		},
		{
			name: "entities empty and evidence present",
			shape: func(in *VersionInput) {
				in.Evidence = []Evidence{mustEvidence(t, "evidence-1", EvidenceCommandResult)}
			},
			wantMiss:  nil,
			wantEmpty: []string{"entities"},
			wantState: StatusActive,
		},
		{
			name: "both entities and evidence present",
			shape: func(in *VersionInput) {
				in.Entities = []Entity{mustEntity(t, "Motor", "component", ScopeProject)}
				in.Evidence = []Evidence{mustEvidence(t, "evidence-1", EvidenceCommandResult)}
			},
			wantMiss:  nil,
			wantEmpty: nil,
			wantState: StatusActive,
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			v := validVersion(tc.shape)
			got := EvaluateCompleteness(v)
			if !reflect.DeepEqual(got.MissingFields, tc.wantMiss) {
				t.Errorf("MissingFields = %#v, want %#v", got.MissingFields, tc.wantMiss)
			}
			if !reflect.DeepEqual(got.EmptyFields, tc.wantEmpty) {
				t.Errorf("EmptyFields = %#v, want %#v", got.EmptyFields, tc.wantEmpty)
			}
			if got.Status != tc.wantState {
				t.Errorf("Status = %q, want %q", got.Status, tc.wantState)
			}
		})
	}
}

func TestCompletenessResultSlicesAreIndependent(t *testing.T) {
	v := validVersion(func(in *VersionInput) { in.RetrievalCue = "" })
	got := EvaluateCompleteness(v)
	got.MissingFields[0] = "mutated"
	again := EvaluateCompleteness(v)
	if again.MissingFields[0] != "retrieval_cue" {
		t.Errorf("result slices share state: %q", again.MissingFields[0])
	}
}
