package app

import (
	"context"
	"sort"
	"strings"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// SignalReason names why a memory appears in the curation signals (§13).
type SignalReason string

const (
	// SignalIsolated marks an in-force memory without entities or relations.
	SignalIsolated SignalReason = "isolated"
	// SignalEmptyEntities marks a memory whose entities list is empty.
	SignalEmptyEntities SignalReason = "empty_entities"
	// SignalEmptyEvidence marks a memory whose evidence list is empty.
	SignalEmptyEvidence SignalReason = "empty_evidence"
)

// SignalMemory is one memory of the signals, once, with its reasons (§13,
// D-E6-7).
type SignalMemory struct {
	MemoryID domain.ID
	Reasons  []SignalReason
}

// SharedTopicKey is one topic_key carried by several in-force memories of the
// same project, or by several global ones (§11.1, §13). A project's memories
// and the global ones never group together, and two projects never share a
// group.
type SharedTopicKey struct {
	TopicKey  string
	MemoryIDs []domain.ID
}

// Signals is the signal list of status with curate (§13): each list returns at
// most SignalListLimit entries in a stable order and reports the complete
// total.
type Signals struct {
	Memories             []SignalMemory
	TotalMemories        int
	SharedTopicKeys      []SharedTopicKey
	TotalSharedTopicKeys int
}

// SignalListLimit is the maximum number of entries each signal list returns
// (§13, D-E6-7).
const SignalListLimit = 100

// statusCurate is status with curate: true (§13, §15, D-E6-3): the mechanical
// curation of the scope in one write transaction, returning the open cases
// and the signals. It needs no idempotency key because it is idempotent by
// construction: at most one open case per cause and subject, and running it
// twice changes nothing. With path it covers the linked project and the global
// memories, an unlinked path covers only the globals and never creates a
// project; without path a person covers everything and an agent receives
// invalid_input on path.
func (d Dependencies) statusCurate(ctx context.Context, req StatusRequest, result StatusResult) (StatusResult, error) {
	if strings.TrimSpace(req.IdempotencyKey) != "" {
		return StatusResult{}, domain.NewError(domain.CodeInvalidInput, "idempotency_key", nil)
	}
	if strings.TrimSpace(req.Path) == "" && req.Actor.Kind != domain.ActorPerson {
		return StatusResult{}, domain.NewError(domain.CodeInvalidInput, "path", nil)
	}
	if req.ConfirmProjectLink != nil {
		return StatusResult{}, domain.NewError(domain.CodeInvalidInput, "confirm_project_link", nil)
	}

	hasPath := strings.TrimSpace(req.Path) != ""
	var resolved ResolvedPath
	var inspectErr error
	if hasPath {
		resolved, inspectErr = d.inspect(ctx, req.Path)
	}

	now := d.now()
	err := d.Store.WithinTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		if hasPath {
			project, err := d.resolvePathResolved(ctx, tx, req.Path, resolved, inspectErr)
			if err != nil {
				return err
			}
			result.Project = project
		}
		projectID := domain.ID("")
		globalsOnly := false
		if result.Project != nil {
			if result.Project.State == ProjectStateLinked {
				projectID = result.Project.ProjectID
			} else {
				globalsOnly = true
			}
		}
		memoryIDs, err := tx.ListCurationMemories(ctx, projectID, globalsOnly)
		if err != nil {
			return err
		}
		// §13: the full mechanical pass over the curated scope in this single
		// transaction. It reuses curateMechanical for every memory, so the
		// order and rules stay the ones the writes apply.
		for _, memoryID := range memoryIDs {
			if err := d.curateMemoryPass(ctx, tx, memoryID, now); err != nil {
				return err
			}
		}
		cases, err := tx.ListOpenCases(ctx, projectID, "")
		if err != nil {
			return err
		}
		curated := make(map[domain.ID]bool, len(memoryIDs))
		for _, id := range memoryIDs {
			curated[id] = true
		}
		out := make([]PendingCase, 0, len(cases))
		for _, record := range cases {
			if globalsOnly && !curated[record.MemoryID] && !record.ProjectID.IsEmpty() {
				// An unlinked path curates only the global memories: a case of a
				// project memory is not part of that answer, while a global
				// memory's case (which carries its origin project) stays.
				continue
			}
			out = append(out, pendingCase(record))
		}
		result.Cases = out
		signals, err := d.collectSignals(ctx, tx, memoryIDs, now)
		if err != nil {
			return err
		}
		result.Signals = signals
		return nil
	})
	if err != nil {
		return StatusResult{}, err
	}
	return result, nil
}

