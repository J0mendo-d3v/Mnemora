package domain

import "testing"

// Every row of the authority table of §5: authority is derived from the
// version's origin level and from a confirmation of the user on that exact
// version, never accepted as input.
func TestEffectiveProvenanceAndAuthorityForEveryRow(t *testing.T) {
	cases := []struct {
		name          string
		origin        ProvenanceLevel
		confirmed     bool
		wantEffective ProvenanceLevel
		wantAuthority Authority
	}{
		{
			name:          "declared without confirmation",
			origin:        ProvenanceDeclared,
			confirmed:     false,
			wantEffective: ProvenanceDeclared,
			wantAuthority: AuthorityAgentDeclared,
		},
		{
			name:          "declared confirmed by the user",
			origin:        ProvenanceDeclared,
			confirmed:     true,
			wantEffective: ProvenanceSelected,
			wantAuthority: AuthorityUserConfirmed,
		},
		{
			name:          "cited without confirmation",
			origin:        ProvenanceCited,
			confirmed:     false,
			wantEffective: ProvenanceCited,
			wantAuthority: AuthorityUserCited,
		},
		{
			name:          "cited confirmed by the user",
			origin:        ProvenanceCited,
			confirmed:     true,
			wantEffective: ProvenanceSelected,
			wantAuthority: AuthorityUserConfirmed,
		},
		{
			name:          "selected without a confirmation row",
			origin:        ProvenanceSelected,
			confirmed:     false,
			wantEffective: ProvenanceSelected,
			wantAuthority: AuthorityUserConfirmed,
		},
		{
			name:          "selected confirmed by the user",
			origin:        ProvenanceSelected,
			confirmed:     true,
			wantEffective: ProvenanceSelected,
			wantAuthority: AuthorityUserConfirmed,
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			v := validVersion(func(in *VersionInput) { in.ProvenanceLevel = tc.origin })
			if got := v.EffectiveProvenance(tc.confirmed); got != tc.wantEffective {
				t.Errorf("EffectiveProvenance(%v) = %q, want %q", tc.confirmed, got, tc.wantEffective)
			}
			if got := v.Authority(tc.confirmed); got != tc.wantAuthority {
				t.Errorf("Authority(%v) = %q, want %q", tc.confirmed, got, tc.wantAuthority)
			}
		})
	}
}
