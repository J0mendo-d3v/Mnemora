package domain

import (
	"testing"
	"time"
	"unicode/utf8"

	"golang.org/x/text/unicode/norm"
)

func TestNormalizeNameForEntityUniqueness(t *testing.T) {
	cases := []struct {
		name string
		in   string
		want string
	}{
		{"trims and lowercases", "  Base de Datos  ", "base de datos"},
		{"collapses internal whitespace", "Base \t  de\nDatos", "base de datos"},
		{"keeps accents", "Árbol de decisión", "árbol de decisión"},
		{"empty stays empty", "", ""},
		{"whitespace only becomes empty", " \t\n ", ""},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := NormalizeName(tc.in); got != tc.want {
				t.Errorf("NormalizeName(%q) = %q, want %q", tc.in, got, tc.want)
			}
		})
	}
}

// Composed and decomposed forms of the same name must normalise to the same
// key, otherwise two typings of "sesión" make two entities.
func TestNormalizeNameAppliesUnicodeNFC(t *testing.T) {
	composed := "sesi\u00f3n"    // sesión
	decomposed := "sesio\u0301n" // sesio + combining acute
	if composed == decomposed {
		t.Fatal("test inputs must differ before normalisation")
	}
	if !utf8.ValidString(composed) || !utf8.ValidString(decomposed) {
		t.Fatal("test inputs must be valid UTF-8")
	}

	gotComposed := NormalizeName(composed)
	gotDecomposed := NormalizeName(decomposed)
	if gotComposed != gotDecomposed {
		t.Errorf("NormalizeName(%q) = %q, NormalizeName(%q) = %q; want equal",
			composed, gotComposed, decomposed, gotDecomposed)
	}
	if gotComposed != composed {
		t.Errorf("NormalizeName(%q) = %q, want NFC composed form %q", composed, gotComposed, composed)
	}
	if gotComposed != norm.NFC.String(composed) {
		t.Errorf("NormalizeName result is not NFC: %q", gotComposed)
	}
	if gotComposed == "sesion" {
		t.Error("accents must be kept, not stripped")
	}
}

func entityTime() time.Time {
	return time.Date(2026, 1, 2, 3, 4, 5, 123456789, time.UTC)
}

func TestNewEntityBuildsNormalizedValue(t *testing.T) {
	e, err := NewEntity("  Motor  SQL ", "component", ScopeProject, "project-1", entityTime())
	if err != nil {
		t.Fatalf("NewEntity() = %v, want nil", err)
	}
	if e.Name() != "Motor  SQL" {
		t.Errorf("Name() = %q, want trimmed original", e.Name())
	}
	if e.NormalizedName() != "motor sql" {
		t.Errorf("NormalizedName() = %q, want %q", e.NormalizedName(), "motor sql")
	}
	if e.Kind() != "component" {
		t.Errorf("Kind() = %q, want %q", e.Kind(), "component")
	}
	if e.Scope() != ScopeProject {
		t.Errorf("Scope() = %q, want %q", e.Scope(), ScopeProject)
	}
	if e.ProjectID() != "project-1" {
		t.Errorf("ProjectID() = %q, want %q", e.ProjectID(), "project-1")
	}
	if !e.CreatedAt().Equal(entityTime()) {
		t.Errorf("CreatedAt() = %s, want %s", e.CreatedAt(), entityTime())
	}

	global, err := NewEntity("Redis", "component", ScopeGlobal, "", entityTime())
	if err != nil {
		t.Fatalf("NewEntity(global) = %v, want nil", err)
	}
	if global.Scope() != ScopeGlobal {
		t.Errorf("Scope() = %q, want %q", global.Scope(), ScopeGlobal)
	}
	if global.ProjectID() != "" {
		t.Errorf("global ProjectID() = %q, want empty", global.ProjectID())
	}
}