// curateMemoryPass runs the curation of one memory over its full mechanical
// state (§13): the expiry reflection and the full mechanical pass, which reuses
// curateMechanical for incomplete_memory and duplicate, opens and closes the
// broken_reference and entity_missing cases, and never deletes a memory.
func (d Dependencies) curateMemoryPass(ctx context.Context, tx port.MemoryTx, memoryID domain.ID, now time.Time) error {
	record, err := tx.CurrentMemory(ctx, memoryID)
	if err != nil {
		if domain.IsCode(err, domain.CodeNotFound) {
			return nil
		}
		return err
	}
	// Expiry reflection (§4, §10, T32c): a memory in force whose valid_until is
	// in the past becomes expired; the validity itself never changes, and a
	// memory already expired or superseded is left as it is (a superseded
	// memory only leaves that state through an approved succession, §4).
	if record.ValidUntil != nil && !record.ValidUntil.After(now) &&
		(record.Status == domain.StatusActive || record.Status == domain.StatusPreliminary) {
		updated := record
		updated.Version = record.Version + 1
		updated.Status = domain.StatusExpired
		updated.UpdatedAt = now
		if err := tx.UpdateMemory(ctx, updated); err != nil {
			return err
		}
		record = updated
	}
	if err := d.curateMechanical(ctx, tx, memoryID, now); err != nil {
		return err
	}
	if err := d.curateBrokenReference(ctx, tx, record, now); err != nil {
		return err
	}
	return d.curateEntityMissing(ctx, tx, record, now)
}

// brokenReferenceState reports the broken references of one memory (§13,
// D-E6-12): a relation, an evidence row or an open case that points at a
// destination that does not exist. The closed cases of a deleted memory and
// the succession cases, which cite a deleted memory on purpose, are never
// broken references.
func (d Dependencies) brokenReferenceState(ctx context.Context, tx port.MemoryTx, record port.MemoryRecord) (bool, error) {
	relations, err := tx.AllRelationsOf(ctx, record.ID)
	if err != nil {
		return false, err
	}
	for _, relation := range relations {
		for _, target := range []domain.ID{relation.FromMemoryID, relation.ToMemoryID} {
			exists, err := memoryExists(ctx, tx, target)
			if err != nil {
				return false, err
			}
			if !exists {
				return true, nil
			}
		}
	}
	evidence, err := tx.ListEvidence(ctx, record.ID, evidenceVisibilityProject(record))
	if err != nil {
		return false, err
	}
	for _, item := range evidence {
		exists, err := versionExists(ctx, tx, item.MemoryID, item.AddedAtVersion)
		if err != nil {
			return false, err
		}
		if !exists {
			return true, nil
		}
	}
	cases, err := tx.CasesOfMemory(ctx, record.ID)
	if err != nil {
		return false, err
	}
	for _, c := range cases {
		if c.Status != domain.CaseStatusOpen || c.Kind == domain.CaseKindSuccession {
			continue
		}
		for _, target := range []domain.ID{c.MemoryID, c.SecondMemoryID, c.ProposedForMemoryID} {
			if target.IsEmpty() {
				continue
			}
			exists, err := memoryExists(ctx, tx, target)
			if err != nil {
				return false, err
			}
			if !exists {
				return true, nil
			}
		}
		if !c.ProposedForMemoryID.IsEmpty() {
			exists, err := versionExists(ctx, tx, c.ProposedForMemoryID, c.ProposedForVersion)
			if err != nil {
				return false, err
			}
			if !exists {
				return true, nil
			}
		}
	}
	return false, nil
}

