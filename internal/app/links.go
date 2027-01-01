package app

import (
	"context"
	"strings"

	"github.com/J0mendo-d3v/Mnemora/internal/app/secretfilter"
	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// LinkRequest is the input of link (§15). FromMemoryID, ToMemoryID,
// RelationType and IdempotencyKey are mandatory; Reason is mandatory for
// contradicts and optional for relates_to. Relations may be relates_to or
// contradicts: supersedes belongs to supersede and is refused here. Actor kind
// is fixed by the entry point (D8) and never read from here.
type LinkRequest struct {
	Actor          domain.Actor
	IdempotencyKey string
	FromMemoryID   domain.ID
	ToMemoryID     domain.ID
	RelationType   domain.RelationType
	Reason         string
}

// LinkResult is the answer of link: the relation id and, for contradicts, the
// id of the open contradiction case of the pair (§15).
type LinkResult struct {
	RelationID    domain.ID
	CaseID        domain.ID
	SecretMarkers []secretfilter.Marker
}

// link is the use case behind both entry points. It validates the input,
// filters the reason, fingerprints the filtered request and creates the
// relation and, for contradicts, its contradiction case in one write
// transaction keyed by the idempotency key, so a rejected link stores no key
// and every effect commits together (§15).
func (d Dependencies) link(ctx context.Context, req LinkRequest) (LinkResult, error) {
	if err := req.Actor.Validate(); err != nil {
		return LinkResult{}, err
	}
	if req.FromMemoryID.IsEmpty() {
		return LinkResult{}, domain.NewError(domain.CodeInvalidInput, "from_memory_id", nil)
	}
	if req.ToMemoryID.IsEmpty() {
		return LinkResult{}, domain.NewError(domain.CodeInvalidInput, "to_memory_id", nil)
	}
	if req.ToMemoryID == req.FromMemoryID {
		return LinkResult{}, domain.NewError(domain.CodeInvalidInput, "to_memory_id", nil)
	}
	relationType := domain.RelationType(strings.TrimSpace(string(req.RelationType)))
	switch relationType {
	case domain.RelationTypeRelatesTo, domain.RelationTypeContradicts:
	case domain.RelationTypeSupersedes:
		// §15: link only accepts relates_to and contradicts; supersedes is
		// created by supersede, which belongs to a later slice (D-E3-7).
		return LinkResult{}, domain.NewError(domain.CodeInvalidInput, "relation_type", map[string]any{"available": false})
	default:
		return LinkResult{}, domain.NewError(domain.CodeInvalidInput, "relation_type", nil)
	}
	if strings.TrimSpace(req.IdempotencyKey) == "" {
		return LinkResult{}, domain.NewError(domain.CodeInvalidInput, "idempotency_key", nil)
	}
	if len(d.Detector.Find(req.IdempotencyKey)) > 0 {
		return LinkResult{}, domain.NewError(domain.CodeInvalidInput, "idempotency_key", nil)
	}

	reason, markers, err := d.filterContradictionReason(req.Reason, relationType == domain.RelationTypeContradicts)
	if err != nil {
		return LinkResult{}, err
	}

	filtered := req
	filtered.RelationType = relationType
	filtered.Reason = reason
	fingerprintRequest := filtered
	fingerprintRequest.Actor = req.Actor

	result, err := withIdempotency(ctx, d, "link", req.IdempotencyKey, fingerprintRequest,
		func(ctx context.Context, tx port.MemoryTx) (LinkResult, error) {
			return d.applyLink(ctx, tx, fingerprintRequest, markers)
		})
	if err != nil {
		return LinkResult{}, err
	}
	return result, nil
}

// applyLink creates the relation and, for contradicts, the contradiction case
// of the unordered pair. A relation touching another project's memory, or a
// missing memory, is not_found naming the field the caller sent, never
// revealing that the memory exists (T148).
func (d Dependencies) applyLink(ctx context.Context, tx port.MemoryTx, req LinkRequest, markers []secretfilter.Marker) (LinkResult, error) {
	from, to, err := memoryPair(ctx, tx, req.FromMemoryID, req.ToMemoryID)
	if err != nil {
		return LinkResult{}, err
	}
	relationID, caseID, err := d.createContradiction(ctx, tx, from, to, req.RelationType, req.Reason, req.Actor, d.now(), "to_memory_id")
	if err != nil {
		return LinkResult{}, err
	}
	return LinkResult{
		RelationID:    relationID,
		CaseID:        caseID,
		SecretMarkers: markers,
	}, nil
}
