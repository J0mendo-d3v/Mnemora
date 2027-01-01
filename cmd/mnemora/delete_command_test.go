package main

import (
	"bufio"
	"bytes"
	"context"
	"database/sql"
	"regexp"
	"strings"
	"testing"
	"time"

	gitadapter "github.com/J0mendo-d3v/Mnemora/internal/adapter/git"
	"github.com/J0mendo-d3v/Mnemora/internal/adapter/secretdetect"
	"github.com/J0mendo-d3v/Mnemora/internal/adapter/sqlite"
	"github.com/J0mendo-d3v/Mnemora/internal/adapter/system"
	"github.com/J0mendo-d3v/Mnemora/internal/port"

	"github.com/J0mendo-d3v/Mnemora/internal/adapter/terminal"
	"github.com/J0mendo-d3v/Mnemora/internal/app"
	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

var markPattern = regexp.MustCompile(`[0-9a-f]{64}`)

// T149 (§16, S5): delete --memory <id> prints the preview, including the state
// mark, and deletes nothing; the same command with --reason and --mark and
// --confirm deletes the memory.
func TestT149DeleteShowsFirstAndDeletesOnlyWithMark(t *testing.T) {
	f := newFixture(t)
	folder := f.folder("notes")
	saved := f.saveAgent(app.SaveRequest{
		IdempotencyKey:  "t149-seed",
		Content:         "El zafiro de base de datos usa SQLite.",
		Source:          "agent",
		Scope:           domain.ScopeProject,
		Path:            folder,
		MemoryType:      domain.MemoryTypeSemantic,
		RetrievalCue:    "cue",
		Relevance:       "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})

	code, out, errOut := f.runCommand("", "delete", "--memory", string(saved.MemoryID))
	if code != 0 {
		t.Fatalf("delete preview exit = %d, stdout %q stderr %q", code, out, errOut)
	}
	assertSafeOutput(t, "stdout", out)
	if !strings.Contains(out, "El zafiro de base de datos usa SQLite.") {
		t.Errorf("preview output does not show the content:\n%s", out)
	}
	if !memoryExists(t, f.dbPath, saved.MemoryID) {
		t.Fatalf("preview deleted the memory %q", saved.MemoryID)
	}
	match := markPattern.FindString(out)
	if match == "" {
		t.Fatalf("preview output carries no state mark:\n%s", out)
	}

	code, out, errOut = f.runCommand("",
		"delete", "--memory", string(saved.MemoryID),
		"--reason", "sensitive_data", "--mark", match, "--confirm")
	if code != 0 {
		t.Fatalf("delete confirm exit = %d, stdout %q stderr %q", code, out, errOut)
	}
	if memoryExists(t, f.dbPath, saved.MemoryID) {
		t.Errorf("memory %q still exists after confirming the deletion", saved.MemoryID)
	}
	if !deletionMarkExists(t, f.dbPath, saved.MemoryID) {
		t.Errorf("no deletion mark written for %q", saved.MemoryID)
	}
	if !strings.Contains(out, terminal.DeleteReasonText(terminal.Spanish, string(domain.ReasonSensitiveData))) {
		t.Errorf("delete output does not report the reason in the interface language:\n%s", out)
	}
}

// memoryExists reports whether the memories row of memoryID is still present.
func memoryExists(t *testing.T, dbPath string, memoryID domain.ID) bool {
	t.Helper()
	db, err := sql.Open("sqlite", "file:"+dbPath+"?mode=ro&_busy_timeout=5000")
	if err != nil {
		t.Fatalf("open raw %s: %v", dbPath, err)
	}
	defer db.Close()
	var count int
	if err := db.QueryRow(`SELECT count(*) FROM memories WHERE id = ?`, string(memoryID)).Scan(&count); err != nil {
		t.Fatalf("count memories: %v", err)
	}
	return count > 0
}

// deletionMarkExists reports whether a deletion record exists for memoryID.
func deletionMarkExists(t *testing.T, dbPath string, memoryID domain.ID) bool {
	t.Helper()
	db, err := sql.Open("sqlite", "file:"+dbPath+"?mode=ro&_busy_timeout=5000")
	if err != nil {
		t.Fatalf("open raw %s: %v", dbPath, err)
	}
	defer db.Close()
	var count int
	if err := db.QueryRow(`SELECT count(*) FROM deletion_marks WHERE memory_id = ?`, string(memoryID)).Scan(&count); err != nil {
		t.Fatalf("count deletion_marks: %v", err)
	}
	return count > 0
}

// seedLinked saves two memories in one project joined by relates_to and
// returns them with the state mark preview shows for each.
func seedLinked(t *testing.T, f *fixture, key string) (app.SaveResult, app.SaveResult, string, string) {
	t.Helper()
	folder := f.folder("notes-" + key)
	save := func(name, content string) app.SaveResult {
		return f.saveAgent(app.SaveRequest{
			IdempotencyKey:  key + "-" + name,
			Content:         content,
			Source:          "agent",
			Scope:           domain.ScopeProject,
			Path:            folder,
			MemoryType:      domain.MemoryTypeSemantic,
			RetrievalCue:    "cue",
			Relevance:       "rel",
			EpistemicStatus: domain.EpistemicObservation,
		})
	}
	main := save("main", "El motor de base de datos es SQLite.")
	linked := save("linked", "El motor de base de datos es SQLite y usa WAL.")
	if _, err := f.agent.Link(context.Background(), app.LinkRequest{
		Actor:          f.agentActor(),
		IdempotencyKey: key + "-link",
		FromMemoryID:   main.MemoryID,
		ToMemoryID:     linked.MemoryID,
		RelationType:   domain.RelationTypeRelatesTo,
	}); err != nil {
		t.Fatalf("agent Link = %v", err)
	}
	return main, linked, previewMark(t, f, main.MemoryID), previewMark(t, f, linked.MemoryID)
}

// previewMark returns the state mark of one memory as the command prints it.
func previewMark(t *testing.T, f *fixture, memoryID domain.ID) string {
	t.Helper()
	code, out, errOut := f.runCommand("", "delete", "--memory", string(memoryID))
	if code != 0 {
		t.Fatalf("delete preview of %q exit = %d, stderr %q", memoryID, code, errOut)
	}
	// The main memory's mark is the last "Marca de estado" line: linked
	// memories carry their own marks before it.
	var mark string
	for _, line := range strings.Split(out, "\n") {
		if strings.HasPrefix(line, terminal.CommandText(terminal.Spanish, "label_state_mark")+": ") {
			mark = strings.TrimPrefix(line, terminal.CommandText(terminal.Spanish, "label_state_mark")+": ")
		}
	}
	if mark == "" || !markPattern.MatchString(mark) {
		t.Fatalf("preview of %q carries no mark:\n%s", memoryID, out)
	}
	return mark
}

// T170, S5: the preview lists the linked memory with its own mark, --also with
// a foreign id is refused, --also with a stale mark is refused, and --also with
// the valid mark deletes both memories.
func TestDeleteAlsoLinkedMemories(t *testing.T) {
	t.Run("foreign id is refused and deletes nothing", func(t *testing.T) {
		f := newFixture(t)
		main, _, mainMark, _ := seedLinked(t, f, "foreign")
		other := f.saveAgent(app.SaveRequest{
			IdempotencyKey:  "foreign-other",
			Content:         "Otra memoria del proyecto.",
			Source:          "agent",
			Scope:           domain.ScopeProject,
			Path:            f.folder("notes-foreign"),
			MemoryType:      domain.MemoryTypeSemantic,
			RetrievalCue:    "cue",
			Relevance:       "rel",
			EpistemicStatus: domain.EpistemicObservation,
		})
		otherMark := previewMark(t, f, other.MemoryID)
		code, out, errOut := f.runCommand("",
			"delete", "--memory", string(main.MemoryID), "--also", string(other.MemoryID)+":"+otherMark,
			"--reason", "other", "--mark", mainMark, "--confirm")
		if code != 1 {
			t.Fatalf("delete with foreign --also exit = %d, want 1; stdout %q stderr %q", code, out, errOut)
		}
		if !strings.Contains(errOut, terminal.CommandText(terminal.Spanish, "refusal_delete_also_unknown")) {
			t.Errorf("stderr %q does not explain the foreign --also id", errOut)
		}
		if !memoryExists(t, f.dbPath, main.MemoryID) || !memoryExists(t, f.dbPath, other.MemoryID) {
			t.Errorf("a refused delete removed a memory")
		}
	})

	t.Run("stale mark is refused and deletes nothing", func(t *testing.T) {
		f := newFixture(t)
		main, linked, mainMark, linkedMark := seedLinked(t, f, "stale")
		// The linked memory changes after its mark was copied.
		if _, err := f.agent.Update(context.Background(), app.UpdateRequest{
			Actor: f.agentActor(), IdempotencyKey: "stale-move",
			MemoryID: linked.MemoryID, ExpectedVersion: 1,
			Content: ptrString("El motor de base de datos usa SQLite en modo WAL."),
		}); err != nil {
			t.Fatalf("agent Update = %v", err)
		}
		code, out, errOut := f.runCommand("",
			"delete", "--memory", string(main.MemoryID), "--also", string(linked.MemoryID)+":"+linkedMark,
			"--reason", "other", "--mark", mainMark, "--confirm")
		if code != 1 {
			t.Fatalf("delete with stale --also mark exit = %d, want 1; stdout %q stderr %q", code, out, errOut)
		}
		if !strings.Contains(errOut, terminal.CommandText(terminal.Spanish, "conflict_delete_changed")) {
			t.Errorf("stderr %q does not carry the conflict message", errOut)
		}
		if !memoryExists(t, f.dbPath, main.MemoryID) || !memoryExists(t, f.dbPath, linked.MemoryID) {
			t.Errorf("a refused delete removed a memory")
		}
		if deletionMarkExists(t, f.dbPath, main.MemoryID) || deletionMarkExists(t, f.dbPath, linked.MemoryID) {
			t.Errorf("a refused delete wrote a deletion mark")
		}
	})

	t.Run("valid mark deletes both", func(t *testing.T) {
		f := newFixture(t)
		main, linked, mainMark, linkedMark := seedLinked(t, f, "valid")
		code, out, errOut := f.runCommand("",
			"delete", "--memory", string(main.MemoryID), "--also", string(linked.MemoryID)+":"+linkedMark,
			"--reason", "duplicate", "--mark", mainMark, "--confirm")
		if code != 0 {
			t.Fatalf("delete with valid --also exit = %d; stdout %q stderr %q", code, out, errOut)
		}
		if memoryExists(t, f.dbPath, main.MemoryID) || memoryExists(t, f.dbPath, linked.MemoryID) {
			t.Errorf("the confirmed delete left a memory behind")
		}
		if !deletionMarkExists(t, f.dbPath, main.MemoryID) || !deletionMarkExists(t, f.dbPath, linked.MemoryID) {
			t.Errorf("each deleted memory needs its own deletion record")
		}
		if !strings.Contains(out, terminal.DeleteReasonText(terminal.Spanish, "duplicate")) {
			t.Errorf("output does not report the reason for each memory:\n%s", out)
		}
	})
}

// Every refusal of delete leaves the database unchanged: missing reason,
// missing mark, an agent, and --confirm=false treated as absent.
func TestDeleteRefusalsLeaveTheDatabaseUnchanged(t *testing.T) {
	f := newFixture(t)
	saved := f.saveAgent(app.SaveRequest{
		IdempotencyKey:  "refusal-seed",
		Content:         "El zafiro de base de datos usa SQLite.",
		Source:          "agent",
		Scope:           domain.ScopeProject,
		Path:            f.folder("notes"),
		MemoryType:      domain.MemoryTypeSemantic,
		RetrievalCue:    "cue",
		Relevance:       "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})
	mark := previewMark(t, f, saved.MemoryID)
	cases := []struct {
		name string
		args []string
		code int
	}{
		{"missing reason", []string{"delete", "--memory", string(saved.MemoryID), "--mark", mark, "--confirm"}, 1},
		{"missing mark", []string{"delete", "--memory", string(saved.MemoryID), "--reason", "other", "--confirm"}, 1},
		{"unknown reason", []string{"delete", "--memory", string(saved.MemoryID), "--reason", "libre", "--mark", mark, "--confirm"}, 1},
		{"agent refused", []string{"--actor-kind", "agent", "delete", "--memory", string(saved.MemoryID), "--reason", "other", "--mark", mark, "--confirm"}, 1},
		{"confirm false previews only", []string{"delete", "--memory", string(saved.MemoryID), "--reason", "other", "--mark", mark, "--confirm=false"}, 0},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			code, out, errOut := f.runCommand("", tc.args...)
			if code != tc.code {
				t.Fatalf("%s exit = %d, want %d; stdout %q stderr %q", tc.name, code, tc.code, out, errOut)
			}
			if !memoryExists(t, f.dbPath, saved.MemoryID) {
				t.Errorf("%s deleted the memory", tc.name)
			}
			if deletionMarkExists(t, f.dbPath, saved.MemoryID) {
				t.Errorf("%s wrote a deletion mark", tc.name)
			}
		})
	}
}

// T170, T40: deleting the main memory and the previous one it replaced in one
// call leaves no succession case open.
func TestDeleteMainAndPreviousLeavesNoSuccessionCase(t *testing.T) {
	f := newFixture(t)
	folder := f.folder("notes")
	a := f.saveAgent(app.SaveRequest{
		IdempotencyKey:  "chain-a",
		Content:         "El motor de base de datos es SQLite.",
		Source:          "agent",
		Scope:           domain.ScopeProject,
		Path:            folder,
		MemoryType:      domain.MemoryTypeSemantic,
		RetrievalCue:    "cue",
		Relevance:       "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})
	b, err := f.agent.Supersede(context.Background(), app.SupersedeRequest{
		Actor:           f.agentActor(),
		IdempotencyKey:  "chain-b",
		MemoryID:        a.MemoryID,
		ExpectedVersion: 1,
		Content:         "El motor de base de datos es PostgreSQL.",
		Source:          "agent",
		MemoryType:      domain.MemoryTypeSemantic,
		RetrievalCue:    "cue",
		Relevance:       "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})
	if err != nil {
		t.Fatalf("agent Supersede = %v", err)
	}
	mainMark := previewMark(t, f, b.MemoryID)
	prevMark := previewMark(t, f, a.MemoryID)
	code, out, errOut := f.runCommand("",
		"delete", "--memory", string(b.MemoryID), "--also", string(a.MemoryID)+":"+prevMark,
		"--reason", "no_longer_useful", "--mark", mainMark, "--confirm")
	if code != 0 {
		t.Fatalf("delete main and previous exit = %d; stdout %q stderr %q", code, out, errOut)
	}
	if memoryExists(t, f.dbPath, a.MemoryID) || memoryExists(t, f.dbPath, b.MemoryID) {
		t.Errorf("the confirmed delete left a memory behind")
	}
	for _, c := range f.pendingCases(a.ProjectID) {
		if c.Kind == domain.CaseKindSuccession {
			t.Errorf("a succession case stayed open: %+v", c)
		}
	}
}

// T81, S5: control characters and newlines in stored content are neutralized
// in the preview and in the report, and both languages are available.
func TestDeleteNeutralizesContentAndSpeaksBothLanguages(t *testing.T) {
	for _, lang := range []string{"es", "en"} {
		t.Run(lang, func(t *testing.T) {
			f := newFixture(t)
			hostile := "El motor \x1b[31mrojo\x1b[0m con\nsalto\rretorno"
			saved := f.saveAgent(app.SaveRequest{
				IdempotencyKey:  "hostile-" + lang,
				Content:         hostile,
				Source:          "agent",
				Scope:           domain.ScopeProject,
				Path:            f.folder("notes"),
				MemoryType:      domain.MemoryTypeSemantic,
				RetrievalCue:    "cue",
				Relevance:       "rel",
				EpistemicStatus: domain.EpistemicObservation,
			})
			code, out, errOut := f.runCommand("", "--lang", lang, "delete", "--memory", string(saved.MemoryID))
			if code != 0 {
				t.Fatalf("delete preview (%s) exit = %d, stderr %q", lang, code, errOut)
			}
			assertSafeOutput(t, "stdout", out)
			l := terminal.Language(lang)
			for _, want := range []string{
				`\x1b[31mrojo\x1b[0m`,
				`\n`,
				`\r`,
				terminal.CommandText(l, "delete_preview_heading"),
				terminal.CommandText(l, "delete_not_covered"),
				terminal.CommandText(l, "delete_confirm_hint"),
			} {
				if !strings.Contains(out, want) {
					t.Errorf("preview (%s) does not contain %q:\n%s", lang, want, out)
				}
			}
			if strings.ContainsRune(out, '\x1b') {
				t.Errorf("preview (%s) carries a raw ESC:\n%q", lang, out)
			}
		})
	}
}

// S4, S5: status --cleanup runs the physical cleanup and reports complete with
// exit 0; an agent gets forbidden and nothing runs.
func TestStatusCleanupCommand(t *testing.T) {
	f := newFixture(t)
	code, out, errOut := f.runCommand("", "status", "--cleanup")
	if code != 0 {
		t.Fatalf("status --cleanup exit = %d; stdout %q stderr %q", code, out, errOut)
	}
	if !strings.Contains(out, terminal.CommandText(terminal.Spanish, "cleanup_complete")) {
		t.Errorf("status --cleanup output does not report complete:\n%s", out)
	}
	code, out, errOut = f.runCommand("", "--actor-kind", "agent", "status", "--cleanup")
	if code != 1 {
		t.Fatalf("status --cleanup as agent exit = %d, want 1; stdout %q stderr %q", code, out, errOut)
	}
	if !strings.Contains(errOut, terminal.ErrorText(terminal.Spanish, "forbidden")) {
		t.Errorf("stderr %q does not carry the translated forbidden text", errOut)
	}
}

// failingWriteStore wraps the real store and makes the write transaction of a
// deletion fail for one memory id, so a test can reproduce a delete that fails
// after the --also deletions succeeded.
type failingWriteStore struct {
	*sqlite.Store
	failID domain.ID
}

func (s *failingWriteStore) WithinTx(ctx context.Context, fn func(context.Context, port.MemoryTx) error) error {
	return s.Store.WithinTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		return fn(ctx, &failingWriteTx{MemoryTx: tx, failID: s.failID})
	})
}

type failingWriteTx struct {
	port.MemoryTx
	failID domain.ID
}

func (t *failingWriteTx) CurrentMemory(ctx context.Context, id domain.ID) (port.MemoryRecord, error) {
	if id == t.failID {
		return port.MemoryRecord{}, domain.NewError(domain.CodeNotFound, "memory_id", nil)
	}
	return t.MemoryTx.CurrentMemory(ctx, id)
}

// S4, S5: one failed deletion does not undo the earlier ones and the report
// says which were deleted and which were not.
func TestDeletePartialReport(t *testing.T) {
	f := newFixture(t)
	main, linked, mainMark, linkedMark := seedLinked(t, f, "partial")
	store := &failingWriteStore{Store: f.store, failID: main.MemoryID}
	inspector, err := gitadapter.NewInspector(10 * time.Second)
	if err != nil {
		t.Fatalf("NewInspector: %v", err)
	}
	client := app.NewTrustedClientEntry(app.Dependencies{
		Store: store, Inspector: inspector, Clock: system.NewClock(), IDs: system.NewIDGenerator(),
		Detector: secretdetect.New(), SchemaVersion: sqlite.SchemaVersion,
	})
	u := &ui{lang: terminal.Spanish, in: bufio.NewReader(strings.NewReader("")), out: new(bytes.Buffer), err: new(bytes.Buffer)}
	code := u.runDelete(context.Background(), client, options{
		person: "person-1", device: "device-1",
		memoryID: string(main.MemoryID), reason: "other", mark: mainMark, confirm: true,
		also: []string{string(linked.MemoryID) + ":" + linkedMark},
	})
	out := u.out.(*bytes.Buffer).String()
	errOut := u.err.(*bytes.Buffer).String()
	if code != 1 {
		t.Fatalf("partial delete exit = %d, want 1; stdout %q stderr %q", code, out, errOut)
	}
	if memoryExists(t, f.dbPath, linked.MemoryID) {
		t.Errorf("the --also memory was not deleted before the failure")
	}
	if !memoryExists(t, f.dbPath, main.MemoryID) {
		t.Errorf("the failed main deletion removed the memory")
	}
	for _, want := range []string{
		terminal.CommandText(terminal.Spanish, "delete_deleted_heading"),
		terminal.CommandText(terminal.Spanish, "delete_not_deleted_heading"),
		terminal.CommandText(terminal.Spanish, "delete_partial_notice"),
		string(linked.MemoryID),
		string(main.MemoryID),
	} {
		if !strings.Contains(out, want) {
			t.Errorf("partial report does not contain %q:\n%s", want, out)
		}
	}
}

// T169, S5: the preview names the effect on a previous memory, counts the
// linked memories of other projects that are hidden, and shows each linked
// memory with its own mark previewed on its own.
func TestDeletePreviewEffectsAndHiddenLinked(t *testing.T) {
	f := newFixture(t)
	folder := f.folder("notes")
	global, err := f.trusted.Save(context.Background(), app.SaveRequest{
		Actor:           f.personActor(),
		IdempotencyKey:  "hidden-global",
		Content:         "Decidimos usar SQLite en todos los proyectos.",
		Source:          "agent",
		Scope:           domain.ScopeGlobal,
		Path:            folder,
		MemoryType:      domain.MemoryTypeDecision,
		RetrievalCue:    "cue",
		Relevance:       "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})
	if err != nil {
		t.Fatalf("trusted Save(global) = %v", err)
	}
	other := f.saveAgent(app.SaveRequest{
		IdempotencyKey:  "hidden-other",
		Content:         "El motor de base de datos del proyecto.",
		Source:          "agent",
		Scope:           domain.ScopeProject,
		Path:            f.folder("notes-other-project"),
		MemoryType:      domain.MemoryTypeSemantic,
		RetrievalCue:    "cue",
		Relevance:       "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})
	if _, err := f.trusted.Link(context.Background(), app.LinkRequest{
		Actor: f.personActor(), IdempotencyKey: "hidden-link",
		FromMemoryID: global.MemoryID, ToMemoryID: other.MemoryID,
		RelationType: domain.RelationTypeRelatesTo,
	}); err != nil {
		t.Fatalf("trusted Link = %v", err)
	}
	code, out, errOut := f.runCommand("", "delete", "--memory", string(global.MemoryID))
	if code != 0 {
		t.Fatalf("delete preview exit = %d; stdout %q stderr %q", code, out, errOut)
	}
	for _, want := range []string{
		terminal.CommandText(terminal.Spanish, "label_hidden_linked") + ": 1",
		terminal.CommandText(terminal.Spanish, "delete_not_covered"),
	} {
		if !strings.Contains(out, want) {
			t.Errorf("preview does not contain %q:\n%s", want, out)
		}
	}
	if strings.Contains(out, string(other.MemoryID)) {
		t.Errorf("preview lists a linked memory of another project:\n%s", out)
	}

	// A scheduled replacement shows the annulled effect text in its preview.
	a := f.saveAgent(app.SaveRequest{
		IdempotencyKey:  "annulled-a",
		Content:         "El motor de base de datos es SQLite.",
		Source:          "agent",
		Scope:           domain.ScopeProject,
		Path:            folder,
		MemoryType:      domain.MemoryTypeSemantic,
		RetrievalCue:    "cue",
		Relevance:       "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})
	startB := time.Now().UTC().Add(72 * time.Hour)
	b, err := f.agent.Supersede(context.Background(), app.SupersedeRequest{
		Actor: f.agentActor(), IdempotencyKey: "annulled-b",
		MemoryID: a.MemoryID, ExpectedVersion: 1,
		Content: "El motor de base de datos es PostgreSQL.", Source: "agent",
		MemoryType: domain.MemoryTypeSemantic, RetrievalCue: "cue", Relevance: "rel",
		EpistemicStatus: domain.EpistemicObservation, ValidFrom: &startB,
	})
	if err != nil {
		t.Fatalf("agent Supersede = %v", err)
	}
	code, out, errOut = f.runCommand("", "delete", "--memory", string(b.MemoryID))
	if code != 0 {
		t.Fatalf("delete preview of scheduled replacement exit = %d; stdout %q stderr %q", code, out, errOut)
	}
	if !strings.Contains(out, terminal.CommandText(terminal.Spanish, "delete_effect_annulled")) {
		t.Errorf("preview does not name the annulled effect:\n%s", out)
	}
}

// E5T5 fix 1: a repeated --also id and an --also id equal to --memory are
// refused with invalid_input on also before anything is deleted.
func TestDeleteAlsoDuplicatesRefusedBeforeDeleting(t *testing.T) {
	t.Run("repeated also id", func(t *testing.T) {
		f := newFixture(t)
		main, linked, mainMark, linkedMark := seedLinked(t, f, "dup")
		code, out, errOut := f.runCommand("",
			"delete", "--memory", string(main.MemoryID),
			"--also", string(linked.MemoryID)+":"+linkedMark,
			"--also", string(linked.MemoryID)+":"+linkedMark,
			"--reason", "other", "--mark", mainMark, "--confirm")
		if code != 1 {
			t.Fatalf("repeated --also exit = %d, want 1; stdout %q stderr %q", code, out, errOut)
		}
		if !strings.Contains(errOut, "[invalid_input]") {
			t.Errorf("stderr %q does not carry invalid_input", errOut)
		}
		if !memoryExists(t, f.dbPath, main.MemoryID) || !memoryExists(t, f.dbPath, linked.MemoryID) {
			t.Errorf("a refused delete removed a memory")
		}
		if deletionMarkExists(t, f.dbPath, main.MemoryID) || deletionMarkExists(t, f.dbPath, linked.MemoryID) {
			t.Errorf("a refused delete wrote a deletion mark")
		}
	})
	t.Run("also equal to memory", func(t *testing.T) {
		f := newFixture(t)
		main, _, mainMark, _ := seedLinked(t, f, "self")
		code, out, errOut := f.runCommand("",
			"delete", "--memory", string(main.MemoryID),
			"--also", string(main.MemoryID)+":"+mainMark,
			"--reason", "other", "--mark", mainMark, "--confirm")
		if code != 1 {
			t.Fatalf("self --also exit = %d, want 1; stdout %q stderr %q", code, out, errOut)
		}
		if !strings.Contains(errOut, "[invalid_input]") {
			t.Errorf("stderr %q does not carry invalid_input", errOut)
		}
		if !memoryExists(t, f.dbPath, main.MemoryID) {
			t.Errorf("a refused delete removed the main memory")
		}
		if deletionMarkExists(t, f.dbPath, main.MemoryID) {
			t.Errorf("a refused delete wrote a deletion mark")
		}
	})
}

// E5T5 fix 2: the printed confirmation command is runnable as it is: it carries
// the global options the person used, shell-quoted when needed.
func TestDeleteConfirmCommandCarriesGlobalOptions(t *testing.T) {
	f := newFixture(t)
	saved := f.saveAgent(app.SaveRequest{
		IdempotencyKey:  "hint-seed",
		Content:         "El zafiro de base de datos usa SQLite.",
		Source:          "agent",
		Scope:           domain.ScopeProject,
		Path:            f.folder("notes"),
		MemoryType:      domain.MemoryTypeSemantic,
		RetrievalCue:    "cue",
		Relevance:       "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})
	code, out, errOut := f.runCommand("", "delete", "--memory", string(saved.MemoryID))
	if code != 0 {
		t.Fatalf("preview exit = %d; stderr %q", code, errOut)
	}
	mark := markPattern.FindString(out)
	var hint string
	for _, line := range strings.Split(out, "\n") {
		if strings.HasPrefix(line, "  mnemora ") && strings.Contains(line, " delete ") {
			hint = strings.TrimSpace(line)
		}
	}
	if hint == "" {
		t.Fatalf("preview carries no confirmation command:\n%s", out)
	}
	want := "mnemora --db " + f.dbPath + " --person person-1 --device device-1 delete --memory " +
		string(saved.MemoryID) + " --reason " + terminal.CommandText(terminal.Spanish, "delete_reason_placeholder") +
		" --mark " + mark + " --confirm"
	if hint != want {
		t.Errorf("confirmation command = %q, want %q", hint, want)
	}

	// A value with characters outside the safe set is shell-quoted.
	code, out, errOut = f.runCommand("", "--person", "person 1", "delete", "--memory", string(saved.MemoryID))
	if code != 0 {
		t.Fatalf("preview with spaced person exit = %d; stderr %q", code, errOut)
	}
	if !strings.Contains(out, "mnemora --db "+f.dbPath+" --person 'person 1' --device device-1 delete --memory ") {
		t.Errorf("confirmation command does not shell-quote the spaced person:\n%s", out)
	}
}

// E5T5 fix 3: the preview explains how to include a linked memory with --also,
// and --also without --confirm validates the values and appears in the printed
// command.
func TestDeleteAlsoHintAndPreviewValidation(t *testing.T) {
	for _, lang := range []string{"es", "en"} {
		t.Run("hint "+lang, func(t *testing.T) {
			f := newFixture(t)
			main, linked, mainMark, linkedMark := seedLinked(t, f, "hint-"+lang)
			code, out, errOut := f.runCommand("", "--lang", lang, "delete", "--memory", string(main.MemoryID))
			if code != 0 {
				t.Fatalf("preview exit = %d; stderr %q", code, errOut)
			}
			l := terminal.Language(lang)
			if !strings.Contains(out, terminal.CommandText(l, "delete_also_hint")) {
				t.Errorf("preview (%s) does not explain --also:\n%s", lang, out)
			}
			// The hint comes after the linked memories.
			if strings.Index(out, terminal.CommandText(l, "delete_also_hint")) <
				strings.Index(out, string(linked.MemoryID)) {
				t.Errorf("--also hint appears before the linked memories:\n%s", out)
			}

			// With --also and no --confirm: valid values appear in the command.
			code, out, errOut = f.runCommand("", "--lang", lang, "delete", "--memory", string(main.MemoryID),
				"--also", string(linked.MemoryID)+":"+linkedMark)
			if code != 0 {
				t.Fatalf("preview with --also exit = %d; stderr %q", code, errOut)
			}
			wantAlso := "--also " + string(linked.MemoryID) + ":" + linkedMark
			if !strings.Contains(out, wantAlso) {
				t.Errorf("printed command (%s) does not carry %q:\n%s", lang, wantAlso, out)
			}
			if !memoryExists(t, f.dbPath, main.MemoryID) || !memoryExists(t, f.dbPath, linked.MemoryID) {
				t.Errorf("a preview without --confirm deleted a memory")
			}

			// Unknown id without --confirm is refused and deletes nothing.
			code, _, errOut = f.runCommand("", "--lang", lang, "delete", "--memory", string(main.MemoryID),
				"--also", "no-such-memory:"+linkedMark)
			if code != 1 {
				t.Fatalf("preview with unknown --also exit = %d, want 1; stderr %q", code, errOut)
			}
			if !strings.Contains(errOut, terminal.CommandText(l, "refusal_delete_also_unknown")) {
				t.Errorf("stderr %q does not explain the unknown --also id", errOut)
			}

			// Stale mark without --confirm is refused.
			stale := linkedMark[:len(linkedMark)-1] + "0"
			if stale == linkedMark {
				stale = linkedMark[:len(linkedMark)-1] + "1"
			}
			code, _, errOut = f.runCommand("", "--lang", lang, "delete", "--memory", string(main.MemoryID),
				"--also", string(linked.MemoryID)+":"+stale)
			if code != 1 {
				t.Fatalf("preview with stale --also exit = %d, want 1; stderr %q", code, errOut)
			}
			if !strings.Contains(errOut, terminal.CommandText(l, "conflict_delete_changed")) {
				t.Errorf("stderr %q does not carry the conflict message", errOut)
			}

			// A repeated --also without --confirm is refused with invalid_input.
			code, _, errOut = f.runCommand("", "--lang", lang, "delete", "--memory", string(main.MemoryID),
				"--also", string(linked.MemoryID)+":"+linkedMark,
				"--also", string(linked.MemoryID)+":"+linkedMark)
			if code != 1 {
				t.Fatalf("preview with duplicate --also exit = %d, want 1; stderr %q", code, errOut)
			}
			if !strings.Contains(errOut, "[invalid_input]") {
				t.Errorf("stderr %q does not carry invalid_input", errOut)
			}
			if !memoryExists(t, f.dbPath, main.MemoryID) || !memoryExists(t, f.dbPath, linked.MemoryID) {
				t.Errorf("a refused preview deleted a memory")
			}
			_ = mainMark
		})
	}
}

// E5T5 fix 4: the linked list names the relation with a translated label
// ("Vínculo" / "Link") without changing the kind label elsewhere.
func TestDeleteLinkedListUsesTranslatedLinkLabel(t *testing.T) {
	for _, lang := range []string{"es", "en"} {
		t.Run(lang, func(t *testing.T) {
			f := newFixture(t)
			main, _, _, _ := seedLinked(t, f, "label-"+lang)
			code, out, errOut := f.runCommand("", "--lang", lang, "delete", "--memory", string(main.MemoryID))
			if code != 0 {
				t.Fatalf("preview exit = %d; stderr %q", code, errOut)
			}
			l := terminal.Language(lang)
			label := terminal.CommandText(l, "label_delete_link")
			if label != "Vínculo" && label != "Link" {
				t.Fatalf("label_delete_link = %q, want Vínculo or Link", label)
			}
			if !strings.Contains(out, label+": ") {
				t.Errorf("preview (%s) does not label the linked relation %q:\n%s", lang, label, out)
			}
			if strings.Contains(out, terminal.CommandText(l, "label_kind")+": relacionada") ||
				strings.Contains(out, terminal.CommandText(l, "label_kind")+": related") {
				t.Errorf("preview (%s) still labels the relation as kind:\n%s", lang, out)
			}
		})
	}
}

// R1-001: status --cleanup refuses the options of the path status instead of
// ignoring them: invalid_input on cleanup, exit 1, nothing run.
func TestStatusCleanupRefusesExtraOptions(t *testing.T) {
	f := newFixture(t)
	path := f.folder("notes")
	cases := []struct {
		name string
		args []string
	}{
		{"path", []string{"status", "--cleanup", "--path", path}},
		{"confirm", []string{"status", "--cleanup", "--confirm"}},
		{"project id", []string{"status", "--cleanup", "--project-id", "project-1"}},
		{"match token", []string{"status", "--cleanup", "--match-token", "token-1"}},
	}
	for _, tc := range cases {
		code, out, errOut := f.runCommand("", tc.args...)
		if code != 1 || !strings.Contains(errOut, "[invalid_input]") || strings.TrimSpace(out) != "" {
			t.Errorf("%s exit = %d, want 1 with invalid_input and no output; stdout %q stderr %q", tc.name, code, out, errOut)
		}
	}
}

// R1-002: sameVerifiedState compares a fresh preview with the one verified at
// the start, ignoring only what the deletions of the chosen memories cause.
func TestSameVerifiedState(t *testing.T) {
	const mainID, linkedID, otherID = domain.ID("mem-main"), domain.ID("mem-linked"), domain.ID("mem-other")
	base := app.DeletePreviewResult{
		MemoryID: mainID, CurrentVersion: 1, Content: "El motor es SQLite.",
		MemoryType: domain.MemoryTypeSemantic, Status: domain.StatusActive, Scope: domain.ScopeProject,
		VersionCount: 1, EvidenceCount: 1, RelationCount: 1, OpenCaseCount: 1,
		Linked: []app.LinkedMemory{
			{MemoryID: linkedID, Link: app.DeleteLinkRelated},
			{MemoryID: otherID, Link: app.DeleteLinkContradiction},
		},
		Effects: []app.DeleteEffect{{MemoryID: linkedID, Effect: "annulled"}},
	}
	chosen := map[domain.ID]bool{linkedID: true}
	cases := []struct {
		name string
		edit func(*app.DeletePreviewResult)
		want bool
	}{
		{"identical", func(*app.DeletePreviewResult) {}, true},
		{"only chosen links, relations and effects gone", func(r *app.DeletePreviewResult) {
			r.Linked, r.RelationCount, r.Effects = r.Linked[1:], 0, nil
		}, true},
		{"a new linked memory", func(r *app.DeletePreviewResult) {
			r.Linked = append(r.Linked, app.LinkedMemory{MemoryID: "mem-new", Link: app.DeleteLinkCandidate})
		}, false},
		{"a new case", func(r *app.DeletePreviewResult) { r.OpenCaseCount++ }, false},
		{"a new effect", func(r *app.DeletePreviewResult) {
			r.Effects = append(r.Effects, app.DeleteEffect{MemoryID: otherID, Effect: "succession"})
		}, false},
		{"a changed status", func(r *app.DeletePreviewResult) { r.Status = domain.StatusSuperseded }, false},
		{"a new hidden one", func(r *app.DeletePreviewResult) { r.HiddenLinked++ }, false},
		{"one more evidence", func(r *app.DeletePreviewResult) { r.EvidenceCount++ }, false},
	}
	for _, tc := range cases {
		fresh := base
		fresh.Linked = append([]app.LinkedMemory{}, base.Linked...)
		fresh.Effects = append([]app.DeleteEffect{}, base.Effects...)
		tc.edit(&fresh)
		if got := sameVerifiedState(deletePlanEntry{preview: base}, fresh, chosen); got != tc.want {
			t.Errorf("%s: sameVerifiedState = %v, want %v", tc.name, got, tc.want)
		}
	}
}
