package domain

import (
	"testing"
	"time"
)

func TestValidityAtTheBoundaryInstant(t *testing.T) {
	from := time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)
	until := time.Date(2026, 12, 31, 0, 0, 0, 0, time.UTC)

	v := validVersion(func(in *VersionInput) {
		in.ValidFrom = from
		in.ValidUntil = &until
	})

	cases := []struct {
		name string
		at   time.Time
		want bool
	}{
		{"one nanosecond before valid_from", from.Add(-time.Nanosecond), false},
		{"exactly at valid_from", from, true},
		{"one nanosecond after valid_from", from.Add(time.Nanosecond), true},
		{"one nanosecond before valid_until", until.Add(-time.Nanosecond), true},
		{"exactly at valid_until", until, false},
		{"one nanosecond after valid_until", until.Add(time.Nanosecond), false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := v.IsCurrentAt(tc.at); got != tc.want {
				t.Errorf("IsCurrentAt(%v) = %v, want %v", tc.at, got, tc.want)
			}
		})
	}
}

func TestValidityWithoutValidUntilIsOpenEnded(t *testing.T) {
	from := time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)
	v := validVersion(func(in *VersionInput) {
		in.ValidFrom = from
		in.ValidUntil = nil
	})

	if v.IsCurrentAt(from.Add(-time.Nanosecond)) {
		t.Error("current before valid_from")
	}
	if !v.IsCurrentAt(from) {
		t.Error("not current exactly at valid_from")
	}
	if !v.IsCurrentAt(from.Add(10 * 365 * 24 * time.Hour)) {
		t.Error("not current long after valid_from; no valid_until means no expiry")
	}
}
