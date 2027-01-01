package main

import "mnemora-embeddings-eval2/lexeval"

func cpuModel() string { return lexeval.CPUModel() }

func peakRSS() int64 { return lexeval.PeakRSS() }
