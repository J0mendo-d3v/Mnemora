//go:build unix

package app

import (
	"path/filepath"
	"syscall"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// S2, §9, T196: a named pipe is not a regular file, so a code_state path
// naming one gives invalid_input on file_path without blocking; the timeout
// turns a hang into a failing test.
func TestCodeStateFIFOPathIsRejectedWithoutBlocking(t *testing.T) {
	worktree := t.TempDir()
	if err := syscall.Mkfifo(filepath.Join(worktree, "pipe"), 0o600); err != nil {
		t.Fatalf("mkfifo: %v", err)
	}

	type outcome struct {
		files []CodeStateFile
		err   error
	}
	done := make(chan outcome, 1)
	go func() {
		files, err := codeStateDeps().computeCodeState(worktree, []CodeStateInput{{FilePath: "pipe"}})
		done <- outcome{files, err}
	}()

	select {
	case got := <-done:
		if got.files != nil {
			t.Errorf("computeCodeState = %+v, want nothing", got.files)
		}
		requireCode(t, got.err, domain.CodeInvalidInput, "file_path")
	case <-time.After(10 * time.Second):
		t.Fatal("computeCodeState with a FIFO did not return within 10s: it blocked")
	}
}
