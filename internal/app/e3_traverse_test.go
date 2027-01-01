package app

import (
	"context"
	"reflect"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// traverse helpers: the tests call the public use case through both entry
// points, never the store directly, so the operation is exercised the way a
// client uses it.

func (h *t5) agentTraverse(t *testing.T, req TraverseRequest) (TraverseResult, error) {
	t.Helper()
	if req.Actor == (domain.Actor{}) {
		req.Actor = agentActor()
	}
	return h.agent.Traverse(context.Background(), req)
}

func (h *t5) trustedTraverse(t *testing.T, req TraverseRequest) (TraverseResult, error) {
	t.Helper()
	if req.Actor == (domain.Actor{}) {
		req.Actor = personActor()
	}
	return h.trusted.Traverse(context.Background(), req)
}

// traverseIDs lists the memory ids reached by a traversal, in answer order.
func traverseIDs(res TraverseResult) []domain.ID {
	out := make([]domain.ID, 0, len(res.Entries))
	for _, entry := range res.Entries {
		out = append(out, entry.MemoryID)
	}
	return out
}

func traverseEntry(t *testing.T, res TraverseResult, id domain.ID) TraverseEntry {
	t.Helper()
	for _, entry := range res.Entries {
		if entry.MemoryID == id {
			return entry
		}
	}
	t.Fatalf("traverse entries %v do not contain %q", traverseIDs(res), id)
	return TraverseEntry{}
}

func hasTraverseEdge(edges []TraverseEdge, relationType domain.RelationType, from, to domain.ID) bool {
	for _, edge := range edges {
		if edge.RelationType == relationType && edge.FromMemoryID == from && edge.ToMemoryID == to {
			return true
		}
	}
	return false
}

func traverseEdge(t *testing.T, res TraverseResult, relationType domain.RelationType, from, to domain.ID) TraverseEdge {
	t.Helper()
	for _, edge := range res.Edges {
		if edge.RelationType == relationType && edge.FromMemoryID == from && edge.ToMemoryID == to {
			return edge
		}
	}
	t.Fatalf("traverse edges %+v lack %s %q -> %q", res.Edges, relationType, from, to)
	return TraverseEdge{}
}

// T-TR-1: a traversal follows relates_to relations at one and two hops in the
// requested direction, and returns the content of each reached memory.
func TestTTR1TraverseFollowsRelatesToAtOneAndTwoHops(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "ttr1-a", "El motor de base de datos es SQLite.", folder)
	b := h.saveSearch(t, "ttr1-b", "El motor admite transacciones ACID.", folder)
	c := h.saveSearch(t, "ttr1-c", "Las transacciones usan WAL en disco.", folder)
	for _, pair := range []struct {
		key      string
		from, to domain.ID
	}{
		{"ttr1-ab", a.MemoryID, b.MemoryID},
		{"ttr1-bc", b.MemoryID, c.MemoryID},
	} {
		if _, err := h.agentLink(t, LinkRequest{
			IdempotencyKey: pair.key, FromMemoryID: pair.from, ToMemoryID: pair.to,
			RelationType: domain.RelationTypeRelatesTo,
		}); err != nil {
			t.Fatalf("Link(%s) = %v", pair.key, err)
		}
	}

	// One hop from A in the outgoing direction reaches B only.
	one, err := h.agentTraverse(t, TraverseRequest{MemoryID: a.MemoryID, Depth: 1, Direction: "out"})
	if err != nil {
		t.Fatalf("Traverse one hop = %v", err)
	}
	if got := traverseIDs(one); !reflect.DeepEqual(got, []domain.ID{b.MemoryID}) {
		t.Errorf("one-hop entries = %v, want [%s]", got, b.MemoryID)
	}
	if one.Entries[0].Depth != 1 || one.Entries[0].Content != "El motor admite transacciones ACID." {
		t.Errorf("one-hop entry = %+v, want depth 1 with its content", one.Entries[0])
	}
	if !hasTraverseEdge(one.Edges, domain.RelationTypeRelatesTo, a.MemoryID, b.MemoryID) {
		t.Errorf("one-hop edges = %+v, want A -> B", one.Edges)
	}
	if one.Truncated {
		t.Errorf("one-hop result = %+v, want not truncated", one)
	}

	// Two hops from A reach B at depth 1 and C at depth 2.
	two, err := h.trustedTraverse(t, TraverseRequest{MemoryID: a.MemoryID, Depth: 2, Direction: "out"})
	if err != nil {
		t.Fatalf("Traverse two hops = %v", err)
	}
	if got := traverseIDs(two); len(got) != 2 || got[0] != b.MemoryID || got[1] != c.MemoryID {
		t.Errorf("two-hop entries = %v, want [%s %s]", got, b.MemoryID, c.MemoryID)
	}
	if traverseEntry(t, two, b.MemoryID).Depth != 1 || traverseEntry(t, two, c.MemoryID).Depth != 2 {
		t.Errorf("two-hop depths = %+v, want B at 1 and C at 2", two.Entries)
	}
	if !hasTraverseEdge(two.Edges, domain.RelationTypeRelatesTo, b.MemoryID, c.MemoryID) {
		t.Errorf("two-hop edges = %+v, want A -> B and B -> C", two.Edges)
	}

	// Incoming direction walks back from C to A.
	in, err := h.agentTraverse(t, TraverseRequest{MemoryID: c.MemoryID, Depth: 2, Direction: "in"})
	if err != nil {
		t.Fatalf("Traverse incoming = %v", err)
	}
	if got := traverseIDs(in); len(got) != 2 || got[0] != b.MemoryID || got[1] != a.MemoryID {
		t.Errorf("incoming entries = %v, want [%s %s]", got, b.MemoryID, a.MemoryID)
	}

	// The default direction is both, reaching both sides of the middle memory.
	both, err := h.agentTraverse(t, TraverseRequest{MemoryID: b.MemoryID, Depth: 1})
	if err != nil {
		t.Fatalf("Traverse default direction = %v", err)
	}
	got := traverseIDs(both)
	if len(got) != 2 || !containsSearchID(got, a.MemoryID) || !containsSearchID(got, c.MemoryID) {
		t.Errorf("both-direction entries = %v, want A and C", got)
	}
}

