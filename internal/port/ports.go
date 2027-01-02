// Package port declares the contracts the use cases need from the outside
// world. Ports import no adapter. The actor kind is never data from an agent:
// internal/app offers one entry point for agents (always actor_kind='agent')
// and one for the trusted client, the only one that can act as a person.
package port

import (
	"context"
	"path/filepath"
	"strings"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// MemoryStore owns the transactional unit of work of the store. Writes run in
// one atomic transaction that commits only when the callback returns nil; a
// read sees the state committed before it began and never persists.
type MemoryStore interface {
	// WithinTx runs fn in one atomic write transaction. Every change fn makes
	// through tx commits together when fn returns nil; any error rolls back
	// everything fn did, including the idempotency key.
	WithinTx(ctx context.Context, fn func(ctx context.Context, tx MemoryTx) error) error

	// WithinReadTx runs fn in a read-only transaction that never writes. It
	// exists so a read operation never opens a write transaction.
	WithinReadTx(ctx context.Context, fn func(ctx context.Context, tx MemoryTx) error) error

	// PhysicalCleanup truncates the WAL and clears the pending cleanup flag
	// only on proof, retrying a pending deletion's cleanup (§14). Without a
	// pending flag it answers complete.
	PhysicalCleanup(ctx context.Context) (PhysicalCleanupResult, error)
}

// MemoryTx is the transactional view of the store. It is grouped by
// responsibility and embeds every group, so a use case receives one value
// that offers the whole surface E1 and E2 need.
type MemoryTx interface {
	MemoryRepository
	VersionRepository
	EntityRepository
	ProjectRepository
	ConfirmationRepository
	IdempotencyRepository
	SearchRepository
	CaseRepository
	RelationRepository
	EvidenceRepository
	CodeStateRepository
	CleanupRepository
	DeletionRepository
}

// PhysicalCleanupResult is the outcome of physical cleanup (§14): complete
// when the WAL was truncated and the pending flag cleared, incomplete when a
// concurrent reader or a busy checkpoint left it pending for a retry.
type PhysicalCleanupResult string

const (
	PhysicalCleanupComplete   PhysicalCleanupResult = "complete"
	PhysicalCleanupIncomplete PhysicalCleanupResult = "incomplete"
)

// CleanupRepository owns the pending physical-cleanup flag of §14. The flag
// lives in metadata and is set inside the deletion transaction, so the flag
// and the deletion commit or roll back together.
type CleanupRepository interface {
	// MarkCleanupPending sets the pending cleanup flag inside the current
	// write transaction. Every call replaces the stored token, so a clear
	// that only removes the token it read cannot drop a later deletion's flag.
	MarkCleanupPending(ctx context.Context) error
	// CleanupPending returns the current token and whether a deletion left
	// cleanup pending.
	CleanupPending(ctx context.Context) (token string, pending bool, err error)
}

// MemoryRepository reads and writes the mutable `memories` row of §3.
type MemoryRepository interface {
	// CurrentMemory returns the live memory row, or code NotFound when there
	// is no such memory.
	CurrentMemory(ctx context.Context, memoryID domain.ID) (MemoryRecord, error)
	// PutMemory inserts a new memory row. It refuses a second row for the
	// same memory_id so an immutable identity is never reused.
	PutMemory(ctx context.Context, record MemoryRecord) error
	// UpdateMemory stores the mutable fields of an existing memory row, which
	// must name an existing memory; otherwise code NotFound. The caller
	// carries the row's version forward, and the store never lowers it. Every
	// mutable column of the record is written, the §5 proposal columns
	// included, so a caller must carry them forward from CurrentMemory.
	UpdateMemory(ctx context.Context, record MemoryRecord) error
	// ListCurationMemories returns the ids of the memories mechanical curation
	// covers (§13), ordered by id: every memory when projectID is empty and
	// globalsOnly is false, the memories of projectID plus the global ones when
	// projectID is set, and only the global memories when globalsOnly is true.
	ListCurationMemories(ctx context.Context, projectID domain.ID, globalsOnly bool) ([]domain.ID, error)
}

// MemoryRecord is the mutable row `memories` of §3. TopicKey is the
// normalised key of the current version (§11.1): the mirror always holds the
// same normalised value as the version it reflects. ProposalState is none for
// an ordinary memory; a replacement proposal carries the state and the memory
// version it proposes to replace (§5).
type MemoryRecord struct {
	ID                   domain.ID
	Version              int
	ProjectID            domain.ID
	OriginProjectID      domain.ID
	Scope                domain.Scope
	ScopeComponent       string
	WorktreePath         string
	MemoryType           domain.MemoryType
	Status               domain.Status
	CurrentVersion       int
	TopicKey             string
	Authority            domain.Authority
	DecisionConfirmation domain.DecisionConfirmation
	ProposalState        domain.ProposalState
	ProposalForMemoryID  domain.ID
	ProposalForVersion   int
	ValidFrom            time.Time
	ValidUntil           *time.Time
	UpdatedAt            time.Time
}

// VersionRepository reads and writes the immutable `memory_versions` row of
// §3. A version is only inserted; no method updates or deletes one.
type VersionRepository interface {
	// CurrentVersion returns the version with number CurrentVersion of the
	// memory's memory row, or code NotFound when the memory does not exist.
	CurrentVersion(ctx context.Context, memoryID domain.ID) (domain.MemoryVersion, error)
	// Version returns one version by its consecutive version number, or code
	// NotFound when it does not exist.
	Version(ctx context.Context, memoryID domain.ID, versionNumber int) (domain.MemoryVersion, error)
	// Versions returns every version of the memory ordered by version number
	// ascending. It returns an empty slice, not an error, for a memory with no
	// versions.
	Versions(ctx context.Context, memoryID domain.ID) ([]domain.MemoryVersion, error)
	// InsertVersion stores an immutable version. It refuses a zero
	// MemoryVersion and a version whose number is not the next consecutive
	// one with code InvalidInput, and refuses a second version with the same
	// identity with code InvalidInput.
	InsertVersion(ctx context.Context, version domain.MemoryVersion) error
}

// EntityKey is the uniqueness key of `entities` in §3. A global entity has an
// empty ProjectID.
type EntityKey struct {
	ProjectID      domain.ID
	Scope          domain.Scope
	Kind           string
	NormalizedName string
}

// EntityRepository finds, inserts and links the entities of a memory.
type EntityRepository interface {
	// FindEntity returns the complete entity of the uniqueness key, including
	// its project id and creation instant, or code NotFound.
	FindEntity(ctx context.Context, key EntityKey) (domain.Entity, error)
	// InsertEntity stores an entity with its assigned id, project and creation
	// instant, and returns it. The store never reads the wall clock: the
	// instant comes from the caller's Clock. When an entity with the same
	// uniqueness key already exists it fails with code InvalidInput and stores
	// nothing; a save that names an existing entity finds it with FindEntity
	// and reuses it instead (decision D7).
	InsertEntity(ctx context.Context, entity domain.Entity) (domain.Entity, error)
	// LinkEntity records that entity is part of the exact set of entities of
	// the given version of a memory (decision D12). The entities of a version
	// are its complete set: an update that removes an entity links it to the
	// new version only if it stays. Linking a memory, version or entity that
	// does not exist fails with code NotFound; linking the same triple twice
	// fails with code InvalidInput.
	LinkEntity(ctx context.Context, link MemoryEntityLink) error
	// EntitiesOfVersion returns exactly the entities linked to the given
	// version of a memory, ordered by normalized name, each complete with its
	// id, project and creation instant. It returns an empty slice for a
	// version with no entities.
	EntitiesOfVersion(ctx context.Context, memoryID domain.ID, versionNumber int) ([]domain.Entity, error)
	// HasMissingEntityLink reports whether any memory_entities row of the
	// memory links an entity id that does not exist (§13). EntitiesOfVersion
	// inner-joins entities, so a broken link is invisible there and needs this
	// direct probe.
	HasMissingEntityLink(ctx context.Context, memoryID domain.ID) (bool, error)
}

// MemoryEntityLink is one `memory_entities` row of §3: an entity belonging to
// the complete set of entities of one memory version (decision D12).
type MemoryEntityLink struct {
	MemoryID      domain.ID
	VersionNumber int
	EntityID      domain.ID
}

// ProjectRecord is the `projects` row of §3: identity and common fields only.
// Where the project is found lives in its project_locations rows (decision D9).
type ProjectRecord struct {
	ID        domain.ID
	Version   int
	CreatedAt time.Time
	UpdatedAt time.Time
}

// ProjectKind is the way a project location is identified (§8).
type ProjectKind string

const (
	ProjectKindGit  ProjectKind = "git"
	ProjectKindPath ProjectKind = "path"
)

func (k ProjectKind) Valid() bool {
	return k == ProjectKindGit || k == ProjectKindPath
}

// ProjectLocationRecord is one `project_locations` row of §3 (decision D9).
// Locations are only added: a clone or a moved folder adds a location to the
// same project and the older locations keep resolving. GitCommonDir is set
// for a Git location and empty for one without Git; RemoteHint is optional
// and already normalised by the RepositoryInspector, never a credential.
type ProjectLocationRecord struct {
	ID           domain.ID
	Version      int
	ProjectID    domain.ID
	Kind         ProjectKind
	Path         string
	GitCommonDir string
	RemoteHint   string
	CreatedAt    time.Time
}

// Key is the uniqueness key of a location: its Git common directory for a Git
// location, its path for one without Git.
func (l ProjectLocationRecord) Key() string {
	if l.Kind == ProjectKindGit {
		return "git:" + l.GitCommonDir
	}
	return "path:" + l.Path
}

// Validate checks the invariants of a location: a Git location needs an
// absolute path and a common directory; a location without Git needs an
// absolute path and must not carry a common directory.
func (l ProjectLocationRecord) Validate() error {
	if !l.Kind.Valid() {
		return domain.NewError(domain.CodeInvalidInput, "kind", nil)
	}
	if !filepath.IsAbs(l.Path) {
		return domain.NewError(domain.CodeInvalidInput, "path", nil)
	}
	switch l.Kind {
	case ProjectKindGit:
		if strings.TrimSpace(l.GitCommonDir) == "" {
			return domain.NewError(domain.CodeInvalidInput, "git_common_dir", nil)
		}
	case ProjectKindPath:
		if strings.TrimSpace(l.GitCommonDir) != "" {
			return domain.NewError(domain.CodeInvalidInput, "git_common_dir", nil)
		}
	}
	return nil
}

// ProjectRepository finds projects and their locations, inserts a project
// with its first location and adds further locations (§3, §8, decision D9).
type ProjectRepository interface {
	// InsertProject stores a new project and its first location, both with
	// their assigned ids, and returns them. It refuses a location whose path
	// or Git common directory is already known with code InvalidInput.
	InsertProject(ctx context.Context, project ProjectRecord, first ProjectLocationRecord) (ProjectRecord, ProjectLocationRecord, error)
	// AddProjectLocation adds a location row to an existing project, with its
	// assigned id. A new row is appended, never rewriting an earlier one, so
	// the user can confirm a clone or a moved folder and both folders keep
	// resolving. It refuses a location of another project whose path or common
	// directory is already known: a common directory may have several rows
	// only within the same project. It returns the stored row.
	AddProjectLocation(ctx context.Context, location ProjectLocationRecord) (ProjectLocationRecord, error)
	// ProjectByID returns the project or code NotFound.
	ProjectByID(ctx context.Context, projectID domain.ID) (ProjectRecord, error)
	// ProjectLocationByCommonDir returns the most recent location row of the
	// Git common directory, or code NotFound. The caller compares that latest
	// row's RemoteHint with the current one, since another repository may now
	// live in the folder.
	ProjectLocationByCommonDir(ctx context.Context, gitCommonDir string) (ProjectLocationRecord, error)
	// ProjectLocationByPath returns the most recent location row of the
	// absolute path whatever its kind (git or path), breaking an equal
	// creation time by insertion order, or code NotFound. It answers whether
	// a folder that gained or lost a repository still resolves to the project.
	ProjectLocationByPath(ctx context.Context, path string) (ProjectLocationRecord, error)
	// ProjectLocations returns every location of the project ordered by
	// creation time ascending. It returns an empty slice for a project with no
	// locations.
	ProjectLocations(ctx context.Context, projectID domain.ID) ([]ProjectLocationRecord, error)
	// ProjectLocationsByRemoteHint returns every location row whose
	// normalised remote hint matches, ordered by creation time ascending; it is
	// only an indication of a possible match (§8). The result is empty, not an
	// error, when nothing matches.
	ProjectLocationsByRemoteHint(ctx context.Context, remoteHint string) ([]ProjectLocationRecord, error)
}

// ConfirmationRecord is the `user_confirmations` row of §3. It is immutable:
// the store only inserts and reads it. Only the trusted-client entry point of
// internal/app writes it; an agent entry point never can.
type ConfirmationRecord struct {
	ID            domain.ID
	Version       int
	MemoryID      domain.ID
	MemoryVersion int
	CaseID        domain.ID
	ProjectID     domain.ID
	LocationID    domain.ID
	Action        ConfirmationAction
	PersonID      domain.ID
	DeviceID      domain.ID
	CapturedAt    time.Time
	CreatedAt     time.Time
}

// Validate checks the invariants of a confirmation: it names a known action,
// a person and a device, and a project link confirmation names both the
// project and the location row it confirms.
func (r ConfirmationRecord) Validate() error {
	if !r.Action.Valid() {
		return domain.NewError(domain.CodeInvalidInput, "action", nil)
	}
	if r.PersonID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "person_id", nil)
	}
	if r.DeviceID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "device_id", nil)
	}
	if r.Action == ActionConfirmProjectLink {
		if r.ProjectID.IsEmpty() {
			return domain.NewError(domain.CodeInvalidInput, "project_id", nil)
		}
		if r.LocationID.IsEmpty() {
			return domain.NewError(domain.CodeInvalidInput, "location_id", nil)
		}
	}
	return nil
}

