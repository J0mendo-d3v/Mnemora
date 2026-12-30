package terminal_test

import (
	"go/ast"
	"go/parser"
	"go/token"
	"path/filepath"
	"strconv"
	"strings"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/adapter/terminal"
)

// domainErrorCodes reads every domain.Code constant declared in
// internal/domain so a new stable error code cannot ship without a text in
// both languages.
func domainErrorCodes(t *testing.T) map[string]bool {
	t.Helper()
	dir := filepath.Join("..", "..", "domain")
	fset := token.NewFileSet()
	entries, err := filepath.Glob(filepath.Join(dir, "*.go"))
	if err != nil {
		t.Fatalf("glob: %v", err)
	}
	codes := map[string]bool{}
	for _, path := range entries {
		if strings.HasSuffix(path, "_test.go") {
			continue
		}
		file, err := parser.ParseFile(fset, path, nil, 0)
		if err != nil {
			t.Fatalf("parse %s: %v", path, err)
		}
		ast.Inspect(file, func(n ast.Node) bool {
			decl, ok := n.(*ast.GenDecl)
			if !ok || decl.Tok != token.CONST {
				return true
			}
			for _, spec := range decl.Specs {
				vs, ok := spec.(*ast.ValueSpec)
				if !ok {
					continue
				}
				ident, ok := vs.Type.(*ast.Ident)
				if !ok || ident.Name != "Code" {
					continue
				}
				for i := range vs.Names {
					if i >= len(vs.Values) {
						continue
					}
					lit, ok := vs.Values[i].(*ast.BasicLit)
					if !ok || lit.Kind != token.STRING {
						continue
					}
					value, err := strconv.Unquote(lit.Value)
					if err != nil {
						t.Fatalf("unquote %s: %v", lit.Value, err)
					}
					codes[value] = true
				}
			}
			return true
		})
	}
	if len(codes) == 0 {
		t.Fatal("no domain.Code constants found")
	}
	return codes
}

// The case kinds, cause codes, resolutions, confirmation actions and
// confirmation/proposal states of S1, keyed by their string codes. The case
// types are added by another task; the catalogue keys them by string so it
// does not depend on those definitions existing yet.
var categories = []struct {
	name  string
	label string
	text  func(terminal.Language, string) string
	codes []string
}{
	{
		name:  "case_kind",
		label: "case kind",
		text:  terminal.CaseKindText,
		codes: []string{"approval", "contradiction", "mechanical", "succession"},
	},
	{
		name:  "cause_code",
		label: "cause code",
		text:  terminal.CauseCodeText,
		codes: []string{
			"duplicate", "broken_reference", "entity_missing", "incomplete_memory",
			"unconfirmed_decision", "confirmed_decision_change", "global_scope",
			"voluntary_proposal", "deletion_succession", "contradiction",
		},
	},
	{
		name:  "resolution",
		label: "resolution",
		text:  terminal.ResolutionText,
		codes: []string{
			"cause_gone", "memory_deleted",
			"approved", "rejected",
			"dissolved", "replaced", "corrected",
		},
	},
	{
		name:  "confirmation",
		label: "confirmation action",
		text:  terminal.ConfirmationText,
		codes: []string{
			"approve_decision", "approve_memory", "approve_change",
			"confirm_global", "confirm_project_link", "delete", "resolve",
		},
	},
	{
		name:  "confirmation_state",
		label: "confirmation state",
		text:  terminal.ConfirmationText,
		codes: []string{"not_applicable", "pending", "confirmed", "declined"},
	},
	{
		name:  "proposal_state",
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

// Every code listed in S1 has a text in both languages, and it is not the
// generic fallback.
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

// A language that lacks a key must not silently borrow the other language:
// Spanish and English must differ for every known code.
func TestSpanishAndEnglishDifferForEveryKnownCode(t *testing.T) {
	known := []struct {
		label string
		text  func(terminal.Language, string) string
		codes map[string]bool
	}{}
	for _, cat := range categories {
		known = append(known, struct {
			label string
			text  func(terminal.Language, string) string
			codes map[string]bool
		}{cat.label, cat.text, boolSet(cat.codes)})
	}
	known = append(known, struct {
		label string
		text  func(terminal.Language, string) string
		codes map[string]bool
	}{"error", terminal.ErrorText, domainErrorCodes(t)})

	for _, k := range known {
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

// T142: the core returns codes only; the catalogue turns a code into Spanish or
// English prose, never the code itself.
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
