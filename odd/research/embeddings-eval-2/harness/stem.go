package main

import "mnemora-embeddings-eval2/lexeval"

const stemLangBoth = lexeval.StemLangBoth

func isCodeToken(tok string) bool { return lexeval.IsCodeToken(tok) }

func stemToken(tok, lang string) []string { return lexeval.StemToken(tok, lang) }

func stemDocumentTokens(text, lang string) []string {
	return lexeval.StemDocumentTokens(text, lang)
}

func buildStemExpression(raw string) string { return lexeval.BuildStemExpression(raw) }
