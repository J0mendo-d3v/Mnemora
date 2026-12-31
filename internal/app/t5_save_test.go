package app

import (
	"context"
	"errors"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// T01: a complete save is active, version 1, with UUIDv7 ids and the actor
// and computed authority recorded (S2, S7, S12).
func TestT5SaveCompleteIsActiveWithProvenanceAndAuthority(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("save-1", "El motor de base de datos es SQLite.", folder)

	res, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	validateUUIDv7(t, "memory_id", res.MemoryID)
	if res.ProjectID == "" {
		t.Fatal("ProjectID is empty for a project-scoped save")
	}
	validateUUIDv7(t, "project_id", res.ProjectID)
	if res.Status != domain.StatusActive {
		t.Errorf("Status = %q, want active", res.Status)
	}
	if res.Version != 1 {
		t.Errorf("Version = %d, want 1", res.Version)
	}
	if res.ProvenanceLevel != domain.ProvenanceDeclared {
		t.Errorf("ProvenanceLevel = %q, want declared", res.ProvenanceLevel)
	}
	if res.Authority != domain.AuthorityAgentDeclared {
		t.Errorf("Authority = %q, want agent_declared", res.Authority)
	}
	if res.EpistemicStatus != domain.EpistemicObservation {
		t.Errorf("EpistemicStatus = %q, want observation", res.EpistemicStatus)
	}
	if res.EpistemicStatusLowered {
		t.Error("EpistemicStatusLowered = true, want false")
	}
	if res.DecisionConfirmation != domain.DecisionNotApplicable {
		t.Errorf("DecisionConfirmation = %q, want not_applicable", res.DecisionConfirmation)
	}
	if len(res.MissingFields) != 0 {
		t.Errorf("MissingFields = %v, want empty", res.MissingFields)
	}
	if len(res.EmptyFields) != 2 || res.EmptyFields[0] != "entities" || res.EmptyFields[1] != "evidence" {
		t.Errorf("EmptyFields = %v, want [entities evidence]", res.EmptyFields)
	}
	if len(res.SecretMarkers) != 0 {
		t.Errorf("SecretMarkers = %+v, want none", res.SecretMarkers)
	}
	if !res.ProjectCreated {
		t.Error("ProjectCreated = false, want true for the first save in a new folder")
	}

	// The actor and the worktree are recorded and readable through get.
	got := h.get(t, res.MemoryID)
	if got.Version != 1 || got.Status != domain.StatusActive {
		t.Errorf("get status/version = %q/%d, want active/1", got.Status, got.Version)
	}
	if got.Content != req.Content {
		t.Errorf("get Content = %q, want %q", got.Content, req.Content)
	}
	if got.WorktreePath != "" {
		t.Errorf("get WorktreePath = %q, want empty for a folder without Git", got.WorktreePath)
	}
	hist := h.history(t, res.MemoryID)
	if len(hist.Versions) != 1 {
		t.Fatalf("history versions = %d, want 1", len(hist.Versions))
	}
	v := hist.Versions[0]
	if v.Number != 1 {
		t.Errorf("version number = %d, want 1", v.Number)
	}
	if v.ActorKind != domain.ActorAgent || v.AgentID != "agent-1" || v.DeviceID != "device-1" {
		t.Errorf("recorded actor = %q agent %q device %q, want agent agent-1 device-1", v.ActorKind, v.AgentID, v.DeviceID)
	}
	if v.PersonID != "" {
		t.Errorf("agent record carries person_id %q", v.PersonID)
	}
	if v.ProvenanceLevel != domain.ProvenanceDeclared {
		t.Errorf("history origin provenance = %q, want declared", v.ProvenanceLevel)
	}
	if !v.AgentIDUnverified {
		t.Error("AgentIDUnverified = false, want true: agent_id is informed by the client, not verified")
	}

	// Trusted client entry records a person and no agent id (D8).
	personReq := completeSave("save-2", "La persona prefiere tablas normalizadas.", folder)
	personRes, err := h.trustedSave(t, personReq)
	if err != nil {
		t.Fatalf("trusted Save = %v", err)
	}
	if personRes.ProjectID != res.ProjectID {
		t.Errorf("second save in the same folder gave project %q, want %q", personRes.ProjectID, res.ProjectID)
	}
	if personRes.ProjectCreated {
		t.Error("ProjectCreated = true for a folder already linked")
	}
	pv := h.history(t, personRes.MemoryID).Versions[0]
	if pv.ActorKind != domain.ActorPerson || pv.PersonID != "person-1" || pv.DeviceID != "device-1" || pv.AgentID != "" {
		t.Errorf("person record = kind %q person %q agent %q device %q", pv.ActorKind, pv.PersonID, pv.AgentID, pv.DeviceID)
	}
	if pv.AgentIDUnverified {
		t.Error("AgentIDUnverified = true for a person record")
	}
}

// T11: save without content, scope or source is invalid_input naming the field
// and writes nothing (S11).
func TestT5SaveRejectsMissingContentScopeOrSource(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	cases := []struct {
		name  string
		shape func(*SaveRequest)
		field string
	}{
		{"content absent", func(r *SaveRequest) { r.Content = "" }, "content"},
		{"content whitespace", func(r *SaveRequest) { r.Content = " \t\n " }, "content"},
		{"scope absent", func(r *SaveRequest) { r.Scope = "" }, "scope"},
		{"scope unknown", func(r *SaveRequest) { r.Scope = "team" }, "scope"},
		{"source absent", func(r *SaveRequest) { r.Source = "" }, "source"},
		{"source whitespace", func(r *SaveRequest) { r.Source = "   " }, "source"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			req := completeSave("missing-"+tc.name, "contenido valido", folder)
			tc.shape(&req)
			_, err := h.agentSave(t, req)
			requireCode(t, err, domain.CodeInvalidInput, tc.field)
		})
	}
	assertStoreEmpty(t, h.dbPath)
}

