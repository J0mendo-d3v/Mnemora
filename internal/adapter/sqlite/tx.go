package sqlite

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// layoutUTC is the only stored timestamp layout: UTC ISO-8601 with a fixed
// width of 30 characters and nanosecond precision, so SQLite text order is
// time order. A value that cannot be represented (out of the four-digit year
// range) is rejected rather than silently truncated.
const layoutUTC = "2006-01-02T15:04:05.000000000Z"

// formatTime formats t in UTC and names the field when the year is outside
// the four-digit range the fixed layout can carry.
func formatTime(t time.Time, field string) (string, error) {
	utc := t.UTC()
	if utc.Year() < 0 || utc.Year() > 9999 {
		return "", domain.NewError(domain.CodeInvalidInput, field, nil)
	}
	return utc.Format(layoutUTC), nil
}

// parseTime reads a stored timestamp. The error never echoes the stored text:
// a broken row must not leak its content through an error message.
func parseTime(value string) (time.Time, error) {
	parsed, err := time.Parse(layoutUTC, value)
	if err != nil {
		return time.Time{}, fmt.Errorf("sqlite: stored timestamp is malformed")
	}
	return parsed.UTC(), nil
}

func nullableID(id domain.ID) any {
	if id.IsEmpty() {
		return nil
	}
	return string(id)
}

func idFromNullable(value sql.NullString) domain.ID {
	if !value.Valid {
		return ""
	}
	return domain.ID(value.String)
}

func nullableString(value string) any {
	if value == "" {
		return nil
	}
	return value
}

func stringFromNullable(value sql.NullString) string {
	if !value.Valid {
		return ""
	}
	return value.String
}

func nullableTime(value *time.Time, field string) (any, error) {
	if value == nil {
		return nil, nil
	}
	return formatTime(*value, field)
}

// exec runs a statement on the transaction, refusing a finished transaction.
func (t *msTx) exec(ctx context.Context, query string, args ...any) (sql.Result, error) {
	tx, err := t.begin()
	if err != nil {
		return nil, err
	}
	result, err := tx.ExecContext(ctx, query, args...)
	if err != nil {
		return nil, t.mapError(err)
	}
	return result, nil
}

func (t *msTx) query(ctx context.Context, query string, args ...any) (*sql.Rows, error) {
	tx, err := t.begin()
	if err != nil {
		return nil, err
	}
	rows, err := tx.QueryContext(ctx, query, args...)
	if err != nil {
		return nil, t.mapError(err)
	}
	return rows, nil
}

// mapError translates a SQLite constraint failure into the typed error the
// port promises, and wraps anything else with context. A message never carries
// stored content: only the table, the rule and the column.
func (t *msTx) mapError(err error) error {
	failure, ok := classifyConstraint(err)
	if !ok {
		return fmt.Errorf("sqlite: statement: %w", err)
	}
	return constraintError(failure)
}

// --- MemoryRepository ---

const memoryColumns = `id, version, project_id, origin_project_id, scope, scope_component,
	worktree_path, memory_type, status, current_version, topic_key, authority,
	decision_confirmation, proposal_state, proposal_for_memory_id, proposal_for_version,
	valid_from, valid_until, updated_at`

func (t *msTx) CurrentMemory(ctx context.Context, memoryID domain.ID) (port.MemoryRecord, error) {
	rows, err := t.query(ctx, `SELECT `+memoryColumns+` FROM memories WHERE id = ?`, string(memoryID))
	if err != nil {
		return port.MemoryRecord{}, err
	}
	defer rows.Close()
	if !rows.Next() {
		if err := rows.Err(); err != nil {
			return port.MemoryRecord{}, fmt.Errorf("sqlite: read memory: %w", err)
		}
		return port.MemoryRecord{}, domain.NewError(domain.CodeNotFound, "memory_id", nil)
	}
	record, err := scanMemory(rows)
	if err != nil {
		return port.MemoryRecord{}, err
	}
	return record, nil
}

type rowScanner interface {
	Scan(dest ...any) error
}

func scanMemory(row rowScanner) (port.MemoryRecord, error) {
	var (
		record                                 port.MemoryRecord
		id, scope, status, author              string
		projectID, originProjectID             sql.NullString
		scopeComponent, worktreePath, topicKey sql.NullString
		memoryType                             sql.NullString
		decisionConfirmation, proposalState    string
		proposalForMemoryID                    sql.NullString
		proposalForVersion                     sql.NullInt64
		validFrom, updatedAt                   string
		validUntil                             sql.NullString
		version, currentVersion                int
	)
	if err := row.Scan(
		&id, &version, &projectID, &originProjectID, &scope, &scopeComponent,
		&worktreePath, &memoryType, &status, &currentVersion, &topicKey, &author,
		&decisionConfirmation, &proposalState, &proposalForMemoryID, &proposalForVersion,
		&validFrom, &validUntil, &updatedAt,
	); err != nil {
		return port.MemoryRecord{}, err
	}
	record.ID = domain.ID(id)
	record.Version = version
	record.ProjectID = idFromNullable(projectID)
	record.OriginProjectID = idFromNullable(originProjectID)
	record.Scope = domain.Scope(scope)
	record.ScopeComponent = stringFromNullable(scopeComponent)
	record.WorktreePath = stringFromNullable(worktreePath)
	record.MemoryType = domain.MemoryType(stringFromNullable(memoryType))
	record.Status = domain.Status(status)
	record.CurrentVersion = currentVersion
	record.TopicKey = stringFromNullable(topicKey)
	record.Authority = domain.Authority(author)
	record.DecisionConfirmation = domain.DecisionConfirmation(decisionConfirmation)
	record.ProposalState = domain.ProposalState(proposalState)
	record.ProposalForMemoryID = idFromNullable(proposalForMemoryID)
	if proposalForVersion.Valid {
		record.ProposalForVersion = int(proposalForVersion.Int64)
	}
	parsedFrom, err := parseTime(validFrom)
	if err != nil {
		return port.MemoryRecord{}, err
	}
	record.ValidFrom = parsedFrom
	if validUntil.Valid {
		parsedUntil, err := parseTime(validUntil.String)
		if err != nil {
			return port.MemoryRecord{}, err
		}
		record.ValidUntil = &parsedUntil
	}
	parsedUpdated, err := parseTime(updatedAt)
	if err != nil {
		return port.MemoryRecord{}, err
	}
	record.UpdatedAt = parsedUpdated
	return record, nil
}

