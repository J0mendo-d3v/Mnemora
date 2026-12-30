package app

import (
	"crypto/sha256"
	"encoding/hex"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// evidenceFingerprint is the fingerprint Mnemora recomputes over a file: the
// lowercase hex SHA-256 of its bytes.
func evidenceFingerprint(t *testing.T, path string) string {
	t.Helper()
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read %s: %v", path, err)
	}
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

func commandEvidence(exit int, at time.Time) EvidenceInput {
	return EvidenceInput{
		Kind:       domain.EvidenceCommandResult,
		Command:    "go test ./...",
		ExitCode:   &exit,
		Commit:     "abc123",
		CapturedAt: &at,
	}
}

func urlEvidence(url string) EvidenceInput {
	return EvidenceInput{Kind: domain.EvidenceURL, URL: url, Excerpt: "short excerpt"}
}

func reportEvidence(excerpt string) EvidenceInput {
	return EvidenceInput{Kind: domain.EvidenceReport, Excerpt: excerpt}
}

func fileExcerptEvidence(path, commit, excerpt, fingerprint string) EvidenceInput {
	return EvidenceInput{
		Kind:        domain.EvidenceFileExcerpt,
		FilePath:    path,
		Commit:      commit,
		Excerpt:     excerpt,
		Fingerprint: fingerprint,
	}
}

func evidenceKinds(rows []EvidenceView) []domain.EvidenceKind {
	out := make([]domain.EvidenceKind, 0, len(rows))
	for _, r := range rows {
		out = append(out, r.Kind)
	}
	return out
}

// T18: verified_fact with only url or report evidence is stored as observation
// and the answer declares the lowering; the evidence is kept with its core
// assigned origin (S3, §6).
func TestE3EvidenceT18VerifiedFactWithURLOrReportIsLoweredToObservation(t *testing.T) {
	cases := []struct {
		name  string
		input EvidenceInput
		kind  domain.EvidenceKind
	}{
		{"url", urlEvidence("https://example.invalid/docs"), domain.EvidenceURL},
		{"report", reportEvidence("the agent reports the fact"), domain.EvidenceReport},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			h := newT5(t)
			folder := h.folder(t, "notes")
			req := completeSave("t18-"+tc.name, "El motor de base de datos es SQLite.", folder)
			req.EpistemicStatus = domain.EpistemicVerifiedFact
			req.Evidence = []EvidenceInput{tc.input}
			res, err := h.agentSave(t, req)
			if err != nil {
				t.Fatalf("Save = %v", err)
			}
			if res.EpistemicStatus != domain.EpistemicObservation {
				t.Errorf("EpistemicStatus = %q, want observation", res.EpistemicStatus)
			}
			if !res.EpistemicStatusLowered {
				t.Error("EpistemicStatusLowered = false, want true")
			}
			got := h.get(t, res.MemoryID)
			if got.EpistemicStatus != domain.EpistemicObservation {
				t.Errorf("get EpistemicStatus = %q, want observation", got.EpistemicStatus)
			}
			if len(got.Evidence) != 1 || got.Evidence[0].Kind != tc.kind ||
				got.Evidence[0].Origin != domain.EvidenceOriginAgent || got.Evidence[0].AddedAtVersion != 1 {
				t.Errorf("get Evidence = %+v, want one %s from agent at version 1", got.Evidence, tc.kind)
			}
			if res.ProvenanceLevel != domain.ProvenanceDeclared || res.Authority != domain.AuthorityAgentDeclared {
				t.Errorf("provenance/authority = %q/%q, want declared/agent_declared", res.ProvenanceLevel, res.Authority)
			}
			if len(res.EmptyFields) != 1 || res.EmptyFields[0] != "entities" {
				t.Errorf("EmptyFields = %v, want [entities]: evidence is not empty", res.EmptyFields)
			}
		})
	}
}

// T19: verified_fact without any evidence is stored as inference and the
// answer declares the lowering (S3, §6).
func TestE3EvidenceT19VerifiedFactWithoutEvidenceIsLoweredToInference(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("t19", "El motor de base de datos es SQLite.", folder)
	req.EpistemicStatus = domain.EpistemicVerifiedFact
	res, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if res.EpistemicStatus != domain.EpistemicInference || !res.EpistemicStatusLowered {
		t.Errorf("epistemic = %q lowered %v, want inference and lowered", res.EpistemicStatus, res.EpistemicStatusLowered)
	}
	if got := h.get(t, res.MemoryID); got.EpistemicStatus != domain.EpistemicInference {
		t.Errorf("get EpistemicStatus = %q, want inference", got.EpistemicStatus)
	}
}