// T-TR-2: a supersedes chain is followed with its own relation type, from the
// new memory to the replaced one.
func TestTTR2TraverseFollowsSupersedesChain(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	newer := h.saveSearch(t, "ttr2-newer", "El motor de base de datos usa SQLite 3.", folder)
	older := h.saveSearch(t, "ttr2-older", "El motor de base de datos usaba SQLite 2.", folder)
	oldest := h.saveSearch(t, "ttr2-oldest", "El motor de base de datos usaba archivos planos.", folder)
	now := h.deps.Clock.Now().UTC()
	for i, pair := range []struct {
		id       domain.ID
		from, to domain.ID
	}{
		{"ttr2-rel-1", newer.MemoryID, older.MemoryID},
		{"ttr2-rel-2", older.MemoryID, oldest.MemoryID},
	} {
		if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
			return tx.InsertRelation(ctx, port.RelationRecord{
				ID: pair.id, Version: 1, Actor: agentActor(), CreatedAt: now.Add(time.Duration(i) * time.Second),
				RelationType: domain.RelationTypeSupersedes, FromMemoryID: pair.from, ToMemoryID: pair.to,
			})
		}); err != nil {
			t.Fatalf("seed supersedes relation %d: %v", i, err)
		}
	}

	res, err := h.agentTraverse(t, TraverseRequest{MemoryID: newer.MemoryID, Depth: 2, Direction: "out"})
	if err != nil {
		t.Fatalf("Traverse supersedes chain = %v", err)
	}
	if got := traverseIDs(res); len(got) != 2 || got[0] != older.MemoryID || got[1] != oldest.MemoryID {
		t.Fatalf("supersedes entries = %v, want [%s %s]", got, older.MemoryID, oldest.MemoryID)
	}
	edge := traverseEdge(t, res, domain.RelationTypeSupersedes, newer.MemoryID, older.MemoryID)
	if edge.RelationID != "ttr2-rel-1" || edge.Reason != "" {
		t.Errorf("supersedes edge = %+v, want rel-1 with no reason", edge)
	}
	if !hasTraverseEdge(res.Edges, domain.RelationTypeSupersedes, older.MemoryID, oldest.MemoryID) {
		t.Errorf("supersedes edges = %+v, want both links", res.Edges)
	}
}

