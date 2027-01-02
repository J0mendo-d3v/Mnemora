package port

import (
	"testing"
	"time"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

func portFixedTime() time.Time {
	return time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)
}

func portActorAgent() domain.Actor {
	return domain.Actor{Kind: domain.ActorAgent, AgentID: "agent-1", DeviceID: "device-1"}
}

func portActorPerson() domain.Actor {
	return domain.Actor{Kind: domain.ActorPerson, PersonID: "person-1", DeviceID: "device-1"}
}

func validOpenApprovalCase() CaseRecord {
	return CaseRecord{
		ID: "case-1", Version: 1, Actor: portActorAgent(), CreatedAt: portFixedTime(),
		Kind: domain.CaseKindApproval, CauseCode: domain.CaseCauseUnconfirmedDecision,
		ProjectID: "project-1", MemoryID: "memory-1",
		ProposedForMemoryID: "memory-1", ProposedForVersion: 1,
		Status: domain.CaseStatusOpen,
	}
}

func wantInvalidInput(t *testing.T, err error, field string) {
	t.Helper()
	if !domain.IsCode(err, domain.CodeInvalidInput) {
		t.Fatalf("err = %v, want invalid_input", err)
	}
	var de *domain.Error
	if !asError(err, &de) {
		t.Fatalf("err = %v, want *domain.Error", err)
	}
	if de.Field != field {
		t.Errorf("err field = %q, want %q", de.Field, field)
	}
}

