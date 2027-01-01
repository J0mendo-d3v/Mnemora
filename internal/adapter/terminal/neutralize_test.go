package terminal_test

import (
	"bytes"
	"strconv"
	"strings"
	"testing"
	"unicode"
	"unicode/utf8"

	"github.com/J0mendo-d3v/Mnemora/internal/adapter/terminal"
)

// unsafe reports whether r is a rune that must never reach the terminal raw:
// C0 and C1 controls, DEL, Unicode line separators and the bidirectional
// formatting controls (and every other format control except the two joiners
// that keep scripts and joined emoji readable). It mirrors the production
// rules in terminal.go (isUnsafeControl and isReordering) and exists as an
// independent check so tests do not just repeat the implementation; keep both
// in sync when the policy changes (review finding R2-005).
func unsafe(r rune) bool {
	if r < 0x20 || r == 0x7f || (r >= 0x80 && r <= 0x9f) {
		return true
	}
	if r == '\u2028' || r == '\u2029' {
		return true
	}
	if r == '\u200c' || r == '\u200d' {
		return false
	}
	if unicode.Is(unicode.Cf, r) {
		return true
	}
	return false
}

func assertSafe(t *testing.T, out string) {
	t.Helper()
	if !utf8.ValidString(out) {
		t.Fatalf("output is not valid UTF-8: %q", out)
	}
	for _, r := range out {
		if unsafe(r) {
			t.Fatalf("output contains unsafe rune %U in %q", r, out)
		}
	}
}

func TestNeutralizeEscapesCSIOSCAndEscape(t *testing.T) {
	cases := []struct {
		name string
		in   string
		want string
	}{
		{"csi color", "a\x1b[31mred\x1b[0m", `a\x1b[31mred\x1b[0m`},
		{"osc title", "x\x1b]0;title\x07y", `x\x1b]0;title\x07y`},
		{"lone escape", "\x1b", `\x1b`},
		{"c1 csi", "a\u009b2Jb", `a\u009b2Jb`},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			got := terminal.Neutralize(tc.in)
			assertSafe(t, got)
			if got != tc.want {
				t.Errorf("Neutralize(%q) = %q, want %q", tc.in, got, tc.want)
			}
		})
	}
}

func TestNeutralizeEscapesC0C1AndDEL(t *testing.T) {
	cases := []struct {
		in   string
		want string
	}{
		{"\x00", `\x00`},
		{"\x07", `\x07`},
		{"\x08", `\x08`},
		{"\x0b", `\x0b`},
		{"\x0c", `\x0c`},
		{"\x7f", `\x7f`},
		{"\u0080", `\u0080`},
		{"\u0085", `\u0085`},
		{"\u009f", `\u009f`},
	}
	for _, tc := range cases {
		got := terminal.Neutralize(tc.in)
		assertSafe(t, got)
		if got != tc.want {
			t.Errorf("Neutralize(%q) = %q, want %q", tc.in, got, tc.want)
		}
	}
}

func TestNeutralizeNewlineTabCarriageReturnAndLineSeparators(t *testing.T) {
	cases := []struct {
		in   string
		want string
	}{
		{"line1\nline2", `line1\nline2`},
		{"a\tb", `a\tb`},
		{"a\rb", `a\rb`},
		{"a\r\nb", `a\r\nb`},
		{"a\u2028b", `a\u2028b`},
		{"a\u2029b", `a\u2029b`},
	}
	for _, tc := range cases {
		got := terminal.Neutralize(tc.in)
		assertSafe(t, got)
		if got != tc.want {
			t.Errorf("Neutralize(%q) = %q, want %q", tc.in, got, tc.want)
		}
	}
}

func TestNeutralizeEscapesInvalidUTF8(t *testing.T) {
	got := terminal.Neutralize(string([]byte{'a', 0xff, 0xfe, 0x80, 0xc3, 'b'}))
	assertSafe(t, got)
	want := `a\xff\xfe\x80\xc3b`
	if got != want {
		t.Errorf("Neutralize(invalid) = %q, want %q", got, want)
	}
}

