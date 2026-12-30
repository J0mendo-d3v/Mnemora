package domain

// AssignEvidenceOrigin applies §6: origin is assigned by the core from the
// entry point, never accepted from a client, and a command_result that does
// not come from the trusted client is stored as uncaptured_command. An
// unknown kind, or a kind the entry point cannot produce (an uncaptured
// command sent by the trusted client), is invalid_input on kind.
func AssignEvidenceOrigin(kind EvidenceKind, trustedClient bool) (EvidenceKind, EvidenceOrigin, error) {
	if !kind.Valid() {
		return "", "", NewError(CodeInvalidInput, "kind", nil)
	}
	origin := EvidenceOriginAgent
	if trustedClient {
		origin = EvidenceOriginTrustedClient
	}
	if !trustedClient && kind == EvidenceCommandResult {
		kind = EvidenceUncapturedCommand
	}
	if !kind.AllowsOrigin(origin) {
		return "", "", NewError(CodeInvalidInput, "kind", nil)
	}
	return kind, origin, nil
}

// VerifiableEvidence reports whether evidence of this kind and origin can
// support verified_fact (§6): a command_result captured by the trusted client,
// and a file_excerpt whose file matches its fingerprint and contains the
// excerpt literally. url, report and uncaptured_command are never verifiable;
// the occurrence of a verified_fact is decided for the exact version (§6).
func VerifiableEvidence(kind EvidenceKind, origin EvidenceOrigin, fileMatches bool) bool {
	if !kind.AllowsOrigin(origin) {
		return false
	}
	switch kind {
	case EvidenceCommandResult:
		return origin == EvidenceOriginTrustedClient
	case EvidenceFileExcerpt:
		return fileMatches
	}
	return false
}
