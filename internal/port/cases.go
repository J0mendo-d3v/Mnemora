package port

import (
	"context"
	"strings"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// CaseRecord is the `pending_cases` row of §3. It is created open and closed
// once with a resolution; a case is never deleted (§3, §14). ProjectID is the
// project the case belongs to and is empty for a case that belongs to no
// project (for example a contradiction between two global memories).
type CaseRecord struct {
	ID             domain.ID
	Version        int
	Actor          domain.Actor
	CreatedAt      time.Time
	Kind           domain.CaseKind
	CauseCode      domain.CaseCause
	ProjectID      domain.ID
	MemoryID       domain.ID
	SecondMemoryID domain.ID
	Reason         string
	ProposedChange string
	ProposedFields []string
	MissingFields  []string
	// ProposedForMemoryID and ProposedForVersion name the memory and exact
	// version a proposal refers to; they are set together or both absent.
	ProposedForMemoryID domain.ID
	ProposedForVersion  int
	Status              domain.CaseStatus
	Resolution          domain.CaseResolution
	ResolutionReason    string
	ResolvedBy          domain.Actor
	ResolvedAt          *time.Time
}

// Validate checks the invariants of a pending case: the closed value sets of
// §3, the cause and resolution that belong to its kind, the contradiction pair
// and reason, the proposal pair, and the closure fields.
func (r CaseRecord) Validate() error {
	if r.ID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "id", nil)
	}
	if r.Version < 0 {
		return domain.NewError(domain.CodeInvalidInput, "version", nil)
	}
	if !r.Kind.Valid() {
		return domain.NewError(domain.CodeInvalidInput, "kind", nil)
	}
	if !r.CauseCode.Valid() {
		return domain.NewError(domain.CodeInvalidInput, "cause_code", nil)
	}
	if !r.CauseCode.ValidFor(r.Kind) {
		return domain.NewError(domain.CodeInvalidInput, "cause_code", nil)
	}
	if !r.Status.Valid() {
		return domain.NewError(domain.CodeInvalidInput, "status", nil)
	}
	if err := r.Actor.Validate(); err != nil {
		return err
	}
	if r.CreatedAt.IsZero() {
		return domain.NewError(domain.CodeInvalidInput, "created_at", nil)
	}
	if r.MemoryID.IsEmpty() && (r.Kind == domain.CaseKindApproval || r.Kind == domain.CaseKindSuccession) {
		return domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	if r.ProjectID.IsEmpty() && r.Kind == domain.CaseKindMechanical &&
		r.CauseCode != domain.CaseCauseDuplicate {
		// A mechanical case belongs to the project whose memory it curates. The
		// duplicate case between two global memories belongs to no project and
		// is listed in every project (§13, §15, D-E6-2).
		return domain.NewError(domain.CodeInvalidInput, "project_id", nil)
	}
	if r.Kind == domain.CaseKindContradiction || (r.Kind == domain.CaseKindMechanical && r.CauseCode == domain.CaseCauseDuplicate) {
		// The mandatory pair of the mechanical duplicate case is a rule for
		// new rows, in the schema and here: a valid v4 file may hold unpaired
		// legacy rows, which stay readable and closable and are never
		// rewritten (§13, D-E6-4).
		if r.Kind == domain.CaseKindContradiction || r.Status == domain.CaseStatusOpen {
			if r.MemoryID.IsEmpty() {
				return domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
			}
			if r.SecondMemoryID.IsEmpty() {
				return domain.NewError(domain.CodeInvalidInput, "second_memory_id", nil)
			}
			if r.SecondMemoryID == r.MemoryID {
				return domain.NewError(domain.CodeInvalidInput, "second_memory_id", nil)
			}
		}
	}
	if r.Kind == domain.CaseKindContradiction {
		// A contradiction needs the reason the client declared, except when it
		// is closed by deletion: memory_deleted clears the reason and keeps
		// only ids, dates, kind, cause_code and actor (§14), as the schema does.
		deleted := r.Status == domain.CaseStatusClosed && r.Resolution == domain.CaseResolutionMemoryDeleted
		if !deleted && strings.TrimSpace(r.Reason) == "" {
			return domain.NewError(domain.CodeInvalidInput, "reason", nil)
		}
	}
	if r.ProposedForMemoryID.IsEmpty() != (r.ProposedForVersion == 0) {
		if r.ProposedForMemoryID.IsEmpty() {
			return domain.NewError(domain.CodeInvalidInput, "proposed_for_memory_id", nil)
		}
		return domain.NewError(domain.CodeInvalidInput, "proposed_for_version", nil)
	}
	if !r.ProposedForMemoryID.IsEmpty() && r.ProposedForVersion < 1 {
		return domain.NewError(domain.CodeInvalidInput, "proposed_for_version", nil)
	}

	switch r.Status {
	case domain.CaseStatusOpen:
		if r.Resolution != "" {
			return domain.NewError(domain.CodeInvalidInput, "resolution", nil)
		}
		if strings.TrimSpace(r.ResolutionReason) != "" {
			return domain.NewError(domain.CodeInvalidInput, "resolution_reason", nil)
		}
		if r.ResolvedAt != nil {
			return domain.NewError(domain.CodeInvalidInput, "resolved_at", nil)
		}
		if r.ResolvedBy != (domain.Actor{}) {
			return domain.NewError(domain.CodeInvalidInput, "resolved_by_actor_kind", nil)
		}
	case domain.CaseStatusClosed:
		if !r.Resolution.Valid() {
			return domain.NewError(domain.CodeInvalidInput, "resolution", nil)
		}
		if !r.Resolution.ValidFor(r.Kind) {
			return domain.NewError(domain.CodeInvalidInput, "resolution", nil)
		}
		if r.ResolvedAt == nil || r.ResolvedAt.IsZero() {
			return domain.NewError(domain.CodeInvalidInput, "resolved_at", nil)
		}
		if err := validateResolver(r.ResolvedBy); err != nil {
			return err
		}
		if r.Resolution == domain.CaseResolutionMemoryDeleted {
			// §14: a case closed by deletion keeps only ids, dates, kind,
			// cause_code and actor, without content, proposals or reasons.
			if strings.TrimSpace(r.ResolutionReason) != "" {
				return domain.NewError(domain.CodeInvalidInput, "resolution_reason", nil)
			}
			if strings.TrimSpace(r.Reason) != "" {
				return domain.NewError(domain.CodeInvalidInput, "reason", nil)
			}
			if strings.TrimSpace(r.ProposedChange) != "" {
				return domain.NewError(domain.CodeInvalidInput, "proposed_change", nil)
			}
			if len(r.ProposedFields) > 0 {
				return domain.NewError(domain.CodeInvalidInput, "proposed_fields", nil)
			}
			if len(r.MissingFields) > 0 {
				return domain.NewError(domain.CodeInvalidInput, "missing_fields", nil)
			}
			if !r.ProposedForMemoryID.IsEmpty() || r.ProposedForVersion != 0 {
				return domain.NewError(domain.CodeInvalidInput, "proposed_for_memory_id", nil)
			}
		} else if strings.TrimSpace(r.ResolutionReason) == "" {
			return domain.NewError(domain.CodeInvalidInput, "resolution_reason", nil)
		}
	}
	return nil
}