// T20: verified_fact with a command_result captured by the trusted client is
// kept, with origin trusted_client (S3, §6).
func TestE3EvidenceT20TrustedCommandResultKeepsVerifiedFact(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("t20", "El motor de base de datos es SQLite.", folder)
	req.EpistemicStatus = domain.EpistemicVerifiedFact
	req.Evidence = []EvidenceInput{commandEvidence(0, time.Date(2026, 12, 30, 10, 0, 0, 0, time.UTC))}
	res, err := h.trustedSave(t, req)
	if err != nil {
		t.Fatalf("trusted Save = %v", err)
	}
	if res.EpistemicStatus != domain.EpistemicVerifiedFact || res.EpistemicStatusLowered {
		t.Errorf("epistemic = %q lowered %v, want verified_fact and not lowered", res.EpistemicStatus, res.EpistemicStatusLowered)
	}
	got := h.get(t, res.MemoryID)
	if got.EpistemicStatus != domain.EpistemicVerifiedFact {
		t.Errorf("get EpistemicStatus = %q, want verified_fact", got.EpistemicStatus)
	}
	if len(got.Evidence) != 1 || got.Evidence[0].Kind != domain.EvidenceCommandResult ||
		got.Evidence[0].Origin != domain.EvidenceOriginTrustedClient {
		t.Errorf("get Evidence = %+v, want one command_result with origin trusted_client", got.Evidence)
	}
	if got.Evidence[0].ExitCode == nil || *got.Evidence[0].ExitCode != 0 ||
		got.Evidence[0].Command != "go test ./..." || got.Evidence[0].Commit != "abc123" ||
		got.Evidence[0].CapturedAt == nil {
		t.Errorf("stored command evidence = %+v, want command, exit_code, commit and captured_at", got.Evidence[0])
	}
}

// T21: a command_result sent by an agent is stored as uncaptured_command with
// origin agent, and report and uncaptured_command are never verifiable, so
// verified_fact is lowered (S3, §6).
func TestE3EvidenceT21AgentCommandResultAndNonVerifiableKindsLowerVerifiedFact(t *testing.T) {
	cases := []struct {
		name      string
		input     EvidenceInput
		wantKind  domain.EvidenceKind
		wantLower bool
	}{
		{"agent command_result", commandEvidence(1, time.Date(2026, 12, 30, 10, 0, 0, 0, time.UTC)), domain.EvidenceUncapturedCommand, true},
		{"report", reportEvidence("agent report"), domain.EvidenceReport, true},
		{"uncaptured_command", EvidenceInput{Kind: domain.EvidenceUncapturedCommand, Command: "ls"}, domain.EvidenceUncapturedCommand, true},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			h := newT5(t)
			folder := h.folder(t, "notes")
			req := completeSave("t21-"+tc.name, "El motor de base de datos es SQLite.", folder)
			req.EpistemicStatus = domain.EpistemicVerifiedFact
			req.Evidence = []EvidenceInput{tc.input}
			res, err := h.agentSave(t, req)
			if err != nil {
				t.Fatalf("Save = %v", err)
			}
			if res.EpistemicStatus != domain.EpistemicObservation || !res.EpistemicStatusLowered {
				t.Errorf("epistemic = %q lowered %v, want observation and lowered", res.EpistemicStatus, res.EpistemicStatusLowered)
			}
			got := h.get(t, res.MemoryID)
			if len(got.Evidence) != 1 || got.Evidence[0].Kind != tc.wantKind ||
				got.Evidence[0].Origin != domain.EvidenceOriginAgent {
				t.Errorf("get Evidence = %+v, want one %s with origin agent", got.Evidence, tc.wantKind)
			}
		})
	}
}

// T62: a client that sends origin='trusted_client' on a command_result through
// the agent entry point cannot claim the trusted origin: the core assigns
// origin='agent' and stores uncaptured_command, which is not verifiable (S3).
func TestE3EvidenceT62AgentCannotClaimTrustedOrigin(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	input := commandEvidence(0, time.Date(2026, 12, 30, 10, 0, 0, 0, time.UTC))
	input.Origin = domain.EvidenceOriginTrustedClient
	req := completeSave("t62", "El motor de base de datos es SQLite.", folder)
	req.EpistemicStatus = domain.EpistemicVerifiedFact
	req.Evidence = []EvidenceInput{input}
	res, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if res.EpistemicStatus != domain.EpistemicObservation || !res.EpistemicStatusLowered {
		t.Errorf("epistemic = %q lowered %v, want observation and lowered", res.EpistemicStatus, res.EpistemicStatusLowered)
	}
	got := h.get(t, res.MemoryID)
	if len(got.Evidence) != 1 {
		t.Fatalf("get Evidence = %+v, want one row", got.Evidence)
	}
	if got.Evidence[0].Kind != domain.EvidenceUncapturedCommand || got.Evidence[0].Origin != domain.EvidenceOriginAgent {
		t.Errorf("stored evidence = kind %q origin %q, want uncaptured_command and agent",
			got.Evidence[0].Kind, got.Evidence[0].Origin)
	}
}

