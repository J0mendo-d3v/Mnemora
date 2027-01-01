// Package app holds the use cases of the core. It depends on the domain and
// the ports, never on an adapter. The actor kind is never data from an agent:
// two entry points are offered over the same use cases (decision D8).
package app

import (
	"context"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// Dependencies is what every use case needs. The clock and the id generator
// are injected so tests can pin them; SchemaVersion is the version of the
// store that was opened, so status reports it without the caller telling it.
type Dependencies struct {
	Store         port.MemoryStore
	Inspector     port.RepositoryInspector
	Clock         port.Clock
	IDs           port.IDGenerator
	Detector      port.SecretDetector
	SchemaVersion int
}

// AgentEntry is the entry point an agent calls. Its actor kind is always
// agent, whatever the caller sends, and it never carries a person id, so an
// agent can never act as a person.
type AgentEntry struct {
	deps Dependencies
}

func NewAgentEntry(deps Dependencies) *AgentEntry {
	return &AgentEntry{deps: deps}
}

func (e *AgentEntry) actor(given domain.Actor) domain.Actor {
	given.Kind = domain.ActorAgent
	given.PersonID = ""
	return given
}

// Status runs the status use case for an agent.
func (e *AgentEntry) Status(ctx context.Context, req StatusRequest) (StatusResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.status(ctx, req, false)
}

// Save runs the save use case for an agent.
func (e *AgentEntry) Save(ctx context.Context, req SaveRequest) (SaveResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.save(ctx, req, false)
}

// Get runs the get use case for an agent.
func (e *AgentEntry) Get(ctx context.Context, req GetRequest) (GetResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.get(ctx, req)
}

// Search runs the search use case for an agent.
func (e *AgentEntry) Search(ctx context.Context, req SearchRequest) (SearchResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.search(ctx, req)
}

// History runs the history use case for an agent.
func (e *AgentEntry) History(ctx context.Context, req HistoryRequest) (HistoryResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.history(ctx, req)
}

// Update runs the update use case for an agent.
func (e *AgentEntry) Update(ctx context.Context, req UpdateRequest) (UpdateResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.update(ctx, req, false)
}

// Pending runs the pending use case for an agent: reading open cases is open
// to every actor (§15).
func (e *AgentEntry) Pending(ctx context.Context, req PendingRequest) (PendingResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.pending(ctx, req)
}

// Link runs the link use case for an agent.
func (e *AgentEntry) Link(ctx context.Context, req LinkRequest) (LinkResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.link(ctx, req)
}

// Supersede runs the supersede use case for an agent.
func (e *AgentEntry) Supersede(ctx context.Context, req SupersedeRequest) (SupersedeResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.supersede(ctx, req, false)
}

// Resolve runs the resolve use case for an agent. The actor kind is always
// agent, so the use case refuses closing an approval case with forbidden (T49).
func (e *AgentEntry) Resolve(ctx context.Context, req ResolveRequest) (ResolveResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.resolve(ctx, req)
}

// Traverse runs the read-only graph walk for an agent. Reading the graph is
// open to every actor (§15).
func (e *AgentEntry) Traverse(ctx context.Context, req TraverseRequest) (TraverseResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.traverse(ctx, req)
}

// DeletePreview runs the read-only deletion preview for an agent. An agent
// never gets it: forbidden on memory_id before any other validation (§14,
// D-E5-14).
func (e *AgentEntry) DeletePreview(ctx context.Context, req DeletePreviewRequest) (DeletePreviewResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.deletePreview(ctx, req, false)
}

// Delete runs the permanent deletion for an agent. An agent never gets it:
// forbidden on memory_id before any other validation (§14, D-E5-14).
func (e *AgentEntry) Delete(ctx context.Context, req DeleteRequest) (DeleteResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.delete(ctx, req, false)
}

// TrustedClientEntry is the entry point of the trusted local client (§16): the
// only one that can act as a person and confirm a project link.
type TrustedClientEntry struct {
	deps Dependencies
}

func NewTrustedClientEntry(deps Dependencies) *TrustedClientEntry {
	return &TrustedClientEntry{deps: deps}
}

func (e *TrustedClientEntry) actor(given domain.Actor) domain.Actor {
	given.Kind = domain.ActorPerson
	given.AgentID = ""
	return given
}

// Status runs the status use case for the trusted client.
func (e *TrustedClientEntry) Status(ctx context.Context, req StatusRequest) (StatusResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.status(ctx, req, true)
}

// Save runs the save use case for the trusted client.
func (e *TrustedClientEntry) Save(ctx context.Context, req SaveRequest) (SaveResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.save(ctx, req, true)
}

// Get runs the get use case for the trusted client.
func (e *TrustedClientEntry) Get(ctx context.Context, req GetRequest) (GetResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.get(ctx, req)
}

// Search runs the search use case for the trusted client.
func (e *TrustedClientEntry) Search(ctx context.Context, req SearchRequest) (SearchResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.search(ctx, req)
}

// History runs the history use case for the trusted client.
func (e *TrustedClientEntry) History(ctx context.Context, req HistoryRequest) (HistoryResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.history(ctx, req)
}

// Update runs the update use case for the trusted client.
func (e *TrustedClientEntry) Update(ctx context.Context, req UpdateRequest) (UpdateResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.update(ctx, req, true)
}

// Pending runs the pending use case for the trusted client.
func (e *TrustedClientEntry) Pending(ctx context.Context, req PendingRequest) (PendingResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.pending(ctx, req)
}

// Link runs the link use case for the trusted client.
func (e *TrustedClientEntry) Link(ctx context.Context, req LinkRequest) (LinkResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.link(ctx, req)
}

// Supersede runs the supersede use case for the trusted client.
func (e *TrustedClientEntry) Supersede(ctx context.Context, req SupersedeRequest) (SupersedeResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.supersede(ctx, req, true)
}

// Resolve runs the resolve use case for the trusted client: the only entry
// point whose actor can act as a person and close an approval case.
func (e *TrustedClientEntry) Resolve(ctx context.Context, req ResolveRequest) (ResolveResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.resolve(ctx, req)
}

// Traverse runs the read-only graph walk for the trusted client.
func (e *TrustedClientEntry) Traverse(ctx context.Context, req TraverseRequest) (TraverseResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.traverse(ctx, req)
}

// DeletePreview runs the read-only deletion preview for the trusted client: the
// only entry point whose actor can be a person (§14).
func (e *TrustedClientEntry) DeletePreview(ctx context.Context, req DeletePreviewRequest) (DeletePreviewResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.deletePreview(ctx, req, true)
}

// Delete runs the permanent deletion for the trusted client: the only entry
// point whose actor can be a person (§14).
func (e *TrustedClientEntry) Delete(ctx context.Context, req DeleteRequest) (DeleteResult, error) {
	req.Actor = e.actor(req.Actor)
	return e.deps.delete(ctx, req, true)
}

// now returns the clock instant in UTC; every stored date comes from here.
func (d Dependencies) now() time.Time {
	return d.Clock.Now().UTC()
}
