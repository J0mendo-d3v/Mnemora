package domain

import "strings"

// TraverseDirection chooses which stored relations a traversal follows (§15
// traverse). `out` follows relations from the current memory to the next one,
// `in` follows them from the next memory back to the current one, and `both`
// follows either side. A missing value is `both`.
type TraverseDirection string

const (
	TraverseDirectionOut  TraverseDirection = "out"
	TraverseDirectionIn   TraverseDirection = "in"
	TraverseDirectionBoth TraverseDirection = "both"
)

// TraverseMaxDepth is the deepest hop count a traversal accepts, and
// TraverseDefaultDepth the hop count a request without one asks for: the
// operation always returns at least the direct neighbours of the starting
// memory.
const (
	TraverseDefaultDepth = 1
	TraverseMaxDepth     = 3
)

// TraverseMaxLimit is the largest row count a traversal answers, and
// TraverseDefaultLimit the row count a request without a limit asks for. An
// answer never exceeds its limit; when more rows exist, the answer reports
// it.
const (
	TraverseDefaultLimit = 100
	TraverseMaxLimit     = 100
)

// ParseTraverseDirection reads the direction of a traversal. An empty value
// is `both`; anything outside the three known values is invalid_input on
// direction.
func ParseTraverseDirection(raw string) (TraverseDirection, error) {
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" {
		return TraverseDirectionBoth, nil
	}
	direction := TraverseDirection(trimmed)
	switch direction {
	case TraverseDirectionOut, TraverseDirectionIn, TraverseDirectionBoth:
		return direction, nil
	}
	return "", NewError(CodeInvalidInput, "direction", nil)
}

// FollowsOut reports whether a traversal in this direction follows relations
// from the current memory to the next one.
func (d TraverseDirection) FollowsOut() bool {
	return d == TraverseDirectionOut || d == TraverseDirectionBoth
}

// FollowsIn reports whether a traversal in this direction follows relations
// from the next memory back to the current one.
func (d TraverseDirection) FollowsIn() bool {
	return d == TraverseDirectionIn || d == TraverseDirectionBoth
}

// TraverseDepth validates the requested depth of a traversal: zero asks for
// the default of one hop, a negative value or one above TraverseMaxDepth is
// invalid_input on depth.
func TraverseDepth(requested int) (int, error) {
	if requested == 0 {
		return TraverseDefaultDepth, nil
	}
	if requested < 0 || requested > TraverseMaxDepth {
		return 0, NewError(CodeInvalidInput, "depth", nil)
	}
	return requested, nil
}

// TraverseLimit validates the requested row limit of a traversal: zero asks
// for the default of TraverseDefaultLimit, a negative value or one above
// TraverseMaxLimit is invalid_input on limit.
func TraverseLimit(requested int) (int, error) {
	if requested == 0 {
		return TraverseDefaultLimit, nil
	}
	if requested < 0 || requested > TraverseMaxLimit {
		return 0, NewError(CodeInvalidInput, "limit", nil)
	}
	return requested, nil
}

// TraversableStatus reports whether a memory in this lifecycle status takes
// part in a traversal. Only an active memory is a node of the knowledge graph;
// a preliminary memory is not complete yet, and a superseded or expired one is
// no longer in force (§10, §5). The relation that reaches an excluded memory is
// still reported with its edge marked, so the caller knows it exists without
// reading its content.
func TraversableStatus(status Status) bool {
	return status == StatusActive
}
