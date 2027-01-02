package domain

import (
	"strings"
	"time"
)

// Evidence is one piece of support for a memory version. It is validated at
// construction so an invalid kind never reaches the store.
type Evidence struct {
	id   ID
	kind EvidenceKind
}

// NewEvidence validates the fields of an evidence row.
func NewEvidence(id ID, kind EvidenceKind) (Evidence, error) {
	if id.IsEmpty() {
		return Evidence{}, NewError(CodeInvalidInput, "id", nil)
	}
	if !kind.Valid() {
		return Evidence{}, NewError(CodeInvalidInput, "kind", nil)
	}
	return Evidence{id: id, kind: kind}, nil
}

func (e Evidence) ID() ID             { return e.id }
func (e Evidence) Kind() EvidenceKind { return e.kind }
func (e Evidence) Validate() error {
	_, err := NewEvidence(e.id, e.kind)
	return err
}

// VersionInput is the plain data a use case supplies to build an immutable
// version. It is never stored or returned: NewVersion validates it and copies
// every slice and pointer into the value.
type VersionInput struct {
	ID              ID
	Version         int
	Actor           Actor
	CreatedAt       time.Time
	MemoryID        ID
	VersionNumber   int
	Content         string
	Source          string
	MemoryType      MemoryType
	ScopeComponent  string
	TopicKey        string
	ProvenanceLevel ProvenanceLevel
	EpistemicStatus EpistemicStatus
	RetrievalCue    string
	Relevance       string
	Confidence      *Confidence
	ValidFrom       time.Time
	ValidUntil      *time.Time
	Dirty           *bool
	Commit          string
	Entities        []Entity
	Evidence        []Evidence
}

// MemoryVersion is one immutable version of a memory (§3). Its fields are
// unexported: it is built only by NewVersion, a change inserts a new version,
// and every accessor returns a copy so no holder can alter the value.
type MemoryVersion struct {
	id              ID
	version         int
	actor           Actor
	createdAt       time.Time
	memoryID        ID
	versionNumber   int
	content         string
	source          string
	memoryType      MemoryType
	scopeComponent  string
	topicKey        string
	provenanceLevel ProvenanceLevel
	epistemicStatus EpistemicStatus
	retrievalCue    string
	relevance       string
	confidence      *Confidence
	validFrom       time.Time
	validUntil      *time.Time
	dirty           *bool
	commit          string
	entities        []Entity
	evidence        []Evidence
}