func (t *msTx) PutMemory(ctx context.Context, record port.MemoryRecord) error {
	if err := validateMemoryRecord(record); err != nil {
		return err
	}
	validFrom, err := formatTime(record.ValidFrom, "valid_from")
	if err != nil {
		return err
	}
	validUntil, err := nullableTime(record.ValidUntil, "valid_until")
	if err != nil {
		return err
	}
	updatedAt, err := formatTime(record.UpdatedAt, "updated_at")
	if err != nil {
		return err
	}
	version := record.Version
	if version == 0 {
		version = 1
	}
	proposal, err := proposalColumns(record)
	if err != nil {
		return err
	}
	_, err = t.exec(ctx, `INSERT INTO memories (`+memoryColumns+`)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
		string(record.ID), version, nullableID(record.ProjectID), nullableID(record.OriginProjectID),
		string(record.Scope), nullableString(record.ScopeComponent), nullableString(record.WorktreePath),
		nullableString(string(record.MemoryType)), string(record.Status), record.CurrentVersion,
		nullableString(domain.NormalizeTopicKey(record.TopicKey)), string(record.Authority), string(record.DecisionConfirmation),
		proposal.state, proposal.forMemoryID, proposal.forVersion,
		validFrom, validUntil, updatedAt)
	if err != nil {
		return err
	}
	return nil
}

func (t *msTx) UpdateMemory(ctx context.Context, record port.MemoryRecord) error {
	if err := validateMemoryRecord(record); err != nil {
		return err
	}
	validFrom, err := formatTime(record.ValidFrom, "valid_from")
	if err != nil {
		return err
	}
	validUntil, err := nullableTime(record.ValidUntil, "valid_until")
	if err != nil {
		return err
	}
	updatedAt, err := formatTime(record.UpdatedAt, "updated_at")
	if err != nil {
		return err
	}
	version := record.Version
	if version == 0 {
		version = 1
	}
	proposal, err := proposalColumns(record)
	if err != nil {
		return err
	}
	// The store never lowers the record version the caller carries forward.
	result, err := t.exec(ctx, `UPDATE memories SET
		version = MAX(version, ?), project_id = ?, origin_project_id = ?, scope = ?, scope_component = ?,
		worktree_path = ?, memory_type = ?, status = ?, current_version = ?, topic_key = ?,
		authority = ?, decision_confirmation = ?,
		proposal_state = ?, proposal_for_memory_id = ?, proposal_for_version = ?,
		valid_from = ?, valid_until = ?, updated_at = ?
		WHERE id = ?`,
		version, nullableID(record.ProjectID), nullableID(record.OriginProjectID),
		string(record.Scope), nullableString(record.ScopeComponent), nullableString(record.WorktreePath),
		nullableString(string(record.MemoryType)), string(record.Status), record.CurrentVersion,
		nullableString(domain.NormalizeTopicKey(record.TopicKey)), string(record.Authority), string(record.DecisionConfirmation),
		proposal.state, proposal.forMemoryID, proposal.forVersion,
		validFrom, validUntil, updatedAt, string(record.ID))
	if err != nil {
		return err
	}
	affected, err := result.RowsAffected()
	if err != nil {
		return fmt.Errorf("sqlite: update memory rows: %w", err)
	}
	if affected == 0 {
		return domain.NewError(domain.CodeNotFound, "memory_id", nil)
	}
	return nil
}

// ListCurationMemories returns the ids of the memories mechanical curation
// covers (§13), ordered by id: every memory, the memories of one project plus
// the global ones, or only the global memories (§13, D-E6-3). It only reads.
func (t *msTx) ListCurationMemories(ctx context.Context, projectID domain.ID, globalsOnly bool) ([]domain.ID, error) {
	query := `SELECT id FROM memories`
	var args []any
	switch {
	case globalsOnly:
		query += ` WHERE scope = 'global'`
	case !projectID.IsEmpty():
		query += ` WHERE project_id = ? OR scope = 'global'`
		args = append(args, string(projectID))
	}
	query += ` ORDER BY id ASC`
	rows, err := t.query(ctx, query, args...)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]domain.ID, 0)
	for rows.Next() {
		var id string
		if err := rows.Scan(&id); err != nil {
			return nil, fmt.Errorf("sqlite: scan curation memory: %w", err)
		}
		out = append(out, domain.ID(id))
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("sqlite: list curation memories: %w", err)
	}
	return out, nil
}

func validateMemoryRecord(record port.MemoryRecord) error {
	if record.ID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "id", nil)
	}
	if record.Version < 0 {
		return domain.NewError(domain.CodeInvalidInput, "version", nil)
	}
	if !record.Scope.Valid() {
		return domain.NewError(domain.CodeInvalidInput, "scope", nil)
	}
	if !record.Status.Valid() {
		return domain.NewError(domain.CodeInvalidInput, "status", nil)
	}
	if record.MemoryType != "" && !record.MemoryType.Valid() {
		return domain.NewError(domain.CodeInvalidInput, "memory_type", nil)
	}
	if record.CurrentVersion < 1 {
		return domain.NewError(domain.CodeInvalidInput, "current_version", nil)
	}
	if record.Scope == domain.ScopeProject && record.ProjectID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "project_id", nil)
	}
	if record.Scope == domain.ScopeGlobal && !record.ProjectID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "project_id", nil)
	}
	switch record.Authority {
	case domain.AuthorityUserConfirmed, domain.AuthorityUserCited, domain.AuthorityAgentDeclared:
	default:
		return domain.NewError(domain.CodeInvalidInput, "authority", nil)
	}
	if !record.DecisionConfirmation.Valid() {
		return domain.NewError(domain.CodeInvalidInput, "decision_confirmation", nil)
	}
	if record.ProposalState != "" && !record.ProposalState.Valid() {
		return domain.NewError(domain.CodeInvalidInput, "proposal_state", nil)
	}
	if record.ValidFrom.IsZero() {
		return domain.NewError(domain.CodeInvalidInput, "valid_from", nil)
	}
	if record.ValidUntil != nil && !record.ValidUntil.After(record.ValidFrom) {
		return domain.NewError(domain.CodeInvalidInput, "valid_until", nil)
	}
	if record.UpdatedAt.IsZero() {
		return domain.NewError(domain.CodeInvalidInput, "updated_at", nil)
	}
	return nil
}

// proposalValues holds the §5 proposal columns of a memories row. A record
// whose ProposalState is empty is an ordinary memory; a proposal carries both
// the memory it proposes to replace and that memory's version, so the pair
// rule of the schema holds before the write reaches SQLite.
type proposalValues struct {
	state       string
	forMemoryID any
	forVersion  any
}

func proposalColumns(record port.MemoryRecord) (proposalValues, error) {
	state := record.ProposalState
	if state == "" {
		state = domain.ProposalNone
	}
	if !state.Valid() {
		return proposalValues{}, domain.NewError(domain.CodeInvalidInput, "proposal_state", nil)
	}
	if state == domain.ProposalNone {
		if !record.ProposalForMemoryID.IsEmpty() || record.ProposalForVersion != 0 {
			return proposalValues{}, domain.NewError(domain.CodeInvalidInput, "proposal_for_memory_id", nil)
		}
		return proposalValues{state: string(state)}, nil
	}
	if record.ProposalForMemoryID.IsEmpty() {
		return proposalValues{}, domain.NewError(domain.CodeInvalidInput, "proposal_for_memory_id", nil)
	}
	if record.ProposalForVersion < 1 {
		return proposalValues{}, domain.NewError(domain.CodeInvalidInput, "proposal_for_version", nil)
	}
	return proposalValues{
		state:       string(state),
		forMemoryID: string(record.ProposalForMemoryID),
		forVersion:  record.ProposalForVersion,
	}, nil
}

// --- VersionRepository ---

const versionColumns = `id, version, actor_kind, person_id, agent_id, device_id, created_at,
	memory_id, version_number, content, source, memory_type, scope_component, topic_key,
	provenance_level, epistemic_status, retrieval_cue, relevance, confidence,
	valid_from, valid_until, dirty, "commit"`

func (t *msTx) CurrentVersion(ctx context.Context, memoryID domain.ID) (domain.MemoryVersion, error) {
	var current int
	rows, err := t.query(ctx, `SELECT current_version FROM memories WHERE id = ?`, string(memoryID))
	if err != nil {
		return domain.MemoryVersion{}, err
	}
	if !rows.Next() {
		rows.Close()
		if err := rows.Err(); err != nil {
			return domain.MemoryVersion{}, fmt.Errorf("sqlite: read current_version: %w", err)
		}
		return domain.MemoryVersion{}, domain.NewError(domain.CodeNotFound, "memory_id", nil)
	}
	if err := rows.Scan(&current); err != nil {
		rows.Close()
		return domain.MemoryVersion{}, fmt.Errorf("sqlite: scan current_version: %w", err)
	}
	rows.Close()
	return t.Version(ctx, memoryID, current)
}

func (t *msTx) Version(ctx context.Context, memoryID domain.ID, versionNumber int) (domain.MemoryVersion, error) {
	rows, err := t.query(ctx, `SELECT `+versionColumns+` FROM memory_versions
		WHERE memory_id = ? AND version_number = ?`, string(memoryID), versionNumber)
	if err != nil {
		return domain.MemoryVersion{}, err
	}
	defer rows.Close()
	if !rows.Next() {
		if err := rows.Err(); err != nil {
			return domain.MemoryVersion{}, fmt.Errorf("sqlite: read version: %w", err)
		}
		return domain.MemoryVersion{}, domain.NewError(domain.CodeNotFound, "version_number", nil)
	}
	version, err := scanVersion(rows)
	if err != nil {
		return domain.MemoryVersion{}, err
	}
	return version, nil
}

func (t *msTx) Versions(ctx context.Context, memoryID domain.ID) ([]domain.MemoryVersion, error) {
	rows, err := t.query(ctx, `SELECT `+versionColumns+` FROM memory_versions
		WHERE memory_id = ? ORDER BY version_number ASC`, string(memoryID))
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]domain.MemoryVersion, 0)
	for rows.Next() {
		version, err := scanVersion(rows)
		if err != nil {
			return nil, err
		}
		out = append(out, version)
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("sqlite: list versions: %w", err)
	}
	return out, nil
}

func scanVersion(row rowScanner) (domain.MemoryVersion, error) {
	var (
		id, memoryID, content, source, provenance string
		actorKind, deviceID, createdAt, validFrom string
		personID, agentID                         sql.NullString
		validUntil                                sql.NullString
		memoryType, epistemicStatus               sql.NullString
		scopeComponent, topicKey                  sql.NullString
		retrievalCue, relevance, confidence       sql.NullString
		dirty                                     sql.NullInt64
		commit                                    sql.NullString
		version, versionNumber                    int
	)
	if err := row.Scan(
		&id, &version, &actorKind, &personID, &agentID, &deviceID, &createdAt,
		&memoryID, &versionNumber, &content, &source, &memoryType, &scopeComponent, &topicKey,
		&provenance, &epistemicStatus, &retrievalCue, &relevance, &confidence,
		&validFrom, &validUntil, &dirty, &commit,
	); err != nil {
		return domain.MemoryVersion{}, err
	}
	created, err := parseTime(createdAt)
	if err != nil {
		return domain.MemoryVersion{}, err
	}
	from, err := parseTime(validFrom)
	if err != nil {
		return domain.MemoryVersion{}, err
	}
	var until *time.Time
	if validUntil.Valid {
		parsed, err := parseTime(validUntil.String)
		if err != nil {
			return domain.MemoryVersion{}, err
		}
		until = &parsed
	}
	var confidencePtr *domain.Confidence
	if confidence.Valid && confidence.String != "" {
		c := domain.Confidence(confidence.String)
		confidencePtr = &c
	}
	var dirtyPtr *bool
	if dirty.Valid {
		value := dirty.Int64 != 0
		dirtyPtr = &value
	}
	actor := domain.Actor{
		Kind:     domain.ActorKind(actorKind),
		PersonID: idFromNullable(personID),
		AgentID:  idFromNullable(agentID),
		DeviceID: domain.ID(deviceID),
	}
	in := domain.VersionInput{
		ID:              domain.ID(id),
		Version:         version,
		Actor:           actor,
		CreatedAt:       created,
		MemoryID:        domain.ID(memoryID),
		VersionNumber:   versionNumber,
		Content:         content,
		Source:          source,
		MemoryType:      domain.MemoryType(memoryType.String),
		ScopeComponent:  scopeComponent.String,
		TopicKey:        topicKey.String,
		ProvenanceLevel: domain.ProvenanceLevel(provenance),
		EpistemicStatus: domain.EpistemicStatus(epistemicStatus.String),
		RetrievalCue:    retrievalCue.String,
		Relevance:       relevance.String,
		Confidence:      confidencePtr,
		ValidFrom:       from,
		ValidUntil:      until,
		Dirty:           dirtyPtr,
		Commit:          stringFromNullable(commit),
	}
	versionValue, err := domain.NewVersion(in)
	if err != nil {
		return domain.MemoryVersion{}, err
	}
	return versionValue, nil
}

func (t *msTx) InsertVersion(ctx context.Context, version domain.MemoryVersion) error {
	if version.IsZero() {
		return domain.NewError(domain.CodeInvalidInput, "version", nil)
	}
	if err := version.Validate(); err != nil {
		return err
	}
	// Version numbers are consecutive from 1: the port refuses a number that
	// is not the next one, so the check happens before the insert as well as
	// in the database trigger that guards concurrent writers.
	next, err := t.nextVersionNumber(ctx, version.MemoryID())
	if err != nil {
		return err
	}
	if version.VersionNumber() != next {
		return domain.NewError(domain.CodeInvalidInput, "version_number", nil)
	}
	createdAt, err := formatTime(version.CreatedAt(), "created_at")
	if err != nil {
		return err
	}
	validFrom, err := formatTime(version.ValidFrom(), "valid_from")
	if err != nil {
		return err
	}
	validUntil, err := nullableTime(version.ValidUntil(), "valid_until")
	if err != nil {
		return err
	}
	actor := version.Actor()
	var confidence any
	if c := version.Confidence(); c != nil {
		confidence = string(*c)
	}
	var dirty any
	if d := version.Dirty(); d != nil {
		if *d {
			dirty = 1
		} else {
			dirty = 0
		}
	}
	_, err = t.exec(ctx, `INSERT INTO memory_versions (`+versionColumns+`, normalized_content)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
		string(version.ID()), version.Version(), string(actor.Kind),
		nullableID(actor.PersonID), nullableID(actor.AgentID), string(actor.DeviceID), createdAt,
		string(version.MemoryID()), version.VersionNumber(), version.Content(), version.Source(),
		nullableString(string(version.MemoryType())), nullableString(version.ScopeComponent()),
		nullableString(version.TopicKey()), string(version.ProvenanceLevel()),
		nullableString(string(version.EpistemicStatus())), nullableString(version.RetrievalCue()),
		nullableString(version.Relevance()), confidence,
		validFrom, validUntil, dirty, nullableString(version.Commit()),
		domain.NormalizeContent(version.Content()))
	if err != nil {
		return err
	}
	// The text index is fed the already secret-filtered content and retrieval
	// cue the version carries: the hidden value of a secret never enters it
	// (D-E2-3). It is written in the same transaction as the version.
	return insertSearchRow(ctx, txExec{t}, string(version.MemoryID()), version.VersionNumber(),
		version.Content(), version.RetrievalCue())
}