// T09: authority as input is invalid_input and writes nothing (S7, S12).
func TestT5SaveRejectsAuthorityAsInput(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("authority-1", "contenido valido", folder)
	req.Authority = "user_confirmed"
	_, err := h.agentSave(t, req)
	requireCode(t, err, domain.CodeInvalidInput, "authority")
	assertStoreEmpty(t, h.dbPath)

	req = completeSave("authority-2", "contenido valido", folder)
	req.Authority = "agent_declared"
	_, err = h.trustedSave(t, req)
	requireCode(t, err, domain.CodeInvalidInput, "authority")
	assertStoreEmpty(t, h.dbPath)
}

// D1: inputs of later slices are never silently ignored; each is rejected
// naming the field and saying it is not available yet (S11, S12).
func TestT5SaveRejectsLaterSliceInputsNamingTheField(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	cases := []struct {
		name  string
		shape func(*SaveRequest)
		field string
	}{
		{"code_state", func(r *SaveRequest) { r.CodeState = "main.go" }, "code_state"},
		{"code_state_subscript", func(r *SaveRequest) { r.CodeState = "a main.go" }, "code_state"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			req := completeSave("later-"+tc.name, "contenido valido", folder)
			tc.shape(&req)
			_, err := h.agentSave(t, req)
			requireCode(t, err, domain.CodeInvalidInput, tc.field)
			var de *domain.Error
			if !errors.As(err, &de) {
				t.Fatalf("err = %v, want *domain.Error", err)
			}
			if de.Data["available"] != false {
				t.Errorf("error data = %+v, want available=false", de.Data)
			}

			// A trusted client is refused exactly the same way in E1.
			_, err = h.trustedSave(t, req)
			requireCode(t, err, domain.CodeInvalidInput, tc.field)
		})
	}
	// An agent asking global scope proposes the move and keeps the memory in
	// its project (E3T4, T07). Since E3T5 the trusted client saves directly in
	// global scope with its own confirm_global (T08); that path is covered by
	// TestT08TrustedSaveGlobalScopeConfirmsAndIsVisible.
	global := completeSave("later-scope-global", "contenido valido", folder)
	global.Scope = domain.ScopeGlobal
	_, err := h.agentSave(t, global)
	if err != nil {
		t.Fatalf("agent Save(global) = %v, want a proposal in its project", err)
	}
	if countRows(t, openRawDB(t, h.dbPath), "memories") != 1 {
		t.Fatalf("agent global save stored %d memories, want the one in its project", countRows(t, openRawDB(t, h.dbPath), "memories"))
	}
}

// D4, §15: provenance_level selected or cited are accepted as input only
// through the trusted client, the only path that confirms or cites; the agent
// entry point gets forbidden for both (T10). Only declared (or absent) is
// accepted for an agent.
func TestT5SaveRefusesSelectedAndCitedProvenance(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	for _, level := range []domain.ProvenanceLevel{domain.ProvenanceSelected, domain.ProvenanceCited} {
		req := completeSave("prov-agent-"+string(level), "contenido valido", folder)
		req.ProvenanceLevel = level
		_, err := h.agentSave(t, req)
		requireCode(t, err, domain.CodeForbidden, "provenance_level")
	}
	assertStoreEmpty(t, h.dbPath)

	// The trusted path accepts both: selected stores its own origin, cited is
	// stored as a citation (T45, T141).
	for _, level := range []domain.ProvenanceLevel{domain.ProvenanceSelected, domain.ProvenanceCited} {
		req := completeSave("prov-trusted-"+string(level), "contenido valido numero "+string(level), folder)
		req.ProvenanceLevel = level
		res, err := h.trustedSave(t, req)
		if err != nil {
			t.Fatalf("trusted Save(%s) = %v", level, err)
		}
		if res.ProvenanceLevel != level {
			t.Errorf("trusted Save(%s) provenance = %q, want %q", level, res.ProvenanceLevel, level)
		}
	}

	// declared is accepted and stays declared.
	req := completeSave("prov-declared", "contenido valido", folder)
	req.ProvenanceLevel = domain.ProvenanceDeclared
	res, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save declared = %v", err)
	}
	if res.ProvenanceLevel != domain.ProvenanceDeclared || res.Authority != domain.AuthorityAgentDeclared {
		t.Errorf("provenance/authority = %q/%q, want declared/agent_declared", res.ProvenanceLevel, res.Authority)
	}
}