// T-TR-3: contradicts relations are included with the reason the client
// declared, reachable in either direction because the relation is symmetric.
func TestTTR3TraverseIncludesContradictionsWithReason(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	first := h.saveSearch(t, "ttr3-first", "El motor de base de datos es SQLite.", folder)
	second := h.saveSearch(t, "ttr3-second", "El motor de base de datos no es SQLite.", folder)
	linked, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "ttr3-link", FromMemoryID: first.MemoryID, ToMemoryID: second.MemoryID,
		RelationType: domain.RelationTypeContradicts, Reason: "una dice que si y la otra que no",
	})
	if err != nil {
		t.Fatalf("Link = %v", err)
	}

	for _, tc := range []struct {
		name   string
		start  domain.ID
		target domain.ID
	}{
		{"stored direction", first.MemoryID, second.MemoryID},
		{"reverse direction", second.MemoryID, first.MemoryID},
	} {
		t.Run(tc.name, func(t *testing.T) {
			res, err := h.agentTraverse(t, TraverseRequest{MemoryID: tc.start, Depth: 1})
			if err != nil {
				t.Fatalf("Traverse = %v", err)
			}
			if got := traverseIDs(res); !reflect.DeepEqual(got, []domain.ID{tc.target}) {
				t.Fatalf("entries = %v, want [%s]", got, tc.target)
			}
			edge := traverseEdge(t, res, domain.RelationTypeContradicts, first.MemoryID, second.MemoryID)
			if edge.Reason != "una dice que si y la otra que no" || edge.RelationID != linked.RelationID {
				t.Errorf("contradicts edge = %+v, want relation %q with its reason", edge, linked.RelationID)
			}
		})
	}
}

// T-TR-4: a memory of another project reachable in the second hop never
// appears, reveals nothing, and does not break the traversal of the local
// chain (T148 at depth).
func TestTTR4TraverseNeverRevealsAnotherProjectsMemoryAtAnyDepth(t *testing.T) {
	h := newT5(t)
	folderOne := h.folder(t, "one")
	folderTwo := h.folder(t, "two")
	own := h.saveSearch(t, "ttr4-own", "El motor de base de datos es SQLite.", folderOne)
	middle := h.saveSearch(t, "ttr4-middle", "El motor admite transacciones ACID.", folderOne)
	local := h.saveSearch(t, "ttr4-local", "El motor usa WAL en disco.", folderOne)
	foreign := h.saveSearch(t, "ttr4-foreign", "El motor de otro proyecto usa PostgreSQL.", folderTwo)
	if own.ProjectID == foreign.ProjectID {
		t.Fatal("the two folders must resolve to two projects")
	}
	if _, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "ttr4-own-middle", FromMemoryID: own.MemoryID, ToMemoryID: middle.MemoryID,
		RelationType: domain.RelationTypeRelatesTo,
	}); err != nil {
		t.Fatalf("Link own-middle = %v", err)
	}
	if _, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "ttr4-middle-local", FromMemoryID: middle.MemoryID, ToMemoryID: local.MemoryID,
		RelationType: domain.RelationTypeRelatesTo,
	}); err != nil {
		t.Fatalf("Link middle-local = %v", err)
	}
	// A relation primed directly in the store between the middle memory and
	// another project's memory stands in for historical data that crossed the
	// boundary; the traversal must still not follow it.
	now := h.deps.Clock.Now().UTC()
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertRelation(ctx, port.RelationRecord{
			ID: "ttr4-cross", Version: 1, Actor: agentActor(), CreatedAt: now,
			RelationType: domain.RelationTypeRelatesTo, FromMemoryID: middle.MemoryID, ToMemoryID: foreign.MemoryID,
		})
	}); err != nil {
		t.Fatalf("seed cross-project relation: %v", err)
	}

	res, err := h.agentTraverse(t, TraverseRequest{MemoryID: own.MemoryID, Depth: 3, Direction: "out"})
	if err != nil {
		t.Fatalf("Traverse = %v", err)
	}
	got := traverseIDs(res)
	if containsSearchID(got, foreign.MemoryID) {
		t.Fatalf("entries = %v, another project's memory was revealed", got)
	}
	if len(got) != 2 || got[0] != middle.MemoryID || got[1] != local.MemoryID {
		t.Errorf("entries = %v, want the local chain [%s %s]", got, middle.MemoryID, local.MemoryID)
	}
	for _, edge := range res.Edges {
		if edge.FromMemoryID == foreign.MemoryID || edge.ToMemoryID == foreign.MemoryID {
			t.Errorf("edges = %+v, carry another project's memory", res.Edges)
			break
		}
	}
	if res.Truncated {
		t.Error("Truncated = true, want false")
	}
	assertSecretAbsentFromValue(t, "traverse", res, "PostgreSQL")

	// A global memory never shows a relation with a project's memory outside
	// that project (§5): a walk rooted at the global memory sees global
	// memories only.
	global := seedSearchMemory(t, h, "", domain.ScopeGlobal, "La memoria global del motor.")
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertRelation(ctx, port.RelationRecord{
			ID: "ttr4-global-to-project", Version: 1, Actor: agentActor(), CreatedAt: now,
			RelationType: domain.RelationTypeRelatesTo, FromMemoryID: global, ToMemoryID: own.MemoryID,
		})
	}); err != nil {
		t.Fatalf("seed global-project relation: %v", err)
	}
	fromGlobal, err := h.agentTraverse(t, TraverseRequest{MemoryID: global, Depth: 2})
	if err != nil {
		t.Fatalf("Traverse from global = %v", err)
	}
	if got := traverseIDs(fromGlobal); len(got) != 0 {
		t.Errorf("walk from a global memory entries = %v, want none: project memories are not visible", got)
	}
	if len(fromGlobal.Edges) != 0 {
		t.Errorf("walk from a global memory edges = %+v, want none", fromGlobal.Edges)
	}
}