// ConfirmationAction is the action of a user confirmation (§3).
type ConfirmationAction string

const (
	ActionApproveDecision    ConfirmationAction = "approve_decision"
	ActionApproveMemory      ConfirmationAction = "approve_memory"
	ActionApproveChange      ConfirmationAction = "approve_change"
	ActionConfirmGlobal      ConfirmationAction = "confirm_global"
	ActionConfirmProjectLink ConfirmationAction = "confirm_project_link"
	ActionDelete             ConfirmationAction = "delete"
	ActionResolve            ConfirmationAction = "resolve"
)

func (a ConfirmationAction) Valid() bool {
	switch a {
	case ActionApproveDecision, ActionApproveMemory, ActionApproveChange,
		ActionConfirmGlobal, ActionConfirmProjectLink, ActionDelete, ActionResolve:
		return true
	}
	return false
}

// ConfirmationRepository writes and reads user confirmations.
type ConfirmationRepository interface {
	// PutConfirmation inserts an immutable confirmation row, starting at
	// version 1. It refuses an unknown action or an actor that is not a person
	// with code InvalidInput.
	PutConfirmation(ctx context.Context, record ConfirmationRecord) error
	// ConfirmationsOfProjectLink returns the confirmations of the given
	// project link action, ordered by capture time ascending.
	ConfirmationsOfProjectLink(ctx context.Context, projectID domain.ID) ([]ConfirmationRecord, error)
	// VersionConfirmed reports whether the user confirmed that exact memory
	// version, that is, whether a confirmation of one of the version actions
	// (approve_decision, approve_memory, approve_change, confirm_global) names
	// the memory and that version (§5). A confirmation of another action, of
	// another version or of another memory does not count; an unknown memory
	// or version is false, not an error.
	VersionConfirmed(ctx context.Context, memoryID domain.ID, memoryVersion int) (bool, error)
}

