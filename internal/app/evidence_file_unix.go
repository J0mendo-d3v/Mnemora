//go:build unix

package app

import (
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
)

// openEvidenceFile opens the target read-only without following a final
// symlink and without blocking, so a pipe or device cannot hang a save.
func openEvidenceFile(path string) (*os.File, error) {
	return os.OpenFile(path, os.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
}

// descriptorWithinBase requires the opened descriptor, not the pathname, to
// resolve inside base: on Linux its path comes from /proc/self/fd/N, so a
// concurrent folder swap cannot redirect the read outside base. Without /proc
// it opens every parent directory with O_DIRECTORY|O_NOFOLLOW.
func descriptorWithinBase(file *os.File, base, openedPath string) bool {
	if link, err := os.Readlink("/proc/self/fd/" + strconv.Itoa(int(file.Fd()))); err == nil {
		if resolved, err := filepath.EvalSymlinks(link); err == nil {
			return withinEvidenceBase(base, resolved)
		}
	}
	rel, err := filepath.Rel(base, openedPath)
	if err != nil || !withinEvidenceBase(base, openedPath) {
		return false
	}
	for _, part := range strings.Split(filepath.Dir(rel), string(filepath.Separator)) {
		base = filepath.Join(base, part)
		f, err := os.OpenFile(base, os.O_RDONLY|syscall.O_DIRECTORY|syscall.O_NOFOLLOW, 0)
		if err != nil {
			return false
		}
		_ = f.Close()
	}
	return true
}
