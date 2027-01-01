package main

import (
	"bufio"
	"bytes"
	"context"
	"slices"
	"strings"
	"testing"
	"time"

	gitadapter "github.com/J0mendo-d3v/Mnemora/internal/adapter/git"
	"github.com/J0mendo-d3v/Mnemora/internal/adapter/secretdetect"
	"github.com/J0mendo-d3v/Mnemora/internal/adapter/sqlite"
	"github.com/J0mendo-d3v/Mnemora/internal/adapter/system"
	"github.com/J0mendo-d3v/Mnemora/internal/adapter/terminal"
	"github.com/J0mendo-d3v/Mnemora/internal/app"
	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// seedReplacementProposal stores a confirmed decision, an existing replacement
// with an open contradiction case and proposes the replacement. It returns the
// confirmed memory, the existing replacement and the opened proposal case.
func seedReplacementProposal(t *testing.T, f *fixture, key string) (app.SaveResult, app.SaveResult, app.PendingCase) {
	t.Helper()
	folder := f.folder("notes-" + key)
	saveDecision := func(name, content string) app.SaveResult {
		res := f.saveAgent(app.SaveRequest{
			IdempotencyKey:  key + "-" + name,
			Content:         content,
			Source:          "agent",
			Scope:           domain.ScopeProject,
			Path:            folder,
			MemoryType:      domain.MemoryTypeDecision,
			RetrievalCue:    "cue",
			Relevance:       "rel",
			EpistemicStatus: domain.EpistemicObservation,
		})
		return res
	}
	confirmed := saveDecision("confirmed", "Decidimos usar SQLite como motor.")
	f.confirmDecision(confirmed.MemoryID, confirmed.PendingCaseID)
	replacement := saveDecision("replacement", "Decidimos usar PostgreSQL como motor.")
	other := f.saveAgent(app.SaveRequest{
		IdempotencyKey:  key + "-other",
		Content:         "El motor de base de datos no es PostgreSQL.",
		Source:          "agent",
		Scope:           domain.ScopeProject,
		Path:            folder,
		MemoryType:      domain.MemoryTypeSemantic,
		RetrievalCue:    "cue",
		Relevance:       "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})
	// A contradiction case follows the existing replacement, so the user must
	// see it before approving (T111).
	if _, err := f.agent.Link(context.Background(), app.LinkRequest{
		Actor:          f.agentActor(),
		IdempotencyKey: key + "-link",
		FromMemoryID:   replacement.MemoryID,
		ToMemoryID:     other.MemoryID,
		RelationType:   domain.RelationTypeContradicts,
		Reason:         "una dice que si y la otra que no",
	}); err != nil {
		t.Fatalf("agent Link = %v", err)
	}
	res, err := f.agent.Supersede(context.Background(), app.SupersedeRequest{
		Actor:           f.agentActor(),
		IdempotencyKey:  key + "-propose",
		MemoryID:        confirmed.MemoryID,
		ExpectedVersion: 1,
		ReplacementID:   replacement.MemoryID,
	})
	if err != nil {
		t.Fatalf("agent Supersede = %v", err)
	}
	for _, c := range f.pendingCases(confirmed.ProjectID) {
		if c.CaseID == res.PendingCaseID {
			return confirmed, replacement, c
		}
	}
	t.Fatalf("pending cases do not contain the proposal %q", res.PendingCaseID)
	return app.SaveResult{}, app.SaveResult{}, app.PendingCase{}
}

// T111 at the terminal command: before approving a replacement proposal the
// command shows the current decision, the proposed content in full, its type,
// start, evidence count, whether it is an existing memory and the candidate's
// other open cases (the contradiction), in Spanish and English, with no
// interactive stdin.
func TestT111PendingShowsReplacementAndCandidateOtherCases(t *testing.T) {
	for _, lang := range []string{"es", "en"} {
		t.Run(lang, func(t *testing.T) {
			f := newFixture(t)
			confirmed, replacement, open := seedReplacementProposal(t, f, "repl-"+lang)
			code, out, errOut := f.runCommand("", "--lang", lang, "pending", "--kind", "approval")
			if code != 0 {
				t.Fatalf("pending exit = %d, stderr %q, stdout %q", code, errOut, out)
			}
			assertSafeOutput(t, "stdout", out)
			l := terminal.Language(lang)
			for _, want := range []string{
				terminal.CommandText(l, "label_current_content"),
				"Decidimos usar SQLite como motor.",
				terminal.CommandText(l, "label_proposed_content"),
				"Decidimos usar PostgreSQL como motor.",
				terminal.CommandText(l, "label_proposed_type"),
				string(domain.MemoryTypeDecision),
				terminal.CommandText(l, "label_proposed_start"),
				terminal.CommandText(l, "label_proposed_evidence_count"),
				terminal.CommandText(l, "replacement_kind_existing"),
				terminal.CommandText(l, "label_candidate_other_cases"),
				string(replacement.MemoryID),
				string(open.CaseID),
				"una dice que si y la otra que no",
				terminal.CauseCodeText(l, string(domain.CaseCauseContradiction)),
			} {
				if !strings.Contains(out, want) {
					t.Errorf("pending (%s) output does not contain %q:\n%s", lang, want, out)
				}
			}
			// The raw JSON of a proposed change never reaches the output as the
			// only view: here the replacement case has no JSON payload at all.
			if strings.Contains(out, "replacement_memory_id=") {
				t.Errorf("pending (%s) printed the raw replacement payload:\n%s", lang, out)
			}
			// The confirmed memory is intact and the case is still open.
			got := f.get(confirmed.MemoryID)
			if got.Status != domain.StatusActive || got.DecisionConfirmation != domain.DecisionConfirmed {
				t.Errorf("confirmed memory changed by listing: %+v", got)
			}
			if status, _ := caseStatus(t, f.dbPath, open.CaseID); status != "open" {
				t.Errorf("case status = %q, want open without an answer", status)
			}
		})
	}
}

// T111 + resolve: the person approves the replacement proposal from the
// command line without stdin; the command shows what is approved and then what
// was approved and when the previous one closed.
func TestT111ResolveReplacementShowsApprovalAndClosingInstant(t *testing.T) {
	f := newFixture(t)
	confirmed, _, open := seedReplacementProposal(t, f, "repl-resolve")
	code, out, errOut := f.runCommand("", "--lang", "es",
		"resolve", "--case", string(open.CaseID),
		"--resolution", "approved",
		"--reason", "la persona aprueba el reemplazo",
		"--expected-version", "1",
	)
	if code != 0 {
		t.Fatalf("resolve exit = %d, stderr %q, stdout %q", code, errOut, out)
	}
	assertSafeOutput(t, "stdout", out)
	for _, want := range []string{
		terminal.CommandText(terminal.Spanish, "label_current_content"),
		"Decidimos usar PostgreSQL como motor.",
		terminal.CommandText(terminal.Spanish, "label_candidate_other_cases"),
		"una dice que si y la otra que no",
		terminal.CommandText(terminal.Spanish, "case_closed"),
		terminal.CommandText(terminal.Spanish, "label_previous_closed_at"),
		terminal.CommandText(terminal.Spanish, "label_replacement_memory"),
	} {
		if !strings.Contains(out, want) {
			t.Errorf("resolve output does not contain %q:\n%s", want, out)
		}
	}
	if status, resolution := caseStatus(t, f.dbPath, open.CaseID); status != "closed" || resolution != "approved" {
		t.Errorf("case = %s/%s, want closed/approved", status, resolution)
	}
	old := f.get(confirmed.MemoryID)
	if old.Status != domain.StatusSuperseded || old.ValidUntil == nil {
		t.Errorf("confirmed memory = status %q valid_until %v, want superseded", old.Status, old.ValidUntil)
	}
}

// T166 at the command: a proposed change of a confirmed decision is shown field
// by field, current value and proposed value, never as raw JSON only.
func TestT166PendingShowsProposedChangeFieldByField(t *testing.T) {
	f := newFixture(t)
	folder := f.folder("notes")
	saved := f.saveDecision("Decidimos usar SQLite como motor.", folder)
	f.confirmDecision(saved.MemoryID, saved.PendingCaseID)
	newContent := "Decidimos usar PostgreSQL como motor."
	if _, err := f.agent.Update(context.Background(), app.UpdateRequest{
		Actor:           f.agentActor(),
		IdempotencyKey:  "fields-propose",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         &newContent,
		MemoryType:      typePtr(domain.MemoryTypeSemantic),
	}); err != nil {
		t.Fatalf("agent Update = %v", err)
	}
	code, out, errOut := f.runCommand("", "--lang", "es", "pending")
	if code != 0 {
		t.Fatalf("pending exit = %d, stderr %q, stdout %q", code, errOut, out)
	}
	assertSafeOutput(t, "stdout", out)
	for _, want := range []string{
		terminal.CommandText(terminal.Spanish, "label_current_content"),
		"Decidimos usar SQLite como motor.",
		terminal.CommandText(terminal.Spanish, "label_proposed_value"),
		newContent,
		"memory_type",
		string(domain.MemoryTypeDecision),
		string(domain.MemoryTypeSemantic),
	} {
		if !strings.Contains(out, want) {
			t.Errorf("pending output does not contain %q:\n%s", want, out)
		}
	}
	if strings.Contains(out, `{"`) {
		t.Errorf("pending printed the raw JSON payload:\n%s", out)
	}
}

// T81: stored control characters in the proposed content and the candidate's
// other cases are neutralized before output.
func TestT81ReplacementOutputNeutralizesControlCharacters(t *testing.T) {
	f := newFixture(t)
	folder := f.folder("notes")
	confirmed := f.saveDecision("Decidimos usar SQLite como motor.", folder)
	f.confirmDecision(confirmed.MemoryID, confirmed.PendingCaseID)
	hostile := "Decidimos \x1b[31mPostgreSQL\x1b[0m con\nsalto"
	req := app.SupersedeRequest{
		Actor:           f.agentActor(),
		IdempotencyKey:  "t81-replacement",
		MemoryID:        confirmed.MemoryID,
		ExpectedVersion: 1,
		Content:         hostile,
		Source:          "agent",
		MemoryType:      domain.MemoryTypeDecision,
		RetrievalCue:    "cue",
		Relevance:       "rel",
		EpistemicStatus: domain.EpistemicObservation,
	}
	res, err := f.agent.Supersede(context.Background(), req)
	if err != nil {
		t.Fatalf("agent Supersede = %v", err)
	}
	code, out, errOut := f.runCommand("", "pending")
	if code != 0 {
		t.Fatalf("pending exit = %d, stderr %q, stdout %q", code, errOut, out)
	}
	assertSafeOutput(t, "stdout", out)
	if strings.ContainsRune(out, '\x1b') {
		t.Errorf("pending output carries a raw ESC:\n%q", out)
	}
	if !strings.Contains(out, `\x1b[31mPostgreSQL\x1b[0m`) {
		t.Errorf("pending output does not show the neutralized proposed content:\n%s", out)
	}
	if status, _ := caseStatus(t, f.dbPath, res.PendingCaseID); status != "open" {
		t.Errorf("case status = %q, want open without an answer", status)
	}
}

// failingReadStore wraps the real store and makes reads of one memory id fail,
// so a test can reproduce a proposal detail that cannot be read.
type failingReadStore struct {
	*sqlite.Store
	failID domain.ID
}

func (s *failingReadStore) WithinReadTx(ctx context.Context, fn func(context.Context, port.MemoryTx) error) error {
	return s.Store.WithinReadTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		return fn(ctx, &failingReadTx{MemoryTx: tx, failID: s.failID})
	})
}

type failingReadTx struct {
	port.MemoryTx
	failID domain.ID
}

func (t *failingReadTx) CurrentMemory(ctx context.Context, id domain.ID) (port.MemoryRecord, error) {
	if id == t.failID {
		return port.MemoryRecord{}, domain.NewError(domain.CodeNotFound, "memory_id", nil)
	}
	return t.MemoryTx.CurrentMemory(ctx, id)
}

// failingReadCommand runs the command against a store whose reads of failID
// fail, the way a rejected read of the proposal detail happens in the command.
func failingReadCommand(t *testing.T, f *fixture, failID domain.ID, stdin string, args ...string) (int, string, string) {
	t.Helper()
	store := &failingReadStore{Store: f.store, failID: failID}
	inspector, err := gitadapter.NewInspector(10 * time.Second)
	if err != nil {
		t.Fatalf("NewInspector: %v", err)
	}
	clock := system.NewClock()
	ids := system.NewIDGenerator()
	deps := app.Dependencies{
		Store: store, Inspector: inspector, Clock: clock, IDs: ids,
		Detector: secretdetect.New(), SchemaVersion: sqlite.SchemaVersion,
	}
	client := app.NewTrustedClientEntry(deps)
	full := append([]string{"--db", f.dbPath, "--person", "person-1", "--device", "device-1"}, args...)
	opts, positional, err := parseArgs(full)
	if err != nil {
		t.Fatalf("parseArgs: %v", err)
	}
	u := &ui{lang: terminal.Spanish, in: bufio.NewReader(strings.NewReader(stdin)), out: new(bytes.Buffer), err: new(bytes.Buffer)}
	ctx := context.Background()
	var code int
	switch positional[0] {
	case "resolve":
		code = u.runResolve(ctx, client, opts)
	case "pending":
		code = u.runPending(ctx, client, opts)
	default:
		t.Fatalf("unexpected command %q", positional[0])
	}
	return code, u.out.(*bytes.Buffer).String(), u.err.(*bytes.Buffer).String()
}

// E4T5 review notice: a proposal detail that cannot be read must stop an
// approval with that error and write nothing; a rejection may continue with a
// notice that the detail could not be read.
func TestE4UnreadableProposalDetailFailsClosed(t *testing.T) {
	f := newFixture(t)
	confirmed, _, open := seedReplacementProposal(t, f, "unreadable")
	candidateID := f.pendingCases(confirmed.ProjectID)
	var replacementID domain.ID
	for _, c := range candidateID {
		if c.CaseID == open.CaseID {
			replacementID = c.ReplacementMemoryID
		}
	}
	if replacementID.IsEmpty() {
		t.Fatalf("pending cases = %+v, want the replacement case", candidateID)
	}

	// Approving with an unreadable candidate must fail closed and write nothing.
	code, out, errOut := failingReadCommand(t, f, replacementID, "",
		"resolve", "--case", string(open.CaseID), "--resolution", "approved",
		"--reason", "la persona aprueba", "--expected-version", "1")
	if code == 0 {
		t.Fatalf("approve with unreadable detail exit = 0, want failure; stdout %q stderr %q", out, errOut)
	}
	if !strings.Contains(errOut, terminal.ErrorText(terminal.Spanish, string(domain.CodeNotFound))) {
		t.Errorf("stderr %q does not report the read error", errOut)
	}
	if status, resolution := caseStatus(t, f.dbPath, open.CaseID); status != "open" || resolution != "" {
		t.Errorf("case = %s/%s, want open: approving wrote nothing", status, resolution)
	}

	// Rejecting continues and closes the case with a notice that the detail
	// could not be read.
	code, out, errOut = failingReadCommand(t, f, replacementID, "",
		"resolve", "--case", string(open.CaseID), "--resolution", "rejected",
		"--reason", "la persona lo rechaza", "--expected-version", "1")
	if code != 0 {
		t.Fatalf("reject with unreadable detail exit = %d, stderr %q, stdout %q", code, errOut, out)
	}
	if !strings.Contains(errOut, terminal.CommandText(terminal.Spanish, "notice_detail_unavailable")) {
		t.Errorf("stderr %q does not carry the notice that the detail could not be read", errOut)
	}
	if status, resolution := caseStatus(t, f.dbPath, open.CaseID); status != "closed" || resolution != "rejected" {
		t.Errorf("case = %s/%s, want closed/rejected", status, resolution)
	}
}

// E4T5 review notice: in runPending an approval of a proposal whose candidate
// cannot be read stops with the error and does not resolve the case.
func TestE4PendingUnreadableDetailFailsClosed(t *testing.T) {
	f := newFixture(t)
	confirmed, _, open := seedReplacementProposal(t, f, "unreadable-pending")
	var replacementID domain.ID
	for _, c := range f.pendingCases(confirmed.ProjectID) {
		if c.CaseID == open.CaseID {
			replacementID = c.ReplacementMemoryID
		}
	}
	code, out, errOut := failingReadCommand(t, f, replacementID, "s\n",
		"pending", "--kind", "approval")
	if code == 0 {
		t.Fatalf("pending approve with unreadable detail exit = 0, want failure; stdout %q stderr %q", out, errOut)
	}
	if !strings.Contains(errOut, terminal.ErrorText(terminal.Spanish, string(domain.CodeNotFound))) {
		t.Errorf("stderr %q does not report the read error", errOut)
	}
	if status, _ := caseStatus(t, f.dbPath, open.CaseID); status != "open" {
		t.Errorf("case status = %q, want open: approving wrote nothing", status)
	}
}

// E4T5 review notice: a history read that fails is not ignored: the proposed
// field view reports the error and does not show the current topic_key as if
// it were empty.
func TestE4UnreadableHistoryIsReportedNotIgnored(t *testing.T) {
	f := newFixture(t)
	folder := f.folder("notes")
	saved := f.saveDecision("Decidimos usar SQLite como motor.", folder)
	f.confirmDecision(saved.MemoryID, saved.PendingCaseID)
	if _, err := f.agent.Update(context.Background(), app.UpdateRequest{
		Actor:           f.agentActor(),
		IdempotencyKey:  "history-propose",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		TopicKey:        ptrString("base/motor"),
	}); err != nil {
		t.Fatalf("agent Update(topic_key) = %v", err)
	}
	// History fails for the confirmed memory while Get succeeds.
	store := &failingVersionsStore{Store: f.store, failID: saved.MemoryID}
	inspector, err := gitadapter.NewInspector(10 * time.Second)
	if err != nil {
		t.Fatalf("NewInspector: %v", err)
	}
	clock := system.NewClock()
	ids := system.NewIDGenerator()
	client := app.NewTrustedClientEntry(app.Dependencies{
		Store: store, Inspector: inspector, Clock: clock, IDs: ids,
		Detector: secretdetect.New(), SchemaVersion: sqlite.SchemaVersion,
	})
	u := &ui{lang: terminal.Spanish, in: bufio.NewReader(strings.NewReader("")), out: new(bytes.Buffer), err: new(bytes.Buffer)}
	code := u.runPending(context.Background(), client, options{person: "person-1", device: "device-1"})
	out := u.out.(*bytes.Buffer).String()
	errOut := u.err.(*bytes.Buffer).String()
	if code == 0 {
		t.Fatalf("pending with unreadable history exit = 0; stdout %q stderr %q", out, errOut)
	}
	if !strings.Contains(errOut, terminal.ErrorText(terminal.Spanish, string(domain.CodeNotFound))) {
		t.Errorf("stderr %q does not report the history read error", errOut)
	}
	if strings.Contains(out, terminal.CommandText(terminal.Spanish, "label_current_value")) {
		t.Errorf("stdout shows a current value computed without history:\n%s", out)
	}
}

// failingVersionsStore makes Versions fail for one memory id while CurrentMemory
// succeeds, so a test reproduces an unreadable history over a readable memory.
type failingVersionsStore struct {
	*sqlite.Store
	failID domain.ID
}

func (s *failingVersionsStore) WithinReadTx(ctx context.Context, fn func(context.Context, port.MemoryTx) error) error {
	return s.Store.WithinReadTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		return fn(ctx, &failingVersionsTx{MemoryTx: tx, failID: s.failID})
	})
}

