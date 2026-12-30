package domain

import (
	"strings"

	"golang.org/x/text/unicode/norm"
)

// Entity is a person, project, component or concept related to a memory. It
// is validated data: built by NewEntity, with unexported fields so a holder
// cannot create an invalid entity or change a valid one. The store assigns
// the id, so it travels as a copy via WithID.
type Entity struct {
	id             ID
	projectID      ID
	name           string
	normalizedName string
	kind           string
	scope          Scope
}

// NewEntity validates the parts and stores the name normalised for the
// uniqueness key (project_id, scope, kind, normalized_name) of §3.
func NewEntity(name, kind string, scope Scope) (Entity, error) {
	name = strings.TrimSpace(name)
	if name == "" {
		return Entity{}, NewError(CodeInvalidInput, "name", nil)
	}
	kind = strings.TrimSpace(kind)
	if kind == "" {
		return Entity{}, NewError(CodeInvalidInput, "kind", nil)
	}
	if !scope.Valid() {
		return Entity{}, NewError(CodeInvalidInput, "scope", nil)
	}
	return Entity{
		name:           name,
		normalizedName: NormalizeName(name),
		kind:           kind,
		scope:          scope,
	}, nil
}

// WithID returns a copy with the identity assigned by the store, leaving the
// original entity unchanged.
func (e Entity) WithID(id ID) Entity {
	e.id = id
	return e
}

func (e Entity) ID() ID                 { return e.id }
func (e Entity) ProjectID() ID          { return e.projectID }
func (e Entity) Name() string           { return e.name }
func (e Entity) NormalizedName() string { return e.normalizedName }
func (e Entity) Kind() string           { return e.kind }
func (e Entity) Scope() Scope           { return e.scope }

// IsZero reports whether this is the zero value, which is not a valid entity.
func (e Entity) IsZero() bool { return e == Entity{} }

// Validate re-checks a value that may have come from outside the constructor,
// for example a zero value or one decoded from storage.
func (e Entity) Validate() error {
	if e.name == "" {
		return NewError(CodeInvalidInput, "name", nil)
	}
	if e.kind == "" {
		return NewError(CodeInvalidInput, "kind", nil)
	}
	if !e.scope.Valid() {
		return NewError(CodeInvalidInput, "scope", nil)
	}
	return nil
}

// NormalizeName is the normalisation an entity needs for its uniqueness key:
// Unicode NFC, trim ends, collapse repeated whitespace and lowercase. Accents
// are kept, so "sesión" and "sesion" stay different names while the composed
// and decomposed forms of "sesión" are the same name.
func NormalizeName(s string) string {
	s = norm.NFC.String(s)
	return strings.ToLower(strings.Join(strings.Fields(s), " "))
}
