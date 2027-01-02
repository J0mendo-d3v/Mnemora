package app

import (
	"context"
	"fmt"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// memStore is a small in-memory port.MemoryStore for the use case tests. It
// implements just enough of the project, confirmation and idempotency surface
// for T4, and rolls back a write transaction by discarding its clone. T5 runs
// the same cases against the SQLite adapter.
type memStore struct {
	state      *memState
	seq        int
	incomplete int
}

type memState struct {
	projects      map[domain.ID]port.ProjectRecord
	locations     []port.ProjectLocationRecord
	confirmations []port.ConfirmationRecord
	idempotency   map[string]port.IdempotencyRecord
	cleanupToken  string
}

func newMemStore() *memStore {
	return &memStore{state: &memState{
		projects:    map[domain.ID]port.ProjectRecord{},
		idempotency: map[string]port.IdempotencyRecord{},
	}}
}

func (s *memStore) clone() *memState {
	out := &memState{
		projects:      make(map[domain.ID]port.ProjectRecord, len(s.state.projects)),
		locations:     append([]port.ProjectLocationRecord(nil), s.state.locations...),
		confirmations: append([]port.ConfirmationRecord(nil), s.state.confirmations...),
		idempotency:   make(map[string]port.IdempotencyRecord, len(s.state.idempotency)),
		cleanupToken:  s.state.cleanupToken,
	}
	for k, v := range s.state.projects {
		out.projects[k] = v
	}
	for k, v := range s.state.idempotency {
		out.idempotency[k] = v
	}
	return out
}

func (s *memStore) WithinTx(ctx context.Context, fn func(context.Context, port.MemoryTx) error) error {
	working := s.clone()
	tx := &memTx{state: working, seq: &s.seq}
	if err := fn(ctx, tx); err != nil {
		return err
	}
	s.state = working
	return nil
}

func (s *memStore) WithinReadTx(ctx context.Context, fn func(context.Context, port.MemoryTx) error) error {
	tx := &memTx{state: s.state, seq: &s.seq, readOnly: true}
	return fn(ctx, tx)
}

func (s *memStore) PhysicalCleanup(context.Context) (port.PhysicalCleanupResult, error) {
	if s.incomplete > 0 {
		s.incomplete--
		return port.PhysicalCleanupIncomplete, nil
	}
	s.state.cleanupToken = ""
	return port.PhysicalCleanupComplete, nil
}

type memTx struct {
	state    *memState
	seq      *int
	readOnly bool
}

func (m *memTx) nextID(prefix string) domain.ID {
	*m.seq++
	return domain.ID(fmt.Sprintf("%s-%04d", prefix, *m.seq))
}

// memories and versions are outside T4; the use cases here never call them.
func (m *memTx) CurrentMemory(context.Context, domain.ID) (port.MemoryRecord, error) {
	return port.MemoryRecord{}, domain.ErrNotFound
}
func (m *memTx) PutMemory(context.Context, port.MemoryRecord) error { return nil }
func (m *memTx) UpdateMemory(context.Context, port.MemoryRecord) error {
	return nil
}
func (m *memTx) ListCurationMemories(context.Context, domain.ID, bool) ([]domain.ID, error) {
	return nil, nil
}
func (m *memTx) CurrentVersion(context.Context, domain.ID) (domain.MemoryVersion, error) {
	return domain.MemoryVersion{}, domain.ErrNotFound
}
func (m *memTx) Version(context.Context, domain.ID, int) (domain.MemoryVersion, error) {
	return domain.MemoryVersion{}, domain.ErrNotFound
}
func (m *memTx) Versions(context.Context, domain.ID) ([]domain.MemoryVersion, error) {
	return nil, nil
}
func (m *memTx) InsertVersion(context.Context, domain.MemoryVersion) error { return nil }

func (m *memTx) FindEntity(context.Context, port.EntityKey) (domain.Entity, error) {
	return domain.Entity{}, domain.ErrNotFound
}
func (m *memTx) InsertEntity(_ context.Context, entity domain.Entity) (domain.Entity, error) {
	return entity, nil
}
func (m *memTx) LinkEntity(context.Context, port.MemoryEntityLink) error { return nil }
func (m *memTx) EntitiesOfVersion(context.Context, domain.ID, int) ([]domain.Entity, error) {
	return nil, nil
}
func (m *memTx) HasMissingEntityLink(context.Context, domain.ID) (bool, error) {
	return false, nil
}

func (m *memTx) InsertProject(_ context.Context, project port.ProjectRecord, first port.ProjectLocationRecord) (port.ProjectRecord, port.ProjectLocationRecord, error) {
	if m.readOnly {
		return port.ProjectRecord{}, port.ProjectLocationRecord{}, fmt.Errorf("memstore: write in read transaction")
	}
	if err := first.Validate(); err != nil {
		return port.ProjectRecord{}, port.ProjectLocationRecord{}, err
	}
	if !project.ID.IsEmpty() {
		if _, exists := m.state.projects[project.ID]; exists {
			return port.ProjectRecord{}, port.ProjectLocationRecord{}, domain.NewError(domain.CodeInvalidInput, "project_id", nil)
		}
	}
	for _, loc := range m.state.locations {
		if loc.Key() == first.Key() {
			return port.ProjectRecord{}, port.ProjectLocationRecord{}, domain.NewError(domain.CodeInvalidInput, "git_common_dir", nil)
		}
	}
	if project.ID.IsEmpty() {
		project.ID = m.nextID("project")
	}
	if project.Version == 0 {
		project.Version = 1
	}
	if first.ID.IsEmpty() {
		first.ID = m.nextID("location")
	}
	if first.Version == 0 {
		first.Version = 1
	}
	first.ProjectID = project.ID
	m.state.projects[project.ID] = project
	m.state.locations = append(m.state.locations, first)
	return project, first, nil
}

func (m *memTx) AddProjectLocation(_ context.Context, location port.ProjectLocationRecord) (port.ProjectLocationRecord, error) {
	if m.readOnly {
		return port.ProjectLocationRecord{}, fmt.Errorf("memstore: write in read transaction")
	}
	if err := location.Validate(); err != nil {
		return port.ProjectLocationRecord{}, err
	}
	if _, ok := m.state.projects[location.ProjectID]; !ok {
		return port.ProjectLocationRecord{}, domain.NewError(domain.CodeNotFound, "project_id", nil)
	}
	for _, loc := range m.state.locations {
		if loc.Kind == port.ProjectKindPath && location.Kind == port.ProjectKindPath && loc.Path == location.Path {
			return port.ProjectLocationRecord{}, domain.NewError(domain.CodeInvalidInput, "path", nil)
		}
		if loc.Kind == port.ProjectKindGit && location.Kind == port.ProjectKindGit &&
			loc.GitCommonDir == location.GitCommonDir && loc.ProjectID != location.ProjectID {
			return port.ProjectLocationRecord{}, domain.NewError(domain.CodeInvalidInput, "git_common_dir", nil)
		}
	}
	if location.ID.IsEmpty() {
		location.ID = m.nextID("location")
	}
	if location.Version == 0 {
		location.Version = 1
	}
	m.state.locations = append(m.state.locations, location)
	return location, nil
}

func (m *memTx) ProjectByID(_ context.Context, projectID domain.ID) (port.ProjectRecord, error) {
	project, ok := m.state.projects[projectID]
	if !ok {
		return port.ProjectRecord{}, domain.NewError(domain.CodeNotFound, "project_id", nil)
	}
	return project, nil
}

func (m *memTx) ProjectLocationByCommonDir(_ context.Context, gitCommonDir string) (port.ProjectLocationRecord, error) {
	for i := len(m.state.locations) - 1; i >= 0; i-- {
		loc := m.state.locations[i]
		if loc.Kind == port.ProjectKindGit && loc.GitCommonDir == gitCommonDir {
			return loc, nil
		}
	}
	return port.ProjectLocationRecord{}, domain.NewError(domain.CodeNotFound, "git_common_dir", nil)
}

func (m *memTx) ProjectLocationByPath(_ context.Context, path string) (port.ProjectLocationRecord, error) {
	for i := len(m.state.locations) - 1; i >= 0; i-- {
		loc := m.state.locations[i]
		if loc.Path == path {
			return loc, nil
		}
	}
	return port.ProjectLocationRecord{}, domain.NewError(domain.CodeNotFound, "path", nil)
}

func (m *memTx) ProjectLocations(_ context.Context, projectID domain.ID) ([]port.ProjectLocationRecord, error) {
	var out []port.ProjectLocationRecord
	for _, loc := range m.state.locations {
		if loc.ProjectID == projectID {
			out = append(out, loc)
		}
	}
	return out, nil
}

func (m *memTx) ProjectLocationsByRemoteHint(_ context.Context, remoteHint string) ([]port.ProjectLocationRecord, error) {
	var out []port.ProjectLocationRecord
	for _, loc := range m.state.locations {
		if loc.RemoteHint != "" && loc.RemoteHint == remoteHint {
			out = append(out, loc)
		}
	}
	return out, nil
}

func (m *memTx) PutConfirmation(_ context.Context, record port.ConfirmationRecord) error {
	if m.readOnly {
		return fmt.Errorf("memstore: write in read transaction")
	}
	if err := record.Validate(); err != nil {
		return err
	}
	for _, existing := range m.state.confirmations {
		if existing.ID == record.ID {
			return domain.NewError(domain.CodeInvalidInput, "id", nil)
		}
	}
	if record.Version == 0 {
		record.Version = 1
	}
	m.state.confirmations = append(m.state.confirmations, record)
	return nil
}

func (m *memTx) ConfirmationsOfProjectLink(_ context.Context, projectID domain.ID) ([]port.ConfirmationRecord, error) {
	var out []port.ConfirmationRecord
	for _, rec := range m.state.confirmations {
		if rec.Action == port.ActionConfirmProjectLink && rec.ProjectID == projectID {
			out = append(out, rec)
		}
	}
	return out, nil
}

func (m *memTx) VersionConfirmed(_ context.Context, memoryID domain.ID, memoryVersion int) (bool, error) {
	for _, rec := range m.state.confirmations {
		if rec.MemoryID == memoryID && rec.MemoryVersion == memoryVersion &&
			(rec.Action == port.ActionApproveDecision || rec.Action == port.ActionApproveMemory ||
				rec.Action == port.ActionApproveChange || rec.Action == port.ActionConfirmGlobal) {
			return true, nil
		}
	}
	return false, nil
}

// Pending cases, relations and evidence are outside T4 and T5's in-memory
// surface: the use cases here never call them. They exist so memStore keeps
// satisfying port.MemoryTx after E3T1 widened it; E3T2 and later fill them.
func (m *memTx) InsertCase(context.Context, port.CaseRecord) error { return nil }
func (m *memTx) GetCase(context.Context, domain.ID, domain.ID) (port.CaseRecord, error) {
	return port.CaseRecord{}, domain.ErrNotFound
}
func (m *memTx) ListOpenCases(context.Context, domain.ID, domain.CaseKind) ([]port.CaseRecord, error) {
	return nil, nil
}
func (m *memTx) CasesOfMemory(context.Context, domain.ID) ([]port.CaseRecord, error) {
	return nil, nil
}
func (m *memTx) FindOpenCaseByCause(context.Context, domain.ID, domain.CaseCause, domain.ID) (port.CaseRecord, error) {
	return port.CaseRecord{}, domain.ErrNotFound
}
func (m *memTx) FindOpenCaseByPair(context.Context, domain.ID, domain.ID, domain.ID) (port.CaseRecord, error) {
	return port.CaseRecord{}, domain.ErrNotFound
}
func (m *memTx) CloseCase(context.Context, port.CaseClosure) (port.CaseRecord, error) {
	return port.CaseRecord{}, nil
}
func (m *memTx) MoveOpenCaseVersion(context.Context, domain.ID, int) (port.CaseRecord, error) {
	return port.CaseRecord{}, nil
}
func (m *memTx) OpenContradictionLabels(context.Context, domain.ID, []domain.ID) ([]port.ContradictionLabel, error) {
	return nil, nil
}
func (m *memTx) InsertRelation(context.Context, port.RelationRecord) error { return nil }
func (m *memTx) ListRelations(context.Context, domain.ID, domain.ID) ([]port.RelationRecord, error) {
	return nil, nil
}
func (m *memTx) InsertEvidence(context.Context, port.EvidenceRecord) error { return nil }
func (m *memTx) ListEvidence(context.Context, domain.ID, domain.ID) ([]port.EvidenceRecord, error) {
	return nil, nil
}
func (m *memTx) InsertCodeStateFiles(context.Context, domain.ID, []port.CodeStateFileRecord) error {
	return nil
}
func (m *memTx) ListCodeStateFiles(context.Context, domain.ID) ([]port.CodeStateFileRecord, error) {
	return nil, nil
}
func (m *memTx) TraverseRelations(context.Context, port.TraverseQuery) (port.TraverseResult, error) {
	return port.TraverseResult{}, domain.ErrNotFound
}

func (m *memTx) FindIdempotencyKey(_ context.Context, key string) (port.IdempotencyRecord, error) {
	rec, ok := m.state.idempotency[key]
	if !ok {
		return port.IdempotencyRecord{}, domain.NewError(domain.CodeNotFound, "idempotency_key", nil)
	}
	return rec, nil
}

func (m *memTx) InsertIdempotencyKey(_ context.Context, record port.IdempotencyRecord) error {
	if m.readOnly {
		return fmt.Errorf("memstore: write in read transaction")
	}
	if _, exists := m.state.idempotency[record.Key]; exists {
		return domain.NewError(domain.CodeInvalidInput, "idempotency_key", nil)
	}
	rec := record
	rec.Result = append([]byte(nil), record.Result...)
	m.state.idempotency[record.Key] = rec
	return nil
}

func (m *memTx) ReplaceIdempotencyResult(_ context.Context, key string, result []byte) error {
	if m.readOnly {
		return fmt.Errorf("memstore: write in read transaction")
	}
	rec, ok := m.state.idempotency[key]
	if !ok {
		return domain.NewError(domain.CodeNotFound, "idempotency_key", nil)
	}
	rec.Result = append([]byte(nil), result...)
	m.state.idempotency[key] = rec
	return nil
}

// search is the E2 lookup surface the E1 use cases here never call: the
// in-memory store keeps just enough of it to satisfy the port.
func (m *memTx) ExactDuplicate(context.Context, port.DuplicateQuery) (domain.ID, bool, error) {
	return "", false, nil
}
func (m *memTx) ExactDuplicates(context.Context, port.DuplicateQuery) ([]domain.ID, error) {
	return nil, nil
}
func (m *memTx) TopicMatches(context.Context, port.TopicQuery) ([]port.BriefEntry, error) {
	return nil, nil
}
func (m *memTx) SearchText(context.Context, port.TextQuery) ([]port.BriefEntry, error) {
	return nil, nil
}
func (m *memTx) SimilarCandidates(context.Context, port.TextQuery) ([]port.BriefEntry, error) {
	return nil, nil
}

// cleanup: the pending flag of §14, with a token that changes on every set.
func (m *memTx) MarkCleanupPending(context.Context) error {
	if m.readOnly {
		return fmt.Errorf("memstore: write in read transaction")
	}
	m.seqInc()
	m.state.cleanupToken = fmt.Sprintf("%d", *m.seq)
	return nil
}

func (m *memTx) CleanupPending(context.Context) (string, bool, error) {
	if m.state.cleanupToken == "" {
		return "", false, nil
	}
	return m.state.cleanupToken, true, nil
}

func (m *memTx) seqInc() { *m.seq++ }

// deletion: the storage surface of §14, kept minimal for the use case tests.
func (m *memTx) DeleteMemory(context.Context, domain.ID) error        { return nil }
func (m *memTx) BlankClosedCaseText(context.Context, domain.ID) error { return nil }
func (m *memTx) RedactIdempotencyFor(context.Context, domain.ID, []domain.ID) error {
	return nil
}
func (m *memTx) CandidatesFor(context.Context, domain.ID) ([]port.MemoryRecord, error) {
	return nil, nil
}
func (m *memTx) ReplacementCasesNaming(context.Context, domain.ID) ([]port.CaseRecord, error) {
	return nil, nil
}
func (m *memTx) AllRelationsOf(context.Context, domain.ID) ([]port.RelationRecord, error) {
	return nil, nil
}
func (m *memTx) AllEvidenceIDsOf(context.Context, domain.ID) ([]domain.ID, error) {
	return nil, nil
}
func (m *memTx) InsertDeletionMark(context.Context, port.DeletionMark) error { return nil }
func (m *memTx) FindDeletionMark(context.Context, domain.ID) (port.DeletionMark, error) {
	return port.DeletionMark{}, domain.ErrNotFound
}
func (m *memTx) MarksReplacedBy(context.Context, domain.ID) ([]port.DeletionMark, error) {
	return nil, nil
}
func (m *memTx) MarksThatReplaced(context.Context, domain.ID) ([]port.DeletionMark, error) {
	return nil, nil
}

// Helpers used by the tests to inspect stored state through the store itself.
func (s *memStore) countProjects() int { return len(s.state.projects) }

func (s *memStore) countLocations() int { return len(s.state.locations) }

func (s *memStore) countConfirmations() int { return len(s.state.confirmations) }

func (s *memStore) countIdempotencyKeys() int { return len(s.state.idempotency) }

type stepClock struct {
	now time.Time
}

func newStepClock() *stepClock {
	return &stepClock{now: time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)}
}

func (c *stepClock) Now() time.Time {
	c.now = c.now.Add(time.Second)
	return c.now
}

type seqIDGen struct {
	n int
}

func (g *seqIDGen) NewID() domain.ID {
	g.n++
	return domain.ID(fmt.Sprintf("01900000-0000-7000-8000-%012d", g.n))
}
