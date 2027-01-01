package terminal_test

import (
	"fmt"
	"go/ast"
	"go/parser"
	"go/token"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/adapter/terminal"
)

// errorCodesFromSource parses one Go source text and collects every constant
// declared with type Code. It is deliberately strict: a Code constant whose
// value is not a string literal, or a grouped const spec that inherits the
// Code type, is either collected or reported as an error, never silently
// skipped, so the coverage guard cannot pass while a new stable error code has
// no text.
func errorCodesFromSource(name, src string) (map[string]bool, error) {
	fset := token.NewFileSet()
	file, err := parser.ParseFile(fset, name, src, 0)
	if err != nil {
		return nil, fmt.Errorf("parse %s: %w", name, err)
	}
	codes := map[string]bool{}
	var scanErr error
	ast.Inspect(file, func(node ast.Node) bool {
		if scanErr != nil {
			return false
		}
		decl, ok := node.(*ast.GenDecl)
		if !ok || decl.Tok != token.CONST {
			return true
		}
		inheritedType := ""
		var inheritedValues []ast.Expr
		for _, spec := range decl.Specs {
			vs, ok := spec.(*ast.ValueSpec)
			if !ok {
				continue
			}
			typeName := ""
			switch {
			case vs.Type != nil:
				ident, ok := vs.Type.(*ast.Ident)
				if !ok {
					scanErr = fmt.Errorf("%s: constant %v has a non-identifier type", name, vs.Names)
					return false
				}
				typeName = ident.Name
				inheritedType = typeName
				inheritedValues = vs.Values
			case len(vs.Values) == 0:
				// Grouped const spec that repeats the previous type and values.
				typeName = inheritedType
			default:
				inheritedType = ""
				inheritedValues = nil
			}
			if typeName != "Code" {
				continue
			}
			values := vs.Values
			if len(values) == 0 {
				values = inheritedValues
			}
			if len(values) != len(vs.Names) {
				scanErr = fmt.Errorf("%s: Code constant %v has %d values for %d names", name, vs.Names, len(values), len(vs.Names))
				return false
			}
			for i, ident := range vs.Names {
				lit, ok := values[i].(*ast.BasicLit)
				if !ok || lit.Kind != token.STRING {
					scanErr = fmt.Errorf("%s: Code constant %s is not a string literal", name, ident.Name)
					return false
				}
				value, err := strconv.Unquote(lit.Value)
				if err != nil {
					scanErr = fmt.Errorf("%s: unquote %s: %w", name, lit.Value, err)
					return false
				}
				codes[value] = true
			}
		}
		return true
	})
	if scanErr != nil {
		return nil, scanErr
	}
	return codes, nil
}

// domainErrorCodes reads every domain.Code constant declared in
// internal/domain so a new stable error code cannot ship without a text in
// both languages.
func domainErrorCodes(t *testing.T) map[string]bool {
	t.Helper()
	dir := filepath.Join("..", "..", "domain")
	entries, err := filepath.Glob(filepath.Join(dir, "*.go"))
	if err != nil {
		t.Fatalf("glob: %v", err)
	}
	codes := map[string]bool{}
	for _, path := range entries {
		if strings.HasSuffix(path, "_test.go") {
			continue
		}
		src, err := os.ReadFile(path)
		if err != nil {
			t.Fatalf("read %s: %v", path, err)
		}
		found, err := errorCodesFromSource(path, string(src))
		if err != nil {
			t.Fatalf("scan %s: %v", path, err)
		}
		for code := range found {
			codes[code] = true
		}
	}
	if len(codes) == 0 {
		t.Fatal("no domain.Code constants found")
	}
	return codes
}