// validateResolver validates the actor that resolved a case, naming the
// resolved_by_* column that is wrong.
func validateResolver(actor domain.Actor) error {
	if err := actor.Validate(); err != nil {
		var de *domain.Error
		if domain.IsCode(err, domain.CodeInvalidInput) {
			// Actor.Validate names actor_kind, person_id, agent_id or
			// device_id; the case columns carry the resolved_by_ prefix.
			field := "actor_kind"
			if e, ok := err.(*domain.Error); ok {
				de = e
				field = e.Field
			}
			_ = de
			return domain.NewError(domain.CodeInvalidInput, "resolved_by_"+field, nil)
		}
		return err
	}
	return nil
}

// CaseClosure is the input of closing one open case (§3). ResolutionReason is
// required except when the memory is deleted (memory_deleted), which clears
// the reason and the case load instead.
type CaseClosure struct {
	CaseID           domain.ID
	Resolution       domain.CaseResolution
	ResolutionReason string
	Actor            domain.Actor
	ResolvedAt       time.Time
}

// Validate checks the closure input. The resolution is checked against the
// case kind by the store, which reads the case first.
func (c CaseClosure) Validate() error {
	if c.CaseID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "case_id", nil)
	}
	if !c.Resolution.Valid() {
		return domain.NewError(domain.CodeInvalidInput, "resolution", nil)
	}
	if c.Resolution != domain.CaseResolutionMemoryDeleted && strings.TrimSpace(c.ResolutionReason) == "" {
		return domain.NewError(domain.CodeInvalidInput, "resolution_reason", nil)
	}
	if err := c.Actor.Validate(); err != nil {
		return err
	}
	if c.ResolvedAt.IsZero() {
		return domain.NewError(domain.CodeInvalidInput, "resolved_at", nil)
	}
	return nil
}