// T22: a file_excerpt whose fingerprint does not match the file, or whose
// excerpt is not literally in the file, is not verifiable and verified_fact is
// lowered; a matching excerpt with its fingerprint keeps verified_fact (S3).
func TestE3EvidenceT22FileExcerptFingerprintMismatchDoesNotVerify(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	file := filepath.Join(folder, "doc.txt")
	if err := os.WriteFile(file, []byte("func f() {}\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	good := evidenceFingerprint(t, file)

	t.Run("matching fingerprint and excerpt verifies", func(t *testing.T) {
		req := completeSave("t22-good", "La funcion f existe.", folder)
		req.EpistemicStatus = domain.EpistemicVerifiedFact
		req.Evidence = []EvidenceInput{fileExcerptEvidence("doc.txt", "abc123", "func f() {}", good)}
		res, err := h.agentSave(t, req)
		if err != nil {
			t.Fatalf("Save = %v", err)
		}
		if res.EpistemicStatus != domain.EpistemicVerifiedFact || res.EpistemicStatusLowered {
			t.Errorf("epistemic = %q lowered %v, want verified_fact and not lowered", res.EpistemicStatus, res.EpistemicStatusLowered)
		}
		got := h.get(t, res.MemoryID)
		if len(got.Evidence) != 1 || got.Evidence[0].Kind != domain.EvidenceFileExcerpt ||
			got.Evidence[0].Origin != domain.EvidenceOriginAgent || got.Evidence[0].Fingerprint != good {
			t.Errorf("get Evidence = %+v, want the stored file_excerpt", got.Evidence)
		}
	})

	t.Run("mismatched fingerprint does not verify", func(t *testing.T) {
		req := completeSave("t22-bad-fp", "La funcion f existe en el archivo.", folder)
		req.EpistemicStatus = domain.EpistemicVerifiedFact
		req.Evidence = []EvidenceInput{fileExcerptEvidence("doc.txt", "abc123", "func f() {}", strings.Repeat("0", 64))}
		res, err := h.agentSave(t, req)
		if err != nil {
			t.Fatalf("Save = %v", err)
		}
		if res.EpistemicStatus != domain.EpistemicObservation || !res.EpistemicStatusLowered {
			t.Errorf("epistemic = %q lowered %v, want observation and lowered", res.EpistemicStatus, res.EpistemicStatusLowered)
		}
		got := h.get(t, res.MemoryID)
		if len(got.Evidence) != 1 || got.Evidence[0].Kind != domain.EvidenceFileExcerpt {
			t.Errorf("get Evidence = %+v, want the evidence stored as not verifiable", got.Evidence)
		}
		if got.EpistemicStatus != domain.EpistemicObservation {
			t.Errorf("get EpistemicStatus = %q, want observation", got.EpistemicStatus)
		}
	})

	t.Run("excerpt not literally in the file does not verify", func(t *testing.T) {
		req := completeSave("t22-missing-excerpt", "Otra cosa.", folder)
		req.EpistemicStatus = domain.EpistemicVerifiedFact
		req.Evidence = []EvidenceInput{fileExcerptEvidence("doc.txt", "abc123", "func g() {}", good)}
		res, err := h.agentSave(t, req)
		if err != nil {
			t.Fatalf("Save = %v", err)
		}
		if res.EpistemicStatus != domain.EpistemicObservation || !res.EpistemicStatusLowered {
			t.Errorf("epistemic = %q lowered %v, want observation and lowered", res.EpistemicStatus, res.EpistemicStatusLowered)
		}
	})

	t.Run("absent excerpt field is invalid input", func(t *testing.T) {
		req := completeSave("t22-no-excerpt", "Otra cosa.", folder)
		req.EpistemicStatus = domain.EpistemicVerifiedFact
		req.Evidence = []EvidenceInput{fileExcerptEvidence("doc.txt", "abc123", "   ", good)}
		_, err := h.agentSave(t, req)
		requireCode(t, err, domain.CodeInvalidInput, "excerpt")
	})
}

// T128: a url evidence with source_name, source_version and retrieved_at is
// never verifiable, so verified_fact is stored as observation and the answer
// declares the lowering; the optional fields are kept (S3, §6).
func TestE3EvidenceT128URLEvidenceIsNeverVerifiable(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	retrieved := time.Date(2026, 12, 29, 8, 30, 0, 0, time.UTC)
	input := EvidenceInput{
		Kind:          domain.EvidenceURL,
		URL:           "https://pkg.go.dev/database/sql",
		Excerpt:       "short excerpt",
		SourceName:    "database/sql",
		SourceVersion: "go1.27",
		RetrievedAt:   &retrieved,
	}
	req := completeSave("t128", "La biblioteca database/sql existe.", folder)
	req.EpistemicStatus = domain.EpistemicVerifiedFact
	req.Evidence = []EvidenceInput{input}
	res, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if res.EpistemicStatus != domain.EpistemicObservation || !res.EpistemicStatusLowered {
		t.Errorf("epistemic = %q lowered %v, want observation and lowered", res.EpistemicStatus, res.EpistemicStatusLowered)
	}
	got := h.get(t, res.MemoryID)
	if len(got.Evidence) != 1 {
		t.Fatalf("get Evidence = %+v, want one row", got.Evidence)
	}
	e := got.Evidence[0]
	if e.Kind != domain.EvidenceURL || e.URL != input.URL || e.SourceName != "database/sql" ||
		e.SourceVersion != "go1.27" || e.RetrievedAt == nil || !e.RetrievedAt.Equal(retrieved) {
		t.Errorf("stored url evidence = %+v, want url with source_name, source_version and retrieved_at", e)
	}
}

// T53: an update that asks for verified_fact without verifiable evidence for
// the new version stores the new version lowered and reports
// epistemic_status_lowered (S3, §6).
func TestE3EvidenceT53UpdateVerifiedFactWithoutVerifiableEvidenceIsLowered(t *testing.T) {
	h := newT5(t)
	saved := h.saveOne(t, "t53", "El motor de base de datos es SQLite.")

	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t53-update",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("El motor de base de datos es SQLite 3."),
		EpistemicStatus: ptr(domain.EpistemicVerifiedFact),
	})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	if res.Version != 2 || res.UnchangedVersion {
		t.Fatalf("Update = version %d unchanged %v, want a new version 2", res.Version, res.UnchangedVersion)
	}
	if res.EpistemicStatus != domain.EpistemicInference || !res.EpistemicStatusLowered {
		t.Errorf("epistemic = %q lowered %v, want inference and lowered", res.EpistemicStatus, res.EpistemicStatusLowered)
	}
	if got := h.get(t, saved.MemoryID); got.EpistemicStatus != domain.EpistemicInference {
		t.Errorf("get EpistemicStatus = %q, want inference", got.EpistemicStatus)
	}

	// A content change of a verified_fact memory re-evaluates the new version
	// even when the update does not send epistemic_status again: the new
	// version has no verifiable evidence of its own and is lowered.
	trustedSaved, err := h.trustedSave(t, SaveRequest{
		IdempotencyKey:  "t53-base",
		Content:         "El motor de base de datos es SQLite y admite FTS5.",
		Source:          "agent",
		Scope:           domain.ScopeProject,
		Path:            h.folder(t, "notes-2"),
		MemoryType:      domain.MemoryTypeSemantic,
		RetrievalCue:    "cuando se pregunte por el motor",
		Relevance:       "evita repetir la investigacion",
		EpistemicStatus: domain.EpistemicVerifiedFact,
		Evidence:        []EvidenceInput{commandEvidence(0, time.Date(2026, 12, 30, 10, 0, 0, 0, time.UTC))},
	})
	if err != nil {
		t.Fatalf("trusted Save = %v", err)
	}
	if trustedSaved.EpistemicStatus != domain.EpistemicVerifiedFact {
		t.Fatalf("trusted Save EpistemicStatus = %q, want verified_fact", trustedSaved.EpistemicStatus)
	}
	inherited, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "t53-content",
		MemoryID:        trustedSaved.MemoryID,
		ExpectedVersion: 1,
		Content:         ptr("El motor de base de datos es SQLite 3.50."),
	})
	if err != nil {
		t.Fatalf("Update changing content = %v", err)
	}
	if inherited.Version != 2 || inherited.EpistemicStatus != domain.EpistemicInference || !inherited.EpistemicStatusLowered {
		t.Errorf("inherited update = version %d epistemic %q lowered %v, want version 2 inference and lowered",
			inherited.Version, inherited.EpistemicStatus, inherited.EpistemicStatusLowered)
	}

	// With verifiable evidence supplied by the trusted client the new version
	// keeps verified_fact, added at the new version.
	res, err = h.trustedUpdate(t, UpdateRequest{
		IdempotencyKey:  "t53-verified",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 2,
		EpistemicStatus: ptr(domain.EpistemicVerifiedFact),
		Evidence:        []EvidenceInput{commandEvidence(0, time.Date(2026, 12, 30, 10, 0, 0, 0, time.UTC))},
	})
	if err != nil {
		t.Fatalf("trusted Update = %v", err)
	}
	if res.Version != 3 || res.UnchangedVersion {
		t.Fatalf("trusted Update = version %d unchanged %v, want version 3", res.Version, res.UnchangedVersion)
	}
	if res.EpistemicStatus != domain.EpistemicVerifiedFact || res.EpistemicStatusLowered {
		t.Errorf("epistemic = %q lowered %v, want verified_fact and not lowered", res.EpistemicStatus, res.EpistemicStatusLowered)
	}
	got := h.get(t, saved.MemoryID)
	if len(got.Evidence) != 1 || got.Evidence[0].AddedAtVersion != 3 ||
		got.Evidence[0].Origin != domain.EvidenceOriginTrustedClient {
		t.Errorf("get Evidence = %+v, want one command_result added at version 3", got.Evidence)
	}
}