// T12: save without retrieval_cue is preliminary with missing_fields; the rest
// of the expected fields and the optional confidence follow §15 (S6, S11).
func TestT5SavePreliminaryAndMissingFields(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")

	// T12 exact case: only retrieval_cue absent.
	req := completeSave("cue-1", "El motor de base de datos es SQLite.", folder)
	req.RetrievalCue = ""
	res, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if res.Status != domain.StatusPreliminary {
		t.Errorf("Status = %q, want preliminary", res.Status)
	}
	if !reflect.DeepEqual(res.MissingFields, []string{"retrieval_cue"}) {
		t.Errorf("MissingFields = %#v, want [retrieval_cue]", res.MissingFields)
	}
	if got := h.get(t, res.MemoryID); got.Status != domain.StatusPreliminary {
		t.Errorf("get Status = %q, want preliminary", got.Status)
	} else if !reflect.DeepEqual(got.MissingFields, []string{"retrieval_cue"}) {
		t.Errorf("get MissingFields = %#v, want [retrieval_cue]", got.MissingFields)
	}

	// All four expected fields absent, in the order of §15.
	req = completeSave("cue-2", "Sin campos esperados.", folder)
	req.MemoryType = ""
	req.RetrievalCue = ""
	req.EpistemicStatus = ""
	req.Relevance = ""
	res, err = h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	wantMissing := []string{"memory_type", "retrieval_cue", "epistemic_status", "relevance"}
	if !reflect.DeepEqual(res.MissingFields, wantMissing) {
		t.Errorf("MissingFields = %#v, want %#v", res.MissingFields, wantMissing)
	}
	if res.Status != domain.StatusPreliminary {
		t.Errorf("Status = %q, want preliminary", res.Status)
	}
	if res.EpistemicStatus != "" {
		t.Errorf("EpistemicStatus = %q, want empty for an absent epistemic_status", res.EpistemicStatus)
	}
}

// T66: save without confidence with entities and evidence empty is active,
// missing_fields empty and empty_fields reports entities and evidence (S11).
func TestT5SaveWithoutConfidenceReportsEmptyEntitiesAndEvidence(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("t66", "El motor de base de datos es SQLite.", folder)
	res, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if res.Status != domain.StatusActive {
		t.Errorf("Status = %q, want active", res.Status)
	}
	if len(res.MissingFields) != 0 {
		t.Errorf("MissingFields = %v, want empty", res.MissingFields)
	}
	if !reflect.DeepEqual(res.EmptyFields, []string{"entities", "evidence"}) {
		t.Errorf("EmptyFields = %#v, want [entities evidence]", res.EmptyFields)
	}
	if got := h.get(t, res.MemoryID); got.Status != domain.StatusActive || len(got.MissingFields) != 0 {
		t.Errorf("get status/missing = %q/%v, want active/empty", got.Status, got.MissingFields)
	}
	// No incomplete_memory case exists in E1 (D2): no case rows at all.
	db := openRawDB(t, h.dbPath)
	if n := countRows(t, db, "idempotency_keys"); n != 1 {
		t.Errorf("idempotency_keys = %d, want 1", n)
	}

	// confidence invalid is invalid_input naming confidence and leaves the store
	// unchanged: no memory and no idempotency key are written.
	countsBefore := tableCounts(t, h.dbPath)
	bad := domain.Confidence("very high")
	req = completeSave("t66-bad-confidence", "contenido valido", folder)
	req.Confidence = &bad
	_, err = h.agentSave(t, req)
	requireCode(t, err, domain.CodeInvalidInput, "confidence")
	if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, countsBefore) {
		t.Errorf("invalid confidence wrote to the store: %v -> %v", countsBefore, after)
	}
}

// T103: save without valid_from uses created_at; valid_until must be after it
// (S10).
func TestT5SaveDefaultsValidFromToCreatedAt(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	before := time.Now().UTC()
	res, err := h.agentSave(t, completeSave("t103", "contenido valido", folder))
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	after := time.Now().UTC()
	got := h.get(t, res.MemoryID)
	if got.ValidFrom.IsZero() {
		t.Fatal("ValidFrom is zero")
	}
	if got.ValidFrom.Before(before.Add(-time.Second)) || got.ValidFrom.After(after.Add(time.Second)) {
		t.Errorf("ValidFrom = %v, want the created instant in [%v, %v]", got.ValidFrom, before, after)
	}
	if !got.ValidFrom.Equal(got.CreatedAt) {
		t.Errorf("ValidFrom = %v, want created_at %v", got.ValidFrom, got.CreatedAt)
	}

	// An explicit valid_from in the past is used as given.
	explicit := time.Date(2025, 3, 4, 5, 6, 7, 0, time.UTC)
	req := completeSave("t103-explicit", "otro contenido valido", folder)
	req.ValidFrom = &explicit
	res, err = h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if got := h.get(t, res.MemoryID); !got.ValidFrom.Equal(explicit) {
		t.Errorf("ValidFrom = %v, want %v", got.ValidFrom, explicit)
	}

	// valid_until equal to or before valid_from is invalid_input.
	req = completeSave("t103-until", "un tercer contenido valido", folder)
	same := explicit
	req.ValidFrom = &explicit
	req.ValidUntil = &same
	_, err = h.agentSave(t, req)
	requireCode(t, err, domain.CodeInvalidInput, "valid_until")
}

