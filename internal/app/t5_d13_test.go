package app

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// D13: a path is identity, so it is never stored or compared masked. A secret
// in the resolved path, the common directory or the remote hint makes save
// with that path, status with it and confirm_project_link refuse with
// invalid_input:path and secret_markers in the data, never the value, and
// nothing is written.
func TestT5D13SecretInPathIsRefusedAndNeverMasked(t *testing.T) {
	secretA := fakeSecrets()[port.SecretPassword]
	secretB := "Zzz98765"

	t.Run("two different folders with secrets are not the same project", func(t *testing.T) {
		h := newT5(t)
		first := h.folder(t, "x/password="+secretA+"/app")
		second := h.folder(t, "x/password="+secretB+"/app")

		for i, folder := range []string{first, second} {
			_, err := h.agentSave(t, completeSave("d13-"+string(rune('a'+i)), "El motor es SQLite.", folder))
			requireCode(t, err, domain.CodeInvalidInput, "path")
		}
		assertStoreEmpty(t, h.dbPath)
		assertSecretAbsentFromStore(t, h.dbPath, secretA)
		assertSecretAbsentFromStore(t, h.dbPath, secretB)
	})

	t.Run("save with a path carrying a secret refuses with markers in data", func(t *testing.T) {
		h := newT5(t)
		folder := h.folder(t, "proyecto-password = "+secretA)
		_, err := h.agentSave(t, completeSave("d13-save", "El motor es SQLite.", folder))
		requireCode(t, err, domain.CodeInvalidInput, "path")
		var de *domain.Error
		if !errors.As(err, &de) {
			t.Fatalf("err = %v, want *domain.Error", err)
		}
		markers, ok := de.Data["secret_markers"].([]map[string]string)
		if !ok || len(markers) == 0 {
			t.Fatalf("data[secret_markers] = %#v, want the markers of the refused path", de.Data["secret_markers"])
		}
		if markers[0]["field"] != "path" || markers[0]["kind"] != string(port.SecretPassword) {
			t.Errorf("marker = %+v, want field path and kind password", markers[0])
		}
		assertSecretAbsentFromValue(t, "error", err, secretA)
		assertSecretAbsentFromValue(t, "error data", de.Data, secretA)
		assertStoreEmpty(t, h.dbPath)
		assertSecretAbsentFromStore(t, h.dbPath, secretA)
	})

	t.Run("status and confirm refuse a path carrying a secret", func(t *testing.T) {
		h := newT5(t)
		secretFolder := h.folder(t, "repo-password = "+secretA)
		// A clean project to confirm against, so the refusal is about the
		// path and not about a missing project.
		clean := h.folder(t, "clean")
		cleanRes, err := h.agentSave(t, completeSave("d13-clean", "El motor es SQLite.", clean))
		if err != nil {
			t.Fatalf("Save clean = %v", err)
		}
		before := tableCounts(t, h.dbPath)

		_, err = h.agentStatus(t, StatusRequest{Path: secretFolder})
		requireCode(t, err, domain.CodeInvalidInput, "path")
		assertSecretAbsentFromValue(t, "status error", err, secretA)

		_, err = h.trusted.Status(context.Background(), StatusRequest{
			Actor: personActor(),
			Path:  secretFolder,
			ConfirmProjectLink: &ConfirmProjectLinkRequest{
				Path: secretFolder, MatchToken: "any-token", ProjectID: cleanRes.ProjectID,
			},
			IdempotencyKey: "d13-confirm",
		})
		requireCode(t, err, domain.CodeInvalidInput, "path")
		assertSecretAbsentFromValue(t, "confirm error", err, secretA)

		if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, before) {
			t.Errorf("a refused path wrote: %v -> %v", before, after)
		}
		assertSecretAbsentFromStore(t, h.dbPath, secretA)
	})

	t.Run("secret in the remote hint is refused too", func(t *testing.T) {
		h := newT5(t)
		// The remote hint carries the secret in its path.
		repo := h.repo(t, "repo", "https://github.com/org/password="+secretA+"/app.git")
		before := tableCounts(t, h.dbPath)
		_, err := h.agentSave(t, completeSave("d13-hint", "El motor es SQLite.", repo))
		requireCode(t, err, domain.CodeInvalidInput, "path")
		var de *domain.Error
		if !errors.As(err, &de) {
			t.Fatalf("err = %v, want *domain.Error", err)
		}
		markers, _ := de.Data["secret_markers"].([]map[string]string)
		foundHint := false
		for _, m := range markers {
			if m["field"] == "remote_hint" || m["field"] == "path" {
				foundHint = true
			}
		}
		if !foundHint {
			t.Errorf("data[secret_markers] = %#v, want the field carrying the secret", markers)
		}
		assertSecretAbsentFromValue(t, "error", err, secretA)
		if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, before) {
			t.Errorf("a refused path wrote: %v -> %v", before, after)
		}
		assertSecretAbsentFromStore(t, h.dbPath, secretA)

		// And status refuses the same repository.
		_, err = h.agentStatus(t, StatusRequest{Path: repo})
		requireCode(t, err, domain.CodeInvalidInput, "path")
	})

	t.Run("a secret in a parent folder is refused as part of the resolved path", func(t *testing.T) {
		h := newT5(t)
		parent := h.folder(t, "password="+secretA)
		sub := filepath.Join(parent, "app")
		if err := os.MkdirAll(sub, 0o755); err != nil {
			t.Fatal(err)
		}
		_, err := h.agentSave(t, completeSave("d13-sub", "El motor es SQLite.", sub))
		requireCode(t, err, domain.CodeInvalidInput, "path")
		assertStoreEmpty(t, h.dbPath)
		assertSecretAbsentFromStore(t, h.dbPath, secretA)
	})
}

