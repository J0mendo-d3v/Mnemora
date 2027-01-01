package app

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"sort"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// DeletePreviewRequest is the input of delete_preview (§15): the memory whose
// loss is previewed. Actor kind is fixed by the entry point (D8).
type DeletePreviewRequest struct {
	Actor    domain.Actor
	MemoryID domain.ID
}

// DeleteLink is how a linked memory relates to the previewed memory (§14).
type DeleteLink string

const (
	// DeleteLinkReplaced: this memory replaced the linked one.
	DeleteLinkReplaced DeleteLink = "replaced"
	// DeleteLinkReplacement: the linked memory replaced this one.
	DeleteLinkReplacement DeleteLink = "replacement"
	// DeleteLinkCandidate: the linked memory is a candidate proposed for this
	// one.
	DeleteLinkCandidate DeleteLink = "candidate"
	// DeleteLinkProposedFor: an open case on the linked memory proposes this
	// one.
	DeleteLinkProposedFor DeleteLink = "proposed_for"
	// DeleteLinkContradiction: a contradicts relation joins the two.
	DeleteLinkContradiction DeleteLink = "contradiction"
	// DeleteLinkRelated: a relates_to relation joins the two.
	DeleteLinkRelated DeleteLink = "related"
)

// LinkedMemory is one memory the user sees before confirming a deletion, with
// its content so the person can decide (§14, D-E5-3).
type LinkedMemory struct {
	MemoryID      domain.ID
	Link          DeleteLink
	Content       string
	Status        domain.Status
	ProposalState domain.ProposalState
}

// DeletePreviewResult is what delete_preview answers (§14, §15): what is lost
// and what is kept, the counts, the linked memories, how many linked memories
// of another project were hidden, and the state mark delete requires. The mark
// is never stored.
type DeletePreviewResult struct {
	MemoryID        domain.ID
	CurrentVersion  int
	Content         string
	MemoryType      domain.MemoryType
	Status          domain.Status
	Scope           domain.Scope
	VersionCount    int
	EvidenceCount   int
	RelationCount   int
	OpenCaseCount   int
	ClosedCaseCount int
	Linked          []LinkedMemory
	HiddenLinked    int
	StateMark       string
	// Effects are what deleting this memory does to the previous memories it
	// replaced (annulled or succession), computed in the same read state.
	Effects []DeleteEffect
}

// deleteState is the canonical input of the state mark: ids and numbers only,
// never content. delete and delete_preview both build it from the same reads.
type deleteState struct {
	MemoryID       domain.ID `json:"memory_id"`
	RowVersion     int       `json:"row_version"`
	CurrentVersion int       `json:"current_version"`
	EvidenceIDs    []string  `json:"evidence_ids"`
	Cases          []string  `json:"cases"`
	RelationIDs    []string  `json:"relation_ids"`
	Candidates     []string  `json:"candidates"`
	NamingCases    []string  `json:"naming_cases"`
	Effects        []string  `json:"effects"`
}

// deleteStateMark returns the hex SHA-256 of the canonical JSON of the state:
// every list sorted, so the same state always gives the same mark. It carries
// only ids and numbers, never content, and it is never stored.
func deleteStateMark(state deleteState) (string, error) {
	canonical := deleteState{
		MemoryID:       state.MemoryID,
		RowVersion:     state.RowVersion,
		CurrentVersion: state.CurrentVersion,
		EvidenceIDs:    sortedCopy(state.EvidenceIDs),
		Cases:          sortedCopy(state.Cases),
		RelationIDs:    sortedCopy(state.RelationIDs),
		Candidates:     sortedCopy(state.Candidates),
		NamingCases:    sortedCopy(state.NamingCases),
		Effects:        sortedCopy(state.Effects),
	}
	encoded, err := json.Marshal(canonical)
	if err != nil {
		return "", fmt.Errorf("encode delete state: %w", err)
	}
	sum := sha256.Sum256(encoded)
	return hex.EncodeToString(sum[:]), nil
}

// sortedCopy returns a sorted copy of values, always non-nil so the canonical
// JSON of an empty list is [] and never null.
func sortedCopy(values []string) []string {
	out := make([]string, len(values))
	copy(out, values)
	sort.Strings(out)
	return out
}

