// Command mnemora is the terminal confirmation command of §16 (E3T8b): it
// lists pending cases, closes them and confirms project links through the
// trusted client entry point of the core.
package main

import "os"

func main() {
	os.Exit(run(os.Args[1:], os.Stdin, os.Stdout, os.Stderr))
}
