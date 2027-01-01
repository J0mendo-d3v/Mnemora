package terminal

import "testing"

// TestEveryTextMapHasTheSameKeysInBothLanguages enforces the invariant stated
// in texts.go (review finding R2-004): a key present in one language and
// missing in the other must fail, not fall back to the generic text.
func TestEveryTextMapHasTheSameKeysInBothLanguages(t *testing.T) {
	maps := map[string]map[Language]map[string]string{
		"error":            errorTexts,
		"case_kind":        caseKindTexts,
		"cause_code":       causeCodeTexts,
		"resolution":       resolutionTexts,
		"confirmation":     confirmationTexts,
		"proposal_state":   proposalStateTexts,
		"provenance":       provenanceTexts,
		"authority":        authorityTexts,
		"evidence_kind":    evidenceKindTexts,
		"evidence_origin":  evidenceOriginTexts,
		"command":          commandTexts,
		"project_state":    projectStateTexts,
		"candidate_reason": candidateReasonTexts,
		"delete_reason":    deleteReasonTexts,
		"delete_link":      deleteLinkTexts,
	}
	for name, table := range maps {
		es, en := table[Spanish], table[English]
		if len(es) == 0 || len(en) == 0 {
			t.Errorf("%s: empty language map (es=%d, en=%d)", name, len(es), len(en))
			continue
		}
		for key := range es {
			if _, ok := en[key]; !ok {
				t.Errorf("%s: key %q present in Spanish but missing in English", name, key)
			}
		}
		for key := range en {
			if _, ok := es[key]; !ok {
				t.Errorf("%s: key %q present in English but missing in Spanish", name, key)
			}
		}
	}
}