// CaseRepository reads and writes the pending_cases rows of §3. A case is
// inserted open and closed once; it is never deleted.
type CaseRepository interface {
	// InsertCase stores a new open case with the id the caller assigned. A
	// second open case for the same (kind, cause_code, memory_id), or for the
	// same unordered contradiction pair, fails with code InvalidInput.
	InsertCase(ctx context.Context, record CaseRecord) error
	// GetCase returns the case by id, or code NotFound. A non-empty projectID
	// returns only a case of that project, never another project's case; an
	// empty projectID addresses the case by its id alone (resolve receives no
	// project).
	GetCase(ctx context.Context, caseID, projectID domain.ID) (CaseRecord, error)
	// ListOpenCases returns the open cases ordered by creation time and id. A
	// non-empty projectID returns only that project's cases, never another
	// project's; an empty projectID lists the open cases of every project
	// (pending with no project filter). An empty kind applies no kind filter.
	ListOpenCases(ctx context.Context, projectID domain.ID, kind domain.CaseKind) ([]CaseRecord, error)
	// CasesOfMemory returns every case that names the memory, open and closed,
	// whether as memory_id or as second_memory_id, ordered by creation time and
	// id. It returns an empty slice for a memory with no cases. It is the read
	// behind the open cases of get and the cases of history; the memory itself
	// already limits visibility, so there is no project filter.
	CasesOfMemory(ctx context.Context, memoryID domain.ID) ([]CaseRecord, error)
	// FindOpenCaseByCause returns the open case of the given cause over the
	// memory, or code NotFound. An empty projectID looks only among cases with
	// no project; a non-empty one never returns another project's case.
	FindOpenCaseByCause(ctx context.Context, projectID domain.ID, cause domain.CaseCause, memoryID domain.ID) (CaseRecord, error)
	// FindOpenCaseByPair returns the open contradiction case of the unordered
	// pair, or code NotFound. An empty projectID looks only among cases with no
	// project; a non-empty one never returns another project's case.
	FindOpenCaseByPair(ctx context.Context, projectID domain.ID, firstMemoryID, secondMemoryID domain.ID) (CaseRecord, error)
	// CloseCase closes an open case with its resolution, resolver and date,
	// incrementing its version, and returns the stored case. Closing a missing
	// case fails with code NotFound, a closed one with code InvalidInput, and
	// a resolution that does not belong to the case kind with code
	// InvalidInput. A memory_deleted closure clears the case load and reason.
	CloseCase(ctx context.Context, closure CaseClosure) (CaseRecord, error)
	// MoveOpenCaseVersion moves an open case's proposed_for_version forward to
	// a newer version of the same memory; see the use case for the error contract.
	MoveOpenCaseVersion(ctx context.Context, caseID domain.ID, version int) (CaseRecord, error)
	// OpenContradictionLabels returns the open contradiction cases that touch
	// one of the memories, as visible from projectID: the case belongs to that
	// project (or to no project when both memories are global, when projectID
	// is empty) and the pair is of that project or global. Another project's
	// case is never returned. It returns an empty slice when nothing matches.
	OpenContradictionLabels(ctx context.Context, projectID domain.ID, memoryIDs []domain.ID) ([]ContradictionLabel, error)
}

// ContradictionLabel is an open contradiction case as get and search show it
// (§5, §12): the case id, the unordered pair of memories and the reason the
// client declared. It carries no resolver and no closure.
type ContradictionLabel struct {
	CaseID         domain.ID
	MemoryID       domain.ID
	SecondMemoryID domain.ID
	Reason         string
}

// RelationRecord is one immutable `relations` row of §3. Supersedes points
// from the new memory to the replaced one; contradicts is symmetric and
// requires a non-empty reason.
type RelationRecord struct {
	ID           domain.ID
	Version      int
	Actor        domain.Actor
	CreatedAt    time.Time
	RelationType domain.RelationType
	FromMemoryID domain.ID
	ToMemoryID   domain.ID
	Reason       string
}

