package lexeval

// Verdict is one pre-registered criterion of plan section 5: measured value,
// required threshold and pass/fail.
type Verdict struct {
	ID        string  `json:"id"`
	Criterion string  `json:"criterion"`
	Text      string  `json:"text"`
	Baseline  float64 `json:"baseline,omitempty"`
	Measured  float64 `json:"measured"`
	Required  float64 `json:"required"`
	Unit      string  `json:"unit"`
	Pass      bool    `json:"pass"`
	Note      string  `json:"note,omitempty"`
}

// GainVerdict checks that measured is at least baseline+margin (criterion a).
func GainVerdict(baseline, measured, margin float64) Verdict {
	return Verdict{
		Criterion: "gain",
		Baseline:  baseline,
		Measured:  measured,
		Required:  baseline + margin,
		Pass:      measured >= baseline+margin-1e-9,
	}
}

// LossVerdict checks that baseline-measured does not exceed maxLoss (criterion
// b), with 0.05 as the pre-registered maximum loss.
func LossVerdict(baseline, measured float64) Verdict {
	return Verdict{
		Criterion: "loss",
		Baseline:  baseline,
		Measured:  baseline - measured,
		Required:  0.05,
		Pass:      baseline-measured <= 0.05+1e-9,
	}
}
