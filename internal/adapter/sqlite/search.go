package sqlite

import (
	"context"
	"database/sql"
	"fmt"
	"strings"
	"unicode"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// --- SearchRepository ---

// inForceCondition is the single "in force" predicate of §10, §11 and §12 at a
// query instant: the validity interval contains the instant, and a replaced
// memory is in force while its closed valid_until is after that instant. A
// superseded row with NULL valid_until never is.
func inForceCondition(alias string) string {
	return "(" + alias + ".valid_from <= ? AND (" + alias + ".valid_until IS NULL OR " +
		alias + ".valid_until > ?) AND (" + alias + ".status <> 'superseded' OR " +
		alias + ".valid_until IS NOT NULL))"
}

// ExactDuplicate implements the exact-duplicate lookup of §11 (S1). The
// comparison is over the normalised content of the current version, and the
// row must be valid at the query instant: not superseded, not expired, not a
// pending or rejected proposal. A project lookup sees the memories of the
// same project and the global ones; a global lookup sees the global ones
// only. A query with ExcludeMemoryID keeps that memory out of the answer, so
// an update never matches its own still-current version. It never reads, let
// alone returns, a memory of another project.
func (t *msTx) ExactDuplicate(ctx context.Context, query port.DuplicateQuery) (domain.ID, bool, error) {
	ids, err := t.ExactDuplicates(ctx, query)
	if err != nil || len(ids) == 0 {
		return "", false, err
	}
	return ids[0], true, nil
}

// ExactDuplicates returns every currently valid exact duplicate of the query
// ordered by memory id. It is the single implementation of the criterion
// ExactDuplicate applies, so both lookups can never diverge (§11, §13).
func (t *msTx) ExactDuplicates(ctx context.Context, query port.DuplicateQuery) ([]domain.ID, error) {
	if !query.Scope.Valid() {
		return nil, domain.NewError(domain.CodeInvalidInput, "scope", nil)
	}
	if query.MemoryType != "" && !query.MemoryType.Valid() {
		return nil, domain.NewError(domain.CodeInvalidInput, "memory_type", nil)
	}
	if query.Scope == domain.ScopeProject && query.ProjectID.IsEmpty() {
		return nil, domain.NewError(domain.CodeInvalidInput, "project_id", nil)
	}
	if query.At.IsZero() {
		return nil, domain.NewError(domain.CodeInvalidInput, "at", nil)
	}
	at, err := formatTime(query.At, "at")
	if err != nil {
		return nil, err
	}
	normalized := domain.NormalizeContent(query.Content)
	if normalized == "" {
		return make([]domain.ID, 0), nil
	}

	where := []string{
		"m.current_version = v.version_number",
		"v.normalized_content = ?",
		"COALESCE(m.memory_type, '') = ?",
		"m.scope = ?",
		"COALESCE(m.scope_component, '') = ?",
		inForceCondition("m"),
		"m.proposal_state <> 'pending_approval'",
		"m.proposal_state <> 'rejected'",
	}
	args := []any{
		normalized,
		string(query.MemoryType),
		string(query.Scope),
		query.ScopeComponent,
		at, at,
	}
	if !query.ExcludeMemoryID.IsEmpty() {
		// The memory being updated is never its own duplicate (§11, §13).
		where = append(where, "m.id <> ?")
		args = append(args, string(query.ExcludeMemoryID))
	}
	if query.Scope == domain.ScopeProject {
		// The same scope condition already excludes another project's memory;
		// the project id narrows the project-scoped rows to this project. A
		// global row matches only a global lookup, so the two global memories
		// compare against each other and never against a project's.
		where = append(where, "m.project_id = ?")
		args = append(args, string(query.ProjectID))
	}
	rows, err := t.query(ctx, `SELECT m.id FROM memories m
		JOIN memory_versions v ON v.memory_id = m.id
		WHERE `+strings.Join(where, " AND ")+`
		ORDER BY m.id ASC`, args...)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]domain.ID, 0)
	for rows.Next() {
		var id string
		if err := rows.Scan(&id); err != nil {
			return nil, fmt.Errorf("sqlite: scan exact duplicate: %w", err)
		}
		out = append(out, domain.ID(id))
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("sqlite: find exact duplicate: %w", err)
	}
	return out, nil
}