// txExec adapts the transaction to the executor the index insert expects.
type txExec struct{ t *msTx }

func (e txExec) ExecContext(ctx context.Context, query string, args ...any) (sql.Result, error) {
	return e.t.exec(ctx, query, args...)
}

// nextVersionNumber is the number the next version of memoryID must carry.
func (t *msTx) nextVersionNumber(ctx context.Context, memoryID domain.ID) (int, error) {
	rows, err := t.query(ctx, `SELECT COALESCE(MAX(version_number), 0) FROM memory_versions WHERE memory_id = ?`,
		string(memoryID))
	if err != nil {
		return 0, err
	}
	defer rows.Close()
	next := 0
	if rows.Next() {
		if err := rows.Scan(&next); err != nil {
			return 0, fmt.Errorf("sqlite: read next version number: %w", err)
		}
	}
	if err := rows.Err(); err != nil {
		return 0, fmt.Errorf("sqlite: read next version number: %w", err)
	}
	return next + 1, nil
}

// --- EntityRepository ---

func (t *msTx) FindEntity(ctx context.Context, key port.EntityKey) (domain.Entity, error) {
	rows, err := t.query(ctx, `SELECT id, project_id, name, normalized_name, kind, scope, created_at
		FROM entities
		WHERE COALESCE(project_id, '') = ? AND scope = ? AND kind = ? AND normalized_name = ?`,
		string(key.ProjectID), string(key.Scope), key.Kind, key.NormalizedName)
	if err != nil {
		return domain.Entity{}, err
	}
	defer rows.Close()
	if !rows.Next() {
		if err := rows.Err(); err != nil {
			return domain.Entity{}, fmt.Errorf("sqlite: find entity: %w", err)
		}
		return domain.Entity{}, domain.NewError(domain.CodeNotFound, "entity_id", nil)
	}
	return scanEntity(rows)
}

