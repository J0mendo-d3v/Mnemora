package sqlite

import (
	"bufio"
	"bytes"
	"context"
	"io"
	"os"
	"os/exec"
	"strings"
	"testing"
	"time"
)

// childTimeout bounds every child test process. A test that waits on a child
// never blocks past it: CommandContext kills the child at the deadline and the
// reader stops at EOF.
const childTimeout = 10 * time.Second

// child is a test process running this test binary on one helper test. It
// always kills and reaps the process in t.Cleanup, so a failing test leaves no
// orphan, and it keeps what the child wrote so a failure can print it.
type child struct {
	cmd    *exec.Cmd
	cancel context.CancelFunc
	stdout io.ReadCloser
	stderr bytes.Buffer
	output bytes.Buffer
	done   bool
	reader *bufio.Reader
}

// startChild starts this test binary running testName with the given extra
// environment.
func startChild(t *testing.T, testName string, env ...string) *child {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), childTimeout)
	cmd := exec.CommandContext(ctx, os.Args[0], "-test.run=^"+testName+"$")
	cmd.Env = append(os.Environ(), env...)
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		cancel()
		t.Fatalf("child %s stdout pipe: %v", testName, err)
	}
	c := &child{cmd: cmd, cancel: cancel, stdout: stdout}
	c.reader = bufio.NewReader(stdout)
	cmd.Stderr = &c.stderr
	if err := cmd.Start(); err != nil {
		cancel()
		t.Fatalf("start child %s: %v", testName, err)
	}
	t.Cleanup(func() {
		cancel()
		c.stop()
		if t.Failed() {
			t.Logf("child %s stdout:\n%s\nchild %s stderr:\n%s", testName, c.output.String(), testName, c.stderr.String())
		}
	})
	return c
}

// stop kills the child and reaps it. It is safe to call more than once.
func (c *child) stop() {
	if c.done {
		return
	}
	c.done = true
	if c.cmd.Process != nil {
		_ = c.cmd.Process.Kill()
	}
	_ = c.cmd.Wait()
}

// waitLine reads stdout line by line until a line equal to want arrives. EOF
// or the deadline fails the test with everything the child wrote.
func (c *child) waitLine(t *testing.T, want string) {
	t.Helper()
	for {
		line, err := c.reader.ReadString('\n')
		if len(line) > 0 {
			c.output.WriteString(line)
		}
		if strings.TrimSpace(line) == want {
			return
		}
		if err != nil {
			c.stop()
			t.Fatalf("child did not reach %q (err %v)\nstdout:\n%s\nstderr:\n%s",
				want, err, c.output.String(), c.stderr.String())
		}
	}
}

// readAll drains the rest of stdout to EOF.
func (c *child) readAll(t *testing.T) {
	t.Helper()
	if _, err := io.Copy(&c.output, c.reader); err != nil {
		t.Fatalf("read child stdout: %v", err)
	}
}

// wait waits for the child to finish, draining stdout to EOF first, and
// returns its exit error.
func (c *child) wait(t *testing.T) error {
	t.Helper()
	c.readAll(t)
	c.done = true
	c.cancel()
	return c.cmd.Wait()
}

// runChild starts a helper test process and waits for it within the deadline,
// returning everything it wrote to stdout and stderr and its exit error.
func runChild(t *testing.T, testName string, env ...string) ([]byte, error) {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), childTimeout)
	defer cancel()
	cmd := exec.CommandContext(ctx, os.Args[0], "-test.run=^"+testName+"$")
	cmd.Env = append(os.Environ(), env...)
	var combined bytes.Buffer
	cmd.Stdout = &combined
	cmd.Stderr = &combined
	err := cmd.Run()
	if ctx.Err() != nil {
		err = ctx.Err()
	}
	t.Cleanup(func() {
		if t.Failed() {
			t.Logf("child %s output:\n%s", testName, combined.String())
		}
	})
	return combined.Bytes(), err
}
