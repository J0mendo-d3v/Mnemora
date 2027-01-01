package sqlite

import (
	"context"
	"database/sql"
	"fmt"
)

// schemaV4 is what E5 adds to E3 (§3, §14): the immutable deletion marks
// registry, the rebuild of pending_cases and memories so a memory can be
// deleted while a case or a proposal still names it, the window that blanks
// the text of an already closed case, and the rebuild of the text index with
// its secure deletion option. Every guarantee the old foreign keys gave is
// kept by the insert triggers below, which refuse a row naming a memory that
// does not exist.
var schemaV4 = []string{
	// --- pending_cases: drop the memory foreign keys, keep every other rule ---
	// relations_no_open_contradiction reads pending_cases, so it is dropped
	// and recreated unchanged around the rebuild.
	`DROP TRIGGER relations_no_open_contradiction`,
	`DROP TRIGGER pending_cases_immutable_delete`,
	`DROP TRIGGER pending_cases_open_immutable_update`,
	`DROP TRIGGER pending_cases_closed_immutable_update`,
	`CREATE TABLE pending_cases_v4 (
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
		-- A closed case normally carries resolution_reason. A case closed by
		-- deletion carries none and drops its load; an already closed case
		-- whose text was blanked inside the authorised window keeps its
		-- resolution and carries no text at all. Any other blank combination
		-- is refused here and the closed-case trigger refuses it outside the
		-- window.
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
	`INSERT INTO pending_cases_v4 (id, version, actor_kind, person_id, agent_id, device_id, created_at,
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
	`ALTER TABLE pending_cases_v4 RENAME TO pending_cases`,

	`CREATE UNIQUE INDEX pending_cases_open_cause ON pending_cases(kind, cause_code, memory_id)
		WHERE status = 'open' AND kind <> 'contradiction'`,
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

	// A closed case is immutable except inside E5's authorised deletion
	// window, and even there the only change allowed is clearing its text:
	// resolution, resolver, dates, identity and memory ids stay fixed.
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

	// --- deletion_marks ---
	`CREATE TABLE deletion_marks (
		memory_id TEXT PRIMARY KEY NOT NULL CONSTRAINT ck_memory_id CHECK (memory_id <> ''),
		memory_type TEXT CONSTRAINT ck_memory_type CHECK (memory_type IS NULL OR memory_type IN ('episodic', 'semantic', 'procedural', 'decision', 'state')),
		scope TEXT NOT NULL CONSTRAINT ck_scope CHECK (scope IN ('project', 'global')),
		project_id TEXT,
		origin_project_id TEXT,
		created_at TEXT NOT NULL ` + tsCheck("created_at") + `,
		created_by_actor_kind TEXT NOT NULL CONSTRAINT ck_created_by_actor_kind CHECK (created_by_actor_kind IN ('person', 'agent', 'mnemora')),
		created_by_person_id TEXT,
		created_by_agent_id TEXT,
		created_by_device_id TEXT NOT NULL CONSTRAINT ck_created_by_device_id CHECK (created_by_device_id <> ''),
		last_status TEXT NOT NULL CONSTRAINT ck_last_status CHECK (last_status IN ('preliminary', 'active', 'superseded', 'expired')),
		provenance_level TEXT NOT NULL CONSTRAINT ck_provenance_level CHECK (provenance_level IN ('selected', 'cited', 'declared')),
		authority TEXT NOT NULL CONSTRAINT ck_authority CHECK (authority IN ('user_confirmed', 'user_cited', 'agent_declared')),
		version_count INTEGER NOT NULL CONSTRAINT ck_version_count CHECK (version_count >= 1),
		valid_from TEXT NOT NULL ` + tsCheck("valid_from") + `,
		valid_until TEXT ` + tsCheckOptional("valid_until") + `,
		replaced_memory_ids TEXT,
		replacing_memory_ids TEXT,
		deleted_at TEXT NOT NULL ` + tsCheck("deleted_at") + `,
		deleted_by_person_id TEXT NOT NULL CONSTRAINT ck_deleted_by_person_id CHECK (deleted_by_person_id <> ''),
		deleted_by_device_id TEXT NOT NULL CONSTRAINT ck_deleted_by_device_id CHECK (deleted_by_device_id <> ''),
		reason_code TEXT NOT NULL CONSTRAINT ck_reason_code CHECK (reason_code IN ('incorrect', 'sensitive_data', 'no_longer_useful', 'duplicate', 'other')),
		CONSTRAINT ck_project_id CHECK (
			(scope = 'project' AND project_id IS NOT NULL) OR
			(scope = 'global' AND project_id IS NULL)
		),
		CONSTRAINT ck_valid_until CHECK (valid_until IS NULL OR valid_until > valid_from),
		CONSTRAINT ck_created_by_actor CHECK (
			(created_by_actor_kind = 'person' AND created_by_person_id IS NOT NULL AND created_by_person_id <> '') OR
			(created_by_actor_kind <> 'person' AND created_by_person_id IS NULL)
		),
		CONSTRAINT ck_created_by_agent_id CHECK (
			(created_by_actor_kind = 'agent' AND created_by_agent_id IS NOT NULL AND created_by_agent_id <> '') OR
			(created_by_actor_kind <> 'agent' AND created_by_agent_id IS NULL)
		)
	) STRICT`,

	`CREATE TRIGGER deletion_marks_immutable_update
		BEFORE UPDATE ON deletion_marks
		BEGIN
			SELECT RAISE(ABORT, 'immutable: deletion_marks');
		END`,

	`CREATE TRIGGER deletion_marks_immutable_delete
		BEFORE DELETE ON deletion_marks
		BEGIN
			SELECT RAISE(ABORT, 'immutable: deletion_marks');
		END`,

	// --- memories: drop the self foreign key of proposal_for_memory_id ---
	// The triggers that read memories are dropped and recreated unchanged.
	`DROP TRIGGER memory_versions_consecutive`,
	`DROP TRIGGER memory_versions_search_cleanup`,
	`CREATE TABLE memories_v4 (
		id TEXT PRIMARY KEY NOT NULL CONSTRAINT ck_id CHECK (id <> ''),
		version INTEGER NOT NULL CONSTRAINT ck_version CHECK (version >= 1),
		project_id TEXT REFERENCES projects(id),
		origin_project_id TEXT REFERENCES projects(id),
		scope TEXT NOT NULL CONSTRAINT ck_scope CHECK (scope IN ('project', 'global')),
		scope_component TEXT,
		worktree_path TEXT,
		memory_type TEXT CONSTRAINT ck_memory_type CHECK (memory_type IS NULL OR memory_type IN ('episodic', 'semantic', 'procedural', 'decision', 'state')),
		status TEXT NOT NULL CONSTRAINT ck_status CHECK (status IN ('preliminary', 'active', 'superseded', 'expired')),
		current_version INTEGER NOT NULL CONSTRAINT ck_current_version CHECK (current_version >= 1),
		topic_key TEXT,
		authority TEXT NOT NULL CONSTRAINT ck_authority CHECK (authority IN ('user_confirmed', 'user_cited', 'agent_declared')),
		decision_confirmation TEXT NOT NULL CONSTRAINT ck_decision_confirmation CHECK (decision_confirmation IN ('not_applicable', 'pending', 'confirmed', 'declined')),
		proposal_state TEXT NOT NULL DEFAULT 'none' CONSTRAINT ck_proposal_state CHECK (proposal_state IN ('none', 'pending_approval', 'approved', 'rejected')),
		proposal_for_memory_id TEXT,
		proposal_for_version INTEGER,
		valid_from TEXT NOT NULL ` + tsCheck("valid_from") + `,
		valid_until TEXT ` + tsCheckOptional("valid_until") + `,
		updated_at TEXT NOT NULL ` + tsCheck("updated_at") + `,
		CONSTRAINT ck_project_id CHECK (
			(scope = 'project' AND project_id IS NOT NULL) OR
			(scope = 'global' AND project_id IS NULL)
		),
		CONSTRAINT ck_valid_until CHECK (valid_until IS NULL OR valid_until > valid_from),
		CONSTRAINT ck_proposal_for_memory_id CHECK (
			(proposal_state = 'none' AND proposal_for_memory_id IS NULL AND proposal_for_version IS NULL) OR
			(proposal_state <> 'none' AND proposal_for_memory_id IS NOT NULL AND proposal_for_version IS NOT NULL)
		),
		CONSTRAINT ck_decision_confirmation_pair CHECK (
			(memory_type = 'decision' AND decision_confirmation IN ('pending', 'confirmed', 'declined')) OR
			((memory_type IS NULL OR memory_type <> 'decision') AND decision_confirmation = 'not_applicable')
		),
		FOREIGN KEY (id, current_version) REFERENCES memory_versions(memory_id, version_number)
			DEFERRABLE INITIALLY DEFERRED
	) STRICT`,
	`INSERT INTO memories_v4 (id, version, project_id, origin_project_id, scope, scope_component,
		worktree_path, memory_type, status, current_version, topic_key, authority,
		decision_confirmation, proposal_state, proposal_for_memory_id, proposal_for_version,
		valid_from, valid_until, updated_at)
		SELECT id, version, project_id, origin_project_id, scope, scope_component,
			worktree_path, memory_type, status, current_version, topic_key, authority,
			decision_confirmation, proposal_state, proposal_for_memory_id, proposal_for_version,
			valid_from, valid_until, updated_at
		FROM memories`,
	`DROP TABLE memories`,
	`ALTER TABLE memories_v4 RENAME TO memories`,

	`CREATE INDEX memories_project ON memories(project_id)`,
	`CREATE INDEX memories_topic_key ON memories(topic_key) WHERE topic_key IS NOT NULL`,

	`CREATE TRIGGER memory_versions_consecutive
		BEFORE INSERT ON memory_versions
		WHEN NEW.version_number <> COALESCE((SELECT MAX(version_number) FROM memory_versions WHERE memory_id = NEW.memory_id), 0) + 1
		BEGIN
			SELECT RAISE(ABORT, 'constraint: version_number');
		END`,

	`CREATE TRIGGER memory_versions_search_cleanup
		AFTER DELETE ON memory_versions
		BEGIN
			DELETE FROM memory_search WHERE memory_id = OLD.memory_id AND version_number = OLD.version_number;
		END`,

	// The proposal target is no longer a foreign key; the trigger keeps the
	// guarantee that it names an existing memory and adds the permanent rule
	// that a deleted identifier is never reused (§14).
	`CREATE TRIGGER memories_proposal_target_insert
		AFTER INSERT ON memories
		WHEN NEW.proposal_for_memory_id IS NOT NULL
			AND NOT EXISTS (SELECT 1 FROM memories WHERE id = NEW.proposal_for_memory_id)
		BEGIN
			SELECT RAISE(ABORT, 'foreign_key: proposal_for_memory_id');
		END`,

	`CREATE TRIGGER memories_proposal_target_update
		BEFORE UPDATE ON memories
		WHEN NEW.proposal_for_memory_id IS NOT NULL
			AND NEW.proposal_for_memory_id IS NOT OLD.proposal_for_memory_id
			AND NOT EXISTS (SELECT 1 FROM memories WHERE id = NEW.proposal_for_memory_id)
		BEGIN
			SELECT RAISE(ABORT, 'foreign_key: proposal_for_memory_id');
		END`,

	// A memory row goes only inside E5's authorised deletion window: an
	// ordinary DELETE is refused by the database itself (§14).
	`CREATE TRIGGER memories_delete_requires_authorisation
		BEFORE DELETE ON memories
		WHEN NOT (` + deletionAuthorised + `)
		BEGIN
			SELECT RAISE(ABORT, 'immutable: memories');
		END`,

	`CREATE TRIGGER memories_identity_never_reused
		AFTER INSERT ON memories
		WHEN EXISTS (SELECT 1 FROM deletion_marks WHERE memory_id = NEW.id)
		BEGIN
			SELECT RAISE(ABORT, 'constraint: memory_id');
		END`,

	// The memory columns of a pending case no longer carry a foreign key:
	// this trigger keeps the guarantee that an insert names an existing
	// memory. The message maps to not_found, as the lost foreign key did.
	`CREATE TRIGGER pending_cases_memory_exists_insert
		AFTER INSERT ON pending_cases
		WHEN (NEW.memory_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM memories WHERE id = NEW.memory_id))
			OR (NEW.second_memory_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM memories WHERE id = NEW.second_memory_id))
			OR (NEW.proposed_for_memory_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM memories WHERE id = NEW.proposed_for_memory_id))
		BEGIN
			SELECT RAISE(ABORT, 'foreign_key: memory_id');
		END`,

	// The blanking clause of ck_resolution_reason fits a closed case whose
	// text was cleared inside the authorised window; a new closed case must
	// still carry its resolution reason, so the insert trigger keeps the old
	// guarantee for every INSERT.
	`CREATE TRIGGER pending_cases_closed_insert_requires_reason
		BEFORE INSERT ON pending_cases
		WHEN NEW.status = 'closed' AND NEW.resolution IS NOT NULL
			AND NEW.resolution <> 'memory_deleted'
			AND (NEW.resolution_reason IS NULL OR trim(NEW.resolution_reason) = '')
		BEGIN
			SELECT RAISE(ABORT, 'check: ck_resolution_reason');
		END`,

	// --- text index: rebuild with the secure deletion option (§14) ---
	`DROP TABLE memory_search`,
	`CREATE VIRTUAL TABLE memory_search USING fts5(
		content, retrieval_cue, memory_id UNINDEXED, version_number UNINDEXED,
		tokenize = 'unicode61 remove_diacritics 2')`,
	`INSERT INTO memory_search(memory_search, rank) VALUES('secure-delete', 1)`,
	`INSERT INTO memory_search(memory_id, version_number, content, retrieval_cue)
		SELECT memory_id, version_number, content, COALESCE(retrieval_cue, '')
		FROM memory_versions`,
}

// applyV4Schema brings a schema V3 transaction to V4 inside the migration's
// single transaction, so a failure leaves the file as it was.
func applyV4Schema(ctx context.Context, tx *sql.Tx) error {
	for _, statement := range schemaV4 {
		if _, err := tx.ExecContext(ctx, statement); err != nil {
			return fmt.Errorf("sqlite: migrate schema: %w", err)
		}
	}
	return nil
}
