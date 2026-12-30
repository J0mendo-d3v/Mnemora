package sqlite

// timestampPattern is the shape every stored date has: UTC ISO-8601 with a
// fixed width of 30 characters and nine fractional digits, so SQLite text
// order is time order.
const timestampPattern = `[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]Z`

// tsCheck names the CHECK clause of a stored timestamp column after the
// column (ck_<column>) so a failure maps to the input field. Every stored date
// goes through this shape, so an accidental local time or a different layout
// is refused by the database itself.
func tsCheck(column string) string {
	return "CONSTRAINT ck_" + column + " CHECK (length(" + column + ") = 30 AND " + column + " GLOB '" + timestampPattern + "')"
}

func tsCheckOptional(column string) string {
	return "CONSTRAINT ck_" + column + " CHECK (" + column + " IS NULL OR (length(" + column + ") = 30 AND " + column + " GLOB '" + timestampPattern + "'))"
}

// deletionAuthorizationKey is the metadata row an authorised deletion sets
// inside its single transaction (§14). The immutability triggers of
// memory_versions, project_locations and user_confirmations let a row go only
// while that key holds deletionAuthorizationValue, so an ordinary UPDATE or
// DELETE is refused by the database while E5's deliberate, user-authorised
// deletion of a memory stays possible.
const deletionAuthorizationKey = "deletion_authorization"
const deletionAuthorizationValue = "authorised"

const deletionAuthorised = `COALESCE((SELECT value FROM metadata WHERE key = '` + deletionAuthorizationKey + `'), '') = '` + deletionAuthorizationValue + `'`

// memoryVersionsImmutableUpdate is the trigger that makes memory_versions
// append-only. The schema migration of E2 drops it to backfill the normalised
// content of the rows E1 stored, then recreates it from this same definition.
const memoryVersionsImmutableUpdate = `CREATE TRIGGER memory_versions_immutable_update
		BEFORE UPDATE ON memory_versions
		BEGIN
			SELECT RAISE(ABORT, 'immutable: memory_versions');
		END`

