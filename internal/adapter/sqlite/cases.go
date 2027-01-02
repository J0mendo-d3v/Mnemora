package sqlite

import (
	"context"
	"database/sql"
	"encoding/json"
	"fmt"
	"strings"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// statementExec is the part of a transaction both *sql.Tx and the transactional
// view expose, so the migration and the port share the same insert helpers.
type statementExec interface {
	ExecContext(ctx context.Context, query string, args ...any) (sql.Result, error)
}

// --- CaseRepository ---

const caseColumns = `id, version, actor_kind, person_id, agent_id, device_id, created_at,
	kind, cause_code, project_id, memory_id, second_memory_id, reason,
	proposed_change, proposed_fields, missing_fields, proposed_for_memory_id, proposed_for_version,
	status, resolution, resolution_reason, resolved_by_actor_kind, resolved_by_person_id,
	resolved_by_agent_id, resolved_by_device_id, resolved_at`

const insertCaseSQL = `INSERT INTO pending_cases (` + caseColumns + `)
	VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`

// insertCase writes one pending_cases row. It validates nothing beyond what
// the columns carry: the port validates the record and the schema enforces the
// closed sets, so the migration and the port write the same shape.
func insertCase(ctx context.Context, exec statementExec, record port.CaseRecord) error {
	proposedFields, err := encodeStringList(record.ProposedFields)
	if err != nil {
		return err
	}
	missingFields, err := encodeStringList(record.MissingFields)
	if err != nil {
		return err
	}
	createdAt, err := formatTime(record.CreatedAt, "created_at")
	if err != nil {
		return err
	}
	resolvedAt, err := nullableTime(record.ResolvedAt, "resolved_at")
	if err != nil {
		return err
	}
	_, err = exec.ExecContext(ctx, insertCaseSQL,
		string(record.ID), caseVersion(record.Version), string(record.Actor.Kind),
		nullableID(record.Actor.PersonID), nullableID(record.Actor.AgentID), string(record.Actor.DeviceID),
		createdAt, string(record.Kind), string(record.CauseCode), nullableID(record.ProjectID),
		nullableID(record.MemoryID), nullableID(record.SecondMemoryID),
		nullableString(record.Reason), nullableString(record.ProposedChange),
		nullableString(proposedFields), nullableString(missingFields),
		nullableID(record.ProposedForMemoryID), nullableVersion(record.ProposedForVersion),
		string(record.Status), nullableString(string(record.Resolution)),
		nullableString(record.ResolutionReason), nullableString(string(record.ResolvedBy.Kind)),
		nullableID(record.ResolvedBy.PersonID), nullableID(record.ResolvedBy.AgentID),
		nullableID(record.ResolvedBy.DeviceID), resolvedAt)
	return err
}

func caseVersion(version int) int {
	if version == 0 {
		return 1
	}
	return version
}

func nullableVersion(version int) any {
	if version == 0 {
		return nil
	}
	return version
}

func encodeStringList(values []string) (string, error) {
	if len(values) == 0 {
		return "", nil
	}
	encoded, err := json.Marshal(values)
	if err != nil {
		return "", fmt.Errorf("sqlite: encode case list: %w", err)
	}
	return string(encoded), nil
}

func decodeStringList(value sql.NullString) ([]string, error) {
	if !value.Valid || strings.TrimSpace(value.String) == "" {
		return nil, nil
	}
	var out []string
	if err := json.Unmarshal([]byte(value.String), &out); err != nil {
		return nil, fmt.Errorf("sqlite: decode case list: %w", err)
	}
	return out, nil
}

func scanCase(row rowScanner) (port.CaseRecord, error) {
	var (
		record                                                 port.CaseRecord
		id, actorKind, deviceID, createdAt                     string
		kind, cause, status                                    string
		version                                                int
		personID, agentID, projectID, memoryID, secondMemoryID sql.NullString
		reason, proposedChange, proposedFields                 sql.NullString
		missingFields, proposedForMemoryID                     sql.NullString
		proposedForVersion                                     sql.NullInt64
		resolution, resolutionReason, resolvedKind             sql.NullString
		resolvedPersonID, resolvedAgentID, resolvedDeviceID    sql.NullString
		resolvedAt                                             sql.NullString
	)
	if err := row.Scan(&id, &version, &actorKind, &personID, &agentID, &deviceID, &createdAt,
		&kind, &cause, &projectID, &memoryID, &secondMemoryID, &reason,
		&proposedChange, &proposedFields, &missingFields, &proposedForMemoryID, &proposedForVersion,
		&status, &resolution, &resolutionReason, &resolvedKind, &resolvedPersonID,
		&resolvedAgentID, &resolvedDeviceID, &resolvedAt); err != nil {
		return port.CaseRecord{}, err
	}
	created, err := parseTime(createdAt)
	if err != nil {
		return port.CaseRecord{}, err
	}
	proposed, err := decodeStringList(proposedFields)
	if err != nil {
		return port.CaseRecord{}, err
	}
	missing, err := decodeStringList(missingFields)
	if err != nil {
		return port.CaseRecord{}, err
	}
	record = port.CaseRecord{
		ID:               domain.ID(id),
		Version:          version,
		Actor:            actorFromColumns(actorKind, personID, agentID, deviceID),
		CreatedAt:        created,
		Kind:             domain.CaseKind(kind),
		CauseCode:        domain.CaseCause(cause),
		ProjectID:        idFromNullable(projectID),
		MemoryID:         idFromNullable(memoryID),
		SecondMemoryID:   idFromNullable(secondMemoryID),
		Reason:           stringFromNullable(reason),
		ProposedChange:   stringFromNullable(proposedChange),
		ProposedFields:   proposed,
		MissingFields:    missing,
		Status:           domain.CaseStatus(status),
		Resolution:       domain.CaseResolution(stringFromNullable(resolution)),
		ResolutionReason: stringFromNullable(resolutionReason),
	}
	record.ProposedForMemoryID = idFromNullable(proposedForMemoryID)
	if proposedForVersion.Valid {
		record.ProposedForVersion = int(proposedForVersion.Int64)
	}
	if resolvedKind.Valid {
		record.ResolvedBy = actorFromColumns(resolvedKind.String, resolvedPersonID, resolvedAgentID, stringFromNullable(resolvedDeviceID))
	}
	if resolvedAt.Valid {
		parsed, err := parseTime(resolvedAt.String)
		if err != nil {
			return port.CaseRecord{}, err
		}
		record.ResolvedAt = &parsed
	}
	return record, nil
}

func actorFromColumns(kind string, personID, agentID sql.NullString, deviceID string) domain.Actor {
	return domain.Actor{
		Kind:     domain.ActorKind(kind),
		PersonID: idFromNullable(personID),
		AgentID:  idFromNullable(agentID),
		DeviceID: domain.ID(deviceID),
	}
}

func (t *msTx) InsertCase(ctx context.Context, record port.CaseRecord) error {
	if err := record.Validate(); err != nil {
		return err
	}
	if record.Status != domain.CaseStatusOpen {
		return domain.NewError(domain.CodeInvalidInput, "status", nil)
	}
	return insertCaseTx(ctx, t, record)
}

func insertCaseTx(ctx context.Context, t *msTx, record port.CaseRecord) error {
	proposedFields, err := encodeStringList(record.ProposedFields)
	if err != nil {
		return err
	}
	missingFields, err := encodeStringList(record.MissingFields)
	if err != nil {
		return err
	}
	createdAt, err := formatTime(record.CreatedAt, "created_at")
	if err != nil {
		return err
	}
	resolvedAt, err := nullableTime(record.ResolvedAt, "resolved_at")
	if err != nil {
		return err
	}
	_, err = t.exec(ctx, insertCaseSQL,
		string(record.ID), caseVersion(record.Version), string(record.Actor.Kind),
		nullableID(record.Actor.PersonID), nullableID(record.Actor.AgentID), string(record.Actor.DeviceID),
		createdAt, string(record.Kind), string(record.CauseCode), nullableID(record.ProjectID),
		nullableID(record.MemoryID), nullableID(record.SecondMemoryID),
		nullableString(record.Reason), nullableString(record.ProposedChange),
		nullableString(proposedFields), nullableString(missingFields),
		nullableID(record.ProposedForMemoryID), nullableVersion(record.ProposedForVersion),
		string(record.Status), nullableString(string(record.Resolution)),
		nullableString(record.ResolutionReason), nullableString(string(record.ResolvedBy.Kind)),
		nullableID(record.ResolvedBy.PersonID), nullableID(record.ResolvedBy.AgentID),
		nullableID(record.ResolvedBy.DeviceID), resolvedAt)
	return err
}

// GetCase reads one case by id. A non-empty projectID narrows the read to a
// case of that project: another project's case is reported as not_found,
// never returned.
func (t *msTx) GetCase(ctx context.Context, caseID, projectID domain.ID) (port.CaseRecord, error) {
	if caseID.IsEmpty() {
		return port.CaseRecord{}, domain.NewError(domain.CodeInvalidInput, "case_id", nil)
	}
	query := `SELECT ` + caseColumns + ` FROM pending_cases WHERE id = ?`
	args := []any{string(caseID)}
	if !projectID.IsEmpty() {
		query += ` AND project_id = ?`
		args = append(args, string(projectID))
	}
	rows, err := t.query(ctx, query, args...)
	if err != nil {
		return port.CaseRecord{}, err
	}
	defer rows.Close()
	if !rows.Next() {
		if err := rows.Err(); err != nil {
			return port.CaseRecord{}, fmt.Errorf("sqlite: read case: %w", err)
		}
		return port.CaseRecord{}, domain.NewError(domain.CodeNotFound, "case_id", nil)
	}
	record, err := scanCase(rows)
	if err != nil {
		return port.CaseRecord{}, err
	}
	return record, nil
}

// ListOpenCases returns the open cases ordered by creation time and id. A
// non-empty projectID limits the list to that project; an empty projectID
// lists every project's open cases (pending with no project filter).
func (t *msTx) ListOpenCases(ctx context.Context, projectID domain.ID, kind domain.CaseKind) ([]port.CaseRecord, error) {
	if kind != "" && !kind.Valid() {
		return nil, domain.NewError(domain.CodeInvalidInput, "kind", nil)
	}
	where := []string{"status = 'open'"}
	args := make([]any, 0, 2)
	if !projectID.IsEmpty() {
		// A duplicate case between two global memories belongs to no project
		// and is listed in every project without revealing its origin (§15,
		// D-E6-2).
		where = append(where, "(project_id = ? OR (project_id IS NULL AND kind = 'mechanical' AND cause_code = 'duplicate'))")
		args = append(args, string(projectID))
	}
	if kind != "" {
		where = append(where, "kind = ?")
		args = append(args, string(kind))
	}
	return t.queryCases(ctx, `WHERE `+strings.Join(where, " AND ")+` ORDER BY created_at ASC, id ASC`, args...)
}

// CasesOfMemory returns every case that names the memory, open and closed,
// whether as memory_id or as second_memory_id, ordered by creation time and
// id. A memory with no cases returns an empty slice.
func (t *msTx) CasesOfMemory(ctx context.Context, memoryID domain.ID) ([]port.CaseRecord, error) {
	if memoryID.IsEmpty() {
		return nil, domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	return t.queryCases(ctx,
		`WHERE memory_id = ? OR second_memory_id = ? ORDER BY created_at ASC, id ASC`,
		string(memoryID), string(memoryID))
}

func (t *msTx) FindOpenCaseByCause(ctx context.Context, projectID domain.ID, cause domain.CaseCause, memoryID domain.ID) (port.CaseRecord, error) {
	if !cause.Valid() {
		return port.CaseRecord{}, domain.NewError(domain.CodeInvalidInput, "cause_code", nil)
	}
	if memoryID.IsEmpty() {
		return port.CaseRecord{}, domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	where := []string{"status = 'open'", "cause_code = ?", "memory_id = ?"}
	args := []any{string(cause), string(memoryID)}
	where, args = scopeProject(where, args, projectID)
	return t.queryOneCase(ctx, `WHERE `+strings.Join(where, " AND ")+` ORDER BY created_at ASC, id ASC LIMIT 1`, args...)
}

func (t *msTx) FindOpenCaseByPair(ctx context.Context, projectID domain.ID, firstMemoryID, secondMemoryID domain.ID) (port.CaseRecord, error) {
	if firstMemoryID.IsEmpty() {
		return port.CaseRecord{}, domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	if secondMemoryID.IsEmpty() {
		return port.CaseRecord{}, domain.NewError(domain.CodeInvalidInput, "second_memory_id", nil)
	}
	if firstMemoryID == secondMemoryID {
		return port.CaseRecord{}, domain.NewError(domain.CodeInvalidInput, "second_memory_id", nil)
	}
	where := []string{
		"status = 'open'",
		"kind = 'contradiction'",
		"((memory_id = ? AND second_memory_id = ?) OR (memory_id = ? AND second_memory_id = ?))",
	}
	args := []any{string(firstMemoryID), string(secondMemoryID), string(secondMemoryID), string(firstMemoryID)}
	where, args = scopeProject(where, args, projectID)
	return t.queryOneCase(ctx, `WHERE `+strings.Join(where, " AND ")+` ORDER BY created_at ASC, id ASC LIMIT 1`, args...)
}

// scopeProject narrows a case read to one project. A non-empty projectID never
// sees another project's case; an empty one addresses the cases that belong to
// no project.
func scopeProject(where []string, args []any, projectID domain.ID) ([]string, []any) {
	if projectID.IsEmpty() {
		return append(where, "project_id IS NULL"), args
	}
	return append(where, "project_id = ?"), append(args, string(projectID))
}

func (t *msTx) queryCases(ctx context.Context, suffix string, args ...any) ([]port.CaseRecord, error) {
	rows, err := t.query(ctx, `SELECT `+caseColumns+` FROM pending_cases `+suffix, args...)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]port.CaseRecord, 0)
	for rows.Next() {
		record, err := scanCase(rows)
		if err != nil {
			return nil, err
		}
		out = append(out, record)
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("sqlite: list cases: %w", err)
	}
	return out, nil
}

func (t *msTx) queryOneCase(ctx context.Context, suffix string, args ...any) (port.CaseRecord, error) {
	rows, err := t.query(ctx, `SELECT `+caseColumns+` FROM pending_cases `+suffix, args...)
	if err != nil {
		return port.CaseRecord{}, err
	}
	defer rows.Close()
	if !rows.Next() {
		if err := rows.Err(); err != nil {
			return port.CaseRecord{}, fmt.Errorf("sqlite: read case: %w", err)
		}
		return port.CaseRecord{}, domain.NewError(domain.CodeNotFound, "", nil)
	}
	return scanCase(rows)
}

// MoveOpenCaseVersion moves an open case's proposed_for_version forward to a
// newer version of the same memory, leaving every other field fixed.
func (t *msTx) MoveOpenCaseVersion(ctx context.Context, caseID domain.ID, version int) (port.CaseRecord, error) {
	record, err := t.GetCase(ctx, caseID, "")
	if err != nil {
		return port.CaseRecord{}, err
	}
	var field string
	switch {
	case record.Status != domain.CaseStatusOpen:
		field = "status"
	case record.ProposedForMemoryID.IsEmpty():
		field = "proposed_for_memory_id"
	case version <= record.ProposedForVersion:
		field = "proposed_for_version"
	}
	if field != "" {
		return port.CaseRecord{}, domain.NewError(domain.CodeInvalidInput, field, nil)
	}
	record.Version++
	record.ProposedForVersion = version
	_, err = t.exec(ctx, `UPDATE pending_cases SET version = ?, proposed_for_version = ? WHERE id = ?`,
		record.Version, version, string(record.ID))
	return record, err
}

// CloseCase closes one open case. It reads the case first so a missing case is
// not_found, a closed one is invalid_input on status and a resolution that
// does not belong to the kind is invalid_input on resolution; the update then
// writes the closure and the next record version. memory_deleted clears the
// case load and reason (§14).
func (t *msTx) CloseCase(ctx context.Context, closure port.CaseClosure) (port.CaseRecord, error) {
	if err := closure.Validate(); err != nil {
		return port.CaseRecord{}, err
	}
	rows, err := t.query(ctx, `SELECT `+caseColumns+` FROM pending_cases WHERE id = ?`, string(closure.CaseID))
	if err != nil {
		return port.CaseRecord{}, err
	}
	if !rows.Next() {
		rows.Close()
		if err := rows.Err(); err != nil {
			return port.CaseRecord{}, fmt.Errorf("sqlite: read case: %w", err)
		}
		return port.CaseRecord{}, domain.NewError(domain.CodeNotFound, "case_id", nil)
	}
	record, err := scanCase(rows)
	rows.Close()
	if err != nil {
		return port.CaseRecord{}, err
	}
	if record.Status != domain.CaseStatusOpen {
		return port.CaseRecord{}, domain.NewError(domain.CodeInvalidInput, "status", nil)
	}
	if !closure.Resolution.ValidFor(record.Kind) {
		return port.CaseRecord{}, domain.NewError(domain.CodeInvalidInput, "resolution", nil)
	}

	record.Version++
	record.Status = domain.CaseStatusClosed
	record.Resolution = closure.Resolution
	record.ResolutionReason = closure.ResolutionReason
	record.ResolvedBy = closure.Actor
	resolvedAt := closure.ResolvedAt.UTC()
	record.ResolvedAt = &resolvedAt
	if closure.Resolution == domain.CaseResolutionMemoryDeleted {
		record.ResolutionReason = ""
		record.Reason = ""
		record.ProposedChange = ""
		record.ProposedFields = nil
		record.MissingFields = nil
		record.ProposedForMemoryID = ""
		record.ProposedForVersion = 0
	}
	if err := record.Validate(); err != nil {
		return port.CaseRecord{}, err
	}
	proposedFields, err := encodeStringList(record.ProposedFields)
	if err != nil {
		return port.CaseRecord{}, err
	}
	missingFields, err := encodeStringList(record.MissingFields)
	if err != nil {
		return port.CaseRecord{}, err
	}
	storedResolvedAt, err := formatTime(resolvedAt, "resolved_at")
	if err != nil {
		return port.CaseRecord{}, err
	}
	_, err = t.exec(ctx, `UPDATE pending_cases SET
		version = ?, status = ?, resolution = ?, resolution_reason = ?, reason = ?,
		proposed_change = ?, proposed_fields = ?, missing_fields = ?,
		proposed_for_memory_id = ?, proposed_for_version = ?,
		resolved_by_actor_kind = ?, resolved_by_person_id = ?, resolved_by_agent_id = ?,
		resolved_by_device_id = ?, resolved_at = ?
		WHERE id = ?`,
		record.Version, string(record.Status), nullableString(string(record.Resolution)),
		nullableString(record.ResolutionReason), nullableString(record.Reason),
		nullableString(record.ProposedChange), nullableString(proposedFields), nullableString(missingFields),
		nullableID(record.ProposedForMemoryID), nullableVersion(record.ProposedForVersion),
		string(record.ResolvedBy.Kind), nullableID(record.ResolvedBy.PersonID),
		nullableID(record.ResolvedBy.AgentID), nullableID(record.ResolvedBy.DeviceID),
		storedResolvedAt, string(record.ID))
	if err != nil {
		return port.CaseRecord{}, err
	}
	return record, nil
}

// --- RelationRepository ---

const relationColumns = `id, version, actor_kind, person_id, agent_id, device_id, created_at,
	relation_type, from_memory_id, to_memory_id, reason`

func (t *msTx) InsertRelation(ctx context.Context, record port.RelationRecord) error {
	if err := record.Validate(); err != nil {
		return err
	}
	// A relation with a memory that does not exist is not_found, never a key
	// leak: the check names neither memory's project.
	for _, memoryID := range []domain.ID{record.FromMemoryID, record.ToMemoryID} {
		if err := t.exists(ctx, `SELECT 1 FROM memories WHERE id = ?`, string(memoryID)); err != nil {
			if domain.IsCode(err, domain.CodeNotFound) {
				return domain.NewError(domain.CodeNotFound, "memory_id", nil)
			}
			return err
		}
	}
	createdAt, err := formatTime(record.CreatedAt, "created_at")
	if err != nil {
		return err
	}
	relationVersion := record.Version
	if relationVersion == 0 {
		relationVersion = 1
	}
	_, err = t.exec(ctx, `INSERT INTO relations (`+relationColumns+`)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
		string(record.ID), relationVersion, string(record.Actor.Kind),
		nullableID(record.Actor.PersonID), nullableID(record.Actor.AgentID), string(record.Actor.DeviceID),
		createdAt, string(record.RelationType), string(record.FromMemoryID),
		string(record.ToMemoryID), nullableString(record.Reason))
	return err
}

// ListRelations returns the relations touching memoryID visible from
// projectID: both memories must be of that project or global. An empty
// projectID sees only global memories, so another project never sees a
// relation that names its memory.
func (t *msTx) ListRelations(ctx context.Context, memoryID, projectID domain.ID) ([]port.RelationRecord, error) {
	if memoryID.IsEmpty() {
		return nil, domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	where, args := visibleMemoryCondition("mf", projectID)
	whereTo, argsTo := visibleMemoryCondition("mt", projectID)
	args = append(args, argsTo...)
	args = append(args, string(memoryID), string(memoryID))
	rows, err := t.query(ctx, `SELECT r.id, r.version, r.actor_kind, r.person_id, r.agent_id, r.device_id,
		r.created_at, r.relation_type, r.from_memory_id, r.to_memory_id, r.reason
		FROM relations r
		JOIN memories mf ON mf.id = r.from_memory_id
		JOIN memories mt ON mt.id = r.to_memory_id
		WHERE `+where+` AND `+whereTo+`
			AND (r.from_memory_id = ? OR r.to_memory_id = ?)
		ORDER BY r.created_at ASC, r.id ASC`, args...)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]port.RelationRecord, 0)
	for rows.Next() {
		var (
			record                                 port.RelationRecord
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
		record = port.RelationRecord{
			ID:           domain.ID(id),
			Version:      version,
			Actor:        actorFromColumns(actorKind, personID, agentID, deviceID),
			CreatedAt:    created,
			RelationType: domain.RelationType(relationType),
			FromMemoryID: domain.ID(fromMemoryID),
			ToMemoryID:   domain.ID(toMemoryID),
			Reason:       stringFromNullable(reason),
		}
		out = append(out, record)
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("sqlite: list relations: %w", err)
	}
	return out, nil
}

// visibleMemoryCondition is the visibility predicate of a memory alias for a
// project read: a project memory is visible only to its own project and a
// global memory to every project; no project filter sees only global memories.
func visibleMemoryCondition(alias string, projectID domain.ID) (string, []any) {
	if projectID.IsEmpty() {
		return alias + ".scope = 'global'", nil
	}
	return "(" + alias + ".scope = 'global' OR " + alias + ".project_id = ?)", []any{string(projectID)}
}

// --- EvidenceRepository ---

const evidenceColumns = `id, version, actor_kind, person_id, agent_id, device_id, created_at,
	memory_id, added_at_version, kind, origin, command, exit_code, "commit", captured_at,
	file_path, fingerprint, excerpt, url, source_name, source_version, retrieved_at`

func (t *msTx) InsertEvidence(ctx context.Context, record port.EvidenceRecord) error {
	if err := record.Validate(); err != nil {
		return err
	}
	// The memory and the exact version the evidence is added to must exist;
	// a missing one is not_found and writes nothing.
	if err := t.exists(ctx,
		`SELECT 1 FROM memory_versions WHERE memory_id = ? AND version_number = ?`,
		string(record.MemoryID), record.AddedAtVersion); err != nil {
		if domain.IsCode(err, domain.CodeNotFound) {
			return domain.NewError(domain.CodeNotFound, "added_at_version", nil)
		}
		return err
	}
	createdAt, err := formatTime(record.CreatedAt, "created_at")
	if err != nil {
		return err
	}
	capturedAt, err := nullableTime(record.CapturedAt, "captured_at")
	if err != nil {
		return err
	}
	retrievedAt, err := nullableTime(record.RetrievedAt, "retrieved_at")
	if err != nil {
		return err
	}
	var exitCode any
	if record.ExitCode != nil {
		exitCode = *record.ExitCode
	}
	evidenceVersion := record.Version
	if evidenceVersion == 0 {
		evidenceVersion = 1
	}
	_, err = t.exec(ctx, `INSERT INTO evidence (`+evidenceColumns+`)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
		string(record.ID), evidenceVersion, string(record.Actor.Kind),
		nullableID(record.Actor.PersonID), nullableID(record.Actor.AgentID), string(record.Actor.DeviceID),
		createdAt, string(record.MemoryID), record.AddedAtVersion, string(record.Kind), string(record.Origin),
		nullableString(record.Command), exitCode, nullableString(record.Commit), capturedAt,
		nullableString(record.FilePath), nullableString(record.Fingerprint), nullableString(record.Excerpt),
		nullableString(record.URL), nullableString(record.SourceName), nullableString(record.SourceVersion),
		retrievedAt)
	return err
}

// ListEvidence returns the evidence of memoryID visible from projectID: the
// memory must be of that project or global, so another project never reads
// its evidence. An empty projectID sees only a global memory.
func (t *msTx) ListEvidence(ctx context.Context, memoryID, projectID domain.ID) ([]port.EvidenceRecord, error) {
	if memoryID.IsEmpty() {
		return nil, domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	visibility, visArgs := visibleMemoryCondition("m", projectID)
	args := append([]any{}, visArgs...)
	args = append(args, string(memoryID))
	rows, err := t.query(ctx, `SELECT e.id, e.version, e.actor_kind, e.person_id, e.agent_id, e.device_id,
		e.created_at, e.memory_id, e.added_at_version, e.kind, e.origin, e.command, e.exit_code,
		e."commit", e.captured_at, e.file_path, e.fingerprint, e.excerpt, e.url, e.source_name,
		e.source_version, e.retrieved_at
		FROM evidence e
		JOIN memories m ON m.id = e.memory_id
		WHERE `+visibility+` AND e.memory_id = ?
		ORDER BY e.added_at_version ASC, e.created_at ASC, e.id ASC`, args...)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]port.EvidenceRecord, 0)
	for rows.Next() {
		var (
			record                                    port.EvidenceRecord
			id, actorKind, deviceID, createdAt        string
			personID, agentID                         sql.NullString
			memoryIDValue, kind, origin               string
			addedAtVersion, version                   int
			command, commit, capturedAt               sql.NullString
			exitCode                                  sql.NullInt64
			filePath, fingerprint, excerpt            sql.NullString
			url, sourceName, sourceVersion, retrieved sql.NullString
		)
		if err := rows.Scan(&id, &version, &actorKind, &personID, &agentID, &deviceID, &createdAt,
			&memoryIDValue, &addedAtVersion, &kind, &origin, &command, &exitCode, &commit,
			&capturedAt, &filePath, &fingerprint, &excerpt, &url, &sourceName, &sourceVersion,
			&retrieved); err != nil {
			return nil, fmt.Errorf("sqlite: scan evidence: %w", err)
		}
		created, err := parseTime(createdAt)
		if err != nil {
			return nil, err
		}
		record = port.EvidenceRecord{
			ID:             domain.ID(id),
			Version:        version,
			Actor:          actorFromColumns(actorKind, personID, agentID, deviceID),
			CreatedAt:      created,
			MemoryID:       domain.ID(memoryIDValue),
			AddedAtVersion: addedAtVersion,
			Kind:           domain.EvidenceKind(kind),
			Origin:         domain.EvidenceOrigin(origin),
			Command:        stringFromNullable(command),
			Commit:         stringFromNullable(commit),
			FilePath:       stringFromNullable(filePath),
			Fingerprint:    stringFromNullable(fingerprint),
			Excerpt:        stringFromNullable(excerpt),
			URL:            stringFromNullable(url),
			SourceName:     stringFromNullable(sourceName),
			SourceVersion:  stringFromNullable(sourceVersion),
		}
		if exitCode.Valid {
			value := int(exitCode.Int64)
			record.ExitCode = &value
		}
		if capturedAt.Valid {
			parsed, err := parseTime(capturedAt.String)
			if err != nil {
				return nil, err
			}
			record.CapturedAt = &parsed
		}
		if retrieved.Valid {
			parsed, err := parseTime(retrieved.String)
			if err != nil {
				return nil, err
			}
			record.RetrievedAt = &parsed
		}
		out = append(out, record)
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("sqlite: list evidence: %w", err)
	}
	return out, nil
}

// VersionConfirmed implements ConfirmationRepository. Only a confirmation of
// one of the actions that confirm a version proves it: approve_decision,
// approve_memory, approve_change or confirm_global. A confirmation of resolve
// or of another action, of another version or of another memory does not
// count (§5).
func (t *msTx) VersionConfirmed(ctx context.Context, memoryID domain.ID, memoryVersion int) (bool, error) {
	if memoryID.IsEmpty() || memoryVersion < 1 {
		return false, nil
	}
	rows, err := t.query(ctx, `SELECT 1 FROM user_confirmations uc
		JOIN memory_versions v ON v.memory_id = uc.memory_id AND v.version_number = uc.memory_version
		WHERE uc.memory_id = ? AND uc.memory_version = ?
			AND (uc.action IN ('approve_decision', 'approve_memory', 'approve_change')
				OR (uc.action = 'confirm_global' AND v.provenance_level <> 'cited'))
		LIMIT 1`, string(memoryID), memoryVersion)
	if err != nil {
		return false, err
	}
	found := rows.Next()
	rows.Close()
	if err := rows.Err(); err != nil {
		return false, fmt.Errorf("sqlite: read version confirmation: %w", err)
	}
	return found, nil
}

// OpenContradictionLabels returns the open contradiction cases touching one of
// the memories, as visible from projectID. A case belongs to the project of
// its project-side memory (or to no project when both memories are global), so
// a non-empty projectID sees its own cases and the cases that belong to no
// project, and an empty projectID (the visibility of a global memory) sees only
// the cases that belong to no project: another project's case is never
// returned. The pair comes back as stored, so the caller sees the unordered
// pair the case carries.
func (t *msTx) OpenContradictionLabels(ctx context.Context, projectID domain.ID, memoryIDs []domain.ID) ([]port.ContradictionLabel, error) {
	out := make([]port.ContradictionLabel, 0)
	ids := make([]string, 0, len(memoryIDs))
	for _, id := range memoryIDs {
		if !id.IsEmpty() {
			ids = append(ids, string(id))
		}
	}
	if len(ids) == 0 {
		return out, nil
	}
	placeholders := strings.TrimSuffix(strings.Repeat("?, ", len(ids)), ", ")
	where := []string{"status = 'open'", "kind = 'contradiction'"}
	args := make([]any, 0, 2*len(ids)+1)
	if projectID.IsEmpty() {
		where = append(where, "project_id IS NULL")
	} else {
		where = append(where, "(project_id = ? OR project_id IS NULL)")
		args = append(args, string(projectID))
	}
	where = append(where, "(memory_id IN ("+placeholders+") OR second_memory_id IN ("+placeholders+"))")
	for _, id := range ids {
		args = append(args, id)
	}
	for _, id := range ids {
		args = append(args, id)
	}
	rows, err := t.query(ctx, `SELECT id, memory_id, second_memory_id, COALESCE(reason, '')
		FROM pending_cases
		WHERE `+strings.Join(where, " AND ")+`
		ORDER BY created_at ASC, id ASC`, args...)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	for rows.Next() {
		var caseID, memoryID, secondMemoryID, reason string
		if err := rows.Scan(&caseID, &memoryID, &secondMemoryID, &reason); err != nil {
			return nil, fmt.Errorf("sqlite: scan contradiction label: %w", err)
		}
		out = append(out, port.ContradictionLabel{
			CaseID:         domain.ID(caseID),
			MemoryID:       domain.ID(memoryID),
			SecondMemoryID: domain.ID(secondMemoryID),
			Reason:         reason,
		})
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("sqlite: list contradiction labels: %w", err)
	}
	return out, nil
}
