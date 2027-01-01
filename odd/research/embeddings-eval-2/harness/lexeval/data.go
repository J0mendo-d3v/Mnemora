package lexeval

import (
	"bufio"
	"encoding/json"
	"fmt"
	"os"
	"strings"
)

// Memory is one line of memories.jsonl.
type Memory struct {
	ID           string `json:"id"`
	RetrievalCue string `json:"retrieval_cue"`
	Content      string `json:"content"`
	Language     string `json:"language"`
	MemoryType   string `json:"memory_type"`
	Provenance   string `json:"provenance"`
}

// Query is one line of queries.jsonl.
type Query struct {
	ID       string   `json:"id"`
	Lang     string   `json:"lang"`
	Kind     string   `json:"kind"`
	Split    string   `json:"split"`
	GroupID  string   `json:"group"`
	Query    string   `json:"query"`
	Expected []string `json:"expected"`
}

// Group is the evaluation bucket of a query.
func (q Query) Group() string {
	if q.GroupID == "usr" {
		return "usr"
	}
	switch {
	case q.Kind == "no_answer":
		return "no_answer"
	case q.Kind == "mixed_identifier":
		return "mixed"
	case strings.HasPrefix(q.Kind, "identifier"):
		return "identifiers"
	case q.Lang == "es":
		return "spanish"
	case q.Lang == "en":
		return "english"
	}
	return "other"
}

// IndexText is the text the lexical index holds for a memory: the same shape
// the round-1 harness vectorized, retrieval cue plus the first 300 characters
// of content, so the lexical baselines see what a model sees.
func (m Memory) IndexText() string {
	r := []rune(m.Content)
	if len(r) > 300 {
		r = r[:300]
	}
	return m.RetrievalCue + " \n " + string(r)
}

// ReadMemories reads memories.jsonl.
func ReadMemories(path string) ([]Memory, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	var out []Memory
	sc := bufio.NewScanner(f)
	sc.Buffer(make([]byte, 0, 64*1024), 4*1024*1024)
	for sc.Scan() {
		line := strings.TrimSpace(sc.Text())
		if line == "" {
			continue
		}
		var m Memory
		if err := json.Unmarshal([]byte(line), &m); err != nil {
			return nil, fmt.Errorf("%s: %w", path, err)
		}
		out = append(out, m)
	}
	return out, sc.Err()
}

// ReadQueries reads a queries JSONL file.
func ReadQueries(path string) ([]Query, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	var out []Query
	sc := bufio.NewScanner(f)
	sc.Buffer(make([]byte, 0, 64*1024), 4*1024*1024)
	for sc.Scan() {
		line := strings.TrimSpace(sc.Text())
		if line == "" {
			continue
		}
		var q Query
		if err := json.Unmarshal([]byte(line), &q); err != nil {
			return nil, fmt.Errorf("%s: %w", path, err)
		}
		out = append(out, q)
	}
	return out, sc.Err()
}

// CheckConsistency verifies that every memory id is unique, every expected id
// exists, no no-answer query expects anything, and every query is in a known
// split. It returns an error describing the first problem found.
func CheckConsistency(memories []Memory, queries []Query) error {
	ids := make(map[string]bool, len(memories))
	for _, m := range memories {
		if m.ID == "" {
			return fmt.Errorf("memory with empty id")
		}
		if ids[m.ID] {
			return fmt.Errorf("duplicate memory id %q", m.ID)
		}
		ids[m.ID] = true
	}
	qids := make(map[string]bool, len(queries))
	for _, q := range queries {
		if qids[q.ID] {
			return fmt.Errorf("duplicate query id %q", q.ID)
		}
		qids[q.ID] = true
		if q.Split != "dev" && q.Split != "test" && q.Split != "usr" {
			return fmt.Errorf("query %s has split %q, want dev, test or usr", q.ID, q.Split)
		}
		for _, e := range q.Expected {
			if !ids[e] {
				return fmt.Errorf("query %s expects unknown memory id %q", q.ID, e)
			}
		}
		if q.Kind == "no_answer" && len(q.Expected) > 0 {
			return fmt.Errorf("no_answer query %s has expected ids", q.ID)
		}
		if q.Kind != "no_answer" && len(q.Expected) == 0 {
			return fmt.Errorf("query %s has no expected ids", q.ID)
		}
	}
	return nil
}

// CorpusStats records the shape of the dataset.
type CorpusStats struct {
	Memories  int            `json:"memories"`
	Queries   int            `json:"queries"`
	BySplit   map[string]int `json:"queries_by_split"`
	ByGroup   map[string]int `json:"queries_by_group"`
	ByKind    map[string]int `json:"queries_by_kind"`
	Derived   int            `json:"memories_derived"`
	Written   int            `json:"memories_written"`
	Languages map[string]int `json:"memories_by_language"`
}

// CorpusStatsOf computes the shape of the corpus.
func CorpusStatsOf(memories []Memory, queries []Query) CorpusStats {
	cs := CorpusStats{
		Memories:  len(memories),
		Queries:   len(queries),
		BySplit:   map[string]int{},
		ByGroup:   map[string]int{},
		ByKind:    map[string]int{},
		Languages: map[string]int{},
	}
	for _, q := range queries {
		cs.BySplit[q.Split]++
		cs.ByGroup[q.Group()]++
		cs.ByKind[q.Kind]++
	}
	for _, m := range memories {
		cs.Languages[m.Language]++
		switch m.Provenance {
		case "derived":
			cs.Derived++
		case "written":
			cs.Written++
		}
	}
	return cs
}
