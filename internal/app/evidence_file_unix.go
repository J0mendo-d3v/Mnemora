//go:build unix

package app

import (
	"os"
	"syscall"
)

// openEvidenceFile opens the resolved evidence target read-only without
// following a final symlink and without blocking, so a named pipe or device
// inside the memory's folder can never hang a save. The caller checks the
// opened descriptor is a regular file before reading it.
func openEvidenceFile(path string) (*os.File, error) {
	return os.OpenFile(path, os.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
}
