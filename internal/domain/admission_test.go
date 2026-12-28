package domain

import "testing"

// Later slices must not ignore what a client sends: D1 admits only the empty
// or absent value of a later input, and D4 refuses the provenance levels E1
// cannot justify.
func TestAdmitAbsentLaterInputs(t *testing.T) {
	cases := []struct {
		name  string
		field string
		value string
	}{
		{"topic_key", "topic_key", ""},
		{"topic_key whitespace", "topic_key", "   "},
		{"code_state", "code_state", ""},
		{"code_state whitespace", "code_state", "\t\n"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if err := AdmitAbsent(tc.field, tc.value); err != nil {
				t.Errorf("AdmitAbsent(%q, %q) = %v, want nil", tc.field, tc.value, err)
			}
		})
	}
}

func TestAdmitAbsentLaterInputsRejectsNonEmpty(t *testing.T) {
	cases := []struct {
		name  string
		field string
		value string
	}{
		{"topic_key", "topic_key", "base-de-datos/motor"},
		{"code_state", "code_state", "main.go"},
		{"relationships", "relationships", "1"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			err := AdmitAbsent(tc.field, tc.value)
			validateInvalidInput(t, err, tc.field)
			var e *Error
			if !asError(err, &e) {
				t.Fatalf("error is not *Error: %v", err)
			}
			if e.Data["available"] != false {
				t.Errorf("data[available] = %v, want false: the field is not available yet", e.Data["available"])
			}
		})
	}
}

func asError(err error, target **Error) bool {
	if err == nil {
		return false
	}
	e, ok := err.(*Error)
	if !ok {
		return false
	}
	*target = e
	return true
}