// T-TR-5: the content a traversal returns passes the secret filter, so a
// secret stored in a memory never reaches the answer.
func TestTTR5TraverseContentPassesSecretFilter(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	start := h.saveSearch(t, "ttr5-start", "El motor de base de datos es SQLite.", folder)
	secret := fakeSecrets()[port.SecretToken]
	leaky := h.saveSearch(t, "ttr5-leaky", "El motor usa WAL.", folder)
	if _, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "ttr5-link", FromMemoryID: start.MemoryID, ToMemoryID: leaky.MemoryID,
		RelationType: domain.RelationTypeRelatesTo,
	}); err != nil {
		t.Fatalf("Link = %v", err)
	}
	// The memory was stored clean; an older row predating the filter is
	// simulated by writing a version whose content carries the secret.
	seedVersionWithContent(t, h, leaky.MemoryID, "El token del motor es "+secret+" y no debe salir.")

	res, err := h.agentTraverse(t, TraverseRequest{MemoryID: start.MemoryID, Depth: 1})
	if err != nil {
		t.Fatalf("Traverse = %v", err)
	}
	entry := traverseEntry(t, res, leaky.MemoryID)
	if entry.Content != "El token del motor es [secret:token] y no debe salir." {
		t.Errorf("entry Content = %q, want the filtered content with the typed marker", entry.Content)
	}
	assertSecretAbsentFromValue(t, "traverse", res, secret)
}

