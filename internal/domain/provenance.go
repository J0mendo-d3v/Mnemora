package domain

import "strings"

// AdmitProvenanceLevel applies the rule of §15 and §5: an absent level defaults
// to declared; an unknown literal is invalid input. `selected` and `cited` are
// accepted as input only through the trusted client, the only path that can
// confirm or cite; an agent sending either gets forbidden (T10, T104).
func AdmitProvenanceLevel(level ProvenanceLevel, trusted bool) (ProvenanceLevel, error) {
	level = ProvenanceLevel(strings.TrimSpace(string(level)))
	if level == "" {
		return ProvenanceDeclared, nil
	}
	if !level.Valid() {
		return "", NewError(CodeInvalidInput, "provenance_level", nil)
	}
	if level != ProvenanceDeclared && !trusted {
		return "", NewError(CodeForbidden, "provenance_level", nil)
	}
	return level, nil
}
