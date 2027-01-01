// Package terminal turns stored text and core codes into text that is safe to
// show on a terminal (§16).
//
// It holds no I/O of its own: Neutralize is a pure function and WriteText
// writes to an io.Writer supplied by the caller. The core keeps returning
// stable codes and data; the texts in Spanish and English live here (§15).
package terminal

import (
	"fmt"
	"io"
	"strings"
	"unicode"
	"unicode/utf8"
)

// Language selects the interface texts of §15.
type Language string

const (
	Spanish Language = "es"
	English Language = "en"
)

// Neutralize returns text that is safe to display as data: no control
// character of the stored text can reach the terminal raw, so a stored memory
// cannot move the cursor, clear the screen, set the title, reorder what is
// shown or write extra prompt lines.
//
// Every unsafe unit becomes a visible escape, and a backslash of the input is
// escaped so a literal text that looks like an escape representation is
// distinguishable from a neutralised character (§16):
//
//   - A backslash is shown as \\, so the literal text `\x1b` renders as
//     `\\x1b` while a stored ESC renders as `\x1b`.
//   - An invalid UTF-8 byte is shown as `\xNN` with two lowercase hex digits.
//   - The common line and tab controls are shown by their familiar name: LF
//     as `\n`, CR as `\r` and TAB as `\t`. Every other C0 control and DEL is
//     shown as `\xNN` (ESC as `\x1b`, NUL as `\x00`, DEL as `\x7f`).
//   - A C1 control (U+0080–U+009F, such as the single-rune CSI U+009B) is
//     shown as `\uNNNN`.
//   - A Unicode line separator (U+2028, U+2029), a bidirectional control
//     (U+061C, U+200E, U+200F, U+202A–U+202E, U+2066–U+2069) and any other
//     format control (U+00AD, U+200B, U+FEFF, …) is shown as `\uNNNN` with
//     four hex digits, or as `\UNNNNNNNN` with eight hex digits when the code
//     point is above U+FFFF (U+E0041 as `\U000e0041`), so an escape never
//     reads as a shorter code point followed by literal digits.
//
// Every form of the output is unambiguous and reversible: `\\` is a literal
// backslash, `\n`, `\r` and `\t` are LF, CR and TAB, `\xNN` is one raw byte
// (invalid UTF-8 included), and `\uNNNN`/`\UNNNNNNNN` are one code point, so
// decoding the output reproduces the input bytes exactly.
//
// Newline, tab, carriage return and the Unicode line separators are always
// escaped, never emitted, so stored text stays on a single line and cannot
// forge extra prompt lines or overwrite what was already shown. The command
// owns the layout and decides how to wrap a long value.
//
// The joiners U+200C (ZWNJ) and U+200D (ZWJ) are kept, so scripts that need
// ZWNJ and joined emoji (👩‍👩‍👧‍👦, 👨‍💻) stay readable; they carry no
// control or reordering effect. All other text is returned unchanged.
func Neutralize(text string) string {
	var b strings.Builder
	b.Grow(len(text) + 8)
	for i := 0; i < len(text); {
		r, size := utf8.DecodeRuneInString(text[i:])
		if r == utf8.RuneError && size == 1 {
			fmt.Fprintf(&b, `\x%02x`, text[i])
			i++
			continue
		}
		i += size
		switch {
		case r == '\\':
			b.WriteString(`\\`)
		case r == '\n':
			b.WriteString(`\n`)
		case r == '\r':
			b.WriteString(`\r`)
		case r == '\t':
			b.WriteString(`\t`)
		case isUnsafeControl(r):
			if r <= 0x7f {
				fmt.Fprintf(&b, `\x%02x`, r)
			} else {
				fmt.Fprintf(&b, `\u%04x`, r)
			}
		case isReordering(r):
			writeCodePoint(&b, r)
		default:
			b.WriteRune(r)
		}
	}
	return b.String()
}

// writeCodePoint writes one code point in its unambiguous escape form: four
// hex digits for the BMP and eight for code points above U+FFFF, so a
// supplementary control can never be read as a shorter code point followed by
// literal digits.
func writeCodePoint(b *strings.Builder, r rune) {
	if r <= 0xffff {
		fmt.Fprintf(b, `\u%04x`, r)
		return
	}
	fmt.Fprintf(b, `\U%08x`, r)
}