// T02, T03: idempotency returns the same result once and refuses a different
// request with the same key without writing (S11, S12).
func TestT5SaveIdempotency(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("idem-1", "El motor de base de datos es SQLite.", folder)
	first, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("first Save = %v", err)
	}
	before := tableCounts(t, h.dbPath)

	again, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("retry Save = %v", err)
	}
	if !reflect.DeepEqual(again, first) {
		t.Errorf("retry result = %+v, want the first %+v", again, first)
	}
	if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, before) {
		t.Errorf("retry changed the store: %v -> %v", before, after)
	}

	// Same key, another content: idempotency_conflict and nothing written.
	other := completeSave("idem-1", "Otra memoria distinta.", folder)
	_, err = h.agentSave(t, other)
	requireCode(t, err, domain.CodeIdempotencyConflict, "idempotency_key")
	if after := tableCounts(t, h.dbPath); !reflect.DeepEqual(after, before) {
		t.Errorf("conflict changed the store: %v -> %v", before, after)
	}

	// Missing or blank idempotency_key is invalid_input.
	noKey := completeSave("   ", "contenido valido", folder)
	_, err = h.agentSave(t, noKey)
	requireCode(t, err, domain.CodeInvalidInput, "idempotency_key")
}

// T99: a rejected write stores no idempotency key, so the same key is
// evaluated again; and the stored fingerprint never hashes a secret value.
func TestT5RejectedWriteStoresNoKeyAndRetries(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")

	// secret_rejected leaves no key and no rows.
	onlySecret := completeSave("reused-key", "password = "+fakeSecrets()[port.SecretPassword], folder)
	_, err := h.agentSave(t, onlySecret)
	requireCode(t, err, domain.CodeSecretRejected, "content")
	assertStoreEmpty(t, h.dbPath)

	// invalid_input leaves no key.
	invalid := completeSave("reused-key", "contenido valido", folder)
	invalid.Source = ""
	_, err = h.agentSave(t, invalid)
	requireCode(t, err, domain.CodeInvalidInput, "source")
	assertStoreEmpty(t, h.dbPath)

	// forbidden leaves no key.
	forbidden := completeSave("reused-key", "contenido valido", folder)
	forbidden.ProvenanceLevel = domain.ProvenanceCited
	_, err = h.agentSave(t, forbidden)
	requireCode(t, err, domain.CodeForbidden, "provenance_level")
	assertStoreEmpty(t, h.dbPath)

	// The same key now works because none of the rejected writes consumed it.
	valid := completeSave("reused-key", "El motor de base de datos es SQLite.", folder)
	res, err := h.agentSave(t, valid)
	if err != nil {
		t.Fatalf("Save after rejected writes = %v", err)
	}
	if res.MemoryID == "" {
		t.Fatal("MemoryID is empty")
	}

	// The stored fingerprint is computed over the filtered request: the same
	// key with the secret filtered differently does not conflict, and the
	// secret value is nowhere in the stored record.
	db := openRawDB(t, h.dbPath)
	var fingerprint string
	var result []byte
	if err := db.QueryRow("SELECT fingerprint, result FROM idempotency_keys WHERE key = ?", "reused-key").
		Scan(&fingerprint, &result); err != nil {
		t.Fatalf("read idempotency row: %v", err)
	}
	secret := fakeSecrets()[port.SecretPassword]
	if strings.Contains(fingerprint, secret) || strings.Contains(string(result), secret) {
		t.Error("stored idempotency record carries the secret")
	}
	assertSecretAbsentFromStore(t, h.dbPath, secret)
}

// T99 continued: two requests whose only difference is a secret value that
// filters to the same marker share one fingerprint, so the retry returns the
// first result rather than idempotency_conflict.
func TestT5FingerprintIsComputedOverFilteredRequest(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	secretA := "password = " + fakeSecrets()[port.SecretPassword]
	secretB := "password = " + "otroValorDistinto"
	reqA := completeSave("filtered-fingerprint", "Usa la clave "+secretA+" en el arranque.", folder)
	reqB := completeSave("filtered-fingerprint", "Usa la clave "+secretB+" en el arranque.", folder)

	first, err := h.agentSave(t, reqA)
	if err != nil {
		t.Fatalf("first Save = %v", err)
	}
	second, err := h.agentSave(t, reqB)
	if err != nil {
		t.Fatalf("second Save with the same filtered request = %v, want the stored result", err)
	}
	if second.MemoryID != first.MemoryID {
		t.Errorf("second MemoryID = %q, want the first %q", second.MemoryID, first.MemoryID)
	}
	assertSecretAbsentFromStore(t, h.dbPath, fakeSecrets()[port.SecretPassword])
	assertSecretAbsentFromStore(t, h.dbPath, "otroValorDistinto")
}

