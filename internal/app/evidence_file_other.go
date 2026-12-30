//go:build !unix

package app

import "os"

// openEvidenceFile opens the resolved evidence target read-only. The caller
// checks the opened descriptor is a regular file before reading it, so a
// named pipe or device is refused on every platform.
func openEvidenceFile(path string) (*os.File, error) {
	return os.OpenFile(path, os.O_RDONLY, 0)
}
