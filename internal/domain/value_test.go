package domain

import (
	"errors"
	"testing"
)

// The vocabulary of the specification, kept so a literal cannot drift from
// the document and an unknown value cannot slip in.
func TestVocabularyLiteralsOfTheSpecification(t *testing.T) {
	t.Run("memory types", func(t *testing.T) {
		want := map[MemoryType]string{
			MemoryTypeEpisodic:   "episodic",
			MemoryTypeSemantic:   "semantic",
			MemoryTypeProcedural: "procedural",
			MemoryTypeDecision:   "decision",
			MemoryTypeState:      "state",
		}
		for v, lit := range want {
			if string(v) != lit {
				t.Errorf("memory type = %q, want %q", v, lit)
			}
		}
	})
	t.Run("statuses", func(t *testing.T) {
		want := map[Status]string{
			StatusPreliminary: "preliminary",
			StatusActive:      "active",
			StatusSuperseded:  "superseded",
			StatusExpired:     "expired",
		}
		for v, lit := range want {
			if string(v) != lit {
				t.Errorf("status = %q, want %q", v, lit)
			}
		}
	})
	t.Run("epistemic statuses", func(t *testing.T) {
		want := map[EpistemicStatus]string{
			EpistemicVerifiedFact:   "verified_fact",
			EpistemicObservation:    "observation",
			EpistemicInference:      "inference",
			EpistemicHypothesis:     "hypothesis",
			EpistemicRecommendation: "recommendation",
		}
		for v, lit := range want {
			if string(v) != lit {
				t.Errorf("epistemic status = %q, want %q", v, lit)
			}
		}
	})
	t.Run("provenance levels", func(t *testing.T) {
		want := map[ProvenanceLevel]string{
			ProvenanceSelected: "selected",
			ProvenanceCited:    "cited",
			ProvenanceDeclared: "declared",
		}
		for v, lit := range want {
			if string(v) != lit {
				t.Errorf("provenance level = %q, want %q", v, lit)
			}
		}
	})
	t.Run("scopes", func(t *testing.T) {
		want := map[Scope]string{
			ScopeProject: "project",
			ScopeGlobal:  "global",
		}
		for v, lit := range want {
			if string(v) != lit {
				t.Errorf("scope = %q, want %q", v, lit)
			}
		}
	})
	t.Run("decision confirmations", func(t *testing.T) {
		want := map[DecisionConfirmation]string{
			DecisionNotApplicable: "not_applicable",
			DecisionPending:       "pending",
			DecisionConfirmed:     "confirmed",
			DecisionDeclined:      "declined",
		}
		for v, lit := range want {
			if string(v) != lit {
				t.Errorf("decision confirmation = %q, want %q", v, lit)
			}
		}
	})
	t.Run("authority", func(t *testing.T) {
		want := map[Authority]string{
			AuthorityUserConfirmed: "user_confirmed",
			AuthorityUserCited:     "user_cited",
			AuthorityAgentDeclared: "agent_declared",
		}
		for v, lit := range want {
			if string(v) != lit {
				t.Errorf("authority = %q, want %q", v, lit)
			}
		}
	})
	t.Run("actor kinds", func(t *testing.T) {
		want := map[ActorKind]string{
			ActorPerson:  "person",
			ActorAgent:   "agent",
			ActorMnemora: "mnemora",
		}
		for v, lit := range want {
			if string(v) != lit {
				t.Errorf("actor kind = %q, want %q", v, lit)
			}
		}
	})
	t.Run("confidence", func(t *testing.T) {
		want := map[Confidence]string{
			ConfidenceLow:    "low",
			ConfidenceMedium: "medium",
			ConfidenceHigh:   "high",
		}
		for v, lit := range want {
			if string(v) != lit {
				t.Errorf("confidence = %q, want %q", v, lit)
			}
		}
	})
	t.Run("evidence kinds", func(t *testing.T) {
		want := map[EvidenceKind]string{
			EvidenceCommandResult:     "command_result",
			EvidenceFileExcerpt:       "file_excerpt",
			EvidenceURL:               "url",
			EvidenceReport:            "report",
			EvidenceUncapturedCommand: "uncaptured_command",
		}
		for v, lit := range want {
			if string(v) != lit {
				t.Errorf("evidence kind = %q, want %q", v, lit)
			}
		}
	})
}

func TestValidAcceptsOnlyKnownValues(t *testing.T) {
	if !MemoryTypeDecision.Valid() {
		t.Error("known memory type rejected")
	}
	if MemoryType("working").Valid() {
		t.Error("unknown memory type accepted")
	}
	if !StatusActive.Valid() {
		t.Error("known status rejected")
	}
	if Status("deleted").Valid() {
		t.Error("unknown status accepted; a deleted memory has no status")
	}
	if !EpistemicInference.Valid() {
		t.Error("known epistemic status rejected")
	}
	if EpistemicStatus("proven").Valid() {
		t.Error("unknown epistemic status accepted")
	}
	if !ProvenanceDeclared.Valid() {
		t.Error("known provenance level rejected")
	}
	if ProvenanceLevel("chosen").Valid() {
		t.Error("unknown provenance level accepted")
	}
	if !ScopeGlobal.Valid() {
		t.Error("known scope rejected")
	}
	if Scope("local").Valid() {
		t.Error("unknown scope accepted")
	}
	if !DecisionPending.Valid() {
		t.Error("known decision confirmation rejected")
	}
	if DecisionConfirmation("approved").Valid() {
		t.Error("unknown decision confirmation accepted")
	}
	if !ActorMnemora.Valid() {
		t.Error("known actor kind rejected")
	}
	if ActorKind("harness").Valid() {
		t.Error("unknown actor kind accepted")
	}
	if !ConfidenceHigh.Valid() {
		t.Error("known confidence rejected")
	}
	if Confidence("very high").Valid() {
		t.Error("unknown confidence accepted")
	}
	if !EvidenceReport.Valid() {
		t.Error("known evidence kind rejected")
	}
	if EvidenceKind("log").Valid() {
		t.Error("unknown evidence kind accepted")
	}
}

func validateInvalidInput(t *testing.T, err error, wantField string) {
	t.Helper()
	if !IsCode(err, CodeInvalidInput) {
		t.Fatalf("err = %v, want invalid_input", err)
	}
	var e *Error
	if !errors.As(err, &e) {
		t.Fatalf("error is not *Error: %v", err)
	}
	if e.Field != wantField {
		t.Errorf("field = %q, want %q", e.Field, wantField)
	}
}