// T14, T17: a secret in content is replaced with a typed marker, the response
// reports field and kind without the value, and content with nothing useful
// left is secret_rejected (S8).
func TestT5SecretInContentIsMarkedAndOnlySecretIsRejected(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")

	for class, secret := range fakeSecrets() {
		if class == port.SecretConnectionString || class == port.SecretPrivateKey {
			continue // covered by their own cases below
		}
		content := "para autenticar usa password = " + secret + " y revisa la sesion"
		req := completeSave("secret-content-"+string(class), content, folder)
		res, err := h.agentSave(t, req)
		if err != nil {
			t.Fatalf("%s: Save = %v", class, err)
		}
		if !containsMarker(res.SecretMarkers, "content", class) {
			t.Errorf("%s: SecretMarkers = %+v, want content/%s", class, res.SecretMarkers, class)
		}
		assertSecretAbsentFromValue(t, "SaveResult", res, secret)
		got := h.get(t, res.MemoryID)
		wantContent := "para autenticar usa password = [secret:" + string(class) + "] y revisa la sesion"
		if got.Content != wantContent {
			t.Errorf("%s: get Content = %q, want %q", class, got.Content, wantContent)
		}
		assertSecretAbsentFromValue(t, "GetResult", got, secret)
		h.assertNoSecretInHistory(t, res.MemoryID, secret)
		assertSecretAbsentFromStore(t, h.dbPath, secret)
	}

	// A connection string and a private key block in prose are marked too.
	for _, class := range []port.SecretClass{port.SecretConnectionString, port.SecretPrivateKey} {
		secret := fakeSecrets()[class]
		content := "configura la base con password = " + secret + " y avisa al equipo"
		res, err := h.agentSave(t, completeSave("secret-content-"+string(class), content, folder))
		if err != nil {
			t.Fatalf("%s: Save = %v", class, err)
		}
		if !containsMarker(res.SecretMarkers, "content", class) {
			t.Errorf("%s: SecretMarkers = %+v, want content/%s", class, res.SecretMarkers, class)
		}
		got := h.get(t, res.MemoryID)
		if strings.Contains(got.Content, secret) {
			t.Errorf("%s: get Content still holds the secret value", class)
		}
		assertSecretAbsentFromStore(t, h.dbPath, secret)
	}

	// T17: content that is only a secret is secret_rejected with nothing stored.
	before := tableCounts(t, h.dbPath)
	for _, content := range []string{
		fakeSecrets()[port.SecretToken],
		"password = " + fakeSecrets()[port.SecretPassword],
		"  " + fakeSecrets()[port.SecretConnectionString] + "  ",
	} {
		req := completeSave("only-secret", content, folder)
		_, err := h.agentSave(t, req)
		requireCode(t, err, domain.CodeSecretRejected, "content")
	}
	after := tableCounts(t, h.dbPath)
	if !reflect.DeepEqual(after, before) {
		t.Errorf("a secret_rejected write changed the store: %v -> %v", before, after)
	}
	// Even the project of the first save stays the only one.
	if before["projects"] != after["projects"] || after["projects"] != 1 {
		t.Errorf("projects = %d, want 1: a rejected first save must not create the project", after["projects"])
	}
}

// T15: every other free-text field goes through the filter: retrieval_cue,
// relevance, source, scope_component and entity name and kind (S8).
func TestT5SecretFilterCoversEveryFreeTextField(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	secret := fakeSecrets()[port.SecretPassword]

	req := completeSave("all-fields", "El despliegue usa la clave en el servidor de pruebas.", folder)
	req.RetrievalCue = "buscar cuando se pregunte por password = " + secret
	req.Relevance = "relevante porque password = " + secret
	req.Source = "informe con password = " + secret
	req.ScopeComponent = "modulo/password = " + secret
	req.Entities = []EntityInput{{Name: "servicio con password = " + secret, Kind: "componente con password = " + secret}}

	res, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	for _, field := range []string{"retrieval_cue", "relevance", "source", "scope_component", "entities"} {
		if !containsMarker(res.SecretMarkers, field, port.SecretPassword) {
			t.Errorf("SecretMarkers = %+v, missing %s/password", res.SecretMarkers, field)
		}
	}
	assertSecretAbsentFromValue(t, "SaveResult", res, secret)

	got := h.get(t, res.MemoryID)
	for label, value := range map[string]string{
		"retrieval_cue":   got.RetrievalCue,
		"relevance":       got.Relevance,
		"source":          got.Source,
		"scope_component": got.ScopeComponent,
	} {
		if strings.Contains(value, secret) {
			t.Errorf("get %s = %q still holds the secret", label, value)
		}
		if !strings.Contains(value, "[secret:password]") {
			t.Errorf("get %s = %q want the typed marker", label, value)
		}
	}
	if len(got.Entities) != 1 {
		t.Fatalf("entities = %+v, want 1", got.Entities)
	}
	if strings.Contains(got.Entities[0].Name(), secret) || strings.Contains(got.Entities[0].Kind(), secret) {
		t.Errorf("entity %+v still holds the secret", got.Entities[0])
	}
	if !strings.Contains(got.Entities[0].Name(), "[secret:password]") {
		t.Errorf("entity name = %q, want the typed marker", got.Entities[0].Name())
	}
	h.assertNoSecretInHistory(t, res.MemoryID, secret)
	assertSecretAbsentFromStore(t, h.dbPath, secret)
}