// TopicMatches returns the memories valid at the query instant that share the
// normalised topic_key of the query: those of the same project plus the
// global ones (§11.1). Another project is never visible, and a memory with no
// topic key never matches.
func (t *msTx) TopicMatches(ctx context.Context, query port.TopicQuery) ([]port.BriefEntry, error) {
	if query.At.IsZero() {
		return nil, domain.NewError(domain.CodeInvalidInput, "at", nil)
	}
	at, err := formatTime(query.At, "at")
	if err != nil {
		return nil, err
	}
	if err := domain.ValidateTopicKeyFilter(query.TopicKey); err != nil {
		return nil, err
	}
	topicKey := domain.NormalizeTopicKey(query.TopicKey)
	if topicKey == "" {
		return make([]port.BriefEntry, 0), nil
	}

	filter := textFilter{from: briefFromPlain}
	filter.where = append(filter.where,
		"m.topic_key = ?",
		inForceCondition("m"),
		"m.proposal_state <> 'pending_approval'",
		"m.proposal_state <> 'rejected'",
	)
	filter.args = append(filter.args, topicKey, at, at)
	if query.ProjectID.IsEmpty() {
		filter.where = append(filter.where, "m.scope = 'global'")
	} else {
		filter.where = append(filter.where, "(m.project_id = ? OR m.scope = 'global')")
		filter.args = append(filter.args, string(query.ProjectID))
	}
	return t.listBriefEntries(ctx, filter, ` ORDER BY m.id ASC`)
}

// SearchText runs the full-text search of §12 with the filters applied before
// ordering: the query matches any of its terms (OR). The query is turned into
// a safe full-text expression, so a raw query holding quotes or FTS syntax
// never breaks the statement.
func (t *msTx) SearchText(ctx context.Context, query port.TextQuery) ([]port.BriefEntry, error) {
	return t.searchText(ctx, query, false, " OR ")
}

// SimilarCandidates returns the similar memories of §11: the same text lookup
// restricted to the memories of the same project or global, currently valid,
// and never a pending or rejected proposal. It keeps the conjunction of every
// term so a long text does not report nearly any memory as similar (§11). It
// never merges or writes.
func (t *msTx) SimilarCandidates(ctx context.Context, query port.TextQuery) ([]port.BriefEntry, error) {
	query.IncludeProposals = false
	return t.searchText(ctx, query, true, " ")
}

// textFilter is the accumulated filter of a brief-entry query. Every condition
// it holds applies before the ORDER BY, so ranking never resurrects a row the
// filters excluded (§12).
type textFilter struct {
	from  string
	where []string
	args  []any
	limit int
	// asOf marks a query run under an explicit as_of instant: a replaced
	// memory returned then is labelled superseded instead of
	// scheduled_replacement (§10, §12).
	asOf bool
}

// matchCondition adds the full-text match over the index row. FTS5 requires
// the match to name the table, so the condition is `memory_search MATCH ?`.
func (f *textFilter) matchCondition(match string) {
	f.where = append(f.where, "memory_search MATCH ?")
	f.args = append(f.args, match)
}