func scanEntity(row rowScanner) (domain.Entity, error) {
	var (
		id, name, normalized, kind, scope string
		projectID                         sql.NullString
		createdAt                         string
	)
	if err := row.Scan(&id, &projectID, &name, &normalized, &kind, &scope, &createdAt); err != nil {
		return domain.Entity{}, fmt.Errorf("sqlite: scan entity: %w", err)
	}
	created, err := parseTime(createdAt)
	if err != nil {
		return domain.Entity{}, err
	}
	entity, err := domain.NewEntity(name, kind, domain.Scope(scope), idFromNullable(projectID), created)
	if err != nil {
		return domain.Entity{}, err
	}
	return entity.WithID(domain.ID(id)), nil
}

func (t *msTx) InsertEntity(ctx context.Context, entity domain.Entity) (domain.Entity, error) {
	if entity.IsZero() {
		return domain.Entity{}, domain.NewError(domain.CodeInvalidInput, "name", nil)
	}
	if err := entity.Validate(); err != nil {
		return domain.Entity{}, err
	}
	if entity.ID().IsEmpty() {
		return domain.Entity{}, domain.NewError(domain.CodeInvalidInput, "id", nil)
	}
	createdAt, err := formatTime(entity.CreatedAt(), "created_at")
	if err != nil {
		return domain.Entity{}, err
	}
	_, err = t.exec(ctx, `INSERT INTO entities
		(id, version, created_at, project_id, name, normalized_name, kind, scope)
		VALUES (?, 1, ?, ?, ?, ?, ?, ?)`,
		string(entity.ID()), createdAt, nullableID(entity.ProjectID()),
		entity.Name(), entity.NormalizedName(), entity.Kind(), string(entity.Scope()))
	if err != nil {
		return domain.Entity{}, err
	}
	return entity, nil
}