// The creation instant is normalised to UTC, so two callers in different
// zones who name the same instant build the same value.
func TestNewEntityCreationInstantIsUTC(t *testing.T) {
	zone := time.FixedZone("offset", 3600)
	inZone := time.Date(2026, 1, 2, 4, 4, 5, 123456789, zone)
	e, err := NewEntity("Motor", "component", ScopeGlobal, "", inZone)
	if err != nil {
		t.Fatalf("NewEntity() = %v", err)
	}
	if e.CreatedAt().Location() != time.UTC {
		t.Errorf("CreatedAt() location = %v, want UTC", e.CreatedAt().Location())
	}
	if !e.CreatedAt().Equal(inZone) {
		t.Errorf("CreatedAt() = %s, want the same instant %s", e.CreatedAt(), inZone)
	}
}

func TestNewEntityRejectsMissingParts(t *testing.T) {
	at := entityTime()
	cases := []struct {
		name      string
		entity    string
		kind      string
		scope     Scope
		projectID ID
		createdAt time.Time
		wantField string
	}{
		{"empty name", "", "component", ScopeProject, "project-1", at, "name"},
		{"whitespace-only name", "  \t", "component", ScopeProject, "project-1", at, "name"},
		{"empty kind", "Redis", "", ScopeProject, "project-1", at, "kind"},
		{"whitespace-only kind", "Redis", "  ", ScopeProject, "project-1", at, "kind"},
		{"unknown scope", "Redis", "component", Scope("local"), "project-1", at, "scope"},
		{"empty scope", "Redis", "component", Scope(""), "project-1", at, "scope"},
		{"project scope without project", "Redis", "component", ScopeProject, "", at, "project_id"},
		{"project scope with blank project", "Redis", "component", ScopeProject, "  ", at, "project_id"},
		{"global scope with project", "Redis", "component", ScopeGlobal, "project-1", at, "project_id"},
		{"zero created_at", "Redis", "component", ScopeGlobal, "", time.Time{}, "created_at"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			_, err := NewEntity(tc.entity, tc.kind, tc.scope, tc.projectID, tc.createdAt)
			validateInvalidInput(t, err, tc.wantField)
		})
	}
}

func TestZeroEntityIsRecognisableAndRefused(t *testing.T) {
	var zero Entity
	if !zero.IsZero() {
		t.Error("zero Entity not recognised as zero")
	}
	if err := zero.Validate(); !IsCode(err, CodeInvalidInput) {
		t.Errorf("zero.Validate() = %v, want invalid_input", err)
	}
	valid := mustEntity(t, "Motor", "component", ScopeProject)
	if valid.IsZero() {
		t.Error("valid Entity reported as zero")
	}
	if err := valid.Validate(); err != nil {
		t.Errorf("valid.Validate() = %v, want nil", err)
	}
}

// Validate re-checks the project and creation instant invariants for a value
// that did not come from NewEntity.
func TestEntityValidateRechecksProjectAndCreatedAt(t *testing.T) {
	valid := mustEntity(t, "Motor", "component", ScopeProject)
	cases := []struct {
		name      string
		mutate    func(*Entity)
		wantField string
	}{
		{"project scope without project", func(e *Entity) { e.projectID = "" }, "project_id"},
		{"global scope with project", func(e *Entity) {
			e.scope = ScopeGlobal
			e.projectID = "project-1"
		}, "project_id"},
		{"zero created_at", func(e *Entity) { e.createdAt = time.Time{} }, "created_at"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			bad := valid
			tc.mutate(&bad)
			validateInvalidInput(t, bad.Validate(), tc.wantField)
		})
	}
}

func TestEntityWithIDReturnsCopy(t *testing.T) {
	e := mustEntity(t, "Motor", "component", ScopeProject)
	withID := e.WithID("entity-1")
	if withID.ID() != "entity-1" {
		t.Errorf("ID() = %q, want %q", withID.ID(), "entity-1")
	}
	if e.ID() != "" {
		t.Errorf("original ID() = %q, want empty; WithID must not mutate the original", e.ID())
	}
}

func mustEntity(t *testing.T, name, kind string, scope Scope) Entity {
	t.Helper()
	var projectID ID
	if scope == ScopeProject {
		projectID = "project-1"
	}
	e, err := NewEntity(name, kind, scope, projectID, entityTime())
	if err != nil {
		t.Fatalf("NewEntity(%q, %q, %q) = %v", name, kind, scope, err)
	}
	return e
}