func TestNeutralizeEscapesBidiControls(t *testing.T) {
	controls := []rune{
		'\u061c', '\u200e', '\u200f',
		'\u202a', '\u202b', '\u202c', '\u202d', '\u202e',
		'\u2066', '\u2067', '\u2068', '\u2069',
		'\u200b', '\u00ad', '\ufeff',
	}
	for _, r := range controls {
		in := "a" + string(r) + "b"
		got := terminal.Neutralize(in)
		assertSafe(t, got)
		if got == in {
			t.Errorf("Neutralize(%q) left control raw", in)
		}
		if !strings.HasPrefix(got, "a\\u") || !strings.HasSuffix(got, "b") {
			t.Errorf("Neutralize(%q) = %q, want visible unicode escape", in, got)
		}
	}
	// U+202E RIGHT-TO-LEFT OVERRIDE must be visible.
	if got := terminal.Neutralize("\u202e"); got != `\u202e` {
		t.Errorf("Neutralize(RLO) = %q, want %q", got, `\u202e`)
	}
}

// Format controls above U+FFFF need the eight-digit form, or the escape reads
// as a different code point followed by literal digits (U+E0041 would render
// as \u e004 followed by "1").
func TestNeutralizeEscapesSupplementaryFormatControls(t *testing.T) {
	cases := []struct {
		in   string
		want string
	}{
		{"\U000e0041", `\U000e0041`},
		{"\U0001d173", `\U0001d173`},
		{"a\U000e0041b", `a\U000e0041b`},
	}
	for _, tc := range cases {
		got := terminal.Neutralize(tc.in)
		assertSafe(t, got)
		if got != tc.want {
			t.Errorf("Neutralize(%q) = %q, want %q", tc.in, got, tc.want)
		}
	}
}

// decodeNeutralized reverses Neutralize: the escaped output must reproduce the
// input bytes exactly, including invalid UTF-8 and literal backslashes.
func decodeNeutralized(t *testing.T, out string) string {
	t.Helper()
	var b strings.Builder
	for i := 0; i < len(out); {
		if out[i] != '\\' {
			b.WriteByte(out[i])
			i++
			continue
		}
		if i+1 >= len(out) {
			t.Fatalf("dangling backslash in %q", out)
		}
		switch out[i+1] {
		case '\\':
			b.WriteByte('\\')
			i += 2
		case 'n':
			b.WriteByte('\n')
			i += 2
		case 'r':
			b.WriteByte('\r')
			i += 2
		case 't':
			b.WriteByte('\t')
			i += 2
		case 'x':
			v, err := strconv.ParseUint(out[i+2:i+4], 16, 8)
			if err != nil {
				t.Fatalf("bad \\x escape in %q: %v", out, err)
			}
			b.WriteByte(byte(v))
			i += 4
		case 'u':
			v, err := strconv.ParseUint(out[i+2:i+6], 16, 32)
			if err != nil {
				t.Fatalf("bad \\u escape in %q: %v", out, err)
			}
			b.WriteRune(rune(v))
			i += 6
		case 'U':
			v, err := strconv.ParseUint(out[i+2:i+10], 16, 32)
			if err != nil {
				t.Fatalf("bad \\U escape in %q: %v", out, err)
			}
			if v > utf8.MaxRune {
				t.Fatalf("\\U escape out of range in %q", out)
			}
			b.WriteRune(rune(v))
			i += 10
		default:
			t.Fatalf("unknown escape %q in %q", out[i:i+2], out)
		}
	}
	return b.String()
}

func TestNeutralizeRoundTripsToOriginalBytes(t *testing.T) {
	inputs := []string{
		"",
		"plain text",
		"\x1b[31mred\x1b[0m",
		`\x1b[31m`,
		`\\`,
		"a\nb\tc\rd",
		"\U000e0041",
		"\U0001d173",
		"\u202eabc",
		string([]byte{0xff, 0xfe, 0x80, 0xc3}),
		string([]byte{'a', '\x00', 'b', 0x7f, 0x85}),
		"Configuración ✅ 👩‍👩‍👧‍👦",
	}
	for _, in := range inputs {
		out := terminal.Neutralize(in)
		assertSafe(t, out)
		if got := decodeNeutralized(t, out); got != in {
			t.Errorf("round trip of %q gave %q (output %q)", in, got, out)
		}
	}
}

