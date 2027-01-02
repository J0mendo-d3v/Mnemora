package main

import (
	"bufio"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"strconv"
	"strings"
	"time"

	gitadapter "github.com/J0mendo-d3v/Mnemora/internal/adapter/git"
	"github.com/J0mendo-d3v/Mnemora/internal/adapter/secretdetect"
	"github.com/J0mendo-d3v/Mnemora/internal/adapter/sqlite"
	"github.com/J0mendo-d3v/Mnemora/internal/adapter/system"
	"github.com/J0mendo-d3v/Mnemora/internal/adapter/terminal"
	"github.com/J0mendo-d3v/Mnemora/internal/app"
	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// options holds the parsed command line of one invocation. Every flag may
// appear before or after the command name.
type options struct {
	help           bool
	db             string
	lang           string
	person         string
	device         string
	actorKind      string
	idempotencyKey string
	project        string
	kind           string
	reason         string
	caseID         string
	resolution     string
	expected       int
	path           string
	given          map[string]bool
	confirm        bool
	projectID      string
	matchToken     string
	memoryID       string
	mark           string
	also           []string
	cleanup        bool
}

// run executes the command with the given arguments and streams. It returns
// the process exit code: 0 on success, 1 on a refusal or usage error.
func run(args []string, stdin io.Reader, stdout, stderr io.Writer) int {
	opts, positional, err := parseArgs(args)
	ui := &ui{
		lang: terminal.Spanish,
		in:   bufio.NewReader(stdin),
		out:  stdout,
		err:  stderr,
	}
	if err != nil {
		return ui.fail(err)
	}
	if opts.lang != "" {
		switch terminal.Language(opts.lang) {
		case terminal.Spanish:
			ui.lang = terminal.Spanish
		case terminal.English:
			ui.lang = terminal.English
		default:
			return ui.fail(domain.NewError(domain.CodeInvalidInput, "lang", nil))
		}
	}
	if opts.actorKind != "" && opts.actorKind != "person" && opts.actorKind != "agent" {
		return ui.fail(domain.NewError(domain.CodeInvalidInput, "actor_kind", nil))
	}
	if opts.help || len(positional) == 0 {
		ui.help()
		return 0
	}
	if len(positional) > 1 {
		return ui.fail(domain.NewError(domain.CodeInvalidInput, "command", nil))
	}
	command := positional[0]
	if command == "help" {
		ui.help()
		return 0
	}

	ctx := context.Background()
	client, closeStore, err := openCore(opts)
	if err != nil {
		return ui.fail(err)
	}
	defer func() { _ = closeStore() }()

	switch command {
	case "pending":
		return ui.runPending(ctx, client, opts)
	case "resolve":
		return ui.runResolve(ctx, client, opts)
	case "status":
		return ui.runStatus(ctx, client, opts)
	case "delete":
		return ui.runDelete(ctx, client, opts)
	default:
		return ui.fail(domain.NewError(domain.CodeInvalidInput, "command", nil))
	}
}

// boolFlag reads a boolean flag: bare --flag means true, and an attached
// --flag=value is parsed rather than ignored, so --confirm=false disables the
// confirmation and --help=false does not print the help. Any other attached
// value is invalid_input naming the flag.
func boolFlag(name, value string, hasValue bool) (bool, error) {
	if !hasValue {
		return true, nil
	}
	parsed, err := strconv.ParseBool(value)
	if err != nil {
		return false, domain.NewError(domain.CodeInvalidInput, name, nil)
	}
	return parsed, nil
}

// parseArgs reads flags and positional words from args. A flag that is not a
// known boolean flag must be followed by a value; --flag=value is accepted too.
func parseArgs(args []string) (options, []string, error) {
	var opts options
	var positional []string
	for i := 0; i < len(args); i++ {
		arg := args[i]
		if !strings.HasPrefix(arg, "-") || arg == "-" {
			positional = append(positional, arg)
			continue
		}
		name := strings.TrimLeft(arg, "-")
		value := ""
		hasValue := false
		if idx := strings.Index(name, "="); idx >= 0 {
			value = name[idx+1:]
			name = name[:idx]
			hasValue = true
		}
		if opts.given == nil {
			opts.given = make(map[string]bool)
		}
		opts.given[name] = true
		switch name {
		case "help", "h":
			flag, err := boolFlag(name, value, hasValue)
			if err != nil {
				return opts, nil, err
			}
			opts.help = flag
			continue
		case "confirm":
			flag, err := boolFlag(name, value, hasValue)
			if err != nil {
				return opts, nil, err
			}
			opts.confirm = flag
			continue
		case "cleanup":
			flag, err := boolFlag(name, value, hasValue)
			if err != nil {
				return opts, nil, err
			}
			opts.cleanup = flag
			continue
		}
		if !hasValue {
			if i+1 >= len(args) {
				return opts, nil, domain.NewError(domain.CodeInvalidInput, name, nil)
			}
			i++
			value = args[i]
		}
		switch name {
		case "db":
			opts.db = value
		case "lang":
			opts.lang = value
		case "person":
			opts.person = value
		case "device":
			opts.device = value
		case "actor-kind":
			opts.actorKind = value
		case "idempotency-key":
			opts.idempotencyKey = value
		case "project":
			opts.project = value
		case "kind":
			opts.kind = value
		case "reason":
			opts.reason = value
		case "case":
			opts.caseID = value
		case "resolution":
			opts.resolution = value
		case "expected-version":
			// An explicitly given expected_version must name a version: 0 is
			// rejected instead of being replaced by an inferred version.
			n, err := strconv.Atoi(value)
			if err != nil || n < 1 {
				return opts, nil, domain.NewError(domain.CodeInvalidInput, "expected_version", nil)
			}
			opts.expected = n
		case "path":
			opts.path = value
		case "project-id":
			opts.projectID = value
		case "match-token":
			opts.matchToken = value
		case "memory":
			opts.memoryID = value
		case "mark":
			opts.mark = value
		case "also":
			opts.also = append(opts.also, value)
		default:
			return opts, nil, domain.NewError(domain.CodeInvalidInput, name, nil)
		}
	}
	return opts, positional, nil
}

// openCore opens the store and builds the trusted client entry point. The
// terminal command is the person's confirmation path (§16): it only ever uses
// TrustedClientEntry, never the agent entry point.
func openCore(opts options) (*app.TrustedClientEntry, func() error, error) {
	if strings.TrimSpace(opts.db) == "" {
		return nil, nil, domain.NewError(domain.CodeInvalidInput, "db", nil)
	}
	clock := system.NewClock()
	ids := system.NewIDGenerator()
	store, err := sqlite.Open(context.Background(), opts.db, sqlite.Options{
		BusyTimeout: 5 * time.Second,
		Clock:       clock,
		IDs:         ids,
	})
	if err != nil {
		return nil, nil, err
	}
	inspector, err := gitadapter.NewInspector(10 * time.Second)
	if err != nil {
		_ = store.Close()
		return nil, nil, err
	}
	client := app.NewTrustedClientEntry(app.Dependencies{
		Store:         store,
		Inspector:     inspector,
		Clock:         clock,
		IDs:           ids,
		Detector:      secretdetect.New(),
		SchemaVersion: sqlite.SchemaVersion,
	})
	return client, store.Close, nil
}

// ui carries the language, the streams and the input reader of one run. Every
// value of the core is shown as data: it is neutralized before it reaches the
// terminal, and only the command's own layout is written raw (§16, T81).
type ui struct {
	lang terminal.Language
	in   *bufio.Reader
	out  io.Writer
	err  io.Writer
}

func (u *ui) text(key string) string {
	return terminal.CommandText(u.lang, key)
}

// raw writes one line that is entirely composed by the command from its own
// catalogue texts (never stored data).
func (u *ui) raw(line string) {
	fmt.Fprintln(u.out, line)
}

// kv writes a labelled value of the core as data: the value is neutralized
// before any output (T81). Empty values are omitted so a listing only shows
// what the case carries.
func (u *ui) kv(label, value string) {
	if value == "" {
		return
	}
	fmt.Fprintf(u.out, "%s: %s\n", terminal.Neutralize(label), terminal.Neutralize(value))
}

func (u *ui) kvAlways(label, value string) {
	fmt.Fprintf(u.out, "%s: %s\n", terminal.Neutralize(label), terminal.Neutralize(value))
}

// question writes a prompt without a trailing newline and reads one line.
func (u *ui) question(prompt string) string {
	fmt.Fprint(u.out, prompt)
	line, _ := u.in.ReadString('\n')
	return strings.TrimSpace(line)
}

// fail renders a core error: the stable code identifies it and the catalogue
// supplies the Spanish or English text (§15, T142).
func (u *ui) fail(err error) int {
	var typed *domain.Error
	if errors.As(err, &typed) {
		code := string(typed.Code)
		fmt.Fprintf(u.err, "%s [%s]: %s\n", u.text("error_prefix"), code, terminal.ErrorText(u.lang, code))
		return 1
	}
	fmt.Fprintf(u.err, "%s: %s\n", u.text("error_prefix"), terminal.Neutralize(err.Error()))
	return 1
}

func (u *ui) help() {
	for _, key := range []string{"help_usage", "help_commands", "help_pending", "help_resolve", "help_status", "help_delete", "help_options"} {
		u.raw(u.text(key))
	}
}

func (u *ui) personActor(opts options) domain.Actor {
	return domain.Actor{
		Kind:     domain.ActorPerson,
		PersonID: domain.ID(opts.person),
		DeviceID: domain.ID(opts.device),
	}
}

// idempotencyKey returns the key the caller gave or a fresh one for the action
// (§15: every write carries one; a repeated key returns the first result).
func (u *ui) idempotencyKey(opts options, action string) string {
	if opts.idempotencyKey != "" {
		return opts.idempotencyKey
	}
	return freshKey(action)
}

// resolveIdempotencyKey derives the key of one resolve. A key the caller gave
// is scoped to the case (base key plus the case id), so a batch of cases never
// reuses the same key and hits idempotency_conflict, while a retried resolve
// of the same case with the same base key repeats the very same key and gets
// the original result back (§15). Without a caller key each resolve gets a
// fresh one.
func (u *ui) resolveIdempotencyKey(opts options, caseID domain.ID) string {
	if opts.idempotencyKey != "" {
		return opts.idempotencyKey + ":" + string(caseID)
	}
	return freshKey("resolve")
}

func freshKey(action string) string {
	buf := make([]byte, 8)
	if _, err := rand.Read(buf); err != nil {
		return fmt.Sprintf("%s-%d", action, time.Now().UTC().UnixNano())
	}
	return action + "-" + hex.EncodeToString(buf)
}

// confirmationRefusal enforces the actor matrix of §5 for closing a case from
// the terminal command: the command never confirms as an agent and it never
// closes a mechanical case (the core closes it when its cause is gone). Both
// refusals carry the core's stable forbidden code, and nothing is written.
func confirmationRefusal(opts options, kind domain.CaseKind) error {
	if opts.actorKind == "agent" {
		return domain.NewError(domain.CodeForbidden, "case_id", nil)
	}
	if kind == domain.CaseKindMechanical {
		return domain.NewError(domain.CodeForbidden, "case_id", nil)
	}
	return nil
}

// buildResolveRequest assembles the resolve request of the terminal command.
// It always sends expected_version when rejecting a case: the explicit value
// when the caller gave one, otherwise the version the open case proposed for,
// and the current memory version as a last resort (Log L6/L7).
func buildResolveRequest(
	actor domain.Actor,
	idempotencyKey string,
	caseID domain.ID,
	resolution domain.CaseResolution,
	reason string,
	explicitExpected int,
	open *app.PendingCase,
	currentVersion int,
) app.ResolveRequest {
	expected := explicitExpected
	if expected <= 0 {
		switch {
		case open != nil && open.ProposedForVersion > 0:
			expected = open.ProposedForVersion
		case resolution == domain.CaseResolutionRejected:
			expected = currentVersion
		}
	}
	return app.ResolveRequest{
		Actor:            actor,
		IdempotencyKey:   idempotencyKey,
		CaseID:           caseID,
		Resolution:       resolution,
		ResolutionReason: reason,
		ExpectedVersion:  expected,
	}
}

// runPending lists the open cases and, for every approval case, shows the
// proposed content next to the current one with its provenance and evidence
// before asking for interactive confirmation (§16).
func (u *ui) runPending(ctx context.Context, client *app.TrustedClientEntry, opts options) int {
	// A person may list every project when no project is given; an agent
	// called from this command needs project_id and gets invalid_input on it
	// otherwise (§15, §16, D-E6-1).
	if opts.actorKind == "agent" && strings.TrimSpace(opts.project) == "" {
		return u.fail(domain.NewError(domain.CodeInvalidInput, "project_id", nil))
	}
	actor := u.personActor(opts)
	res, err := client.Pending(ctx, app.PendingRequest{
		Actor:     actor,
		ProjectID: domain.ID(opts.project),
		Kind:      domain.CaseKind(opts.kind),
	})
	if err != nil {
		return u.fail(err)
	}
	if len(res.Cases) == 0 {
		u.raw(u.text("pending_empty"))
		return 0
	}
	u.raw(u.text("pending_heading"))
	failed := false
	for _, open := range res.Cases {
		caseCopy := open
		u.renderCase(caseCopy)
		if isSuccessionCase(caseCopy) {
			// A succession case shows the previous memory's full content and
			// that approving makes it valid from now. It is listed, not asked
			// interactively, and an unreadable memory is reported, never hidden.
			succTarget := caseCopy.MemoryID
			if succTarget.IsEmpty() {
				succTarget = caseCopy.ProposedForMemoryID
			}
			if !succTarget.IsEmpty() {
				got, err := client.Get(ctx, app.GetRequest{Actor: actor, MemoryID: succTarget})
				if err != nil {
					u.fail(err)
					failed = true
					continue
				}
				u.renderSuccession(got)
			}
			continue
		}
		if caseCopy.Kind != domain.CaseKindApproval {
			continue
		}
		target := caseCopy.ProposedForMemoryID
		if target.IsEmpty() {
			target = caseCopy.MemoryID
		}
		var got *app.GetResult
		detailErr := error(nil)
		if !target.IsEmpty() {
			value, err := client.Get(ctx, app.GetRequest{Actor: actor, MemoryID: target})
			if err != nil {
				// A case whose memory cannot be read fails on its own: report
				// the failure and keep offering the remaining cases.
				u.fail(err)
				failed = true
				continue
			}
			got = &value
			if caseCopy.Kind == domain.CaseKindApproval && caseCopy.CauseCode == domain.CaseCauseConfirmedDecisionChange &&
				!caseCopy.ReplacementMemoryID.IsEmpty() {
				candidate, err := client.Get(ctx, app.GetRequest{Actor: actor, MemoryID: caseCopy.ReplacementMemoryID})
				if err != nil {
					// Fail closed: a candidate that cannot be read is never
					// approved unseen. The case is left open and only a
					// rejection may proceed, with a notice.
					u.fail(err)
					detailErr = err
					failed = true
				} else {
					u.renderReplacementApproval(caseCopy, value, candidate,
						candidate.ProposalState != domain.ProposalPendingApproval)
				}
			} else if caseCopy.Kind == domain.CaseKindApproval && caseCopy.CauseCode == domain.CaseCauseConfirmedDecisionChange {
				hist, err := client.History(ctx, app.HistoryRequest{Actor: actor, MemoryID: target})
				if err != nil {
					u.fail(err)
					detailErr = err
					failed = true
				} else {
					u.renderProposedChange(caseCopy, value, hist, len(hist.Versions) > 0, lastVersion(hist))
					u.renderApproval(caseCopy, value)
				}
			} else {
				u.renderApproval(caseCopy, value)
			}
		}
		if err := confirmationRefusal(opts, caseCopy.Kind); err != nil {
			u.fail(err)
			failed = true
			continue
		}
		answer := normalizeAnswer(u.question(u.text("prompt_confirm")))
		if answer == "" {
			continue
		}
		var resolution domain.CaseResolution
		reason := opts.reason
		switch answer {
		case "yes":
			// Fail closed: a proposal whose detail could not be read is never
			// approved unseen; the case stays open.
			if detailErr != nil {
				failed = true
				continue
			}
			// §5, §15: approving a case needs the version the case proposed
			// for; a case that names none is refused with its reason instead
			// of sending expected_version 0 to the core.
			if caseCopy.ProposedForVersion == 0 {
				fmt.Fprintf(u.err, "%s: %s\n", u.text("error_prefix"), u.text("refusal_no_proposed_version"))
				failed = true
				continue
			}
			resolution = domain.CaseResolutionApproved
			if reason == "" {
				reason = u.text("default_reason_approved")
			}
		case "no":
			if detailErr != nil {
				// Rejecting may continue with a notice that the detail could
				// not be read.
				fmt.Fprintf(u.err, "%s: %s\n", u.text("error_prefix"), u.text("notice_detail_unavailable"))
			}
			resolution = domain.CaseResolutionRejected
			if reason == "" {
				reason = u.text("default_reason_rejected")
			}
		default:
			continue
		}
		current := 0
		if got != nil {
			current = got.Version
		}
		req := buildResolveRequest(actor, u.resolveIdempotencyKey(opts, caseCopy.CaseID), caseCopy.CaseID,
			resolution, reason, 0, &caseCopy, current)
		resolved, err := client.Resolve(ctx, req)
		if err != nil {
			// One refused resolve does not abort the batch: report it and keep
			// processing the remaining cases. A proposal that changed since it
			// was shown is reported as a conflict in the interface language.
			u.fail(err)
			var typed *domain.Error
			if errors.As(err, &typed) && typed.Code == domain.CodeVersionConflict {
				fmt.Fprintf(u.err, "%s: %s\n", u.text("error_prefix"), u.text("conflict_proposal_changed"))
			}
			failed = true
			continue
		}
		u.renderResolved(resolved)
	}
	if failed {
		return 1
	}
	return 0
}

// runResolve closes one case from the command line. It refuses closing as an
// agent and closing a mechanical case before the core is asked, then sends the
// request through the trusted client entry point.
func (u *ui) runResolve(ctx context.Context, client *app.TrustedClientEntry, opts options) int {
	caseID := domain.ID(opts.caseID)
	if caseID.IsEmpty() {
		return u.fail(domain.NewError(domain.CodeInvalidInput, "case_id", nil))
	}
	resolution := domain.CaseResolution(strings.TrimSpace(opts.resolution))
	if resolution == "" || !resolution.Valid() {
		return u.fail(domain.NewError(domain.CodeInvalidInput, "resolution", nil))
	}
	if strings.TrimSpace(opts.reason) == "" {
		return u.fail(domain.NewError(domain.CodeInvalidInput, "resolution_reason", nil))
	}
	if opts.actorKind == "agent" {
		return u.fail(domain.NewError(domain.CodeForbidden, "case_id", nil))
	}
	actor := u.personActor(opts)
	var open *app.PendingCase
	if cases, err := client.Pending(ctx, app.PendingRequest{Actor: actor}); err == nil {
		for i := range cases.Cases {
			if cases.Cases[i].CaseID == caseID {
				found := cases.Cases[i]
				open = &found
				break
			}
		}
	}
	if open != nil {
		if err := confirmationRefusal(opts, open.Kind); err != nil {
			return u.fail(err)
		}
		// R1-001: only an approval case shows what is being approved; a
		// contradiction, succession or mechanical case keeps the baseline
		// stdout. Approving stops on an unreadable detail; rejecting prints the
		// notice and continues.
		if isSuccessionCase(*open) {
			rejecting := resolution == domain.CaseResolutionRejected
			u.renderCase(*open)
			target := open.MemoryID
			if target.IsEmpty() {
				target = open.ProposedForMemoryID
			}
			if !target.IsEmpty() {
				got, err := client.Get(ctx, app.GetRequest{Actor: actor, MemoryID: target})
				if err != nil {
					if code := u.detailUnreadable(err, rejecting); code != 0 {
						return code
					}
				} else {
					u.renderSuccession(got)
				}
			}
		} else if open.Kind == domain.CaseKindApproval {
			rejecting := resolution == domain.CaseResolutionRejected
			u.renderCase(*open)
			target := open.ProposedForMemoryID
			if target.IsEmpty() {
				target = open.MemoryID
			}
			if !target.IsEmpty() {
				got, err := client.Get(ctx, app.GetRequest{Actor: actor, MemoryID: target})
				if err != nil {
					if code := u.detailUnreadable(err, rejecting); code != 0 {
						return code
					}
				} else if open.CauseCode == domain.CaseCauseConfirmedDecisionChange && !open.ReplacementMemoryID.IsEmpty() {
					candidate, err := client.Get(ctx, app.GetRequest{Actor: actor, MemoryID: open.ReplacementMemoryID})
					if err != nil {
						if code := u.detailUnreadable(err, rejecting); code != 0 {
							return code
						}
					} else {
						u.renderReplacementApproval(*open, got, candidate,
							candidate.ProposalState != domain.ProposalPendingApproval)
					}
				} else if open.CauseCode == domain.CaseCauseConfirmedDecisionChange {
					hist, err := client.History(ctx, app.HistoryRequest{Actor: actor, MemoryID: target})
					if err != nil {
						if code := u.detailUnreadable(err, rejecting); code != 0 {
							return code
						}
					} else {
						u.renderProposedChange(*open, got, hist, len(hist.Versions) > 0, lastVersion(hist))
					}
				} else {
					u.renderApproval(*open, got)
				}
			}
		}
	}
	// A case that is not listed as open is still passed to the core, which
	// answers the case state itself; no version is invented here. opts.expected
	// is 0 only when the caller gave no --expected-version: parseArgs refuses
	// an explicit 0.
	req := buildResolveRequest(actor, u.resolveIdempotencyKey(opts, caseID), caseID,
		resolution, opts.reason, opts.expected, open, 0)
	resolved, err := client.Resolve(ctx, req)
	if err != nil {
		u.fail(err)
		if errVersionConflict(err) {
			if open != nil && isSuccessionCase(*open) {
				fmt.Fprintf(u.err, "%s: %s\n", u.text("error_prefix"), u.text("conflict_succession_closed"))
			} else {
				fmt.Fprintf(u.err, "%s: %s\n", u.text("error_prefix"), u.text("conflict_proposal_changed"))
			}
		}
		return 1
	}
	u.renderResolved(resolved)
	return 0
}

// detailUnreadable reports a proposal detail that cannot be read: approving
// stops with the read error, rejecting continues with the notice.
func (u *ui) detailUnreadable(err error, rejecting bool) int {
	if !rejecting {
		return u.fail(err)
	}
	fmt.Fprintf(u.err, "%s: %s\n", u.text("error_prefix"), u.text("notice_detail_unavailable"))
	return 0
}

// runStatus shows the state of a project path and, with --confirm, confirms a
// project link after asking the user interactively (§16).
func (u *ui) runStatus(ctx context.Context, client *app.TrustedClientEntry, opts options) int {
	if opts.cleanup {
		return u.runStatusCleanup(ctx, client, opts)
	}
	if strings.TrimSpace(opts.path) == "" {
		return u.fail(domain.NewError(domain.CodeInvalidInput, "path", nil))
	}
	actor := u.personActor(opts)
	seen, err := client.Status(ctx, app.StatusRequest{Actor: actor, Path: opts.path})
	if err != nil {
		return u.fail(err)
	}
	if seen.Project == nil {
		return u.fail(domain.NewError(domain.CodeInvalidInput, "path", nil))
	}
	u.renderProject(seen.Project)
	if !opts.confirm {
		return 0
	}
	if seen.Project.State == app.ProjectStateLinked {
		u.raw(u.text("link_confirmed"))
		return 0
	}
	if opts.actorKind == "agent" {
		return u.fail(domain.NewError(domain.CodeForbidden, "confirm_project_link", nil))
	}
	token := opts.matchToken
	if token == "" {
		token = seen.Project.MatchToken
	}
	if token == "" {
		return u.fail(domain.NewError(domain.CodeInvalidInput, "match_token", nil))
	}
	if normalizeAnswer(u.question(u.text("prompt_confirm_link"))) != "yes" {
		u.raw(u.text("link_not_confirmed"))
		return 0
	}
	confirmed, err := client.Status(ctx, app.StatusRequest{
		Actor: actor,
		Path:  opts.path,
		ConfirmProjectLink: &app.ConfirmProjectLinkRequest{
			Path:       opts.path,
			MatchToken: token,
			ProjectID:  domain.ID(opts.projectID),
		},
		IdempotencyKey: u.idempotencyKey(opts, "confirm_project_link"),
	})
	if err != nil {
		return u.fail(err)
	}
	u.raw(u.text("link_confirmed"))
	if confirmed.Project != nil {
		u.renderProject(confirmed.Project)
	}
	return 0
}

// lastVersion returns the most recent version of a history, or the zero value
// when history carries none.
func lastVersion(hist app.HistoryResult) app.VersionEntry {
	if len(hist.Versions) == 0 {
		return app.VersionEntry{}
	}
	return hist.Versions[len(hist.Versions)-1]
}

// normalizeAnswer maps an interactive answer to yes, no or empty (anything
// that is not a clear confirmation leaves the case untouched).
func normalizeAnswer(answer string) string {
	switch strings.ToLower(strings.TrimSpace(answer)) {
	case "s", "si", "sí", "y", "yes":
		return "yes"
	case "n", "no":
		return "no"
	}
	return ""
}

// renderCase prints the fields §16 names for every open case. The value of
// the case is neutralized by kv; the code accompanies the translated text so
// the user and the record agree.
func (u *ui) renderCase(open app.PendingCase) {
	u.kv(u.text("label_case_id"), string(open.CaseID))
	u.kv(u.text("label_kind"), terminal.CaseKindText(u.lang, string(open.Kind))+" ("+string(open.Kind)+")")
	u.kv(u.text("label_cause_code"), terminal.CauseCodeText(u.lang, string(open.CauseCode))+" ("+string(open.CauseCode)+")")
	u.kv(u.text("label_memory_id"), string(open.MemoryID))
	u.kv(u.text("label_second_memory_id"), string(open.SecondMemoryID))
	u.kv(u.text("label_reason"), open.Reason)
	u.kv(u.text("label_proposed_fields"), strings.Join(open.ProposedFields, ", "))
	u.kv(u.text("label_missing_fields"), strings.Join(open.MissingFields, ", "))
	u.kv(u.text("label_proposed_for_memory_id"), string(open.ProposedForMemoryID))
	if open.ProposedForVersion > 0 {
		u.kv(u.text("label_proposed_for_version"), strconv.Itoa(open.ProposedForVersion))
	}
	if !open.DuplicateOf.IsEmpty() {
		u.kv(u.text("label_duplicate_of"), string(open.DuplicateOf))
	}
	if open.NotConfirmed {
		u.raw(u.text("label_not_confirmed"))
	}
	if !open.CreatedAt.IsZero() {
		u.kv(u.text("label_created_at"), open.CreatedAt.UTC().Format(time.RFC3339))
	}
}

// renderApproval shows, before asking confirmation, the proposed content next
// to the current content of the memory with its provenance and evidence, and
// the other open cases of the memory (§16). Every value is neutralized.
func (u *ui) renderApproval(open app.PendingCase, got app.GetResult) {
	proposed := open.ProposedChange
	structured := open.CauseCode == domain.CaseCauseConfirmedDecisionChange &&
		len(open.ProposedFields) > 0 && open.ProposedFields[0] != "replacement"
	// A confirmed_decision_change proposal carries its change as JSON, shown
	// field by field by renderProposedChange: the raw JSON is never the only
	// view, and the proposed content shown here is its content field when it
	// carries one.
	if structured {
		var decoded map[string]json.RawMessage
		if err := json.Unmarshal([]byte(strings.TrimSpace(proposed)), &decoded); err == nil && decoded != nil {
			proposed = got.Content
			if raw, ok := decoded["content"]; ok {
				var content string
				if err := json.Unmarshal(raw, &content); err == nil {
					proposed = content
				}
			}
		}
	}
	if !structured && strings.TrimSpace(proposed) != "" {
		u.kv(u.text("label_proposed_change"), proposed)
	}
	if strings.TrimSpace(proposed) == "" {
		proposed = got.Content
	}
	u.kvAlways(u.text("label_proposed_content"), proposed)
	u.kvAlways(u.text("label_current_content"), got.Content)
	u.kv(u.text("label_provenance"), terminal.ProvenanceText(u.lang, string(got.ProvenanceLevel)))
	u.kv(u.text("label_authority"), terminal.AuthorityText(u.lang, string(got.Authority)))
	u.kv(u.text("label_decision_confirmation"), terminal.ConfirmationText(u.lang, string(got.DecisionConfirmation)))
	u.kv(u.text("label_version"), strconv.Itoa(got.Version))
	if got.NotConfirmed {
		u.raw(u.text("label_not_confirmed"))
	}
	u.raw(u.text("label_evidence") + ":")
	if len(got.Evidence) == 0 {
		u.raw("  " + u.text("label_no_evidence"))
	}
	for _, evidence := range got.Evidence {
		u.renderEvidence(evidence)
	}
	others := make([]app.CaseEntry, 0)
	for _, c := range got.OpenCases {
		if c.CaseID != open.CaseID {
			others = append(others, c)
		}
	}
	if len(others) > 0 {
		u.raw(u.text("label_other_cases") + ":")
		for _, c := range others {
			line := fmt.Sprintf("  %s: %s; %s: %s (%s); %s: %s (%s)",
				u.text("label_case_id"), terminal.Neutralize(string(c.CaseID)),
				u.text("label_kind"), terminal.Neutralize(terminal.CaseKindText(u.lang, string(c.Kind))), terminal.Neutralize(string(c.Kind)),
				u.text("label_cause_code"), terminal.Neutralize(terminal.CauseCodeText(u.lang, string(c.CauseCode))), terminal.Neutralize(string(c.CauseCode)))
			u.raw(line)
			if strings.TrimSpace(c.Reason) != "" {
				fmt.Fprintf(u.out, "    %s: %s\n", u.text("label_reason"), terminal.Neutralize(c.Reason))
			}
		}
	}
}

// fieldCurrentValue reports the current value of one proposed field of the
// memory as neutralized data, taken from the memory get returned and from its
// history entry for the fields get does not carry.
func (u *ui) fieldCurrentValue(field string, got app.GetResult, version app.VersionEntry, hasVersion bool) string {
	none := u.text("label_no_value")
	switch field {
	case "content":
		return got.Content
	case "source":
		return got.Source
	case "retrieval_cue":
		return got.RetrievalCue
	case "relevance":
		return got.Relevance
	case "confidence":
		if got.Confidence == nil {
			return none
		}
		return string(*got.Confidence)
	case "entities":
		if hasVersion {
			return entitiesText(version.Entities)
		}
		return entitiesText(got.Entities)
	case "memory_type":
		return string(got.MemoryType)
	case "valid_from":
		return got.ValidFrom.UTC().Format(time.RFC3339)
	case "valid_until":
		if got.ValidUntil == nil {
			return none
		}
		return got.ValidUntil.UTC().Format(time.RFC3339)
	case "epistemic_status":
		return string(got.EpistemicStatus)
	case "topic_key":
		if hasVersion {
			return version.TopicKey
		}
		return ""
	case "scope_component":
		return got.ScopeComponent
	}
	return none
}

// entitiesText renders an entity set as name:kind pairs, each neutralized.
func entitiesText(entities []domain.Entity) string {
	if len(entities) == 0 {
		return ""
	}
	parts := make([]string, 0, len(entities))
	for _, entity := range entities {
		parts = append(parts, terminal.Neutralize(entity.Name())+":"+terminal.Neutralize(entity.Kind()))
	}
	return strings.Join(parts, ", ")
}

// fieldProposedValue renders one proposed value of the proposal payload as
// user-facing text. Every value is neutralized before output.
func (u *ui) fieldProposedValue(field string, raw json.RawMessage) string {
	none := u.text("label_no_value")
	var text string
	var entities []struct {
		Name string `json:"name"`
		Kind string `json:"kind"`
	}
	switch field {
	case "content", "source", "retrieval_cue", "relevance", "memory_type", "epistemic_status", "topic_key", "scope_component":
		if err := json.Unmarshal(raw, &text); err != nil {
			return u.text("label_unparseable_value")
		}
		return text
	case "confidence":
		var value *string
		if err := json.Unmarshal(raw, &value); err != nil {
			return u.text("label_unparseable_value")
		}
		if value == nil {
			return none
		}
		return *value
	case "valid_from":
		if err := json.Unmarshal(raw, &text); err != nil {
			return u.text("label_unparseable_value")
		}
		if parsed, err := time.Parse(time.RFC3339Nano, text); err == nil {
			return parsed.UTC().Format(time.RFC3339)
		}
		return text
	case "valid_until":
		var value *string
		if err := json.Unmarshal(raw, &value); err != nil {
			return u.text("label_unparseable_value")
		}
		if value == nil {
			return none
		}
		if parsed, err := time.Parse(time.RFC3339Nano, *value); err == nil {
			return parsed.UTC().Format(time.RFC3339)
		}
		return *value
	case "entities":
		if err := json.Unmarshal(raw, &entities); err != nil {
			return u.text("label_unparseable_value")
		}
		if len(entities) == 0 {
			return none
		}
		parts := make([]string, 0, len(entities))
		for _, entity := range entities {
			parts = append(parts, terminal.Neutralize(entity.Name)+":"+terminal.Neutralize(entity.Kind))
		}
		return strings.Join(parts, ", ")
	}
	return none
}

// renderProposedChange shows a confirmed_decision_change proposal field by
// field, current value and proposed value (§5, §16). It never prints the raw
// JSON payload as the only view: each proposed field of proposed_fields is
// rendered with the current value of the memory; an ordinary field that the
// update would have changed but the proposal does not apply is listed as not
// applied, and a legacy field=value payload is shown neutralized.
func (u *ui) renderProposedChange(open app.PendingCase, got app.GetResult, hist app.HistoryResult, hasVersion bool, version app.VersionEntry) {
	if len(open.ProposedFields) == 0 || open.ProposedFields[0] == "replacement" {
		// Not a field-by-field change; renderApproval handles the content view.
		return
	}
	var decoded map[string]json.RawMessage
	if err := json.Unmarshal([]byte(strings.TrimSpace(open.ProposedChange)), &decoded); err != nil || decoded == nil {
		// A payload that is not the JSON object of a proposed change: show it
		// neutralized as data, never as the only structured view.
		u.kv(u.text("label_proposed_change"), open.ProposedChange)
		return
	}
	u.raw(u.text("label_proposed_change") + ":")
	for _, field := range open.ProposedFields {
		current := u.fieldCurrentValue(field, got, version, hasVersion)
		proposed := u.fieldProposedValue(field, decoded[field])
		if current == "" {
			current = u.text("label_no_value")
		}
		if proposed == "" {
			proposed = u.text("label_no_value")
		}
		fmt.Fprintf(u.out, "  - %s\n", terminal.Neutralize(field))
		fmt.Fprintf(u.out, "    %s: %s\n", terminal.Neutralize(u.text("label_current_value")), terminal.Neutralize(current))
		fmt.Fprintf(u.out, "    %s: %s\n", terminal.Neutralize(u.text("label_proposed_value")), terminal.Neutralize(proposed))
	}
	// A raw payload that also carries an ordinary field read of the memory
	// (not_applied) is shown as data.
	if raw, ok := decoded["not_applied"]; ok {
		var fields []string
		if err := json.Unmarshal(raw, &fields); err == nil && len(fields) > 0 {
			u.kv(u.text("label_not_applied"), strings.Join(fields, ", "))
		}
	}
}

// renderReplacementApproval shows everything the user needs before approving
// a replacement proposal (§5, §12, T111, T166): the current decision, the
// proposed content in full, its type, start, evidence count, whether it is an
// existing memory, and the candidate's OTHER open cases.
func (u *ui) renderReplacementApproval(open app.PendingCase, got app.GetResult, candidate app.GetResult, existing bool) {
	u.kvAlways(u.text("label_current_content"), got.Content)
	u.kvAlways(u.text("label_proposed_content"), candidate.Content)
	u.kv(u.text("label_proposed_type"), string(candidate.MemoryType))
	// The proposed version is the one the case recorded, never the current
	// one of the candidate: if the candidate moved on, the view says clearly
	// that the proposal changed and cannot be approved.
	proposedVersion := open.ReplacementVersion
	u.kv(u.text("label_proposed_start"), u.replacementStartText(candidate, existing))
	u.kvAlways(u.text("label_proposed_evidence_count"), strconv.Itoa(len(candidate.Evidence)))
	kind := u.text("replacement_kind_new")
	if existing {
		kind = u.text("replacement_kind_existing")
	}
	u.kv(u.text("label_replacement_kind"), kind)
	if proposedVersion > 0 {
		u.kv(u.text("label_replacement_version"), strconv.Itoa(proposedVersion))
	} else {
		// R2-004: a case that records no version names it unknown; it never
		// falls back to the candidate's current version.
		unknown := "desconocida"
		if u.lang == terminal.English {
			unknown = "unknown"
		}
		u.kv(u.text("label_replacement_version"), unknown)
	}
	if proposedVersion <= 0 || proposedVersion != candidate.Version {
		u.raw(u.text("conflict_candidate_changed"))
	}
	// The candidate's OTHER open cases, excluding the replacement case shown
	// above: the user must see them before approving (T111).
	others := make([]app.CaseEntry, 0)
	for _, c := range candidate.OpenCases {
		if c.CaseID != open.CaseID {
			others = append(others, c)
		}
	}
	u.raw(u.text("label_candidate_other_cases") + ":")
	if len(others) == 0 {
		u.raw("  " + u.text("label_no_other_cases"))
		return
	}
	for _, c := range others {
		line := fmt.Sprintf("  %s: %s; %s: %s (%s); %s: %s (%s)",
			u.text("label_case_id"), terminal.Neutralize(string(c.CaseID)),
			u.text("label_kind"), terminal.Neutralize(terminal.CaseKindText(u.lang, string(c.Kind))), terminal.Neutralize(string(c.Kind)),
			u.text("label_cause_code"), terminal.Neutralize(terminal.CauseCodeText(u.lang, string(c.CauseCode))), terminal.Neutralize(string(c.CauseCode)))
		u.raw(line)
		if strings.TrimSpace(c.Reason) != "" {
			fmt.Fprintf(u.out, "    %s: %s\n", u.text("label_reason"), terminal.Neutralize(c.Reason))
		}
	}
}

// replacementStartText renders the validity start the user is approving: for
// a new-content candidate without an explicit future start it is the approval
// instant, so the view says "on approval"; an existing memory keeps its own
// start.
func (u *ui) replacementStartText(candidate app.GetResult, existing bool) string {
	if existing {
		return candidate.ValidFrom.UTC().Format(time.RFC3339)
	}
	if !candidate.ValidFrom.After(candidate.CreatedAt) {
		return u.text("label_proposed_start_on_approval")
	}
	return candidate.ValidFrom.UTC().Format(time.RFC3339)
}

// renderEvidence prints one evidence item with its translated kind and origin
// and every populated field of §3, all neutralized.
func (u *ui) renderEvidence(evidence app.EvidenceView) {
	line := fmt.Sprintf("  - %s: %s (%s); %s: %s (%s)",
		u.text("label_evidence_kind"), terminal.Neutralize(terminal.EvidenceKindText(u.lang, string(evidence.Kind))), terminal.Neutralize(string(evidence.Kind)),
		u.text("label_evidence_origin"), terminal.Neutralize(terminal.EvidenceOriginText(u.lang, string(evidence.Origin))), terminal.Neutralize(string(evidence.Origin)))
	u.raw(line)
	u.evidenceField(u.text("label_evidence_excerpt"), evidence.Excerpt)
	u.evidenceField(u.text("label_evidence_command"), evidence.Command)
	u.evidenceField(u.text("label_evidence_url"), evidence.URL)
	u.evidenceField(u.text("label_evidence_file_path"), evidence.FilePath)
	u.evidenceField(u.text("label_evidence_commit"), evidence.Commit)
	u.evidenceField(u.text("label_evidence_fingerprint"), evidence.Fingerprint)
	if evidence.ExitCode != nil {
		u.evidenceField(u.text("label_evidence_exit_code"), strconv.Itoa(*evidence.ExitCode))
	}
	u.evidenceField(u.text("label_evidence_source_name"), evidence.SourceName)
	u.evidenceField(u.text("label_evidence_source_version"), evidence.SourceVersion)
	if evidence.CapturedAt != nil && !evidence.CapturedAt.IsZero() {
		u.evidenceField(u.text("label_evidence_captured_at"), evidence.CapturedAt.UTC().Format(time.RFC3339))
	}
	if evidence.RetrievedAt != nil && !evidence.RetrievedAt.IsZero() {
		u.evidenceField(u.text("label_evidence_retrieved_at"), evidence.RetrievedAt.UTC().Format(time.RFC3339))
	}
}

func (u *ui) evidenceField(label, value string) {
	if strings.TrimSpace(value) == "" {
		return
	}
	fmt.Fprintf(u.out, "    %s: %s\n", label, terminal.Neutralize(value))
}

// renderSuccession shows the previous memory of a succession case: its full
// content, neutralized, and that approving makes it valid again from now on.
func (u *ui) renderSuccession(got app.GetResult) {
	u.kvAlways(u.text("succession_previous_content"), got.Content)
	u.kv(u.text("label_status"), terminal.Neutralize(string(got.Status)))
	u.kv(u.text("label_version"), strconv.Itoa(got.Version))
	u.raw(u.text("succession_on_approval"))
}

// renderResolved prints the closed case with the changes the core applied.
func (u *ui) renderResolved(resolved app.ResolveResult) {
	fmt.Fprintf(u.out, "%s: %s (%s)\n", u.text("case_closed"),
		terminal.Neutralize(terminal.ResolutionText(u.lang, string(resolved.Resolution))),
		terminal.Neutralize(string(resolved.Resolution)))
	u.kv(u.text("label_case_id"), string(resolved.CaseID))
	u.kv(u.text("label_resolution_reason"), resolved.ResolutionReason)
	u.kv(u.text("label_memory_id"), string(resolved.MemoryID))
	if resolved.Version > 0 {
		u.kv(u.text("label_version"), strconv.Itoa(resolved.Version))
	}
	if resolved.DecisionConfirmation != "" {
		u.kv(u.text("label_decision_confirmation"), terminal.ConfirmationText(u.lang, string(resolved.DecisionConfirmation)))
	}
	if resolved.ProvenanceLevel != "" {
		u.kv(u.text("label_provenance"), terminal.ProvenanceText(u.lang, string(resolved.ProvenanceLevel)))
	}
	if resolved.Authority != "" {
		u.kv(u.text("label_authority"), terminal.AuthorityText(u.lang, string(resolved.Authority)))
	}
	u.kv(u.text("label_duplicate_of"), string(resolved.DuplicateOf))
	u.kv(u.text("label_replacement_memory"), string(resolved.ReplacementID))
	if resolved.ValidUntil != nil && !resolved.ValidUntil.IsZero() {
		u.kv(u.text("label_previous_closed_at"), resolved.ValidUntil.UTC().Format(time.RFC3339))
	}
	u.kv(u.text("label_relation_id"), string(resolved.RelationID))
}

// renderProject prints what status answered for a path (§8, §16).
func (u *ui) renderProject(project *app.ProjectResult) {
	u.kv(u.text("label_state"), terminal.ProjectStateText(u.lang, string(project.State))+" ("+string(project.State)+")")
	u.kv(u.text("label_path"), project.Path)
	u.kv(u.text("label_project_id"), string(project.ProjectID))
	u.kv(u.text("label_location_id"), string(project.LocationID))
	if len(project.Candidates) > 0 {
		u.raw(u.text("label_candidates") + ":")
		for _, candidate := range project.Candidates {
			line := fmt.Sprintf("  - %s: %s; %s: %s; %s: %s (%s)",
				u.text("label_project_id"), terminal.Neutralize(string(candidate.ProjectID)),
				u.text("label_path"), terminal.Neutralize(candidate.Location.Path),
				u.text("label_candidate_reason"), terminal.Neutralize(terminal.CandidateReasonText(u.lang, string(candidate.Reason))), terminal.Neutralize(string(candidate.Reason)))
			u.raw(line)
		}
	}
	u.kv(u.text("label_match_token"), project.MatchToken)
}
