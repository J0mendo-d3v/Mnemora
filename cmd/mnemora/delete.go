package main

import (
	"context"
	"errors"
	"fmt"
	"reflect"
	"strconv"
	"strings"

	"github.com/J0mendo-d3v/Mnemora/internal/adapter/terminal"
	"github.com/J0mendo-d3v/Mnemora/internal/app"
	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// deleteTarget is one memory of a delete invocation with the state mark the
// user copied from a preview: the main memory or a linked one passed with
// --also.
type deleteTarget struct {
	memoryID domain.ID
	mark     string
}

// deletePlanEntry is one verified memory: its preview validated at the start.
type deletePlanEntry struct {
	preview app.DeletePreviewResult
}

// sameVerifiedState matches a fresh preview with the verified one, ignoring
// only what the deletions of the chosen memories cause: they leave the linked
// and effect sets, relations only drop.
func sameVerifiedState(plan deletePlanEntry, fresh app.DeletePreviewResult, chosen map[domain.ID]bool) bool {
	p := plan.preview
	if fresh.CurrentVersion != p.CurrentVersion || fresh.Content != p.Content || fresh.Status != p.Status ||
		fresh.MemoryType != p.MemoryType || fresh.Scope != p.Scope || fresh.VersionCount != p.VersionCount ||
		fresh.EvidenceCount != p.EvidenceCount || fresh.HiddenLinked != p.HiddenLinked ||
		fresh.RelationCount > p.RelationCount ||
		fresh.OpenCaseCount+fresh.ClosedCaseCount != p.OpenCaseCount+p.ClosedCaseCount {
		return false
	}
	keys := func(links []app.LinkedMemory, effects []app.DeleteEffect) (map[string]bool, map[string]bool) {
		set, effectSet := map[string]bool{}, map[string]bool{}
		for _, l := range links {
			if !chosen[l.MemoryID] {
				set[string(l.MemoryID)+"|"+string(l.Link)] = true
			}
		}
		for _, e := range effects {
			if !chosen[e.MemoryID] {
				effectSet[string(e.MemoryID)+"|"+e.Effect] = true
			}
		}
		return set, effectSet
	}
	links, effects := keys(p.Linked, p.Effects)
	freshLinks, freshEffects := keys(fresh.Linked, fresh.Effects)
	return reflect.DeepEqual(links, freshLinks) && reflect.DeepEqual(effects, freshEffects)
}

// runDelete runs the terminal deletion command (§16, S5). Without --confirm it
// only shows the deletion preview of the main memory; with --confirm it
// requires --reason and --mark, verifies every chosen memory again and deletes
// the --also ones first, in the order given, and the main one last. Nothing is
// read from stdin at any point.
func (u *ui) runDelete(ctx context.Context, client *app.TrustedClientEntry, opts options) int {
	actor := u.personActor(opts)
	mainID := domain.ID(strings.TrimSpace(opts.memoryID))
	if mainID.IsEmpty() {
		return u.fail(domain.NewError(domain.CodeInvalidInput, "memory_id", nil))
	}
	if opts.actorKind == "agent" {
		return u.fail(domain.NewError(domain.CodeForbidden, "memory_id", nil))
	}

	preview, err := client.DeletePreview(ctx, app.DeletePreviewRequest{Actor: actor, MemoryID: mainID})
	if err != nil {
		return u.fail(err)
	}
	linkedMarks, err := u.renderDeletePreview(ctx, client, actor, preview)
	if err != nil {
		return u.fail(err)
	}

	// The --also memories must be unique, different from the main memory,
	// linked to it as the preview listed them and carry the mark that preview
	// showed; otherwise nothing is deleted at all, with or without --confirm.
	also, err := parseAlsoTargets(opts.also)
	if err != nil {
		return u.fail(err)
	}
	if err := validateAlsoTargets(also, mainID); err != nil {
		return u.fail(err)
	}
	for _, target := range also {
		known, ok := linkedMarks[target.memoryID]
		if !ok {
			fmt.Fprintf(u.err, "%s: %s\n", u.text("error_prefix"), u.text("refusal_delete_also_unknown"))
			return 1
		}
		if known != target.mark {
			fmt.Fprintf(u.err, "%s: %s\n", u.text("error_prefix"), u.text("conflict_delete_changed"))
			return 1
		}
	}
	if !opts.confirm {
		u.renderDeleteConfirmHint(opts, mainID, preview.StateMark, also)
		return 0
	}

	if strings.TrimSpace(opts.reason) == "" {
		fmt.Fprintf(u.err, "%s: %s\n", u.text("error_prefix"), u.text("refusal_delete_missing_reason"))
		return 1
	}
	reason := domain.ReasonCode(strings.TrimSpace(opts.reason))
	if !reason.Valid() {
		return u.fail(domain.NewError(domain.CodeInvalidInput, "reason_code", nil))
	}
	if strings.TrimSpace(opts.mark) == "" {
		fmt.Fprintf(u.err, "%s: %s\n", u.text("error_prefix"), u.text("refusal_delete_missing_mark"))
		return 1
	}

	// Every chosen memory is previewed again before anything is deleted and
	// compared with the mark given; any difference refuses the whole call.
	type chosen struct {
		memoryID domain.ID
		mark     string
	}
	order := make([]chosen, 0, len(also)+1)
	for _, target := range also {
		order = append(order, chosen{memoryID: target.memoryID, mark: target.mark})
	}
	order = append(order, chosen{memoryID: mainID, mark: opts.mark})

	plans := make(map[domain.ID]deletePlanEntry, len(order))
	for _, item := range order {
		fresh, err := client.DeletePreview(ctx, app.DeletePreviewRequest{Actor: actor, MemoryID: item.memoryID})
		if err != nil {
			u.fail(err)
			return 1
		}
		if fresh.StateMark != item.mark {
			fmt.Fprintf(u.err, "%s: %s\n", u.text("error_prefix"), u.text("conflict_delete_changed"))
			return 1
		}
		plans[item.memoryID] = deletePlanEntry{preview: fresh}
	}
	chosenIDs := make(map[domain.ID]bool, len(order))
	for _, item := range order {
		chosenIDs[item.memoryID] = true
	}

	// The first memory carries the mark the person gave, checked atomically by
	// the core; each following one takes a fresh preview compared with the
	// verified one, ignoring only what our own deletions cause.
	deleted := make([]app.DeleteResult, 0, len(order))
	notDeleted := make([]domain.ID, 0, len(order))
	blocked := false
	for i, item := range order {
		plan := plans[item.memoryID]
		mark := item.mark
		if i > 0 {
			fresh, err := client.DeletePreview(ctx, app.DeletePreviewRequest{Actor: actor, MemoryID: item.memoryID})
			if err != nil {
				u.fail(err)
				blocked = true
			} else if !sameVerifiedState(plan, fresh, chosenIDs) {
				fmt.Fprintf(u.err, "%s: %s\n", u.text("error_prefix"), u.text("conflict_delete_changed"))
				blocked = true
			} else {
				mark = fresh.StateMark
			}
			if blocked {
				notDeleted = append(notDeleted, item.memoryID)
				for _, rest := range order[i+1:] {
					notDeleted = append(notDeleted, rest.memoryID)
				}
				break
			}
		}
		result, err := client.Delete(ctx, app.DeleteRequest{
			Actor:           actor,
			MemoryID:        item.memoryID,
			ExpectedVersion: plan.preview.CurrentVersion,
			StateMark:       mark,
			ReasonCode:      reason,
			IdempotencyKey:  freshKey("delete"),
		})
		if err != nil {
			u.fail(err)
			notDeleted = append(notDeleted, item.memoryID)
			for _, rest := range order[i+1:] {
				notDeleted = append(notDeleted, rest.memoryID)
			}
			blocked = true
			break
		}
		deleted = append(deleted, result)
	}

	u.renderDeleteReport(deleted, notDeleted)
	if blocked || len(notDeleted) > 0 {
		return 1
	}
	return 0
}

// parseAlsoTargets parses the repeatable --also ID:MARK values in the order
// given. An empty id, an empty mark or a missing colon is invalid_input naming
// the flag.
func parseAlsoTargets(values []string) ([]deleteTarget, error) {
	out := make([]deleteTarget, 0, len(values))
	for _, raw := range values {
		idx := strings.LastIndex(raw, ":")
		if idx < 0 {
			return nil, domain.NewError(domain.CodeInvalidInput, "also", nil)
		}
		id := domain.ID(strings.TrimSpace(raw[:idx]))
		mark := strings.TrimSpace(raw[idx+1:])
		if id.IsEmpty() || mark == "" {
			return nil, domain.NewError(domain.CodeInvalidInput, "also", nil)
		}
		out = append(out, deleteTarget{memoryID: id, mark: mark})
	}
	return out, nil
}

// validateAlsoTargets refuses a repeated --also id and an --also id equal to
// the main memory: invalid_input naming the flag, before anything is deleted.
func validateAlsoTargets(targets []deleteTarget, mainID domain.ID) error {
	seen := make(map[domain.ID]struct{}, len(targets))
	for _, target := range targets {
		if target.memoryID == mainID {
			return domain.NewError(domain.CodeInvalidInput, "also", nil)
		}
		if _, repeated := seen[target.memoryID]; repeated {
			return domain.NewError(domain.CodeInvalidInput, "also", nil)
		}
		seen[target.memoryID] = struct{}{}
	}
	return nil
}

// renderDeletePreview prints the preview of the main memory: its content,
// type and status, what is lost and what is kept, the effects on previous
// memories, every linked memory with its own mark (previewed on its own),
// how many linked memories of other projects are hidden, the notice that
// backups outside Mnemora are not covered, and the mark delete requires. It
// returns the mark shown for each linked memory. Stored text goes through
// terminal.Neutralize.
func (u *ui) renderDeletePreview(
	ctx context.Context,
	client *app.TrustedClientEntry,
	actor domain.Actor,
	preview app.DeletePreviewResult,
) (map[domain.ID]string, error) {
	u.raw(u.text("delete_preview_heading"))
	u.kv(u.text("label_memory_id"), string(preview.MemoryID))
	u.kvAlways(u.text("label_content"), preview.Content)
	u.kv(u.text("label_memory_type"), terminal.Neutralize(string(preview.MemoryType)))
	u.kv(u.text("label_status"), terminal.Neutralize(string(preview.Status)))
	u.kv(u.text("label_versions_count"), strconv.Itoa(preview.VersionCount))
	u.kv(u.text("label_evidence_count"), strconv.Itoa(preview.EvidenceCount))
	u.kv(u.text("label_relations_count"), strconv.Itoa(preview.RelationCount))
	u.kv(u.text("label_open_cases_count"), strconv.Itoa(preview.OpenCaseCount))
	u.kv(u.text("label_closed_cases_count"), strconv.Itoa(preview.ClosedCaseCount))
	u.raw(u.text("delete_lost"))
	u.raw(u.text("delete_kept"))

	if len(preview.Effects) > 0 {
		u.raw(u.text("delete_effect_heading") + ":")
		for _, effect := range preview.Effects {
			u.raw("  " + u.text("label_memory_id") + ": " + terminal.Neutralize(string(effect.MemoryID)))
			u.raw("    " + u.effectText(effect.Effect))
		}
	}

	u.raw(u.text("delete_linked_heading") + ":")
	if len(preview.Linked) == 0 {
		u.raw("  " + u.text("delete_no_linked"))
	}
	linkedMarks := make(map[domain.ID]string, len(preview.Linked))
	for _, linked := range preview.Linked {
		mark := ""
		entry, err := client.DeletePreview(ctx, app.DeletePreviewRequest{Actor: actor, MemoryID: linked.MemoryID})
		if err != nil {
			// The linked memory cannot be previewed on its own: show its row
			// without a mark and refuse to delete it, a linked memory that
			// could not be read is never selected blindly.
			u.kv(u.text("label_memory_id"), string(linked.MemoryID))
			u.kv(u.text("label_delete_link"), terminal.DeleteLinkText(u.lang, string(linked.Link))+" ("+string(linked.Link)+")")
		} else {
			mark = entry.StateMark
			u.kv(u.text("label_memory_id"), string(linked.MemoryID))
			u.kv(u.text("label_delete_link"), terminal.DeleteLinkText(u.lang, string(linked.Link))+" ("+string(linked.Link)+")")
			u.kvAlways(u.text("label_content"), linked.Content)
			u.kv(u.text("label_status"), terminal.Neutralize(string(linked.Status)))
			u.kv(u.text("label_state_mark"), mark)
		}
		if mark != "" {
			linkedMarks[linked.MemoryID] = mark
		}
	}
	if preview.HiddenLinked > 0 {
		u.kv(u.text("label_hidden_linked"), strconv.Itoa(preview.HiddenLinked))
	}
	u.raw(u.text("delete_also_hint"))
	u.raw(u.text("delete_not_covered"))
	u.kv(u.text("label_state_mark"), preview.StateMark)
	return linkedMarks, nil
}

// effectText translates a DeleteEffect kind into the interface language.
func (u *ui) effectText(effect string) string {
	switch effect {
	case "annulled":
		return u.text("delete_effect_annulled")
	case "succession":
		return u.text("delete_effect_succession")
	}
	return terminal.Neutralize(effect)
}

// renderDeleteConfirmHint prints the exact command that confirms the deletion
// of the main memory, with its mark, the --also memories chosen and the fixed
// list of reasons. It carries every global option the person gave explicitly
// (--db, --lang, --person, --device) so the command runs as printed.
func (u *ui) renderDeleteConfirmHint(opts options, memoryID domain.ID, mark string, also []deleteTarget) {
	u.raw(u.text("delete_reasons_hint"))
	u.raw(u.text("delete_confirm_hint"))
	parts := []string{"mnemora"}
	for _, global := range []struct {
		name  string
		value string
	}{
		{"--db", opts.db},
		{"--lang", opts.lang},
		{"--person", opts.person},
		{"--device", opts.device},
	} {
		if global.value != "" {
			parts = append(parts, global.name, shellQuote(terminal.Neutralize(global.value)))
		}
	}
	parts = append(parts, "delete", "--memory", shellQuote(terminal.Neutralize(string(memoryID))))
	for _, target := range also {
		parts = append(parts, "--also", shellQuote(terminal.Neutralize(string(target.memoryID)+":"+target.mark)))
	}
	parts = append(parts, "--reason", u.text("delete_reason_placeholder"), "--mark", shellQuote(terminal.Neutralize(mark)), "--confirm")
	u.raw("  " + strings.Join(parts, " "))
}

// shellQuote leaves a value unquoted when every rune is a letter, a digit or
// one of . _ - / :, and single-quotes it otherwise.
func shellQuote(value string) string {
	safe := value != ""
	for _, r := range value {
		switch {
		case r >= 'a' && r <= 'z', r >= 'A' && r <= 'Z', r >= '0' && r <= '9':
		case r == '.', r == '_', r == '-', r == '/', r == ':':
		default:
			safe = false
		}
		if !safe {
			break
		}
	}
	if safe {
		return value
	}
	return "'" + strings.ReplaceAll(value, "'", `'\''`) + "'"
}

// renderDeleteReport prints the outcome per memory: deleted with the reason in
// the interface language, its effects, and its physical cleanup; not deleted
// with the notice that the earlier deletions are not undone. Incomplete
// cleanup explains that the logical data is gone and that status --cleanup
// retries it.
func (u *ui) renderDeleteReport(deleted []app.DeleteResult, notDeleted []domain.ID) {
	if len(deleted) > 0 {
		u.raw(u.text("delete_deleted_heading") + ":")
		for _, result := range deleted {
			u.kv(u.text("label_memory_id"), string(result.MemoryID))
			u.kv(u.text("label_delete_reason"), terminal.DeleteReasonText(u.lang, string(result.ReasonCode))+" ("+string(result.ReasonCode)+")")
			for _, effect := range result.Effects {
				u.kv(u.text("delete_effect_heading"), terminal.Neutralize(string(effect.MemoryID)))
				u.raw("  " + u.effectText(effect.Effect))
			}
			u.kv(u.text("label_physical_cleanup"), u.cleanupText(result.PhysicalCleanup))
			if result.PhysicalCleanup != port.PhysicalCleanupComplete {
				u.raw(u.text("delete_cleanup_pending"))
			}
		}
	}
	if len(notDeleted) > 0 {
		u.raw(u.text("delete_not_deleted_heading") + ":")
		for _, id := range notDeleted {
			u.kv(u.text("label_memory_id"), string(id))
		}
		if len(deleted) > 0 {
			u.raw(u.text("delete_partial_notice"))
		}
	}
}

// cleanupText translates the physical cleanup outcome.
func (u *ui) cleanupText(result port.PhysicalCleanupResult) string {
	if result == port.PhysicalCleanupComplete {
		return u.text("cleanup_complete")
	}
	return u.text("cleanup_incomplete")
}

// runStatusCleanup runs status with cleanup: it retries the pending physical
// cleanup, prints whether it completed and returns 0 or 1.
func (u *ui) runStatusCleanup(ctx context.Context, client *app.TrustedClientEntry, opts options) int {
	// An agent never runs the physical cleanup: the same forbidden code the
	// core answers on cleanup, before any validation (§14, D-E5-14).
	if opts.actorKind == "agent" {
		return u.fail(domain.NewError(domain.CodeForbidden, "cleanup", nil))
	}
	// status --cleanup does not mix with the options of the path status.
	if strings.TrimSpace(opts.path) != "" || opts.confirm || strings.TrimSpace(opts.projectID) != "" || strings.TrimSpace(opts.matchToken) != "" {
		return u.fail(domain.NewError(domain.CodeInvalidInput, "cleanup", nil))
	}
	actor := u.personActor(opts)
	res, err := client.Status(ctx, app.StatusRequest{
		Actor:          actor,
		Cleanup:        true,
		IdempotencyKey: u.idempotencyKey(opts, "status.cleanup"),
	})
	if err != nil {
		return u.fail(err)
	}
	u.raw(u.text("status_cleanup_heading") + ": " + u.cleanupText(res.Cleanup))
	if res.Cleanup != port.PhysicalCleanupComplete {
		return 1
	}
	return 0
}

// isSuccessionCase reports whether a pending case is a succession case opened
// by a deletion.
func isSuccessionCase(open app.PendingCase) bool {
	return open.Kind == domain.CaseKindSuccession
}

// errVersionConflict reports whether err is the core's version_conflict.
func errVersionConflict(err error) bool {
	var typed *domain.Error
	return errors.As(err, &typed) && typed.Code == domain.CodeVersionConflict
}