func TestCaseRecordValidate(t *testing.T) {
	if err := validOpenApprovalCase().Validate(); err != nil {
		t.Fatalf("Validate(valid) = %v, want nil", err)
	}

	contradiction := CaseRecord{
		ID: "case-2", Version: 1, Actor: portActorAgent(), CreatedAt: portFixedTime(),
		Kind: domain.CaseKindContradiction, CauseCode: domain.CaseCauseContradiction,
		ProjectID: "project-1", MemoryID: "memory-1", SecondMemoryID: "memory-2",
		Reason: "they disagree", Status: domain.CaseStatusOpen,
	}
	if err := contradiction.Validate(); err != nil {
		t.Fatalf("Validate(contradiction) = %v, want nil", err)
	}

	closed := validOpenApprovalCase()
	closed.Status = domain.CaseStatusClosed
	closed.Resolution = domain.CaseResolutionApproved
	closed.ResolutionReason = "the user approved it"
	closed.ResolvedBy = portActorPerson()
	at := portFixedTime()
	closed.ResolvedAt = &at
	if err := closed.Validate(); err != nil {
		t.Fatalf("Validate(closed) = %v, want nil", err)
	}

	cases := []struct {
		name      string
		mutate    func(*CaseRecord)
		wantField string
	}{
		{"empty id", func(r *CaseRecord) { r.ID = "" }, "id"},
		{"negative version", func(r *CaseRecord) { r.Version = -1 }, "version"},
		{"unknown kind", func(r *CaseRecord) { r.Kind = "bogus" }, "kind"},
		{"unknown cause", func(r *CaseRecord) { r.CauseCode = "bogus" }, "cause_code"},
		{"cause of another kind", func(r *CaseRecord) { r.CauseCode = domain.CaseCauseDuplicate }, "cause_code"},
		{"unknown status", func(r *CaseRecord) { r.Status = "bogus" }, "status"},
		{"missing actor", func(r *CaseRecord) { r.Actor = domain.Actor{} }, "actor_kind"},
		{"missing created_at", func(r *CaseRecord) { r.CreatedAt = time.Time{} }, "created_at"},
		{"open case with resolution", func(r *CaseRecord) {
			r.Resolution = domain.CaseResolutionApproved
		}, "resolution"},
		{"open case with resolved_at", func(r *CaseRecord) {
			at := portFixedTime()
			r.ResolvedAt = &at
		}, "resolved_at"},
		{"closed case without resolution", func(r *CaseRecord) {
			r.Status = domain.CaseStatusClosed
		}, "resolution"},
		{"closed case resolution of another kind", func(r *CaseRecord) {
			r.Status = domain.CaseStatusClosed
			r.Resolution = domain.CaseResolutionDissolved
			r.ResolutionReason = "reason"
			r.ResolvedBy = portActorPerson()
			at := portFixedTime()
			r.ResolvedAt = &at
		}, "resolution"},
		{"closed case without resolution_reason", func(r *CaseRecord) {
			r.Status = domain.CaseStatusClosed
			r.Resolution = domain.CaseResolutionApproved
			r.ResolvedBy = portActorPerson()
			at := portFixedTime()
			r.ResolvedAt = &at
		}, "resolution_reason"},
		{"closed case without resolver", func(r *CaseRecord) {
			r.Status = domain.CaseStatusClosed
			r.Resolution = domain.CaseResolutionApproved
			r.ResolutionReason = "reason"
			at := portFixedTime()
			r.ResolvedAt = &at
		}, "resolved_by_actor_kind"},
		{"closed case without resolved_at", func(r *CaseRecord) {
			r.Status = domain.CaseStatusClosed
			r.Resolution = domain.CaseResolutionApproved
			r.ResolutionReason = "reason"
			r.ResolvedBy = portActorPerson()
		}, "resolved_at"},
		{"proposed_for_version without memory", func(r *CaseRecord) {
			r.ProposedForMemoryID = ""
		}, "proposed_for_memory_id"},
		{"proposed_for_memory without version", func(r *CaseRecord) {
			r.ProposedForVersion = 0
		}, "proposed_for_version"},
		{"contradiction without second memory", func(r *CaseRecord) {
			r.Kind = domain.CaseKindContradiction
			r.CauseCode = domain.CaseCauseContradiction
			r.Reason = "reason"
			r.ProposedForMemoryID = ""
			r.ProposedForVersion = 0
		}, "second_memory_id"},
		{"contradiction with the same memory twice", func(r *CaseRecord) {
			r.Kind = domain.CaseKindContradiction
			r.CauseCode = domain.CaseCauseContradiction
			r.Reason = "reason"
			r.ProposedForMemoryID = ""
			r.ProposedForVersion = 0
			r.SecondMemoryID = r.MemoryID
		}, "second_memory_id"},
		{"contradiction without reason", func(r *CaseRecord) {
			r.Kind = domain.CaseKindContradiction
			r.CauseCode = domain.CaseCauseContradiction
			r.ProposedForMemoryID = ""
			r.ProposedForVersion = 0
			r.SecondMemoryID = "memory-2"
		}, "reason"},
		{"contradiction without memory", func(r *CaseRecord) {
			r.Kind = domain.CaseKindContradiction
			r.CauseCode = domain.CaseCauseContradiction
			r.Reason = "reason"
			r.ProposedForMemoryID = ""
			r.ProposedForVersion = 0
			r.MemoryID = ""
			r.SecondMemoryID = "memory-2"
		}, "memory_id"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			record := validOpenApprovalCase()
			tc.mutate(&record)
			wantInvalidInput(t, record.Validate(), tc.wantField)
		})
	}

	t.Run("closed by deletion needs no resolution reason", func(t *testing.T) {
		record := validOpenApprovalCase()
		record.ProposedForMemoryID = ""
		record.ProposedForVersion = 0
		record.Status = domain.CaseStatusClosed
		record.Resolution = domain.CaseResolutionMemoryDeleted
		record.ResolvedBy = portActorPerson()
		at := portFixedTime()
		record.ResolvedAt = &at
		if err := record.Validate(); err != nil {
			t.Fatalf("Validate = %v, want nil", err)
		}
	})

	// A contradiction closed by deletion keeps its pair and its actor but its
	// reason is cleared (§14): the reason requirement applies to an open
	// contradiction and to a closed one not closed by deletion.
	t.Run("contradiction closed by deletion without reason", func(t *testing.T) {
		record := CaseRecord{
			ID: "case-1", Version: 1, Actor: portActorAgent(), CreatedAt: portFixedTime(),
			Kind: domain.CaseKindContradiction, CauseCode: domain.CaseCauseContradiction,
			ProjectID: "project-1", MemoryID: "memory-1", SecondMemoryID: "memory-2",
			Reason: "a reason the deletion clears", Status: domain.CaseStatusOpen,
		}
		at := portFixedTime()
		record.Status, record.Resolution, record.Reason = domain.CaseStatusClosed, domain.CaseResolutionMemoryDeleted, ""
		record.ResolvedBy, record.ResolvedAt = portActorPerson(), &at
		if err := record.Validate(); err != nil {
			t.Fatalf("Validate = %v, want nil", err)
		}
	})
}

