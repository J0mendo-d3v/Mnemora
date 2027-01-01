package app

import (
	"bytes"
	"os"
	"path/filepath"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// fileExcerptSave builds a verified_fact save carrying one file_excerpt.
func fileExcerptSave(key, content, folder string, input EvidenceInput) SaveRequest {
	req := completeSave(key, content, folder)
	req.EpistemicStatus = domain.EpistemicVerifiedFact
	req.Evidence = []EvidenceInput{input}
	return req
}

// S3, authority: a symlink inside the memory's folder that points to a file
// outside it is never verifiable, so a file_excerpt cannot be used as a
// confirmation oracle about a file outside the folder, even with the exact
// fingerprint and a literal excerpt of that outside file.
func TestE3EvidenceFileExcerptSymlinkEscapeDoesNotVerify(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	outsideDir := h.folder(t, "outside")
	outside := filepath.Join(outsideDir, "private.txt")
	if err := os.WriteFile(outside, []byte("outside body line\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	escape := filepath.Join(folder, "escape.txt")
	if err := os.Symlink(outside, escape); err != nil {
		t.Fatal(err)
	}

	req := fileExcerptSave("symlink-escape", "El archivo privado contiene una linea.",
		folder, fileExcerptEvidence("escape.txt", "abc123", "outside body line", evidenceFingerprint(t, outside)))
	res, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if res.EpistemicStatus != domain.EpistemicObservation || !res.EpistemicStatusLowered {
		t.Errorf("epistemic = %q lowered %v, want observation and lowered: a symlink outside the folder must not verify",
			res.EpistemicStatus, res.EpistemicStatusLowered)
	}
	got := h.get(t, res.MemoryID)
	if got.EpistemicStatus != domain.EpistemicObservation {
		t.Errorf("get EpistemicStatus = %q, want observation", got.EpistemicStatus)
	}
}

// S3: a symlink that stays inside the memory's folder is accepted: its
// resolved target is inside the folder and matches the fingerprint and excerpt.
func TestE3EvidenceFileExcerptSymlinkInsideFolderVerifies(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	doc := filepath.Join(folder, "doc.txt")
	if err := os.WriteFile(doc, []byte("func f() {}\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	alias := filepath.Join(folder, "alias.txt")
	if err := os.Symlink("doc.txt", alias); err != nil {
		t.Fatal(err)
	}

	req := fileExcerptSave("symlink-inside", "La funcion f existe.",
		folder, fileExcerptEvidence("alias.txt", "abc123", "func f() {}", evidenceFingerprint(t, doc)))
	res, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if res.EpistemicStatus != domain.EpistemicVerifiedFact || res.EpistemicStatusLowered {
		t.Errorf("epistemic = %q lowered %v, want verified_fact and not lowered for a symlink inside the folder",
			res.EpistemicStatus, res.EpistemicStatusLowered)
	}
	if got := h.get(t, res.MemoryID); got.EpistemicStatus != domain.EpistemicVerifiedFact {
		t.Errorf("get EpistemicStatus = %q, want verified_fact", got.EpistemicStatus)
	}
}

// S3: a path with `..` escaping the memory's folder and an absolute path
// outside it are never verifiable.
func TestE3EvidenceFileExcerptPathOutsideFolderDoesNotVerify(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	outsideDir := h.folder(t, "outside")
	outside := filepath.Join(outsideDir, "private.txt")
	if err := os.WriteFile(outside, []byte("outside body line\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	fingerprint := evidenceFingerprint(t, outside)

	cases := []struct {
		name string
		path string
	}{
		{"parent traversal", filepath.Join("..", "outside", "private.txt")},
		{"absolute outside", outside},
	}
	for i, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			content := "El archivo privado contiene una linea " + string(rune('a'+i)) + "."
			req := fileExcerptSave("outside-"+tc.name, content,
				folder, fileExcerptEvidence(tc.path, "abc123", "outside body line", fingerprint))
			res, err := h.agentSave(t, req)
			if err != nil {
				t.Fatalf("Save = %v", err)
			}
			if res.EpistemicStatus != domain.EpistemicObservation || !res.EpistemicStatusLowered {
				t.Errorf("epistemic = %q lowered %v, want observation and lowered for %q",
					res.EpistemicStatus, res.EpistemicStatusLowered, tc.path)
			}
		})
	}
}

// S3, denial of service: a file larger than the documented evidence size
// limit is never verifiable, and a file at the limit is; a refused file is
// "not verifiable", never an error that fails the save.
func TestE3EvidenceFileExcerptSizeLimit(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")

	writeSized := func(name string, size int64) string {
		path := filepath.Join(folder, name)
		f, err := os.Create(path)
		if err != nil {
			t.Fatalf("create %s: %v", path, err)
		}
		if _, err := f.Write(bytes.Repeat([]byte("a"), int(size))); err != nil {
			f.Close()
			t.Fatalf("write %s: %v", path, err)
		}
		if err := f.Close(); err != nil {
			t.Fatalf("close %s: %v", path, err)
		}
		return path
	}

	t.Run("at the limit verifies", func(t *testing.T) {
		path := writeSized("at-limit.txt", evidenceMaxFileBytes)
		req := fileExcerptSave("size-ok", "El archivo llega justo al limite.", folder,
			fileExcerptEvidence("at-limit.txt", "abc123", "a", evidenceFingerprint(t, path)))
		res, err := h.agentSave(t, req)
		if err != nil {
			t.Fatalf("Save = %v", err)
		}
		if res.EpistemicStatus != domain.EpistemicVerifiedFact || res.EpistemicStatusLowered {
			t.Errorf("epistemic = %q lowered %v, want verified_fact and not lowered at the limit",
				res.EpistemicStatus, res.EpistemicStatusLowered)
		}
	})

	t.Run("over the limit does not verify", func(t *testing.T) {
		path := writeSized("over-limit.txt", evidenceMaxFileBytes+1)
		req := fileExcerptSave("size-over", "El archivo supera el limite.", folder,
			fileExcerptEvidence("over-limit.txt", "abc123", "a", evidenceFingerprint(t, path)))
		res, err := h.agentSave(t, req)
		if err != nil {
			t.Fatalf("Save = %v, want a stored memory with the evidence not verifiable", err)
		}
		if res.EpistemicStatus != domain.EpistemicObservation || !res.EpistemicStatusLowered {
			t.Errorf("epistemic = %q lowered %v, want observation and lowered over the limit",
				res.EpistemicStatus, res.EpistemicStatusLowered)
		}
		got := h.get(t, res.MemoryID)
		if len(got.Evidence) != 1 || got.EpistemicStatus != domain.EpistemicObservation {
			t.Errorf("get = epistemic %q evidence %d, want observation with the evidence stored", got.EpistemicStatus, len(got.Evidence))
		}
	})
}
