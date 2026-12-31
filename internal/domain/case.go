package domain

// CaseKind is the kind of a pending case (§3): a decision of criterion
// (approval, contradiction, succession) or a mechanical curation case.
type CaseKind string

const (
	CaseKindApproval      CaseKind = "approval"
	CaseKindContradiction CaseKind = "contradiction"
	CaseKindMechanical    CaseKind = "mechanical"
	CaseKindSuccession    CaseKind = "succession"
)

func (k CaseKind) Valid() bool {
	switch k {
	case CaseKindApproval, CaseKindContradiction, CaseKindMechanical, CaseKindSuccession:
		return true
	}
	return false
}

// CaseCause is the cause_code of a pending case. Each cause belongs to exactly
// one kind and a case cannot mix them (§3).
type CaseCause string

const (
	CaseCauseDuplicate               CaseCause = "duplicate"
	CaseCauseBrokenReference         CaseCause = "broken_reference"
	CaseCauseEntityMissing           CaseCause = "entity_missing"
	CaseCauseIncompleteMemory        CaseCause = "incomplete_memory"
	CaseCauseUnconfirmedDecision     CaseCause = "unconfirmed_decision"
	CaseCauseConfirmedDecisionChange CaseCause = "confirmed_decision_change"
	CaseCauseGlobalScope             CaseCause = "global_scope"
	CaseCauseVoluntaryProposal       CaseCause = "voluntary_proposal"
	CaseCauseDeletionSuccession      CaseCause = "deletion_succession"
	CaseCauseContradiction           CaseCause = "contradiction"
)

func (c CaseCause) Valid() bool {
	switch c {
	case CaseCauseDuplicate, CaseCauseBrokenReference, CaseCauseEntityMissing,
		CaseCauseIncompleteMemory, CaseCauseUnconfirmedDecision,
		CaseCauseConfirmedDecisionChange, CaseCauseGlobalScope,
		CaseCauseVoluntaryProposal, CaseCauseDeletionSuccession, CaseCauseContradiction:
		return true
	}
	return false
}

// ValidFor reports whether the cause belongs to the case kind.
func (c CaseCause) ValidFor(kind CaseKind) bool {
	switch kind {
	case CaseKindMechanical:
		switch c {
		case CaseCauseDuplicate, CaseCauseBrokenReference, CaseCauseEntityMissing, CaseCauseIncompleteMemory:
			return true
		}
	case CaseKindApproval:
		switch c {
		case CaseCauseUnconfirmedDecision, CaseCauseConfirmedDecisionChange,
			CaseCauseGlobalScope, CaseCauseVoluntaryProposal:
			return true
		}
	case CaseKindSuccession:
		return c == CaseCauseDeletionSuccession
	case CaseKindContradiction:
		return c == CaseCauseContradiction
	}
	return false
}

// CaseStatus is the lifecycle of a pending case: it is opened once and closed
// once; a case is never deleted (§3, §14).
type CaseStatus string

const (
	CaseStatusOpen   CaseStatus = "open"
	CaseStatusClosed CaseStatus = "closed"
)

func (s CaseStatus) Valid() bool {
	return s == CaseStatusOpen || s == CaseStatusClosed
}

// CaseResolution is how a closed case was resolved. Each resolution belongs
// to a subset of case kinds (§3).
type CaseResolution string

const (
	CaseResolutionCauseGone     CaseResolution = "cause_gone"
	CaseResolutionMemoryDeleted CaseResolution = "memory_deleted"
	CaseResolutionApproved      CaseResolution = "approved"
	CaseResolutionRejected      CaseResolution = "rejected"
	CaseResolutionDissolved     CaseResolution = "dissolved"
	CaseResolutionReplaced      CaseResolution = "replaced"
	CaseResolutionCorrected     CaseResolution = "corrected"
)

func (r CaseResolution) Valid() bool {
	switch r {
	case CaseResolutionCauseGone, CaseResolutionMemoryDeleted,
		CaseResolutionApproved, CaseResolutionRejected,
		CaseResolutionDissolved, CaseResolutionReplaced, CaseResolutionCorrected:
		return true
	}
	return false
}

