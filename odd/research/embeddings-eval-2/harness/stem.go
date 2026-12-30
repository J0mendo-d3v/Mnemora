package main

import (
	"strings"
	"unicode"

	"github.com/kljensen/snowball/english"
	"github.com/kljensen/snowball/spanish"
)

// stemLangBoth is the language rule for queries and for memories with
// language "mixed": both stemmers run and the identical result is emitted
// once.
const stemLangBoth = "both"

// isCodeToken reports whether a token is an identifier or code token that the
// stemmer must leave alone (addendum A1):
//  1. it contains a digit or an underscore,
//  2. it has an uppercase letter after its first letter,
//  3. it is all uppercase and has two or more letters.
//
// Ordinary capitalised words ("Bloqueo", "The") are not code tokens.
func isCodeToken(tok string) bool {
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

// stemToken turns one token into the one or two terms the index holds for it:
// identifiers are kept whole in lowercase, ordinary words are folded to base
// letters and stemmed with the Spanish stemmer, the English one or both.
func stemToken(tok, lang string) []string {
	lower := strings.ToLower(tok)
	if isCodeToken(tok) {
		return []string{lower}
	}
	folded := foldAccents(lower)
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

// stemDocumentTokens is the document side of the rule: every token of the
// text, in order and with repeats so bm25 term frequencies stay right.
func stemDocumentTokens(text, lang string) []string {
	var out []string
	for _, tok := range ftsTokens(text) {
		out = append(out, stemToken(tok, lang)...)
	}
	return out
}

// stemDocumentText joins the stemmed tokens of a document as the text the
// FTS5 table indexes.
func stemDocumentText(text, lang string) string {
	return strings.Join(stemDocumentTokens(text, lang), " ")
}

// buildStemExpression is the query side of the rule: both stemmers for every
// token, deduplicated across the whole query, quoted and joined by OR.
func buildStemExpression(raw string) string {
	seen := map[string]bool{}
	var quoted []string
	for _, tok := range ftsTokens(raw) {
		for _, term := range stemToken(tok, stemLangBoth) {
			if term == "" || seen[term] {
				continue
			}
			seen[term] = true
			quoted = append(quoted, `"`+term+`"`)
		}
	}
	return strings.Join(quoted, " OR ")
}

// foldAccents folds the Latin-1 accented letters the corpus uses to their
// base letter, the same table bm25Terms applies after lowercasing.
func foldAccents(text string) string {
	return strings.Map(foldAccent, text)
}