// isUnsafeControl reports whether r is a C0 control, DEL or C1 control. The
// newline, tab and carriage return are among them: they are escaped too, so
// this is not a general "textarea" policy but a single-line data policy.
func isUnsafeControl(r rune) bool {
	return r < 0x20 || r == 0x7f || (r >= 0x80 && r <= 0x9f)
}

// isReordering reports whether r is a Unicode line separator or a format
// control that can reorder or hide text, except the two joiners U+200C and
// U+200D that scripts and joined emoji rely on.
func isReordering(r rune) bool {
	if r == '\u2028' || r == '\u2029' {
		return true
	}
	if r == '\u200c' || r == '\u200d' {
		return false
	}
	return unicode.Is(unicode.Cf, r)
}

// WriteText writes the neutralized text to w. It is the only I/O this package
// offers, and it never writes raw stored bytes.
func WriteText(w io.Writer, text string) error {
	_, err := io.WriteString(w, Neutralize(text))
	return err
}

// ErrorText returns the interface text for a stable core error code (§15,
// T142). An unknown code yields a safe generic text that includes the
// neutralized code, never an empty string.
func ErrorText(lang Language, code string) string {
	return lookup(errorTexts, lang, code)
}

// CaseKindText returns the text for a pending_cases.kind code.
func CaseKindText(lang Language, code string) string {
	return lookup(caseKindTexts, lang, code)
}

// CauseCodeText returns the text for a pending_cases.cause_code code.
func CauseCodeText(lang Language, code string) string {
	return lookup(causeCodeTexts, lang, code)
}

// ResolutionText returns the text for a pending_cases.resolution code.
func ResolutionText(lang Language, code string) string {
	return lookup(resolutionTexts, lang, code)
}

// ConfirmationText returns the text for a user_confirmations.action code or a
// confirmation state (decision_confirmation).
func ConfirmationText(lang Language, code string) string {
	return lookup(confirmationTexts, lang, code)
}

// ProposalStateText returns the text for a proposal_state code.
func ProposalStateText(lang Language, code string) string {
	return lookup(proposalStateTexts, lang, code)
}

// ProvenanceText returns the text for a provenance_level code.
func ProvenanceText(lang Language, code string) string {
	return lookup(provenanceTexts, lang, code)
}

// AuthorityText returns the text for an authority code.
func AuthorityText(lang Language, code string) string {
	return lookup(authorityTexts, lang, code)
}

// EvidenceKindText returns the text for an evidence kind code.
func EvidenceKindText(lang Language, code string) string {
	return lookup(evidenceKindTexts, lang, code)
}

// EvidenceOriginText returns the text for an evidence origin code.
func EvidenceOriginText(lang Language, code string) string {
	return lookup(evidenceOriginTexts, lang, code)
}

// DeleteReasonText returns the text for a fixed deletion reason code.
func DeleteReasonText(lang Language, code string) string {
	return lookup(deleteReasonTexts, lang, code)
}

// DeleteLinkText returns the text for a delete preview link kind code.
func DeleteLinkText(lang Language, code string) string {
	return lookup(deleteLinkTexts, lang, code)
}

// CommandText returns a label, prompt or help line of the terminal command.
// An unknown key yields the safe generic text with the neutralized key, never
// an empty string.
func CommandText(lang Language, key string) string {
	return lookup(commandTexts, lang, key)
}

// ProjectStateText returns the text for a status project state code.
func ProjectStateText(lang Language, code string) string {
	return lookup(projectStateTexts, lang, code)
}

// CandidateReasonText returns the text for a status candidate reason code.
func CandidateReasonText(lang Language, code string) string {
	return lookup(candidateReasonTexts, lang, code)
}

// language resolves an unknown language to Spanish so a missing translation
// never produces an empty string.
func language(lang Language) Language {
	switch lang {
	case Spanish, English:
		return lang
	}
	return Spanish
}

func lookup(table map[Language]map[string]string, lang Language, code string) string {
	lang = language(lang)
	if text, ok := table[lang][code]; ok {
		return text
	}
	return generic(lang, code)
}

// generic is the safe text for a code the catalogue does not know. The code is
// shown neutralized so the terminal stays safe and the value stays visible.
func generic(lang Language, code string) string {
	shown := Neutralize(code)
	if lang == English {
		return fmt.Sprintf("Unknown code: `%s`.", shown)
	}
	return fmt.Sprintf("Código no reconocido: `%s`.", shown)
}