// deletePreview is the read-only preview of a permanent deletion (§14, §15).
// Only a person through the trusted entry point may call it: anyone else gets
// forbidden on memory_id before any other validation, the actor's included
// (T38c, D-E5-14). It runs one read transaction and never writes.
func (d Dependencies) deletePreview(ctx context.Context, req DeletePreviewRequest, trusted bool) (DeletePreviewResult, error) {
	if !trusted || req.Actor.Kind != domain.ActorPerson {
		return DeletePreviewResult{}, domain.NewError(domain.CodeForbidden, "memory_id", nil)
	}
	if err := req.Actor.Validate(); err != nil {
		return DeletePreviewResult{}, err
	}
	if req.MemoryID.IsEmpty() {
		return DeletePreviewResult{}, domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}

	var out DeletePreviewResult
	err := d.Store.WithinReadTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		state, err := d.readDeleteState(ctx, tx, req.MemoryID, d.now())
		if err != nil {
			return err
		}
		linked, hidden, err := d.deleteLinked(ctx, tx, state.record, state.relations, state.candidates, state.naming)
		if err != nil {
			return err
		}
		out = DeletePreviewResult{
			MemoryID:        state.record.ID,
			CurrentVersion:  state.record.CurrentVersion,
			Content:         state.version.Content(),
			MemoryType:      state.record.MemoryType,
			Status:          state.record.Status,
			Scope:           state.record.Scope,
			VersionCount:    len(state.versions),
			EvidenceCount:   len(state.evidenceIDs),
			RelationCount:   len(state.relations),
			OpenCaseCount:   state.openCases,
			ClosedCaseCount: state.closedCases,
			Linked:          linked,
			HiddenLinked:    hidden,
			StateMark:       state.stateMark,
			Effects:         state.effects,
		}
		return nil
	})
	if err != nil {
		return DeletePreviewResult{}, err
	}
	return out, nil
}

// deleteReadState is everything the deletion preview and the deletion read
// about one memory inside their transaction, together with the state mark
// both compare: ids and numbers only, never content.
type deleteReadState struct {
	record      port.MemoryRecord
	version     domain.MemoryVersion
	versions    []domain.MemoryVersion
	evidenceIDs []domain.ID
	relations   []port.RelationRecord
	cases       []port.CaseRecord
	candidates  []port.MemoryRecord
	naming      []port.CaseRecord
	openCases   int
	closedCases int
	stateMark   string
	effects     []DeleteEffect
}

// readDeleteState reads the whole state of one memory from the store: the row,
// its versions, every evidence id, every relation, its cases, the candidates
// proposing it and the open cases naming it, and builds the state mark. It is
// shared by delete_preview and delete so both see exactly the same state.
func (d Dependencies) readDeleteState(ctx context.Context, tx port.MemoryTx, memoryID domain.ID, now time.Time) (deleteReadState, error) {
	record, err := tx.CurrentMemory(ctx, memoryID)
	if err != nil {
		return deleteReadState{}, notFoundField(err, "memory_id")
	}
	version, err := tx.Version(ctx, record.ID, record.CurrentVersion)
	if err != nil {
		return deleteReadState{}, err
	}
	versions, err := tx.Versions(ctx, record.ID)
	if err != nil {
		return deleteReadState{}, err
	}
	evidenceIDs, err := tx.AllEvidenceIDsOf(ctx, record.ID)
	if err != nil {
		return deleteReadState{}, err
	}
	relations, err := tx.AllRelationsOf(ctx, record.ID)
	if err != nil {
		return deleteReadState{}, err
	}
	cases, err := tx.CasesOfMemory(ctx, record.ID)
	if err != nil {
		return deleteReadState{}, err
	}
	candidates, err := tx.CandidatesFor(ctx, record.ID)
	if err != nil {
		return deleteReadState{}, err
	}
	naming, err := tx.ReplacementCasesNaming(ctx, record.ID)
	if err != nil {
		return deleteReadState{}, err
	}
	effects, err := d.deleteEffects(ctx, tx, record, now)
	if err != nil {
		return deleteReadState{}, err
	}

	state := deleteState{
		MemoryID:       record.ID,
		RowVersion:     record.Version,
		CurrentVersion: record.CurrentVersion,
	}
	for _, evidenceID := range evidenceIDs {
		state.EvidenceIDs = append(state.EvidenceIDs, string(evidenceID))
	}
	openCases, closedCases := 0, 0
	for _, c := range cases {
		if c.Status == domain.CaseStatusOpen {
			openCases++
		} else {
			closedCases++
		}
		state.Cases = append(state.Cases,
			fmt.Sprintf("%s:%d:%s", c.ID, c.Version, c.Status))
	}
	for _, rel := range relations {
		state.RelationIDs = append(state.RelationIDs, string(rel.ID))
	}
	for _, candidate := range candidates {
		state.Candidates = append(state.Candidates,
			fmt.Sprintf("%s:%d", candidate.ID, candidate.Version))
	}
	for _, c := range naming {
		state.NamingCases = append(state.NamingCases,
			fmt.Sprintf("%s:%d", c.ID, c.Version))
	}
	for _, effect := range effects {
		state.Effects = append(state.Effects, fmt.Sprintf("%s:%s", effect.Effect, effect.MemoryID))
	}
	mark, err := deleteStateMark(state)
	if err != nil {
		return deleteReadState{}, err
	}
	return deleteReadState{
		record:      record,
		version:     version,
		versions:    versions,
		evidenceIDs: evidenceIDs,
		relations:   relations,
		cases:       cases,
		candidates:  candidates,
		naming:      naming,
		openCases:   openCases,
		closedCases: closedCases,
		stateMark:   mark,
		effects:     effects,
	}, nil
}

