package lexeval

import (
	"strings"
	"unicode"

	"github.com/kljensen/snowball/english"
	"github.com/kljensen/snowball/spanish"
)

// StemLangBoth is the language rule for queries and for memories with
// language "mixed": both stemmers run and the identical result is emitted
// once.
const StemLangBoth = "both"

// IsCodeToken reports whether a token is an identifier or code token that the
// stemmer must leave alone (addendum A1):
//  1. it contains a digit or an underscore,
//  2. it has an uppercase letter after its first letter,
//  3. it is all uppercase and has two or more letters.
//
// Ordinary capitalised words ("Bloqueo", "The") are not code tokens.
func IsCodeToken(tok string) bool {
	if strings.ContainsAny(tok, "_0123456789") {
		return true
	}
	letters, upper := 0, 0
	for i, r := range []rune(tok) {
		if !unicode.IsLetter(r) {
			continue
		}
		letters++
		if unicode.IsUpper(r) {
			upper++
			if i > 0 {
				return true
			}
		}
	}
	return letters >= 2 && upper == letters
}

// StemToken turns one token into the one or two terms the index holds for it:
// identifiers are kept whole in lowercase, ordinary words are folded to base
// letters and stemmed with the Spanish stemmer, the English one or both.
func StemToken(tok, lang string) []string {
	lower := strings.ToLower(tok)
	if IsCodeToken(tok) {
		return []string{lower}
	}
	folded := FoldAccents(lower)
	switch lang {
	case "es":
		return []string{spanish.Stem(folded, false)}
	case "en":
		return []string{english.Stem(folded, false)}
	default:
		es := spanish.Stem(folded, false)
		en := english.Stem(folded, false)
		if es == en {
			return []string{es}
		}
		return []string{es, en}
	}
}

// StemDocumentTokens is the document side of the rule: every token of the
// text, in order and with repeats so bm25 term frequencies stay right.
func StemDocumentTokens(text, lang string) []string {
	var out []string
	for _, tok := range FtsTokens(text) {
		out = append(out, StemToken(tok, lang)...)
	}
	return out
}

// StemDocumentText joins the stemmed tokens of a document as the text the
// FTS5 table indexes.
func StemDocumentText(text, lang string) string {
	return strings.Join(StemDocumentTokens(text, lang), " ")
}

// BuildStemExpression is the query side of the rule: both stemmers for every
// token, deduplicated across the whole query, quoted and joined by OR.
func BuildStemExpression(raw string) string {
	seen := map[string]bool{}
	var quoted []string
	for _, tok := range FtsTokens(raw) {
		for _, term := range StemToken(tok, StemLangBoth) {
			if term == "" || seen[term] {
				continue
			}
			seen[term] = true
			quoted = append(quoted, `"`+term+`"`)
		}
	}
	return strings.Join(quoted, " OR ")
}

// FoldAccents folds the Latin-1 accented letters the corpus uses to their
// base letter, the same table bm25Terms applies after lowercasing.
func FoldAccents(text string) string {
	return strings.Map(FoldAccent, text)
}