// Validate checks the invariants of a relation: a known type, two distinct
// memories and a non-empty reason for contradicts.
func (r RelationRecord) Validate() error {
	if r.ID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "id", nil)
	}
	if r.Version != 0 && r.Version != 1 {
		return domain.NewError(domain.CodeInvalidInput, "version", nil)
	}
	if !r.RelationType.Valid() {
		return domain.NewError(domain.CodeInvalidInput, "relation_type", nil)
	}
	if r.FromMemoryID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "from_memory_id", nil)
	}
	if r.ToMemoryID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "to_memory_id", nil)
	}
	if r.ToMemoryID == r.FromMemoryID {
		return domain.NewError(domain.CodeInvalidInput, "to_memory_id", nil)
	}
	if r.RelationType == domain.RelationTypeContradicts && strings.TrimSpace(r.Reason) == "" {
		return domain.NewError(domain.CodeInvalidInput, "reason", nil)
	}
	if err := r.Actor.Validate(); err != nil {
		return err
	}
	if r.CreatedAt.IsZero() {
		return domain.NewError(domain.CodeInvalidInput, "created_at", nil)
	}
	return nil
}

// RelationRepository writes and reads the relations rows of §3. Relations are
// append-only.
type RelationRepository interface {
	// InsertRelation stores an immutable relation. A missing memory fails with
	// code NotFound; a contradicts relation for a pair that already has an open
	// contradiction case fails with code InvalidInput.
	InsertRelation(ctx context.Context, record RelationRecord) error
	// ListRelations returns the relations touching the memory, ordered by
	// creation time and id, as visible from projectID: both memories must be
	// of that project or global, so a relation with another project's memory
	// is never returned. An empty projectID sees only global memories.
	ListRelations(ctx context.Context, memoryID, projectID domain.ID) ([]RelationRecord, error)
	// TraverseRelations walks the relations graph from Query.MemoryID up to
	// Query.Depth hops in Query.Direction, within the visibility of the
	// starting memory's project, and returns the traversable memories reached
	// with the relation edges followed (an edge to a non-traversable stop
	// carries the status that excluded it) and whether more nodes or more
	// edges exist than Query.Limit.
	TraverseRelations(ctx context.Context, query TraverseQuery) (TraverseResult, error)
}

// TraverseQuery is the graph walk of `traverse` (§15): starting memory, hop
// limit, direction, query instant and row limit. Depth and Limit arrive
// already validated against the domain bounds. A hop is one relation edge from
// a memory already reached; only active, in-force, visible memories are
// expanded, so a preliminary, superseded or expired memory is reported as an
// excluded stop and its relations are never followed. The starting memory is
// the root of the walk and is not part of the nodes returned.
type TraverseQuery struct {
	MemoryID  domain.ID
	Depth     int
	Direction domain.TraverseDirection
	At        time.Time
	Limit     int
}

// TraverseNode is one memory reached by the walk: its identity, the first hop
// that reached it and the brief fields of its current version. Content is set
// for every returned node.
type TraverseNode struct {
	MemoryID     domain.ID
	Depth        int
	Status       domain.Status
	MemoryType   domain.MemoryType
	Scope        domain.Scope
	ProjectID    domain.ID
	RetrievalCue string
	Content      string
}

// TraverseEdge is one relation edge the walk followed: the stored relation
// fields and, when the edge reaches a memory the traversal does not include
// (preliminary, superseded, expired or a replacement candidate under
// proposal), the status that excluded it.
type TraverseEdge struct {
	RelationID   domain.ID
	RelationType domain.RelationType
	FromMemoryID domain.ID
	ToMemoryID   domain.ID
	Reason       string
	Excluded     domain.Status
}

// TraverseResult is the answer of the store's graph walk: the reached nodes in
// breadth-first order, the relation edges that led to them (including closing
// edges of cycles and edges marked with the status that excluded a stop), and
// whether the row limit cut the nodes or the edges short. Nodes and edges never
// name a memory of another project.
type TraverseResult struct {
	Nodes     []TraverseNode
	Edges     []TraverseEdge
	Truncated bool
}

// EvidenceRecord is one immutable `evidence` row of §3. Origin is assigned by
// the core from the entry point, never accepted from a client (§6).
type EvidenceRecord struct {
	ID             domain.ID
	Version        int
	Actor          domain.Actor
	CreatedAt      time.Time
	MemoryID       domain.ID
	AddedAtVersion int
	Kind           domain.EvidenceKind
	Origin         domain.EvidenceOrigin
	Command        string
	ExitCode       *int
	Commit         string
	CapturedAt     *time.Time
	FilePath       string
	Fingerprint    string
	Excerpt        string
	URL            string
	SourceName     string
	SourceVersion  string
	RetrievedAt    *time.Time
}