// S3: adding evidence later creates no version; if the version declares
// verified_fact and no verifiable evidence remains, it is lowered and the
// answer declares it, without changing provenance_level or authority.
func TestE3EvidenceAddingEvidenceReevaluatesVerifiedFactWithoutNewVersion(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	file := filepath.Join(folder, "doc.txt")
	if err := os.WriteFile(file, []byte("func f() {}\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	req := completeSave("reeval", "La funcion f existe.", folder)
	req.EpistemicStatus = domain.EpistemicVerifiedFact
	req.Evidence = []EvidenceInput{fileExcerptEvidence("doc.txt", "abc123", "func f() {}", evidenceFingerprint(t, file))}
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if saved.EpistemicStatus != domain.EpistemicVerifiedFact {
		t.Fatalf("Save EpistemicStatus = %q, want verified_fact", saved.EpistemicStatus)
	}
	before := h.get(t, saved.MemoryID)

	// The file changes: the stored excerpt no longer matches. Adding evidence
	// re-evaluates verified_fact, creates no version and keeps provenance and
	// authority. An empty content pointer keeps the content unchanged.
	if err := os.WriteFile(file, []byte("func f() { changed() }\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	res, err := h.agentUpdate(t, UpdateRequest{
		IdempotencyKey:  "reeval-add",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Evidence:        []EvidenceInput{reportEvidence("additional report")},
	})
	if err != nil {
		t.Fatalf("Update = %v", err)
	}
	if !res.UnchangedVersion || res.Version != 1 {
		t.Errorf("Update = version %d unchanged %v, want unchanged version 1", res.Version, res.UnchangedVersion)
	}
	if res.EpistemicStatus != domain.EpistemicObservation || !res.EpistemicStatusLowered {
		t.Errorf("epistemic = %q lowered %v, want observation and lowered", res.EpistemicStatus, res.EpistemicStatusLowered)
	}
	if res.ProvenanceLevel != before.ProvenanceLevel || res.Authority != before.Authority {
		t.Errorf("provenance/authority = %q/%q, want %q/%q unchanged",
			res.ProvenanceLevel, res.Authority, before.ProvenanceLevel, before.Authority)
	}
	after := h.get(t, saved.MemoryID)
	if after.Version != 1 || len(after.Evidence) != 2 {
		t.Errorf("get = version %d evidence %d, want version 1 with two evidence rows", after.Version, len(after.Evidence))
	}
	for _, e := range after.Evidence {
		if e.AddedAtVersion != 1 {
			t.Errorf("evidence added_at_version = %d, want 1", e.AddedAtVersion)
		}
	}
	if after.EpistemicStatus != domain.EpistemicObservation {
		t.Errorf("get EpistemicStatus = %q, want observation", after.EpistemicStatus)
	}
	if after.ProvenanceLevel != before.ProvenanceLevel || after.Authority != before.Authority {
		t.Errorf("get provenance/authority changed: %q/%q -> %q/%q",
			before.ProvenanceLevel, before.Authority, after.ProvenanceLevel, after.Authority)
	}
}

// S3: adding evidence never raises observation, inference or hypothesis to
// verified_fact on its own.
func TestE3EvidenceAddingEvidenceNeverRaisesEpistemicStatus(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("noraise", "El motor de base de datos es SQLite.", folder)
	req.EpistemicStatus = domain.EpistemicObservation
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	res, err := h.trustedUpdate(t, UpdateRequest{
		IdempotencyKey:  "noraise-add",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Evidence:        []EvidenceInput{commandEvidence(0, time.Date(2026, 12, 30, 10, 0, 0, 0, time.UTC))},
	})
	if err != nil {
		t.Fatalf("trusted Update = %v", err)
	}
	if !res.UnchangedVersion || res.Version != 1 {
		t.Errorf("Update = version %d unchanged %v, want unchanged version 1", res.Version, res.UnchangedVersion)
	}
	if res.EpistemicStatus != domain.EpistemicObservation || res.EpistemicStatusLowered {
		t.Errorf("epistemic = %q lowered %v, want observation and not lowered", res.EpistemicStatus, res.EpistemicStatusLowered)
	}

	// Raising to verified_fact needs an update that asks for it together with
	// verifiable evidence for the new version (S3).
	raised, err := h.trustedUpdate(t, UpdateRequest{
		IdempotencyKey:  "noraise-raise",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		EpistemicStatus: ptr(domain.EpistemicVerifiedFact),
		Evidence:        []EvidenceInput{commandEvidence(0, time.Date(2026, 12, 30, 10, 0, 0, 0, time.UTC))},
	})
	if err != nil {
		t.Fatalf("trusted Update raising = %v", err)
	}
	if raised.Version != 2 || raised.UnchangedVersion {
		t.Fatalf("raising Update = version %d unchanged %v, want version 2", raised.Version, raised.UnchangedVersion)
	}
	if raised.EpistemicStatus != domain.EpistemicVerifiedFact || raised.EpistemicStatusLowered {
		t.Errorf("epistemic = %q lowered %v, want verified_fact and not lowered", raised.EpistemicStatus, raised.EpistemicStatusLowered)
	}
	got := h.get(t, saved.MemoryID)
	if got.Version != 2 || got.EpistemicStatus != domain.EpistemicVerifiedFact || len(got.Evidence) != 2 {
		t.Errorf("get = version %d epistemic %q evidence %d, want version 2 verified_fact with two rows",
			got.Version, got.EpistemicStatus, len(got.Evidence))
	}
	if got.Evidence[1].AddedAtVersion != 2 || got.Evidence[1].Origin != domain.EvidenceOriginTrustedClient {
		t.Errorf("new evidence = %+v, want trusted_client at version 2", got.Evidence[1])
	}
}

// T33b (D-E3-5): an exact duplicate saved with evidence adds that evidence to
// the existing memory, still creates no memory or version, still answers
// duplicate_of and does not change provenance_level or authority. A duplicate
// saved by an agent with command_result evidence never makes the existing
// memory a verified fact (S4, §11).
func TestE3EvidenceT33bDuplicateSaveAddsEvidenceWithoutNewMemoryOrVersion(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	first, err := h.agentSave(t, completeSave("t33b-1", "El motor de base de datos usa SQLite.", folder))
	if err != nil {
		t.Fatalf("Save first = %v", err)
	}
	before := h.get(t, first.MemoryID)

	dupReq := completeSave("t33b-2", "  el MOTOR de base de datos usa sqlite. ", folder)
	dupReq.Evidence = []EvidenceInput{commandEvidence(0, time.Date(2026, 12, 30, 10, 0, 0, 0, time.UTC))}
	dup, err := h.agentSave(t, dupReq)
	if err != nil {
		t.Fatalf("Save duplicate = %v", err)
	}
	if dup.DuplicateOf != first.MemoryID || !dup.MemoryID.IsEmpty() {
		t.Errorf("duplicate = %+v, want duplicate_of %q and no new memory", dup, first.MemoryID)
	}
	after := h.get(t, first.MemoryID)
	if after.Version != 1 {
		t.Errorf("existing memory version = %d, want 1: evidence creates no version", after.Version)
	}
	if len(after.Evidence) != 1 || after.Evidence[0].Kind != domain.EvidenceUncapturedCommand ||
		after.Evidence[0].Origin != domain.EvidenceOriginAgent || after.Evidence[0].AddedAtVersion != 1 {
		t.Errorf("existing evidence = %+v, want the agent command stored as uncaptured_command at version 1", after.Evidence)
	}
	if after.EpistemicStatus != before.EpistemicStatus {
		t.Errorf("EpistemicStatus = %q, want %q: an agent command_result never verifies a fact",
			after.EpistemicStatus, before.EpistemicStatus)
	}
	if after.ProvenanceLevel != before.ProvenanceLevel || after.Authority != before.Authority {
		t.Errorf("existing provenance/authority changed: %q/%q -> %q/%q",
			before.ProvenanceLevel, before.Authority, after.ProvenanceLevel, after.Authority)
	}
	if got := countRows(t, openRawDB(t, h.dbPath), "memories"); got != 1 {
		t.Errorf("memories = %d, want 1", got)
	}
	if got := countRows(t, openRawDB(t, h.dbPath), "memory_versions"); got != 1 {
		t.Errorf("memory_versions = %d, want 1", got)
	}

	// The same duplicate with a trusted command_result still does not raise
	// observation to verified_fact.
	trustedReq := completeSave("t33b-3", "El motor de base de datos usa SQLite.", folder)
	trustedReq.Evidence = []EvidenceInput{commandEvidence(0, time.Date(2026, 12, 30, 10, 0, 0, 0, time.UTC))}
	trustedDup, err := h.trustedSave(t, trustedReq)
	if err != nil {
		t.Fatalf("trusted Save duplicate = %v", err)
	}
	if trustedDup.DuplicateOf != first.MemoryID {
		t.Errorf("DuplicateOf = %q, want %q", trustedDup.DuplicateOf, first.MemoryID)
	}
	final := h.get(t, first.MemoryID)
	if len(final.Evidence) != 2 || final.Evidence[1].Origin != domain.EvidenceOriginTrustedClient {
		t.Errorf("evidence = %+v, want the second row from the trusted client", final.Evidence)
	}
	if final.EpistemicStatus != domain.EpistemicObservation {
		t.Errorf("EpistemicStatus = %q, want observation: adding evidence never raises it", final.EpistemicStatus)
	}
}

// T129: a url evidence whose excerpt contains a secret is filtered, the answer
// reports field and kind, and the secret value is never stored (S3, §7).
func TestE3EvidenceT129SecretInURLEvidenceExcerptIsFiltered(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	secret := fakeSecrets()[port.SecretPassword]
	req := completeSave("t129", "La biblioteca existe.", folder)
	req.Evidence = []EvidenceInput{{
		Kind:    domain.EvidenceURL,
		URL:     "https://example.invalid/docs",
		Excerpt: "docs example password = " + secret,
	}}
	res, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if !containsMarker(res.SecretMarkers, "evidence", port.SecretPassword) {
		t.Errorf("SecretMarkers = %+v, want evidence/password", res.SecretMarkers)
	}
	assertSecretAbsentFromValue(t, "SaveResult", res, secret)
	got := h.get(t, res.MemoryID)
	if len(got.Evidence) != 1 || !strings.Contains(got.Evidence[0].Excerpt, "[secret:password]") {
		t.Errorf("get Evidence = %+v, want the typed marker in the excerpt", got.Evidence)
	}
	assertSecretAbsentFromValue(t, "GetResult", got, secret)
	assertSecretAbsentFromStore(t, h.dbPath, secret)
}

// T16b (evidence part): a secret in the excerpt or the command of evidence is
// replaced by its typed marker, the response reports field and kind, and the
// value never reaches the store or an answer (S3, §7).
func TestE3EvidenceT16bSecretInExcerptAndCommandIsMarked(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	secret := fakeSecrets()[port.SecretToken]
	file := filepath.Join(folder, "doc.txt")
	if err := os.WriteFile(file, []byte("excerpt body\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	at := time.Date(2026, 12, 30, 10, 0, 0, 0, time.UTC)

	t.Run("secret in file_excerpt excerpt", func(t *testing.T) {
		req := completeSave("t16b-excerpt", "La funcion f existe.", folder)
		req.Evidence = []EvidenceInput{fileExcerptEvidence("doc.txt", "abc123",
			"body token = "+secret, evidenceFingerprint(t, file))}
		res, err := h.agentSave(t, req)
		if err != nil {
			t.Fatalf("Save = %v", err)
		}
		if !containsMarker(res.SecretMarkers, "evidence", port.SecretToken) {
			t.Errorf("SecretMarkers = %+v, want evidence/token", res.SecretMarkers)
		}
		assertSecretAbsentFromValue(t, "SaveResult", res, secret)
		got := h.get(t, res.MemoryID)
		if len(got.Evidence) != 1 || !strings.Contains(got.Evidence[0].Excerpt, "[secret:token]") {
			t.Errorf("get Evidence = %+v, want the typed marker in the excerpt", got.Evidence)
		}
		assertSecretAbsentFromValue(t, "GetResult", got, secret)
		assertSecretAbsentFromStore(t, h.dbPath, secret)
	})

	t.Run("secret in command_result command", func(t *testing.T) {
		input := commandEvidence(0, at)
		input.Command = "curl -H token=" + secret
		req := completeSave("t16b-command", "El motor de base de datos es SQLite.", folder)
		req.Evidence = []EvidenceInput{input}
		res, err := h.trustedSave(t, req)
		if err != nil {
			t.Fatalf("trusted Save = %v", err)
		}
		if !containsMarker(res.SecretMarkers, "evidence", port.SecretToken) {
			t.Errorf("SecretMarkers = %+v, want evidence/token", res.SecretMarkers)
		}
		assertSecretAbsentFromValue(t, "SaveResult", res, secret)
		got := h.get(t, res.MemoryID)
		if len(got.Evidence) != 1 || !strings.Contains(got.Evidence[0].Command, "[secret:token]") {
			t.Errorf("get Evidence = %+v, want the typed marker in the command", got.Evidence)
		}
		assertSecretAbsentFromValue(t, "GetResult", got, secret)
		assertSecretAbsentFromStore(t, h.dbPath, secret)
	})
}

// S1: evidence is stored at the current version without creating a version and
// never changes provenance_level or raises authority; get returns it.
func TestE3EvidenceNeverCreatesVersionOrChangesAuthority(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("auth-ev", "El motor de base de datos es SQLite.", folder)
	req.Evidence = []EvidenceInput{reportEvidence("a report")}
	res, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if res.Version != 1 || res.ProvenanceLevel != domain.ProvenanceDeclared || res.Authority != domain.AuthorityAgentDeclared {
		t.Errorf("Save = version %d provenance %q authority %q, want 1/declared/agent_declared",
			res.Version, res.ProvenanceLevel, res.Authority)
	}
	got := h.get(t, res.MemoryID)
	if got.Version != 1 || len(got.Evidence) != 1 || got.Evidence[0].Kind != domain.EvidenceReport {
		t.Errorf("get = version %d evidence %+v, want version 1 with one report", got.Version, got.Evidence)
	}
	if got.ProvenanceLevel != domain.ProvenanceDeclared || got.Authority != domain.AuthorityAgentDeclared {
		t.Errorf("get provenance/authority = %q/%q, want declared/agent_declared", got.ProvenanceLevel, got.Authority)
	}
	if hist := h.history(t, res.MemoryID); len(hist.Versions) != 1 {
		t.Errorf("history versions = %d, want 1", len(hist.Versions))
	}

	// Evidence added by update creates no version either.
	upd, err := h.trustedUpdate(t, UpdateRequest{
		IdempotencyKey:  "auth-ev-add",
		MemoryID:        res.MemoryID,
		ExpectedVersion: 1,
		Evidence:        []EvidenceInput{urlEvidence("https://example.invalid/docs")},
	})
	if err != nil {
		t.Fatalf("trusted Update = %v", err)
	}
	if !upd.UnchangedVersion || upd.Version != 1 {
		t.Errorf("Update = version %d unchanged %v, want unchanged version 1", upd.Version, upd.UnchangedVersion)
	}
	if upd.ProvenanceLevel != domain.ProvenanceDeclared || upd.Authority != domain.AuthorityAgentDeclared {
		t.Errorf("Update provenance/authority = %q/%q, want declared/agent_declared", upd.ProvenanceLevel, upd.Authority)
	}
	if got := h.get(t, res.MemoryID); len(got.Evidence) != 2 {
		t.Errorf("get Evidence = %d rows, want 2", len(got.Evidence))
	}
	if hist := h.history(t, res.MemoryID); len(hist.Versions) != 1 {
		t.Errorf("history versions = %d, want 1", len(hist.Versions))
	}
}

// D1/D-E3-7: inputs of later slices stay refused with invalid_input naming the
// field (S5, S7). Relationships are admitted by save since E3T7; update still
// refuses them, and code_state is still a later-slice input everywhere.
func TestE3EvidenceLaterSliceInputsStayRefused(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("later-save", "El motor de base de datos es SQLite.", folder)
	req.CodeState = "main.go"
	_, err := h.agentSave(t, req)
	requireCode(t, err, domain.CodeInvalidInput, "code_state")

	saved := h.saveOne(t, "later-upd", "El motor de base de datos es SQLite.")
	upd := UpdateRequest{
		IdempotencyKey:  "later-upd-1",
		MemoryID:        saved.MemoryID,
		ExpectedVersion: 1,
		Relationships:   []RelationshipInput{{Type: "relates_to", ToMemoryID: "m-1"}},
	}
	_, err = h.agentUpdate(t, upd)
	requireCode(t, err, domain.CodeInvalidInput, "relationships")
}

// EvidenceView must carry the stored evidence shape; this pins the public
// result field of get.
func TestE3EvidenceGetResultCarriesEvidence(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("get-ev", "El motor de base de datos es SQLite.", folder)
	req.Evidence = []EvidenceInput{reportEvidence("report text")}
	saved, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	got := h.get(t, saved.MemoryID)
	if !reflect.DeepEqual(evidenceKinds(got.Evidence), []domain.EvidenceKind{domain.EvidenceReport}) {
		t.Errorf("get Evidence = %+v, want one report", got.Evidence)
	}
}
