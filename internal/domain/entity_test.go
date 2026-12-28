package domain

import (
	"testing"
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

func TestNewEntityBuildsNormalizedValue(t *testing.T) {
	e, err := NewEntity("  Motor  SQL ", "component", ScopeProject)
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

	global, err := NewEntity("Redis", "component", ScopeGlobal)
	if err != nil {
		t.Fatalf("NewEntity(global) = %v, want nil", err)
	}
	if global.Scope() != ScopeGlobal {
		t.Errorf("Scope() = %q, want %q", global.Scope(), ScopeGlobal)
	}
}

func TestNewEntityRejectsMissingParts(t *testing.T) {
	cases := []struct {
		name      string
		entity    string
		kind      string
		scope     Scope
		wantField string
	}{
		{"empty name", "", "component", ScopeProject, "name"},
		{"whitespace-only name", "  \t", "component", ScopeProject, "name"},
		{"empty kind", "Redis", "", ScopeProject, "kind"},
		{"whitespace-only kind", "Redis", "  ", ScopeProject, "kind"},
		{"unknown scope", "Redis", "component", Scope("local"), "scope"},
		{"empty scope", "Redis", "component", Scope(""), "scope"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			_, err := NewEntity(tc.entity, tc.kind, tc.scope)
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
	e, err := NewEntity(name, kind, scope)
	if err != nil {
		t.Fatalf("NewEntity(%q, %q, %q) = %v", name, kind, scope, err)
	}
	return e
}