type failingVersionsTx struct {
	port.MemoryTx
	failID domain.ID
}

func (t *failingVersionsTx) Versions(ctx context.Context, id domain.ID) ([]domain.MemoryVersion, error) {
	if id == t.failID {
		return nil, domain.NewError(domain.CodeNotFound, "memory_id", nil)
	}
	return t.MemoryTx.Versions(ctx, id)
}

// E4T5 review notice: the replacement view shows the proposed version from
// the case, and when the candidate's current version differs it says clearly
// that the proposal changed and cannot be approved, before the core refuses it.
func TestE4ReplacementViewReportsChangedProposalVersion(t *testing.T) {
	f := newFixture(t)
	folder := f.folder("notes")
	confirmed := f.saveDecision("Decidimos usar SQLite como motor.", folder)
	f.confirmDecision(confirmed.MemoryID, confirmed.PendingCaseID)
	replacement := f.saveAgent(app.SaveRequest{
		IdempotencyKey:  "changed-proposal-replacement",
		Content:         "Decidimos usar PostgreSQL como motor.",
		Source:          "agent",
		Scope:           domain.ScopeProject,
		Path:            folder,
		MemoryType:      domain.MemoryTypeDecision,
		RetrievalCue:    "cue",
		Relevance:       "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})
	res, err := f.agent.Supersede(context.Background(), app.SupersedeRequest{
		Actor:           f.agentActor(),
		IdempotencyKey:  "changed-proposal-propose",
		MemoryID:        confirmed.MemoryID,
		ExpectedVersion: 1,
		ReplacementID:   replacement.MemoryID,
	})
	if err != nil {
		t.Fatalf("agent Supersede = %v", err)
	}
	// The replacement changes version after the proposal.
	if _, err := f.agent.Update(context.Background(), app.UpdateRequest{
		Actor:           f.agentActor(),
		IdempotencyKey:  "changed-proposal-move",
		MemoryID:        replacement.MemoryID,
		ExpectedVersion: 1,
		Content:         ptrString("Decidimos usar PostgreSQL 16 como motor."),
	}); err != nil {
		t.Fatalf("agent Update(replacement) = %v", err)
	}
	code, out, errOut := f.runCommand("", "--lang", "es", "resolve", "--case", string(res.PendingCaseID),
		"--resolution", "approved", "--reason", "la persona aprueba", "--expected-version", "1")
	if code == 0 {
		t.Fatalf("approve with changed candidate exit = 0; stdout %q stderr %q", out, errOut)
	}
	if !strings.Contains(out, terminal.CommandText(terminal.Spanish, "conflict_candidate_changed")) {
		t.Errorf("stdout %q does not say the proposal changed and cannot be approved", out)
	}
	if !strings.Contains(out, terminal.CommandText(terminal.Spanish, "label_replacement_version")) {
		t.Errorf("stdout %q does not show the proposed version", out)
	}
	wantVersion := terminal.CommandText(terminal.Spanish, "label_replacement_version") + ": 1"
	if !strings.Contains(out, wantVersion) {
		t.Errorf("stdout %q does not show the exact line %q", out, wantVersion)
	}
	if status, _ := caseStatus(t, f.dbPath, res.PendingCaseID); status != "open" {
		t.Errorf("case status = %q, want open", status)
	}
}

// E4T5 review notice: a new-content candidate without an explicit future start
// shows that its validity starts on approval; an existing memory shows its own
// start. Spanish and English texts have parity.
func TestE4ReplacementViewStartDateOnApproval(t *testing.T) {
	for _, lang := range []string{"es", "en"} {
		t.Run(lang, func(t *testing.T) {
			f := newFixture(t)
			folder := f.folder("notes-" + lang)
			confirmed := f.saveDecision("Decidimos usar SQLite como motor.", folder)
			f.confirmDecision(confirmed.MemoryID, confirmed.PendingCaseID)
			req := app.SupersedeRequest{
				Actor:           f.agentActor(),
				IdempotencyKey:  "start-" + lang,
				MemoryID:        confirmed.MemoryID,
				ExpectedVersion: 1,
				Content:         "Decidimos usar PostgreSQL como motor.",
				Source:          "agent",
				MemoryType:      domain.MemoryTypeDecision,
				RetrievalCue:    "cue",
				Relevance:       "rel",
				EpistemicStatus: domain.EpistemicObservation,
			}
			if _, err := f.agent.Supersede(context.Background(), req); err != nil {
				t.Fatalf("agent Supersede = %v", err)
			}
			code, out, errOut := f.runCommand("", "--lang", lang, "pending", "--kind", "approval")
			if code != 0 {
				t.Fatalf("pending exit = %d, stderr %q, stdout %q", code, errOut, out)
			}
			l := terminal.Language(lang)
			if !strings.Contains(out, terminal.CommandText(l, "label_proposed_start")) {
				t.Errorf("pending (%s) output does not show the start label:\n%s", lang, out)
			}
			if !strings.Contains(out, terminal.CommandText(l, "label_proposed_start_on_approval")) {
				t.Errorf("pending (%s) output does not say the start is on approval:\n%s", lang, out)
			}
			if !strings.Contains(out, terminal.CommandText(l, "replacement_kind_new")) {
				t.Errorf("pending (%s) output does not name the new-content candidate:\n%s", lang, out)
			}
		})
	}
}

// R1-001: resolving a contradiction prints the case closure and nothing of the
// memories (no content, provenance or evidence), matching the baseline shape.
func TestR1001ResolveContradictionKeepsBaselineOutput(t *testing.T) {
	f := newFixture(t)
	folder := f.folder("notes")
	save := func(key, content string) app.SaveResult {
		return f.saveAgent(app.SaveRequest{
			IdempotencyKey: key, Content: content, Source: "agent",
			Scope: domain.ScopeProject, Path: folder, MemoryType: domain.MemoryTypeSemantic,
			RetrievalCue: "cue", Relevance: "rel", EpistemicStatus: domain.EpistemicObservation,
		})
	}
	first := save("r1001-a", "El motor es SQLite.")
	second := save("r1001-b", "El motor no es SQLite.")
	link, err := f.agent.Link(context.Background(), app.LinkRequest{
		Actor: f.agentActor(), IdempotencyKey: "r1001-link",
		FromMemoryID: first.MemoryID, ToMemoryID: second.MemoryID,
		RelationType: domain.RelationTypeContradicts, Reason: "se contradicen",
	})
	if err != nil {
		t.Fatalf("agent Link = %v", err)
	}
	code, out, errOut := f.runCommand("", "--lang", "es", "resolve", "--case", string(link.CaseID),
		"--resolution", "dissolved", "--reason", "contextos distintos")
	if code != 0 {
		t.Fatalf("resolve contradiction exit = %d, stderr %q, stdout %q", code, errOut, out)
	}
	want := []string{
		"Caso cerrado: Disuelto (dissolved)",
		"case_id: " + string(link.CaseID),
		"Motivo de la resolución: contextos distintos",
		"memory_id: " + string(first.MemoryID),
	}
	if got := strings.Split(strings.TrimSuffix(out, "\n"), "\n"); !slices.Equal(got, want) {
		t.Errorf("contradiction output lines = %q, want %q", got, want)
	}
}

// R3-resolve-prefetch: rejecting an approval case with an unreadable primary
// memory prints the notice and continues; approving still fails closed.
func TestR3RejectUnreadablePrimaryMemoryContinues(t *testing.T) {
	f := newFixture(t)
	saved := f.saveDecision("Decidimos usar SQLite como motor.", f.folder("notes"))
	f.confirmDecision(saved.MemoryID, saved.PendingCaseID)
	newContent := "Decidimos usar PostgreSQL como motor."
	if _, err := f.agent.Update(context.Background(), app.UpdateRequest{
		Actor: f.agentActor(), IdempotencyKey: "r3-primary-propose",
		MemoryID: saved.MemoryID, ExpectedVersion: 1, Content: &newContent,
	}); err != nil {
		t.Fatalf("agent Update = %v", err)
	}
	caseID := f.pendingCases(saved.ProjectID)[0].CaseID
	if code, out, errOut := failingReadCommand(t, f, saved.MemoryID, "",
		"resolve", "--case", string(caseID), "--resolution", "approved",
		"--reason", "la persona aprueba", "--expected-version", "1"); code == 0 {
		t.Fatalf("approve with unreadable primary exit = 0; stdout %q stderr %q", out, errOut)
	}
	if status, _ := caseStatus(t, f.dbPath, caseID); status != "open" {
		t.Errorf("case status = %q, want open", status)
	}
	code, out, errOut := failingReadCommand(t, f, saved.MemoryID, "",
		"resolve", "--case", string(caseID), "--resolution", "rejected",
		"--reason", "la persona lo rechaza", "--expected-version", "1")
	if code != 0 {
		t.Fatalf("reject with unreadable primary exit = %d; stdout %q stderr %q", code, out, errOut)
	}
	if !strings.Contains(errOut, terminal.CommandText(terminal.Spanish, "notice_detail_unavailable")) {
		t.Errorf("stderr %q does not carry the notice", errOut)
	}
	if status, resolution := caseStatus(t, f.dbPath, caseID); status != "closed" || resolution != "rejected" {
		t.Errorf("case = %s/%s, want closed/rejected", status, resolution)
	}
}
