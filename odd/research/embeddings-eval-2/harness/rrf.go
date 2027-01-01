package main

import "mnemora-embeddings-eval2/lexeval"

const rrfK = lexeval.RRFK

func reciprocalRankFusion(a, b []string, limit int) []string {
	return lexeval.ReciprocalRankFusion(a, b, limit)
}

func chooseBestLexical(dev map[string]GroupMetrics, candidates []string) string {
	return lexeval.ChooseBestLexical(dev, candidates)
}
