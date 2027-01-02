package app

import (
	"context"
	"sort"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// DeleteEffect is what deleting a memory does to one previous memory it had
// replaced (§14): "annulled" when the deleted memory had not started yet (its
// replacement is cancelled and the previous one returns to active), or
// "succession" when it was in force (an open succession case offers the
// previous memory back).
type DeleteEffect struct {
	MemoryID domain.ID
	Effect   string
}

const (
	deleteEffectAnnulled   = "annulled"
	deleteEffectSuccession = "succession"
)

// predecessorSet is the surviving previous memories of one memory, split into
// the DIRECT ones (the To side of its own supersedes relations) and the
// INDIRECT ones (found through the deletion marks of the memories that
// replaced it, recursively). Both are sorted and without duplicates.
type predecessorSet struct {
	direct   []domain.ID
	indirect []domain.ID
}

// predecessorsOf returns the surviving previous memories of id, telling the
// direct ones from those reached through deletion marks. It guards against
// cycles and never repeats an id: a memory that is both direct and indirect is
// reported as direct only.
func predecessorsOf(ctx context.Context, tx port.MemoryTx, id domain.ID) (predecessorSet, error) {
	seen := map[domain.ID]bool{}
	visited := map[domain.ID]bool{}
	var set predecessorSet

	relations, err := tx.AllRelationsOf(ctx, id)
	if err != nil {
		return predecessorSet{}, err
	}
	for _, rel := range relations {
		if rel.RelationType != domain.RelationTypeSupersedes || rel.FromMemoryID != id {
			continue
		}
		ok, err := memorySurvives(ctx, tx, rel.ToMemoryID)
		if err != nil {
			return predecessorSet{}, err
		}
		if ok && !seen[rel.ToMemoryID] {
			seen[rel.ToMemoryID] = true
			set.direct = append(set.direct, rel.ToMemoryID)
		}
	}

	var indirect []domain.ID
	if err := collectIndirectPredecessors(ctx, tx, id, seen, visited, &indirect); err != nil {
		return predecessorSet{}, err
	}
	sort.Slice(set.direct, func(i, j int) bool { return set.direct[i] < set.direct[j] })
	sort.Slice(indirect, func(i, j int) bool { return indirect[i] < indirect[j] })
	set.indirect = indirect
	return set, nil
}

// collectIndirectPredecessors walks the deletion marks whose
// replacing_memory_ids names id: the surviving replaced ids of each mark and,
// recursively, the indirect predecessors of the marked memory. Ids already seen
// (including the direct ones) and visited memories never repeat.
func collectIndirectPredecessors(
	ctx context.Context,
	tx port.MemoryTx,
	id domain.ID,
	seen, visited map[domain.ID]bool,
	out *[]domain.ID,
) error {
	if visited[id] {
		return nil
	}
	visited[id] = true

	marks, err := tx.MarksReplacedBy(ctx, id)
	if err != nil {
		return err
	}
	for _, mark := range marks {
		for _, replaced := range mark.ReplacedMemoryIDs {
			ok, err := memorySurvives(ctx, tx, replaced)
			if err != nil {
				return err
			}
			if ok && !seen[replaced] {
				seen[replaced] = true
				*out = append(*out, replaced)
			}
		}
		if err := collectIndirectPredecessors(ctx, tx, mark.MemoryID, seen, visited, out); err != nil {
			return err
		}
	}
	return nil
}

// memorySurvives reports whether the memory row still exists.
func memorySurvives(ctx context.Context, tx port.MemoryTx, id domain.ID) (bool, error) {
	if id.IsEmpty() {
		return false, nil
	}
	if _, err := tx.CurrentMemory(ctx, id); err != nil {
		if domain.IsCode(err, domain.CodeNotFound) {
			return false, nil
		}
		return false, err
	}
	return true, nil
}

// deleteEffects computes the effects of deleting record at now (§14): only
// predecessors with status superseded and no remaining incoming supersedes
// relation from another living memory count.
//
// The effect kind depends on the deleted memory's own state and on how the
// predecessor is reached. Not started yet (valid_from after now): only the
// DIRECT predecessors are annulled (their replacement is cancelled and they
// return to active); a predecessor found through deletion marks was not really
// replaced by this scheduled memory, so it gets succession instead. In force:
// every predecessor gets succession. Already replaced or ended: no effect.
func (d Dependencies) deleteEffects(
	ctx context.Context,
	tx port.MemoryTx,
	record port.MemoryRecord,
	now time.Time,
) ([]DeleteEffect, error) {
	// A memory that was itself already replaced, whether marked superseded or
	// reached by a supersedes relation from a living memory, has no effect on
	// delete whatever its dates: it is no longer a replacement in force.
	if record.Status == domain.StatusSuperseded {
		return nil, nil
	}
	relations, err := tx.AllRelationsOf(ctx, record.ID)
	if err != nil {
		return nil, err
	}
	for _, rel := range relations {
		if rel.RelationType != domain.RelationTypeSupersedes || rel.ToMemoryID != record.ID {
			continue
		}
		ok, err := memorySurvives(ctx, tx, rel.FromMemoryID)
		if err != nil {
			return nil, err
		}
		if ok {
			return nil, nil
		}
	}

	predecessors, err := predecessorsOf(ctx, tx, record.ID)
	if err != nil {
		return nil, err
	}
	if len(predecessors.direct) == 0 && len(predecessors.indirect) == 0 {
		return nil, nil
	}

	// The effect kind of the direct and indirect predecessors.
	directEffect, indirectEffect := "", ""
	switch {
	case record.ValidFrom.After(now):
		directEffect, indirectEffect = deleteEffectAnnulled, deleteEffectSuccession
	case memoryInForce(record, now):
		directEffect, indirectEffect = deleteEffectSuccession, deleteEffectSuccession
	default:
		return nil, nil
	}

	type candidate struct {
		memoryID domain.ID
		effect   string
	}
	var candidates []candidate
	for _, prevID := range predecessors.direct {
		candidates = append(candidates, candidate{memoryID: prevID, effect: directEffect})
	}
	for _, prevID := range predecessors.indirect {
		candidates = append(candidates, candidate{memoryID: prevID, effect: indirectEffect})
	}

	out := make([]DeleteEffect, 0, len(candidates))
	for _, c := range candidates {
		prevID := c.memoryID
		prev, err := tx.CurrentMemory(ctx, prevID)
		if err != nil {
			if domain.IsCode(err, domain.CodeNotFound) {
				continue
			}
			return nil, err
		}
		if prev.Status != domain.StatusSuperseded {
			continue
		}
		// A predecessor replaced by another living memory besides the one being
		// deleted is not offered back.
		relations, err := tx.AllRelationsOf(ctx, prev.ID)
		if err != nil {
			return nil, err
		}
		replacedByOther := false
		for _, rel := range relations {
			if rel.RelationType != domain.RelationTypeSupersedes || rel.ToMemoryID != prev.ID {
				continue
			}
			if rel.FromMemoryID == record.ID {
				continue
			}
			ok, err := memorySurvives(ctx, tx, rel.FromMemoryID)
			if err != nil {
				return nil, err
			}
			if ok {
				replacedByOther = true
				break
			}
		}
		if replacedByOther {
			continue
		}
		out = append(out, DeleteEffect{MemoryID: prev.ID, Effect: c.effect})
	}
	sort.Slice(out, func(i, j int) bool { return out[i].MemoryID < out[j].MemoryID })
	return out, nil
}

// applyDeleteEffects applies the effects of a committed deletion to each
// previous memory, after the deleted memory's rows are gone (§14).
func (d Dependencies) applyDeleteEffects(
	ctx context.Context,
	tx port.MemoryTx,
	effects []DeleteEffect,
	actor domain.Actor,
	now time.Time,
) error {
	for _, effect := range effects {
		switch effect.Effect {
		case deleteEffectAnnulled:
			if err := d.applyAnnulledPredecessor(ctx, tx, effect.MemoryID, actor, now); err != nil {
				return err
			}
		case deleteEffectSuccession:
			if err := d.applySuccessionPredecessor(ctx, tx, effect.MemoryID, actor, now); err != nil {
				return err
			}
		}
	}
	return nil
}

// applyAnnulledPredecessor restores a previous memory whose scheduled
// replacement was deleted before it started: its row becomes active again with
// the status its current version's completeness gives and its own original
// valid_until from the immutable version, without a new version. An
// unconfirmed decision whose confirmation is pending gets its
// unconfirmed_decision case reopened.
func (d Dependencies) applyAnnulledPredecessor(
	ctx context.Context,
	tx port.MemoryTx,
	memoryID domain.ID,
	actor domain.Actor,
	now time.Time,
) error {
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
	completeness := domain.EvaluateCompletenessWithEvidence(version, hasEvidenceAtVersion(evidence, version.VersionNumber()))
	updated := record
	updated.Version = record.Version + 1
	updated.Status = completeness.Status
	updated.ValidUntil = version.ValidUntil()
	updated.UpdatedAt = now
	if err := tx.UpdateMemory(ctx, updated); err != nil {
		return err
	}
	if updated.MemoryType == domain.MemoryTypeDecision &&
		updated.DecisionConfirmation == domain.DecisionPending {
		if _, err := d.openDecisionCase(ctx, tx, updated.ID, caseProjectID(updated),
			version.VersionNumber(), updated.Status, updated.DecisionConfirmation, actor, now); err != nil {
			return err
		}
	}
	// §13: voiding a scheduled replacement puts the previous memory back in
	// force, so its mechanical curation runs in this same write.
	return d.curateMechanical(ctx, tx, updated.ID, now)
}

// applySuccessionPredecessor opens one succession case on the previous memory
// whose applied replacement was deleted (§14). If one is already open, it is
// left as it is.
func (d Dependencies) applySuccessionPredecessor(
	ctx context.Context,
	tx port.MemoryTx,
	memoryID domain.ID,
	actor domain.Actor,
	now time.Time,
) error {
	record, err := tx.CurrentMemory(ctx, memoryID)
	if err != nil {
		if domain.IsCode(err, domain.CodeNotFound) {
			return nil
		}
		return err
	}
	projectID := caseProjectID(record)
	if _, err := tx.FindOpenCaseByCause(ctx, projectID, domain.CaseCauseDeletionSuccession, memoryID); err == nil {
		return nil
	} else if !domain.IsCode(err, domain.CodeNotFound) {
		return err
	}
	return tx.InsertCase(ctx, port.CaseRecord{
		ID:        d.IDs.NewID(),
		Version:   1,
		Actor:     actor,
		CreatedAt: now,
		Kind:      domain.CaseKindSuccession,
		CauseCode: domain.CaseCauseDeletionSuccession,
		ProjectID: projectID,
		MemoryID:  memoryID,
		Status:    domain.CaseStatusOpen,
	})
}
