package app

import (
	"context"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// globalScopeDuplicate returns the exact global duplicate the promotion of
// memoryID to global scope would meet (§5, §11, T101): same normalised
// content, memory_type and scope_component among the currently valid global
// memories. It only reads.
func (d Dependencies) globalScopeDuplicate(ctx context.Context, tx port.MemoryTx, memoryID domain.ID, now time.Time) (domain.ID, error) {
	record, err := tx.CurrentMemory(ctx, memoryID)
	if err != nil {
		return "", err
	}
	version, err := tx.Version(ctx, memoryID, record.CurrentVersion)
	if err != nil {
		return "", err
	}
	return d.findExactDuplicate(ctx, tx, "", domain.ScopeGlobal, version.Content(),
		version.MemoryType(), version.ScopeComponent(), now, memoryID)
}

// promoteGlobalScope applies an approved global_scope case (§5, T100, T101,
// T126, D-E3-2). The same memory becomes global with project_id null and the
// source project kept in origin_project_id; no new version is created because
// scope is not versioned. Its entity links of the current version gain global
// entities found or created by kind and normalised name, while the project
// links stay untouched as history. A confirmation confirm_global records the
// user's approval for the exact version. An existing global duplicate is
// reported and never merged.
func (d Dependencies) promoteGlobalScope(
	ctx context.Context,
	tx port.MemoryTx,
	record port.CaseRecord,
	memory port.MemoryRecord,
	version domain.MemoryVersion,
	actor domain.Actor,
	now time.Time,
) (domain.ID, error) {
	duplicateOf, err := d.globalScopeDuplicate(ctx, tx, memory.ID, now)
	if err != nil {
		return "", err
	}
	contentConfirmed := version.ProvenanceLevel() != domain.ProvenanceCited
	if _, err := d.moveToGlobal(ctx, tx, memory, version, contentConfirmed, now); err != nil {
		return "", err
	}
	if err := tx.PutConfirmation(ctx, port.ConfirmationRecord{
		ID:            d.IDs.NewID(),
		Version:       1,
		MemoryID:      memory.ID,
		MemoryVersion: version.VersionNumber(),
		CaseID:        record.ID,
		Action:        port.ActionConfirmGlobal,
		PersonID:      actor.PersonID,
		DeviceID:      actor.DeviceID,
		CapturedAt:    now,
		CreatedAt:     now,
	}); err != nil {
		return "", err
	}
	// §13: the approved memory stays in force, so its mechanical curation runs
	// at the end of this write.
	if err := d.curateMechanical(ctx, tx, memory.ID, now); err != nil {
		return "", err
	}
	return duplicateOf, nil
}

// promoteTrustedGlobal applies a trusted-client update carrying scope='global'
// (S5, §5, T08): the same memory becomes global with project_id null, its
// origin project kept in origin_project_id and its entity links of the current
// version gaining global entities, without an approval case because the
// trusted path confirms the move itself. It returns the updated memory row and
// writes no confirmation: the caller writes the confirm_global row of the exact
// version.
func (d Dependencies) promoteTrustedGlobal(
	ctx context.Context,
	tx port.MemoryTx,
	memory port.MemoryRecord,
	version domain.MemoryVersion,
	confirmed bool,
	now time.Time,
) (port.MemoryRecord, error) {
	return d.moveToGlobal(ctx, tx, memory, version, confirmed, now)
}

// moveToGlobal performs the shared work of a scope move to global (T100,
// T08, D-E3-2): the global entities of the current version are found or
// created by kind and normalised name and linked to that version while the
// project links stay as history, and the memory row becomes global with
// project_id null and origin_project_id holding the source project.
func (d Dependencies) moveToGlobal(
	ctx context.Context,
	tx port.MemoryTx,
	memory port.MemoryRecord,
	version domain.MemoryVersion,
	confirmed bool,
	now time.Time,
) (port.MemoryRecord, error) {
	entities, err := tx.EntitiesOfVersion(ctx, memory.ID, memory.CurrentVersion)
	if err != nil {
		return port.MemoryRecord{}, err
	}
	linked := map[domain.ID]bool{}
	for _, entity := range entities {
		global, err := d.globalEntityFor(ctx, tx, entity, now)
		if err != nil {
			return port.MemoryRecord{}, err
		}
		if linked[global.ID()] {
			continue
		}
		linked[global.ID()] = true
		if err := tx.LinkEntity(ctx, port.MemoryEntityLink{
			MemoryID:      memory.ID,
			VersionNumber: memory.CurrentVersion,
			EntityID:      global.ID(),
		}); err != nil {
			return port.MemoryRecord{}, err
		}
	}

	origin := memory.OriginProjectID
	if origin.IsEmpty() {
		origin = memory.ProjectID
	}
	updated := memory
	updated.Version = memory.Version + 1
	updated.Scope = domain.ScopeGlobal
	updated.ProjectID = ""
	updated.OriginProjectID = origin
	updated.Authority = version.Authority(confirmed)
	updated.UpdatedAt = now
	if err := tx.UpdateMemory(ctx, updated); err != nil {
		return port.MemoryRecord{}, err
	}
	return updated, nil
}

// globalEntityFor finds or creates the global entity with the kind and
// normalised name of a project entity and returns it (T100, D-E3-2).
func (d Dependencies) globalEntityFor(ctx context.Context, tx port.MemoryTx, entity domain.Entity, now time.Time) (domain.Entity, error) {
	key := port.EntityKey{
		Scope:          domain.ScopeGlobal,
		Kind:           entity.Kind(),
		NormalizedName: entity.NormalizedName(),
	}
	existing, err := tx.FindEntity(ctx, key)
	switch {
	case err == nil:
		return existing, nil
	case domain.IsCode(err, domain.CodeNotFound):
	default:
		return domain.Entity{}, err
	}
	candidate, err := domain.NewEntity(entity.Name(), entity.Kind(), domain.ScopeGlobal, "", now)
	if err != nil {
		return domain.Entity{}, err
	}
	return tx.InsertEntity(ctx, candidate.WithID(d.IDs.NewID()))
}