// IdempotencyRecord is the `idempotency_keys` row of §3: the key, the
// operation, the fingerprint of the already secret-filtered request and the
// stored result, all filtered (§7). It never holds a secret value.
type IdempotencyRecord struct {
	Key         string
	Operation   string
	Fingerprint string
	Result      []byte
	CreatedAt   time.Time
}

// IdempotencyRepository finds and stores idempotency keys.
type IdempotencyRepository interface {
	// FindIdempotencyKey returns the stored record for key, or code NotFound
	// when the key was never stored (including a rejected write, which stores
	// no key).
	FindIdempotencyKey(ctx context.Context, key string) (IdempotencyRecord, error)
	// InsertIdempotencyKey stores the key once. A second insert with the same
	// key fails with code InvalidInput; the use case decides between returning
	// the stored result and idempotency_conflict.
	InsertIdempotencyKey(ctx context.Context, record IdempotencyRecord) error
	// ReplaceIdempotencyResult rewrites the stored result of an existing key
	// without touching its operation, fingerprint or date. status with
	// cleanup uses it when a replayed key stored an incomplete cleanup and the
	// retry completed it (§14).
	ReplaceIdempotencyResult(ctx context.Context, key string, result []byte) error
}

// ScopeFilter chooses which scopes a text search covers (§15).
type ScopeFilter string

