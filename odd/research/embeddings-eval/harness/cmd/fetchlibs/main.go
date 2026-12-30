// Command fetchlibs installs the llama.cpp shared libraries that yzma v1.36.0
// pins, verifying each asset against the digest manifest published with the
// release. It exists so a reproduction can install the exact matching build
// instead of a newer one whose llama_context_params layout differs from the
// ffi declarations in yzma.
//
// Usage: fetchlibs -dest /path/to/empty-dir
package main

import (
	"context"
	"flag"
	"fmt"
	"os"

	"github.com/hybridgroup/yzma/pkg/download"
)

func main() {
	dest := flag.String("dest", "", "empty directory to install the shared libraries into")
	flag.Parse()
	if *dest == "" {
		fmt.Fprintln(os.Stderr, "fetchlibs: -dest is required")
		os.Exit(2)
	}
	// Version "" is the pin yzma v1.36.0 ships (v1.2.0 plus its manifest digest),
	// so the assets are verified and match the ffi declarations.
	err := download.Install(context.Background(),
		download.Target{Arch: download.MustParseArch("amd64"), OS: download.MustParseOS("linux"), Processor: download.CPU},
		*dest, nil, nil)
	if err != nil {
		fmt.Fprintf(os.Stderr, "fetchlibs: %v\n", err)
		os.Exit(1)
	}
	fmt.Printf("installed llama.cpp libraries into %s (yzma pin %s)\n", *dest, download.DefaultTag())
}