// deleteLinked builds the linked memories the user sees before confirming
// (§14, D-E5-3): one entry per (memory, link), no duplicates, ordered by link
// then id. A linked memory is visible only when it is global or belongs to the
// same project as the previewed memory; otherwise it is not listed and counts
// once in hidden.
func (d Dependencies) deleteLinked(
	ctx context.Context,
	tx port.MemoryTx,
	record port.MemoryRecord,
	relations []port.RelationRecord,
	candidates []port.MemoryRecord,
	naming []port.CaseRecord,
) ([]LinkedMemory, int, error) {
	type key struct {
		memoryID domain.ID
		link     DeleteLink
	}
	type target struct {
		memoryID domain.ID
		link     DeleteLink
	}
	var targets []target
	for _, rel := range relations {
		var other domain.ID
		var link DeleteLink
		switch rel.RelationType {
		case domain.RelationTypeSupersedes:
			if rel.FromMemoryID == record.ID {
				other = rel.ToMemoryID
				link = DeleteLinkReplaced
			} else {
				other = rel.FromMemoryID
				link = DeleteLinkReplacement
			}
		case domain.RelationTypeContradicts:
			other = otherSide(rel, record.ID)
			link = DeleteLinkContradiction
		default:
			other = otherSide(rel, record.ID)
			link = DeleteLinkRelated
		}
		if other.IsEmpty() {
			continue
		}
		targets = append(targets, target{memoryID: other, link: link})
	}
	for _, candidate := range candidates {
		targets = append(targets, target{memoryID: candidate.ID, link: DeleteLinkCandidate})
	}
	for _, c := range naming {
		if c.MemoryID.IsEmpty() {
			continue
		}
		targets = append(targets, target{memoryID: c.MemoryID, link: DeleteLinkProposedFor})
	}

	seen := make(map[key]bool, len(targets))
	linked := make([]LinkedMemory, 0, len(targets))
	hidden := 0
	for _, t := range targets {
		k := key{memoryID: t.memoryID, link: t.link}
		if seen[k] {
			continue
		}
		seen[k] = true
		other, err := tx.CurrentMemory(ctx, t.memoryID)
		if err != nil {
			if domain.IsCode(err, domain.CodeNotFound) {
				continue
			}
			return nil, 0, err
		}
		if !linkedMemoryVisible(record, other) {
			hidden++
			continue
		}
		version, err := tx.Version(ctx, other.ID, other.CurrentVersion)
		if err != nil {
			return nil, 0, err
		}
		linked = append(linked, LinkedMemory{
			MemoryID:      other.ID,
			Link:          t.link,
			Content:       version.Content(),
			Status:        other.Status,
			ProposalState: other.ProposalState,
		})
	}
	sort.Slice(linked, func(i, j int) bool {
		if linked[i].Link != linked[j].Link {
			return linked[i].Link < linked[j].Link
		}
		return linked[i].MemoryID < linked[j].MemoryID
	})
	return linked, hidden, nil
}

// otherSide returns the memory at the other end of a relation.
func otherSide(rel port.RelationRecord, memoryID domain.ID) domain.ID {
	if rel.FromMemoryID == memoryID {
		return rel.ToMemoryID
	}
	return rel.FromMemoryID
}

// linkedMemoryVisible reports whether a linked memory may be shown next to the
// previewed memory: it must be global or belong to the same project (§14).
func linkedMemoryVisible(record, other port.MemoryRecord) bool {
	if other.Scope == domain.ScopeGlobal {
		return true
	}
	return !record.ProjectID.IsEmpty() && other.ProjectID == record.ProjectID
}