// TestErrorCodesGuardDoesNotSilentlySkipCodeConstants covers the review
// warning R2-001: a Code constant whose value is not a string literal fails
// the scan instead of being skipped, a spec that repeats the preceding Code
// expression list is collected, and a multi-name spec is handled.
func TestErrorCodesGuardDoesNotSilentlySkipCodeConstants(t *testing.T) {
	codes, err := errorCodesFromSource("grouped.go", `package domain

const (
	CodeAlpha Code = "alpha"
	CodeBeta
)
`)
	if err != nil {
		t.Fatalf("scan grouped const block: %v", err)
	}
	if !codes["alpha"] {
		t.Errorf("grouped const block: missing code %q in %v", "alpha", codes)
	}

	if _, err := errorCodesFromSource("nonliteral.go", `package domain

const CodeBad Code = someConstant
`); err == nil {
		t.Error("a Code constant whose value is not a string literal was silently skipped")
	}
	if _, err := errorCodesFromSource("multi.go", `package domain

const A, B Code = "a", "b"
`); err != nil {
		t.Errorf("multi-name Code spec rejected: %v", err)
	}
}

// catalogueCategory is one group of interface codes with its text function,
// kept as a named type so the known-code tables are built in one place.
type catalogueCategory struct {
	label string
	text  func(terminal.Language, string) string
	codes map[string]bool
}

// categories lists the code groups of the data model in §3
// (odd/tasks/e3-authority.md S1), keyed by their string codes. The catalogue
// keys them by string so it does not depend on the domain type definitions.
var categories = []struct {
	label string
	text  func(terminal.Language, string) string
	codes []string
}{
	{
		label: "case kind",
		text:  terminal.CaseKindText,
		codes: []string{"approval", "contradiction", "mechanical", "succession"},
	},
	{
		label: "cause code",
		text:  terminal.CauseCodeText,
		codes: []string{
			"duplicate", "broken_reference", "entity_missing", "incomplete_memory",
			"unconfirmed_decision", "confirmed_decision_change", "global_scope",
			"voluntary_proposal", "deletion_succession", "contradiction",
		},
	},
	{
		label: "resolution",
		text:  terminal.ResolutionText,
		codes: []string{
			"cause_gone", "memory_deleted",
			"approved", "rejected",
			"dissolved", "replaced", "corrected",
		},
	},
	{
		label: "confirmation action",
		text:  terminal.ConfirmationText,
		codes: []string{
			"approve_decision", "approve_memory", "approve_change",
			"confirm_global", "confirm_project_link", "delete", "resolve",
		},
	},
	{
		label: "confirmation state",
		text:  terminal.ConfirmationText,
		codes: []string{"not_applicable", "pending", "confirmed", "declined"},
	},
	{
		label: "proposal state",
		text:  terminal.ProposalStateText,
		codes: []string{"none", "pending_approval", "approved", "rejected"},
	},
}

var languages = []terminal.Language{terminal.Spanish, terminal.English}

const unknownCode = "un_codigo_desconocido_xyz"

// Every error code that exists in internal/domain has a text in both languages.
func TestCatalogueCoversDomainErrorCodes(t *testing.T) {
	for code := range domainErrorCodes(t) {
		for _, lang := range languages {
			text := terminal.ErrorText(lang, code)
			if strings.TrimSpace(text) == "" {
				t.Errorf("ErrorText(%s, %q) is empty", lang, code)
			}
			if text == terminal.ErrorText(lang, unknownCode) {
				t.Errorf("ErrorText(%s, %q) fell back to the generic text", lang, code)
			}
		}
	}
}

// Every code listed in S1 (odd/tasks/e3-authority.md, the data model of §3)
// has a text in both languages, and it is not the generic fallback.
func TestCatalogueCoversListedCodes(t *testing.T) {
	for _, cat := range categories {
		for _, code := range cat.codes {
			for _, lang := range languages {
				got := cat.text(lang, code)
				if strings.TrimSpace(got) == "" {
					t.Errorf("%s %s text for %q is empty", lang, cat.label, code)
				}
				if got == cat.text(lang, unknownCode) {
					t.Errorf("%s %s text for %q fell back to the generic text", lang, cat.label, code)
				}
			}
		}
	}
}

