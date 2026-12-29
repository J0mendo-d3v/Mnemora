package domain

import (
	"go/ast"
	"go/parser"
	"go/token"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
)

// The domain is technology-free: only pure standard library packages may be
// imported, and the clock and randomness are injected through ports. This
// test locks the explicit allow list so a new import cannot slip in.
func TestDomainImportsOnlyAllowedPurePackages(t *testing.T) {
	allowed := map[string]bool{
		"errors":                         true,
		"strings":                        true,
		"time":                           true,
		"unicode":                        true,
		"golang.org/x/text/unicode/norm": true,
	}

	files := parseProductionFiles(t, ".")
	for path, file := range files {
		for _, imp := range file.Imports {
			imported, err := strconv.Unquote(imp.Path.Value)
			if err != nil {
				t.Fatalf("%s: unquote import: %v", path, err)
			}
			if !allowed[imported] {
				t.Errorf("%s imports %q outside the allowed list %v", path, imported, allowedKeys(allowed))
			}
		}
		// time.Now would bind the domain to the system clock.
		ast.Inspect(file, func(n ast.Node) bool {
			sel, ok := n.(*ast.SelectorExpr)
			if !ok {
				return true
			}
			ident, ok := sel.X.(*ast.Ident)
			if ok && ident.Name == "time" && sel.Sel.Name == "Now" {
				t.Errorf("%s calls time.Now; the clock must be injected through a port", path)
			}
			return true
		})
	}
}

// Ports may depend only on the standard library and the domain. They never
// import an adapter, so the dependency points inward.
func TestPortImportsNoAdapter(t *testing.T) {
	const domainImport = "github.com/J0mendo-d3v/Mnemora/internal/domain"
	allowedStd := map[string]bool{
		"context":       true,
		"path/filepath": true,
		"strings":       true,
		"time":          true,
	}

	dir := filepath.Join("..", "port")
	files := parseProductionFiles(t, dir)
	if len(files) == 0 {
		t.Fatal("internal/port has no production files to inspect")
	}
	for path, file := range files {
		for _, imp := range file.Imports {
			imported, err := strconv.Unquote(imp.Path.Value)
			if err != nil {
				t.Fatalf("%s: unquote import: %v", path, err)
			}
			if imported == domainImport {
				continue
			}
			if allowed, ok := allowedStd[imported]; ok && allowed {
				continue
			}
			if strings.Contains(imported, "/adapter") || imported == "database/sql" {
				t.Errorf("%s imports adapter package %q", path, imported)
				continue
			}
			t.Errorf("%s imports %q outside the allowed list (stdlib %v or domain)", path, imported, allowedKeys(allowedStd))
		}
	}
}

func parseProductionFiles(t *testing.T, dir string) map[string]*ast.File {
	t.Helper()
	entries, err := os.ReadDir(dir)
	if err != nil {
		t.Fatalf("read %s: %v", dir, err)
	}
	fset := token.NewFileSet()
	out := make(map[string]*ast.File)
	for _, entry := range entries {
		name := entry.Name()
		if entry.IsDir() || !strings.HasSuffix(name, ".go") || strings.HasSuffix(name, "_test.go") {
			continue
		}
		path := filepath.Join(dir, name)
		file, err := parser.ParseFile(fset, path, nil, parser.ImportsOnly)
		if err != nil {
			t.Fatalf("parse %s: %v", path, err)
		}
		out[path] = file
	}
	return out
}

func allowedKeys(m map[string]bool) []string {
	keys := make([]string, 0, len(m))
	for k, v := range m {
		if v {
			keys = append(keys, k)
		}
	}
	return keys
}