const (
	ScopeFilterProject ScopeFilter = "project"
	ScopeFilterGlobal  ScopeFilter = "global"
	ScopeFilterBoth    ScopeFilter = "both"
)

func (f ScopeFilter) Valid() bool {
	switch f {
	case ScopeFilterProject, ScopeFilterGlobal, ScopeFilterBoth:
		return true
	}
	return false
}

// BriefEntry is the brief index of §12: what a text search, a candidate
// lookup or a topic match returns for one memory. The detail arrives with get.
// ProposalState and ProposalForMemoryID are set only for a proposal.
type BriefEntry struct {
	MemoryID             domain.ID
	ProjectID            domain.ID
	Scope                domain.Scope
	RetrievalCue         string
	MemoryType           domain.MemoryType
	TopicKey             string
	Status               domain.Status
	ProvenanceLevel      domain.ProvenanceLevel
	DecisionConfirmation domain.DecisionConfirmation
	ProposalState        domain.ProposalState
	ProposalForMemoryID  domain.ID
	// PendingProposal marks a memory that has an open approval proposal
	// (§12, §5).
	PendingProposal bool
	// ReplacementLabel is derived from the stored supersedes relations and
	// validity (§10, §12): "superseded" for a replaced memory listed under
	// as_of inside its validity, and "scheduled_replacement" while its
	// replacement starts in the future and the default search still returns it.
	ReplacementLabel domain.ReplacementLabel
	ValidFrom        time.Time
	ValidUntil       *time.Time
}

