package terminal

// The texts below are the interface strings of §15: the core returns stable
// codes and data, and the clients translate them into Spanish or English.
// Spanish is neutral and professional (no exclamation marks, no informal
// second person). Every map holds the same keys in both languages; the
// internal tests in texts_internal_test.go compare the Spanish and English key
// sets and messages_test.go requires a text for every domain error code and
// every closed code set of S1 (odd/tasks/e3-authority.md).

var errorTexts = map[Language]map[string]string{
	Spanish: {
		"invalid_input":        "Los datos enviados no son válidos.",
		"secret_rejected":      "El contenido contiene un secreto y no se ha guardado.",
		"version_conflict":     "La versión indicada no coincide con la versión vigente.",
		"not_found":            "No se ha encontrado el recurso solicitado.",
		"forbidden":            "La operación no está permitida para este actor.",
		"idempotency_conflict": "La clave de idempotencia ya se usó con un contenido distinto.",
		"schema_too_new":       "La base de datos pertenece a una versión más reciente de Mnemora.",
		"proposal_exists":      "Ya existe una propuesta abierta de la misma causa sobre esta memoria.",
	},
	English: {
		"invalid_input":        "The submitted data is not valid.",
		"secret_rejected":      "The content contains a secret and was not saved.",
		"version_conflict":     "The given version does not match the current version.",
		"not_found":            "The requested resource was not found.",
		"forbidden":            "This actor is not allowed to perform this operation.",
		"idempotency_conflict": "The idempotency key was already used with different content.",
		"schema_too_new":       "The database belongs to a newer version of Mnemora.",
		"proposal_exists":      "A proposal of the same cause is already open on this memory.",
	},
}

var caseKindTexts = map[Language]map[string]string{
	Spanish: {
		"approval":      "Aprobación",
		"contradiction": "Contradicción",
		"mechanical":    "Mecánico",
		"succession":    "Sucesión",
	},
	English: {
		"approval":      "Approval",
		"contradiction": "Contradiction",
		"mechanical":    "Mechanical",
		"succession":    "Succession",
	},
}

var causeCodeTexts = map[Language]map[string]string{
	Spanish: {
		"duplicate":                 "Duplicado",
		"broken_reference":          "Referencia rota",
		"entity_missing":            "Entidad ausente",
		"incomplete_memory":         "Memoria incompleta",
		"unconfirmed_decision":      "Decisión sin confirmar",
		"confirmed_decision_change": "Cambio en una decisión confirmada",
		"global_scope":              "Ámbito global propuesto",
		"voluntary_proposal":        "Propuesta voluntaria",
		"deletion_succession":       "Sucesión por borrado",
		"contradiction":             "Contradicción declarada",
	},
	English: {
		"duplicate":                 "Duplicate",
		"broken_reference":          "Broken reference",
		"entity_missing":            "Missing entity",
		"incomplete_memory":         "Incomplete memory",
		"unconfirmed_decision":      "Unconfirmed decision",
		"confirmed_decision_change": "Change to a confirmed decision",
		"global_scope":              "Global scope proposed",
		"voluntary_proposal":        "Voluntary proposal",
		"deletion_succession":       "Succession after deletion",
		"contradiction":             "Declared contradiction",
	},
}

var resolutionTexts = map[Language]map[string]string{
	Spanish: {
		"cause_gone":     "Causa desaparecida",
		"memory_deleted": "Memoria borrada",
		"approved":       "Aprobado",
		"rejected":       "Rechazado",
		"dissolved":      "Disuelto",
		"replaced":       "Reemplazado",
		"corrected":      "Corregido",
	},
	English: {
		"cause_gone":     "Cause gone",
		"memory_deleted": "Memory deleted",
		"approved":       "Approved",
		"rejected":       "Rejected",
		"dissolved":      "Dissolved",
		"replaced":       "Replaced",
		"corrected":      "Corrected",
	},
}