// schemaV1 is the complete schema E1 needs (§3, §4, §5, D9). Tables are STRICT,
// closed value sets are CHECK constraints named ck_<field> so a constraint
// failure maps to the input field, and immutability is enforced here, in the
// database, by triggers.
var schemaV1 = []string{
	`CREATE TABLE IF NOT EXISTS metadata (
		key TEXT PRIMARY KEY NOT NULL CONSTRAINT ck_key CHECK (key <> ''),
		value TEXT NOT NULL
	) STRICT`,

	`CREATE TABLE projects (
		id TEXT PRIMARY KEY NOT NULL CONSTRAINT ck_id CHECK (id <> ''),
		version INTEGER NOT NULL CONSTRAINT ck_version CHECK (version >= 1),
		created_at TEXT NOT NULL ` + tsCheck("created_at") + `,
		updated_at TEXT NOT NULL ` + tsCheck("updated_at") + `
	) STRICT`,

	`CREATE TABLE project_locations (
		id TEXT PRIMARY KEY NOT NULL CONSTRAINT ck_id CHECK (id <> ''),
		version INTEGER NOT NULL CONSTRAINT ck_version CHECK (version >= 1),
		project_id TEXT NOT NULL REFERENCES projects(id),
		kind TEXT NOT NULL CONSTRAINT ck_kind CHECK (kind IN ('git', 'path')),
		path TEXT NOT NULL CONSTRAINT ck_path CHECK (path <> ''),
		git_common_dir TEXT,
		remote_hint TEXT,
		created_at TEXT NOT NULL ` + tsCheck("created_at") + `,
		CONSTRAINT ck_git_common_dir CHECK (
			(kind = 'git' AND git_common_dir IS NOT NULL AND git_common_dir <> '') OR
			(kind = 'path' AND git_common_dir IS NULL)
		),
		CONSTRAINT ck_remote_hint CHECK (remote_hint IS NULL OR remote_hint <> '')
	) STRICT`,

	// Uniqueness of path applies only among locations of kind path.
	`CREATE UNIQUE INDEX project_locations_path_unique ON project_locations(path) WHERE kind = 'path'`,
	`CREATE INDEX project_locations_path ON project_locations(path)`,
	`CREATE INDEX project_locations_git_common_dir ON project_locations(git_common_dir)`,
	`CREATE INDEX project_locations_project ON project_locations(project_id)`,
	`CREATE INDEX project_locations_remote_hint ON project_locations(remote_hint)`,

	// A common directory may have several rows only within the same project
	// (D9): another project must never claim the same repository.
	`CREATE TRIGGER project_locations_common_dir_same_project
		BEFORE INSERT ON project_locations
		WHEN NEW.kind = 'git' AND EXISTS (
			SELECT 1 FROM project_locations
			WHERE kind = 'git' AND git_common_dir = NEW.git_common_dir AND project_id <> NEW.project_id
		)
		BEGIN
			SELECT RAISE(ABORT, 'constraint: git_common_dir');
		END`,

	`CREATE TABLE memories (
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
		proposal_for_memory_id TEXT REFERENCES memories(id),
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
		-- decision_confirmation only applies to a decision; any other type is
		-- not_applicable (§3).
		CONSTRAINT ck_decision_confirmation_pair CHECK (
			(memory_type = 'decision' AND decision_confirmation IN ('pending', 'confirmed', 'declined')) OR
			((memory_type IS NULL OR memory_type <> 'decision') AND decision_confirmation = 'not_applicable')
		),
		-- The current version must exist. It is deferred so a memory and its
		-- first version are inserted in the same transaction in either order.
		FOREIGN KEY (id, current_version) REFERENCES memory_versions(memory_id, version_number)
			DEFERRABLE INITIALLY DEFERRED
	) STRICT`,

	`CREATE INDEX memories_project ON memories(project_id)`,
	`CREATE INDEX memories_topic_key ON memories(topic_key) WHERE topic_key IS NOT NULL`,

	`CREATE TABLE memory_versions (
		id TEXT PRIMARY KEY NOT NULL CONSTRAINT ck_id CHECK (id <> ''),
		version INTEGER NOT NULL CONSTRAINT ck_version CHECK (version = 1),
		actor_kind TEXT NOT NULL CONSTRAINT ck_actor_kind CHECK (actor_kind IN ('person', 'agent', 'mnemora')),
		person_id TEXT,
		agent_id TEXT,
		device_id TEXT NOT NULL CONSTRAINT ck_device_id CHECK (device_id <> ''),
		created_at TEXT NOT NULL ` + tsCheck("created_at") + `,
		memory_id TEXT NOT NULL REFERENCES memories(id),
		version_number INTEGER NOT NULL CONSTRAINT ck_version_number CHECK (version_number >= 1),
		content TEXT NOT NULL CONSTRAINT ck_content CHECK (trim(content) <> ''),
		source TEXT NOT NULL CONSTRAINT ck_source CHECK (trim(source) <> ''),
		memory_type TEXT CONSTRAINT ck_memory_type CHECK (memory_type IS NULL OR memory_type IN ('episodic', 'semantic', 'procedural', 'decision', 'state')),
		scope_component TEXT,
		topic_key TEXT,
		provenance_level TEXT NOT NULL CONSTRAINT ck_provenance_level CHECK (provenance_level IN ('selected', 'cited', 'declared')),
		epistemic_status TEXT CONSTRAINT ck_epistemic_status CHECK (epistemic_status IS NULL OR epistemic_status IN ('verified_fact', 'observation', 'inference', 'hypothesis', 'recommendation')),
		retrieval_cue TEXT,
		relevance TEXT,
		confidence TEXT CONSTRAINT ck_confidence CHECK (confidence IS NULL OR confidence IN ('low', 'medium', 'high')),
		valid_from TEXT NOT NULL ` + tsCheck("valid_from") + `,
		valid_until TEXT ` + tsCheckOptional("valid_until") + `,
		dirty INTEGER CONSTRAINT ck_dirty CHECK (dirty IS NULL OR dirty IN (0, 1)),
		CONSTRAINT ck_valid_until CHECK (valid_until IS NULL OR valid_until > valid_from),
		CONSTRAINT ck_person_id_pair CHECK (
			(actor_kind = 'person' AND person_id IS NOT NULL AND person_id <> '') OR
			(actor_kind <> 'person' AND person_id IS NULL)
		),
		CONSTRAINT ck_agent_id_pair CHECK (
			(actor_kind = 'agent' AND agent_id IS NOT NULL AND agent_id <> '') OR
			(actor_kind <> 'agent' AND agent_id IS NULL)
		),
		UNIQUE (memory_id, version_number)
	) STRICT`,

	`CREATE TRIGGER memory_versions_consecutive
		BEFORE INSERT ON memory_versions
		WHEN NEW.version_number <> COALESCE((SELECT MAX(version_number) FROM memory_versions WHERE memory_id = NEW.memory_id), 0) + 1
		BEGIN
			SELECT RAISE(ABORT, 'constraint: version_number');
		END`,

	memoryVersionsImmutableUpdate,

	`CREATE TRIGGER memory_versions_immutable_delete
		BEFORE DELETE ON memory_versions
		WHEN NOT (` + deletionAuthorised + `)
		BEGIN
			SELECT RAISE(ABORT, 'immutable: memory_versions');
		END`,

	`CREATE TABLE entities (
		id TEXT PRIMARY KEY NOT NULL CONSTRAINT ck_id CHECK (id <> ''),
		version INTEGER NOT NULL CONSTRAINT ck_version CHECK (version >= 1),
		created_at TEXT NOT NULL ` + tsCheck("created_at") + `,
		project_id TEXT REFERENCES projects(id),
		name TEXT NOT NULL CONSTRAINT ck_name CHECK (trim(name) <> ''),
		normalized_name TEXT NOT NULL CONSTRAINT ck_normalized_name CHECK (trim(normalized_name) <> ''),
		kind TEXT NOT NULL CONSTRAINT ck_kind CHECK (trim(kind) <> ''),
		scope TEXT NOT NULL CONSTRAINT ck_scope CHECK (scope IN ('project', 'global')),
		CONSTRAINT ck_project_id CHECK (
			(scope = 'project' AND project_id IS NOT NULL) OR
			(scope = 'global' AND project_id IS NULL)
		)
	) STRICT`,

	`CREATE UNIQUE INDEX entities_identity ON entities(COALESCE(project_id, ''), scope, kind, normalized_name)`,

	// D12: the entities of a memory are the complete set of EACH version, so a
	// row names the version itself and a foreign key ties it to that version.
	`CREATE TABLE memory_entities (
		memory_id TEXT NOT NULL,
		version_number INTEGER NOT NULL CONSTRAINT ck_version_number CHECK (version_number >= 1),
		entity_id TEXT NOT NULL REFERENCES entities(id),
		PRIMARY KEY (memory_id, version_number, entity_id),
		FOREIGN KEY (memory_id, version_number) REFERENCES memory_versions(memory_id, version_number)
	) STRICT`,

	`CREATE INDEX memory_entities_entity ON memory_entities(entity_id)`,

	`CREATE TRIGGER memory_entities_immutable_update
		BEFORE UPDATE ON memory_entities
		BEGIN
			SELECT RAISE(ABORT, 'immutable: memory_entities');
		END`,

	`CREATE TRIGGER memory_entities_immutable_delete
		BEFORE DELETE ON memory_entities
		WHEN NOT (` + deletionAuthorised + `)
		BEGIN
			SELECT RAISE(ABORT, 'immutable: memory_entities');
		END`,

	`CREATE TABLE user_confirmations (
		id TEXT PRIMARY KEY NOT NULL CONSTRAINT ck_id CHECK (id <> ''),
		version INTEGER NOT NULL CONSTRAINT ck_version CHECK (version = 1),
		actor_kind TEXT NOT NULL CONSTRAINT ck_actor_kind CHECK (actor_kind = 'person'),
		created_at TEXT NOT NULL ` + tsCheck("created_at") + `,
		memory_id TEXT REFERENCES memories(id),
		memory_version INTEGER,
		case_id TEXT,
		project_id TEXT REFERENCES projects(id),
		location_id TEXT REFERENCES project_locations(id),
		action TEXT NOT NULL CONSTRAINT ck_action CHECK (action IN ('approve_decision', 'approve_memory', 'approve_change', 'confirm_global', 'confirm_project_link', 'delete', 'resolve')),
		person_id TEXT NOT NULL CONSTRAINT ck_person_id CHECK (person_id <> ''),
		device_id TEXT NOT NULL CONSTRAINT ck_device_id CHECK (device_id <> ''),
		captured_at TEXT NOT NULL ` + tsCheck("captured_at") + `,
		CONSTRAINT ck_memory_version CHECK (
			(memory_id IS NULL AND memory_version IS NULL) OR
			(memory_id IS NOT NULL AND memory_version IS NOT NULL)
		),
		CONSTRAINT ck_project_id CHECK (
			action <> 'confirm_project_link' OR (project_id IS NOT NULL AND location_id IS NOT NULL)
		),
		FOREIGN KEY (memory_id, memory_version) REFERENCES memory_versions(memory_id, version_number)
	) STRICT`,

	`CREATE INDEX user_confirmations_project_link ON user_confirmations(project_id, captured_at) WHERE action = 'confirm_project_link'`,
	`CREATE INDEX user_confirmations_memory ON user_confirmations(memory_id, memory_version)`,

	`CREATE TRIGGER user_confirmations_immutable_update
		BEFORE UPDATE ON user_confirmations
		BEGIN
			SELECT RAISE(ABORT, 'immutable: user_confirmations');
		END`,

	`CREATE TRIGGER user_confirmations_immutable_delete
		BEFORE DELETE ON user_confirmations
		WHEN NOT (` + deletionAuthorised + `)
		BEGIN
			SELECT RAISE(ABORT, 'immutable: user_confirmations');
		END`,

	`CREATE TRIGGER project_locations_immutable_update
		BEFORE UPDATE ON project_locations
		BEGIN
			SELECT RAISE(ABORT, 'immutable: project_locations');
		END`,

	`CREATE TRIGGER project_locations_immutable_delete
		BEFORE DELETE ON project_locations
		WHEN NOT (` + deletionAuthorised + `)
		BEGIN
			SELECT RAISE(ABORT, 'immutable: project_locations');
		END`,

	`CREATE TABLE idempotency_keys (
		key TEXT PRIMARY KEY NOT NULL CONSTRAINT ck_key CHECK (key <> ''),
		operation TEXT NOT NULL CONSTRAINT ck_operation CHECK (operation <> ''),
		fingerprint TEXT NOT NULL,
		result BLOB NOT NULL,
		created_at TEXT NOT NULL ` + tsCheck("created_at") + `
	) STRICT`,
}

