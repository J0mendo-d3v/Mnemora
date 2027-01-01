package main

import "mnemora-embeddings-eval2/lexeval"

// Verdict is one pre-registered criterion.
type Verdict = lexeval.Verdict

func gainVerdict(baseline, measured, margin float64) Verdict {
	return lexeval.GainVerdict(baseline, measured, margin)
}

func lossVerdict(baseline, measured float64) Verdict {
	return lexeval.LossVerdict(baseline, measured)
}
