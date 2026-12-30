package domain

// effectiveProvenance is the level the operations return for a version: the
// stored origin level, raised to selected when the user confirmed that exact
// version. The stored origin level never changes (§5).
func effectiveProvenance(origin ProvenanceLevel, confirmed bool) ProvenanceLevel {
	if confirmed || origin == ProvenanceSelected {
		return ProvenanceSelected
	}
	return origin
}

// computeAuthority derives the authority of a version from its origin level
// and whether the user confirmed that exact version (§5).
func computeAuthority(origin ProvenanceLevel, confirmed bool) Authority {
	switch effectiveProvenance(origin, confirmed) {
	case ProvenanceSelected:
		return AuthorityUserConfirmed
	case ProvenanceCited:
		return AuthorityUserCited
	default:
		return AuthorityAgentDeclared
	}
}