func (t *msTx) LinkEntity(ctx context.Context, link port.MemoryEntityLink) error {
	if link.MemoryID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	if link.VersionNumber < 1 {
		return domain.NewError(domain.CodeInvalidInput, "version_number", nil)
	}
	if link.EntityID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "entity_id", nil)
	}
	// The version and the entity must exist; the foreign keys enforce it in
	// the database, and the version is checked here so a missing version is
	// reported as NotFound on the version, not on an unnamed constraint. Only
	// an actually missing row is not_found: a cancelled context or a busy
	// database is a real failure and must not look like a missing row.
	if err := t.exists(ctx, `SELECT 1 FROM memory_versions WHERE memory_id = ? AND version_number = ?`,
		string(link.MemoryID), link.VersionNumber); err != nil {
		if domain.IsCode(err, domain.CodeNotFound) {
			return domain.NewError(domain.CodeNotFound, "version_number", nil)
		}
		return err
	}
	if err := t.exists(ctx, `SELECT 1 FROM entities WHERE id = ?`, string(link.EntityID)); err != nil {
		if domain.IsCode(err, domain.CodeNotFound) {
			return domain.NewError(domain.CodeNotFound, "entity_id", nil)
		}
		return err
	}
	if err := t.exists(ctx, `SELECT 1 FROM memory_entities
		WHERE memory_id = ? AND version_number = ? AND entity_id = ?`,
		string(link.MemoryID), link.VersionNumber, string(link.EntityID)); err == nil {
		return domain.NewError(domain.CodeInvalidInput, "entity_id", nil)
	} else if !domain.IsCode(err, domain.CodeNotFound) {
		return err
	}
	_, err := t.exec(ctx, `INSERT INTO memory_entities (memory_id, version_number, entity_id)
		VALUES (?, ?, ?)`, string(link.MemoryID), link.VersionNumber, string(link.EntityID))
	if err != nil {
		return err
	}
	return nil
}

// exists reports nil when the query returns a row, or a sentinel error when
// it does not.
func (t *msTx) exists(ctx context.Context, query string, args ...any) error {
	rows, err := t.query(ctx, query, args...)
	if err != nil {
		return err
	}
	found := rows.Next()
	rows.Close()
	if err := rows.Err(); err != nil {
		return err
	}
	if !found {
		return domain.NewError(domain.CodeNotFound, "", nil)
	}
	return nil
}

