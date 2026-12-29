package domain

import (
	"strings"
	"unicode"

	"golang.org/x/text/unicode/norm"
)

// NormalizeContent is the content normalisation of §11: trim the ends, join
// repeated whitespace, lowercase and Unicode NFC. Accents are kept, so
// "sesión" and "sesion" remain different contents while the composed and
// decomposed forms of "sesión" are the same content.
func NormalizeContent(s string) string {
	s = norm.NFC.String(s)
	return strings.ToLower(strings.Join(strings.Fields(s), " "))
}

// NormalizeTopicKey is the topic_key normalisation of §11.1: lowercase, no
// accents, and hyphen and slash act as separators. A run of whitespace
// becomes one hyphen, a run that carries a slash becomes one slash, and
// separators at the ends are dropped, so "Base de Datos / Motor" and
// "base-de-datos/motor" normalise to the same key (T118).
func NormalizeTopicKey(s string) string {
	s = norm.NFD.String(s)
	var b strings.Builder
	b.Grow(len(s))
	pending := byte(0)
	wrote := false
	for _, r := range s {
		if unicode.Is(unicode.Mn, r) {
			// A combining mark is an accent the NFD decomposition separated
			// from its letter; dropping it removes the accent.
			continue
		}
		switch {
		case r == '/':
			if wrote {
				pending = '/'
			}
		case unicode.IsSpace(r) || r == '-':
			if wrote && pending == 0 {
				pending = '-'
			}
		default:
			if pending != 0 {
				b.WriteByte(pending)
				pending = 0
			}
			b.WriteRune(unicode.ToLower(r))
			wrote = true
		}
	}
	return b.String()
}

// ValidateTopicKeyFilter refuses an explicitly supplied topic_key that
// normalises to empty (only separators, such as "-" or "///") with
// invalid_input on topic_key (D-E2-8c). An absent or whitespace-only key means
// no filter and is accepted; the store and the use cases both call this so an
// explicit filter is never silently ignored.
func ValidateTopicKeyFilter(raw string) error {
	if strings.TrimSpace(raw) == "" {
		return nil
	}
	if NormalizeTopicKey(raw) == "" {
		return NewError(CodeInvalidInput, "topic_key", nil)
	}
	return nil
}