func TestCaseClosureValidate(t *testing.T) {
	at := portFixedTime()
	valid := CaseClosure{
		CaseID: "case-1", Resolution: domain.CaseResolutionApproved,
		ResolutionReason: "approved by the user", Actor: portActorPerson(), ResolvedAt: at,
	}
	if err := valid.Validate(); err != nil {
		t.Fatalf("Validate(valid) = %v, want nil", err)
	}
	deleted := valid
	deleted.Resolution = domain.CaseResolutionMemoryDeleted
	deleted.ResolutionReason = ""
	if err := deleted.Validate(); err != nil {
		t.Fatalf("Validate(memory_deleted) = %v, want nil", err)
	}

	cases := []struct {
		name      string
		mutate    func(*CaseClosure)
		wantField string
	}{
		{"empty case id", func(c *CaseClosure) { c.CaseID = "" }, "case_id"},
		{"unknown resolution", func(c *CaseClosure) { c.Resolution = "bogus" }, "resolution"},
		{"missing resolution reason", func(c *CaseClosure) { c.ResolutionReason = "   " }, "resolution_reason"},
		{"missing actor", func(c *CaseClosure) { c.Actor = domain.Actor{} }, "actor_kind"},
		{"agent without agent id", func(c *CaseClosure) { c.Actor.AgentID = ""; c.Actor.Kind = domain.ActorAgent }, "agent_id"},
		{"missing resolved_at", func(c *CaseClosure) { c.ResolvedAt = time.Time{} }, "resolved_at"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			closure := valid
			tc.mutate(&closure)
			wantInvalidInput(t, closure.Validate(), tc.wantField)
		})
	}
}

func TestRelationRecordValidate(t *testing.T) {
	valid := RelationRecord{
		ID: "relation-1", Version: 1, Actor: portActorPerson(), CreatedAt: portFixedTime(),
		RelationType: domain.RelationTypeRelatesTo, FromMemoryID: "memory-1", ToMemoryID: "memory-2",
	}
	if err := valid.Validate(); err != nil {
		t.Fatalf("Validate(valid) = %v, want nil", err)
	}
	contradicts := valid
	contradicts.RelationType = domain.RelationTypeContradicts
	contradicts.Reason = "they disagree"
	if err := contradicts.Validate(); err != nil {
		t.Fatalf("Validate(contradicts) = %v, want nil", err)
	}

	cases := []struct {
		name      string
		mutate    func(*RelationRecord)
		wantField string
	}{
		{"empty id", func(r *RelationRecord) { r.ID = "" }, "id"},
		{"negative version", func(r *RelationRecord) { r.Version = -1 }, "version"},
		{"unknown relation type", func(r *RelationRecord) { r.RelationType = "bogus" }, "relation_type"},
		{"missing from memory", func(r *RelationRecord) { r.FromMemoryID = "" }, "from_memory_id"},
		{"missing to memory", func(r *RelationRecord) { r.ToMemoryID = "" }, "to_memory_id"},
		{"same memory on both sides", func(r *RelationRecord) { r.ToMemoryID = r.FromMemoryID }, "to_memory_id"},
		{"contradicts without reason", func(r *RelationRecord) {
			r.RelationType = domain.RelationTypeContradicts
		}, "reason"},
		{"contradicts with blank reason", func(r *RelationRecord) {
			r.RelationType = domain.RelationTypeContradicts
			r.Reason = "  "
		}, "reason"},
		{"missing actor", func(r *RelationRecord) { r.Actor = domain.Actor{} }, "actor_kind"},
		{"missing created_at", func(r *RelationRecord) { r.CreatedAt = time.Time{} }, "created_at"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			record := valid
			tc.mutate(&record)
			wantInvalidInput(t, record.Validate(), tc.wantField)
		})
	}
}

