package domain

import (
	"testing"
	"time"
)

func validActor() Actor {
	return Actor{Kind: ActorAgent, AgentID: "agent-1", DeviceID: "device-1"}
}

func mustEvidence(t *testing.T, id ID, kind EvidenceKind) Evidence {
	t.Helper()
	e, err := NewEvidence(id, kind)
	if err != nil {
		t.Fatalf("NewEvidence(%q, %q) = %v", id, kind, err)
	}
	return e
}

func validVersionInput(shape func(*VersionInput)) VersionInput {
	created := time.Date(2026, 12, 28, 10, 0, 0, 0, time.UTC)
	in := VersionInput{
		ID:              "version-1",
		Version:         1,
		Actor:           validActor(),
		CreatedAt:       created,
		MemoryID:        "memory-1",
		VersionNumber:   1,
		Content:         "El motor de base de datos es SQLite.",
		Source:          "agent",
		MemoryType:      MemoryTypeSemantic,
		ProvenanceLevel: ProvenanceDeclared,
		EpistemicStatus: EpistemicObservation,
		RetrievalCue:    "cuando se pregunte por el motor",
		Relevance:       "evita decidir dos motores",
		ValidFrom:       created,
	}
	if shape != nil {
		shape(&in)
	}
	return in
}

func validVersion(shape func(*VersionInput)) MemoryVersion {
	out, err := NewVersion(validVersionInput(shape))
	if err != nil {
		panic("validVersion: " + err.Error())
	}
	return out
}

func TestNewVersionRejectsMissingRequiredParts(t *testing.T) {
	cases := []struct {
		name      string
		shape     func(*VersionInput)
		wantField string
	}{
		{"empty content", func(in *VersionInput) { in.Content = "" }, "content"},
		{"whitespace-only content", func(in *VersionInput) { in.Content = " \t\n " }, "content"},
		{"empty source", func(in *VersionInput) { in.Source = "" }, "source"},
		{"whitespace-only source", func(in *VersionInput) { in.Source = "   " }, "source"},
		{"empty id", func(in *VersionInput) { in.ID = "" }, "id"},
		{"empty memory_id", func(in *VersionInput) { in.MemoryID = "  " }, "memory_id"},
		{"version_number zero", func(in *VersionInput) { in.VersionNumber = 0 }, "version_number"},
		{"version_number negative", func(in *VersionInput) { in.VersionNumber = -1 }, "version_number"},
		{"zero created_at", func(in *VersionInput) { in.CreatedAt = time.Time{} }, "created_at"},
		{"unknown memory_type", func(in *VersionInput) { in.MemoryType = MemoryType("working") }, "memory_type"},
		{"unknown epistemic_status", func(in *VersionInput) { in.EpistemicStatus = EpistemicStatus("proven") }, "epistemic_status"},
		{"unknown provenance_level", func(in *VersionInput) { in.ProvenanceLevel = ProvenanceLevel("chosen") }, "provenance_level"},
		{"invalid actor", func(in *VersionInput) { in.Actor = Actor{Kind: ActorAgent, DeviceID: "d"} }, "agent_id"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			_, err := NewVersion(validVersionInput(tc.shape))
			validateInvalidInput(t, err, tc.wantField)
		})
	}
}