func (t *msTx) EntitiesOfVersion(ctx context.Context, memoryID domain.ID, versionNumber int) ([]domain.Entity, error) {
	rows, err := t.query(ctx, `SELECT e.id, e.project_id, e.name, e.normalized_name, e.kind, e.scope, e.created_at
		FROM memory_entities me
		JOIN entities e ON e.id = me.entity_id
		WHERE me.memory_id = ? AND me.version_number = ?
		ORDER BY e.normalized_name ASC, e.id ASC`, string(memoryID), versionNumber)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]domain.Entity, 0)
	for rows.Next() {
		entity, err := scanEntity(rows)
		if err != nil {
			return nil, err
		}
		out = append(out, entity)
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("sqlite: list entities: %w", err)
	}
	return out, nil
}

// MissingEntityLinkQuery reports whether any memory_entities row of the memory
// links an entity that does not exist (§13). EntitiesOfVersion inner-joins
// entities, so this direct probe is the only way mechanical curation sees a
// broken entity link.
func (t *msTx) HasMissingEntityLink(ctx context.Context, memoryID domain.ID) (bool, error) {
	if memoryID.IsEmpty() {
		return false, domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	rows, err := t.query(ctx, `SELECT 1 FROM memory_entities me
		LEFT JOIN entities e ON e.id = me.entity_id
		WHERE me.memory_id = ? AND e.id IS NULL LIMIT 1`, string(memoryID))
	if err != nil {
		return false, err
	}
	defer rows.Close()
	found := rows.Next()
	if err := rows.Err(); err != nil {
		return false, fmt.Errorf("sqlite: probe missing entity link: %w", err)
	}
	return found, nil
}

// --- ProjectRepository ---

func (t *msTx) InsertProject(ctx context.Context, project port.ProjectRecord, first port.ProjectLocationRecord) (port.ProjectRecord, port.ProjectLocationRecord, error) {
	if project.ID.IsEmpty() {
		return port.ProjectRecord{}, port.ProjectLocationRecord{}, domain.NewError(domain.CodeInvalidInput, "id", nil)
	}
	if project.CreatedAt.IsZero() {
		return port.ProjectRecord{}, port.ProjectLocationRecord{}, domain.NewError(domain.CodeInvalidInput, "created_at", nil)
	}
	if project.UpdatedAt.IsZero() {
		project.UpdatedAt = project.CreatedAt
	}
	if err := first.Validate(); err != nil {
		return port.ProjectRecord{}, port.ProjectLocationRecord{}, err
	}
	if first.ID.IsEmpty() {
		return port.ProjectRecord{}, port.ProjectLocationRecord{}, domain.NewError(domain.CodeInvalidInput, "id", nil)
	}
	if first.CreatedAt.IsZero() {
		return port.ProjectRecord{}, port.ProjectLocationRecord{}, domain.NewError(domain.CodeInvalidInput, "created_at", nil)
	}
	createdAt, err := formatTime(project.CreatedAt, "created_at")
	if err != nil {
		return port.ProjectRecord{}, port.ProjectLocationRecord{}, err
	}
	updatedAt, err := formatTime(project.UpdatedAt, "updated_at")
	if err != nil {
		return port.ProjectRecord{}, port.ProjectLocationRecord{}, err
	}
	version := project.Version
	if version == 0 {
		version = 1
	}
	if _, err := t.exec(ctx, `INSERT INTO projects (id, version, created_at, updated_at)
		VALUES (?, ?, ?, ?)`, string(project.ID), version, createdAt, updatedAt); err != nil {
		return port.ProjectRecord{}, port.ProjectLocationRecord{}, err
	}
	first.ProjectID = project.ID
	stored, err := t.insertLocation(ctx, first)
	if err != nil {
		return port.ProjectRecord{}, port.ProjectLocationRecord{}, err
	}
	project.Version = version
	project.UpdatedAt, _ = parseTime(updatedAt)
	return project, stored, nil
}

func (t *msTx) AddProjectLocation(ctx context.Context, location port.ProjectLocationRecord) (port.ProjectLocationRecord, error) {
	if err := location.Validate(); err != nil {
		return port.ProjectLocationRecord{}, err
	}
	if location.ProjectID.IsEmpty() {
		return port.ProjectLocationRecord{}, domain.NewError(domain.CodeInvalidInput, "project_id", nil)
	}
	if location.ID.IsEmpty() {
		return port.ProjectLocationRecord{}, domain.NewError(domain.CodeInvalidInput, "id", nil)
	}
	if location.CreatedAt.IsZero() {
		return port.ProjectLocationRecord{}, domain.NewError(domain.CodeInvalidInput, "created_at", nil)
	}
	rows, err := t.query(ctx, `SELECT 1 FROM projects WHERE id = ?`, string(location.ProjectID))
	if err != nil {
		return port.ProjectLocationRecord{}, err
	}
	exists := rows.Next()
	rows.Close()
	if !exists {
		return port.ProjectLocationRecord{}, domain.NewError(domain.CodeNotFound, "project_id", nil)
	}
	return t.insertLocation(ctx, location)
}

func (t *msTx) insertLocation(ctx context.Context, location port.ProjectLocationRecord) (port.ProjectLocationRecord, error) {
	createdAt, err := formatTime(location.CreatedAt, "created_at")
	if err != nil {
		return port.ProjectLocationRecord{}, err
	}
	version := location.Version
	if version == 0 {
		version = 1
	}
	_, err = t.exec(ctx, `INSERT INTO project_locations
		(id, version, project_id, kind, path, git_common_dir, remote_hint, created_at)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?)`,
		string(location.ID), version, string(location.ProjectID), string(location.Kind),
		location.Path, nullableString(location.GitCommonDir), nullableString(location.RemoteHint), createdAt)
	if err != nil {
		if domain.IsCode(err, domain.CodeInvalidInput) {
			var de *domain.Error
			if errors.As(err, &de) && de.Field == "path" && location.Kind != port.ProjectKindPath {
				return port.ProjectLocationRecord{}, domain.NewError(domain.CodeInvalidInput, "path", nil)
			}
			return port.ProjectLocationRecord{}, err
		}
		return port.ProjectLocationRecord{}, err
	}
	location.Version = version
	return location, nil
}

const locationColumns = `id, version, project_id, kind, path, git_common_dir, remote_hint, created_at`

func (t *msTx) queryLocations(ctx context.Context, where string, args ...any) ([]port.ProjectLocationRecord, error) {
	rows, err := t.query(ctx, `SELECT `+locationColumns+` FROM project_locations `+where, args...)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]port.ProjectLocationRecord, 0)
	for rows.Next() {
		var (
			id, projectID, kind, path string
			version                   int
			gitCommonDir, remoteHint  sql.NullString
			createdAt                 string
		)
		if err := rows.Scan(&id, &version, &projectID, &kind, &path, &gitCommonDir, &remoteHint, &createdAt); err != nil {
			return nil, fmt.Errorf("sqlite: scan location: %w", err)
		}
		created, err := parseTime(createdAt)
		if err != nil {
			return nil, err
		}
		out = append(out, port.ProjectLocationRecord{
			ID:           domain.ID(id),
			Version:      version,
			ProjectID:    domain.ID(projectID),
			Kind:         port.ProjectKind(kind),
			Path:         path,
			GitCommonDir: stringFromNullable(gitCommonDir),
			RemoteHint:   stringFromNullable(remoteHint),
			CreatedAt:    created,
		})
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("sqlite: list locations: %w", err)
	}
	return out, nil
}