var confirmationTexts = map[Language]map[string]string{
	Spanish: {
		"approve_decision":     "Aprobar decisión",
		"approve_memory":       "Aprobar memoria",
		"approve_change":       "Aprobar cambio",
		"confirm_global":       "Confirmar ámbito global",
		"confirm_project_link": "Confirmar vínculo de proyecto",
		"delete":               "Borrar memoria",
		"resolve":              "Resolver caso",
		"not_applicable":       "No aplica",
		"pending":              "Pendiente",
		"confirmed":            "Confirmada",
		"declined":             "Rechazada",
	},
	English: {
		"approve_decision":     "Approve decision",
		"approve_memory":       "Approve memory",
		"approve_change":       "Approve change",
		"confirm_global":       "Confirm global scope",
		"confirm_project_link": "Confirm project link",
		"delete":               "Delete memory",
		"resolve":              "Resolve case",
		"not_applicable":       "Not applicable",
		"pending":              "Pending",
		"confirmed":            "Confirmed",
		"declined":             "Declined",
	},
}

var proposalStateTexts = map[Language]map[string]string{
	Spanish: {
		"none":             "Sin propuesta",
		"pending_approval": "Pendiente de aprobación",
		"approved":         "Aprobada",
		"rejected":         "Rechazada",
	},
	English: {
		"none":             "No proposal",
		"pending_approval": "Pending approval",
		"approved":         "Approved",
		"rejected":         "Rejected",
	},
}

var provenanceTexts = map[Language]map[string]string{
	Spanish: {
		"selected": "Elegida",
		"cited":    "Citada",
		"declared": "Declarada",
	},
	English: {
		"selected": "Selected",
		"cited":    "Cited",
		"declared": "Declared",
	},
}

var authorityTexts = map[Language]map[string]string{
	Spanish: {
		"user_confirmed": "Confirmada por el usuario",
		"user_cited":     "Citada por el usuario",
		"agent_declared": "Declarada por un agente",
	},
	English: {
		"user_confirmed": "Confirmed by the user",
		"user_cited":     "Cited by the user",
		"agent_declared": "Declared by an agent",
	},
}

var evidenceKindTexts = map[Language]map[string]string{
	Spanish: {
		"command_result":     "Resultado de comando",
		"file_excerpt":       "Extracto de archivo",
		"url":                "Referencia URL",
		"report":             "Informe",
		"uncaptured_command": "Comando no capturado",
	},
	English: {
		"command_result":     "Command result",
		"file_excerpt":       "File excerpt",
		"url":                "URL reference",
		"report":             "Report",
		"uncaptured_command": "Uncaptured command",
	},
}

var evidenceOriginTexts = map[Language]map[string]string{
	Spanish: {
		"trusted_client": "Cliente de confianza",
		"agent":          "Agente",
	},
	English: {
		"trusted_client": "Trusted client",
		"agent":          "Agent",
	},
}