// ValidFor reports whether the resolution may close a case of the given kind.
// `cause_gone` closes a mechanical case when its cause disappears (§13) and an
// approval case when its cause is absorbed, as the specification's absorption
// of an `unconfirmed_decision` case requires (§5); the use case decides which
// approval cases may be absorbed, never a client's `resolve`.
func (r CaseResolution) ValidFor(kind CaseKind) bool {
	switch kind {
	case CaseKindMechanical:
		return r == CaseResolutionCauseGone || r == CaseResolutionMemoryDeleted
	case CaseKindApproval:
		return r == CaseResolutionApproved || r == CaseResolutionRejected ||
			r == CaseResolutionMemoryDeleted || r == CaseResolutionCauseGone
	case CaseKindSuccession:
		return r == CaseResolutionApproved || r == CaseResolutionRejected || r == CaseResolutionMemoryDeleted
	case CaseKindContradiction:
		switch r {
		case CaseResolutionDissolved, CaseResolutionReplaced,
			CaseResolutionCorrected, CaseResolutionMemoryDeleted:
			return true
		}
	}
	return false
}

// IsConfirmedDecision reports whether a memory is a confirmed decision (§5): a
// decision whose exact current version the user confirmed, either by its
// confirmation state or by a confirmation row, or because the user saved that
// version with origin level selected. The stored status of the memory does not
// matter: a decision that was later superseded or expired is still a decision
// the user confirmed.
func IsConfirmedDecision(
	kind MemoryType,
	confirmation DecisionConfirmation,
	versionConfirmed bool,
	origin ProvenanceLevel,
) bool {
	if kind != MemoryTypeDecision {
		return false
	}
	return confirmation == DecisionConfirmed || versionConfirmed || origin == ProvenanceSelected
}

// ActorMayResolveCase reports the actor matrix of §5 for closing a criterion
// case: a person resolves approval and succession, an agent only a
// contradiction between memories that are not confirmed (checked by the use
// case), and nobody resolves a mechanical case because it closes itself when
// its cause is gone.
func ActorMayResolveCase(kind CaseKind, actor ActorKind) bool {
	switch kind {
	case CaseKindApproval, CaseKindSuccession:
		return actor == ActorPerson
	case CaseKindContradiction:
		return actor == ActorPerson || actor == ActorAgent
	}
	return false
}

// RelationType is the kind of a relation between two memories (§3).
type RelationType string

const (
	RelationTypeSupersedes  RelationType = "supersedes"
	RelationTypeRelatesTo   RelationType = "relates_to"
	RelationTypeContradicts RelationType = "contradicts"
)

func (r RelationType) Valid() bool {
	switch r {
	case RelationTypeSupersedes, RelationTypeRelatesTo, RelationTypeContradicts:
		return true
	}
	return false
}

// EvidenceOrigin says who captured an evidence row. It is assigned by the core
// from the entry point, never accepted as input (§3, §6).
type EvidenceOrigin string

const (
	EvidenceOriginTrustedClient EvidenceOrigin = "trusted_client"
	EvidenceOriginAgent         EvidenceOrigin = "agent"
)

func (o EvidenceOrigin) Valid() bool {
	return o == EvidenceOriginTrustedClient || o == EvidenceOriginAgent
}

// AllowsOrigin reports whether the core may store evidence of this kind with
// the given origin (§6). A command_result only comes from the trusted client;
// a report may also be the original message or choice backing a cited memory
// with origin trusted_client (decision D-E3-4).
func (k EvidenceKind) AllowsOrigin(origin EvidenceOrigin) bool {
	switch k {
	case EvidenceCommandResult:
		return origin == EvidenceOriginTrustedClient
	case EvidenceUncapturedCommand:
		return origin == EvidenceOriginAgent
	case EvidenceReport:
		return origin == EvidenceOriginAgent || origin == EvidenceOriginTrustedClient
	case EvidenceFileExcerpt, EvidenceURL:
		return origin == EvidenceOriginAgent || origin == EvidenceOriginTrustedClient
	}
	return false
}
