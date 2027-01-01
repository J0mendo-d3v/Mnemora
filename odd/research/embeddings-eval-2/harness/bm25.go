package main

import "mnemora-embeddings-eval2/lexeval"

type bm25Index = lexeval.BM25Index

func buildBM25Index(memories []Memory) *bm25Index { return lexeval.BuildBM25Index(memories) }

func foldAccent(r rune) rune { return lexeval.FoldAccent(r) }