// T16 and T67 adapted to D13: a secret in source is marked; a secret in a
// project path is refused, and nothing unfiltered reaches the store or an
// error.
func TestT5T67SecretInSourceIsMarkedAndSecretPathIsRefused(t *testing.T) {
	h := newT5(t)
	secret := fakeSecrets()[port.SecretPassword]
	folder := h.folder(t, "notes")
	req := completeSave("t67-source", "El motor de base de datos es SQLite.", folder)
	req.Source = "informe con password = " + secret

	res, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if !containsMarker(res.SecretMarkers, "source", port.SecretPassword) {
		t.Errorf("SecretMarkers = %+v, want source/password", res.SecretMarkers)
	}
	assertSecretAbsentFromValue(t, "SaveResult", res, secret)
	got := h.get(t, res.MemoryID)
	if !strings.Contains(got.Source, "[secret:password]") {
		t.Errorf("get Source = %q, want the typed marker", got.Source)
	}
	assertSecretAbsentFromValue(t, "GetResult", got, secret)
	h.assertNoSecretInHistory(t, res.MemoryID, secret)
	assertSecretAbsentFromStore(t, h.dbPath, secret)

	// The same secret in a project path is refused (D13), on both entry
	// points, and leaves nothing behind.
	before := tableCounts(t, h.dbPath)
	secretFolder := h.folder(t, "proyecto-password = "+secret)
	for _, trusted := range []bool{false, true} {
		bad := completeSave("t67-path-"+map[bool]string{true: "person", false: "agent"}[trusted], "El motor es SQLite.", secretFolder)
		var saveErr error
		if trusted {
			_, saveErr = h.trustedSave(t, bad)
		} else {
			_, saveErr = h.agentSave(t, bad)
		}
		requireCode(t, saveErr, domain.CodeInvalidInput, "path")
		assertSecretAbsentFromValue(t, "error", saveErr, secret)
	}
	if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, before) {
		t.Errorf("a refused path wrote: %v -> %v", before, after)
	}
	assertSecretAbsentFromStore(t, h.dbPath, secret)
}
