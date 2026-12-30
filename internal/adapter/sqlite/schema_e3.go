package sqlite

import (
	"context"
	"database/sql"
	"fmt"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// applyE3Schema brings a schema V2 transaction to V3 and opens the approval
// case of every active decision that is still unconfirmed (decision D-E3-1):
// §5 requires a complete decision that is not confirmed to be pending and to
// open one `approval` / `unconfirmed_decision` case on its current version.
// E1 stored such decisions with decision_confirmation='pending' and no case, so
// the migration opens exactly one case each, with proposed_for_memory_id and
// proposed_for_version pointing at that current version. Preliminary decisions
// open their case when completed, and confirmed or declined ones need none, so
// they get no case. The ids and dates come from the clock and generator the
// caller injected into Open. It runs inside the migration's single
// transaction, so a failure leaves the file as it was.
func applyE3Schema(ctx context.Context, tx *sql.Tx, clock port.Clock, ids port.IDGenerator) error {
	for _, statement := range schemaV3 {
		if _, err := tx.ExecContext(ctx, statement); err != nil {
			return fmt.Errorf("sqlite: migrate schema: %w", err)
		}
	}
	return backfillE3Schema(ctx, tx, clock, ids)
}

// backfillE3Schema opens the decision cases of a migrated file. The actor that
// opens the case is Mnemora itself, the core reflecting the specification's
// pending state, and every case is written by the same insertCase helper the
// port uses so the schema rules hold identically.
func backfillE3Schema(ctx context.Context, tx *sql.Tx, clock port.Clock, ids port.IDGenerator) error {
	rows, err := tx.QueryContext(ctx, `SELECT id, COALESCE(project_id, ''), current_version
		FROM memories
		WHERE memory_type = 'decision' AND status = 'active' AND decision_confirmation = 'pending'
		ORDER BY id ASC`)
	if err != nil {
		return fmt.Errorf("sqlite: read decisions to open cases: %w", err)
	}
	type pendingDecision struct {
		memoryID       string
		projectID      string
		currentVersion int
	}
	var decisions []pendingDecision
	for rows.Next() {
		var d pendingDecision
		if err := rows.Scan(&d.memoryID, &d.projectID, &d.currentVersion); err != nil {
			rows.Close()
			return fmt.Errorf("sqlite: scan decision to open case: %w", err)
		}
		decisions = append(decisions, d)
	}
	if err := rows.Err(); err != nil {
		rows.Close()
		return fmt.Errorf("sqlite: read decisions to open cases: %w", err)
	}
	rows.Close()

	for _, d := range decisions {
		record := port.CaseRecord{
			ID:                  ids.NewID(),
			Version:             1,
			Actor:               domain.Actor{Kind: domain.ActorMnemora, DeviceID: "mnemora"},
			CreatedAt:           clock.Now().UTC(),
			Kind:                domain.CaseKindApproval,
			CauseCode:           domain.CaseCauseUnconfirmedDecision,
			ProjectID:           domain.ID(d.projectID),
			MemoryID:            domain.ID(d.memoryID),
			ProposedForMemoryID: domain.ID(d.memoryID),
			ProposedForVersion:  d.currentVersion,
			Status:              domain.CaseStatusOpen,
		}
		if err := insertCase(ctx, tx, record); err != nil {
			return fmt.Errorf("sqlite: open decision case: %w", err)
		}
	}
	return nil
}