// schemaV2 is what E2 adds to E1 (§11, §11.1, §12): the normalised content of
// every stored version for exact-duplicate detection, and the full-text index
// over the already secret-filtered text of every version. The index receives
// the filtered content the store holds, so the hidden value of a secret never
// enters it (D-E2-3). The tokenizer is unicode61 with remove_diacritics 2, so a
// search matches Spanish and English with or without accents and the tokens of
// a code identifier (D-E2-5).
var schemaV2 = []string{
	// The immutability trigger refuses every UPDATE, so the migration drops
	// it, adds the column and backfills it, then recreates it from
	// memoryVersionsImmutableUpdate in the same transaction.
	`DROP TRIGGER memory_versions_immutable_update`,
	`ALTER TABLE memory_versions ADD COLUMN normalized_content TEXT NOT NULL DEFAULT ''`,
	`CREATE INDEX memory_versions_normalized_content ON memory_versions(normalized_content)`,
	`CREATE VIRTUAL TABLE memory_search USING fts5(
		content, retrieval_cue, memory_id UNINDEXED, version_number UNINDEXED,
		tokenize = 'unicode61 remove_diacritics 2')`,
	// A deleted version leaves the index with it (§14). The authorised
	// deletion of E5 removes the version rows and this trigger removes their
	// index rows in the same transaction.
	`CREATE TRIGGER memory_versions_search_cleanup
		AFTER DELETE ON memory_versions
		BEGIN
			DELETE FROM memory_search WHERE memory_id = OLD.memory_id AND version_number = OLD.version_number;
		END`,
}
