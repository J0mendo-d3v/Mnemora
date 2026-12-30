package secretdetect_test

import (
	"strings"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/adapter/secretdetect"
)

// maxCostAttempts bounds how many times one shape's (small, large) pair is
// measured. Scheduler noise can only make a measurement worse, so a linear
// scanner passes as soon as one attempt shows growth below the limit, while a
// quadratic scanner grows about 16x in every attempt and still fails.
const maxCostAttempts = 4

// costLimit is the largest growth accepted for 4x input. Linear work grows 4x;
// quadratic work grows about 16x, so the margin is wide.
const costLimit = 8.0

// minSmallBytes keeps the small input large enough that one measurement takes
// several milliseconds and the ratio is meaningful.
const minSmallBytes = 16384

// TestFindCostGrowsLinearly is the machine-independent performance check: for
// adversarial repetitions, growing the input four times must not grow the cost
// by much more than four times. Each shape retries the pair up to a fixed
// number of attempts so a busy machine never turns linear work into a failure.
func TestFindCostGrowsLinearly(t *testing.T) {
	if testing.Short() || raceEnabled {
		// Wall-clock timing is noisy under the race detector; skip it there
		// and under -short so -race stays fast.
		t.Skip("wall-clock cost test skipped under -short and -race")
	}
	detector := secretdetect.New()
	shapes := []string{
		"pass:",
		"password: a\n",
		"password = a",
		"--password Ab3",
		"<password>x</password>",
		"| password | x |\n",
		"la contraseña es Verano2026! ",
		"password:",
		"token=tokens[",
		"**password:** ",
		"<password>a ",
		"__token__: ",
		"a.b.c.",
		"mysql -p",
		"<password>",
		"token=abc&password=",
	}
	for _, shape := range shapes {
		t.Run(shape, func(t *testing.T) {
			repeats := minSmallBytes / len(shape)
			if repeats < 2000 {
				repeats = 2000
			}
			small := strings.Repeat(shape, repeats)
			large := strings.Repeat(shape, 4*repeats)

			// Warm the compiled rules and the allocator before timing.
			detector.Find(small)
			detector.Find(large)

			var bestRatio float64
			for attempt := 1; attempt <= maxCostAttempts; attempt++ {
				smallCost := timeFind(detector, small)
				largeCost := timeFind(detector, large)
				ratio := float64(largeCost) / float64(smallCost)
				if ratio < costLimit {
					return
				}
				if attempt == 1 || ratio < bestRatio {
					bestRatio = ratio
				}
			}
			t.Errorf("cost grew %.1fx for 4x input in %d attempts: not linear",
				bestRatio, maxCostAttempts)
		})
	}
}

// timeFind returns the duration of one Find call, never zero so the ratio is
// always defined.
func timeFind(detector *secretdetect.Detector, text string) time.Duration {
	start := time.Now()
	detector.Find(text)
	elapsed := time.Since(start)
	if elapsed <= 0 {
		elapsed = time.Nanosecond
	}
	return elapsed
}
