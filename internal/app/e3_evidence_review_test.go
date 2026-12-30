package app

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// R1-001, R3-003: every client text field of evidence is secret-filtered. A
// credential in source_version is stored masked with its marker and never
// echoed; a masked file_path is never read (even when a file with the masked
// name exists) and a masked fingerprint never verifies.
func TestE3EvidenceReviewR1SecretsInEveryEvidenceField(t *testing.T) {
	h := newT5(t)
	folder, secret := h.folder(t, "notes"), fakeSecrets()[port.SecretToken]
	masked := filepath.Join(folder, "token = [secret:token]")
	if err := os.WriteFile(masked, []byte("hello body\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	for name, input := range map[string]EvidenceInput{
		"source_version": {Kind: domain.EvidenceURL, URL: "https://example.invalid/docs", SourceVersion: "version token = " + secret},
		"path":           fileExcerptEvidence("token = "+secret, "abc", "hello body", evidenceFingerprint(t, masked)),
		"fingerprint":    fileExcerptEvidence("doc.txt", "abc", "hello body", "token = "+secret),
	} {
		res, err := h.agentSave(t, fileExcerptSave("r1-"+name, "El archivo contiene la linea hello "+name+".", folder, input))
		if err != nil {
			t.Fatalf("Save %s = %v", name, err)
		}
		got := h.get(t, res.MemoryID)
		if !containsMarker(res.SecretMarkers, "evidence", port.SecretToken) || len(got.Evidence) != 1 ||
			strings.Contains(strings.Join([]string{got.Evidence[0].SourceVersion, got.Evidence[0].FilePath, got.Evidence[0].Fingerprint}, " "), secret) {
			t.Errorf("%s: markers %+v evidence %+v, want evidence/token and the masked field", name, res.SecretMarkers, got.Evidence)
		}
		if name != "source_version" && (res.EpistemicStatus != domain.EpistemicObservation || !res.EpistemicStatusLowered) {
			t.Errorf("%s: epistemic %q lowered %v, want observation lowered", name, res.EpistemicStatus, res.EpistemicStatusLowered)
		}
		assertSecretAbsentFromValue(t, name+" result", []any{res, got}, secret)
		assertSecretAbsentFromStore(t, h.dbPath, secret)
	}
}

// R3-001: an evidence-only update of a verified_fact memory whose stored
// file_excerpt still matches reports verified_fact with lowered=false.
func TestE3EvidenceReviewR3UnchangedUpdateVerifiedFactNotLowered(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	file := filepath.Join(folder, "doc.txt")
	if err := os.WriteFile(file, []byte("func f() {}\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	saved, err := h.agentSave(t, fileExcerptSave("r3", "La funcion f existe.", folder,
		fileExcerptEvidence("doc.txt", "abc", "func f() {}", evidenceFingerprint(t, file))))
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	res, err := h.agentUpdate(t, UpdateRequest{IdempotencyKey: "r3-add", MemoryID: saved.MemoryID,
		ExpectedVersion: 1, Evidence: []EvidenceInput{reportEvidence("extra report")}})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	if !res.UnchangedVersion || res.EpistemicStatus != domain.EpistemicVerifiedFact || res.EpistemicStatusLowered {
		t.Errorf("version %d unchanged %v epistemic %q lowered %v, want verified_fact not lowered",
			res.Version, res.UnchangedVersion, res.EpistemicStatus, res.EpistemicStatusLowered)
	}
}
