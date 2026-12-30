package app

import (
	"context"
	"database/sql"
	"encoding/hex"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
	"time"

	_ "modernc.org/sqlite"

	gitadapter "github.com/J0mendo-d3v/Mnemora/internal/adapter/git"
	"github.com/J0mendo-d3v/Mnemora/internal/adapter/secretdetect"
	"github.com/J0mendo-d3v/Mnemora/internal/adapter/sqlite"
	"github.com/J0mendo-d3v/Mnemora/internal/adapter/system"
	"github.com/J0mendo-d3v/Mnemora/internal/app/secretfilter"
	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// t5 is the T5 fixture: the real SQLite store, the real detector and the real
// Git inspector over real repositories, with the real clock and UUIDv7
// generator, plus the two entry points of D8.
type t5 struct {
	store   *sqlite.Store
	dbPath  string
	base    string
	deps    Dependencies
	agent   *AgentEntry
	trusted *TrustedClientEntry
}

func newT5(t *testing.T) *t5 {
	t.Helper()
	dir := t.TempDir()
	dbPath := filepath.Join(dir, "mnemora.db")
	store, err := sqlite.Open(context.Background(), dbPath, sqlite.Options{BusyTimeout: 5 * time.Second})
	if err != nil {
		t.Fatalf("sqlite.Open(%s): %v", dbPath, err)
	}
	t.Cleanup(func() { _ = store.Close() })
	h := newT5WithStore(t, store, dbPath, filepath.Join(dir, "work"))
	if err := os.MkdirAll(h.base, 0o755); err != nil {
		t.Fatalf("mkdir %s: %v", h.base, err)
	}
	return h
}

func newT5WithStore(t *testing.T, store port.MemoryStore, dbPath, base string) *t5 {
	t.Helper()
	inspector, err := gitadapter.NewInspector(10 * time.Second)
	if err != nil {
		t.Fatalf("NewInspector: %v", err)
	}
	deps := Dependencies{
		Store:         store,
		Inspector:     inspector,
		Clock:         system.NewClock(),
		IDs:           system.NewIDGenerator(),
		Detector:      secretdetect.New(),
		SchemaVersion: sqlite.SchemaVersion,
	}
	h := &t5{
		base:    base,
		dbPath:  dbPath,
		deps:    deps,
		agent:   NewAgentEntry(deps),
		trusted: NewTrustedClientEntry(deps),
	}
	if concrete, ok := store.(*sqlite.Store); ok {
		h.store = concrete
	}
	return h
}

func (h *t5) folder(t *testing.T, name string) string {
	t.Helper()
	dir := filepath.Join(h.base, name)
	if err := os.MkdirAll(dir, 0o755); err != nil {
		t.Fatalf("mkdir %s: %v", dir, err)
	}
	return dir
}

func (h *t5) repo(t *testing.T, name, origin string) string {
	t.Helper()
	return initRepo(t, filepath.Join(h.base, name), origin)
}

func (h *t5) agentSave(t *testing.T, req SaveRequest) (SaveResult, error) {
	t.Helper()
	if req.Actor == (domain.Actor{}) {
		req.Actor = agentActor()
	}
	return h.agent.Save(context.Background(), req)
}

func (h *t5) trustedSave(t *testing.T, req SaveRequest) (SaveResult, error) {
	t.Helper()
	if req.Actor == (domain.Actor{}) {
		req.Actor = personActor()
	}
	return h.trusted.Save(context.Background(), req)
}

func (h *t5) agentStatus(t *testing.T, req StatusRequest) (StatusResult, error) {
	t.Helper()
	if req.Actor == (domain.Actor{}) {
		req.Actor = agentActor()
	}
	return h.agent.Status(context.Background(), req)
}

func (h *t5) get(t *testing.T, id domain.ID) GetResult {
	t.Helper()
	res, err := h.agent.Get(context.Background(), GetRequest{Actor: agentActor(), MemoryID: id})
	if err != nil {
		t.Fatalf("Get(%q): %v", id, err)
	}
	return res
}

func (h *t5) getAs(t *testing.T, id domain.ID, trusted bool) (GetResult, error) {
	t.Helper()
	req := GetRequest{Actor: agentActor(), MemoryID: id}
	if trusted {
		req.Actor = personActor()
		return h.trusted.Get(context.Background(), req)
	}
	return h.agent.Get(context.Background(), req)
}

func (h *t5) history(t *testing.T, id domain.ID) HistoryResult {
	t.Helper()
	res, err := h.agent.History(context.Background(), HistoryRequest{Actor: agentActor(), MemoryID: id})
	if err != nil {
		t.Fatalf("History(%q): %v", id, err)
	}
	return res
}

func (h *t5) historyAs(t *testing.T, id domain.ID, trusted bool) (HistoryResult, error) {
	t.Helper()
	req := HistoryRequest{Actor: agentActor(), MemoryID: id}
	if trusted {
		req.Actor = personActor()
		return h.trusted.History(context.Background(), req)
	}
	return h.agent.History(context.Background(), req)
}

// completeSave builds a complete, valid save request for path with content.
func completeSave(key, content, path string) SaveRequest {
	return SaveRequest{
		IdempotencyKey:  key,
		Content:         content,
		Source:          "agent",
		Scope:           domain.ScopeProject,
		Path:            path,
		MemoryType:      domain.MemoryTypeSemantic,
		RetrievalCue:    "cuando se pregunte por el tema",
		Relevance:       "evita repetir la investigacion",
		EpistemicStatus: domain.EpistemicObservation,
	}
}

// fakeSecrets assembles one fake secret per class at run time, never as a
// literal the repository scanner would flag.
func fakeSecrets() map[port.SecretClass]string {
	return map[port.SecretClass]string{
		port.SecretAPIKey:           "sk" + "-proj-" + "Ab3dEf6hIj9kLm2nOp5qRs8t",
		port.SecretToken:            "ghp" + "_" + strings.Repeat("a1B2", 9),
		port.SecretPrivateKey:       "-----BEGIN " + "RSA " + "PRIVATE KEY-----\n" + strings.Repeat("MIIEowIBAAKCAQEA", 3) + "\n-----END " + "RSA " + "PRIVATE KEY-----",
		port.SecretPassword:         "hunter2pw",
		port.SecretConnectionString: "postgres" + "://" + "app_user" + ":" + "hunter2pw" + "@" + "db.example.internal" + ":" + "5432" + "/" + "app",
	}
}

// openRawDB opens the database file read-only to count stored rows. It is
// black-box verification on the file, never a query through internal code.
func openRawDB(t *testing.T, dbPath string) *sql.DB {
	t.Helper()
	db, err := sql.Open("sqlite", "file:"+dbPath+"?mode=ro&_busy_timeout=5000")
	if err != nil {
		t.Fatalf("open raw %s: %v", dbPath, err)
	}
	t.Cleanup(func() { _ = db.Close() })
	return db
}

func countRows(t *testing.T, db *sql.DB, table string) int {
	t.Helper()
	var n int
	if err := db.QueryRow("SELECT count(*) FROM " + table).Scan(&n); err != nil {
		t.Fatalf("count %s: %v", table, err)
	}
	return n
}

var storedTables = []string{
	"projects", "project_locations", "memories", "memory_versions",
	"entities", "memory_entities", "user_confirmations", "idempotency_keys",
}

func tableCounts(t *testing.T, dbPath string) map[string]int {
	t.Helper()
	db := openRawDB(t, dbPath)
	out := make(map[string]int, len(storedTables))
	for _, table := range storedTables {
		out[table] = countRows(t, db, table)
	}
	return out
}

func assertTables(t *testing.T, dbPath string, want map[string]int) {
	t.Helper()
	got := tableCounts(t, dbPath)
	for _, table := range storedTables {
		if got[table] != want[table] {
			t.Errorf("table %s rows = %d, want %d", table, got[table], want[table])
		}
	}
}

func assertStoreEmpty(t *testing.T, dbPath string) {
	t.Helper()
	want := make(map[string]int, len(storedTables))
	for _, table := range storedTables {
		want[table] = 0
	}
	assertTables(t, dbPath, want)
}

// assertSecretAbsentFromStore reads the database file and its WAL/SHM as raw
// bytes and requires zero hits for secret.
func assertSecretAbsentFromStore(t *testing.T, dbPath string, secret string) {
	t.Helper()
	if secret == "" {
		t.Fatal("empty fake secret")
	}
	for _, path := range []string{dbPath, dbPath + "-wal", dbPath + "-shm"} {
		data, err := os.ReadFile(path)
		if errors.Is(err, os.ErrNotExist) {
			continue
		}
		if err != nil {
			t.Fatalf("read %s: %v", path, err)
		}
		if strings.Contains(string(data), secret) {
			t.Errorf("secret value found as raw bytes in %s (%d bytes searched)", filepath.Base(path), len(data))
		}
	}
}

// assertSecretAbsentFromValue serialises a result or error and requires the
// secret value never appears in it.
func assertSecretAbsentFromValue(t *testing.T, label string, v any, secret string) {
	t.Helper()
	text := fmt.Sprintf("%+v", v)
	if strings.Contains(text, secret) {
		t.Errorf("%s carries the secret value", label)
	}
}

func validateUUIDv7(t *testing.T, label string, id domain.ID) {
	t.Helper()
	s := string(id)
	if len(s) != 36 || s[8] != '-' || s[13] != '-' || s[18] != '-' || s[23] != '-' {
		t.Fatalf("%s = %q, want canonical UUID text", label, s)
	}
	if s[14] != '7' {
		t.Errorf("%s = %q, version nibble = %c, want 7", label, s, s[14])
	}
	if !strings.ContainsRune("89abAB", rune(s[19])) {
		t.Errorf("%s = %q, variant nibble = %c, want RFC 9562 variant", label, s, s[19])
	}
	raw, err := hex.DecodeString(strings.ReplaceAll(s, "-", ""))
	if err != nil {
		t.Fatalf("%s = %q is not hex: %v", label, s, err)
	}
	ms := int64(raw[0])<<40 | int64(raw[1])<<32 | int64(raw[2])<<24 | int64(raw[3])<<16 | int64(raw[4])<<8 | int64(raw[5])
	now := time.Now().UnixMilli()
	if ms < now-60_000 || ms > now+60_000 {
		t.Errorf("%s embedded timestamp %d ms is not near now %d ms", label, ms, now)
	}
}

func containsMarker(markers []secretfilter.Marker, field string, kind port.SecretClass) bool {
	for _, m := range markers {
		if m.Field == field && m.Kind == kind {
			return true
		}
	}
	return false
}

func markerFields(markers []secretfilter.Marker) []string {
	out := make([]string, 0, len(markers))
	for _, m := range markers {
		out = append(out, m.Field)
	}
	return out
}

func hasString(list []string, want string) bool {
	return slices.Contains(list, want)
}
