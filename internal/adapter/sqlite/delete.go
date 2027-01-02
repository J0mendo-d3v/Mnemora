package sqlite

import (
	"context"
	"database/sql"
	"encoding/json"
	"fmt"
	"strings"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// withDeletionWindow sets the deletion_authorization metadata key inside the
// caller's transaction, runs fn and removes the key again. The key lets the
// immutability triggers of the deleted memory's rows go only inside E5's
// single delete transaction (§14).
func (t *msTx) withDeletionWindow(ctx context.Context, fn func() error) error {
	if _, err := t.exec(ctx, `INSERT INTO metadata (key, value) VALUES (?, ?)
		ON CONFLICT(key) DO UPDATE SET value = excluded.value`,
		deletionAuthorizationKey, deletionAuthorizationValue); err != nil {
		return err
	}
	runErr := fn()
	if _, err := t.exec(ctx, `DELETE FROM metadata WHERE key = ?`, deletionAuthorizationKey); err != nil {
		return err
	}
	return runErr
}

// DeleteMemory removes every row of one memory inside the authorised window
// (§14): its text index rows, entity links, evidence, relations,
// confirmations, versions and the memory row, and the entities that no other
// memory uses, with their aliases when the alias table exists. An open case
// naming the memory refuses with invalid_input on open_cases, so the caller
// closes cases first; the closed case rows are kept.
func (t *msTx) DeleteMemory(ctx context.Context, id domain.ID) error {
	if id.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	if err := t.exists(ctx, `SELECT 1 FROM memories WHERE id = ?`, string(id)); err != nil {
		if domain.IsCode(err, domain.CodeNotFound) {
			return domain.NewError(domain.CodeNotFound, "memory_id", nil)
		}
		return err
	}
	if err := t.exists(ctx, `SELECT 1 FROM pending_cases
		WHERE status = 'open' AND (memory_id = ? OR second_memory_id = ?)`,
		string(id), string(id)); err == nil {
		return domain.NewError(domain.CodeInvalidInput, "open_cases", nil)
	} else if !domain.IsCode(err, domain.CodeNotFound) {
		return err
	}
	replacementCases, err := t.ReplacementCasesNaming(ctx, id)
	if err != nil {
		return err
	}
	if len(replacementCases) > 0 {
		return domain.NewError(domain.CodeInvalidInput, "open_cases", nil)
	}

	return t.withDeletionWindow(ctx, func() error {
		// Entities linked only to this memory: candidate set before the
		// links go, removed once no memory links them any more.
		rows, err := t.query(ctx, `SELECT DISTINCT entity_id FROM memory_entities WHERE memory_id = ?`, string(id))
		if err != nil {
			return err
		}
		var candidates []string
		for rows.Next() {
			var entityID string
			if err := rows.Scan(&entityID); err != nil {
				rows.Close()
				return fmt.Errorf("sqlite: scan memory entity: %w", err)
			}
			candidates = append(candidates, entityID)
		}
		if err := rows.Err(); err != nil {
			rows.Close()
			return fmt.Errorf("sqlite: read memory entities: %w", err)
		}
		rows.Close()

		statements := []struct {
			query string
			args  []any
		}{
			{`DELETE FROM memory_search WHERE memory_id = ?`, []any{string(id)}},
			{`DELETE FROM memory_entities WHERE memory_id = ?`, []any{string(id)}},
			{`DELETE FROM evidence WHERE memory_id = ?`, []any{string(id)}},
			{`DELETE FROM relations WHERE from_memory_id = ? OR to_memory_id = ?`, []any{string(id), string(id)}},
			{`DELETE FROM user_confirmations WHERE memory_id = ?`, []any{string(id)}},
			{`DELETE FROM code_state_files WHERE memory_version_id IN
				(SELECT id FROM memory_versions WHERE memory_id = ?)`, []any{string(id)}},
			{`DELETE FROM memory_versions WHERE memory_id = ?`, []any{string(id)}},
			{`DELETE FROM memories WHERE id = ?`, []any{string(id)}},
		}
		for _, statement := range statements {
			if _, err := t.exec(ctx, statement.query, statement.args...); err != nil {
				return err
			}
		}

		hasAliases, err := t.hasTable(ctx, "entity_aliases")
		if err != nil {
			return err
		}
		for _, entityID := range candidates {
			if err := t.exists(ctx, `SELECT 1 FROM memory_entities WHERE entity_id = ?`, entityID); err == nil {
				continue
			} else if !domain.IsCode(err, domain.CodeNotFound) {
				return err
			}
			if hasAliases {
				if _, err := t.exec(ctx, `DELETE FROM entity_aliases WHERE entity_id = ?`, entityID); err != nil {
					return err
				}
			}
			if _, err := t.exec(ctx, `DELETE FROM entities WHERE id = ?`, entityID); err != nil {
				return err
			}
		}
		return nil
	})
}

// hasTable reports whether the table exists in the schema.
func (t *msTx) hasTable(ctx context.Context, name string) (bool, error) {
	rows, err := t.query(ctx, `SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = ?`, name)
	if err != nil {
		return false, err
	}
	defer rows.Close()
	found := rows.Next()
	if err := rows.Err(); err != nil {
		return false, err
	}
	return found, nil
}

// BlankClosedCaseText clears the text of the already closed cases that name
// the memory in memory_id or second_memory_id, inside the authorised deletion
// window (§14). Their resolution, resolver and dates stay; open cases are not
// touched.
func (t *msTx) BlankClosedCaseText(ctx context.Context, memoryID domain.ID) error {
	if memoryID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	return t.withDeletionWindow(ctx, func() error {
		_, err := t.exec(ctx, `UPDATE pending_cases SET
			reason = NULL, proposed_change = NULL, proposed_fields = NULL,
			missing_fields = NULL, resolution_reason = NULL,
			proposed_for_memory_id = NULL, proposed_for_version = NULL
			WHERE status = 'closed' AND (memory_id = ? OR second_memory_id = ?)`,
			string(memoryID), string(memoryID))
		return err
	})
}

// RedactIdempotencyFor reduces every idempotency key whose stored result names
// the deleted memory (§14), except the keys of the delete operation itself. A
// result with a top-level string value equal to the id keeps only its key and
// operation: fingerprint cleared and result emptied. Any other result loses
// the nested objects that name the memory (dropped from arrays, set to null as
// a field) and keeps the rest and its fingerprint. A row whose result never
// names the memory is left byte-equal.
func (t *msTx) RedactIdempotencyFor(ctx context.Context, memoryID domain.ID, relatedIDs []domain.ID) error {
	if memoryID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	related := make(map[string]bool, len(relatedIDs))
	for _, relatedID := range relatedIDs {
		if !relatedID.IsEmpty() {
			related[string(relatedID)] = true
		}
	}
	rows, err := t.query(ctx, `SELECT key, operation, result FROM idempotency_keys
		WHERE operation <> 'delete' ORDER BY key ASC`)
	if err != nil {
		return err
	}
	type stored struct {
		key, operation string
		result         []byte
	}
	var entries []stored
	for rows.Next() {
		var e stored
		if err := rows.Scan(&e.key, &e.operation, &e.result); err != nil {
			rows.Close()
			return fmt.Errorf("sqlite: scan idempotency key: %w", err)
		}
		entries = append(entries, e)
	}
	if err := rows.Err(); err != nil {
		rows.Close()
		return fmt.Errorf("sqlite: read idempotency keys: %w", err)
	}
	rows.Close()

	target := string(memoryID)
	for _, entry := range entries {
		reduced, redacted, changed := redactResult(entry.result, target, related)
		if !changed {
			continue
		}
		if reduced {
			if _, err := t.exec(ctx, `UPDATE idempotency_keys SET fingerprint = '', result = ? WHERE key = ?`,
				[]byte{}, entry.key); err != nil {
				return err
			}
			continue
		}
		if _, err := t.exec(ctx, `UPDATE idempotency_keys SET result = ? WHERE key = ?`,
			redacted, entry.key); err != nil {
			return err
		}
	}
	return nil
}

// redactResult decides how one stored result is reduced for the deleted id:
// reduced means the key keeps only key and operation; changed with reduced
// false carries the rewritten JSON. A result that is not JSON, or that never
// names the id, is left alone.
func redactResult(result []byte, id string, related map[string]bool) (reduced bool, rewritten []byte, changed bool) {
	decoder := json.NewDecoder(strings.NewReader(string(result)))
	decoder.UseNumber()
	var value any
	if err := decoder.Decode(&value); err != nil {
		if strings.Contains(string(result), id) {
			return true, nil, true
		}
		return false, nil, false
	}
	if namesDirectly(value, id, related) {
		return true, nil, true
	}
	if !containsString(value, id) {
		return false, nil, false
	}
	filtered, removed := dropNestedObjects(value, id)
	if !removed || containsString(filtered, id) {
		return true, nil, true
	}
	encoded, err := json.Marshal(filtered)
	if err != nil {
		return false, nil, false
	}
	return false, encoded, true
}

// namesDirectly reports whether value itself carries a string value equal to
// id, at its own level: a top-level result or a nested object that names the
// memory directly.
func namesDirectly(value any, id string, related map[string]bool) bool {
	matches := func(text string) bool { return text == id || related[text] }
	switch typed := value.(type) {
	case string:
		return matches(typed)
	case map[string]any:
		for _, child := range typed {
			if text, ok := child.(string); ok && matches(text) {
				return true
			}
		}
	case []any:
		for _, child := range typed {
			if text, ok := child.(string); ok && matches(text) {
				return true
			}
		}
	}
	return false
}

// containsString reports whether any string nested anywhere, as a value or an
// object key, equals id.
func containsString(value any, id string) bool {
	switch typed := value.(type) {
	case string:
		return typed == id
	case map[string]any:
		for key, child := range typed {
			if key == id || containsString(child, id) {
				return true
			}
		}
	case []any:
		for _, child := range typed {
			if containsString(child, id) {
				return true
			}
		}
	}
	return false
}

// dropNestedObjects walks a parsed JSON value and removes the nested objects
// that name the memory directly: an element of an array is dropped, a field
// of an object becomes null. A bare string equal to id is also dropped from
// an array. Everything else is kept as it was.
func dropNestedObjects(value any, id string) (any, bool) {
	removed := false
	switch typed := value.(type) {
	case map[string]any:
		out := make(map[string]any, len(typed))
		for key, child := range typed {
			if isNestedMatch(child, id) {
				out[key] = nil
				removed = true
				continue
			}
			filtered, childRemoved := dropNestedObjects(child, id)
			out[key] = filtered
			removed = removed || childRemoved
		}
		return out, removed
	case []any:
		out := make([]any, 0, len(typed))
		for _, child := range typed {
			if text, ok := child.(string); ok && text == id {
				removed = true
				continue
			}
			if isNestedMatch(child, id) {
				removed = true
				continue
			}
			filtered, childRemoved := dropNestedObjects(child, id)
			out = append(out, filtered)
			removed = removed || childRemoved
		}
		return out, removed
	default:
		return value, false
	}
}

// isNestedMatch reports whether child is an object that names the memory
// directly, at a level below the top of the result.
func isNestedMatch(child any, id string) bool {
	object, ok := child.(map[string]any)
	if !ok {
		return false
	}
	return namesDirectly(object, id, nil)
}

// --- DeletionRepository: the mark ---

const deletionMarkColumns = `memory_id, memory_type, scope, project_id, origin_project_id,
	created_at, created_by_actor_kind, created_by_person_id, created_by_agent_id,
	created_by_device_id, last_status, provenance_level, authority, version_count,
	valid_from, valid_until, replaced_memory_ids, replacing_memory_ids, deleted_at,
	deleted_by_person_id, deleted_by_device_id, reason_code`

func encodeIDList(ids []domain.ID) (string, error) {
	if len(ids) == 0 {
		return "[]", nil
	}
	encoded, err := json.Marshal(ids)
	if err != nil {
		return "", fmt.Errorf("sqlite: encode deletion id list: %w", err)
	}
	return string(encoded), nil
}

func decodeIDList(value sql.NullString) ([]domain.ID, error) {
	if !value.Valid || strings.TrimSpace(value.String) == "" {
		return nil, nil
	}
	var ids []domain.ID
	if err := json.Unmarshal([]byte(value.String), &ids); err != nil {
		return nil, fmt.Errorf("sqlite: decode deletion id list: %w", err)
	}
	return ids, nil
}

// InsertDeletionMark writes the permanent deletion mark of one memory (§14).
// A missing memory id and an unknown reason code are invalid_input.
func (t *msTx) InsertDeletionMark(ctx context.Context, mark port.DeletionMark) error {
	if mark.MemoryID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	if !mark.ReasonCode.Valid() {
		return domain.NewError(domain.CodeInvalidInput, "reason_code", nil)
	}
	if err := mark.CreatedBy.Validate(); err != nil {
		return err
	}
	if mark.MemoryType != "" && !mark.MemoryType.Valid() {
		return domain.NewError(domain.CodeInvalidInput, "memory_type", nil)
	}
	if !mark.Scope.Valid() {
		return domain.NewError(domain.CodeInvalidInput, "scope", nil)
	}
	if !mark.LastStatus.Valid() {
		return domain.NewError(domain.CodeInvalidInput, "last_status", nil)
	}
	if !mark.ProvenanceLevel.Valid() {
		return domain.NewError(domain.CodeInvalidInput, "provenance_level", nil)
	}
	switch mark.Authority {
	case domain.AuthorityUserConfirmed, domain.AuthorityUserCited, domain.AuthorityAgentDeclared:
	default:
		return domain.NewError(domain.CodeInvalidInput, "authority", nil)
	}
	if mark.VersionCount < 1 {
		return domain.NewError(domain.CodeInvalidInput, "version_count", nil)
	}
	if mark.DeletedByPersonID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "deleted_by_person_id", nil)
	}
	if mark.DeletedByDeviceID.IsEmpty() {
		return domain.NewError(domain.CodeInvalidInput, "deleted_by_device_id", nil)
	}
	createdAt, err := formatTime(mark.CreatedAt, "created_at")
	if err != nil {
		return err
	}
	validFrom, err := formatTime(mark.ValidFrom, "valid_from")
	if err != nil {
		return err
	}
	validUntil, err := nullableTime(mark.ValidUntil, "valid_until")
	if err != nil {
		return err
	}
	deletedAt, err := formatTime(mark.DeletedAt, "deleted_at")
	if err != nil {
		return err
	}
	replaced, err := encodeIDList(mark.ReplacedMemoryIDs)
	if err != nil {
		return err
	}
	replacing, err := encodeIDList(mark.ReplacingMemoryIDs)
	if err != nil {
		return err
	}
	_, err = t.exec(ctx, `INSERT INTO deletion_marks (`+deletionMarkColumns+`)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
		string(mark.MemoryID), nullableString(string(mark.MemoryType)), string(mark.Scope),
		nullableID(mark.ProjectID), nullableID(mark.OriginProjectID), createdAt,
		string(mark.CreatedBy.Kind), nullableID(mark.CreatedBy.PersonID),
		nullableID(mark.CreatedBy.AgentID), string(mark.CreatedBy.DeviceID),
		string(mark.LastStatus), string(mark.ProvenanceLevel), string(mark.Authority),
		mark.VersionCount, validFrom, validUntil, replaced, replacing, deletedAt,
		string(mark.DeletedByPersonID), string(mark.DeletedByDeviceID), string(mark.ReasonCode))
	return err
}

// FindDeletionMark returns the mark of the memory, or not_found on memory_id.
func (t *msTx) FindDeletionMark(ctx context.Context, id domain.ID) (port.DeletionMark, error) {
	if id.IsEmpty() {
		return port.DeletionMark{}, domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	rows, err := t.query(ctx, `SELECT `+deletionMarkColumns+` FROM deletion_marks WHERE memory_id = ?`, string(id))
	if err != nil {
		return port.DeletionMark{}, err
	}
	defer rows.Close()
	if !rows.Next() {
		if err := rows.Err(); err != nil {
			return port.DeletionMark{}, fmt.Errorf("sqlite: read deletion mark: %w", err)
		}
		return port.DeletionMark{}, domain.NewError(domain.CodeNotFound, "memory_id", nil)
	}
	return scanDeletionMark(rows)
}

// MarksReplacedBy returns the deletion marks whose replacing_memory_ids array
// contains exactly id, ordered by memory id. The membership test uses
// json_each element by element, never a text search, so an id that is a
// prefix of another never matches.
func (t *msTx) MarksReplacedBy(ctx context.Context, id domain.ID) ([]port.DeletionMark, error) {
	if id.IsEmpty() {
		return nil, domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	rows, err := t.query(ctx, `SELECT `+deletionMarkColumns+` FROM deletion_marks
		WHERE EXISTS (
			SELECT 1 FROM json_each(deletion_marks.replacing_memory_ids)
			WHERE json_each.value = ?
		) ORDER BY memory_id ASC`, string(id))
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]port.DeletionMark, 0)
	for rows.Next() {
		mark, err := scanDeletionMark(rows)
		if err != nil {
			return nil, err
		}
		out = append(out, mark)
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("sqlite: read deletion marks: %w", err)
	}
	return out, nil
}

// MarksThatReplaced returns the deletion marks whose replaced_memory_ids array
// contains exactly id, ordered by memory id. The membership test uses
// json_each element by element, never a text search, so an id that is a
// prefix of another never matches.
func (t *msTx) MarksThatReplaced(ctx context.Context, id domain.ID) ([]port.DeletionMark, error) {
	if id.IsEmpty() {
		return nil, domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	rows, err := t.query(ctx, `SELECT `+deletionMarkColumns+` FROM deletion_marks
		WHERE EXISTS (
			SELECT 1 FROM json_each(deletion_marks.replaced_memory_ids)
			WHERE json_each.value = ?
		) ORDER BY memory_id ASC`, string(id))
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]port.DeletionMark, 0)
	for rows.Next() {
		mark, err := scanDeletionMark(rows)
		if err != nil {
			return nil, err
		}
		out = append(out, mark)
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("sqlite: read deletion marks: %w", err)
	}
	return out, nil
}

// scanDeletionMark scans one deletion mark row.
func scanDeletionMark(rows *sql.Rows) (port.DeletionMark, error) {
	var (
		memoryID, scope, createdAt, actorKind, deviceID string
		lastStatus, provenance, authority, deletedAt    string
		deletedByPerson, deletedByDevice, reasonCode    string
		memoryType, projectID, originProjectID          sql.NullString
		createdByPerson, createdByAgent                 sql.NullString
		validFrom, replacedRaw, replacingRaw            string
		validUntil                                      sql.NullString
		versionCount                                    int
	)
	if err := rows.Scan(&memoryID, &memoryType, &scope, &projectID, &originProjectID,
		&createdAt, &actorKind, &createdByPerson, &createdByAgent, &deviceID,
		&lastStatus, &provenance, &authority, &versionCount, &validFrom, &validUntil,
		&replacedRaw, &replacingRaw, &deletedAt, &deletedByPerson, &deletedByDevice,
		&reasonCode); err != nil {
		return port.DeletionMark{}, fmt.Errorf("sqlite: scan deletion mark: %w", err)
	}
	created, err := parseTime(createdAt)
	if err != nil {
		return port.DeletionMark{}, err
	}
	from, err := parseTime(validFrom)
	if err != nil {
		return port.DeletionMark{}, err
	}
	var until *time.Time
	if validUntil.Valid {
		parsed, err := parseTime(validUntil.String)
		if err != nil {
			return port.DeletionMark{}, err
		}
		until = &parsed
	}
	deleted, err := parseTime(deletedAt)
	if err != nil {
		return port.DeletionMark{}, err
	}
	replaced, err := decodeIDList(sql.NullString{String: replacedRaw, Valid: true})
	if err != nil {
		return port.DeletionMark{}, err
	}
	replacing, err := decodeIDList(sql.NullString{String: replacingRaw, Valid: true})
	if err != nil {
		return port.DeletionMark{}, err
	}
	mark := port.DeletionMark{
		MemoryID:           domain.ID(memoryID),
		MemoryType:         domain.MemoryType(stringFromNullable(memoryType)),
		Scope:              domain.Scope(scope),
		ProjectID:          idFromNullable(projectID),
		OriginProjectID:    idFromNullable(originProjectID),
		CreatedAt:          created,
		CreatedBy:          actorFromColumns(actorKind, createdByPerson, createdByAgent, deviceID),
		LastStatus:         domain.Status(lastStatus),
		ProvenanceLevel:    domain.ProvenanceLevel(provenance),
		Authority:          domain.Authority(authority),
		VersionCount:       versionCount,
		ValidFrom:          from,
		ValidUntil:         until,
		ReplacedMemoryIDs:  replaced,
		ReplacingMemoryIDs: replacing,
		DeletedAt:          deleted,
		DeletedByPersonID:  domain.ID(deletedByPerson),
		DeletedByDeviceID:  domain.ID(deletedByDevice),
		ReasonCode:         domain.ReasonCode(reasonCode),
	}
	return mark, nil
}

// CandidatesFor returns every memory whose proposal_for_memory_id is
// memoryID, of any proposal_state, ordered by id.
func (t *msTx) CandidatesFor(ctx context.Context, memoryID domain.ID) ([]port.MemoryRecord, error) {
	if memoryID.IsEmpty() {
		return nil, domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	rows, err := t.query(ctx, `SELECT `+memoryColumns+` FROM memories
		WHERE proposal_for_memory_id = ? ORDER BY id ASC`, string(memoryID))
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]port.MemoryRecord, 0)
	for rows.Next() {
		record, err := scanMemory(rows)
		if err != nil {
			return nil, fmt.Errorf("sqlite: scan candidate memory: %w", err)
		}
		out = append(out, record)
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("sqlite: read candidate memories: %w", err)
	}
	return out, nil
}

// ReplacementCasesNaming returns the open cases of any project whose
// proposed_fields is exactly ["replacement"] and whose proposed_change first
// line is exactly "replacement_memory_id=<memoryID>". The comparison is of the
// whole line, so an id that is a prefix of another never matches.
func (t *msTx) ReplacementCasesNaming(ctx context.Context, memoryID domain.ID) ([]port.CaseRecord, error) {
	if memoryID.IsEmpty() {
		return nil, domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	rows, err := t.query(ctx, `SELECT `+caseColumns+` FROM pending_cases
		WHERE status = 'open' AND proposed_fields = ?
		AND substr(proposed_change, 1, length(?) + 1) = ? || char(10)
		ORDER BY id ASC`,
		`["replacement"]`,
		"replacement_memory_id="+string(memoryID),
		"replacement_memory_id="+string(memoryID))
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]port.CaseRecord, 0)
	for rows.Next() {
		record, err := scanCase(rows)
		if err != nil {
			return nil, fmt.Errorf("sqlite: scan replacement case: %w", err)
		}
		out = append(out, record)
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("sqlite: read replacement cases: %w", err)
	}
	return out, nil
}

// AllRelationsOf returns every relation touching memoryID, of any project,
// ordered by creation time and id. Unlike ListRelations it applies no project
// visibility: the delete preview and the deletion must see every relation.
func (t *msTx) AllRelationsOf(ctx context.Context, memoryID domain.ID) ([]port.RelationRecord, error) {
	if memoryID.IsEmpty() {
		return nil, domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	rows, err := t.query(ctx, `SELECT `+relationColumns+` FROM relations
		WHERE from_memory_id = ? OR to_memory_id = ?
		ORDER BY created_at ASC, id ASC`, string(memoryID), string(memoryID))
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]port.RelationRecord, 0)
	for rows.Next() {
		var (
			id, actorKind, deviceID, createdAt     string
			relationType, fromMemoryID, toMemoryID string
			personID, agentID                      sql.NullString
			reason                                 sql.NullString
			version                                int
		)
		if err := rows.Scan(&id, &version, &actorKind, &personID, &agentID, &deviceID, &createdAt,
			&relationType, &fromMemoryID, &toMemoryID, &reason); err != nil {
			return nil, fmt.Errorf("sqlite: scan relation: %w", err)
		}
		created, err := parseTime(createdAt)
		if err != nil {
			return nil, err
		}
		out = append(out, port.RelationRecord{
			ID:           domain.ID(id),
			Version:      version,
			Actor:        actorFromColumns(actorKind, personID, agentID, deviceID),
			CreatedAt:    created,
			RelationType: domain.RelationType(relationType),
			FromMemoryID: domain.ID(fromMemoryID),
			ToMemoryID:   domain.ID(toMemoryID),
			Reason:       stringFromNullable(reason),
		})
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("sqlite: list relations: %w", err)
	}
	return out, nil
}

// AllEvidenceIDsOf returns the ids of every evidence row of memoryID, of any
// project, sorted ascending.
func (t *msTx) AllEvidenceIDsOf(ctx context.Context, memoryID domain.ID) ([]domain.ID, error) {
	if memoryID.IsEmpty() {
		return nil, domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	rows, err := t.query(ctx, `SELECT id FROM evidence WHERE memory_id = ? ORDER BY id ASC`, string(memoryID))
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]domain.ID, 0)
	for rows.Next() {
		var id string
		if err := rows.Scan(&id); err != nil {
			return nil, fmt.Errorf("sqlite: scan evidence id: %w", err)
		}
		out = append(out, domain.ID(id))
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("sqlite: list evidence ids: %w", err)
	}
	return out, nil
}
