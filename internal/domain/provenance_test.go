package domain

import (
	"errors"
	"testing"
)

// §5 and §14: selected is reserved to Mnemora's own confirmation path and
// cited needs the trusted client proof; neither exists as input in E1, so both
// are refused for every caller.
func TestAdmitProvenanceLevelInE1(t *testing.T) {
	cases := []struct {
		name      string
		level     ProvenanceLevel
		wantLevel ProvenanceLevel
		wantCode  Code
		wantField string
	}{
		{"absent defaults to declared", "", ProvenanceDeclared, "", ""},
		{"declared accepted", ProvenanceDeclared, ProvenanceDeclared, "", ""},
		{"selected refused", ProvenanceSelected, "", CodeForbidden, "provenance_level"},
		{"cited refused", ProvenanceCited, "", CodeForbidden, "provenance_level"},
		{"unknown is invalid input", ProvenanceLevel("chosen"), "", CodeInvalidInput, "provenance_level"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			got, err := AdmitProvenanceLevel(tc.level)
			if tc.wantCode == "" {
				if err != nil {
					t.Fatalf("AdmitProvenanceLevel(%q) = %v, want nil", tc.level, err)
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