func (t *msTx) ProjectByID(ctx context.Context, projectID domain.ID) (port.ProjectRecord, error) {
	rows, err := t.query(ctx, `SELECT id, version, created_at, updated_at FROM projects WHERE id = ?`, string(projectID))
	if err != nil {
		return port.ProjectRecord{}, err
	}
	defer rows.Close()
	if !rows.Next() {
		if err := rows.Err(); err != nil {
			return port.ProjectRecord{}, fmt.Errorf("sqlite: read project: %w", err)
		}
		return port.ProjectRecord{}, domain.NewError(domain.CodeNotFound, "project_id", nil)
	}
	var (
		id                 string
		version            int
		createdAt, updated string
	)
	if err := rows.Scan(&id, &version, &createdAt, &updated); err != nil {
		return port.ProjectRecord{}, fmt.Errorf("sqlite: scan project: %w", err)
	}
	created, err := parseTime(createdAt)
	if err != nil {
		return port.ProjectRecord{}, err
	}
	updatedAt, err := parseTime(updated)
	if err != nil {
		return port.ProjectRecord{}, err
	}
	return port.ProjectRecord{ID: domain.ID(id), Version: version, CreatedAt: created, UpdatedAt: updatedAt}, nil
}

func (t *msTx) ProjectLocationByCommonDir(ctx context.Context, gitCommonDir string) (port.ProjectLocationRecord, error) {
	rows, err := t.queryLocations(ctx,
		`WHERE kind = 'git' AND git_common_dir = ? ORDER BY created_at DESC, rowid DESC LIMIT 1`, gitCommonDir)
	if err != nil {
		return port.ProjectLocationRecord{}, err
	}
	if len(rows) == 0 {
		return port.ProjectLocationRecord{}, domain.NewError(domain.CodeNotFound, "git_common_dir", nil)
	}
	return rows[0], nil
}

// ProjectLocationByPath returns the most recent location row whose path
// matches, whatever its kind, so a folder that gained or lost its repository is
// detected. An equal created_at is broken by insertion order (rowid).
func (t *msTx) ProjectLocationByPath(ctx context.Context, path string) (port.ProjectLocationRecord, error) {
	rows, err := t.queryLocations(ctx,
		`WHERE path = ? ORDER BY created_at DESC, rowid DESC LIMIT 1`, path)
	if err != nil {
		return port.ProjectLocationRecord{}, err
	}
	if len(rows) == 0 {
		return port.ProjectLocationRecord{}, domain.NewError(domain.CodeNotFound, "path", nil)
	}
	return rows[0], nil
}

func (t *msTx) ProjectLocations(ctx context.Context, projectID domain.ID) ([]port.ProjectLocationRecord, error) {
	return t.queryLocations(ctx,
		`WHERE project_id = ? ORDER BY created_at ASC, rowid ASC`, string(projectID))
}

func (t *msTx) ProjectLocationsByRemoteHint(ctx context.Context, remoteHint string) ([]port.ProjectLocationRecord, error) {
	if strings.TrimSpace(remoteHint) == "" {
		return make([]port.ProjectLocationRecord, 0), nil
	}
	return t.queryLocations(ctx,
		`WHERE remote_hint IS NOT NULL AND remote_hint = ? ORDER BY created_at ASC, rowid ASC`, remoteHint)
}

// ReplaceIdempotencyResult rewrites the stored result of an existing key.
func (t *msTx) ReplaceIdempotencyResult(ctx context.Context, key string, result []byte) error {
	res, err := t.exec(ctx, `UPDATE idempotency_keys SET result = ? WHERE key = ?`, result, key)
	if err != nil {
		return err
	}
	affected, err := res.RowsAffected()
	if err != nil {
		return fmt.Errorf("sqlite: replace idempotency result: %w", err)
	}
	if affected == 0 {
		return domain.NewError(domain.CodeNotFound, "idempotency_key", nil)
	}
	return nil
}

// --- ConfirmationRepository ---

