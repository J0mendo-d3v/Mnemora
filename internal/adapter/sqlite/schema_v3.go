package sqlite

// schemaV3 is what E3 adds to E2 (§3, §5, §6, §14): the pending cases, the
// relations between memories and the evidence rows, with their closed value
// sets, the uniqueness of open cases, the immutability of relations and
// evidence, and the triggers that make pending_cases append-only rather than
// freely editable. Tables are STRICT and every closed set is a CHECK named
// ck_<field> so a constraint failure maps to the input field, as in E1 and E2.
var schemaV3 = []string{
	// pending_cases is opened once and closed once: a case is never deleted,
	// not even inside E5's authorised deletion window (§14). The triggers
	// below refuse every DELETE and any UPDATE that rewrites the identity or
	// the cause; the only change they let through is the one closure that
	// moves an open case to closed.
	`CREATE TABLE pending_cases (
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
		memory_id TEXT REFERENCES memories(id),
		second_memory_id TEXT REFERENCES memories(id),
		reason TEXT,
		proposed_change TEXT,
		proposed_fields TEXT,
		missing_fields TEXT,
		proposed_for_memory_id TEXT REFERENCES memories(id),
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
		-- Only one case kind owns each cause (§3).
		CONSTRAINT ck_cause_code_pair CHECK (
			(kind = 'mechanical' AND cause_code IN ('duplicate', 'broken_reference', 'entity_missing', 'incomplete_memory')) OR
			(kind = 'approval' AND cause_code IN ('unconfirmed_decision', 'confirmed_decision_change', 'global_scope', 'voluntary_proposal')) OR
			(kind = 'succession' AND cause_code = 'deletion_succession') OR
			(kind = 'contradiction' AND cause_code = 'contradiction')
		),
		-- A contradiction names two distinct memories and the reason the
		-- client declared; an approval, succession or mechanical case may name
		-- the memory it is about.
		CONSTRAINT ck_memory_id CHECK (
			kind NOT IN ('approval', 'succession') OR memory_id IS NOT NULL
		),
		CONSTRAINT ck_second_memory_id CHECK (
			kind <> 'contradiction' OR (memory_id IS NOT NULL AND second_memory_id IS NOT NULL AND memory_id <> second_memory_id)
		),
		CONSTRAINT ck_reason CHECK (
			kind <> 'contradiction' OR
			(status = 'closed' AND resolution = 'memory_deleted') OR
			(reason IS NOT NULL AND trim(reason) <> '')
		),
		CONSTRAINT ck_proposed_for CHECK (
			(proposed_for_memory_id IS NULL AND proposed_for_version IS NULL) OR
			(proposed_for_memory_id IS NOT NULL AND proposed_for_version IS NOT NULL AND proposed_for_version >= 1)
		),
		-- An open case carries no closure and a closed one carries the
		-- resolution of its kind (§3). cause_gone closes a mechanical case when
		-- its cause disappears and an approval case when its cause is absorbed
		-- (§5), as the absorption of an unconfirmed_decision case requires.
		CONSTRAINT ck_resolution_pair CHECK (
			(status = 'open' AND resolution IS NULL) OR
			(status = 'closed' AND resolution IS NOT NULL AND (
				(kind = 'mechanical' AND resolution IN ('cause_gone', 'memory_deleted')) OR
				(kind = 'approval' AND resolution IN ('approved', 'rejected', 'memory_deleted', 'cause_gone')) OR
				(kind = 'succession' AND resolution IN ('approved', 'rejected', 'memory_deleted')) OR
				(kind = 'contradiction' AND resolution IN ('dissolved', 'replaced', 'corrected', 'memory_deleted'))
			))
		),
		-- Closing a case requires resolution_reason, except the closure by
		-- deletion: memory_deleted keeps only ids, dates, kind, cause_code and
		-- actor, without reason, proposals or resolution reasons (§14).
		CONSTRAINT ck_resolution_reason CHECK (
			(status = 'open' AND resolution_reason IS NULL) OR
			(status = 'closed' AND (
				(resolution = 'memory_deleted' AND resolution_reason IS NULL
					AND reason IS NULL AND proposed_change IS NULL
					AND proposed_fields IS NULL AND missing_fields IS NULL
					AND proposed_for_memory_id IS NULL AND proposed_for_version IS NULL
					AND (kind <> 'contradiction' OR (memory_id IS NOT NULL AND second_memory_id IS NOT NULL))) OR
				(resolution IS NOT NULL AND resolution <> 'memory_deleted'
					AND resolution_reason IS NOT NULL AND trim(resolution_reason) <> '')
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

	// At most one open case per (kind, cause_code, memory_id). The expression
	// index keeps a case with no memory apart: NULL never collides with NULL.
	`CREATE UNIQUE INDEX pending_cases_open_cause ON pending_cases(kind, cause_code, memory_id)
		WHERE status = 'open' AND kind <> 'contradiction'`,
	// In contradiction, at most one open case per unordered pair.
	`CREATE UNIQUE INDEX pending_cases_open_pair ON pending_cases(
		min(memory_id, second_memory_id), max(memory_id, second_memory_id))
		WHERE status = 'open' AND kind = 'contradiction'`,
	`CREATE INDEX pending_cases_open_project ON pending_cases(project_id, created_at)
		WHERE status = 'open'`,
	`CREATE INDEX pending_cases_memory ON pending_cases(memory_id)`,
	`CREATE INDEX pending_cases_second_memory ON pending_cases(second_memory_id)`,

	// Cases are never deleted, not even for E5's user-authorised deletion:
	// they are closed with resolution='memory_deleted' instead (§14).
	`CREATE TRIGGER pending_cases_immutable_delete
		BEFORE DELETE ON pending_cases
		BEGIN
			SELECT RAISE(ABORT, 'immutable: pending_cases');
		END`,

	// An open case is written once: any UPDATE before it is closed is refused,
	// so its identity, its cause, its proposal and the actor that opened it are
	// fixed; only the transition to closed may rewrite the closure fields and
	// clear the case load on memory_deleted (§14).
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

	// A closed case is immutable: its closure and its case are final, so a
	// second close cannot rewrite the resolver, the date or the resolution.
	`CREATE TRIGGER pending_cases_closed_immutable_update
		BEFORE UPDATE ON pending_cases
		WHEN OLD.status = 'closed'
		BEGIN
			SELECT RAISE(ABORT, 'immutable: pending_cases');
		END`,

	// relations is append-only for every ordinary write; E5's user-authorised
	// deletion removes a deleted memory's relations inside its single
	// transaction, while the deletion_authorization key holds (§14).
	`CREATE TABLE relations (
		id TEXT PRIMARY KEY NOT NULL CONSTRAINT ck_id CHECK (id <> ''),
		version INTEGER NOT NULL CONSTRAINT ck_version CHECK (version = 1),
		actor_kind TEXT NOT NULL CONSTRAINT ck_actor_kind CHECK (actor_kind IN ('person', 'agent', 'mnemora')),
		person_id TEXT,
		agent_id TEXT,
		device_id TEXT NOT NULL CONSTRAINT ck_device_id CHECK (device_id <> ''),
		created_at TEXT NOT NULL ` + tsCheck("created_at") + `,
		relation_type TEXT NOT NULL CONSTRAINT ck_relation_type CHECK (relation_type IN ('supersedes', 'relates_to', 'contradicts')),
		from_memory_id TEXT NOT NULL REFERENCES memories(id),
		to_memory_id TEXT NOT NULL REFERENCES memories(id),
		reason TEXT,
		CONSTRAINT ck_from_memory_id CHECK (from_memory_id <> ''),
		CONSTRAINT ck_to_memory_id CHECK (to_memory_id <> from_memory_id),
		CONSTRAINT ck_reason CHECK (
			relation_type <> 'contradicts' OR (reason IS NOT NULL AND trim(reason) <> '')
		),
		CONSTRAINT ck_actor CHECK (
			(actor_kind = 'person' AND person_id IS NOT NULL AND person_id <> '') OR
			(actor_kind <> 'person' AND person_id IS NULL)
		),
		CONSTRAINT ck_agent_id CHECK (
			(actor_kind = 'agent' AND agent_id IS NOT NULL AND agent_id <> '') OR
			(actor_kind <> 'agent' AND agent_id IS NULL)
		)
	) STRICT`,

	`CREATE INDEX relations_from ON relations(from_memory_id, created_at)`,
	`CREATE INDEX relations_to ON relations(to_memory_id, created_at)`,

	// A relation cannot be repeated for the same unordered pair while a
	// contradiction case is open (§3, §5). A contradiction is symmetric, so
	// the guard looks at both orders of the stored relation.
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

	`CREATE TRIGGER relations_immutable_update
		BEFORE UPDATE ON relations
		BEGIN
			SELECT RAISE(ABORT, 'immutable: relations');
		END`,

	`CREATE TRIGGER relations_immutable_delete
		BEFORE DELETE ON relations
		WHEN NOT (` + deletionAuthorised + `)
		BEGIN
			SELECT RAISE(ABORT, 'immutable: relations');
		END`,

	// evidence is append-only too: adding or correcting evidence writes a new
	// row, and only E5's authorised deletion removes the evidence of a
	// deleted memory (§14).
	`CREATE TABLE evidence (
		id TEXT PRIMARY KEY NOT NULL CONSTRAINT ck_id CHECK (id <> ''),
		version INTEGER NOT NULL CONSTRAINT ck_version CHECK (version = 1),
		actor_kind TEXT NOT NULL CONSTRAINT ck_actor_kind CHECK (actor_kind IN ('person', 'agent', 'mnemora')),
		person_id TEXT,
		agent_id TEXT,
		device_id TEXT NOT NULL CONSTRAINT ck_device_id CHECK (device_id <> ''),
		created_at TEXT NOT NULL ` + tsCheck("created_at") + `,
		memory_id TEXT NOT NULL REFERENCES memories(id),
		added_at_version INTEGER NOT NULL CONSTRAINT ck_added_at_version CHECK (added_at_version >= 1),
		kind TEXT NOT NULL CONSTRAINT ck_kind CHECK (kind IN ('command_result', 'file_excerpt', 'url', 'report', 'uncaptured_command')),
		origin TEXT NOT NULL CONSTRAINT ck_origin CHECK (origin IN ('trusted_client', 'agent')),
		command TEXT,
		exit_code INTEGER,
		"commit" TEXT,
		captured_at TEXT ` + tsCheckOptional("captured_at") + `,
		file_path TEXT,
		fingerprint TEXT,
		excerpt TEXT,
		url TEXT,
		source_name TEXT,
		source_version TEXT,
		retrieved_at TEXT ` + tsCheckOptional("retrieved_at") + `,
		CONSTRAINT ck_actor CHECK (
			(actor_kind = 'person' AND person_id IS NOT NULL AND person_id <> '') OR
			(actor_kind <> 'person' AND person_id IS NULL)
		),
		CONSTRAINT ck_agent_id CHECK (
			(actor_kind = 'agent' AND agent_id IS NOT NULL AND agent_id <> '') OR
			(actor_kind <> 'agent' AND agent_id IS NULL)
		),
		-- Origin is assigned by the core from the kind and the entry point
		-- (§6): command_result only from the trusted client; uncaptured_command
		-- only from an agent; file_excerpt, url and report from either. A
		-- report with origin trusted_client is the original message or choice
		-- backing a cited memory (D-E3-4).
		CONSTRAINT ck_origin_pair CHECK (
			(kind = 'command_result' AND origin = 'trusted_client') OR
			(kind = 'uncaptured_command' AND origin = 'agent') OR
			(kind IN ('file_excerpt', 'url', 'report'))
		),
		-- A verifiable kind carries the fields §6 requires; adding evidence
		-- never creates a version, so added_at_version names the current one.
		CONSTRAINT ck_command CHECK (
			kind <> 'command_result' OR (command IS NOT NULL AND trim(command) <> '')
		),
		CONSTRAINT ck_exit_code CHECK (
			kind <> 'command_result' OR exit_code IS NOT NULL
		),
		CONSTRAINT ck_commit CHECK (
			kind NOT IN ('command_result', 'file_excerpt') OR ("commit" IS NOT NULL AND trim("commit") <> '')
		),
		CONSTRAINT ck_captured_at CHECK (
			kind <> 'command_result' OR captured_at IS NOT NULL
		),
		CONSTRAINT ck_file_path CHECK (
			kind <> 'file_excerpt' OR (file_path IS NOT NULL AND trim(file_path) <> '')
		),
		CONSTRAINT ck_fingerprint CHECK (
			kind <> 'file_excerpt' OR (fingerprint IS NOT NULL AND trim(fingerprint) <> '')
		),
		CONSTRAINT ck_excerpt CHECK (
			kind <> 'file_excerpt' OR (excerpt IS NOT NULL AND trim(excerpt) <> '')
		),
		CONSTRAINT ck_url CHECK (
			kind <> 'url' OR (url IS NOT NULL AND trim(url) <> '')
		),
		FOREIGN KEY (memory_id, added_at_version) REFERENCES memory_versions(memory_id, version_number)
	) STRICT`,

	`CREATE INDEX evidence_memory ON evidence(memory_id, added_at_version, created_at)`,
	`CREATE INDEX evidence_url ON evidence(url) WHERE url IS NOT NULL`,

	`CREATE TRIGGER evidence_immutable_update
		BEFORE UPDATE ON evidence
		BEGIN
			SELECT RAISE(ABORT, 'immutable: evidence');
		END`,

	`CREATE TRIGGER evidence_immutable_delete
		BEFORE DELETE ON evidence
		WHEN NOT (` + deletionAuthorised + `)
		BEGIN
			SELECT RAISE(ABORT, 'immutable: evidence');
		END`,
}