// DuplicateQuery is the exact-duplicate lookup of §11: the same normalised
// content, memory_type, scope and scope_component, only within the same
// project or between global memories both, and only among memories valid at
// At. ProjectID is required for a project-scoped lookup and empty for a
// global one. Content is the already secret-filtered content; the store
// normalises it. ExcludeMemoryID, when set, keeps that memory out of the
// answer: an update asks for duplicates of its own new version and the memory
// being updated keeps its current version valid until the write lands, so it
// must never match itself.
type DuplicateQuery struct {
	ProjectID       domain.ID
	Content         string
	MemoryType      domain.MemoryType
	Scope           domain.Scope
	ScopeComponent  string
	At              time.Time
	ExcludeMemoryID domain.ID
}

// TopicQuery finds the currently valid memories sharing a normalised
// topic_key: those of ProjectID plus the global ones (§11.1). ProjectID may
// be empty for a global-only lookup. TopicKey is normalised by the store.
type TopicQuery struct {
	ProjectID domain.ID
	TopicKey  string
	At        time.Time
}

// TextQuery is a full-text lookup over the already secret-filtered text of
// every memory version (§12). Text is the raw user query; the store turns it
// into a safe full-text expression. ScopeFilter defaults to both when empty;
// StatusFilter is applied when non-empty; TopicKey is optional and normalised
// by the store; At is the instant validity is computed at; Limit zero means
// no limit and a negative limit is invalid input. IncludeProposals admits the
// proposals with pending_approval or rejected state that a search excludes by
// default.
type TextQuery struct {
	Text         string
	ProjectID    domain.ID
	ScopeFilter  ScopeFilter
	StatusFilter []domain.Status
	TopicKey     string
	At           time.Time
	// AsOf, when set, is the instant validity is computed at instead of At
	// (§10): the replaced memories still valid at that instant are returned
	// labelled superseded. Without it, validity is computed at At and a
	// replaced memory is excluded unless its replacement starts in the future.
	AsOf             *time.Time
	IncludeProposals bool
	Limit            int
}