func (t *msTx) PutConfirmation(ctx context.Context, record port.ConfirmationRecord) error {
	if err := record.Validate(); err != nil {
		return err
	}
	if record.ID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "id", nil)
	}
	if record.CapturedAt.IsZero() {
		return domain.NewError(domain.CodeInvalidInput, "captured_at", nil)
	}
	if record.CreatedAt.IsZero() {
		record.CreatedAt = record.CapturedAt
	}
	if record.MemoryID.IsEmpty() != (record.MemoryVersion == 0) {
		if record.MemoryID.IsEmpty() {
			return domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
		}
		return domain.NewError(domain.CodeInvalidInput, "memory_version", nil)
	}
	capturedAt, err := formatTime(record.CapturedAt, "captured_at")
	if err != nil {
		return err
	}
	createdAt, err := formatTime(record.CreatedAt, "created_at")
	if err != nil {
		return err
	}
	var memoryVersion any
	if record.MemoryVersion > 0 {
		memoryVersion = record.MemoryVersion
	}
	_, err = t.exec(ctx, `INSERT INTO user_confirmations
		(id, version, actor_kind, created_at, memory_id, memory_version, case_id, project_id, location_id,
		 action, person_id, device_id, captured_at)
		VALUES (?, 1, 'person', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
		string(record.ID), createdAt, nullableID(record.MemoryID), memoryVersion,
		nullableID(record.CaseID), nullableID(record.ProjectID), nullableID(record.LocationID),
		string(record.Action), string(record.PersonID), string(record.DeviceID), capturedAt)
	if err != nil {
		return err
	}
	return nil
}

func (t *msTx) ConfirmationsOfProjectLink(ctx context.Context, projectID domain.ID) ([]port.ConfirmationRecord, error) {
	rows, err := t.query(ctx, `SELECT id, version, created_at, memory_id, memory_version, case_id,
		project_id, location_id, action, person_id, device_id, captured_at
		FROM user_confirmations
		WHERE action = 'confirm_project_link' AND project_id = ?
		ORDER BY captured_at ASC, rowid ASC`, string(projectID))
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]port.ConfirmationRecord, 0)
	for rows.Next() {
		var (
			id, createdAt, action, personID, deviceID, capturedAt string
			version, memoryVersion                                int
			memoryID, caseID, projectIDValue, locationID          sql.NullString
			mv                                                    sql.NullInt64
		)
		if err := rows.Scan(&id, &version, &createdAt, &memoryID, &mv, &caseID,
			&projectIDValue, &locationID, &action, &personID, &deviceID, &capturedAt); err != nil {
			return nil, fmt.Errorf("sqlite: scan confirmation: %w", err)
		}
		if mv.Valid {
			memoryVersion = int(mv.Int64)
		}
		created, err := parseTime(createdAt)
		if err != nil {
			return nil, err
		}
		captured, err := parseTime(capturedAt)
		if err != nil {
			return nil, err
		}
		out = append(out, port.ConfirmationRecord{
			ID:            domain.ID(id),
			Version:       version,
			MemoryID:      idFromNullable(memoryID),
			MemoryVersion: memoryVersion,
			CaseID:        idFromNullable(caseID),
			ProjectID:     idFromNullable(projectIDValue),
			LocationID:    idFromNullable(locationID),
			Action:        port.ConfirmationAction(action),
			PersonID:      domain.ID(personID),
			DeviceID:      domain.ID(deviceID),
			CapturedAt:    captured,
			CreatedAt:     created,
		})
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("sqlite: list confirmations: %w", err)
	}
	return out, nil
}

// --- IdempotencyRepository ---

func (t *msTx) FindIdempotencyKey(ctx context.Context, key string) (port.IdempotencyRecord, error) {
	rows, err := t.query(ctx, `SELECT key, operation, fingerprint, result, created_at
		FROM idempotency_keys WHERE key = ?`, key)
	if err != nil {
		return port.IdempotencyRecord{}, err
	}
	defer rows.Close()
	if !rows.Next() {
		if err := rows.Err(); err != nil {
			return port.IdempotencyRecord{}, fmt.Errorf("sqlite: find idempotency key: %w", err)
		}
		return port.IdempotencyRecord{}, domain.NewError(domain.CodeNotFound, "idempotency_key", nil)
	}
	var (
		storedKey, operation, fingerprint, createdAt string
		result                                       []byte
	)
	if err := rows.Scan(&storedKey, &operation, &fingerprint, &result, &createdAt); err != nil {
		return port.IdempotencyRecord{}, fmt.Errorf("sqlite: scan idempotency key: %w", err)
	}
	created, err := parseTime(createdAt)
	if err != nil {
		return port.IdempotencyRecord{}, err
	}
	return port.IdempotencyRecord{
		Key:         storedKey,
		Operation:   operation,
		Fingerprint: fingerprint,
		Result:      append([]byte(nil), result...),
		CreatedAt:   created,
	}, nil
}

func (t *msTx) InsertIdempotencyKey(ctx context.Context, record port.IdempotencyRecord) error {
	if strings.TrimSpace(record.Key) == "" {
		return domain.NewError(domain.CodeInvalidInput, "idempotency_key", nil)
	}
	if strings.TrimSpace(record.Operation) == "" {
		return domain.NewError(domain.CodeInvalidInput, "operation", nil)
	}
	if record.CreatedAt.IsZero() {
		return domain.NewError(domain.CodeInvalidInput, "created_at", nil)
	}
	createdAt, err := formatTime(record.CreatedAt, "created_at")
	if err != nil {
		return err
	}
	_, err = t.exec(ctx, `INSERT INTO idempotency_keys (key, operation, fingerprint, result, created_at)
		VALUES (?, ?, ?, ?, ?)`,
		record.Key, record.Operation, record.Fingerprint, record.Result, createdAt)
	if err != nil {
		return err
	}
	return nil
}