// T-TR-6: a superseded, expired or preliminary memory in the chain is excluded
// from the entries and its edge is marked, so the caller knows why it stopped.
func TestTTR6TraverseExcludesNonActiveMemoriesAndMarksTheEdge(t *testing.T) {
	for _, status := range []domain.Status{domain.StatusSuperseded, domain.StatusExpired, domain.StatusPreliminary} {
		t.Run(string(status), func(t *testing.T) {
			h := newT5(t)
			folder := h.folder(t, "notes")
			start := h.saveSearch(t, "ttr6-start", "El motor de base de datos es SQLite.", folder)
			excluded := h.saveSearch(t, "ttr6-excluded", "El motor usa WAL en disco.", folder)
			after := h.saveSearch(t, "ttr6-after", "El motor admite transacciones ACID.", folder)
			if _, err := h.agentLink(t, LinkRequest{
				IdempotencyKey: "ttr6-start-excluded", FromMemoryID: start.MemoryID, ToMemoryID: excluded.MemoryID,
				RelationType: domain.RelationTypeRelatesTo,
			}); err != nil {
				t.Fatalf("Link start-excluded = %v", err)
			}
			if _, err := h.agentLink(t, LinkRequest{
				IdempotencyKey: "ttr6-excluded-after", FromMemoryID: excluded.MemoryID, ToMemoryID: after.MemoryID,
				RelationType: domain.RelationTypeRelatesTo,
			}); err != nil {
				t.Fatalf("Link excluded-after = %v", err)
			}
			if err := setSearchStatus(t, h, excluded.MemoryID, status); err != nil {
				t.Fatalf("set status %q: %v", status, err)
			}

			res, err := h.agentTraverse(t, TraverseRequest{MemoryID: start.MemoryID, Depth: 2})
			if err != nil {
				t.Fatalf("Traverse = %v", err)
			}
			got := traverseIDs(res)
			if containsSearchID(got, excluded.MemoryID) {
				t.Fatalf("entries = %v, the %q memory must be excluded", got, status)
			}
			if containsSearchID(got, after.MemoryID) {
				t.Errorf("entries = %v, the chain must stop at the excluded memory", got)
			}
			edge := traverseEdge(t, res, domain.RelationTypeRelatesTo, start.MemoryID, excluded.MemoryID)
			if edge.Excluded != status {
				t.Errorf("edge Excluded = %q, want %q", edge.Excluded, status)
			}
			if len(res.Edges) != 1 {
				t.Errorf("edges = %+v, want only the edge to the excluded memory", res.Edges)
			}
		})
	}
}

// T-TR-7: the depth cap of the operation is three hops; a request above it is
// invalid_input and a traversal never walks further than allowed.
func TestTTR7TraverseRespectsTheDepthCap(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	ids := make([]domain.ID, 0, 5)
	for i := 0; i < 5; i++ {
		saved := h.saveSearch(t, "ttr7-"+string(rune('a'+i)),
			"Nodo numero "+string(rune('a'+i))+" del grafo de conocimiento.", folder)
		ids = append(ids, saved.MemoryID)
	}
	for i := 0; i < 4; i++ {
		if _, err := h.agentLink(t, LinkRequest{
			IdempotencyKey: "ttr7-link-" + string(rune('a'+i)),
			FromMemoryID:   ids[i], ToMemoryID: ids[i+1],
			RelationType: domain.RelationTypeRelatesTo,
		}); err != nil {
			t.Fatalf("Link %d = %v", i, err)
		}
	}

	three, err := h.agentTraverse(t, TraverseRequest{MemoryID: ids[0], Depth: 3, Direction: "out"})
	if err != nil {
		t.Fatalf("Traverse depth 3 = %v", err)
	}
	if got := traverseIDs(three); len(got) != 3 || got[0] != ids[1] || got[1] != ids[2] || got[2] != ids[3] {
		t.Errorf("depth-3 entries = %v, want the three reachable memories", got)
	}
	if traverseEntry(t, three, ids[3]).Depth != 3 {
		t.Errorf("far entry depth = %d, want 3", traverseEntry(t, three, ids[3]).Depth)
	}

	before := fullStoreCounts(t, h.dbPath)
	_, err = h.agentTraverse(t, TraverseRequest{MemoryID: ids[0], Depth: 4})
	requireCode(t, err, domain.CodeInvalidInput, "depth")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("a refused traversal changed the store: %v -> %v", before, after)
	}
}

