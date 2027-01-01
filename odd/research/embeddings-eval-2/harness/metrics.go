package main

import "mnemora-embeddings-eval2/lexeval"

type GroupMetrics = lexeval.GroupMetrics
type SplitResult = lexeval.SplitResult
type NoAnswerRow = lexeval.NoAnswerRow
type PathReport = lexeval.PathReport
type Report = lexeval.Report

func evaluateRanked(name string, queries []Query, ranked map[string][]string) PathReport {
	return lexeval.EvaluateRanked(name, queries, ranked)
}

func fmtMetrics(sr SplitResult) string { return lexeval.FmtMetrics(sr) }

func sortedKeys(m map[string]PathReport) []string { return lexeval.SortedKeys(m) }
