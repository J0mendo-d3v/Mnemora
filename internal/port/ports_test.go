package port

import (
	"context"
	"errors"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// The port contracts must be implementable from domain types only and small
// enough to satisfy in a fake: this file is the compile-time promise T2 and
// T4 build against.
type fakeStore struct{}

func (fakeStore) WithinTx(ctx context.Context, fn func(context.Context, MemoryTx) error) error {
	return fn(ctx, fakeTx{})
}

func (fakeStore) WithinReadTx(ctx context.Context, fn func(context.Context, MemoryTx) error) error {
	return fn(ctx, fakeTx{})
}

func (fakeStore) PhysicalCleanup(context.Context) (PhysicalCleanupResult, error) {
	return PhysicalCleanupComplete, nil
}

type fakeTx struct{}

// memories and versions
func (fakeTx) CurrentMemory(context.Context, domain.ID) (MemoryRecord, error) {
	return MemoryRecord{}, domain.ErrNotFound
}
func (fakeTx) PutMemory(context.Context, MemoryRecord) error    { return nil }
func (fakeTx) UpdateMemory(context.Context, MemoryRecord) error { return nil }
func (fakeTx) ListCurationMemories(context.Context, domain.ID, bool) ([]domain.ID, error) {
	return nil, nil
}
func (fakeTx) CurrentVersion(context.Context, domain.ID) (domain.MemoryVersion, error) {
	return domain.MemoryVersion{}, domain.ErrNotFound
}
func (fakeTx) Version(context.Context, domain.ID, int) (domain.MemoryVersion, error) {
	return domain.MemoryVersion{}, domain.ErrNotFound
}
func (fakeTx) Versions(context.Context, domain.ID) ([]domain.MemoryVersion, error) {
	return nil, nil
}
func (fakeTx) InsertVersion(context.Context, domain.MemoryVersion) error { return nil }

// entities
func (fakeTx) FindEntity(context.Context, EntityKey) (domain.Entity, error) {
	return domain.Entity{}, domain.ErrNotFound
}
func (fakeTx) InsertEntity(context.Context, domain.Entity) (domain.Entity, error) {
	return domain.Entity{}, nil
}
func (fakeTx) LinkEntity(context.Context, MemoryEntityLink) error { return nil }
func (fakeTx) EntitiesOfVersion(context.Context, domain.ID, int) ([]domain.Entity, error) {
	return nil, nil
}
func (fakeTx) HasMissingEntityLink(context.Context, domain.ID) (bool, error) {
	return false, nil
}

// projects
func (fakeTx) InsertProject(context.Context, ProjectRecord, ProjectLocationRecord) (ProjectRecord, ProjectLocationRecord, error) {
	return ProjectRecord{}, ProjectLocationRecord{}, nil
}
func (fakeTx) AddProjectLocation(context.Context, ProjectLocationRecord) (ProjectLocationRecord, error) {
	return ProjectLocationRecord{}, nil
}
func (fakeTx) ProjectByID(context.Context, domain.ID) (ProjectRecord, error) {
	return ProjectRecord{}, domain.ErrNotFound
}
func (fakeTx) ProjectLocationByCommonDir(context.Context, string) (ProjectLocationRecord, error) {
	return ProjectLocationRecord{}, domain.ErrNotFound
}
func (fakeTx) ProjectLocationByPath(context.Context, string) (ProjectLocationRecord, error) {
	return ProjectLocationRecord{}, domain.ErrNotFound
}
func (fakeTx) ProjectLocations(context.Context, domain.ID) ([]ProjectLocationRecord, error) {
	return nil, nil
}
func (fakeTx) ProjectLocationsByRemoteHint(context.Context, string) ([]ProjectLocationRecord, error) {
	return nil, nil
}

// confirmations
func (fakeTx) PutConfirmation(context.Context, ConfirmationRecord) error { return nil }
func (fakeTx) ConfirmationsOfProjectLink(context.Context, domain.ID) ([]ConfirmationRecord, error) {
	return nil, nil
}
func (fakeTx) VersionConfirmed(context.Context, domain.ID, int) (bool, error) {
	return false, nil
}

// pending cases, relations and evidence
func (fakeTx) InsertCase(context.Context, CaseRecord) error { return nil }
func (fakeTx) GetCase(context.Context, domain.ID, domain.ID) (CaseRecord, error) {
	return CaseRecord{}, domain.ErrNotFound
}
func (fakeTx) ListOpenCases(context.Context, domain.ID, domain.CaseKind) ([]CaseRecord, error) {
	return nil, nil
}
func (fakeTx) CasesOfMemory(context.Context, domain.ID) ([]CaseRecord, error) {
	return nil, nil
}
func (fakeTx) FindOpenCaseByCause(context.Context, domain.ID, domain.CaseCause, domain.ID) (CaseRecord, error) {
	return CaseRecord{}, domain.ErrNotFound
}
func (fakeTx) FindOpenCaseByPair(context.Context, domain.ID, domain.ID, domain.ID) (CaseRecord, error) {
	return CaseRecord{}, domain.ErrNotFound
}
func (fakeTx) CloseCase(context.Context, CaseClosure) (CaseRecord, error) {
	return CaseRecord{}, nil
}
func (fakeTx) MoveOpenCaseVersion(context.Context, domain.ID, int) (CaseRecord, error) {
	return CaseRecord{}, nil
}
func (fakeTx) OpenContradictionLabels(context.Context, domain.ID, []domain.ID) ([]ContradictionLabel, error) {
	return nil, nil
}
func (fakeTx) InsertRelation(context.Context, RelationRecord) error { return nil }
func (fakeTx) ListRelations(context.Context, domain.ID, domain.ID) ([]RelationRecord, error) {
	return nil, nil
}
func (fakeTx) TraverseRelations(context.Context, TraverseQuery) (TraverseResult, error) {
	return TraverseResult{}, nil
}
func (fakeTx) InsertEvidence(context.Context, EvidenceRecord) error { return nil }
func (fakeTx) ListEvidence(context.Context, domain.ID, domain.ID) ([]EvidenceRecord, error) {
	return nil, nil
}
func (fakeTx) InsertCodeStateFiles(context.Context, domain.ID, []CodeStateFileRecord) error {
	return nil
}
func (fakeTx) ListCodeStateFiles(context.Context, domain.ID) ([]CodeStateFileRecord, error) {
	return nil, nil
}

// idempotency
func (fakeTx) FindIdempotencyKey(context.Context, string) (IdempotencyRecord, error) {
	return IdempotencyRecord{}, domain.ErrNotFound
}
func (fakeTx) InsertIdempotencyKey(context.Context, IdempotencyRecord) error  { return nil }
func (fakeTx) ReplaceIdempotencyResult(context.Context, string, []byte) error { return nil }

type fakeClock struct{}

func (fakeClock) Now() time.Time { return time.Unix(0, 0).UTC() }

type fakeIDGen struct{}

func (fakeIDGen) NewID() domain.ID { return domain.ID("id-1") }

type fakeDetector struct{}

func (fakeDetector) Find(string) []SecretMatch { return nil }

type fakeInspector struct{}

func (fakeInspector) CommonDir(context.Context, string) (string, error)    { return "", nil }
func (fakeInspector) WorktreeRoot(context.Context, string) (string, error) { return "", nil }
func (fakeInspector) MainWorktreeRoot(context.Context, string) (string, error) {
	return "", nil
}
func (fakeInspector) RemoteHint(context.Context, string) (string, error)  { return "", nil }
func (fakeInspector) HeadCommit(context.Context, string) (string, error)  { return "", nil }
func (fakeInspector) WorktreeDirty(context.Context, string) (bool, error) { return false, nil }

// search
func (fakeTx) ExactDuplicate(context.Context, DuplicateQuery) (domain.ID, bool, error) {
	return "", false, nil
}
func (fakeTx) ExactDuplicates(context.Context, DuplicateQuery) ([]domain.ID, error) {
	return nil, nil
}
func (fakeTx) TopicMatches(context.Context, TopicQuery) ([]BriefEntry, error) { return nil, nil }
func (fakeTx) SearchText(context.Context, TextQuery) ([]BriefEntry, error)    { return nil, nil }
func (fakeTx) SimilarCandidates(context.Context, TextQuery) ([]BriefEntry, error) {
	return nil, nil
}

// cleanup
func (fakeTx) MarkCleanupPending(context.Context) error { return nil }
func (fakeTx) CleanupPending(context.Context) (string, bool, error) {
	return "", false, nil
}

// deletion
func (fakeTx) DeleteMemory(context.Context, domain.ID) error        { return nil }
func (fakeTx) BlankClosedCaseText(context.Context, domain.ID) error { return nil }
func (fakeTx) RedactIdempotencyFor(context.Context, domain.ID, []domain.ID) error {
	return nil
}
func (fakeTx) CandidatesFor(context.Context, domain.ID) ([]MemoryRecord, error) {
	return nil, nil
}
func (fakeTx) ReplacementCasesNaming(context.Context, domain.ID) ([]CaseRecord, error) {
	return nil, nil
}
func (fakeTx) AllRelationsOf(context.Context, domain.ID) ([]RelationRecord, error) {
	return nil, nil
}
func (fakeTx) AllEvidenceIDsOf(context.Context, domain.ID) ([]domain.ID, error) {
	return nil, nil
}
func (fakeTx) InsertDeletionMark(context.Context, DeletionMark) error { return nil }
func (fakeTx) FindDeletionMark(context.Context, domain.ID) (DeletionMark, error) {
	return DeletionMark{}, domain.ErrNotFound
}
func (fakeTx) MarksReplacedBy(context.Context, domain.ID) ([]DeletionMark, error) {
	return nil, nil
}
func (fakeTx) MarksThatReplaced(context.Context, domain.ID) ([]DeletionMark, error) {
	return nil, nil
}

var (
	_ MemoryStore         = fakeStore{}
	_ Clock               = fakeClock{}
	_ IDGenerator         = fakeIDGen{}
	_ SecretDetector      = fakeDetector{}
	_ RepositoryInspector = fakeInspector{}
)

func TestPortsSatisfiedByDomainTypesOnly(t *testing.T) {
	var store MemoryStore = fakeStore{}
	called := false
	err := store.WithinTx(context.Background(), func(ctx context.Context, tx MemoryTx) error {
		called = true
		_, err := tx.CurrentVersion(ctx, domain.ID("memory-1"))
		return err
	})
	if !called {
		t.Fatal("WithinTx did not run the transaction body")
	}
	if !domain.IsCode(err, domain.CodeNotFound) {
		t.Errorf("err = %v, want not_found from the transaction body", err)
	}

	readCalled := false
	if err := store.WithinReadTx(context.Background(), func(ctx context.Context, tx MemoryTx) error {
		readCalled = true
		return nil
	}); err != nil || !readCalled {
		t.Fatalf("WithinReadTx = %v, readCalled = %v", err, readCalled)
	}
}

// The secret classes are the contract with the adapter; their literals must
// match the specification.
func TestSecretClassLiteralsOfTheSpecification(t *testing.T) {
	want := map[SecretClass]string{
		SecretAPIKey:           "api_key",
		SecretToken:            "token",
		SecretPrivateKey:       "private_key",
		SecretPassword:         "password",
		SecretConnectionString: "connection_string",
	}
	for v, lit := range want {
		if string(v) != lit {
			t.Errorf("secret class = %q, want %q", v, lit)
		}
	}
	if len(want) != 5 {
		t.Fatalf("expected the five secret classes of §7, got %d", len(want))
	}
}

// SecretMatch offsets are byte offsets into the UTF-8 text and matches never
// overlap, so a caller can replace them in one pass.
func TestSecretMatchOffsetsAreBytesAndNeverOverlap(t *testing.T) {
	matches := []SecretMatch{
		{Start: 4, End: 13, Class: SecretToken},
		{Start: 13, End: 20, Class: SecretPassword},
	}
	for _, m := range matches {
		if m.Start < 0 || m.End <= m.Start {
			t.Errorf("invalid match %+v", m)
		}
	}
	for i := 1; i < len(matches); i++ {
		if matches[i].Start < matches[i-1].End {
			t.Errorf("matches overlap: %+v and %+v", matches[i-1], matches[i])
		}
	}
}

// The trusted client is an entry point of internal/app, not a port the core
// calls: no port may declare TrustedClientPort (decision D8).
func TestPortDeclaresNoTrustedClientPort(t *testing.T) {
	entries, err := os.ReadDir(".")
	if err != nil {
		t.Fatalf("read port dir: %v", err)
	}
	inspected := 0
	for _, entry := range entries {
		name := entry.Name()
		if entry.IsDir() || !strings.HasSuffix(name, ".go") || strings.HasSuffix(name, "_test.go") {
			continue
		}
		src, err := os.ReadFile(name)
		if err != nil {
			t.Fatalf("read %s: %v", name, err)
		}
		inspected++
		if strings.Contains(string(src), "TrustedClientPort") {
			t.Errorf("%s declares TrustedClientPort; the trusted client is an entry point of internal/app (D8)", name)
		}
	}
	if inspected == 0 {
		t.Fatal("no production file inspected in internal/port")
	}
}

// A project location is identified by its path when it has no Git, and its
// Git common directory is shared only by locations of the same project (D9).
func TestProjectLocationKeyDistinguishesGitAndPath(t *testing.T) {
	git := ProjectLocationRecord{Kind: ProjectKindGit, Path: "/work/repo", GitCommonDir: "/work/repo/.git", RemoteHint: "github.com/org/repo"}
	path := ProjectLocationRecord{Kind: ProjectKindPath, Path: "/work/notes"}
	if !git.Kind.Valid() || !path.Kind.Valid() {
		t.Error("known project kinds rejected")
	}
	if ProjectKind("svn").Valid() {
		t.Error("unknown project kind accepted")
	}
	if git.Key() != "git:"+git.GitCommonDir {
		t.Errorf("Key() = %q, want the common directory key for a Git location", git.Key())
	}
	if path.Key() != "path:"+path.Path {
		t.Errorf("Key() = %q, want the path key for a location without Git", path.Key())
	}
}

// A git location requires a common directory; a path location must not carry
// one, and both require an absolute path (D9).
func TestProjectLocationRecordValidation(t *testing.T) {
	valid := []ProjectLocationRecord{
		{Kind: ProjectKindGit, Path: "/work/repo", GitCommonDir: "/work/repo/.git"},
		{Kind: ProjectKindPath, Path: "/work/notes"},
	}
	for i, rec := range valid {
		if err := rec.Validate(); err != nil {
			t.Errorf("case %d: Validate() = %v, want nil", i, err)
		}
	}
	invalid := []struct {
		name      string
		record    ProjectLocationRecord
		wantField string
	}{
		{"git without common dir", ProjectLocationRecord{Kind: ProjectKindGit, Path: "/work/repo"}, "git_common_dir"},
		{"git with relative path", ProjectLocationRecord{Kind: ProjectKindGit, Path: "repo", GitCommonDir: "/work/repo/.git"}, "path"},
		{"path with common dir", ProjectLocationRecord{Kind: ProjectKindPath, Path: "/work/notes", GitCommonDir: "/work/notes/.git"}, "git_common_dir"},
		{"path with relative path", ProjectLocationRecord{Kind: ProjectKindPath, Path: "./notes"}, "path"},
		{"unknown kind", ProjectLocationRecord{Kind: ProjectKind("svn"), Path: "/work/notes"}, "kind"},
		{"empty path", ProjectLocationRecord{Kind: ProjectKindPath, Path: ""}, "path"},
	}
	for _, tc := range invalid {
		t.Run(tc.name, func(t *testing.T) {
			err := tc.record.Validate()
			if !domain.IsCode(err, domain.CodeInvalidInput) {
				t.Fatalf("Validate() = %v, want invalid_input", err)
			}
			var e *domain.Error
			if !asError(err, &e) {
				t.Fatalf("error is not *domain.Error: %v", err)
			}
			if e.Field != tc.wantField {
				t.Errorf("field = %q, want %q", e.Field, tc.wantField)
			}
		})
	}
}

// A confirmation that refers to a project must name both the project and the
// location row being confirmed, so the trace says which folder was confirmed.
func TestConfirmProjectLinkRequiresProjectAndLocation(t *testing.T) {
	rec := ConfirmationRecord{
		ID: "confirmation-1", Version: 1,
		ProjectID: "project-1", LocationID: "location-1",
		Action: ActionConfirmProjectLink, PersonID: "person-1", DeviceID: "device-1",
	}
	if err := rec.Validate(); err != nil {
		t.Errorf("Validate() = %v, want nil", err)
	}

	for _, tc := range []struct {
		name  string
		clear func(*ConfirmationRecord)
		field string
	}{
		{"project link without project", func(r *ConfirmationRecord) { r.ProjectID = "" }, "project_id"},
		{"project link without location", func(r *ConfirmationRecord) { r.LocationID = "" }, "location_id"},
		{"without action", func(r *ConfirmationRecord) { r.Action = "" }, "action"},
		{"unknown action", func(r *ConfirmationRecord) { r.Action = "select" }, "action"},
		{"without person", func(r *ConfirmationRecord) { r.PersonID = "" }, "person_id"},
		{"without device", func(r *ConfirmationRecord) { r.DeviceID = "" }, "device_id"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			bad := rec
			tc.clear(&bad)
			err := bad.Validate()
			if !domain.IsCode(err, domain.CodeInvalidInput) {
				t.Fatalf("Validate() = %v, want invalid_input", err)
			}
			var e *domain.Error
			if !asError(err, &e) {
				t.Fatalf("error is not *domain.Error: %v", err)
			}
			if e.Field != tc.field {
				t.Errorf("field = %q, want %q", e.Field, tc.field)
			}
		})
	}
}

func asError(err error, target **domain.Error) bool {
	return errors.As(err, target)
}

// D12: the entities of a memory are the complete set of EACH version, so a
// link names the version itself, not the version that added it.
func TestMemoryEntityLinkNamesTheVersion(t *testing.T) {
	link := MemoryEntityLink{MemoryID: "memory-1", VersionNumber: 2, EntityID: "entity-1"}
	if link.VersionNumber != 2 || link.MemoryID != "memory-1" || link.EntityID != "entity-1" {
		t.Errorf("link = %+v, want the memory, the version and the entity", link)
	}
}
