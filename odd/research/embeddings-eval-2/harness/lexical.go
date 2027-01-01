package main

import (
	"context"

	"mnemora-embeddings-eval2/lexeval"
)

type lexicalIndex = lexeval.LexicalIndex

func buildStemIndex(ctx context.Context, memories []Memory) (*lexicalIndex, error) {
	return lexeval.BuildStemIndex(ctx, memories)
}

func buildTrigramIndex(ctx context.Context, memories []Memory, removeDiacritics bool) (*lexicalIndex, error) {
	return lexeval.BuildTrigramIndex(ctx, memories, removeDiacritics)
}
