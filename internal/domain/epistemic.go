package domain

// LowerEpistemicStatus applies §6: verified_fact needs verifiable evidence for
// that exact version. Without it, the stored status is lowered to observation
// when some evidence exists and to inference when none does, and the second
// result declares the lowering. Any other requested status is returned as-is.
func LowerEpistemicStatus(requested EpistemicStatus, verifiable, hasEvidence bool) (EpistemicStatus, bool) {
	if requested != EpistemicVerifiedFact || verifiable {
		return requested, false
	}
	if hasEvidence {
		return EpistemicObservation, true
	}
	return EpistemicInference, true
}