func (t *msTx) searchText(ctx context.Context, query port.TextQuery, candidates bool, joiner string) ([]port.BriefEntry, error) {
	if strings.TrimSpace(query.Text) == "" {
		return nil, domain.NewError(domain.CodeInvalidInput, "query", nil)
	}
	scopeFilter := query.ScopeFilter
	if scopeFilter == "" {
		scopeFilter = port.ScopeFilterBoth
	}
	if !scopeFilter.Valid() {
		return nil, domain.NewError(domain.CodeInvalidInput, "scope_filter", nil)
	}
	if query.Limit < 0 {
		return nil, domain.NewError(domain.CodeInvalidInput, "limit", nil)
	}
	if query.At.IsZero() {
		return nil, domain.NewError(domain.CodeInvalidInput, "at", nil)
	}
	for _, status := range query.StatusFilter {
		if !status.Valid() {
			return nil, domain.NewError(domain.CodeInvalidInput, "status_filter", nil)
		}
	}
	instant := query.At
	if query.AsOf != nil {
		instant = *query.AsOf
	}
	at, err := formatTime(instant, "at")
	if err != nil {
		return nil, err
	}
	match := buildFTSExpression(query.Text, joiner)
	if match == "" {
		return make([]port.BriefEntry, 0), nil
	}

	filter := textFilter{from: briefFromSearch, limit: query.Limit, asOf: query.AsOf != nil}
	filter.matchCondition(match)
	// §10, §12: with as_of any memory whose validity contains that instant is
	// returned (a replaced one labelled superseded). Without as_of, the one
	// in-force predicate applies: a replaced memory is in force while its
	// closed valid_until is after the instant, which covers the scheduled
	// window, where the default search returns it labelled
	// scheduled_replacement. A superseded row with NULL valid_until stays out.
	if query.AsOf != nil {
		filter.where = append(filter.where,
			"m.valid_from <= ?",
			"(m.valid_until IS NULL OR m.valid_until > ?)",
		)
	} else {
		filter.where = append(filter.where, inForceCondition("m"))
	}
	filter.args = append(filter.args, at, at)

	switch scopeFilter {
	case port.ScopeFilterProject:
		filter.where = append(filter.where, "m.scope = 'project' AND m.project_id = ?")
		filter.args = append(filter.args, string(query.ProjectID))
	case port.ScopeFilterGlobal:
		filter.where = append(filter.where, "m.scope = 'global'")
	case port.ScopeFilterBoth:
		filter.where = append(filter.where, "(m.scope = 'global' OR m.project_id = ?)")
		filter.args = append(filter.args, string(query.ProjectID))
	}
	if len(query.StatusFilter) > 0 {
		placeholders := make([]string, 0, len(query.StatusFilter))
		for _, status := range query.StatusFilter {
			placeholders = append(placeholders, "?")
			filter.args = append(filter.args, string(status))
		}
		filter.where = append(filter.where, "m.status IN ("+strings.Join(placeholders, ", ")+")")
	}
	if err := domain.ValidateTopicKeyFilter(query.TopicKey); err != nil {
		return nil, err
	}
	if topicKey := domain.NormalizeTopicKey(query.TopicKey); topicKey != "" {
		filter.where = append(filter.where, "m.topic_key = ?")
		filter.args = append(filter.args, topicKey)
	}
	// A pending or rejected proposal is excluded unless the caller asked for
	// proposals; similar candidates never include one (§11, §12).
	if candidates || !query.IncludeProposals {
		filter.where = append(filter.where,
			"m.proposal_state <> 'pending_approval'",
			"m.proposal_state <> 'rejected'",
		)
	}
	return t.listBriefEntries(ctx, filter, ` ORDER BY bm25(memory_search), m.id ASC`)
}

// briefFromSearch is the FROM clause of a text query: the full-text index row
// of the current version of each memory, so MATCH and bm25 apply to it.
const briefFromSearch = `FROM memory_search
	JOIN memories m ON m.id = memory_search.memory_id
	JOIN memory_versions v ON v.memory_id = memory_search.memory_id
		AND v.version_number = memory_search.version_number
		AND m.current_version = memory_search.version_number`

// briefFromPlain is the FROM clause of a query driven by a column filter (a
// topic key) rather than by the text index: the current version of each
// memory, without touching the full-text table.
const briefFromPlain = `FROM memories m
	JOIN memory_versions v ON v.memory_id = m.id AND v.version_number = m.current_version`

