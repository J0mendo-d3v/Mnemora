package domain

import (
	"errors"
	"testing"
)

// §5 and §15: selected and cited are accepted as input only through the
// trusted client path; the agent entry point gets forbidden for both. An
// unknown literal is invalid input on provenance_level.
func TestAdmitProvenanceLevelByEntryPoint(t *testing.T) {
	cases := []struct {
		name      string
		level     ProvenanceLevel
		trusted   bool
		wantLevel ProvenanceLevel
		wantCode  Code
		wantField string
	}{
		{"absent defaults to declared", "", false, ProvenanceDeclared, "", ""},
		{"absent on trusted path defaults to declared", "", true, ProvenanceDeclared, "", ""},
		{"declared accepted for agent", ProvenanceDeclared, false, ProvenanceDeclared, "", ""},
		{"declared accepted for trusted", ProvenanceDeclared, true, ProvenanceDeclared, "", ""},
		{"selected refused for agent", ProvenanceSelected, false, "", CodeForbidden, "provenance_level"},
		{"cited refused for agent", ProvenanceCited, false, "", CodeForbidden, "provenance_level"},
		{"selected accepted for trusted", ProvenanceSelected, true, ProvenanceSelected, "", ""},
		{"cited accepted for trusted", ProvenanceCited, true, ProvenanceCited, "", ""},
		{"unknown is invalid input for agent", ProvenanceLevel("chosen"), false, "", CodeInvalidInput, "provenance_level"},
		{"unknown is invalid input for trusted", ProvenanceLevel("chosen"), true, "", CodeInvalidInput, "provenance_level"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			got, err := AdmitProvenanceLevel(tc.level, tc.trusted)
			if tc.wantCode == "" {
				if err != nil {
					t.Fatalf("AdmitProvenanceLevel(%q, %v) = %v, want nil", tc.level, tc.trusted, err)
				}
				if got != tc.wantLevel {
					t.Errorf("level = %q, want %q", got, tc.wantLevel)
				}
				return
			}
			if !IsCode(err, tc.wantCode) {
				t.Fatalf("err = %v, want %q", err, tc.wantCode)
			}
			var e *Error
			if !errors.As(err, &e) {
				t.Fatalf("error is not *Error: %v", err)
			}
			if e.Field != tc.wantField {
				t.Errorf("field = %q, want %q", e.Field, tc.wantField)
			}
		})
	}
}