// T15 continued: an expected field that loses its meaning after filtering
// counts as missing, so the memory is preliminary (S6, S8).
func TestT5FieldThatLosesItsMeaningCountsAsMissing(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("meaningless", "El motor de base de datos es SQLite.", folder)
	req.RetrievalCue = fakeSecrets()[port.SecretToken]
	req.Relevance = "password = " + fakeSecrets()[port.SecretPassword]

	res, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if res.Status != domain.StatusPreliminary {
		t.Errorf("Status = %q, want preliminary", res.Status)
	}
	if !reflect.DeepEqual(res.MissingFields, []string{"retrieval_cue", "relevance"}) {
		t.Errorf("MissingFields = %#v, want [retrieval_cue relevance]", res.MissingFields)
	}
	if !containsMarker(res.SecretMarkers, "retrieval_cue", port.SecretToken) ||
		!containsMarker(res.SecretMarkers, "relevance", port.SecretPassword) {
		t.Errorf("SecretMarkers = %+v, want retrieval_cue/token and relevance/password", res.SecretMarkers)
	}
	if got := h.get(t, res.MemoryID); len(got.MissingFields) != 2 {
		t.Errorf("get MissingFields = %v, want both fields missing", got.MissingFields)
	}
}

func (h *t5) assertNoSecretInHistory(t *testing.T, id domain.ID, secret string) {
	t.Helper()
	hist := h.history(t, id)
	assertSecretAbsentFromValue(t, "HistoryResult", hist, secret)
}

// A secret found inside the idempotency key makes the request invalid_input
// and the key is not stored.
func TestT5SecretInIdempotencyKeyIsInvalidInput(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	secret := fakeSecrets()[port.SecretPassword]
	req := completeSave("clave-con-password = "+secret, "El motor de base de datos es SQLite.", folder)
	_, err := h.agentSave(t, req)
	requireCode(t, err, domain.CodeInvalidInput, "idempotency_key")
	assertStoreEmpty(t, h.dbPath)
	assertSecretAbsentFromStore(t, h.dbPath, secret)
}

