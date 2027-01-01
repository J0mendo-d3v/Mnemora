package domain

import (
	"errors"
	"strings"
)

// Code is a stable error code of the core (§15). Clients identify errors by
// this code; the core never returns user-facing prose.
type Code string

const (
	CodeInvalidInput        Code = "invalid_input"
	CodeSecretRejected      Code = "secret_rejected"
	CodeVersionConflict     Code = "version_conflict"
	CodeNotFound            Code = "not_found"
	CodeForbidden           Code = "forbidden"
	CodeIdempotencyConflict Code = "idempotency_conflict"
	CodeSchemaTooNew        Code = "schema_too_new"
	CodeProposalExists      Code = "proposal_exists"
	CodeMemoryDeleted       Code = "memory_deleted"
)

// Sentinels let a caller match a code with errors.Is without repeating the
// constant. Is matches on the code only, so a NewError with the same code
// matches the sentinel.
var (
	ErrInvalidInput        error = &Error{Code: CodeInvalidInput}
	ErrSecretRejected      error = &Error{Code: CodeSecretRejected}
	ErrVersionConflict     error = &Error{Code: CodeVersionConflict}
	ErrNotFound            error = &Error{Code: CodeNotFound}
	ErrForbidden           error = &Error{Code: CodeForbidden}
	ErrIdempotencyConflict error = &Error{Code: CodeIdempotencyConflict}
	ErrSchemaTooNew        error = &Error{Code: CodeSchemaTooNew}
	ErrProposalExists      error = &Error{Code: CodeProposalExists}
	ErrMemoryDeleted       error = &Error{Code: CodeMemoryDeleted}
)

// Error is the typed error of the core: a stable code, the input field it
// refers to and data a client can translate. It never carries interface prose.
type Error struct {
	Code  Code
	Field string
	Data  map[string]any
}

// AdmitAbsent refuses a value for a field E1 does not accept yet (decision
// D1). Empty or whitespace-only means absent and is accepted; anything else is
// invalid_input naming the field and carrying data {"available": false} so the
// client can say the field is not available yet without the core producing
// prose.
func AdmitAbsent(field, value string) error {
	if strings.TrimSpace(value) == "" {
		return nil
	}
	return NewError(CodeInvalidInput, field, map[string]any{"available": false})
}

// NewError builds a typed error. field may be empty when the error names no
// single input field. data is returned to the caller as-is and must not hold
// secrets (§7).
func NewError(code Code, field string, data map[string]any) *Error {
	return &Error{Code: code, Field: field, Data: data}
}

// Error returns only the code and the field. Interface text lives in the
// clients, not here (§15).
func (e *Error) Error() string {
	if e.Field == "" {
		return string(e.Code)
	}
	return string(e.Code) + ":" + e.Field
}

// Is makes matching by code possible via errors.Is: a sentinel has no field
// or data and matches any Error with the same code.
func (e *Error) Is(target error) bool {
	other, ok := target.(*Error)
	if !ok {
		return false
	}
	return e.Code == other.Code
}

// IsCode reports whether err is, or wraps, a typed error with code.
func IsCode(err error, code Code) bool {
	var e *Error
	return errors.As(err, &e) && e.Code == code
}