// T-TR-8: the row limit caps the answer and the answer says it was truncated;
// more rows than the limit never leak into the result.
func TestTTR8TraverseAppliesRowLimitAndReportsTruncation(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	center := h.saveSearch(t, "ttr8-center", "El motor de base de datos es SQLite.", folder)
	leaves := make([]domain.ID, 0, 4)
	for i := 0; i < 4; i++ {
		leaf := h.saveSearch(t, "ttr8-leaf-"+string(rune('a'+i)),
			"Hoja numero "+string(rune('a'+i))+" del grafo de conocimiento.", folder)
		leaves = append(leaves, leaf.MemoryID)
		if _, err := h.agentLink(t, LinkRequest{
			IdempotencyKey: "ttr8-link-" + string(rune('a'+i)),
			FromMemoryID:   center.MemoryID, ToMemoryID: leaf.MemoryID,
			RelationType: domain.RelationTypeRelatesTo,
		}); err != nil {
			t.Fatalf("Link %d = %v", i, err)
		}
	}

	limited, err := h.agentTraverse(t, TraverseRequest{MemoryID: center.MemoryID, Depth: 1, Limit: 2})
	if err != nil {
		t.Fatalf("Traverse limit 2 = %v", err)
	}
	if len(limited.Entries) != 2 {
		t.Errorf("limited entries = %d, want 2", len(limited.Entries))
	}
	if !limited.Truncated {
		t.Error("Truncated = false, want true when more rows exist than the limit")
	}

	full, err := h.agentTraverse(t, TraverseRequest{MemoryID: center.MemoryID, Depth: 1})
	if err != nil {
		t.Fatalf("Traverse default limit = %v", err)
	}
	if len(full.Entries) != 4 || full.Truncated {
		t.Errorf("full entries = %d truncated = %v, want 4 and false", len(full.Entries), full.Truncated)
	}
	for _, id := range leaves {
		if !containsSearchID(traverseIDs(full), id) {
			t.Errorf("full entries = %v, lack leaf %s", traverseIDs(full), id)
		}
	}
}

// T-TR-9: a cycle A <-> B terminates, visits each memory once, and reports the
// closing edge without duplicating the memory.
func TestTTR9TraverseCycleTerminatesAndDoesNotDuplicate(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	a := h.saveSearch(t, "ttr9-a", "El motor de base de datos es SQLite.", folder)
	b := h.saveSearch(t, "ttr9-b", "El motor admite transacciones ACID.", folder)
	for _, pair := range []struct {
		key      string
		from, to domain.ID
	}{
		{"ttr9-ab", a.MemoryID, b.MemoryID},
		{"ttr9-ba", b.MemoryID, a.MemoryID},
	} {
		if _, err := h.agentLink(t, LinkRequest{
			IdempotencyKey: pair.key, FromMemoryID: pair.from, ToMemoryID: pair.to,
			RelationType: domain.RelationTypeRelatesTo,
		}); err != nil {
			t.Fatalf("Link(%s) = %v", pair.key, err)
		}
	}

	res, err := h.agentTraverse(t, TraverseRequest{MemoryID: a.MemoryID, Depth: 3, Direction: "both"})
	if err != nil {
		t.Fatalf("Traverse cycle = %v", err)
	}
	if got := traverseIDs(res); len(got) != 1 || got[0] != b.MemoryID {
		t.Errorf("cycle entries = %v, want only B once", got)
	}
	if !hasTraverseEdge(res.Edges, domain.RelationTypeRelatesTo, a.MemoryID, b.MemoryID) ||
		!hasTraverseEdge(res.Edges, domain.RelationTypeRelatesTo, b.MemoryID, a.MemoryID) {
		t.Errorf("cycle edges = %+v, want both directions once", res.Edges)
	}
	if len(res.Edges) != 2 {
		t.Errorf("cycle edges = %d, want exactly 2", len(res.Edges))
	}
}