func TestNeutralizeKeepsReadableText(t *testing.T) {
	readable := []string{
		"Configuración de la base de datos: ñandú, ¿qué tal?",
		"Plain English text with punctuation, digits 123 and symbols !@#$%^&*()",
		"Emoji: 🔐 ✅ 👩‍👩‍👧‍👦 👨‍💻",
		"Otros alfabetos: Ελληνικά, Кириллица, 日本語, العربية",
	}
	for _, in := range readable {
		got := terminal.Neutralize(in)
		assertSafe(t, got)
		if got != in {
			t.Errorf("Neutralize(%q) = %q, want input unchanged", in, got)
		}
	}
}

func TestNeutralizeDisambiguatesLiteralEscapeLikeText(t *testing.T) {
	raw := terminal.Neutralize("\x1b[31m")
	literal := terminal.Neutralize(`\x1b[31m`)
	if raw == literal {
		t.Fatalf("raw ESC and literal text rendered identically: %q", raw)
	}
	if literal != `\\x1b[31m` {
		t.Errorf("literal = %q, want %q", literal, `\\x1b[31m`)
	}
	if raw != `\x1b[31m` {
		t.Errorf("raw = %q, want %q", raw, `\x1b[31m`)
	}
}

func TestWriteTextWritesNeutralizedTextOnly(t *testing.T) {
	var buf bytes.Buffer
	if err := terminal.WriteText(&buf, "a\x1b[2Jb\nc"); err != nil {
		t.Fatalf("WriteText returned %v", err)
	}
	want := `a\x1b[2Jb\nc`
	if buf.String() != want {
		t.Errorf("WriteText wrote %q, want %q", buf.String(), want)
	}
	assertSafe(t, buf.String())
}

// FuzzNeutralizeGuarantees checks every property callers rely on: output is
// valid UTF-8, holds no control or reordering rune, and safe text without a
// backslash passes through unchanged.
func FuzzNeutralizeGuarantees(f *testing.F) {
	seeds := []string{
		"",
		"texto normal",
		"Configuración ✅",
		"👩‍👩‍👧‍👦",
		"\x1b[31mred\x1b[0m",
		"\x1b]0;title\x07",
		"\u009b2J",
		"a\nb\tc\rd",
		"\u202eabc",
		"\u2066x\u2069",
		`\x1b[31m`,
		"a\rb",
		"\x00\x7f\u0085\u009f",
		"\U000e0041",
		"\U0001d173",
		`\\`,
	}
	for _, s := range seeds {
		f.Add(s)
	}
	f.Add(string([]byte{0xff, 0xfe, 0x80}))

	f.Fuzz(func(t *testing.T, text string) {
		out := terminal.Neutralize(text)
		if !utf8.ValidString(out) {
			t.Fatalf("output not valid UTF-8: %q", out)
		}
		for _, r := range out {
			if unsafe(r) {
				t.Fatalf("output %q contains unsafe rune %U", out, r)
			}
		}
		if len(text) > 0 && out == "" {
			t.Fatalf("non-empty input %q produced empty output", text)
		}
		safeInput := true
		for _, r := range text {
			if r == '\\' || unsafe(r) {
				safeInput = false
				break
			}
		}
		if safeInput && utf8.ValidString(text) && out != text {
			t.Fatalf("safe input %q changed to %q", text, out)
		}
		if got := decodeNeutralized(t, out); got != text {
			t.Fatalf("round trip of %q gave %q (output %q)", text, got, out)
		}
	})
}

// TestNeutralizePolicyMatchesTestHelper links the independent unsafe helper to
// the production policy (terminal.go isUnsafeControl and isReordering, review
// finding R2-005): over the boundary ranges, Neutralize changes a single rune
// exactly when the helper calls it unsafe (or it is a backslash). An edit to
// one side without the other makes this test fail.
func TestNeutralizePolicyMatchesTestHelper(t *testing.T) {
	check := func(r rune) {
		if r == utf8.RuneError {
			return
		}
		in := string(r)
		changed := terminal.Neutralize(in) != in
		want := r == '\\' || unsafe(r)
		if changed != want {
			t.Errorf("rune %U: Neutralize changed=%v, helper unsafe=%v", r, changed, want)
		}
	}
	for r := rune(0); r <= 0xa0; r++ {
		check(r)
	}
	for r := rune(0x2000); r <= 0x2070; r++ {
		check(r)
	}
	for _, r := range []rune{0x00ad, 0x061c, 0xfeff, 0x2028, 0x2029, 0x200b, 0x200c, 0x200d, 0xe0041, 0x1d173} {
		check(r)
	}
}
