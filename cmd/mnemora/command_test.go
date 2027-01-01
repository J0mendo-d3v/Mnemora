package main

import (
	"bytes"
	"context"
	"database/sql"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"

	_ "modernc.org/sqlite"

	gitadapter "github.com/J0mendo-d3v/Mnemora/internal/adapter/git"
	"github.com/J0mendo-d3v/Mnemora/internal/adapter/secretdetect"
	"github.com/J0mendo-d3v/Mnemora/internal/adapter/sqlite"
	"github.com/J0mendo-d3v/Mnemora/internal/adapter/system"
	"github.com/J0mendo-d3v/Mnemora/internal/adapter/terminal"
	"github.com/J0mendo-d3v/Mnemora/internal/app"
	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// fixture holds a real SQLite database, the real Git inspector, the clock and
// ids, and the two entry points of the core used to seed state and to observe
// it. The command under test opens the same database file through --db.
type fixture struct {
	t       *testing.T
	dbPath  string
	base    string
	store   *sqlite.Store
	agent   *app.AgentEntry
	trusted *app.TrustedClientEntry
}

func newFixture(t *testing.T) *fixture {
	t.Helper()
	dir := t.TempDir()
	dbPath := filepath.Join(dir, "mnemora.db")
	store, err := sqlite.Open(context.Background(), dbPath, sqlite.Options{BusyTimeout: 5 * time.Second})
	if err != nil {
		t.Fatalf("sqlite.Open(%s): %v", dbPath, err)
	}
	t.Cleanup(func() { _ = store.Close() })
	inspector, err := gitadapter.NewInspector(10 * time.Second)
	if err != nil {
		t.Fatalf("NewInspector: %v", err)
	}
	deps := app.Dependencies{
		Store:         store,
		Inspector:     inspector,
		Clock:         system.NewClock(),
		IDs:           system.NewIDGenerator(),
		Detector:      secretdetect.New(),
		SchemaVersion: sqlite.SchemaVersion,
	}
	base := filepath.Join(dir, "work")
	if err := os.MkdirAll(base, 0o755); err != nil {
		t.Fatalf("mkdir %s: %v", base, err)
	}
	return &fixture{
		t:       t,
		dbPath:  dbPath,
		base:    base,
		store:   store,
		agent:   app.NewAgentEntry(deps),
		trusted: app.NewTrustedClientEntry(deps),
	}
}

func (f *fixture) folder(name string) string {
	f.t.Helper()
	dir := filepath.Join(f.base, name)
	if err := os.MkdirAll(dir, 0o755); err != nil {
		f.t.Fatalf("mkdir %s: %v", dir, err)
	}
	return dir
}

func (f *fixture) agentActor() domain.Actor {
	return domain.Actor{Kind: domain.ActorAgent, AgentID: "agent-1", DeviceID: "device-1"}
}

func (f *fixture) personActor() domain.Actor {
	return domain.Actor{Kind: domain.ActorPerson, PersonID: "person-1", DeviceID: "device-1"}
}

func (f *fixture) saveAgent(req app.SaveRequest) app.SaveResult {
	f.t.Helper()
	if req.Actor == (domain.Actor{}) {
		req.Actor = f.agentActor()
	}
	res, err := f.agent.Save(context.Background(), req)
	if err != nil {
		f.t.Fatalf("agent Save = %v", err)
	}
	return res
}

func (f *fixture) saveDecision(content, folder string) app.SaveResult {
	f.t.Helper()
	return f.saveAgent(app.SaveRequest{
		IdempotencyKey:  "seed-decision-" + content[:min(len(content), 8)],
		Content:         content,
		Source:          "agent",
		Scope:           domain.ScopeProject,
		Path:            folder,
		MemoryType:      domain.MemoryTypeDecision,
		RetrievalCue:    "cue",
		Relevance:       "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})
}

func (f *fixture) confirmDecision(memoryID domain.ID, caseID domain.ID) {
	f.t.Helper()
	_, err := f.trusted.Resolve(context.Background(), app.ResolveRequest{
		Actor:            f.personActor(),
		IdempotencyKey:   "seed-confirm-" + string(caseID),
		CaseID:           caseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "confirmada para la prueba",
		ExpectedVersion:  1,
	})
	if err != nil {
		f.t.Fatalf("trusted Resolve = %v", err)
	}
}

// runCommand drives the command the way a terminal would: arguments plus a
// scripted stdin, capturing stdout and stderr separately.
func (f *fixture) runCommand(stdin string, args ...string) (int, string, string) {
	f.t.Helper()
	full := append([]string{"--db", f.dbPath, "--person", "person-1", "--device", "device-1"}, args...)
	var out, errOut bytes.Buffer
	code := run(full, strings.NewReader(stdin), &out, &errOut)
	return code, out.String(), errOut.String()
}

func (f *fixture) pendingCases(projectID domain.ID) []app.PendingCase {
	f.t.Helper()
	res, err := f.trusted.Pending(context.Background(), app.PendingRequest{
		Actor: f.personActor(), ProjectID: projectID,
	})
	if err != nil {
		f.t.Fatalf("trusted Pending = %v", err)
	}
	return res.Cases
}

func (f *fixture) get(memoryID domain.ID) app.GetResult {
	f.t.Helper()
	res, err := f.trusted.Get(context.Background(), app.GetRequest{Actor: f.personActor(), MemoryID: memoryID})
	if err != nil {
		f.t.Fatalf("trusted Get(%q) = %v", memoryID, err)
	}
	return res
}

// assertSafeOutput requires that the command output carries no raw control or
// reordering rune: stored text was neutralised before any output (T81).
func assertSafeOutput(t *testing.T, label, out string) {
	t.Helper()
	for _, r := range out {
		if r == '\n' || r == '\t' {
			continue
		}
		if r < 0x20 || r == 0x7f || (r >= 0x80 && r <= 0x9f) {
			t.Fatalf("%s contains a raw control rune %U: %q", label, r, out)
		}
	}
}

func confirmationsOf(t *testing.T, dbPath string, memoryID domain.ID) []port.ConfirmationRecord {
	t.Helper()
	db, err := sql.Open("sqlite", "file:"+dbPath+"?mode=ro&_busy_timeout=5000")
	if err != nil {
		t.Fatalf("open raw %s: %v", dbPath, err)
	}
	defer db.Close()
	rows, err := db.Query(`SELECT action, person_id, device_id, memory_version
		FROM user_confirmations WHERE memory_id = ? ORDER BY rowid ASC`, string(memoryID))
	if err != nil {
		t.Fatalf("read confirmations: %v", err)
	}
	defer rows.Close()
	var out []port.ConfirmationRecord
	for rows.Next() {
		var action, person, device string
		var version int
		if err := rows.Scan(&action, &person, &device, &version); err != nil {
			t.Fatalf("scan confirmation: %v", err)
		}
		out = append(out, port.ConfirmationRecord{
			Action: port.ConfirmationAction(action), PersonID: domain.ID(person),
			DeviceID: domain.ID(device), MemoryVersion: version,
		})
	}
	return out
}

func caseStatus(t *testing.T, dbPath string, caseID domain.ID) (status, resolution string) {
	t.Helper()
	db, err := sql.Open("sqlite", "file:"+dbPath+"?mode=ro&_busy_timeout=5000")
	if err != nil {
		t.Fatalf("open raw %s: %v", dbPath, err)
	}
	defer db.Close()
	var res sql.NullString
	if err := db.QueryRow(`SELECT status, resolution FROM pending_cases WHERE id = ?`, string(caseID)).Scan(&status, &res); err != nil {
		t.Fatalf("read case %q: %v", caseID, err)
	}
	return status, res.String
}

// T71 (§16, S7): the terminal command lists the pending cases, shows before
// asking the proposed change next to the current content with its provenance
// and evidence, and the user's confirmation through TrustedClientEntry
// records person_id and device_id, resolves the case and applies the change.
func TestT71PendingListsShowsProposalAndUserConfirmsApplyingChange(t *testing.T) {
	f := newFixture(t)
	folder := f.folder("notes")
	saved := f.saveAgent(app.SaveRequest{
		IdempotencyKey:  "t71-seed",
		Content:         "El zafiro de base de datos usa SQLite.",
		Source:          "agent",
		Scope:           domain.ScopeProject,
		Path:            folder,
		MemoryType:      domain.MemoryTypeSemantic,
		RetrievalCue:    "cue",
		Relevance:       "rel",
		EpistemicStatus: domain.EpistemicObservation,
		Evidence: []app.EvidenceInput{
			{Kind: domain.EvidenceReport, Excerpt: "informe de prueba sobre el zafiro"},
		},
	})
	// An agent proposes moving the memory to global scope: the approval case
	// carries the proposed change, and approving applies it.
	if _, err := f.agent.Update(context.Background(), app.UpdateRequest{
		Actor:           f.agentActor(),
		IdempotencyKey:  "t71-propose",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Scope:           scopePtr(domain.ScopeGlobal),
	}); err != nil {
		t.Fatalf("agent Update(global) = %v", err)
	}
	open := f.pendingCases(saved.ProjectID)
	if len(open) != 1 || open[0].CauseCode != domain.CaseCauseGlobalScope {
		t.Fatalf("pending = %+v, want one global_scope case", open)
	}
	caseID := open[0].CaseID

	code, out, errOut := f.runCommand("s\n", "pending")
	if code != 0 {
		t.Fatalf("pending exit = %d, stderr %q, stdout %q", code, errOut, out)
	}
	// The list shows the case fields and, before asking, the proposal next to
	// the current content with its provenance and evidence.
	for _, want := range []string{
		string(caseID),
		"global_scope",
		string(saved.MemoryID),
		"scope=global",
		"El zafiro de base de datos usa SQLite.",
		terminal.ProvenanceText(terminal.Spanish, string(domain.ProvenanceDeclared)),
		"informe de prueba sobre el zafiro",
		terminal.CommandText(terminal.Spanish, "prompt_confirm"),
	} {
		if !strings.Contains(out, want) {
			t.Errorf("pending output does not contain %q:\n%s", want, out)
		}
	}
	if strings.Index(out, "scope=global") > strings.Index(out, terminal.CommandText(terminal.Spanish, "prompt_confirm")) {
		t.Errorf("the proposal was shown after the prompt:\n%s", out)
	}

	// The confirmation resolved the case and applied the change.
	status, resolution := caseStatus(t, f.dbPath, caseID)
	if status != "closed" || resolution != "approved" {
		t.Errorf("case = %s/%s, want closed/approved", status, resolution)
	}
	got := f.get(saved.MemoryID)
	if got.Scope != domain.ScopeGlobal {
		t.Errorf("memory scope = %q, want global (the approved change applied)", got.Scope)
	}
	rows := confirmationsOf(t, f.dbPath, saved.MemoryID)
	if len(rows) == 0 {
		t.Fatal("no user confirmation recorded")
	}
	last := rows[len(rows)-1]
	if last.PersonID != "person-1" || last.DeviceID != "device-1" {
		t.Errorf("confirmation = %+v, want person-1 and device-1", last)
	}
	assertSafeOutput(t, "stdout", out)
}

// T72 (§16, S7): the user rejects a case in the terminal command. The case is
// closed with resolution='rejected' and the confirmed memory stays intact.
func TestT72UserRejectsCaseInTerminalKeepsMemoryIntact(t *testing.T) {
	f := newFixture(t)
	folder := f.folder("notes")
	saved := f.saveDecision("Decidimos usar SQLite como motor.", folder)
	f.confirmDecision(saved.MemoryID, saved.PendingCaseID)
	before := f.get(saved.MemoryID)
	if before.DecisionConfirmation != domain.DecisionConfirmed {
		t.Fatalf("fixture confirmation = %q, want confirmed", before.DecisionConfirmation)
	}
	// An agent proposes a protected change: a confirmed_decision_change case.
	if _, err := f.agent.Update(context.Background(), app.UpdateRequest{
		Actor:           f.agentActor(),
		IdempotencyKey:  "t72-propose",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		MemoryType:      typePtr(domain.MemoryTypeSemantic),
	}); err != nil {
		t.Fatalf("agent Update = %v", err)
	}
	open := f.pendingCases(saved.ProjectID)
	if len(open) != 1 || open[0].CauseCode != domain.CaseCauseConfirmedDecisionChange {
		t.Fatalf("pending = %+v, want one confirmed_decision_change case", open)
	}
	caseID := open[0].CaseID

	code, out, errOut := f.runCommand("n\n", "pending")
	if code != 0 {
		t.Fatalf("pending exit = %d, stderr %q, stdout %q", code, errOut, out)
	}
	status, resolution := caseStatus(t, f.dbPath, caseID)
	if status != "closed" || resolution != "rejected" {
		t.Errorf("case = %s/%s, want closed/rejected", status, resolution)
	}
	after := f.get(saved.MemoryID)
	if after.Content != before.Content || after.Version != before.Version ||
		after.MemoryType != before.MemoryType ||
		after.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("the confirmed memory changed on rejection:\n before %+v\n after  %+v", before, after)
	}
}

// The command always sends expected_version when rejecting a case (rule from
// Log L6/L7), even when the caller did not pass --expected-version.
func TestRejectAlwaysSendsExpectedVersion(t *testing.T) {
	req := buildResolveRequest(
		domain.Actor{Kind: domain.ActorPerson, PersonID: "person-1", DeviceID: "device-1"},
		"key", "case-1", domain.CaseResolutionRejected, "no procede", 0,
		&app.PendingCase{CaseID: "case-1", ProposedForVersion: 3}, 0,
	)
	if req.ExpectedVersion != 3 {
		t.Errorf("reject request ExpectedVersion = %d, want the case version 3", req.ExpectedVersion)
	}
	// Without a case version the current memory version is sent.
	req = buildResolveRequest(
		domain.Actor{Kind: domain.ActorPerson, PersonID: "person-1", DeviceID: "device-1"},
		"key", "case-1", domain.CaseResolutionRejected, "no procede", 0,
		nil, 4,
	)
	if req.ExpectedVersion != 4 {
		t.Errorf("reject request ExpectedVersion = %d, want the memory version 4", req.ExpectedVersion)
	}
	// An explicit version always wins.
	req = buildResolveRequest(
		domain.Actor{Kind: domain.ActorPerson, PersonID: "person-1", DeviceID: "device-1"},
		"key", "case-1", domain.CaseResolutionRejected, "no procede", 2,
		&app.PendingCase{CaseID: "case-1", ProposedForVersion: 3}, 3,
	)
	if req.ExpectedVersion != 2 {
		t.Errorf("reject request ExpectedVersion = %d, want the explicit 2", req.ExpectedVersion)
	}
}

// T73 (§16, S7): the terminal command attempts to confirm as an agent. It is
// refused with forbidden and the case stays open.
func TestT73TerminalCommandCannotConfirmAsAgent(t *testing.T) {
	f := newFixture(t)
	saved := f.saveDecision("Decidimos usar SQLite como motor.", f.folder("notes"))
	caseID := saved.PendingCaseID

	code, out, errOut := f.runCommand("s\n",
		"--actor-kind", "agent",
		"resolve", "--case", string(caseID),
		"--resolution", "approved", "--reason", "el agente lo aprueba",
		"--expected-version", "1",
	)
	if code == 0 {
		t.Fatalf("resolve as agent exit = 0, want failure; stdout %q stderr %q", out, errOut)
	}
	combined := out + errOut
	if !strings.Contains(combined, terminal.ErrorText(terminal.Spanish, "forbidden")) {
		t.Errorf("output %q does not carry the translated forbidden text", combined)
	}
	status, _ := caseStatus(t, f.dbPath, caseID)
	if status != "open" {
		t.Errorf("case status = %q, want open", status)
	}
	got := f.get(saved.MemoryID)
	if got.DecisionConfirmation != domain.DecisionPending {
		t.Errorf("decision confirmation = %q, want pending: the case is still open", got.DecisionConfirmation)
	}
}

// T73b (§16, C13, S7): the terminal command attempts to close a mechanical
// case. It is refused with forbidden and the case stays open. The mechanical
// case is seeded through the store (D-E3-7).
func TestT73bTerminalCommandCannotCloseMechanicalCase(t *testing.T) {
	f := newFixture(t)
	saved := f.saveDecision("Decidimos usar SQLite como motor.", f.folder("notes"))
	f.confirmDecision(saved.MemoryID, saved.PendingCaseID)
	other := f.saveAgent(app.SaveRequest{
		IdempotencyKey:  "t73b-other",
		Content:         "El motor de base de datos usa SQLite.",
		Source:          "agent",
		Scope:           domain.ScopeProject,
		Path:            f.folder("notes"),
		MemoryType:      domain.MemoryTypeSemantic,
		RetrievalCue:    "cue",
		Relevance:       "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})
	mechanicalID := domain.ID("mechanical-case")
	if err := f.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertCase(ctx, port.CaseRecord{
			ID: mechanicalID, Version: 1,
			Actor:     domain.Actor{Kind: domain.ActorMnemora, DeviceID: "mnemora"},
			CreatedAt: time.Now().UTC(),
			Kind:      domain.CaseKindMechanical, CauseCode: domain.CaseCauseIncompleteMemory,
			ProjectID: saved.ProjectID, MemoryID: other.MemoryID,
			MissingFields: []string{"retrieval_cue"},
			Status:        domain.CaseStatusOpen,
		})
	}); err != nil {
		t.Fatalf("seed mechanical case: %v", err)
	}

	code, out, errOut := f.runCommand("",
		"resolve", "--case", string(mechanicalID),
		"--resolution", "cause_gone", "--reason", "ya no aplica",
	)
	if code == 0 {
		t.Fatalf("resolve mechanical exit = 0, want failure; stdout %q stderr %q", out, errOut)
	}
	combined := out + errOut
	if !strings.Contains(combined, terminal.ErrorText(terminal.Spanish, "forbidden")) {
		t.Errorf("output %q does not carry the translated forbidden text", combined)
	}
	status, _ := caseStatus(t, f.dbPath, mechanicalID)
	if status != "open" {
		t.Errorf("mechanical case status = %q, want open", status)
	}
}

// T81 (§16, S7): a pending case whose proposed content carries control
// characters and terminal escape sequences. The command neutralises them
// before showing, no sequence is executed, and it shows proposal, current
// content, provenance and evidence.
func TestT81PendingNeutralizesControlCharactersBeforeOutput(t *testing.T) {
	f := newFixture(t)
	folder := f.folder("notes")
	hostile := "Decidimos \x1b[31mrojo\x1b[0m y \x1b]0;titulo\x07 con\nsalto\rretorno"
	saved := f.saveDecision(hostile, folder)
	// Evidence with hostile text as well.
	if _, err := f.agent.Update(context.Background(), app.UpdateRequest{
		Actor:           f.agentActor(),
		IdempotencyKey:  "t81-evidence",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Evidence:        []app.EvidenceInput{{Kind: domain.EvidenceReport, Excerpt: "extracto \x1b[2J malicioso"}},
	}); err != nil {
		t.Fatalf("agent Update(evidence) = %v", err)
	}
	open := f.pendingCases(saved.ProjectID)
	if len(open) != 1 || open[0].CauseCode != domain.CaseCauseUnconfirmedDecision {
		t.Fatalf("pending = %+v, want one unconfirmed_decision case", open)
	}

	code, out, errOut := f.runCommand("", "pending")
	if code != 0 {
		t.Fatalf("pending exit = %d, stderr %q, stdout %q", code, errOut, out)
	}
	assertSafeOutput(t, "stdout", out)
	for _, want := range []string{
		`\x1b[31mrojo\x1b[0m`,
		`\x1b]0;titulo\x07`,
		`\n`,
		`extracto \x1b[2J malicioso`,
		terminal.CommandText(terminal.Spanish, "label_proposed_content"),
		terminal.CommandText(terminal.Spanish, "label_current_content"),
		terminal.ProvenanceText(terminal.Spanish, string(domain.ProvenanceDeclared)),
		terminal.CommandText(terminal.Spanish, "label_evidence"),
	} {
		if !strings.Contains(out, want) {
			t.Errorf("pending output does not contain %q:\n%s", want, out)
		}
	}
	if strings.ContainsRune(out, '\x1b') {
		t.Errorf("pending output carries a raw ESC:\n%q", out)
	}
}

// T142 (§15, S7): the core returns a stable code with data and no interface
// phrase; the terminal command translates the code into Spanish or English.
func TestT142CommandTranslatesCoreErrorCodeToSpanishAndEnglish(t *testing.T) {
	f := newFixture(t)
	saved := f.saveDecision("Decidimos usar SQLite como motor.", f.folder("notes"))
	caseID := saved.PendingCaseID

	// The core error carries the stable code and data, no interface phrase.
	_, coreErr := f.trusted.Resolve(context.Background(), app.ResolveRequest{
		Actor:            f.personActor(),
		IdempotencyKey:   "t142-stale",
		CaseID:           caseID,
		Resolution:       domain.CaseResolutionApproved,
		ResolutionReason: "aprueba",
		ExpectedVersion:  9,
	})
	var typed *domain.Error
	if !errors.As(coreErr, &typed) || typed.Code != domain.CodeVersionConflict {
		t.Fatalf("core error = %v, want a typed version_conflict", coreErr)
	}
	if strings.Contains(strings.ToLower(coreErr.Error()), "versión") {
		t.Errorf("core error %q carries interface prose", coreErr.Error())
	}

	// Spanish output by default.
	code, out, errOut := f.runCommand("",
		"resolve", "--case", string(caseID),
		"--resolution", "approved", "--reason", "aprueba",
		"--expected-version", "9",
	)
	if code == 0 {
		t.Fatalf("stale resolve exit = 0, want failure; stdout %q stderr %q", out, errOut)
	}
	combined := out + errOut
	spanish := terminal.ErrorText(terminal.Spanish, "version_conflict")
	if !strings.Contains(combined, spanish) {
		t.Errorf("spanish output %q does not contain %q", combined, spanish)
	}
	if strings.Contains(combined, terminal.ErrorText(terminal.English, "version_conflict")) {
		t.Errorf("spanish output %q contains the English text too", combined)
	}

	// English with --lang en.
	code, out, errOut = f.runCommand("", "--lang", "en",
		"resolve", "--case", string(caseID),
		"--resolution", "approved", "--reason", "aprueba",
		"--expected-version", "9",
	)
	if code == 0 {
		t.Fatalf("stale resolve (en) exit = 0, want failure; stdout %q stderr %q", out, errOut)
	}
	combined = out + errOut
	english := terminal.ErrorText(terminal.English, "version_conflict")
	if !strings.Contains(combined, english) {
		t.Errorf("english output %q does not contain %q", combined, english)
	}
	if strings.Contains(combined, spanish) {
		t.Errorf("english output %q contains the Spanish text too", combined)
	}
	// The case stays open after the refused resolves.
	if status, _ := caseStatus(t, f.dbPath, caseID); status != "open" {
		t.Errorf("case status = %q, want open", status)
	}
}

// A project link confirmation goes through status with path and its
// confirmation, always by the trusted client entry, after asking the user.
func TestStatusConfirmsProjectLinkAfterInteractiveConfirmation(t *testing.T) {
	f := newFixture(t)
	originURL := "https://github.com/org/shared.git"
	repo := f.repo("repo", originURL)
	res := f.saveAgent(app.SaveRequest{
		IdempotencyKey:  "link-seed",
		Content:         "El motor es SQLite.",
		Source:          "agent",
		Scope:           domain.ScopeProject,
		Path:            repo,
		MemoryType:      domain.MemoryTypeSemantic,
		RetrievalCue:    "cue",
		Relevance:       "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})
	clone := filepath.Join(f.base, "clone")
	runGit(t, f.base, "clone", "-q", repo, clone)
	runGit(t, clone, "remote", "set-url", "origin", originURL)

	code, out, errOut := f.runCommand("s\n", "status", "--path", clone, "--confirm")
	if code != 0 {
		t.Fatalf("status --confirm exit = %d, stderr %q, stdout %q", code, errOut, out)
	}
	if !strings.Contains(out, terminal.CommandText(terminal.Spanish, "link_confirmed")) {
		t.Errorf("output %q does not confirm the link", out)
	}
	if !strings.Contains(out, terminal.CommandText(terminal.Spanish, "prompt_confirm_link")) {
		t.Errorf("output %q did not ask for confirmation", out)
	}
	// The clone now resolves to the same project.
	seen, err := f.trusted.Status(context.Background(), app.StatusRequest{
		Actor: f.personActor(), Path: clone,
	})
	if err != nil {
		t.Fatalf("trusted Status(clone) = %v", err)
	}
	if seen.Project == nil || seen.Project.State != app.ProjectStateLinked || seen.Project.ProjectID != res.ProjectID {
		t.Errorf("clone status = %+v, want linked to %q", seen.Project, res.ProjectID)
	}
}

// Declining the project link confirmation writes nothing.
func TestStatusDecliningProjectLinkWritesNothing(t *testing.T) {
	f := newFixture(t)
	originURL := "https://github.com/org/shared.git"
	repo := f.repo("repo", originURL)
	f.saveAgent(app.SaveRequest{
		IdempotencyKey:  "link-seed-decline",
		Content:         "El motor es SQLite.",
		Source:          "agent",
		Scope:           domain.ScopeProject,
		Path:            repo,
		MemoryType:      domain.MemoryTypeSemantic,
		RetrievalCue:    "cue",
		Relevance:       "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})
	clone := filepath.Join(f.base, "clone")
	runGit(t, f.base, "clone", "-q", repo, clone)
	runGit(t, clone, "remote", "set-url", "origin", originURL)

	code, out, errOut := f.runCommand("n\n", "status", "--path", clone, "--confirm")
	if code != 0 {
		t.Fatalf("status --confirm exit = %d, stderr %q, stdout %q", code, errOut, out)
	}
	if !strings.Contains(out, terminal.CommandText(terminal.Spanish, "link_not_confirmed")) {
		t.Errorf("output %q does not report the declined link", out)
	}
	seen, err := f.trusted.Status(context.Background(), app.StatusRequest{
		Actor: f.personActor(), Path: clone,
	})
	if err != nil {
		t.Fatalf("trusted Status(clone) = %v", err)
	}
	if seen.Project == nil || seen.Project.State != app.ProjectStatePossibleMatch {
		t.Errorf("clone status = %+v, want possible_match after declining", seen.Project)
	}
}

func TestHelpDescribesCommandsInBothLanguages(t *testing.T) {
	for _, lang := range []string{"es", "en"} {
		var out, errOut bytes.Buffer
		code := run([]string{"--lang", lang, "help"}, strings.NewReader(""), &out, &errOut)
		if code != 0 {
			t.Fatalf("help (%s) exit = %d, stderr %q", lang, code, errOut.String())
		}
		text := out.String()
		for _, want := range []string{"pending", "resolve", "status"} {
			if !strings.Contains(text, want) {
				t.Errorf("help (%s) does not mention %q:\n%s", lang, want, text)
			}
		}
	}
}

func (f *fixture) repo(name, origin string) string {
	f.t.Helper()
	dir := filepath.Join(f.base, name)
	if err := os.MkdirAll(dir, 0o755); err != nil {
		f.t.Fatalf("mkdir %s: %v", dir, err)
	}
	runGit(f.t, dir, "init", "-q", "-b", "main")
	runGit(f.t, dir, "config", "--local", "user.name", "Test")
	runGit(f.t, dir, "config", "--local", "user.email", "test@example.com")
	if err := os.WriteFile(filepath.Join(dir, "file.txt"), []byte("content\n"), 0o600); err != nil {
		f.t.Fatalf("write file: %v", err)
	}
	runGit(f.t, dir, "add", "file.txt")
	runGit(f.t, dir, "commit", "-q", "-m", "initial")
	if origin != "" {
		runGit(f.t, dir, "remote", "add", "origin", origin)
	}
	return dir
}

func runGit(t *testing.T, dir string, args ...string) string {
	t.Helper()
	cmd := exec.Command("git", args...)
	cmd.Dir = dir
	cmd.Env = append(os.Environ(),
		"GIT_CONFIG_NOSYSTEM=1", "GIT_CONFIG_GLOBAL=/dev/null",
		"HOME="+t.TempDir(),
	)
	out, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("git %v in %s: %v\n%s", args, dir, err, out)
	}
	return strings.TrimSpace(string(out))
}

func scopePtr(v domain.Scope) *domain.Scope          { return &v }
func typePtr(v domain.MemoryType) *domain.MemoryType { return &v }

// A rejection always carries expected_version, so a case whose memory moved to
// another version is refused with version_conflict and stays open instead of
// closing on a version the user did not see (rule from Log L6/L7). The core
// accepts an absent expected_version on rejection; the command never omits it.
func TestRejectSendsExpectedVersionSoStaleCaseIsRefused(t *testing.T) {
	f := newFixture(t)
	folder := f.folder("notes")
	saved := f.saveAgent(app.SaveRequest{
		IdempotencyKey:  "stale-reject-seed",
		Content:         "El zafiro de base de datos usa SQLite.",
		Source:          "agent",
		Scope:           domain.ScopeProject,
		Path:            folder,
		MemoryType:      domain.MemoryTypeSemantic,
		RetrievalCue:    "cue",
		Relevance:       "rel",
		EpistemicStatus: domain.EpistemicObservation,
	})
	if _, err := f.agent.Update(context.Background(), app.UpdateRequest{
		Actor: f.agentActor(), IdempotencyKey: "stale-reject-propose",
		MemoryID: saved.MemoryID, ExpectedVersion: 1, Scope: scopePtr(domain.ScopeGlobal),
	}); err != nil {
		t.Fatalf("agent Update(global) = %v", err)
	}
	open := f.pendingCases(saved.ProjectID)
	if len(open) != 1 || open[0].ProposedForVersion != 1 {
		t.Fatalf("pending = %+v, want one global_scope case proposed for version 1", open)
	}
	caseID := open[0].CaseID
	// The memory moves to version 2 while the proposal keeps naming version 1.
	if _, err := f.agent.Update(context.Background(), app.UpdateRequest{
		Actor: f.agentActor(), IdempotencyKey: "stale-reject-move",
		MemoryID: saved.MemoryID, ExpectedVersion: 1,
		Content: ptrString("El zafiro de base de datos usa SQLite en WAL."),
	}); err != nil {
		t.Fatalf("agent Update(content) = %v", err)
	}

	code, out, errOut := f.runCommand("",
		"resolve", "--case", string(caseID),
		"--resolution", "rejected", "--reason", "no procede",
	)
	if code == 0 {
		t.Fatalf("reject stale case exit = 0, want failure; stdout %q stderr %q", out, errOut)
	}
	combined := out + errOut
	if !strings.Contains(combined, terminal.ErrorText(terminal.Spanish, "version_conflict")) {
		t.Errorf("output %q does not report version_conflict", combined)
	}
	if status, _ := caseStatus(t, f.dbPath, caseID); status != "open" {
		t.Errorf("case status = %q, want open after the refused rejection", status)
	}
}

func ptrString(v string) *string { return &v }
