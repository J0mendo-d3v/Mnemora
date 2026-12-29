package domain

import (
	"testing"
)

// §11 content normalisation: trim ends, collapse repeated whitespace,
// lowercase and Unicode NFC. Accents are kept, so two spellings of "sesión"
// stay the same word while "sesion" is a different content.
func TestNormalizeContent(t *testing.T) {
	cases := []struct {
		name string
		in   string
		want string
	}{
		{"trims and lowercases", "  El Motor usa SQLite  ", "el motor usa sqlite"},
		{"collapses repeated whitespace", "El  Motor\tusa\n\nSQLite", "el motor usa sqlite"},
		{"keeps accents", "La Sesión Expira", "la sesión expira"},
		{"empty stays empty", "", ""},
		{"whitespace only becomes empty", " \t\n ", ""},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := NormalizeContent(tc.in); got != tc.want {
				t.Errorf("NormalizeContent(%q) = %q, want %q", tc.in, got, tc.want)
			}
		})
	}
}

// Composed and decomposed forms of the same content must normalise to the
// same value, otherwise two typings of "sesión" would not be exact duplicates.
func TestNormalizeContentAppliesUnicodeNFC(t *testing.T) {
	composed := "sesi\u00f3n"
	decomposed := "sesio\u0301n"
	if composed == decomposed {
		t.Fatal("test inputs must differ before normalisation")
	}
	gotComposed := NormalizeContent(composed)
	gotDecomposed := NormalizeContent(decomposed)
	if gotComposed != gotDecomposed {
		t.Errorf("NormalizeContent(%q) = %q, NormalizeContent(%q) = %q; want equal",
			composed, gotComposed, decomposed, gotDecomposed)
	}
	if gotComposed != composed {
		t.Errorf("NormalizeContent(%q) = %q, want NFC composed form %q", composed, gotComposed, composed)
	}
}

// §11.1 topic_key normalisation: lowercase, accents removed, hyphen and slash
// act as separators. T118: "Base de Datos / Motor" and "base-de-datos/motor"
// normalise to the same key.
func TestNormalizeTopicKey(t *testing.T) {
	cases := []struct {
		name string
		in   string
		want string
	}{
		{"T118 spaces around slash", "Base de Datos / Motor", "base-de-datos/motor"},
		{"T118 already normalised", "base-de-datos/motor", "base-de-datos/motor"},
		{"lowercases", "MOTOR/SQLITE", "motor/sqlite"},
		{"removes accents", "Configuración / Inicial", "configuracion/inicial"},
		{"trims ends", "  base-de-datos/motor  ", "base-de-datos/motor"},
		{"collapses repeated separators", "base  -  de // datos", "base-de/datos"},
		{"hyphen and slash are separators", "base/de-datos", "base/de-datos"},
		{"empty stays empty", "", ""},
		{"whitespace only becomes empty", " \t\n ", ""},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			got := NormalizeTopicKey(tc.in)
			if got != tc.want {
				t.Errorf("NormalizeTopicKey(%q) = %q, want %q", tc.in, got, tc.want)
			}
			if again := NormalizeTopicKey(got); again != got {
				t.Errorf("NormalizeTopicKey is not idempotent: %q -> %q", got, again)
			}
		})
	}
}

func TestNewVersionNormalizesTopicKey(t *testing.T) {
	v := validVersion(func(in *VersionInput) {
		in.TopicKey = "Base de Datos / Motor"
	})
	if got := v.TopicKey(); got != "base-de-datos/motor" {
		t.Errorf("TopicKey = %q, want the normalised key base-de-datos/motor", got)
	}
}

func TestNewVersionWithoutTopicKeyHasNone(t *testing.T) {
	v := validVersion(func(in *VersionInput) {
		in.TopicKey = "   "
	})
	if got := v.TopicKey(); got != "" {
		t.Errorf("TopicKey = %q, want empty for an absent topic key", got)
	}
}
