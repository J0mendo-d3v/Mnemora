package domain

import "strings"

// Completeness is the outcome of checking the fields a complete memory needs.
// MissingFields names the expected fields absent from the version, in the
// order of §15; EmptyFields names entities and evidence when they are empty;
// Status is preliminary when something is missing and active otherwise.
type Completeness struct {
	MissingFields []string
	EmptyFields   []string
	Status        Status
}

// EvaluateCompleteness checks one version against the expected fields of
// §15: memory_type, retrieval_cue, epistemic_status and relevance. Confidence
// is not expected. Entities and evidence may be empty; they are reported, not
// required. Whitespace-only values count as absent.
func EvaluateCompleteness(v MemoryVersion) Completeness {
	return EvaluateCompletenessWithEvidence(v, len(v.Evidence()) > 0)
}

// EvaluateCompletenessWithEvidence is EvaluateCompleteness with an explicit
// answer to whether the memory has evidence, because evidence lives in its own
// table and never creates a version (§3): a saved version does not carry the
// rows yet when completeness is checked.
func EvaluateCompletenessWithEvidence(v MemoryVersion, hasEvidence bool) Completeness {
	c := Completeness{Status: StatusActive}

	if v.MemoryType() == "" {
		c.MissingFields = append(c.MissingFields, "memory_type")
	}
	if strings.TrimSpace(v.RetrievalCue()) == "" {
		c.MissingFields = append(c.MissingFields, "retrieval_cue")
	}
	if v.EpistemicStatus() == "" {
		c.MissingFields = append(c.MissingFields, "epistemic_status")
	}
	if strings.TrimSpace(v.Relevance()) == "" {
		c.MissingFields = append(c.MissingFields, "relevance")
	}
	if len(v.Entities()) == 0 {
		c.EmptyFields = append(c.EmptyFields, "entities")
	}
	if !hasEvidence {
		c.EmptyFields = append(c.EmptyFields, "evidence")
	}

	if len(c.MissingFields) > 0 {
		c.Status = StatusPreliminary
	}
	return c
}
