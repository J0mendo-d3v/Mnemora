package terminal

// The texts below are the interface strings of §15: the core returns stable
// codes and data, and the clients translate them into Spanish or English.
// Spanish is neutral and professional (no exclamation marks, no informal
// second person). Every map has the same keys in both languages; the tests
// fail when a language lacks a key or a domain error code has no text.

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