// Validate checks the invariants of an evidence row: a known kind and origin
// that the core allows for that kind, and the fields each verifiable kind
// requires (§6).
func (r EvidenceRecord) Validate() error {
	if r.ID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "id", nil)
	}
	if r.Version != 0 && r.Version != 1 {
		return domain.NewError(domain.CodeInvalidInput, "version", nil)
	}
	if err := r.Actor.Validate(); err != nil {
		return err
	}
	if r.CreatedAt.IsZero() {
		return domain.NewError(domain.CodeInvalidInput, "created_at", nil)
	}
	if r.MemoryID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	if r.AddedAtVersion < 1 {
		return domain.NewError(domain.CodeInvalidInput, "added_at_version", nil)
	}
	if !r.Kind.Valid() {
		return domain.NewError(domain.CodeInvalidInput, "kind", nil)
	}
	if !r.Origin.Valid() {
		return domain.NewError(domain.CodeInvalidInput, "origin", nil)
	}
	if !r.Kind.AllowsOrigin(r.Origin) {
		return domain.NewError(domain.CodeInvalidInput, "origin", nil)
	}
	switch r.Kind {
	case domain.EvidenceCommandResult:
		if strings.TrimSpace(r.Command) == "" {
			return domain.NewError(domain.CodeInvalidInput, "command", nil)
		}
		if r.ExitCode == nil {
			return domain.NewError(domain.CodeInvalidInput, "exit_code", nil)
		}
		if strings.TrimSpace(r.Commit) == "" {
			return domain.NewError(domain.CodeInvalidInput, "commit", nil)
		}
		if r.CapturedAt == nil {
			return domain.NewError(domain.CodeInvalidInput, "captured_at", nil)
		}
	case domain.EvidenceFileExcerpt:
		if strings.TrimSpace(r.FilePath) == "" {
			return domain.NewError(domain.CodeInvalidInput, "file_path", nil)
		}
		if strings.TrimSpace(r.Commit) == "" {
			return domain.NewError(domain.CodeInvalidInput, "commit", nil)
		}
		if strings.TrimSpace(r.Excerpt) == "" {
			return domain.NewError(domain.CodeInvalidInput, "excerpt", nil)
		}
		if strings.TrimSpace(r.Fingerprint) == "" {
			return domain.NewError(domain.CodeInvalidInput, "fingerprint", nil)
		}
	case domain.EvidenceURL:
		if strings.TrimSpace(r.URL) == "" {
			return domain.NewError(domain.CodeInvalidInput, "url", nil)
		}
	}
	return nil
}

// EvidenceRepository writes and reads the evidence rows of §3. Evidence is
// append-only.
type EvidenceRepository interface {
	// InsertEvidence stores an immutable evidence row. A missing memory or
	// version fails with code NotFound.
	InsertEvidence(ctx context.Context, record EvidenceRecord) error
	// ListEvidence returns the evidence of the memory ordered by the version
	// it was added at, creation time and id, as visible from projectID: the
	// memory must be of that project or global, so another project's evidence
	// is never returned. An empty projectID sees only a global memory.
	ListEvidence(ctx context.Context, memoryID, projectID domain.ID) ([]EvidenceRecord, error)
}

// CodeStateFileRecord is one `code_state_files` row of §3: the fingerprint
// Mnemora computed for one relevant file of an immutable version (§9). The
// file path is relative to the worktree of the memory and already passed the
// secret filter.
type CodeStateFileRecord struct {
	MemoryVersionID domain.ID
	FilePath        string
	Fingerprint     string
}

// Validate checks the invariants of a code_state_files row: it names its
// version, a file path and a fingerprint, each non-blank.
func (r CodeStateFileRecord) Validate() error {
	if r.MemoryVersionID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "memory_version_id", nil)
	}
	if strings.TrimSpace(r.FilePath) == "" {
		return domain.NewError(domain.CodeInvalidInput, "file_path", nil)
	}
	if strings.TrimSpace(r.Fingerprint) == "" {
		return domain.NewError(domain.CodeInvalidInput, "fingerprint", nil)
	}
	return nil
}

// CodeStateRepository writes and reads the code state per file of a version
// (§3, §9). Rows are append-only with their immutable version and follow it
// when a memory is deleted (§14).
type CodeStateRepository interface {
	// InsertCodeStateFiles stores the code state files of one immutable
	// version, identified by versionID. Every record must name that version
	// and pass Validate, and the version must exist; a second row for the same
	// path fails with code InvalidInput. Nothing is stored when any row fails.
	InsertCodeStateFiles(ctx context.Context, versionID domain.ID, files []CodeStateFileRecord) error
	// ListCodeStateFiles returns the code state files of the version ordered
	// by file path ascending. It returns an empty slice for a version with no
	// rows or an unknown version id.
	ListCodeStateFiles(ctx context.Context, versionID domain.ID) ([]CodeStateFileRecord, error)
}