// NewVersion validates the parts of an immutable version and returns a
// detached copy. Required parts are id, memory_id, version_number, created_at,
// content and source; a missing provenance level defaults to declared and a
// missing valid_from defaults to created_at (§10, §15). Expected fields are
// optional here: their absence makes the memory preliminary (§4, §15).
func NewVersion(in VersionInput) (MemoryVersion, error) {
	if in.ID.IsEmpty() {
		return MemoryVersion{}, NewError(CodeInvalidInput, "id", nil)
	}
	if in.MemoryID.IsEmpty() {
		return MemoryVersion{}, NewError(CodeInvalidInput, "memory_id", nil)
	}
	if in.VersionNumber < 1 {
		return MemoryVersion{}, NewError(CodeInvalidInput, "version_number", nil)
	}
	if in.CreatedAt.IsZero() {
		return MemoryVersion{}, NewError(CodeInvalidInput, "created_at", nil)
	}
	if strings.TrimSpace(in.Content) == "" {
		return MemoryVersion{}, NewError(CodeInvalidInput, "content", nil)
	}
	if strings.TrimSpace(in.Source) == "" {
		return MemoryVersion{}, NewError(CodeInvalidInput, "source", nil)
	}
	if err := in.Actor.Validate(); err != nil {
		return MemoryVersion{}, err
	}

	// An immutable row stays at common version 1; only mutable records grow.
	version := in.Version
	if version == 0 {
		version = 1
	}
	if version != 1 {
		return MemoryVersion{}, NewError(CodeInvalidInput, "version", nil)
	}

	// Whitespace-only optional values count as absent everywhere.
	memoryType := MemoryType(strings.TrimSpace(string(in.MemoryType)))
	if memoryType != "" && !memoryType.Valid() {
		return MemoryVersion{}, NewError(CodeInvalidInput, "memory_type", nil)
	}
	epistemic := EpistemicStatus(strings.TrimSpace(string(in.EpistemicStatus)))
	if epistemic != "" && !epistemic.Valid() {
		return MemoryVersion{}, NewError(CodeInvalidInput, "epistemic_status", nil)
	}
	provenance := ProvenanceLevel(strings.TrimSpace(string(in.ProvenanceLevel)))
	if provenance == "" {
		provenance = ProvenanceDeclared
	} else if !provenance.Valid() {
		return MemoryVersion{}, NewError(CodeInvalidInput, "provenance_level", nil)
	}

	var confidence *Confidence
	if in.Confidence != nil {
		c := Confidence(strings.TrimSpace(string(*in.Confidence)))
		if c != "" {
			if !c.Valid() {
				return MemoryVersion{}, NewError(CodeInvalidInput, "confidence", nil)
			}
			confidence = &c
		}
	}

	createdAt := in.CreatedAt.UTC()
	validFrom := createdAt
	if !in.ValidFrom.IsZero() {
		validFrom = in.ValidFrom.UTC()
	}
	var validUntil *time.Time
	if in.ValidUntil != nil {
		until := in.ValidUntil.UTC()
		// A validity interval with an end at or before its start is empty.
		if !until.After(validFrom) {
			return MemoryVersion{}, NewError(CodeInvalidInput, "valid_until", nil)
		}
		validUntil = &until
	}
	var dirty *bool
	if in.Dirty != nil {
		value := *in.Dirty
		dirty = &value
	}

	v := MemoryVersion{
		id:              in.ID,
		version:         version,
		actor:           in.Actor,
		createdAt:       createdAt,
		memoryID:        in.MemoryID,
		versionNumber:   in.VersionNumber,
		content:         in.Content,
		source:          in.Source,
		memoryType:      memoryType,
		scopeComponent:  strings.TrimSpace(in.ScopeComponent),
		topicKey:        NormalizeTopicKey(in.TopicKey),
		provenanceLevel: provenance,
		epistemicStatus: epistemic,
		retrievalCue:    strings.TrimSpace(in.RetrievalCue),
		relevance:       strings.TrimSpace(in.Relevance),
		confidence:      confidence,
		validFrom:       validFrom,
		validUntil:      validUntil,
		dirty:           dirty,
		commit:          strings.TrimSpace(in.Commit),
	}
	if len(in.Entities) > 0 {
		v.entities = make([]Entity, len(in.Entities))
		copy(v.entities, in.Entities)
	}
	if len(in.Evidence) > 0 {
		v.evidence = make([]Evidence, len(in.Evidence))
		copy(v.evidence, in.Evidence)
	}
	return v, nil
}

// IsZero reports whether this is the zero value, which is not a valid
// version. A store refuses it instead of persisting an unbuilt value.
func (v MemoryVersion) IsZero() bool {
	return v.id.IsEmpty() && v.version == 0 && v.memoryID.IsEmpty() &&
		v.versionNumber == 0 && v.content == "" && v.source == "" &&
		v.provenanceLevel == "" && v.createdAt.IsZero() && v.validFrom.IsZero() &&
		len(v.entities) == 0 && len(v.evidence) == 0
}

// Validate re-checks a value that may have come from outside the constructor,
// for example a zero value or one decoded from storage.
func (v MemoryVersion) Validate() error {
	return validateVersionParts(v)
}

func validateVersionParts(v MemoryVersion) error {
	if v.id.IsEmpty() {
		return NewError(CodeInvalidInput, "id", nil)
	}
	if v.memoryID.IsEmpty() {
		return NewError(CodeInvalidInput, "memory_id", nil)
	}
	if v.versionNumber < 1 {
		return NewError(CodeInvalidInput, "version_number", nil)
	}
	if v.createdAt.IsZero() {
		return NewError(CodeInvalidInput, "created_at", nil)
	}
	if strings.TrimSpace(v.content) == "" {
		return NewError(CodeInvalidInput, "content", nil)
	}
	if strings.TrimSpace(v.source) == "" {
		return NewError(CodeInvalidInput, "source", nil)
	}
	if err := v.actor.Validate(); err != nil {
		return err
	}
	if v.version != 1 {
		return NewError(CodeInvalidInput, "version", nil)
	}
	if v.memoryType != "" && !v.memoryType.Valid() {
		return NewError(CodeInvalidInput, "memory_type", nil)
	}
	if v.epistemicStatus != "" && !v.epistemicStatus.Valid() {
		return NewError(CodeInvalidInput, "epistemic_status", nil)
	}
	if !v.provenanceLevel.Valid() {
		return NewError(CodeInvalidInput, "provenance_level", nil)
	}
	if v.confidence != nil && *v.confidence != "" && !v.confidence.Valid() {
		return NewError(CodeInvalidInput, "confidence", nil)
	}
	if v.validFrom.IsZero() {
		return NewError(CodeInvalidInput, "valid_from", nil)
	}
	if v.validUntil != nil && !v.validUntil.After(v.validFrom) {
		return NewError(CodeInvalidInput, "valid_until", nil)
	}
	return nil
}