func memoryExists(ctx context.Context, tx port.MemoryTx, memoryID domain.ID) (bool, error) {
	if memoryID.IsEmpty() {
		return true, nil
	}
	if _, err := tx.CurrentMemory(ctx, memoryID); err != nil {
		if domain.IsCode(err, domain.CodeNotFound) {
			return false, nil
		}
		return false, err
	}
	return true, nil
}

func versionExists(ctx context.Context, tx port.MemoryTx, memoryID domain.ID, version int) (bool, error) {
	if memoryID.IsEmpty() || version < 1 {
		return true, nil
	}
	if _, err := tx.Version(ctx, memoryID, version); err != nil {
		if domain.IsCode(err, domain.CodeNotFound) {
			return false, nil
		}
		return false, err
	}
	return true, nil
}

// curateBrokenReference opens one open mechanical broken_reference case while
// the memory has a broken reference, and closes it with cause_gone when the
// reference is fixed or removed (§13).
func (d Dependencies) curateBrokenReference(ctx context.Context, tx port.MemoryTx, record port.MemoryRecord, now time.Time) error {
	projectID := caseProjectID(record)
	broken, err := d.brokenReferenceState(ctx, tx, record)
	if err != nil {
		return err
	}
	_, findErr := tx.FindOpenCaseByCause(ctx, projectID, domain.CaseCauseBrokenReference, record.ID)
	switch {
	case findErr == nil:
		if !broken {
			return d.absorbCaseWithReason(ctx, tx, projectID, record.ID,
				domain.CaseCauseBrokenReference, mechanicalReferenceFixed, now)
		}
		return nil
	case !domain.IsCode(findErr, domain.CodeNotFound):
		return findErr
	}
	if !broken || projectID.IsEmpty() {
		return nil
	}
	return tx.InsertCase(ctx, port.CaseRecord{
		ID:        d.IDs.NewID(),
		Version:   1,
		Actor:     mnemoraCoreActor(),
		CreatedAt: now,
		Kind:      domain.CaseKindMechanical,
		CauseCode: domain.CaseCauseBrokenReference,
		ProjectID: projectID,
		MemoryID:  record.ID,
		Status:    domain.CaseStatusOpen,
	})
}

// curateEntityMissing opens one open mechanical entity_missing case while the
// memory has a link to an entity that does not exist, and closes it with
// cause_gone when the entity exists or the link is corrected (§13).
func (d Dependencies) curateEntityMissing(ctx context.Context, tx port.MemoryTx, record port.MemoryRecord, now time.Time) error {
	projectID := caseProjectID(record)
	missing, err := tx.HasMissingEntityLink(ctx, record.ID)
	if err != nil {
		return err
	}
	_, findErr := tx.FindOpenCaseByCause(ctx, projectID, domain.CaseCauseEntityMissing, record.ID)
	switch {
	case findErr == nil:
		if !missing {
			return d.absorbCaseWithReason(ctx, tx, projectID, record.ID,
				domain.CaseCauseEntityMissing, mechanicalEntityPresent, now)
		}
		return nil
	case !domain.IsCode(findErr, domain.CodeNotFound):
		return findErr
	}
	if !missing || projectID.IsEmpty() {
		return nil
	}
	return tx.InsertCase(ctx, port.CaseRecord{
		ID:        d.IDs.NewID(),
		Version:   1,
		Actor:     mnemoraCoreActor(),
		CreatedAt: now,
		Kind:      domain.CaseKindMechanical,
		CauseCode: domain.CaseCauseEntityMissing,
		ProjectID: projectID,
		MemoryID:  record.ID,
		Status:    domain.CaseStatusOpen,
	})
}

