package main

import "mnemora-embeddings-eval2/lexeval"

// The lexical baseline and competitor code lives in the lexeval package so
// that both this runner and cmd/densefuse share one implementation. These
// aliases keep the round-2 lexical harness unchanged.

type Memory = lexeval.Memory
type Query = lexeval.Query
type CorpusStats = lexeval.CorpusStats

func readMemories(path string) ([]Memory, error) { return lexeval.ReadMemories(path) }
func readQueries(path string) ([]Query, error)   { return lexeval.ReadQueries(path) }

func checkConsistency(memories []Memory, queries []Query) error {
	return lexeval.CheckConsistency(memories, queries)
}

func corpusStats(memories []Memory, queries []Query) CorpusStats {
	return lexeval.CorpusStatsOf(memories, queries)
}
