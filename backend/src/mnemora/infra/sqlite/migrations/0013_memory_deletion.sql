-- Spec 7.3, 7.5, 7.6, 16.2, 16.3: destructive deletion requires an explicit
-- recorded consent approval linked to audit, and Curator maintenance/delete
-- operations store idempotent results for safe retries (R-X3, R4).
-- memory_approvals is append-only like audit_events: who (actor), what
-- (memory_id + operation), when (approved_at) and reason are immutable.
-- memory_operation_idempotency stores one result per (tenant, project,
-- idempotency_key) across promote/mark_uncertain/deprecate/delete routes.

CREATE TABLE memory_approvals (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default' CHECK (length(tenant_id) > 0),
    project_id TEXT NOT NULL CHECK (length(project_id) > 0),
    memory_id TEXT NOT NULL REFERENCES memory_items(id),
    operation TEXT NOT NULL CHECK (operation IN ('DELETE')),
    actor TEXT NOT NULL CHECK (length(actor) > 0),
    reason TEXT NOT NULL CHECK (length(reason) > 0),
    approved_at TEXT NOT NULL,
    audit_event_id TEXT NOT NULL REFERENCES audit_events(id)
);

CREATE INDEX idx_memory_approvals_memory
    ON memory_approvals (memory_id, operation);

CREATE INDEX idx_memory_approvals_audit
    ON memory_approvals (audit_event_id);

CREATE TRIGGER memory_approvals_append_only_update
BEFORE UPDATE ON memory_approvals
BEGIN
    SELECT RAISE(ABORT, 'memory_approvals is append-only: UPDATE is not allowed');
END;

CREATE TRIGGER memory_approvals_append_only_delete
BEFORE DELETE ON memory_approvals
BEGIN
    SELECT RAISE(ABORT, 'memory_approvals is append-only: DELETE is not allowed');
END;

CREATE TABLE memory_operation_idempotency (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default' CHECK (length(tenant_id) > 0),
    project_id TEXT NOT NULL CHECK (length(project_id) > 0),
    idempotency_key TEXT NOT NULL CHECK (length(idempotency_key) > 0),
    operation TEXT NOT NULL CHECK (operation IN (
        'promote',
        'mark_uncertain',
        'deprecate',
        'delete'
    )),
    memory_id TEXT NOT NULL REFERENCES memory_items(id),
    state TEXT NOT NULL CHECK (state IN (
        'CANDIDATE',
        'ACTIVE',
        'UNCERTAIN',
        'DEPRECATED',
        'DELETED'
    )),
    approval_id TEXT REFERENCES memory_approvals(id),
    created_at TEXT NOT NULL,
    CHECK (operation <> 'delete' OR approval_id IS NOT NULL),
    UNIQUE (tenant_id, project_id, idempotency_key)
);

CREATE INDEX idx_memory_operation_idempotency_memory
    ON memory_operation_idempotency (memory_id);