// collectSignals builds the signal list of §13 (D-E6-7): each in-force memory
// appears once with its reasons (isolated, empty entities, empty evidence),
// the shared topic keys are listed per key and per scope group (the memories
// of one project, or the global ones, never mixing projects or a project with
// the globals), and every list returns at most SignalListLimit entries in a
// stable order with the complete total.
func (d Dependencies) collectSignals(ctx context.Context, tx port.MemoryTx, memoryIDs []domain.ID, now time.Time) (*Signals, error) {
	signals := &Signals{Memories: []SignalMemory{}, SharedTopicKeys: []SharedTopicKey{}}
	// sharedTopics groups the in-force memories carrying a topic key by their
	// scope group: a project id for a project memory, empty for the global
	// ones, so no two projects and no project and globals ever share an entry.
	sharedTopics := map[string]map[string][]domain.ID{}
	for _, memoryID := range memoryIDs {
		record, err := tx.CurrentMemory(ctx, memoryID)
		if err != nil {
			if domain.IsCode(err, domain.CodeNotFound) {
				continue
			}
			return nil, err
		}
		if !memoryInForce(record, now) {
			continue
		}
		version, err := tx.Version(ctx, record.ID, record.CurrentVersion)
		if err != nil {
			return nil, err
		}
		entities, err := tx.EntitiesOfVersion(ctx, record.ID, record.CurrentVersion)
		if err != nil {
			return nil, err
		}
		relations, err := tx.AllRelationsOf(ctx, record.ID)
		if err != nil {
			return nil, err
		}
		evidence, err := tx.ListEvidence(ctx, record.ID, evidenceVisibilityProject(record))
		if err != nil {
			return nil, err
		}
		var reasons []SignalReason
		if len(entities) == 0 && len(relations) == 0 {
			reasons = append(reasons, SignalIsolated)
		}
		if len(entities) == 0 {
			reasons = append(reasons, SignalEmptyEntities)
		}
		// §13: evidence is a property of the memory, not only of its current
		// version: a memory that keeps evidence rows from an earlier version is
		// not reported with empty evidence.
		if len(evidence) == 0 {
			reasons = append(reasons, SignalEmptyEvidence)
		}
		if len(reasons) > 0 {
			signals.Memories = append(signals.Memories, SignalMemory{MemoryID: record.ID, Reasons: reasons})
		}
		if key := version.TopicKey(); key != "" {
			group := string(record.ProjectID)
			if record.Scope == domain.ScopeGlobal {
				group = ""
			}
			if sharedTopics[group] == nil {
				sharedTopics[group] = map[string][]domain.ID{}
			}
			sharedTopics[group][key] = append(sharedTopics[group][key], record.ID)
		}
	}
	sort.Slice(signals.Memories, func(i, j int) bool {
		return signals.Memories[i].MemoryID < signals.Memories[j].MemoryID
	})
	signals.TotalMemories = len(signals.Memories)
	if len(signals.Memories) > SignalListLimit {
		signals.Memories = signals.Memories[:SignalListLimit]
	}
	type sharedGroup struct {
		key   string
		group string
	}
	groups := make([]sharedGroup, 0, len(sharedTopics))
	for group, byKey := range sharedTopics {
		for key, ids := range byKey {
			if len(ids) < 2 {
				continue
			}
			groups = append(groups, sharedGroup{key: key, group: group})
		}
	}
	sort.Slice(groups, func(i, j int) bool {
		if groups[i].key != groups[j].key {
			return groups[i].key < groups[j].key
		}
		return groups[i].group < groups[j].group
	})
	signals.TotalSharedTopicKeys = len(groups)
	if len(groups) > SignalListLimit {
		groups = groups[:SignalListLimit]
	}
	for _, entry := range groups {
		ids := append([]domain.ID(nil), sharedTopics[entry.group][entry.key]...)
		sort.Slice(ids, func(i, j int) bool { return ids[i] < ids[j] })
		signals.SharedTopicKeys = append(signals.SharedTopicKeys, SharedTopicKey{TopicKey: entry.key, MemoryIDs: ids})
	}
	return signals, nil
}
