package system

import (
	"regexp"
	"strconv"
	"sync"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

func TestClockReturnsUTCNow(t *testing.T) {
	before := time.Now().UTC()
	got := NewClock().Now()
	after := time.Now().UTC()
	if got.Location() != time.UTC {
		t.Errorf("location = %v, want UTC", got.Location())
	}
	if got.Before(before.Add(-time.Second)) || got.After(after.Add(time.Second)) {
		t.Errorf("Now() = %v, want an instant near now", got)
	}
}

func TestClockZeroValueIsUsable(t *testing.T) {
	var c Clock
	if c.Now().Location() != time.UTC {
		t.Error("zero Clock does not return UTC")
	}
}

var uuidV7Pattern = regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$`)

func TestIDGeneratorProducesUUIDv7Text(t *testing.T) {
	gen := NewIDGenerator()
	fixed := time.Date(2026, 12, 29, 10, 11, 12, 345678000, time.UTC)
	gen.now = func() time.Time { return fixed }

	id := gen.NewID()
	s := string(id)
	if !uuidV7Pattern.MatchString(s) {
		t.Fatalf("id = %q, want RFC 9562 UUIDv7 canonical text", s)
	}
	// The 48-bit timestamp is the millisecond of the clock: 2026-12-29T10:11:12.345Z.
	wantMs := fixed.UnixMilli()
	gotMs, err := strconv.ParseInt(s[0:8]+s[9:13], 16, 64)
	if err != nil {
		t.Fatalf("parse timestamp from %q: %v", s, err)
	}
	if gotMs != wantMs {
		t.Errorf("embedded timestamp = %d ms, want %d ms", gotMs, wantMs)
	}
}

// Identifiers generated in the same millisecond stay strictly increasing: the
// generator advances its counter instead of reusing the time.
func TestIDGeneratorIsMonotonicInTheSameMillisecond(t *testing.T) {
	gen := NewIDGenerator()
	fixed := time.Date(2026, 12, 29, 10, 11, 12, 0, time.UTC)
	gen.now = func() time.Time { return fixed }

	seen := map[string]bool{}
	prev := ""
	for i := 0; i < 5000; i++ {
		id := string(gen.NewID())
		if seen[id] {
			t.Fatalf("duplicate id %q at iteration %d", id, i)
		}
		seen[id] = true
		if prev != "" && !(id > prev) {
			t.Fatalf("id %q is not greater than %q", id, prev)
		}
		prev = id
	}
}

// When the wall clock goes backwards the generator must not go backwards: it
// keeps the last timestamp and advances the counter.
func TestIDGeneratorStaysMonotonicWhenClockGoesBack(t *testing.T) {
	gen := NewIDGenerator()
	base := time.Date(2026, 12, 29, 10, 11, 12, 0, time.UTC)
	current := base
	gen.now = func() time.Time { return current }

	first := string(gen.NewID())
	current = base.Add(-time.Hour)
	second := string(gen.NewID())
	if !(second > first) {
		t.Fatalf("id after clock went back = %q, want greater than %q", second, first)
	}
	third := string(gen.NewID())
	if !(third > second) {
		t.Fatalf("id = %q, want greater than %q", third, second)
	}
	// Back in the future again, order still holds.
	current = base.Add(time.Minute)
	fourth := string(gen.NewID())
	if !(fourth > third) {
		t.Fatalf("id after clock advanced = %q, want greater than %q", fourth, third)
	}
}

// The generator is safe for concurrent use and never repeats an identifier.
func TestIDGeneratorConcurrentUseIsUniqueAndSafe(t *testing.T) {
	gen := NewIDGenerator()
	const workers = 16
	const perWorker = 400
	results := make([]map[string]bool, workers)
	var wg sync.WaitGroup
	for w := 0; w < workers; w++ {
		wg.Add(1)
		go func(worker int) {
			defer wg.Done()
			local := make(map[string]bool, perWorker)
			for i := 0; i < perWorker; i++ {
				id := gen.NewID()
				if !uuidV7Pattern.MatchString(string(id)) {
					t.Errorf("inner: id = %q is not UUIDv7", id)
					return
				}
				local[string(id)] = true
			}
			results[worker] = local
		}(w)
	}
	wg.Wait()
	all := map[string]bool{}
	for _, local := range results {
		for id := range local {
			if all[id] {
				t.Fatalf("duplicate id across goroutines: %q", id)
			}
			all[id] = true
		}
	}
	if len(all) != workers*perWorker {
		t.Fatalf("unique ids = %d, want %d", len(all), workers*perWorker)
	}
}

// The zero timestamp is the smallest value: a clock before the epoch clamps to
// it instead of producing a negative timestamp that wraps the 48-bit field.
func TestIDGeneratorClampsBeforeEpoch(t *testing.T) {
	gen := NewIDGenerator()
	gen.now = func() time.Time { return time.UnixMilli(-5).UTC() }
	id := string(gen.NewID())
	if !uuidV7Pattern.MatchString(id) {
		t.Fatalf("id = %q, want a valid UUIDv7", id)
	}
	if id[:13] != "00000000-0000" {
		t.Errorf("timestamp field = %q, want zero", id[:13])
	}
}

func TestIDGeneratorImplementsPort(t *testing.T) {
	var _ interface {
		NewID() domain.ID
	} = NewIDGenerator()
}