// listBriefEntries runs a brief-entry query: the WHERE clause holds the
// full-text match condition plus every filter, so no filter is applied after
// ranking.
func (t *msTx) listBriefEntries(ctx context.Context, filter textFilter, order string) ([]port.BriefEntry, error) {
	// The brief index reports the effective provenance level of the current
	// version (§5): a confirmation of the user on that exact version raises it
	// to selected without ever rewriting the stored origin level.
	query := `SELECT m.id, COALESCE(m.project_id, ''), m.scope,
		COALESCE(v.retrieval_cue, ''), COALESCE(m.memory_type, ''), COALESCE(m.topic_key, ''),
		m.status, CASE WHEN v.provenance_level = 'selected' OR EXISTS (
			SELECT 1 FROM user_confirmations uc
			WHERE uc.memory_id = m.id AND uc.memory_version = v.version_number
				AND (uc.action IN ('approve_decision', 'approve_memory', 'approve_change')
					OR (uc.action = 'confirm_global' AND v.provenance_level <> 'cited'))
		) THEN 'selected' ELSE v.provenance_level END,
		m.decision_confirmation, m.proposal_state,
		COALESCE(m.proposal_for_memory_id, ''),
		EXISTS (
			SELECT 1 FROM pending_cases pc
			WHERE pc.memory_id = m.id AND pc.status = 'open' AND pc.kind = 'approval'
				AND pc.cause_code IN ('confirmed_decision_change', 'global_scope', 'voluntary_proposal')
		),
		m.valid_from, m.valid_until,
		(m.status = 'superseded' AND EXISTS (
			SELECT 1 FROM relations r
			WHERE r.relation_type = 'supersedes' AND r.to_memory_id = m.id
		)) ` +
		filter.from + `
		WHERE ` + strings.Join(filter.where, " AND ") + order
	if filter.limit > 0 {
		query += fmt.Sprintf(" LIMIT %d", filter.limit)
	}
	rows, err := t.query(ctx, query, filter.args...)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]port.BriefEntry, 0)
	for rows.Next() {
		var (
			entry                        port.BriefEntry
			id, projectID, scope         string
			cue, memoryType, topicKey    string
			status, provenance, decision string
			proposalState, proposalForID string
			pendingProposal              bool
			validFrom                    string
			validUntil                   sql.NullString
			replaced                     bool
		)
		if err := rows.Scan(&id, &projectID, &scope, &cue, &memoryType, &topicKey,
			&status, &provenance, &decision, &proposalState, &proposalForID, &pendingProposal,
			&validFrom, &validUntil, &replaced); err != nil {
			return nil, fmt.Errorf("sqlite: scan brief entry: %w", err)
		}
		from, err := parseTime(validFrom)
		if err != nil {
			return nil, err
		}
		entry = port.BriefEntry{
			MemoryID:             domain.ID(id),
			ProjectID:            domain.ID(projectID),
			Scope:                domain.Scope(scope),
			RetrievalCue:         cue,
			MemoryType:           domain.MemoryType(memoryType),
			TopicKey:             topicKey,
			Status:               domain.Status(status),
			ProvenanceLevel:      domain.ProvenanceLevel(provenance),
			DecisionConfirmation: domain.DecisionConfirmation(decision),
			ProposalState:        domain.ProposalState(proposalState),
			ProposalForMemoryID:  domain.ID(proposalForID),
			PendingProposal:      pendingProposal,
			ValidFrom:            from,
		}
		// §10, §12: the replacement label is derived from stored relations and
		// validity: superseded when the memory is replaced (listed under as_of
		// inside its validity), scheduled_replacement while its replacement
		// starts in the future.
		if replaced {
			if filter.asOf {
				entry.ReplacementLabel = domain.ReplacementSuperseded
			} else {
				entry.ReplacementLabel = domain.ReplacementScheduled
			}
		}
		if validUntil.Valid {
			until, err := parseTime(validUntil.String)
			if err != nil {
				return nil, err
			}
			entry.ValidUntil = &until
		}
		out = append(out, entry)
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("sqlite: list brief entries: %w", err)
	}
	return out, nil
}

// buildFTSExpression turns the raw query of a client into a safe FTS5 match
// expression: every token of the query is quoted individually and the quoted
// tokens are joined by joiner. With " OR " FTS5 reads a disjunction, so a
// memory matching any of the terms is returned (§12, search); with " " it
// reads an implicit conjunction, so every token is required (§11, similar
// candidates). Tokens match in any order and wherever they appear, so
// `db.QueryRowContext` becomes "db" OR "queryrowcontext" and matches the
// tokens the tokenizer stores. Quotes, `OR`, `NOT` or column syntax in the
// query are read as text instead of FTS syntax (D-E2-8b, D-E2-12).
func buildFTSExpression(raw, joiner string) string {
	tokens := ftsTokens(raw)
	if len(tokens) == 0 {
		return ""
	}
	quoted := make([]string, 0, len(tokens))
	for _, token := range tokens {
		quoted = append(quoted, `"`+token+`"`)
	}
	return strings.Join(quoted, joiner)
}

// ftsTokens splits the raw query the way the unicode61 tokenizer does and
// keeps combining marks, so an accented query still matches the stored text
// whatever form the accents were typed in.
func ftsTokens(raw string) []string {
	var tokens []string
	var current strings.Builder
	flush := func() {
		if current.Len() == 0 {
			return
		}
		tokens = append(tokens, current.String())
		current.Reset()
	}
	for _, r := range raw {
		if unicode.IsLetter(r) || unicode.IsDigit(r) || r == '_' || unicode.Is(unicode.Mn, r) {
			current.WriteRune(r)
			continue
		}
		flush()
	}
	flush()
	return tokens
}
