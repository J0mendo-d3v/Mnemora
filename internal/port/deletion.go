package port

import (
	"context"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// DeletionMark is the immutable `deletion_marks` row of §3: the permanent
// record of a deleted memory. It never carries content, retrieval cue,
// evidence text, entity names, topic_key or fingerprints (§14).
type DeletionMark struct {
	MemoryID           domain.ID
	MemoryType         domain.MemoryType
	Scope              domain.Scope
	ProjectID          domain.ID
	OriginProjectID    domain.ID
	CreatedAt          time.Time
	CreatedBy          domain.Actor
	LastStatus         domain.Status
	ProvenanceLevel    domain.ProvenanceLevel
	Authority          domain.Authority
	VersionCount       int
	ValidFrom          time.Time
	ValidUntil         *time.Time
	ReplacedMemoryIDs  []domain.ID
	ReplacingMemoryIDs []domain.ID
	DeletedAt          time.Time
	DeletedByPersonID  domain.ID
	DeletedByDeviceID  domain.ID
	ReasonCode         domain.ReasonCode
}

// DeletionRepository owns the storage steps of §14: deleting every row of one
// memory inside the authorised deletion window, blanking the text of its
// already closed cases, reducing the idempotency keys that reference it, and
// writing and reading its deletion mark.
type DeletionRepository interface {
	// DeleteMemory removes every row of the memory: its versions, entities
	// links, evidence, relations, confirmations and text index rows, the
	// memory row itself, and the entities no other memory uses. It refuses
	// with code InvalidInput on open_cases when an open case still names the
	// memory, and answers NotFound for an unknown id. The whole work runs
	// inside the caller's transaction.
	DeleteMemory(ctx context.Context, id domain.ID) error
	// BlankClosedCaseText clears the text of the already closed cases that
	// name the memory in memory_id or second_memory_id, keeping their
	// resolution, resolver and dates. Open cases are not touched.
	BlankClosedCaseText(ctx context.Context, memoryID domain.ID) error
	// RedactIdempotencyFor reduces every idempotency key whose stored result
	// names the memory: a key with a top-level string value equal to the id,
	// or to any of relatedIDs (the ids of its relations and cases), keeps only
	// its key and operation; another key loses the nested objects that name
	// the memory id and keeps its fingerprint. Keys of the delete operation
	// are never touched.
	RedactIdempotencyFor(ctx context.Context, memoryID domain.ID, relatedIDs []domain.ID) error
	// CandidatesFor returns every memory whose proposal_for_memory_id is
	// memoryID, of any proposal_state, ordered by id.
	CandidatesFor(ctx context.Context, memoryID domain.ID) ([]MemoryRecord, error)
	// ReplacementCasesNaming returns the open cases of any project whose
	// proposed_fields is exactly ["replacement"] and whose proposed_change
	// first line is exactly "replacement_memory_id=<memoryID>", compared as
	// the whole line.
	ReplacementCasesNaming(ctx context.Context, memoryID domain.ID) ([]CaseRecord, error)
	// AllRelationsOf returns every relation touching the memory, whatever
	// project the other memory belongs to, ordered by creation time and id.
	// Unlike ListRelations it applies no project visibility, because the
	// preview and the deletion must see every relation they report or remove.
	AllRelationsOf(ctx context.Context, memoryID domain.ID) ([]RelationRecord, error)
	// AllEvidenceIDsOf returns the ids of every evidence row of the memory,
	// whatever project visibility says, sorted ascending. Unlike ListEvidence
	// it applies no project filter, because the preview and the deletion must
	// see every evidence row they count or remove.
	AllEvidenceIDsOf(ctx context.Context, memoryID domain.ID) ([]domain.ID, error)
	// InsertDeletionMark writes the immutable deletion mark of one memory. A
	// second mark for the same memory is refused.
	InsertDeletionMark(ctx context.Context, mark DeletionMark) error
	// FindDeletionMark returns the mark of the memory, or code NotFound.
	FindDeletionMark(ctx context.Context, id domain.ID) (DeletionMark, error)
	// MarksReplacedBy returns the deletion marks whose replacing_memory_ids
	// JSON array contains exactly id, ordered by memory id. The comparison is
	// element by element, never a text search, so an id that is a prefix of
	// another never matches.
	MarksReplacedBy(ctx context.Context, id domain.ID) ([]DeletionMark, error)
	// MarksThatReplaced returns the deletion marks whose replaced_memory_ids
	// JSON array contains exactly id, ordered by memory id. The comparison is
	// element by element, never a text search, so an id that is a prefix of
	// another never matches.
	MarksThatReplaced(ctx context.Context, id domain.ID) ([]DeletionMark, error)
}
