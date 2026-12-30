package domain

import "testing"

// §6: verified_fact without verifiable evidence for that version is stored
// lowered and the response declares it in epistemic_status_lowered.
func TestLowerEpistemicStatus(t *testing.T) {
	cases := []struct {
		name        string
		requested   EpistemicStatus
		hasEvidence bool
		verifiable  bool
		wantStatus  EpistemicStatus
		wantLowered bool
	}{
		{
			name:        "verified fact with verifiable evidence is kept",
			requested:   EpistemicVerifiedFact,
			hasEvidence: true,
			verifiable:  true,
			wantStatus:  EpistemicVerifiedFact,
			wantLowered: false,
		},
		{
			name:        "verified fact with only non-verifiable evidence becomes observation",
			requested:   EpistemicVerifiedFact,
			hasEvidence: true,
			verifiable:  false,
			wantStatus:  EpistemicObservation,
			wantLowered: true,
		},
		{
			name:        "verified fact with no evidence becomes inference",
			requested:   EpistemicVerifiedFact,
			hasEvidence: false,
			verifiable:  false,
			wantStatus:  EpistemicInference,
			wantLowered: true,
		},
		{
			name:        "observation is never lowered",
			requested:   EpistemicObservation,
			hasEvidence: true,
			verifiable:  true,
			wantStatus:  EpistemicObservation,
			wantLowered: false,
		},
		{
			name:        "inference is never lowered",
			requested:   EpistemicInference,
			hasEvidence: false,
			verifiable:  false,
			wantStatus:  EpistemicInference,
			wantLowered: false,
		},
		{
			name:        "hypothesis is never lowered",
			requested:   EpistemicHypothesis,
			hasEvidence: true,
			verifiable:  false,
			wantStatus:  EpistemicHypothesis,
			wantLowered: false,
		},
		{
			name:        "recommendation is never lowered",
			requested:   EpistemicRecommendation,
			hasEvidence: true,
			verifiable:  true,
			wantStatus:  EpistemicRecommendation,
			wantLowered: false,
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			got, lowered := LowerEpistemicStatus(tc.requested, tc.verifiable, tc.hasEvidence)
			if got != tc.wantStatus {
				t.Errorf("status = %q, want %q", got, tc.wantStatus)
			}
			if lowered != tc.wantLowered {
				t.Errorf("lowered = %v, want %v", lowered, tc.wantLowered)
			}
		})
	}
}