func TestNewVersionDefaultsAndNormalisation(t *testing.T) {
	created := time.Date(2026, 12, 28, 10, 0, 0, 0, time.UTC)

	t.Run("provenance level defaults to declared", func(t *testing.T) {
		v := validVersion(func(in *VersionInput) { in.ProvenanceLevel = "" })
		if v.ProvenanceLevel() != ProvenanceDeclared {
			t.Errorf("provenance_level = %q, want %q", v.ProvenanceLevel(), ProvenanceDeclared)
		}
	})

	t.Run("valid_from defaults to created_at", func(t *testing.T) {
		v := validVersion(func(in *VersionInput) { in.ValidFrom = time.Time{} })
		if !v.ValidFrom().Equal(created) {
			t.Errorf("valid_from = %v, want created_at %v", v.ValidFrom(), created)
		}
	})

	t.Run("times are normalised to UTC", func(t *testing.T) {
		zone := time.FixedZone("local", -5*3600)
		local := time.Date(2026, 12, 28, 5, 0, 0, 0, zone)
		v := validVersion(func(in *VersionInput) { in.CreatedAt = local })
		if v.CreatedAt().Location() != time.UTC {
			t.Errorf("created_at location = %v, want UTC", v.CreatedAt().Location())
		}
		if !v.CreatedAt().Equal(local) {
			t.Errorf("created_at instant changed: %v vs %v", v.CreatedAt(), local)
		}
	})

	t.Run("whitespace-only expected fields count as absent", func(t *testing.T) {
		v := validVersion(func(in *VersionInput) {
			in.MemoryType = "   "
			in.EpistemicStatus = " \t "
		})
		if v.MemoryType() != "" {
			t.Errorf("memory_type = %q, want empty", v.MemoryType())
		}
		if v.EpistemicStatus() != "" {
			t.Errorf("epistemic_status = %q, want empty", v.EpistemicStatus())
		}
	})

	t.Run("missing expected fields are allowed for a preliminary memory", func(t *testing.T) {
		v := validVersion(func(in *VersionInput) {
			in.MemoryType = ""
			in.RetrievalCue = ""
			in.EpistemicStatus = ""
			in.Relevance = ""
		})
		if v.VersionNumber() != 1 {
			t.Errorf("version_number = %d, want 1", v.VersionNumber())
		}
	})

	t.Run("common version stays at one for an immutable version", func(t *testing.T) {
		in := validVersionInput(func(in *VersionInput) { in.Version = 0 })
		v, err := NewVersion(in)
		if err != nil {
			t.Fatalf("NewVersion() = %v", err)
		}
		if v.Version() != 1 {
			t.Errorf("version = %d, want 1", v.Version())
		}
		bad := validVersionInput(func(in *VersionInput) { in.Version = 2 })
		if _, err := NewVersion(bad); !IsCode(err, CodeInvalidInput) {
			t.Errorf("mutable version accepted on immutable row: %v", err)
		}
	})

	t.Run("valid_until must be after valid_from", func(t *testing.T) {
		from := created
		cases := []struct {
			name    string
			until   time.Time
			wantErr bool
		}{
			{"after valid_from", from.Add(time.Nanosecond), false},
			{"one second after valid_from", from.Add(time.Second), false},
			{"equal to valid_from", from, true},
			{"one nanosecond before valid_from", from.Add(-time.Nanosecond), true},
			{"before valid_from", from.Add(-time.Hour), true},
		}
		for _, tc := range cases {
			t.Run(tc.name, func(t *testing.T) {
				until := tc.until
				_, err := NewVersion(validVersionInput(func(in *VersionInput) {
					in.ValidFrom = from
					in.ValidUntil = &until
				}))
				if tc.wantErr {
					validateInvalidInput(t, err, "valid_until")
				} else if err != nil {
					t.Errorf("NewVersion() = %v, want nil", err)
				}
			})
		}
	})

	t.Run("confidence accepts only low, medium and high", func(t *testing.T) {
		for _, ok := range []Confidence{ConfidenceLow, ConfidenceMedium, ConfidenceHigh, ""} {
			value := ok
			_, err := NewVersion(validVersionInput(func(in *VersionInput) { in.Confidence = &value }))
			if err != nil {
				t.Errorf("confidence %q rejected: %v", ok, err)
			}
		}
		for _, bad := range []Confidence{"very high", "0.7", "LOW"} {
			value := bad
			_, err := NewVersion(validVersionInput(func(in *VersionInput) { in.Confidence = &value }))
			validateInvalidInput(t, err, "confidence")
		}
		t.Run("blank text is absent, not a pointer to an empty string", func(t *testing.T) {
			for _, blank := range []Confidence{"", "   ", "\t\n"} {
				value := blank
				v, err := NewVersion(validVersionInput(func(in *VersionInput) { in.Confidence = &value }))
				if err != nil {
					t.Fatalf("blank confidence %q rejected: %v", blank, err)
				}
				if v.Confidence() != nil {
					t.Errorf("Confidence() = %v for blank input %q, want nil", *v.Confidence(), blank)
				}
			}
		})
	})
}

func TestVersionCopiesEveryInput(t *testing.T) {
	entities := []Entity{mustEntity(t, "Motor", "component", ScopeProject)}
	evidence := []Evidence{mustEvidence(t, "evidence-1", EvidenceCommandResult)}
	until := time.Date(2026, 12, 31, 0, 0, 0, 0, time.UTC)
	confidence := ConfidenceHigh
	dirty := true

	v, err := NewVersion(validVersionInput(func(in *VersionInput) {
		in.Entities = entities
		in.Evidence = evidence
		in.ValidUntil = &until
		in.Confidence = &confidence
		in.Dirty = &dirty
	}))
	if err != nil {
		t.Fatalf("NewVersion() = %v", err)
	}

	entities[0] = mustEntity(t, "Other", "component", ScopeProject)
	evidence[0] = mustEvidence(t, "mutated", EvidenceReport)
	until = until.Add(time.Hour)
	confidence = ConfidenceLow
	dirty = false

	if v.Entities()[0].Name() != "Motor" {
		t.Errorf("Entities()[0].Name() = %q, want %q", v.Entities()[0].Name(), "Motor")
	}
	if v.Evidence()[0].ID() != "evidence-1" {
		t.Errorf("Evidence()[0].ID() = %q, want %q", v.Evidence()[0].ID(), "evidence-1")
	}
	if !v.ValidUntil().Equal(time.Date(2026, 12, 31, 0, 0, 0, 0, time.UTC)) {
		t.Errorf("ValidUntil changed through pointer: %v", v.ValidUntil())
	}
	if v.Confidence() == nil || *v.Confidence() != ConfidenceHigh {
		t.Errorf("Confidence changed through pointer: %v", v.Confidence())
	}
	if v.Dirty() == nil || !*v.Dirty() {
		t.Error("Dirty changed through pointer")
	}
}

