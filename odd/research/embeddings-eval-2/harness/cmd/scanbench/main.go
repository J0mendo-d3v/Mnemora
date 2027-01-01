// Command scanbench measures the no-model cost of a brute-force cosine scan in
// pure Go over synthetic random normalised vectors: how long one query takes
// at p50/p95, how much memory the vectors need, and how long loading them from
// a SQLite BLOB column through modernc.org/sqlite takes.
//
// It writes no files except its SQLite scratch database inside the system
// temp directory, which it removes before exiting.
//
// Usage:
//
//	go run ./cmd/scanbench -out ../data/scanbench.json
package main

import (
	"context"
	"database/sql"
	"encoding/binary"
	"encoding/json"
	"flag"
	"fmt"
	"math"
	"math/rand"
	"os"
	"path/filepath"
	"runtime"
	"sort"
	"strings"
	"time"

	_ "modernc.org/sqlite"
)

type Row struct {
	Count        int     `json:"vectors"`
	Dim          int     `json:"dimension"`
	Dtype        string  `json:"dtype"`
	Bytes        int64   `json:"bytes"`
	MemMB        float64 `json:"memory_mb"`
	BuildMs      float64 `json:"build_ms"`
	P50Ms        float64 `json:"p50_ms"`
	P95Ms        float64 `json:"p95_ms"`
	SQLiteInsMs  float64 `json:"sqlite_insert_ms"`
	SQLiteReadMs float64 `json:"sqlite_load_ms"`
	SQLiteReadMB float64 `json:"sqlite_load_mb"`
	Queries      int     `json:"queries_sampled"`
	Checksum     float64 `json:"checksum"`
}

type Report struct {
	GeneratedAt string   `json:"generated_at"`
	Machine     string   `json:"machine"`
	CPU         string   `json:"cpu"`
	Cores       int      `json:"cores"`
	Seed        int64    `json:"seed"`
	Notes       []string `json:"notes"`
	Rows        []Row    `json:"rows"`
}

func main() {
	out := flag.String("out", "", "path of the JSON report to write")
	flag.Parse()
	if *out == "" {
		fmt.Fprintln(os.Stderr, "scanbench: -out is required")
		os.Exit(2)
	}
	ctx := context.Background()
	const seed = 20261230
	counts := []int{1000, 10000, 100000}
	dims := []int{256, 384, 768, 1024}
	dtypes := []string{"f32", "int8"}

	report := Report{
		GeneratedAt: time.Now().UTC().Format(time.RFC3339),
		Machine:     runtime.GOOS + "/" + runtime.GOARCH,
		CPU:         cpuModel(),
		Cores:       runtime.NumCPU(),
		Seed:        seed,
		Notes: []string{
			"synthetic random normalised vectors in [-1,1], not real embeddings; a real scan costs the same per element but the scores mean nothing",
			"f32 storage is 4 bytes per dimension, int8 is 1 byte per dimension; the int8 scan converts each byte to float64 per element instead of using SIMD, so it is a plain-Go upper bound",
			"database/sql row scanning and BLOB decoding are included in sqlite_load_ms; the time reported is one full load of the table",
			"queries_sampled=200: the query vector is random and each timing covers the whole scan plus the top-5 selection",
		},
		Rows: []Row{},
	}

	// Each (count, dim, dtype) gets its own SQLite database file in a temp dir.
	dir, err := os.MkdirTemp("", "mnemora-eval2-scanbench-")
	if err != nil {
		fail(err)
	}
	defer os.RemoveAll(dir)

	rng := rand.New(rand.NewSource(seed))
	query := make([]float32, 0)
	for _, count := range counts {
		for _, dim := range dims {
			// One float32 matrix per (count, dim) is built once and reused
			// for both dtypes, so the synthetic data is identical.
			raw := make([]float32, count*dim)
			for i := range raw {
				raw[i] = float32(rng.Float64()*2 - 1)
			}
			for _, dt := range dtypes {
				row := measure(ctx, dir, raw, count, dim, dt, query)
				report.Rows = append(report.Rows, row)
				fmt.Printf("%dx%d %-4s mem=%.1fMB p50=%.2fms p95=%.2fms sqlite_load=%.1fms (%.1fMB)\n",
					count, dim, dt, row.MemMB, row.P50Ms, row.P95Ms, row.SQLiteReadMs, row.SQLiteReadMB)
			}
		}
	}

	data, err := json.MarshalIndent(report, "", "  ")
	if err != nil {
		fail(err)
	}
	if err := os.WriteFile(*out, append(data, '\n'), 0o644); err != nil {
		fail(err)
	}
	fmt.Printf("wrote %s\n", *out)
}