// commandTexts are the labels, prompts and help lines of the terminal command
// (cmd/mnemora, §16). They live with the rest of the interface texts so the
// command composes Spanish or English prose from codes and data only.
var commandTexts = map[Language]map[string]string{
	Spanish: {
		"help_usage":                    "Uso: mnemora [--db RUTA] [--lang es|en] [--person ID] [--device ID] [--actor-kind person|agent] COMANDO [OPCIONES]",
		"help_commands":                 "Comandos: pending, resolve, status, help",
		"help_pending":                  "  pending [--project ID] [--kind TIPO]  lista los casos abiertos y pide confirmación interactiva en los de aprobación",
		"help_resolve":                  "  resolve --case ID --resolution RESOLUCION --reason TEXTO [--expected-version N]  cierra un caso",
		"help_status":                   "  status --path RUTA [--confirm] [--project-id ID] [--match-token TESTIGO]  muestra el estado del proyecto y confirma un vínculo",
		"help_options":                  "Opciones: --db RUTA base de datos; --lang es|en idioma; --person ID y --device ID actor de la persona; --actor-kind person|agent; --idempotency-key CLAVE (en resolve se usa CLAVE + ':' + case_id, así cada caso del lote lleva clave distinta y reintentar el mismo caso repite la misma clave, §15)",
		"pending_heading":               "Casos pendientes:",
		"pending_empty":                 "No hay casos pendientes.",
		"label_case_id":                 "case_id",
		"label_kind":                    "kind",
		"label_cause_code":              "cause_code",
		"label_memory_id":               "memory_id",
		"label_second_memory_id":        "second_memory_id",
		"label_reason":                  "reason",
		"label_proposed_fields":         "proposed_fields",
		"label_proposed_for_memory_id":  "proposed_for_memory_id",
		"label_proposed_for_version":    "proposed_for_version",
		"label_missing_fields":          "missing_fields",
		"label_not_confirmed":           "no confirmada",
		"label_duplicate_of":            "duplicate_of",
		"label_created_at":              "created_at",
		"label_other_cases":             "Otros casos abiertos",
		"label_resolution_reason":       "Motivo de la resolución",
		"label_proposed_change":         "Cambio propuesto",
		"label_proposed_content":        "Contenido propuesto",
		"label_current_content":         "Contenido actual",
		"label_provenance":              "Procedencia",
		"label_authority":               "Autoridad",
		"label_evidence":                "Evidencia",
		"label_no_evidence":             "Sin evidencia.",
		"label_evidence_kind":           "tipo",
		"label_evidence_origin":         "origen",
		"label_evidence_excerpt":        "extracto",
		"label_evidence_command":        "comando",
		"label_evidence_url":            "url",
		"label_evidence_file_path":      "ruta",
		"label_evidence_commit":         "commit",
		"label_evidence_fingerprint":    "huella",
		"label_evidence_exit_code":      "código de salida",
		"label_evidence_source_name":    "fuente",
		"label_evidence_source_version": "versión de la fuente",
		"label_evidence_captured_at":    "capturado en",
		"label_evidence_retrieved_at":   "consultado en",
		"label_state":                   "Estado",
		"label_project_id":              "project_id",
		"label_location_id":             "location_id",
		"label_path":                    "Ruta",
		"label_candidates":              "Candidatos",
		"label_candidate_reason":        "motivo",
		"label_match_token":             "Testigo de emparejamiento",
		"label_version":                 "versión",
		"label_decision_confirmation":   "Confirmación de la decisión",
		"state_linked":                  "vinculado",
		"state_new":                     "nuevo",
		"state_possible_match":          "posible coincidencia",
		"candidate_same_remote":         "mismo remoto",
		"candidate_remote_changed":      "remoto cambiado",
		"candidate_same_path":           "misma ruta",
		"candidate_no_git":              "sin git",
		"prompt_confirm":                "Confirmar (s/n): ",
		"prompt_confirm_link":           "Confirmar vínculo de proyecto (s/n): ",
		"case_closed":                   "Caso cerrado",
		"link_confirmed":                "Vínculo de proyecto confirmado.",
		"link_not_confirmed":            "No se ha confirmado el vínculo de proyecto.",
		"default_reason_approved":       "aprobado en la terminal",
		"default_reason_rejected":       "rechazado en la terminal",
		"error_prefix":                  "Error",
		"refusal_no_proposed_version":   "El caso no indica la versión propuesta: no se puede aprobar hasta que la propuesta nombre una versión.",
	},
	English: {
		"help_usage":                    "Usage: mnemora [--db PATH] [--lang es|en] [--person ID] [--device ID] [--actor-kind person|agent] COMMAND [OPTIONS]",
		"help_commands":                 "Commands: pending, resolve, status, help",
		"help_pending":                  "  pending [--project ID] [--kind KIND]  lists open cases and asks interactive confirmation for approval cases",
		"help_resolve":                  "  resolve --case ID --resolution RESOLUTION --reason TEXT [--expected-version N]  closes a case",
		"help_status":                   "  status --path PATH [--confirm] [--project-id ID] [--match-token TOKEN]  shows the project state and confirms a link",
		"help_options":                  "Options: --db PATH database; --lang es|en language; --person ID and --device ID person actor; --actor-kind person|agent; --idempotency-key KEY (resolve uses KEY + ':' + case_id, so each case of a batch has its own key and retrying the same case repeats the same key, §15)",
		"pending_heading":               "Pending cases:",
		"pending_empty":                 "No pending cases.",
		"label_case_id":                 "case_id",
		"label_kind":                    "kind",
		"label_cause_code":              "cause_code",
		"label_memory_id":               "memory_id",
		"label_second_memory_id":        "second_memory_id",
		"label_reason":                  "reason",
		"label_proposed_fields":         "proposed_fields",
		"label_proposed_for_memory_id":  "proposed_for_memory_id",
		"label_proposed_for_version":    "proposed_for_version",
		"label_missing_fields":          "missing_fields",
		"label_not_confirmed":           "not confirmed",
		"label_duplicate_of":            "duplicate_of",
		"label_created_at":              "created_at",
		"label_other_cases":             "Other open cases",
		"label_resolution_reason":       "Resolution reason",
		"label_proposed_change":         "Proposed change",
		"label_proposed_content":        "Proposed content",
		"label_current_content":         "Current content",
		"label_provenance":              "Provenance",
		"label_authority":               "Authority",
		"label_evidence":                "Evidence",
		"label_no_evidence":             "No evidence.",
		"label_evidence_kind":           "kind",
		"label_evidence_origin":         "origin",
		"label_evidence_excerpt":        "excerpt",
		"label_evidence_command":        "command",
		"label_evidence_url":            "url",
		"label_evidence_file_path":      "path",
		"label_evidence_commit":         "commit",
		"label_evidence_fingerprint":    "fingerprint",
		"label_evidence_exit_code":      "exit code",
		"label_evidence_source_name":    "source name",
		"label_evidence_source_version": "source version",
		"label_evidence_captured_at":    "captured at",
		"label_evidence_retrieved_at":   "retrieved at",
		"label_state":                   "State",
		"label_project_id":              "project_id",
		"label_location_id":             "location_id",
		"label_path":                    "Path",
		"label_candidates":              "Candidates",
		"label_candidate_reason":        "reason",
		"label_match_token":             "Match token",
		"label_version":                 "version",
		"label_decision_confirmation":   "Decision confirmation",
		"state_linked":                  "linked",
		"state_new":                     "new",
		"state_possible_match":          "possible match",
		"candidate_same_remote":         "same remote",
		"candidate_remote_changed":      "remote changed",
		"candidate_same_path":           "same path",
		"candidate_no_git":              "no git",
		"prompt_confirm":                "Confirm (y/n): ",
		"prompt_confirm_link":           "Confirm project link (y/n): ",
		"case_closed":                   "Case closed",
		"link_confirmed":                "Project link confirmed.",
		"link_not_confirmed":            "The project link was not confirmed.",
		"default_reason_approved":       "approved in the terminal",
		"default_reason_rejected":       "rejected in the terminal",
		"error_prefix":                  "Error",
		"refusal_no_proposed_version":   "The case does not name a proposed version: it cannot be approved until the proposal names one.",
	},
}

var projectStateTexts = map[Language]map[string]string{
	Spanish: {
		"linked":         "vinculado",
		"new":            "nuevo",
		"possible_match": "posible coincidencia",
	},
	English: {
		"linked":         "linked",
		"new":            "new",
		"possible_match": "possible match",
	},
}

var candidateReasonTexts = map[Language]map[string]string{
	Spanish: {
		"same_remote":    "mismo remoto",
		"remote_changed": "remoto cambiado",
		"same_path":      "misma ruta",
		"no_git":         "sin git",
	},
	English: {
		"same_remote":    "same remote",
		"remote_changed": "remote changed",
		"same_path":      "same path",
		"no_git":         "no git",
	},
}
