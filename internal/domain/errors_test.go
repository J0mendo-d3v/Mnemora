package domain

import (
	"errors"
	"fmt"
	"strings"
	"testing"
)

// The core returns stable codes and data, never interface prose, so an error
// carries nothing a client could show to a user without translating it first.
func TestErrorCarriesStableCodeFieldAndData(t *testing.T) {
	err := NewError(CodeInvalidInput, "content", nil)

	var e *Error
	if !errors.As(err, &e) {
		t.Fatalf("errors.As failed for %v", err)
	}
	if e.Code != CodeInvalidInput {
		t.Errorf("code = %q, want %q", e.Code, CodeInvalidInput)
	}
	if e.Field != "content" {
		t.Errorf("field = %q, want %q", e.Field, "content")
	}
	if e.Data != nil {
		t.Errorf("data = %v, want nil", e.Data)
	}
	if msg := e.Error(); msg != string(CodeInvalidInput)+":content" {
		t.Errorf("Error() = %q, want only code and field, no prose", msg)
	}
	if strings.ContainsAny(e.Error(), " áéíóúñ") {
		t.Errorf("Error() = %q contains prose, the core must not produce interface text", e.Error())
	}
}

func TestErrorDataTravelsWithTheError(t *testing.T) {
	err := NewError(CodeProposalExists, "proposal", map[string]any{"open_case_id": "case-1"})

	var e *Error
	if !errors.As(err, &e) {
		t.Fatalf("errors.As failed for %v", err)
	}
	if got := e.Data["open_case_id"]; got != "case-1" {
		t.Errorf("data[open_case_id] = %v, want %q", got, "case-1")
	}

	// A nil field is allowed: some errors name no single input field.
	noField := NewError(CodeNotFound, "", nil)
	if noField.Field != "" {
		t.Errorf("field = %q, want empty", noField.Field)
	}
	if msg := noField.Error(); msg != string(CodeNotFound) {
		t.Errorf("Error() = %q, want only the code", msg)
	}
}

func TestErrorIsWrappedAndMatchedByCodeAndSentinel(t *testing.T) {
	base := NewError(CodeVersionConflict, "expected_version", map[string]any{"expected": 1, "actual": 2})
	wrapped := fmt.Errorf("save: %w", base)

	if !errors.Is(wrapped, base) {
		t.Fatal("errors.Is did not match the wrapped error")
	}
	if !IsCode(wrapped, CodeVersionConflict) {
		t.Fatal("IsCode did not match the wrapped error's code")
	}
	if IsCode(wrapped, CodeInvalidInput) {
		t.Fatal("IsCode matched the wrong code")
	}
	if IsCode(nil, CodeVersionConflict) {
		t.Fatal("IsCode(nil) must be false")
	}
	if IsCode(errors.New("plain"), CodeVersionConflict) {
		t.Fatal("IsCode matched a plain error")
	}

	if !errors.Is(NewError(CodeNotFound, "memory_id", nil), ErrNotFound) {
		t.Fatal("errors.Is did not match the sentinel for the same code")
	}
	if errors.Is(NewError(CodeInvalidInput, "memory_id", nil), ErrNotFound) {
		t.Fatal("errors.Is matched a sentinel with a different code")
	}
}

// The string values are the stable contract clients identify errors by (§15).
func TestEveryCodeHasItsSpecificationLiteral(t *testing.T) {
	cases := []struct {
		code    Code
		literal string
	}{
		{CodeInvalidInput, "invalid_input"},
		{CodeSecretRejected, "secret_rejected"},
		{CodeVersionConflict, "version_conflict"},
		{CodeNotFound, "not_found"},
		{CodeForbidden, "forbidden"},
		{CodeIdempotencyConflict, "idempotency_conflict"},
		{CodeSchemaTooNew, "schema_too_new"},
		{CodeProposalExists, "proposal_exists"},
	}
	for _, tc := range cases {
		t.Run(tc.literal, func(t *testing.T) {
			if string(tc.code) != tc.literal {
				t.Errorf("code = %q, want %q", tc.code, tc.literal)
			}
		})
	}
	if len(cases) != 8 {
		t.Fatalf("expected the eight codes of §15, got %d", len(cases))
	}
}
