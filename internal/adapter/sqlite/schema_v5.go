package sqlite

import (
	"context"
	"database/sql"
	"fmt"
)

// schemaV5 is what E6 adds to E4 (§3, §9): the code state per file of a
// version in code_state_files, the informative commit of memory_versions, the
// mechanical duplicate case as one open case per unordered pair
// (memory_id, second_memory_id) like contradiction, and the rebuild of the
// text index that the schema's new version carries. Every statement runs
// inside the migration's single transaction, so a failure leaves the file as
// it was.
var schemaV5 = []string{
	// --- pending_cases: duplicate is one open case per unordered pair ---
	// relations_no_open_contradiction reads pending_cases, so it is dropped
	// and recreated unchanged around the rebuild.
	`DROP TRIGGER relations_no_open_contradiction`,
	`DROP TRIGGER pending_cases_immutable_delete`,
	`DROP TRIGGER pending_cases_open_immutable_update`,
	`DROP TRIGGER pending_cases_closed_immutable_update`,
	`CREATE TABLE pending_cases_v5 (
		id TEXT PRIMARY KEY NOT NULL CONSTRAINT ck_id CHECK (id <> ''),
		version INTEGER NOT NULL CONSTRAINT ck_version CHECK (version >= 1),
		actor_kind TEXT NOT NULL CONSTRAINT ck_actor_kind CHECK (actor_kind IN ('person', 'agent', 'mnemora')),
		person_id TEXT,
		agent_id TEXT,
		device_id TEXT NOT NULL CONSTRAINT ck_device_id CHECK (device_id <> ''),
		created_at TEXT NOT NULL ` + tsCheck("created_at") + `,
		kind TEXT NOT NULL CONSTRAINT ck_kind CHECK (kind IN ('approval', 'contradiction', 'mechanical', 'succession')),
		cause_code TEXT NOT NULL CONSTRAINT ck_cause_code CHECK (cause_code IN (
			'duplicate', 'broken_reference', 'entity_missing', 'incomplete_memory',
			'unconfirmed_decision', 'confirmed_decision_change', 'global_scope', 'voluntary_proposal',
			'deletion_succession', 'contradiction')),
		project_id TEXT REFERENCES projects(id),
		memory_id TEXT,
		second_memory_id TEXT,
		reason TEXT,
		proposed_change TEXT,
		proposed_fields TEXT,
		missing_fields TEXT,
		proposed_for_memory_id TEXT,
		proposed_for_version INTEGER,
		status TEXT NOT NULL CONSTRAINT ck_status CHECK (status IN ('open', 'closed')),
		resolution TEXT CONSTRAINT ck_resolution CHECK (resolution IS NULL OR resolution IN (
			'cause_gone', 'memory_deleted', 'approved', 'rejected', 'dissolved', 'replaced', 'corrected')),
		resolution_reason TEXT,
		resolved_by_actor_kind TEXT CONSTRAINT ck_resolved_by_actor_kind CHECK (
			resolved_by_actor_kind IS NULL OR resolved_by_actor_kind IN ('person', 'agent', 'mnemora')),
		resolved_by_person_id TEXT,
		resolved_by_agent_id TEXT,
		resolved_by_device_id TEXT,
		resolved_at TEXT ` + tsCheckOptional("resolved_at") + `,
		CONSTRAINT ck_actor CHECK (
			(actor_kind = 'person' AND person_id IS NOT NULL AND person_id <> '') OR
			(actor_kind <> 'person' AND person_id IS NULL)
		),
		CONSTRAINT ck_agent_id CHECK (
			(actor_kind = 'agent' AND agent_id IS NOT NULL AND agent_id <> '') OR
			(actor_kind <> 'agent' AND agent_id IS NULL)
		),
		CONSTRAINT ck_cause_code_pair CHECK (
			(kind = 'mechanical' AND cause_code IN ('duplicate', 'broken_reference', 'entity_missing', 'incomplete_memory')) OR
			(kind = 'approval' AND cause_code IN ('unconfirmed_decision', 'confirmed_decision_change', 'global_scope', 'voluntary_proposal')) OR
			(kind = 'succession' AND cause_code = 'deletion_succession') OR
			(kind = 'contradiction' AND cause_code = 'contradiction')
		),
		CONSTRAINT ck_memory_id CHECK (
			kind NOT IN ('approval', 'succession') OR memory_id IS NOT NULL
		),
		-- A contradiction names two distinct memories. The mechanical duplicate
		-- pair is enforced for new rows by a trigger below, never against the
		-- legacy rows a valid v4 file may hold (§13, D-E6-4).
		CONSTRAINT ck_second_memory_id CHECK (
			kind <> 'contradiction' OR (memory_id IS NOT NULL AND second_memory_id IS NOT NULL AND memory_id <> second_memory_id)
		),
		-- A contradiction carries the reason the client declared, except when
		-- the case is closed: deletion blanks the text of a closed case only
		-- inside the authorised window, which the trigger below enforces.
		CONSTRAINT ck_reason CHECK (
			kind <> 'contradiction' OR
			(reason IS NOT NULL AND trim(reason) <> '') OR
			(status = 'closed' AND resolution = 'memory_deleted' AND reason IS NULL) OR
			(status = 'closed' AND reason IS NULL AND resolution_reason IS NULL
				AND proposed_change IS NULL AND proposed_fields IS NULL AND missing_fields IS NULL)
		),
		CONSTRAINT ck_proposed_for CHECK (
			(proposed_for_memory_id IS NULL AND proposed_for_version IS NULL) OR
			(proposed_for_memory_id IS NOT NULL AND proposed_for_version IS NOT NULL AND proposed_for_version >= 1)
		),
		CONSTRAINT ck_resolution_pair CHECK (
			(status = 'open' AND resolution IS NULL) OR
			(status = 'closed' AND resolution IS NOT NULL AND (
				(kind = 'mechanical' AND resolution IN ('cause_gone', 'memory_deleted')) OR
				(kind = 'approval' AND resolution IN ('approved', 'rejected', 'memory_deleted', 'cause_gone')) OR
				(kind = 'succession' AND resolution IN ('approved', 'rejected', 'memory_deleted')) OR
				(kind = 'contradiction' AND resolution IN ('dissolved', 'replaced', 'corrected', 'memory_deleted'))
			))
		),
		CONSTRAINT ck_resolution_reason CHECK (
			(status = 'open' AND resolution_reason IS NULL) OR
			(status = 'closed' AND (
				(resolution = 'memory_deleted' AND resolution_reason IS NULL
					AND reason IS NULL AND proposed_change IS NULL
					AND proposed_fields IS NULL AND missing_fields IS NULL
					AND proposed_for_memory_id IS NULL AND proposed_for_version IS NULL
					AND (kind <> 'contradiction' OR (memory_id IS NOT NULL AND second_memory_id IS NOT NULL))) OR
				(resolution IS NOT NULL AND resolution <> 'memory_deleted'
					AND resolution_reason IS NOT NULL AND trim(resolution_reason) <> '') OR
				(resolution IS NOT NULL AND resolution_reason IS NULL
					AND reason IS NULL AND proposed_change IS NULL
					AND proposed_fields IS NULL AND missing_fields IS NULL)
			))
		),
		CONSTRAINT ck_resolved_at CHECK (
			(status = 'open' AND resolved_at IS NULL) OR
			(status = 'closed' AND resolved_at IS NOT NULL)
		),
		CONSTRAINT ck_resolved_by_actor_kind_pair CHECK (
			(status = 'open' AND resolved_by_actor_kind IS NULL) OR
			(status = 'closed' AND resolved_by_actor_kind IS NOT NULL)
		),
		CONSTRAINT ck_resolved_by_device_id CHECK (
			(status = 'open' AND resolved_by_device_id IS NULL) OR
			(status = 'closed' AND resolved_by_device_id IS NOT NULL AND resolved_by_device_id <> '')
		),
		CONSTRAINT ck_resolved_by_person_id CHECK (
			(status = 'closed' AND resolved_by_actor_kind = 'person' AND resolved_by_person_id IS NOT NULL AND resolved_by_person_id <> '') OR
			(status = 'closed' AND resolved_by_actor_kind <> 'person' AND resolved_by_person_id IS NULL) OR
			(status = 'open' AND resolved_by_actor_kind IS NULL AND resolved_by_person_id IS NULL)
		),
		CONSTRAINT ck_resolved_by_agent_id CHECK (
			(status = 'closed' AND resolved_by_actor_kind = 'agent' AND resolved_by_agent_id IS NOT NULL AND resolved_by_agent_id <> '') OR
			(status = 'closed' AND resolved_by_actor_kind <> 'agent' AND resolved_by_agent_id IS NULL) OR
			(status = 'open' AND resolved_by_actor_kind IS NULL AND resolved_by_agent_id IS NULL)
		)
	) STRICT`,
	`INSERT INTO pending_cases_v5 (id, version, actor_kind, person_id, agent_id, device_id, created_at,
		kind, cause_code, project_id, memory_id, second_memory_id, reason, proposed_change,
		proposed_fields, missing_fields, proposed_for_memory_id, proposed_for_version, status,
		resolution, resolution_reason, resolved_by_actor_kind, resolved_by_person_id,
		resolved_by_agent_id, resolved_by_device_id, resolved_at)
		SELECT id, version, actor_kind, person_id, agent_id, device_id, created_at,
			kind, cause_code, project_id, memory_id, second_memory_id, reason, proposed_change,
			proposed_fields, missing_fields, proposed_for_memory_id, proposed_for_version, status,
			resolution, resolution_reason, resolved_by_actor_kind, resolved_by_person_id,
			resolved_by_agent_id, resolved_by_device_id, resolved_at
		FROM pending_cases`,
	`DROP TABLE pending_cases`,
	`ALTER TABLE pending_cases_v5 RENAME TO pending_cases`,

	// At most one open case per (kind, cause_code, memory_id). The mechanical
	// duplicate case is excluded here because it is one per unordered pair.
	`CREATE UNIQUE INDEX pending_cases_open_cause ON pending_cases(kind, cause_code, memory_id)
		WHERE status = 'open' AND kind <> 'contradiction'
			AND NOT (kind = 'mechanical' AND cause_code = 'duplicate')`,
	// In contradiction, at most one open case per unordered pair. The
	// mechanical duplicate case gets the same rule from an insert trigger
	// below, so a legacy v4 file with reversed open duplicate rows migrates.
	`CREATE UNIQUE INDEX pending_cases_open_pair ON pending_cases(
		min(memory_id, second_memory_id), max(memory_id, second_memory_id))
		WHERE status = 'open' AND kind = 'contradiction'`,
	`CREATE INDEX pending_cases_open_project ON pending_cases(project_id, created_at)
		WHERE status = 'open'`,
	`CREATE INDEX pending_cases_memory ON pending_cases(memory_id)`,
	`CREATE INDEX pending_cases_second_memory ON pending_cases(second_memory_id)`,

	`CREATE TRIGGER pending_cases_immutable_delete
		BEFORE DELETE ON pending_cases
		BEGIN
			SELECT RAISE(ABORT, 'immutable: pending_cases');
		END`,

	`CREATE TRIGGER pending_cases_open_immutable_update
		BEFORE UPDATE ON pending_cases
		WHEN OLD.status = 'open' AND NOT (
			(NEW.status = 'closed' OR (NEW.status = 'open'
				AND OLD.proposed_for_memory_id IS NOT NULL AND OLD.proposed_for_version IS NOT NULL
				AND NEW.proposed_for_version > OLD.proposed_for_version AND NEW.version > OLD.version
				AND NEW.proposed_for_memory_id IS OLD.proposed_for_memory_id
				AND NEW.reason IS OLD.reason AND NEW.proposed_change IS OLD.proposed_change
				AND NEW.proposed_fields IS OLD.proposed_fields AND NEW.missing_fields IS OLD.missing_fields
				AND NEW.resolution IS OLD.resolution AND NEW.resolution_reason IS OLD.resolution_reason
				AND NEW.resolved_by_actor_kind IS OLD.resolved_by_actor_kind
				AND NEW.resolved_by_person_id IS OLD.resolved_by_person_id
				AND NEW.resolved_by_agent_id IS OLD.resolved_by_agent_id
				AND NEW.resolved_by_device_id IS OLD.resolved_by_device_id
				AND NEW.resolved_at IS OLD.resolved_at))
			AND NEW.id = OLD.id AND NEW.kind = OLD.kind AND NEW.cause_code = OLD.cause_code
			AND COALESCE(NEW.project_id, '') = COALESCE(OLD.project_id, '')
			AND COALESCE(NEW.memory_id, '') = COALESCE(OLD.memory_id, '')
			AND COALESCE(NEW.second_memory_id, '') = COALESCE(OLD.second_memory_id, '')
			AND COALESCE(NEW.created_at, '') = COALESCE(OLD.created_at, '')
			AND NEW.actor_kind = OLD.actor_kind
			AND COALESCE(NEW.person_id, '') = COALESCE(OLD.person_id, '')
			AND COALESCE(NEW.agent_id, '') = COALESCE(OLD.agent_id, '')
			AND COALESCE(NEW.device_id, '') = COALESCE(OLD.device_id, '')
		)
		BEGIN
			SELECT RAISE(ABORT, 'immutable: pending_cases');
		END`,

	`CREATE TRIGGER pending_cases_closed_immutable_update
		BEFORE UPDATE ON pending_cases
		WHEN OLD.status = 'closed' AND NOT (
			(` + deletionAuthorised + `)
			AND (NEW.version = OLD.version OR NEW.version = OLD.version + 1)
			AND NEW.id IS OLD.id AND NEW.kind IS OLD.kind AND NEW.cause_code IS OLD.cause_code
			AND NEW.status IS OLD.status
			AND NEW.resolution IS OLD.resolution
			AND NEW.resolved_by_actor_kind IS OLD.resolved_by_actor_kind
			AND NEW.resolved_by_person_id IS OLD.resolved_by_person_id
			AND NEW.resolved_by_agent_id IS OLD.resolved_by_agent_id
			AND NEW.resolved_by_device_id IS OLD.resolved_by_device_id
			AND NEW.resolved_at IS OLD.resolved_at
			AND COALESCE(NEW.project_id, '') = COALESCE(OLD.project_id, '')
			AND COALESCE(NEW.memory_id, '') = COALESCE(OLD.memory_id, '')
			AND COALESCE(NEW.second_memory_id, '') = COALESCE(OLD.second_memory_id, '')
			AND COALESCE(NEW.created_at, '') = COALESCE(OLD.created_at, '')
			AND NEW.actor_kind IS OLD.actor_kind
			AND NEW.person_id IS OLD.person_id
			AND NEW.agent_id IS OLD.agent_id
			AND NEW.device_id IS OLD.device_id
			AND NEW.reason IS NULL AND NEW.proposed_change IS NULL
			AND NEW.proposed_fields IS NULL AND NEW.missing_fields IS NULL
			AND NEW.resolution_reason IS NULL
			AND (
				(NEW.proposed_for_memory_id IS OLD.proposed_for_memory_id
					AND NEW.proposed_for_version IS OLD.proposed_for_version)
				OR (NEW.proposed_for_memory_id IS NULL AND NEW.proposed_for_version IS NULL)
			)
		)
		BEGIN
			SELECT RAISE(ABORT, 'immutable: pending_cases');
		END`,

	`CREATE TRIGGER relations_no_open_contradiction
		BEFORE INSERT ON relations
		WHEN NEW.relation_type = 'contradicts' AND EXISTS (
			SELECT 1 FROM pending_cases
			WHERE kind = 'contradiction' AND status = 'open'
				AND ((memory_id = NEW.from_memory_id AND second_memory_id = NEW.to_memory_id)
					OR (memory_id = NEW.to_memory_id AND second_memory_id = NEW.from_memory_id))
		)
		BEGIN
			SELECT RAISE(ABORT, 'constraint: relation_type');
		END`,

	// The memory columns of a pending case carry no foreign key since v4:
	// these triggers keep the guarantee that an insert names an existing
	// memory and that a new closed case carries its resolution reason.
	`CREATE TRIGGER pending_cases_memory_exists_insert
		AFTER INSERT ON pending_cases
		WHEN (NEW.memory_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM memories WHERE id = NEW.memory_id))
			OR (NEW.second_memory_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM memories WHERE id = NEW.second_memory_id))
			OR (NEW.proposed_for_memory_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM memories WHERE id = NEW.proposed_for_memory_id))
		BEGIN
			SELECT RAISE(ABORT, 'foreign_key: memory_id');
		END`,

	`CREATE TRIGGER pending_cases_closed_insert_requires_reason
		BEFORE INSERT ON pending_cases
		WHEN NEW.status = 'closed' AND NEW.resolution IS NOT NULL
			AND NEW.resolution <> 'memory_deleted'
			AND (NEW.resolution_reason IS NULL OR trim(NEW.resolution_reason) = '')
		BEGIN
			SELECT RAISE(ABORT, 'check: ck_resolution_reason');
		END`,

	// A new open mechanical duplicate case names a mandatory distinct pair of
	// memories (§3, §13), as port.CaseRecord.Validate requires. The rule is a
	// trigger, not a table CHECK, so the rows a valid v4 file may hold are
	// copied untouched.
	`CREATE TRIGGER pending_cases_duplicate_pair_insert
		BEFORE INSERT ON pending_cases
		WHEN NEW.kind = 'mechanical' AND NEW.cause_code = 'duplicate' AND NEW.status = 'open'
			AND (NEW.memory_id IS NULL OR NEW.second_memory_id IS NULL
				OR NEW.memory_id = NEW.second_memory_id)
		BEGIN
			SELECT RAISE(ABORT, 'check: ck_second_memory_id');
		END`,

	// At most one open mechanical duplicate case per unordered pair, and never
	// one sharing the pair with another open case of the pair (§3, §13, D-E6-4):
	// a new duplicate case collides with an open contradiction or duplicate
	// that shares the pair, in either order. A legacy duplicate with no pair or
	// a self pair shares no pair with anyone, so it never blocks a new row.
	// The rule is an insert trigger, so legacy v4 rows stay as they are.
	`CREATE TRIGGER pending_cases_duplicate_unique_insert
		BEFORE INSERT ON pending_cases
		WHEN NEW.kind = 'mechanical' AND NEW.cause_code = 'duplicate' AND NEW.status = 'open'
			AND NEW.memory_id IS NOT NULL AND NEW.second_memory_id IS NOT NULL
			AND EXISTS (
				SELECT 1 FROM pending_cases
				WHERE status = 'open'
					AND (kind = 'contradiction' OR (kind = 'mechanical' AND cause_code = 'duplicate'))
					AND ((memory_id = NEW.memory_id AND second_memory_id = NEW.second_memory_id)
						OR (memory_id = NEW.second_memory_id AND second_memory_id = NEW.memory_id))
			)
		BEGIN
			SELECT RAISE(ABORT, 'constraint: second_memory_id');
		END`,

	// A new open contradiction never shares its unordered pair with an open
	// mechanical duplicate (§3, §13): it aborts with the message the shared
	// unique index gave, so the port error is invalid_input on memory_id.
	`CREATE TRIGGER pending_cases_contradiction_pair_insert
		BEFORE INSERT ON pending_cases
		WHEN NEW.kind = 'contradiction' AND NEW.status = 'open'
			AND EXISTS (
				SELECT 1 FROM pending_cases
				WHERE status = 'open' AND kind = 'mechanical' AND cause_code = 'duplicate'
					AND ((memory_id = NEW.memory_id AND second_memory_id = NEW.second_memory_id)
						OR (memory_id = NEW.second_memory_id AND second_memory_id = NEW.memory_id))
			)
		BEGIN
			SELECT RAISE(ABORT, 'constraint: memory_id');
		END`,

	// --- memory_versions: the informative commit of the version ---
	`ALTER TABLE memory_versions ADD COLUMN "commit" TEXT`,

	// --- code_state_files: the fingerprint of each relevant file of a version ---
	`CREATE TABLE code_state_files (
		memory_version_id TEXT NOT NULL REFERENCES memory_versions(id)
			CONSTRAINT ck_memory_version_id CHECK (memory_version_id <> ''),
		file_path TEXT NOT NULL CONSTRAINT ck_file_path CHECK (trim(file_path) <> ''),
		fingerprint TEXT NOT NULL CONSTRAINT ck_fingerprint CHECK (trim(fingerprint) <> ''),
		PRIMARY KEY (memory_version_id, file_path)
	) STRICT`,

	`CREATE TRIGGER code_state_files_immutable_update
		BEFORE UPDATE ON code_state_files
		BEGIN
			SELECT RAISE(ABORT, 'immutable: code_state_files');
		END`,

	`CREATE TRIGGER code_state_files_immutable_delete
		BEFORE DELETE ON code_state_files
		WHEN NOT (` + deletionAuthorised + `)
		BEGIN
			SELECT RAISE(ABORT, 'immutable: code_state_files');
		END`,

	// --- text index: rebuilt from the stored versions so the new schema
	// carries an index built by the same code that wrote the versions ---
	`DROP TABLE memory_search`,
	`CREATE VIRTUAL TABLE memory_search USING fts5(
		content, retrieval_cue, memory_id UNINDEXED, version_number UNINDEXED,
		tokenize = 'unicode61 remove_diacritics 2')`,
	`INSERT INTO memory_search(memory_search, rank) VALUES('secure-delete', 1)`,
	`INSERT INTO memory_search(memory_id, version_number, content, retrieval_cue)
		SELECT memory_id, version_number, content, COALESCE(retrieval_cue, '')
		FROM memory_versions`,
}

// applyV5Schema brings a schema V4 transaction to V5 inside the migration's
// single transaction, so a failure leaves the file as it was.
func applyV5Schema(ctx context.Context, tx *sql.Tx) error {
	for _, statement := range schemaV5 {
		if _, err := tx.ExecContext(ctx, statement); err != nil {
			return fmt.Errorf("sqlite: migrate schema: %w", err)
		}
	}
	return nil
}
