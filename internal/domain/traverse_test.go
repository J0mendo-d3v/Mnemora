package domain

import (
	"testing"
)

func TestParseTraverseDirection(t *testing.T) {
	cases := []struct {
		raw  string
		want TraverseDirection
		bad  bool
	}{
		{raw: "", want: TraverseDirectionBoth},
		{raw: "  ", want: TraverseDirectionBoth},
		{raw: "out", want: TraverseDirectionOut},
		{raw: " in ", want: TraverseDirectionIn},
		{raw: "both", want: TraverseDirectionBoth},
		{raw: "sideways", bad: true},
		{raw: "OUT", bad: true},
	}
	for _, tc := range cases {
		got, err := ParseTraverseDirection(tc.raw)
		if tc.bad {
			if !IsCode(err, CodeInvalidInput) {
				t.Errorf("ParseTraverseDirection(%q) = %q, %v, want invalid_input", tc.raw, got, err)
				continue
			}
			var e *Error
			if !asError(err, &e) || e.Field != "direction" {
				t.Errorf("ParseTraverseDirection(%q) err = %v, want field direction", tc.raw, err)
			}
			continue
		}
		if err != nil {
			t.Errorf("ParseTraverseDirection(%q) = %v", tc.raw, err)
			continue
		}
		if got != tc.want {
			t.Errorf("ParseTraverseDirection(%q) = %q, want %q", tc.raw, got, tc.want)
		}
	}
}

func TestTraverseDirectionFollows(t *testing.T) {
	cases := []struct {
		direction TraverseDirection
		out, in   bool
	}{
		{TraverseDirectionOut, true, false},
		{TraverseDirectionIn, false, true},
		{TraverseDirectionBoth, true, true},
	}
	for _, tc := range cases {
		if got := tc.direction.FollowsOut(); got != tc.out {
			t.Errorf("%q FollowsOut = %v, want %v", tc.direction, got, tc.out)
		}
		if got := tc.direction.FollowsIn(); got != tc.in {
			t.Errorf("%q FollowsIn = %v, want %v", tc.direction, got, tc.in)
		}
	}
}

func TestTraverseDepthBounds(t *testing.T) {
	cases := []struct {
		requested int
		want      int
		bad       bool
	}{
		{requested: 0, want: 1},
		{requested: 1, want: 1},
		{requested: 3, want: 3},
		{requested: 4, bad: true},
		{requested: -1, bad: true},
	}
	for _, tc := range cases {
		got, err := TraverseDepth(tc.requested)
		if tc.bad {
			if !IsCode(err, CodeInvalidInput) {
				t.Errorf("TraverseDepth(%d) = %d, %v, want invalid_input", tc.requested, got, err)
				continue
			}
			var e *Error
			if !asError(err, &e) || e.Field != "depth" {
				t.Errorf("TraverseDepth(%d) err = %v, want field depth", tc.requested, err)
			}
			continue
		}
		if err != nil || got != tc.want {
			t.Errorf("TraverseDepth(%d) = %d, %v, want %d", tc.requested, got, err, tc.want)
		}
	}
}

func TestTraverseLimitBounds(t *testing.T) {
	cases := []struct {
		requested int
		want      int
		bad       bool
	}{
		{requested: 0, want: 100},
		{requested: 1, want: 1},
		{requested: 100, want: 100},
		{requested: 101, bad: true},
		{requested: -1, bad: true},
	}
	for _, tc := range cases {
		got, err := TraverseLimit(tc.requested)
		if tc.bad {
			if !IsCode(err, CodeInvalidInput) {
				t.Errorf("TraverseLimit(%d) = %d, %v, want invalid_input", tc.requested, got, err)
				continue
			}
			var e *Error
			if !asError(err, &e) || e.Field != "limit" {
				t.Errorf("TraverseLimit(%d) err = %v, want field limit", tc.requested, err)
			}
			continue
		}
		if err != nil || got != tc.want {
			t.Errorf("TraverseLimit(%d) = %d, %v, want %d", tc.requested, got, err, tc.want)
		}
	}
}

func TestTraversableStatusOnlyActive(t *testing.T) {
	if !TraversableStatus(StatusActive) {
		t.Error("StatusActive must be traversable")
	}
	for _, status := range []Status{StatusPreliminary, StatusSuperseded, StatusExpired} {
		if TraversableStatus(status) {
			t.Errorf("%q must be excluded from traversal", status)
		}
	}
}
