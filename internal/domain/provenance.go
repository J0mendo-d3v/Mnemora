package domain

import "strings"

// AdmitProvenanceLevel applies the E1 rule of §15 and §14: an absent level
// defaults to declared, and cited or selected are refused with forbidden
// because E1 has no trusted-client path that can justify them. An unknown
// literal is invalid input. E3 lifts the refusal of cited/selected when the
// confirmation path exists.
func AdmitProvenanceLevel(level ProvenanceLevel) (ProvenanceLevel, error) {
	level = ProvenanceLevel(strings.TrimSpace(string(level)))
	if level == "" {
		return ProvenanceDeclared, nil
	}
	if !level.Valid() {
		return "", NewError(CodeInvalidInput, "provenance_level", nil)
	}
	if level != ProvenanceDeclared {
		return "", NewError(CodeForbidden, "provenance_level", nil)
	}
	return ProvenanceDeclared, nil
}