// D7: an entity named by a save is found by its key and reused, created
// otherwise, repeated names in one request count once, and all link to the
// version. T52b: creating the same entity twice fails invalid_input, so a
// second memory about the same entity reuses it.
func TestT5EntitiesAreReusedCreatedOnceAndLinked(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("entities-1", "El motor de base de datos es SQLite.", folder)
	req.Entities = []EntityInput{
		{Name: "Motor", Kind: "component"},
		{Name: "  motor  ", Kind: "component"},
		{Name: "sesión", Kind: "concept"},
	}
	res, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	got := h.get(t, res.MemoryID)
	if len(got.Entities) != 2 {
		t.Fatalf("entities of version = %+v, want 2 distinct names", got.Entities)
	}
	firstIDs := map[string]domain.ID{}
	for _, e := range got.Entities {
		validateUUIDv7(t, "entity id", e.ID())
		if e.ProjectID() != res.ProjectID {
			t.Errorf("entity %q project = %q, want %q", e.Name(), e.ProjectID(), res.ProjectID)
		}
		firstIDs[e.NormalizedName()] = e.ID()
	}
	if _, ok := firstIDs["motor"]; !ok {
		t.Errorf("entities = %+v, want the normalized name motor", got.Entities)
	}

	// A second memory naming the same entity reuses it by its key (D7).
	req2 := completeSave("entities-2", "El motor admite busquedas por texto.", folder)
	req2.Entities = []EntityInput{{Name: "MOTOR", Kind: "component"}, {Name: "Índice", Kind: "component"}}
	res2, err := h.agentSave(t, req2)
	if err != nil {
		t.Fatalf("second Save = %v", err)
	}
	got2 := h.get(t, res2.MemoryID)
	if len(got2.Entities) != 2 {
		t.Fatalf("entities = %+v, want 2", got2.Entities)
	}
	for _, e := range got2.Entities {
		switch e.NormalizedName() {
		case "motor":
			if e.ID() != firstIDs["motor"] {
				t.Errorf("entity motor id = %q, want the reused %q", e.ID(), firstIDs["motor"])
			}
		case "índice":
			if e.ID() == firstIDs["motor"] {
				t.Error("distinct entity reused the motor id")
			}
		}
	}
	// The first version keeps its own complete entity set (D12).
	if again := h.get(t, res.MemoryID); len(again.Entities) != 2 {
		t.Errorf("first memory entities changed: %+v", again.Entities)
	}

	// T52b through the store: inserting the same entity key twice fails with
	// invalid_input, and the duplicate is not stored.
	entity, err := domain.NewEntity("Motor", "component", domain.ScopeProject, res.ProjectID, time.Now().UTC())
	if err != nil {
		t.Fatalf("NewEntity = %v", err)
	}
	var insertErr error
	var rejected domain.Entity
	if err := h.store.WithinTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		// Use the real insert path: an existing entity is found, a fresh one
		// is inserted, and inserting an already present key must fail.
		key := port.EntityKey{ProjectID: res.ProjectID, Scope: domain.ScopeProject, Kind: "component", NormalizedName: "motor"}
		found, findErr := tx.FindEntity(ctx, key)
		if findErr != nil || found.ID() == "" {
			t.Fatalf("FindEntity(motor) = %+v, %v", found, findErr)
		}
		if found.ID() != firstIDs["motor"] {
			t.Fatalf("FindEntity returned %q, want %q", found.ID(), firstIDs["motor"])
		}
		candidate := entity.WithID(h.deps.IDs.NewID())
		_, insertErr = tx.InsertEntity(ctx, candidate)
		if insertErr != nil {
			return insertErr
		}
		rejected = candidate
		return nil
	}); !domain.IsCode(err, domain.CodeInvalidInput) {
		t.Fatalf("inserting a duplicate entity key = %v, want invalid_input", err)
	}
	_ = rejected
	db := openRawDB(t, h.dbPath)
	if n := countRows(t, db, "entities"); n != 3 {
		t.Errorf("entities rows = %d, want 3 distinct entities", n)
	}
	if n := countRows(t, db, "memory_entities"); n != 4 {
		t.Errorf("memory_entities rows = %d, want 4 (2 per memory)", n)
	}
}

// New D12: each version keeps its own complete entity set, and deleting is not
// possible; a second version does not inherit entities unless the use case
// links them. T5 only writes version 1.
func TestT5EntitiesBelongToVersionOne(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("v1-entities", "El motor de base de datos es SQLite.", folder)
	req.Entities = []EntityInput{{Name: "Motor", Kind: "component"}}
	res, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	var linked []domain.Entity
	if err := h.store.WithinReadTx(context.Background(), func(ctx context.Context, tx port.MemoryTx) error {
		var err error
		linked, err = tx.EntitiesOfVersion(ctx, res.MemoryID, 1)
		return err
	}); err != nil {
		t.Fatalf("EntitiesOfVersion = %v", err)
	}
	if len(linked) != 1 || linked[0].NormalizedName() != "motor" {
		t.Errorf("entities linked to version 1 = %+v", linked)
	}
}