func (v MemoryVersion) ID() ID                           { return v.id }
func (v MemoryVersion) Version() int                     { return v.version }
func (v MemoryVersion) Actor() Actor                     { return v.actor }
func (v MemoryVersion) CreatedAt() time.Time             { return v.createdAt }
func (v MemoryVersion) MemoryID() ID                     { return v.memoryID }
func (v MemoryVersion) VersionNumber() int               { return v.versionNumber }
func (v MemoryVersion) Content() string                  { return v.content }
func (v MemoryVersion) Source() string                   { return v.source }
func (v MemoryVersion) MemoryType() MemoryType           { return v.memoryType }
func (v MemoryVersion) ScopeComponent() string           { return v.scopeComponent }
func (v MemoryVersion) TopicKey() string                 { return v.topicKey }
func (v MemoryVersion) ProvenanceLevel() ProvenanceLevel { return v.provenanceLevel }
func (v MemoryVersion) EpistemicStatus() EpistemicStatus { return v.epistemicStatus }
func (v MemoryVersion) RetrievalCue() string             { return v.retrievalCue }
func (v MemoryVersion) Relevance() string                { return v.relevance }
func (v MemoryVersion) ValidFrom() time.Time             { return v.validFrom }

// Confidence returns a copy of the pointer, so changing the result does not
// change the version.
func (v MemoryVersion) Confidence() *Confidence {
	if v.confidence == nil {
		return nil
	}
	c := *v.confidence
	return &c
}

// ValidUntil returns a copy of the pointer, so changing the result does not
// change the version.
func (v MemoryVersion) ValidUntil() *time.Time {
	if v.validUntil == nil {
		return nil
	}
	t := *v.validUntil
	return &t
}

func (v MemoryVersion) Dirty() *bool {
	if v.dirty == nil {
		return nil
	}
	d := *v.dirty
	return &d
}

// Commit is the informative commit of the code a version was written against
// (§3, §9): empty when the folder has no Git or no commit yet.
func (v MemoryVersion) Commit() string { return v.commit }

// Entities returns a fresh slice; mutating it does not change the version.
func (v MemoryVersion) Entities() []Entity {
	if v.entities == nil {
		return nil
	}
	out := make([]Entity, len(v.entities))
	copy(out, v.entities)
	return out
}

// Evidence returns a fresh slice; mutating it does not change the version.
func (v MemoryVersion) Evidence() []Evidence {
	if v.evidence == nil {
		return nil
	}
	out := make([]Evidence, len(v.evidence))
	copy(out, v.evidence)
	return out
}

// EffectiveProvenance is the level returned for this version, given whether
// the user confirmed this exact version.
func (v MemoryVersion) EffectiveProvenance(confirmed bool) ProvenanceLevel {
	return effectiveProvenance(v.provenanceLevel, confirmed)
}

// Authority derives authority from the version's origin level and the
// confirmation of the user on this exact version.
func (v MemoryVersion) Authority(confirmed bool) Authority {
	return computeAuthority(v.provenanceLevel, confirmed)
}

// IsCurrentAt reports whether the validity interval contains at: valid_from
// less than or equal to at and valid_until nil or greater than at (§10).
func (v MemoryVersion) IsCurrentAt(at time.Time) bool {
	if at.Before(v.validFrom) {
		return false
	}
	if v.validUntil != nil && !at.Before(*v.validUntil) {
		return false
	}
	return true
}