// SearchRepository reads memories for the E2 lookup operations: exact
// duplicate, shared topic, text candidates and the filtered text search.
type SearchRepository interface {
	// ExactDuplicate returns the id of a currently valid memory that is an
	// exact duplicate of the query (§11), or ok false when there is none. It
	// never crosses to another project: a project lookup sees the same project
	// and the global memories, and a global lookup sees the global memories
	// only.
	ExactDuplicate(ctx context.Context, query DuplicateQuery) (memoryID domain.ID, ok bool, err error)
	// ExactDuplicates returns the ids of every currently valid memory that is
	// an exact duplicate of the query (§11, §13), ordered by memory id, with
	// the same criterion ExactDuplicate applies. It returns an empty slice
	// when there is none.
	ExactDuplicates(ctx context.Context, query DuplicateQuery) ([]domain.ID, error)
	// TopicMatches returns the brief entries of the currently valid memories
	// that share the normalised topic_key of the query within the same project
	// plus the global ones (§11.1). It returns an empty slice when the key is
	// empty or nothing matches.
	TopicMatches(ctx context.Context, query TopicQuery) ([]BriefEntry, error)
	// SearchText returns the brief entries of the memories whose text matches
	// any term of the query (§12), with the filters applied before ordering.
	// Results are ordered by relevance and memory id.
	SearchText(ctx context.Context, query TextQuery) ([]BriefEntry, error)
	// SimilarCandidates returns the brief entries of the similar memories of
	// §11: the same text lookup restricted to memories of the same project or
	// global and currently valid, never a pending or rejected proposal. Unlike
	// SearchText it requires every term of the query to match.
	SimilarCandidates(ctx context.Context, query TextQuery) ([]BriefEntry, error)
}

// Clock returns the current instant in UTC. The domain never reads the system
// clock itself; every date in a record comes from this port.
type Clock interface {
	Now() time.Time
}

// IDGenerator produces a fresh UUIDv7 identifier, orderable by time and unique
// without coordination. It is never called by the domain.
type IDGenerator interface {
	NewID() domain.ID
}

// SecretClass names one class of secret the filter recognises.
type SecretClass string

const (
	SecretAPIKey           SecretClass = "api_key"
	SecretToken            SecretClass = "token"
	SecretPrivateKey       SecretClass = "private_key"
	SecretPassword         SecretClass = "password"
	SecretConnectionString SecretClass = "connection_string"
)

// SecretMatch is one detected secret occurrence. Start and End are byte
// offsets into the UTF-8 text, with Start inclusive and End exclusive, and
// matches never overlap so the text can be rewritten in one pass. It never
// carries the matched value, which must not reach logs or storage.
type SecretMatch struct {
	Start int
	End   int
	Class SecretClass
}

// SecretDetector finds secrets in free text before a write. It is a filter,
// not a guarantee: a false negative stores the value, a false positive an
// innocent mark. Its matches are ordered by Start and never overlap.
type SecretDetector interface {
	Find(text string) []SecretMatch
}

// RepositoryInspector reads Git facts for a path. It never mutates the
// repository. It covers project identity (§8) and the informative commit and
// uncommitted-changes flag of the code state (§9); file fingerprints are
// computed by the core without Git.
type RepositoryInspector interface {
	// CommonDir returns the absolute Git common directory of the repository
	// containing path, or code NotFound when the path is not a repository.
	CommonDir(ctx context.Context, path string) (string, error)
	// WorktreeRoot returns the absolute root of the worktree containing path,
	// or code NotFound when the path is not inside a Git worktree.
	WorktreeRoot(ctx context.Context, path string) (string, error)
	// MainWorktreeRoot returns the absolute root of the main worktree of the
	// repository containing path, or code NotFound when it cannot be
	// determined; it is unknown for a bare repository or a torn worktree.
	MainWorktreeRoot(ctx context.Context, path string) (string, error)
	// RemoteHint returns the normalised remote hint of the repository at path,
	// or an empty string when there is no remote. It normalises the remote URL
	// so credentials a URL may carry never appear in the hint, and it is only
	// an indication, never an identity (§8).
	RemoteHint(ctx context.Context, path string) (string, error)
	// HeadCommit returns the commit at HEAD of the worktree containing path,
	// or an empty string when the repository has no commit yet; a folder that
	// is not inside a Git worktree is code NotFound (§9).
	HeadCommit(ctx context.Context, path string) (string, error)
	// WorktreeDirty reports whether the worktree containing path has
	// uncommitted changes, tracked or untracked; a folder that is not inside a
	// Git worktree is code NotFound (§9).
	WorktreeDirty(ctx context.Context, path string) (bool, error)
}