// measure builds the vectors in the requested dtype, stores them in a fresh
// SQLite table, reloads them and times 200 random queries over the reloaded
// copy.
func measure(ctx context.Context, dir string, raw []float32, count, dim int, dtype string, _ []float32) Row {
	// Build the dtype-specific representation and a normalised query vector.
	query := make([]float32, dim)
	var qnorm float64
	for i := range query {
		v := math.Sin(float64(i)*0.37) + 0.5
		query[i] = float32(v)
		qnorm += v * v
	}
	qnorm = math.Sqrt(qnorm)
	for i := range query {
		query[i] /= float32(qnorm)
	}

	bytesPer := 4
	if dtype == "int8" {
		bytesPer = 1
	}
	buildStart := time.Now()
	var blobs [][]byte
	var f32 []float32
	var i8 []int8
	if dtype == "f32" {
		f32 = make([]float32, len(raw))
		copy(f32, raw)
		blobs = make([][]byte, count)
		buf := make([]byte, count*dim*4)
		for i := 0; i < count*dim; i++ {
			binary.LittleEndian.PutUint32(buf[i*4:], math.Float32bits(f32[i]))
		}
		for i := 0; i < count; i++ {
			blobs[i] = buf[i*dim*4 : (i+1)*dim*4]
		}
	} else {
		i8 = make([]int8, len(raw))
		buf := make([]byte, count*dim)
		for i, v := range raw {
			q := int8(math.Round(float64(v) * 127))
			i8[i] = q
			buf[i] = byte(q)
		}
		blobs = make([][]byte, count)
		for i := 0; i < count; i++ {
			blobs[i] = buf[i*dim : (i+1)*dim]
		}
	}
	buildMs := ms(time.Since(buildStart))

	// Store and reload through SQLite.
	dbPath := filepath.Join(dir, fmt.Sprintf("scan-%d-%d-%s.db", count, dim, dtype))
	db, err := sql.Open("sqlite", dbPath)
	if err != nil {
		fail(err)
	}
	db.SetMaxOpenConns(1)
	if _, err := db.ExecContext(ctx, `CREATE TABLE vectors(id INTEGER PRIMARY KEY, v BLOB NOT NULL)`); err != nil {
		fail(err)
	}
	insStart := time.Now()
	tx, err := db.BeginTx(ctx, nil)
	if err != nil {
		fail(err)
	}
	stmt, err := tx.PrepareContext(ctx, `INSERT INTO vectors(id, v) VALUES(?, ?)`)
	if err != nil {
		fail(err)
	}
	for i, b := range blobs {
		if _, err := stmt.ExecContext(ctx, i, b); err != nil {
			fail(err)
		}
	}
	stmt.Close()
	if err := tx.Commit(); err != nil {
		fail(err)
	}
	insMs := ms(time.Since(insStart))

	readStart := time.Now()
	rows, err := db.QueryContext(ctx, `SELECT v FROM vectors ORDER BY id`)
	if err != nil {
		fail(err)
	}
	reloaded := make([][]byte, 0, count)
	for rows.Next() {
		var b []byte
		if err := rows.Scan(&b); err != nil {
			fail(err)
		}
		cp := make([]byte, len(b))
		copy(cp, b)
		reloaded = append(reloaded, cp)
	}
	if err := rows.Err(); err != nil {
		fail(err)
	}
	rows.Close()
	db.Close()
	readMs := ms(time.Since(readStart))

	// Decode the reloaded blobs into the scanning arrays, so the timed loop
	// reads vectors the way they come out of the database.
	var scanF32 []float32
	var scanI8 []int8
	if dtype == "f32" {
		scanF32 = make([]float32, count*dim)
		for i, b := range reloaded {
			for j := 0; j < dim; j++ {
				scanF32[i*dim+j] = math.Float32frombits(binary.LittleEndian.Uint32(b[j*4:]))
			}
		}
	} else {
		scanI8 = make([]int8, count*dim)
		for i, b := range reloaded {
			for j := 0; j < dim; j++ {
				scanI8[i*dim+j] = int8(b[j])
			}
		}
	}

	const samples = 200
	times := make([]float64, samples)
	var checksum float64
	top := make([]int, 5)
	for s := 0; s < samples; s++ {
		t0 := time.Now()
		best := [5]struct {
			idx   int
			score float64
		}{}
		for i := 0; i < count; i++ {
			var score float64
			base := i * dim
			if dtype == "f32" {
				for j := 0; j < dim; j++ {
					score += float64(query[j]) * float64(scanF32[base+j])
				}
			} else {
				for j := 0; j < dim; j++ {
					score += float64(query[j]) * float64(scanI8[base+j])
				}
			}
			if score > best[4].score || (score == best[4].score && i < best[4].idx) {
				pos := 4
				for pos > 0 && score > best[pos-1].score {
					best[pos] = best[pos-1]
					pos--
				}
				best[pos] = struct {
					idx   int
					score float64
				}{i, score}
			}
		}
		times[s] = ms(time.Since(t0))
		for k := range top {
			top[k] = best[k].idx
		}
		checksum += best[0].score
	}
	sort.Float64s(times)
	var memBytes int64 = int64(count) * int64(dim) * int64(bytesPer)
	return Row{
		Count:        count,
		Dim:          dim,
		Dtype:        dtype,
		Bytes:        memBytes,
		MemMB:        float64(memBytes) / (1024 * 1024),
		BuildMs:      buildMs,
		P50Ms:        times[len(times)/2],
		P95Ms:        times[int(float64(len(times)-1)*0.95)],
		SQLiteInsMs:  insMs,
		SQLiteReadMs: readMs,
		SQLiteReadMB: float64(memBytes) / (1024 * 1024),
		Queries:      samples,
		Checksum:     checksum,
	}
}

func ms(d time.Duration) float64 { return float64(d.Microseconds()) / 1000.0 }

func cpuModel() string {
	raw, err := os.ReadFile("/proc/cpuinfo")
	if err != nil {
		return "unknown"
	}
	for _, line := range strings.Split(string(raw), "\n") {
		if strings.HasPrefix(line, "model name") {
			if p := strings.SplitN(line, ":", 2); len(p) == 2 {
				return strings.TrimSpace(p[1])
			}
		}
	}
	return "unknown"
}

func fail(err error) {
	fmt.Fprintf(os.Stderr, "scanbench: %v\n", err)
	os.Exit(1)
}
