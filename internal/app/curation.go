package app

import (
	"context"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// Mechanical closure reasons recorded by the core (§13). They are stable codes,
// never prose.
const (
	// mechanicalCompleted is the reason of an incomplete_memory case closed
	// because the memory now has every expected field.
	mechanicalCompleted = "completed"
	// mechanicalLeftForce is the reason of a mechanical case closed because the
	// memory stopped being in force (replaced or expired, §13, D-E6-5).
	mechanicalLeftForce = "no_longer_in_force"
	// mechanicalNoLongerDuplicate is the reason of a duplicate case closed
	// because the two memories are no longer exact duplicates (§13).
	mechanicalNoLongerDuplicate = "no_longer_duplicate"
	// mechanicalReferenceFixed is the reason of a broken_reference case closed
	// because the reference was corrected or removed (§13).
	mechanicalReferenceFixed = "reference_fixed"
	// mechanicalEntityPresent is the reason of an entity_missing case closed
	// because the entity exists or the link was corrected (§13).
	mechanicalEntityPresent = "entity_present"
)

// mnemoraCoreActor is the actor of every closure the core performs by itself
// (§3, §13: actor_kind='mnemora' with the core device).
func mnemoraCoreActor() domain.Actor {
	return domain.Actor{Kind: domain.ActorMnemora, DeviceID: "mnemora"}
}

// curateMechanical is the single in-transaction helper of the mechanical
// curation §13 runs at the end of every write that leaves a memory in force or
// takes it out of it. It is idempotent: at most one open case per cause and
// subject, opened with the memory's missing expected fields and closed by the
// core with cause_gone when the cause disappears or the memory stops being in
// force. It also opens and closes broken_reference and entity_missing for the
// written memory, reusing curateBrokenReference and curateEntityMissing, so
// the writes and status with curate share one set of rules. pending never
// calls it; expiry by time alone writes nothing because it never runs without
// a write.
func (d Dependencies) curateMechanical(ctx context.Context, tx port.MemoryTx, memoryID domain.ID, now time.Time) error {
	if memoryID.IsEmpty() {
		return nil
	}
	record, err := tx.CurrentMemory(ctx, memoryID)
	if err != nil {
		if domain.IsCode(err, domain.CodeNotFound) {
			return nil
		}
		return err
	}
	version, err := tx.Version(ctx, record.ID, record.CurrentVersion)
	if err != nil {
		return err
	}
	evidence, err := tx.ListEvidence(ctx, record.ID, evidenceVisibilityProject(record))
	if err != nil {
		return err
	}
	completeness := domain.EvaluateCompletenessWithEvidence(version,
		hasEvidenceAtVersion(evidence, version.VersionNumber()))
	inForce := memoryInForce(record, now)
	projectID := caseProjectID(record)

	// incomplete_memory: one open case listing the missing expected fields of a
	// preliminary memory in force; closed with cause_gone when the memory is
	// complete or stops being in force.
	_, err = tx.FindOpenCaseByCause(ctx, projectID, domain.CaseCauseIncompleteMemory, record.ID)
	switch {
	case err == nil:
		complete := completeness.Status != domain.StatusPreliminary || len(completeness.MissingFields) == 0
		if !inForce || complete {
			reason := mechanicalCompleted
			if !inForce {
				reason = mechanicalLeftForce
			}
			if err := d.absorbCaseWithReason(ctx, tx, projectID, record.ID,
				domain.CaseCauseIncompleteMemory, reason, now); err != nil {
				return err
			}
		}
	case domain.IsCode(err, domain.CodeNotFound):
		if inForce && completeness.Status == domain.StatusPreliminary &&
			len(completeness.MissingFields) > 0 && !projectID.IsEmpty() {
			if err := tx.InsertCase(ctx, port.CaseRecord{
				ID:            d.IDs.NewID(),
				Version:       1,
				Actor:         mnemoraCoreActor(),
				CreatedAt:     now,
				Kind:          domain.CaseKindMechanical,
				CauseCode:     domain.CaseCauseIncompleteMemory,
				ProjectID:     projectID,
				MemoryID:      record.ID,
				MissingFields: append([]string(nil), completeness.MissingFields...),
				Status:        domain.CaseStatusOpen,
			}); err != nil {
				return err
			}
		}
	default:
		return err
	}

	if inForce {
		if err := d.curateDuplicate(ctx, tx, record, version, now); err != nil {
			return err
		}
	} else {
		// The memory stopped being in force: every open mechanical duplicate
		// case naming it, in either side of the unordered pair, closes with
		// cause_gone.
		cases, err := tx.CasesOfMemory(ctx, record.ID)
		if err != nil {
			return err
		}
		for _, c := range cases {
			if c.Status != domain.CaseStatusOpen || c.Kind != domain.CaseKindMechanical ||
				c.CauseCode != domain.CaseCauseDuplicate {
				continue
			}
			if _, err := tx.CloseCase(ctx, port.CaseClosure{
				CaseID:           c.ID,
				Resolution:       domain.CaseResolutionCauseGone,
				ResolutionReason: mechanicalLeftForce,
				Actor:            mnemoraCoreActor(),
				ResolvedAt:       now,
			}); err != nil {
				return err
			}
		}
	}
	if err := d.curateBrokenReference(ctx, tx, record, now); err != nil {
		return err
	}
	return d.curateEntityMissing(ctx, tx, record, now)
}

// curateDuplicate is the duplicate detection of §13 over an in-force memory:
// it looks for every in-force exact duplicate of the memory with the same
// criterion save and global_scope use (findExactDuplicates), never pairs a
// memory with its own scheduled replacement, opens one open mechanical
// duplicate case per unordered pair (memory_id, second_memory_id) and closes,
// with cause_gone by the core, every open duplicate case whose pair no longer
// duplicates. A duplicate between two global memories has no project, so it is
// listed in every project without revealing its origin (§13, §15, D-E6-2).
func (d Dependencies) curateDuplicate(
	ctx context.Context,
	tx port.MemoryTx,
	record port.MemoryRecord,
	version domain.MemoryVersion,
	now time.Time,
) error {
	candidates, err := d.findExactDuplicates(ctx, tx, record.ProjectID, record.Scope,
		version.Content(), version.MemoryType(), version.ScopeComponent(), now, record.ID)
	if err != nil {
		return err
	}
	peers := make(map[domain.ID]bool, len(candidates))
	for _, peer := range candidates {
		replacement, err := supersedesBetween(ctx, tx, record.ID, peer)
		if err != nil {
			return err
		}
		if !replacement {
			peers[peer] = true
		}
	}

	cases, err := tx.CasesOfMemory(ctx, record.ID)
	if err != nil {
		return err
	}
	kept := make(map[domain.ID]bool, len(peers))
	blocked := make(map[domain.ID]bool)
	for _, c := range cases {
		if c.Status != domain.CaseStatusOpen {
			continue
		}
		peer := duplicatePeerOf(c, record.ID)
		if c.Kind == domain.CaseKindContradiction {
			// §3: an open contradiction and an open duplicate never share a pair.
			blocked[peer] = true
			continue
		}
		if c.Kind != domain.CaseKindMechanical || c.CauseCode != domain.CaseCauseDuplicate {
			continue
		}
		if peers[peer] && !kept[peer] {
			kept[peer] = true
			continue
		}
		if _, err := tx.CloseCase(ctx, port.CaseClosure{
			CaseID:           c.ID,
			Resolution:       domain.CaseResolutionCauseGone,
			ResolutionReason: mechanicalNoLongerDuplicate,
			Actor:            mnemoraCoreActor(),
			ResolvedAt:       now,
		}); err != nil {
			return err
		}
	}
	projectID := record.ProjectID
	if record.Scope == domain.ScopeGlobal {
		projectID = ""
	}
	for _, peer := range candidates {
		if !peers[peer] || kept[peer] || blocked[peer] {
			continue
		}
		if err := tx.InsertCase(ctx, port.CaseRecord{
			ID:             d.IDs.NewID(),
			Version:        1,
			Actor:          mnemoraCoreActor(),
			CreatedAt:      now,
			Kind:           domain.CaseKindMechanical,
			CauseCode:      domain.CaseCauseDuplicate,
			ProjectID:      projectID,
			MemoryID:       record.ID,
			SecondMemoryID: peer,
			Status:         domain.CaseStatusOpen,
		}); err != nil {
			return err
		}
		kept[peer] = true
	}
	return nil
}

// findExactDuplicates returns every currently valid exact duplicate of the
// given version fields (§11, §13), with the criterion findExactDuplicate
// applies. exclude, when set, keeps the memory being curated out of the
// answer.
func (d Dependencies) findExactDuplicates(
	ctx context.Context,
	tx port.MemoryTx,
	projectID domain.ID,
	scope domain.Scope,
	content string,
	memoryType domain.MemoryType,
	scopeComponent string,
	at time.Time,
	exclude domain.ID,
) ([]domain.ID, error) {
	query := port.DuplicateQuery{
		Content:         content,
		MemoryType:      memoryType,
		Scope:           scope,
		ScopeComponent:  scopeComponent,
		At:              at,
		ExcludeMemoryID: exclude,
	}
	if scope == domain.ScopeProject {
		query.ProjectID = projectID
	}
	return tx.ExactDuplicates(ctx, query)
}

// duplicatePeerOf returns the other memory of a duplicate case pair.
func duplicatePeerOf(c port.CaseRecord, memoryID domain.ID) domain.ID {
	if c.MemoryID == memoryID {
		return c.SecondMemoryID
	}
	return c.MemoryID
}

// supersedesBetween reports whether a supersedes relation joins the two
// memories in either direction, the way a memory and its own scheduled
// replacement are joined (§13).
func supersedesBetween(ctx context.Context, tx port.MemoryTx, first, second domain.ID) (bool, error) {
	relations, err := tx.AllRelationsOf(ctx, first)
	if err != nil {
		return false, err
	}
	for _, rel := range relations {
		if rel.RelationType != domain.RelationTypeSupersedes {
			continue
		}
		if (rel.FromMemoryID == first && rel.ToMemoryID == second) ||
			(rel.FromMemoryID == second && rel.ToMemoryID == first) {
			return true, nil
		}
	}
	return false, nil
}
