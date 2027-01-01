package main

import (
	"reflect"
	"testing"
)

// The language and token rules of addendum A1, fixed before measuring.
func TestStemTokenRules(t *testing.T) {
	cases := []struct {
		tok  string
		lang string
		want []string
	}{
		// Plurals and conjugations collapse in Spanish.
		{"bloqueos", "es", []string{"bloque"}},
		{"bloqueo", "es", []string{"bloque"}},
		{"escribiendo", "es", []string{"escrib"}},
		{"escribir", "es", []string{"escrib"}},
		{"guardadas", "es", []string{"guard"}},
		{"guardar", "es", []string{"guard"}},
		// Gender: stemmer folds the endings it knows.
		{"guardado", "es", []string{"guard"}},
		// Queries and mixed memories use both stemmers, deduplicated: the Spanish
		// stem first, then the English one, identical stems emitted once.
		{"memories", stemLangBoth, []string{"memori"}},
		{"memory", stemLangBoth, []string{"memory", "memori"}},
		{"bloqueos", stemLangBoth, []string{"bloque", "bloqueo"}},
		// English memories use the English stemmer.
		{"searching", "en", []string{"search"}},
		{"search", "en", []string{"search"}},
		// Code tokens are never stemmed, only lowercased.
		{"SQLITE_BUSY", stemLangBoth, []string{"sqlite_busy"}},
		{"buildFTSExpression", stemLangBoth, []string{"buildftsexpression"}},
		{"SaveMemory", "en", []string{"savememory"}},
		{"ExactDuplicate", "en", []string{"exactduplicate"}},
		{"WAL", "es", []string{"wal"}},
		{"FTS5", "es", []string{"fts5"}},
		{"topic_key", "es", []string{"topic_key"}},
		// An ordinary capitalised word is not a code token.
		{"Bloqueo", "es", []string{"bloque"}},
		{"The", "en", []string{"the"}},
	}
	for _, c := range cases {
		got := stemToken(c.tok, c.lang)
		if !reflect.DeepEqual(got, c.want) {
			t.Errorf("stemToken(%q, %q) = %v, want %v", c.tok, c.lang, got, c.want)
		}
	}
}

// A memory in Spanish must not get English stems: the rule is per language.
func TestStemTokenLanguageSplit(t *testing.T) {
	if got := stemToken("notas", "en"); reflect.DeepEqual(got, []string{"not"}) {
		t.Errorf("English stemmer should not be applied to a Spanish memory, got %v", got)
	}
	if got := stemToken("notas", "es"); !reflect.DeepEqual(got, []string{"not"}) {
		t.Errorf("Spanish stemmer on notas = %v, want [not]", got)
	}
}

// A query is stemmed with both stemmers regardless of its lang field.
func TestQueryExpressionUsesBothStemmers(t *testing.T) {
	expr := buildStemExpression("bloqueos de escritura")
	want := `"bloque" OR "bloqueo" OR "de" OR "escritur" OR "escritura"`
	if expr != want {
		t.Errorf("buildStemExpression = %s, want %s", expr, want)
	}
}

// Stemming a document keeps token order and repeats so bm25 term
// frequencies stay right.
func TestStemDocumentKeepsRepeats(t *testing.T) {
	got := stemDocumentTokens("bloqueo y bloqueos", "es")
	want := []string{"bloque", "y", "bloque"}
	if !reflect.DeepEqual(got, want) {
		t.Errorf("stemDocumentTokens = %v, want %v", got, want)
	}
}
