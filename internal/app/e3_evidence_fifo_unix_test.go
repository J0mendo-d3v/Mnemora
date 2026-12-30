//go:build unix

package app

import (
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// S3, denial of service: a named pipe (FIFO) inside the memory's folder is not
// a regular file, so a file_excerpt pointing at it is not verifiable and the
// save returns promptly instead of blocking while it holds the write
// transaction. The timeout turns a hang into a failing test.
func TestE3EvidenceFileExcerptFIFODoesNotVerifyAndReturnsPromptly(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	fifo := filepath.Join(folder, "pipe")
	if err := syscall.Mkfifo(fifo, 0o600); err != nil {
		t.Fatalf("mkfifo %s: %v", fifo, err)
	}

	req := fileExcerptSave("fifo", "El motor de base de datos es SQLite.", folder,
		fileExcerptEvidence("pipe", "abc123", "anything", strings.Repeat("0", 64)))

	type outcome struct {
		res SaveResult
		err error
	}
	done := make(chan outcome, 1)
	go func() {
		res, err := h.agentSave(t, req)
		done <- outcome{res: res, err: err}
	}()

	select {
	case got := <-done:
		if got.err != nil {
			t.Fatalf("Save = %v, want a stored memory with the evidence not verifiable", got.err)
		}
		if got.res.EpistemicStatus != domain.EpistemicObservation || !got.res.EpistemicStatusLowered {
			t.Errorf("epistemic = %q lowered %v, want observation and lowered for a FIFO",
				got.res.EpistemicStatus, got.res.EpistemicStatusLowered)
		}
		after := h.get(t, got.res.MemoryID)
		if len(after.Evidence) != 1 || after.EpistemicStatus != domain.EpistemicObservation {
			t.Errorf("get = epistemic %q evidence %d, want observation with the evidence stored",
				after.EpistemicStatus, len(after.Evidence))
		}
	case <-time.After(10 * time.Second):
		t.Fatal("save with a FIFO evidence file did not return within 10s: it blocked while holding the write transaction")
	}
}

// R1-002, R3-007: containment uses the opened descriptor's own path (through
// /proc/self/fd/N), not the pathname; the concurrent swap is covered by that
// design. This unit test checks the function with an outside descriptor handed
// an opened path that looks inside base.
func TestE3EvidenceDescriptorWithinBaseUsesDescriptorPath(t *testing.T) {
	h := newT5(t)
	base, outsideDir := h.folder(t, "notes"), h.folder(t, "outside")
	inside, outside := filepath.Join(base, "doc.txt"), filepath.Join(outsideDir, "doc.txt")
	for _, p := range []string{inside, outside} {
		if err := os.WriteFile(p, []byte(p+"\n"), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	in, err := os.Open(inside)
	if err != nil {
		t.Fatal(err)
	}
	defer in.Close()
	out, err := os.Open(outside)
	if err != nil {
		t.Fatal(err)
	}
	defer out.Close()
	if _, err := os.Readlink("/proc/self/fd/" + strconv.Itoa(int(in.Fd()))); err != nil {
		t.Skip("/proc/self/fd is not available on this platform")
	}
	if !descriptorWithinBase(in, base, inside) {
		t.Error("descriptorWithinBase(inside descriptor) = false, want true")
	}
	if descriptorWithinBase(out, base, inside) {
		t.Error("descriptorWithinBase(outside descriptor, path inside) = true, want false")
	}
}
