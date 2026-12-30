// Package system provides the stage-1 real Clock and UUIDv7 IDGenerator using
// only the standard library.
package system

import (
	"crypto/rand"
	"encoding/binary"
	"sync"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// Clock is the real UTC clock of the system.
type Clock struct{}

func NewClock() *Clock { return &Clock{} }

// Now returns the current instant in UTC (§2: every stored date is UTC).
func (Clock) Now() time.Time { return time.Now().UTC() }

// IDGenerator produces RFC 9562 UUIDv7 identifiers with crypto/rand and a
// process-wide monotonic sequence, so identifiers generated in the same
// millisecond, or after the wall clock goes back, still increase.
type IDGenerator struct {
	// now is the clock used for the 48-bit timestamp; nil means the system
	// clock. It is a field so a test can pin it, never a public option.
	now func() time.Time

	mu     sync.Mutex
	lastMs int64
	// hi and lo carry the 74 random bits of UUIDv7: hi is the 12-bit rand_a
	// and lo the 62-bit rand_b. They are incremented as one number so a
	// repeated or earlier millisecond stays ordered and never repeats.
	hi uint16
	lo uint64
}

func NewIDGenerator() *IDGenerator { return &IDGenerator{} }

// NewID returns a fresh UUIDv7 as canonical text.
func (g *IDGenerator) NewID() domain.ID {
	g.mu.Lock()
	defer g.mu.Unlock()

	ms := g.wallMs()
	if ms > g.lastMs {
		g.lastMs = ms
		g.randomise()
	} else {
		// Same millisecond or the clock went back: keep the last timestamp
		// and advance the 74-bit counter, carrying into the timestamp on
		// overflow so the value is still strictly greater.
		g.lo++
		if g.lo == 0 || g.lo >= 1<<62 {
			g.lo = 0
			g.hi++
			if g.hi >= 1<<12 {
				g.hi = 0
				g.lastMs++
			}
		}
	}
	if g.lastMs < 0 {
		g.lastMs = 0
	}
	return domain.ID(formatUUIDv7(g.lastMs, g.hi, g.lo))
}

func (g *IDGenerator) wallMs() int64 {
	now := time.Now
	if g.now != nil {
		now = g.now
	}
	return now().UnixMilli()
}

// randomise fills the 74 random bits from crypto/rand. If the system entropy
// source fails, it falls back to the counter alone: uniqueness within the
// process is kept, which is what an identifier can still promise.
func (g *IDGenerator) randomise() {
	var buf [10]byte
	if _, err := rand.Read(buf[:]); err != nil {
		g.hi = 0
		g.lo = 1
		return
	}
	// 12 bits for rand_a and 62 bits for rand_b, taken from 74 raw bits.
	raw := binary.BigEndian.Uint16(buf[0:2]) & 0x0FFF
	g.hi = raw
	lo := binary.BigEndian.Uint64(buf[2:10])
	g.lo = lo & ((1 << 62) - 1)
}

// formatUUIDv7 lays out a 48-bit timestamp, 12-bit rand_a, the version and
// variant bits and the 62-bit rand_b as the canonical 8-4-4-4-12 text.
func formatUUIDv7(ms int64, hi uint16, lo uint64) string {
	var b [16]byte
	b[0] = byte(ms >> 40)
	b[1] = byte(ms >> 32)
	b[2] = byte(ms >> 24)
	b[3] = byte(ms >> 16)
	b[4] = byte(ms >> 8)
	b[5] = byte(ms)
	b[6] = 0x70 | byte((hi>>8)&0x0F)
	b[7] = byte(hi)
	b[8] = 0x80 | byte((lo>>56)&0x3F)
	b[9] = byte(lo >> 48)
	b[10] = byte(lo >> 40)
	b[11] = byte(lo >> 32)
	b[12] = byte(lo >> 24)
	b[13] = byte(lo >> 16)
	b[14] = byte(lo >> 8)
	b[15] = byte(lo)

	const hexDigits = "0123456789abcdef"
	out := make([]byte, 0, 36)
	for i, v := range b {
		if i == 4 || i == 6 || i == 8 || i == 10 {
			out = append(out, '-')
		}
		out = append(out, hexDigits[v>>4], hexDigits[v&0x0F])
	}
	return string(out)
}