func TestEvidenceRecordValidate(t *testing.T) {
	exitCode := 0
	at := portFixedTime()
	valid := EvidenceRecord{
		ID: "evidence-1", Version: 1, Actor: portActorPerson(), CreatedAt: at,
		MemoryID: "memory-1", AddedAtVersion: 1,
		Kind: domain.EvidenceCommandResult, Origin: domain.EvidenceOriginTrustedClient,
		Command: "go test ./...", ExitCode: &exitCode, Commit: "abc123",
		CapturedAt: &at,
	}
	if err := valid.Validate(); err != nil {
		t.Fatalf("Validate(valid) = %v, want nil", err)
	}
	urlEvidence := EvidenceRecord{
		ID: "evidence-2", Version: 1, Actor: portActorAgent(), CreatedAt: at,
		MemoryID: "memory-1", AddedAtVersion: 1,
		Kind: domain.EvidenceURL, Origin: domain.EvidenceOriginAgent,
		URL: "https://example.invalid/docs", SourceName: "go", SourceVersion: "1.27",
	}
	if err := urlEvidence.Validate(); err != nil {
		t.Fatalf("Validate(url) = %v, want nil", err)
	}
	// D-E3-4: a report may carry origin trusted_client when it holds the
	// original message or choice backing a cited memory.
	reportEvidence := urlEvidence
	reportEvidence.ID = "evidence-3"
	reportEvidence.Kind = domain.EvidenceReport
	reportEvidence.Origin = domain.EvidenceOriginTrustedClient
	if err := reportEvidence.Validate(); err != nil {
		t.Fatalf("Validate(report from trusted client) = %v, want nil", err)
	}

	cases := []struct {
		name      string
		mutate    func(*EvidenceRecord)
		wantField string
	}{
		{"empty id", func(r *EvidenceRecord) { r.ID = "" }, "id"},
		{"negative version", func(r *EvidenceRecord) { r.Version = -1 }, "version"},
		{"unknown kind", func(r *EvidenceRecord) { r.Kind = "log" }, "kind"},
		{"unknown origin", func(r *EvidenceRecord) { r.Origin = "core" }, "origin"},
		{"missing memory", func(r *EvidenceRecord) { r.MemoryID = "" }, "memory_id"},
		{"zero added_at_version", func(r *EvidenceRecord) { r.AddedAtVersion = 0 }, "added_at_version"},
		{"missing actor", func(r *EvidenceRecord) { r.Actor = domain.Actor{} }, "actor_kind"},
		{"missing created_at", func(r *EvidenceRecord) { r.CreatedAt = time.Time{} }, "created_at"},
		{"command_result with agent origin", func(r *EvidenceRecord) {
			r.Origin = domain.EvidenceOriginAgent
		}, "origin"},
		{"uncaptured_command with trusted origin", func(r *EvidenceRecord) {
			r.Kind = domain.EvidenceUncapturedCommand
		}, "origin"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			record := valid
			tc.mutate(&record)
			wantInvalidInput(t, record.Validate(), tc.wantField)
		})
	}
}

// §3: a code_state_files row names its immutable version, a relative file path
// and the fingerprint Mnemora computed; every part is required and the path
// and fingerprint are trimmed-non-empty.
func TestCodeStateFileRecordValidate(t *testing.T) {
	valid := CodeStateFileRecord{
		MemoryVersionID: "version-1",
		FilePath:        "internal/app/evidence.go",
		Fingerprint:     "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
	}
	if err := valid.Validate(); err != nil {
		t.Fatalf("Validate(valid) = %v, want nil", err)
	}
	cases := []struct {
		name      string
		mutate    func(*CodeStateFileRecord)
		wantField string
	}{
		{"empty version id", func(r *CodeStateFileRecord) { r.MemoryVersionID = "" }, "memory_version_id"},
		{"blank file path", func(r *CodeStateFileRecord) { r.FilePath = " \t " }, "file_path"},
		{"blank fingerprint", func(r *CodeStateFileRecord) { r.Fingerprint = "  " }, "fingerprint"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			record := valid
			tc.mutate(&record)
			wantInvalidInput(t, record.Validate(), tc.wantField)
		})
	}
}
