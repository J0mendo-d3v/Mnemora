package domain

// InitialDecisionConfirmation returns what decision_confirmation a memory of
// this type starts with: pending for a decision, not_applicable otherwise.
// A pending decision opens its approval case when the use case stores it (§5).
func InitialDecisionConfirmation(kind MemoryType) DecisionConfirmation {
	if kind == MemoryTypeDecision {
		return DecisionPending
	}
	return DecisionNotApplicable
}