func TestNothingObtainedFromAccessorsChangesTheValue(t *testing.T) {
	v := validVersion(func(in *VersionInput) {
		in.Entities = []Entity{mustEntity(t, "Motor", "component", ScopeProject)}
		in.Evidence = []Evidence{mustEvidence(t, "evidence-1", EvidenceCommandResult)}
	})

	// Mutating the slices returned by accessors must not touch the value.
	entities := v.Entities()
	entities[0] = mustEntity(t, "Other", "component", ScopeProject)
	entities = append(entities, mustEntity(t, "Extra", "component", ScopeProject))
	evidence := v.Evidence()
	evidence[0] = mustEvidence(t, "mutated", EvidenceReport)
	evidence = append(evidence, mustEvidence(t, "extra", EvidenceReport))

	if got := v.Entities(); len(got) != 1 || got[0].Name() != "Motor" {
		t.Errorf("Entities() changed through accessor: %+v", got)
	}
	if got := v.Evidence(); len(got) != 1 || got[0].ID() != "evidence-1" {
		t.Errorf("Evidence() changed through accessor: %+v", got)
	}

	// Mutating pointers obtained from accessors must not touch the value.
	until := time.Date(2026, 12, 31, 0, 0, 0, 0, time.UTC)
	confidence := ConfidenceMedium
	dirty := true
	pinned := validVersion(func(in *VersionInput) {
		in.ValidUntil = &until
		in.Confidence = &confidence
		in.Dirty = &dirty
	})
	gotUntil := pinned.ValidUntil()
	*gotUntil = gotUntil.Add(time.Hour)
	gotConfidence := pinned.Confidence()
	*gotConfidence = ConfidenceLow
	gotDirty := pinned.Dirty()
	*gotDirty = false

	if !pinned.ValidUntil().Equal(until) {
		t.Errorf("ValidUntil changed through accessor: %v", pinned.ValidUntil())
	}
	if *pinned.Confidence() != ConfidenceMedium {
		t.Errorf("Confidence changed through accessor: %v", *pinned.Confidence())
	}
	if !*pinned.Dirty() {
		t.Error("Dirty changed through accessor")
	}
}

func TestZeroVersionIsRecognisableAndRefused(t *testing.T) {
	var zero MemoryVersion
	if !zero.IsZero() {
		t.Error("zero MemoryVersion not recognised as zero")
	}
	if err := zero.Validate(); !IsCode(err, CodeInvalidInput) {
		t.Errorf("zero.Validate() = %v, want invalid_input", err)
	}
	if validVersion(nil).IsZero() {
		t.Error("valid MemoryVersion reported as zero")
	}
	if err := validVersion(nil).Validate(); err != nil {
		t.Errorf("valid.Validate() = %v, want nil", err)
	}
}

func TestVersionDerivedValues(t *testing.T) {
	v := validVersion(func(in *VersionInput) { in.ProvenanceLevel = ProvenanceCited })

	if got := v.EffectiveProvenance(false); got != ProvenanceCited {
		t.Errorf("EffectiveProvenance(false) = %q, want %q", got, ProvenanceCited)
	}
	if got := v.EffectiveProvenance(true); got != ProvenanceSelected {
		t.Errorf("EffectiveProvenance(true) = %q, want %q", got, ProvenanceSelected)
	}
	if got := v.Authority(false); got != AuthorityUserCited {
		t.Errorf("Authority(false) = %q, want %q", got, AuthorityUserCited)
	}
	if got := v.Authority(true); got != AuthorityUserConfirmed {
		t.Errorf("Authority(true) = %q, want %q", got, AuthorityUserConfirmed)
	}
}

// §9, §3: commit is an optional informative part of a version: whitespace
// counts as absent and a stored commit is returned trimmed and copy-safe.
func TestVersionCommitIsOptionalAndTrimmed(t *testing.T) {
	withCommit := validVersion(func(in *VersionInput) { in.Commit = "  abc123def  " })
	if got := withCommit.Commit(); got != "abc123def" {
		t.Errorf("Commit() = %q, want %q", got, "abc123def")
	}
	blank := validVersion(func(in *VersionInput) { in.Commit = "   " })
	if got := blank.Commit(); got != "" {
		t.Errorf("Commit() for blank input = %q, want empty", got)
	}
	if got := validVersion(nil).Commit(); got != "" {
		t.Errorf("Commit() without input = %q, want empty", got)
	}
	if err := withCommit.Validate(); err != nil {
		t.Errorf("Validate() with commit = %v, want nil", err)
	}
}
