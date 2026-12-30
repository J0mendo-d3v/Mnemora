//go:build !unix

package app

import (
	"os"
	"path/filepath"
)

// openEvidenceFile opens the target read-only; descriptor checks refuse a
// non-regular file before reading it.
func openEvidenceFile(path string) (*os.File, error) { return os.OpenFile(path, os.O_RDONLY, 0) }

// descriptorWithinBase re-resolves the opened path, the closest check this
// platform allows; the descriptor checks and single read still apply.
func descriptorWithinBase(_ *os.File, base, openedPath string) bool {
	resolved, err := filepath.EvalSymlinks(openedPath)
	return err == nil && withinEvidenceBase(base, resolved)
}