// T-TR-10: parameters outside their domain are rejected with invalid_input
// naming the field, and nothing is written.
func TestTTR10TraverseRejectsOutOfDomainParameters(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	saved := h.saveSearch(t, "ttr10", "El motor de base de datos es SQLite.", folder)
	before := fullStoreCounts(t, h.dbPath)

	cases := []struct {
		name  string
		req   TraverseRequest
		field string
	}{
		{name: "missing memory id", req: TraverseRequest{}, field: "memory_id"},
		{name: "negative depth", req: TraverseRequest{MemoryID: saved.MemoryID, Depth: -1}, field: "depth"},
		{name: "depth above cap", req: TraverseRequest{MemoryID: saved.MemoryID, Depth: 4}, field: "depth"},
		{name: "negative limit", req: TraverseRequest{MemoryID: saved.MemoryID, Limit: -1}, field: "limit"},
		{name: "limit above cap", req: TraverseRequest{MemoryID: saved.MemoryID, Limit: 101}, field: "limit"},
		{name: "unknown direction", req: TraverseRequest{MemoryID: saved.MemoryID, Direction: "sideways"}, field: "direction"},
		{name: "unknown memory", req: TraverseRequest{MemoryID: "no-such-memory"}, field: "memory_id"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			_, err := h.agentTraverse(t, tc.req)
			if tc.field == "memory_id" && tc.name == "unknown memory" {
				requireCode(t, err, domain.CodeNotFound, "memory_id")
				return
			}
			requireCode(t, err, domain.CodeInvalidInput, tc.field)
		})
	}
	_, err := h.trustedTraverse(t, TraverseRequest{MemoryID: saved.MemoryID, Depth: 4})
	requireCode(t, err, domain.CodeInvalidInput, "depth")
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("a refused traversal changed the store: %v -> %v", before, after)
	}
}

// The traversal is a pure read: it writes no rows, opens no case and stores no
// idempotency key, even when it runs many times.
func TestTTRTraverseWritesNothing(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	start := h.saveSearch(t, "ttrp-start", "El motor de base de datos es SQLite.", folder)
	other := h.saveSearch(t, "ttrp-other", "El motor admite transacciones ACID.", folder)
	if _, err := h.agentLink(t, LinkRequest{
		IdempotencyKey: "ttrp-link", FromMemoryID: start.MemoryID, ToMemoryID: other.MemoryID,
		RelationType: domain.RelationTypeRelatesTo,
	}); err != nil {
		t.Fatalf("Link = %v", err)
	}
	before := fullStoreCounts(t, h.dbPath)
	beforeStart := h.get(t, start.MemoryID)
	for i := 0; i < 3; i++ {
		if _, err := h.agentTraverse(t, TraverseRequest{MemoryID: start.MemoryID, Depth: 2}); err != nil {
			t.Fatalf("Traverse %d = %v", i, err)
		}
		if _, err := h.trustedTraverse(t, TraverseRequest{MemoryID: start.MemoryID, Depth: 2}); err != nil {
			t.Fatalf("trusted Traverse %d = %v", i, err)
		}
	}
	if after := fullStoreCounts(t, h.dbPath); !equalCounts(after, before) {
		t.Errorf("traverse changed the store: %v -> %v", before, after)
	}
	if got := h.get(t, start.MemoryID); !reflect.DeepEqual(got, beforeStart) {
		t.Errorf("start memory changed by traverse: %+v -> %+v", beforeStart, got)
	}
}

// seedVersionWithContent writes a second version of the memory carrying raw
// content, standing in for a row stored before the secret filter existed.
func seedVersionWithContent(t *testing.T, h *t5, memoryID domain.ID, content string) {
	t.Helper()
	now := h.deps.Clock.Now().UTC()
	version, err := domain.NewVersion(domain.VersionInput{
		ID:              h.deps.IDs.NewID(),
		Version:         1,
		Actor:           agentActor(),
		CreatedAt:       now,
		MemoryID:        memoryID,
		VersionNumber:   2,
		Content:         content,
		Source:          "agent",
		MemoryType:      domain.MemoryTypeSemantic,
		ProvenanceLevel: domain.ProvenanceDeclared,
		EpistemicStatus: domain.EpistemicObservation,
		RetrievalCue:    "cuando se pregunte por el tema",
		Relevance:       "evita repetir la investigacion",
		ValidFrom:       now,
	})
	if err != nil {
		t.Fatalf("NewVersion(leaky): %v", err)
	}
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		if err := tx.InsertVersion(ctx, version); err != nil {
			return err
		}
		record, err := tx.CurrentMemory(ctx, memoryID)
		if err != nil {
			return err
		}
		record.CurrentVersion = 2
		record.Version++
		record.UpdatedAt = now
		return tx.UpdateMemory(ctx, record)
	}); err != nil {
		t.Fatalf("seed leaky version: %v", err)
	}
}