// knownCatalogue returns every code group with its text function and code set,
// including the domain error codes. The tables share one named type so their
// fields are declared once.
func knownCatalogue(t *testing.T) []catalogueCategory {
	t.Helper()
	known := make([]catalogueCategory, 0, len(categories)+1)
	for _, cat := range categories {
		known = append(known, catalogueCategory{cat.label, cat.text, boolSet(cat.codes)})
	}
	known = append(known, catalogueCategory{"error", terminal.ErrorText, domainErrorCodes(t)})
	return known
}

// A language that lacks a key must not silently borrow the other language:
// Spanish and English must differ for every known code.
func TestSpanishAndEnglishDifferForEveryKnownCode(t *testing.T) {
	for _, k := range knownCatalogue(t) {
		for code := range k.codes {
			es := k.text(terminal.Spanish, code)
			en := k.text(terminal.English, code)
			if es == en {
				t.Errorf("%s %q has the same text in both languages: %q", k.label, code, es)
			}
		}
	}
}

func boolSet(values []string) map[string]bool {
	set := make(map[string]bool, len(values))
	for _, v := range values {
		set[v] = true
	}
	return set
}

func TestUnknownCodeYieldsSafeGenericTextIncludingNeutralizedCode(t *testing.T) {
	unknown := "bad\x1b[31m\ncode"
	for _, lang := range languages {
		funcs := []struct {
			name string
			f    func(terminal.Language, string) string
		}{
			{"error", terminal.ErrorText},
			{"case_kind", terminal.CaseKindText},
			{"cause", terminal.CauseCodeText},
			{"resolution", terminal.ResolutionText},
			{"confirmation", terminal.ConfirmationText},
			{"proposal", terminal.ProposalStateText},
		}
		for _, fn := range funcs {
			got := fn.f(lang, unknown)
			if strings.TrimSpace(got) == "" {
				t.Errorf("%s %s text for an unknown code is empty", lang, fn.name)
			}
			assertSafe(t, got)
			if !strings.Contains(got, terminal.Neutralize(unknown)) {
				t.Errorf("%s %s text %q does not include the neutralized code %q",
					lang, fn.name, got, terminal.Neutralize(unknown))
			}
		}
	}
}

func TestUnknownLanguageFallsBackToSpanishText(t *testing.T) {
	code := "version_conflict"
	if got := terminal.ErrorText(terminal.Language("fr"), code); got != terminal.ErrorText(terminal.Spanish, code) {
		t.Errorf("ErrorText(fr) = %q, want the Spanish text", got)
	}
}

// T142 (test row in odd/tasks/e3-authority.md S7, from §15 of the
// specification): the core returns codes only; the catalogue turns a code into
// Spanish or English prose, never the code itself.
func TestErrorTextTranslatesCodeToProse(t *testing.T) {
	cases := []struct {
		lang terminal.Language
		code string
		want string
	}{
		{terminal.Spanish, "version_conflict", "La versión indicada no coincide con la versión vigente."},
		{terminal.English, "version_conflict", "The given version does not match the current version."},
	}
	for _, tc := range cases {
		if got := terminal.ErrorText(tc.lang, tc.code); got != tc.want {
			t.Errorf("ErrorText(%s, %q) = %q, want %q", tc.lang, tc.code, got, tc.want)
		}
	}
	for code := range domainErrorCodes(t) {
		for _, lang := range languages {
			got := terminal.ErrorText(lang, code)
			if strings.Contains(got, code) {
				t.Errorf("ErrorText(%s, %q) = %q leaks the raw code", lang, code, got)
			}
			assertSafe(t, got)
		}
	}
}

// Spanish texts are neutral and professional: no exclamation marks.
func TestSpanishTextsAreNeutralAndProfessional(t *testing.T) {
	check := func(label, code, got string) {
		if strings.ContainsAny(got, "!¡") {
			t.Errorf("Spanish %s text for %q is not neutral: %q", label, code, got)
		}
		assertSafe(t, got)
	}
	for code := range domainErrorCodes(t) {
		check("error", code, terminal.ErrorText(terminal.Spanish, code))
	}
	for _, cat := range categories {
		for _, code := range cat.codes {
			check(cat.label, code, cat.text(terminal.Spanish, code))
		}
	}
}