// D5 and §3, updated by E3T3 (§5, T75): a complete decision is stored with
// decision_confirmation pending and opens its approval/unconfirmed_decision
// case; a non-decision is not_applicable and opens none.
func TestT5SaveDecisionConfirmation(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")

	decision := completeSave("dec-1", "Decidimos usar SQLite como motor.", folder)
	decision.MemoryType = domain.MemoryTypeDecision
	res, err := h.agentSave(t, decision)
	if err != nil {
		t.Fatalf("Save decision = %v", err)
	}
	if res.DecisionConfirmation != domain.DecisionPending {
		t.Errorf("DecisionConfirmation = %q, want pending", res.DecisionConfirmation)
	}
	if res.Authority != domain.AuthorityAgentDeclared {
		t.Errorf("Authority = %q, want agent_declared", res.Authority)
	}
	if got := h.get(t, res.MemoryID); got.DecisionConfirmation != domain.DecisionPending {
		t.Errorf("get DecisionConfirmation = %q, want pending", got.DecisionConfirmation)
	}
	// E3T3 (§5, T75): the complete decision opens one approval case with
	// cause unconfirmed_decision on version 1; D5's empty table is superseded.
	db := openRawDB(t, h.dbPath)
	var count int
	if err := db.QueryRow("SELECT count(*) FROM sqlite_schema WHERE name = 'pending_cases'").Scan(&count); err != nil {
		t.Fatalf("read schema: %v", err)
	}
	if count != 1 {
		t.Error("the pending_cases table is missing from the E3 schema")
	}
	var cases int
	if err := db.QueryRow("SELECT count(*) FROM pending_cases").Scan(&cases); err != nil {
		t.Fatalf("count pending_cases: %v", err)
	}
	if cases != 1 {
		t.Errorf("pending_cases rows after save of a decision = %d, want 1", cases)
	}
	var kind, cause, memoryID, proposedFor, caseStatus string
	var proposedVersion, openCases int
	if err := db.QueryRow("SELECT count(*) FROM pending_cases WHERE status = 'open'").Scan(&openCases); err != nil {
		t.Fatalf("count open cases: %v", err)
	}
	if openCases != 1 {
		t.Errorf("open cases after save of a decision = %d, want 1", openCases)
	}
	if err := db.QueryRow("SELECT kind, cause_code, memory_id, proposed_for_memory_id, proposed_for_version, status FROM pending_cases LIMIT 1").Scan(&kind, &cause, &memoryID, &proposedFor, &proposedVersion, &caseStatus); err != nil {
		t.Fatalf("read opened case: %v", err)
	}
	if caseStatus != string(domain.CaseStatusOpen) {
		t.Errorf("opened case status = %q, want open", caseStatus)
	}
	if kind != string(domain.CaseKindApproval) || cause != string(domain.CaseCauseUnconfirmedDecision) {
		t.Errorf("opened case = %s/%s, want approval/unconfirmed_decision", kind, cause)
	}
	if domain.ID(memoryID) != res.MemoryID || domain.ID(proposedFor) != res.MemoryID || proposedVersion != 1 {
		t.Errorf("opened case points at %q/%q v%d, want the decision %q v1", memoryID, proposedFor, proposedVersion, res.MemoryID)
	}

	other := completeSave("dec-2", "Usamos FTS5 para buscar.", folder)
	res, err = h.agentSave(t, other)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if res.DecisionConfirmation != domain.DecisionNotApplicable {
		t.Errorf("DecisionConfirmation = %q, want not_applicable", res.DecisionConfirmation)
	}
	// A non-decision opens no case: still one open case after dec-2.
	if err := db.QueryRow("SELECT count(*) FROM pending_cases").Scan(&cases); err != nil {
		t.Fatalf("count pending_cases: %v", err)
	}
	if cases != 1 {
		t.Errorf("pending_cases rows after saving a non-decision = %d, want 1", cases)
	}
	// A personal decision saved by the trusted client is confirmed at birth
	// (§5, §16): since E3T5 the trusted path is Mnemora's own confirmation, so
	// it is stored confirmed with origin selected and opens no case.
	personDecision := completeSave("dec-3", "La persona decide usar tablas normales.", folder)
	personDecision.MemoryType = domain.MemoryTypeDecision
	pres, err := h.trustedSave(t, personDecision)
	if err != nil {
		t.Fatalf("trusted Save decision = %v", err)
	}
	if pres.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("trusted DecisionConfirmation = %q, want confirmed", pres.DecisionConfirmation)
	}
	// The stored memory itself carries the decision and its confirmation, with
	// the person recorded as the actor of version 1.
	personGot := h.get(t, pres.MemoryID)
	if personGot.MemoryType != domain.MemoryTypeDecision {
		t.Errorf("get MemoryType = %q, want decision", personGot.MemoryType)
	}
	if personGot.DecisionConfirmation != domain.DecisionConfirmed {
		t.Errorf("get DecisionConfirmation = %q, want confirmed", personGot.DecisionConfirmation)
	}
	if personGot.Content != personDecision.Content {
		t.Errorf("get Content = %q, want %q", personGot.Content, personDecision.Content)
	}
	if personGot.ProvenanceLevel != domain.ProvenanceSelected || personGot.Authority != domain.AuthorityUserConfirmed {
		t.Errorf("get provenance/authority = %q/%q, want selected/user_confirmed", personGot.ProvenanceLevel, personGot.Authority)
	}
	if hist := h.history(t, pres.MemoryID); len(hist.Versions) != 1 ||
		hist.Versions[0].ActorKind != domain.ActorPerson || hist.Versions[0].PersonID != "person-1" ||
		hist.Versions[0].AgentID != "" || hist.Versions[0].DeviceID != "device-1" {
		t.Errorf("trusted decision history = %+v, want one version recorded for the person", hist.Versions)
	}
}

// §6, S3 (T19): verified_fact with no evidence at all is stored as inference
// and the answer declares the lowering. Evidence is accepted since E3T2; this
// case is the no-evidence one.
func TestT5SaveVerifiedFactWithNoEvidenceIsLowered(t *testing.T) {
	h := newT5(t)
	folder := h.folder(t, "notes")
	req := completeSave("verified", "El motor es SQLite verificado.", folder)
	req.EpistemicStatus = domain.EpistemicVerifiedFact
	res, err := h.agentSave(t, req)
	if err != nil {
		t.Fatalf("Save = %v", err)
	}
	if res.EpistemicStatus != domain.EpistemicInference {
		t.Errorf("EpistemicStatus = %q, want inference", res.EpistemicStatus)
	}
	if !res.EpistemicStatusLowered {
		t.Error("EpistemicStatusLowered = false, want true")
	}
	if got := h.get(t, res.MemoryID); got.EpistemicStatus != domain.EpistemicInference {
		t.Errorf("get EpistemicStatus = %q, want inference", got.EpistemicStatus)
	}
}
