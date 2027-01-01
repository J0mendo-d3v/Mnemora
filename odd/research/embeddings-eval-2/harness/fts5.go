package main

import (
	"context"

	"mnemora-embeddings-eval2/lexeval"
)

type fts5Index = lexeval.FTS5Index

func buildFTS5Index(ctx context.Context, memories []Memory) (*fts5Index, error) {
	return lexeval.BuildFTS5Index(ctx, memories)
}

func buildFTSExpression(raw, sep string) string { return lexeval.BuildFTSExpression(raw, sep) }

func ftsTokens(raw string) []string { return lexeval.FtsTokens(raw) }
