package sqlite

import (
	"context"
	"database/sql"
	"fmt"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// TraverseRelations implements the read-only graph walk of `traverse` (§15).
//
// The walk is a breadth-first search over `relations` run as one recursive CTE
// with a path guard, so a cycle terminates inside SQLite, and with the depth
// cap inside the statement. Every hop applies the visibility predicate of the
// starting memory's project (the same rule ListRelations uses: same project or
// global, and global only for a global start), so a memory of another project
// is never entered at any depth and never named in an edge or an excluded stop
// (T148 at depth). A hop only expands through an active, in-force,
// non-proposal memory: a relation reaching a visible memory that is not
// traversable is returned as an edge marked with the status that stopped the
// walk, and its relations are never followed. The starting memory is the root
// and is never returned as a node.
// The row limit is applied in SQL to the reached memories and to the returned
// edges; when one more node or one more edge exists than the limit, the answer
// reports Truncated.
func (t *msTx) TraverseRelations(ctx context.Context, query port.TraverseQuery) (port.TraverseResult, error) {
	if query.MemoryID.IsEmpty() {
		return port.TraverseResult{}, domain.NewError(domain.CodeInvalidInput, "memory_id", nil)
	}
	if query.Depth < 1 || query.Depth > domain.TraverseMaxDepth {
		return port.TraverseResult{}, domain.NewError(domain.CodeInvalidInput, "depth", nil)
	}
	if query.Limit < 1 {
		return port.TraverseResult{}, domain.NewError(domain.CodeInvalidInput, "limit", nil)
	}
	if query.Direction != domain.TraverseDirectionOut &&
		query.Direction != domain.TraverseDirectionIn &&
		query.Direction != domain.TraverseDirectionBoth {
		return port.TraverseResult{}, domain.NewError(domain.CodeInvalidInput, "direction", nil)
	}
	if query.At.IsZero() {
		return port.TraverseResult{}, domain.NewError(domain.CodeInvalidInput, "at", nil)
	}
	at, err := formatTime(query.At, "at")
	if err != nil {
		return port.TraverseResult{}, err
	}

	// The starting memory fixes the visibility of the whole walk: a project
	// memory is read as its project, a global memory as the global visibility
	// (empty), exactly like ListRelations and get (§5, T107). A missing start
	// is not_found and reveals nothing.
	projectID, err := t.traverseVisibilityProject(ctx, query.MemoryID)
	if err != nil {
		return port.TraverseResult{}, err
	}

	out := port.TraverseResult{
		Nodes: make([]port.TraverseNode, 0),
		Edges: make([]port.TraverseEdge, 0),
	}
	nodes, nodesTruncated, err := t.traverseNodes(ctx, query, projectID, at)
	if err != nil {
		return port.TraverseResult{}, err
	}
	out.Nodes = nodes

	kept := make(map[domain.ID]bool, len(nodes))
	for _, node := range nodes {
		kept[node.MemoryID] = true
	}
	edges, edgesTruncated, err := t.traverseEdges(ctx, query, projectID, at, kept)
	if err != nil {
		return port.TraverseResult{}, err
	}
	out.Edges = edges
	out.Truncated = nodesTruncated || edgesTruncated
	return out, nil
}

// traverseVisibilityProject reads the project the walk is scoped by: the
// project of the starting memory, or empty when that memory is global.
func (t *msTx) traverseVisibilityProject(ctx context.Context, memoryID domain.ID) (domain.ID, error) {
	rows, err := t.query(ctx, `SELECT scope, project_id FROM memories WHERE id = ?`, string(memoryID))
	if err != nil {
		return "", err
	}
	defer rows.Close()
	if !rows.Next() {
		if err := rows.Err(); err != nil {
			return "", fmt.Errorf("sqlite: read traverse root: %w", err)
		}
		return "", domain.NewError(domain.CodeNotFound, "memory_id", nil)
	}
	var (
		scope     string
		projectID sql.NullString
	)
	if err := rows.Scan(&scope, &projectID); err != nil {
		return "", fmt.Errorf("sqlite: scan traverse root: %w", err)
	}
	if err := rows.Err(); err != nil {
		return "", fmt.Errorf("sqlite: read traverse root: %w", err)
	}
	if domain.Scope(scope) == domain.ScopeProject {
		return domain.ID(projectID.String), nil
	}
	return "", nil
}

// traverseWalk is the recursive CTE shared by the node and the edge query: the
// frontier `hop` visits each (memory, depth) pair at most once, so the work is
// bounded by the reachable memories times the depth cap and never by the
// number of simple paths of a dense graph (UNION drops the duplicate rows a
// cycle or a hub would otherwise re-expand at every path). `walk` folds the
// frontier to the first hop that reached each memory, and `reached` cuts that
// to the row limit (limit+1 when the caller needs to see the overflow). The
// starting memory stays in `walk` at depth 0 so the edge query can reach the
// relations leaving the root. args are the bound values of the placeholders, in
// the order the statement places them.
func traverseWalk(query port.TraverseQuery, projectID domain.ID, at string, reachLimit int) (cte string, args []any) {
	next, join := traverseDirection(query.Direction, "h")
	visibility, visibilityArgs := traverseVisibility("mt", projectID)
	traversable, traversableArgs := traversableAt("mt", at)

	cte = `WITH RECURSIVE hop(memory_id, depth) AS (
			SELECT ?, 0
			UNION
			SELECT ` + next + `, h.depth + 1
			FROM hop h
			JOIN relations r ON ` + join + `
			JOIN memories mt ON mt.id = ` + next + `
			WHERE h.depth < ?
				AND ` + visibility + `
				AND ` + traversable + `
		),
		walk(memory_id, depth) AS (
			SELECT memory_id, MIN(depth) AS depth FROM hop GROUP BY memory_id
		),
		reached(memory_id, depth) AS (
			SELECT memory_id, depth FROM walk
			WHERE depth > 0
			ORDER BY depth ASC, memory_id ASC
			LIMIT ?
		)`
	args = []any{string(query.MemoryID), query.Depth}
	args = append(args, visibilityArgs...)
	args = append(args, traversableArgs...)
	args = append(args, reachLimit)
	return cte, args
}

// traverseDirection returns the expression of the next memory and the join of a
// relation to the current frontier memory, over the relation alias r and the
// frontier alias given by the caller (h in the walk, w in the edge query).
func traverseDirection(direction domain.TraverseDirection, frontier string) (string, string) {
	switch direction {
	case domain.TraverseDirectionIn:
		return "r.from_memory_id", "r.to_memory_id = " + frontier + ".memory_id"
	case domain.TraverseDirectionOut:
		return "r.to_memory_id", "r.from_memory_id = " + frontier + ".memory_id"
	default:
		return "CASE WHEN r.from_memory_id = " + frontier + ".memory_id THEN r.to_memory_id ELSE r.from_memory_id END",
			"(r.from_memory_id = " + frontier + ".memory_id OR r.to_memory_id = " + frontier + ".memory_id)"
	}
}

// traverseVisibility is the project visibility predicate of a memory alias: a
// project memory is visible only to its own project and a global memory to
// every project; no project filter sees only global memories.
func traverseVisibility(alias string, projectID domain.ID) (string, []any) {
	if projectID.IsEmpty() {
		return alias + ".scope = 'global'", nil
	}
	return "(" + alias + ".scope = 'global' OR " + alias + ".project_id = ?)", []any{string(projectID)}
}

// traversableAt is the predicate of a memory that takes part in the walk:
// active, in force at the query instant and not a pending or rejected proposal.
func traversableAt(alias, at string) (string, []any) {
	predicate := "(" + alias + ".status = 'active' AND " + alias + ".valid_from <= ? AND (" +
		alias + ".valid_until IS NULL OR " + alias + ".valid_until > ?) AND " +
		alias + ".proposal_state <> 'pending_approval' AND " +
		alias + ".proposal_state <> 'rejected')"
	return predicate, []any{at, at}
}

// traverseNodes runs the walk and returns the reached memories in breadth-first
// order, capped at the query limit; truncated reports that one more memory
// exists than the limit.
func (t *msTx) traverseNodes(ctx context.Context, query port.TraverseQuery, projectID domain.ID, at string) ([]port.TraverseNode, bool, error) {
	walk, args := traverseWalk(query, projectID, at, query.Limit+1)
	statement := walk + `
		SELECT w.memory_id, w.depth, mt.status, mt.scope, COALESCE(mt.project_id, ''),
			COALESCE(mt.memory_type, ''), COALESCE(mv.retrieval_cue, ''), COALESCE(mv.content, '')
		FROM reached w
		JOIN memories mt ON mt.id = w.memory_id
		JOIN memory_versions mv ON mv.memory_id = mt.id AND mv.version_number = mt.current_version
		ORDER BY w.depth ASC, w.memory_id ASC`

	rows, err := t.query(ctx, statement, args...)
	if err != nil {
		return nil, false, err
	}
	defer rows.Close()
	out := make([]port.TraverseNode, 0)
	for rows.Next() {
		var (
			id, status, scope, projectID, memoryType, cue, content string
			depth                                                  int
		)
		if err := rows.Scan(&id, &depth, &status, &scope, &projectID, &memoryType, &cue, &content); err != nil {
			return nil, false, fmt.Errorf("sqlite: scan traverse node: %w", err)
		}
		out = append(out, port.TraverseNode{
			MemoryID:     domain.ID(id),
			Depth:        depth,
			Status:       domain.Status(status),
			MemoryType:   domain.MemoryType(memoryType),
			Scope:        domain.Scope(scope),
			ProjectID:    domain.ID(projectID),
			RetrievalCue: cue,
			Content:      content,
		})
	}
	if err := rows.Err(); err != nil {
		return nil, false, fmt.Errorf("sqlite: list traverse nodes: %w", err)
	}
	truncated := len(out) > query.Limit
	if truncated {
		out = out[:query.Limit]
	}
	return out, truncated, nil
}

// traverseEdges enumerates the relation edges leaving the root or a reached
// memory below the depth cap, within the visibility of the walk. An edge to a
// traversable memory that the row limit cut is omitted, and so are the edges of
// a source the limit cut, so the answer never names a memory outside the
// returned nodes. An edge to a visible memory that is not traversable is
// returned marked with the status that stopped the walk, and that includes a
// replacement candidate under proposal (pending_approval or rejected), which
// is not vigente (§3, §5): its edge is a marked excluded stop, never silently
// dropped. The edge cap is the same row limit as the nodes; when one more edge
// exists, truncated reports it so the caller never gets a silently incomplete
// graph.
func (t *msTx) traverseEdges(
	ctx context.Context,
	query port.TraverseQuery,
	projectID domain.ID,
	at string,
	kept map[domain.ID]bool,
) ([]port.TraverseEdge, bool, error) {
	next, join := traverseDirection(query.Direction, "w")
	visibility, visibilityArgs := traverseVisibility("mt", projectID)
	traversable, traversableArgs := traversableAt("mt", at)
	excludedStatus := `CASE WHEN mt.status <> 'active' THEN mt.status
		WHEN mt.valid_from > ? OR (mt.valid_until IS NOT NULL AND mt.valid_until <= ?) THEN 'expired'
		ELSE mt.status END`

	walk, args := traverseWalk(query, projectID, at, query.Limit)
	// Only the root and the returned memories contribute edges, and an edge to
	// a traversable memory the row limit cut is omitted, so the row limit
	// bounds the edge statement itself instead of being applied after every
	// edge of the walk is materialized. An edge to a visible, non-traversable
	// memory is kept: it is the excluded stop the caller must see marked, and
	// that covers a proposal candidate too. GROUP BY r.id collapses the
	// duplicates of a both-direction walk to the earliest hop that used the
	// relation. The limit probes one edge past the cap so the overflow is
	// reported instead of silently cutting the graph.
	statement := walk + `
		SELECT w.memory_id AS source_id, r.id, r.relation_type, r.from_memory_id, r.to_memory_id,
			COALESCE(r.reason, ''), mt.id,
			CASE WHEN ` + traversable + ` THEN 1 ELSE 0 END AS target_traversable,
			` + excludedStatus + `
		FROM walk w
		JOIN relations r ON ` + join + `
		JOIN memories mt ON mt.id = ` + next + `
		WHERE w.depth < ?
			AND ` + visibility + `
			AND (w.depth = 0 OR w.memory_id IN (SELECT memory_id FROM reached))
			AND (NOT ` + traversable + ` OR ` + next + ` = ?
				OR ` + next + ` IN (SELECT memory_id FROM reached))
		GROUP BY r.id
		ORDER BY MIN(w.depth) ASC, r.created_at ASC, r.id ASC
		LIMIT ?`
	args = append(args, traversableArgs...)
	args = append(args, at, at)
	args = append(args, query.Depth)
	args = append(args, visibilityArgs...)
	args = append(args, traversableArgs...)
	args = append(args, string(query.MemoryID), query.Limit+1)

	rows, err := t.query(ctx, statement, args...)
	if err != nil {
		return nil, false, err
	}
	defer rows.Close()

	edges := make([]port.TraverseEdge, 0)
	seenEdges := make(map[domain.ID]bool)
	for rows.Next() {
		var (
			sourceID, relationID, relationType, fromID, toID, reason string
			targetID, excludedAs                                     string
			targetTraversable                                        int
		)
		if err := rows.Scan(&sourceID, &relationID, &relationType, &fromID, &toID, &reason,
			&targetID, &targetTraversable, &excludedAs); err != nil {
			return nil, false, fmt.Errorf("sqlite: scan traverse edge: %w", err)
		}
		source := domain.ID(sourceID)
		if source != query.MemoryID && !kept[source] {
			// The source was cut by the row limit: its own edges belong to a
			// node the caller did not receive.
			continue
		}
		if seenEdges[domain.ID(relationID)] {
			continue
		}
		target := domain.ID(targetID)
		if targetTraversable == 1 && target != query.MemoryID && !kept[target] {
			// The target was cut by the row limit: omit the edge so the answer
			// stays bounded.
			continue
		}
		seenEdges[domain.ID(relationID)] = true
		edge := port.TraverseEdge{
			RelationID:   domain.ID(relationID),
			RelationType: domain.RelationType(relationType),
			FromMemoryID: domain.ID(fromID),
			ToMemoryID:   domain.ID(toID),
			Reason:       reason,
		}
		if targetTraversable == 0 && target != query.MemoryID {
			edge.Excluded = domain.Status(excludedAs)
		}
		edges = append(edges, edge)
	}
	if err := rows.Err(); err != nil {
		return nil, false, fmt.Errorf("sqlite: list traverse edges: %w", err)
	}
	truncated := len(edges) > query.Limit
	if truncated {
		edges = edges[:query.Limit]
	}
	return edges, truncated, nil
}
