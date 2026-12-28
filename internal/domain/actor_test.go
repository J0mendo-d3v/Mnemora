package domain

import "testing"

func TestActorRejectsMissingMandatoryField(t *testing.T) {
	cases := []struct {
		name      string
		actor     Actor
		wantField string
	}{
		{
			name:      "person without person_id",
			actor:     Actor{Kind: ActorPerson, DeviceID: "device-1"},
			wantField: "person_id",
		},
		{
			name:      "person with whitespace-only person_id",
			actor:     Actor{Kind: ActorPerson, PersonID: "   ", DeviceID: "device-1"},
			wantField: "person_id",
		},
		{
			name:      "person without device_id",
			actor:     Actor{Kind: ActorPerson, PersonID: "person-1"},
			wantField: "device_id",
		},
		{
			name:      "agent without agent_id",
			actor:     Actor{Kind: ActorAgent, DeviceID: "device-1"},
			wantField: "agent_id",
		},
		{
			name:      "agent with whitespace-only agent_id",
			actor:     Actor{Kind: ActorAgent, AgentID: " \t ", DeviceID: "device-1"},
			wantField: "agent_id",
		},
		{
			name:      "agent without device_id",
			actor:     Actor{Kind: ActorAgent, AgentID: "agent-1"},
			wantField: "device_id",
		},
		{
			name:      "mnemora without device_id",
			actor:     Actor{Kind: ActorMnemora},
			wantField: "device_id",
		},
		{
			name:      "mnemora with whitespace-only device_id",
			actor:     Actor{Kind: ActorMnemora, DeviceID: "  "},
			wantField: "device_id",
		},
		{
			name:      "unknown kind",
			actor:     Actor{Kind: ActorKind("robot"), PersonID: "person-1", DeviceID: "device-1"},
			wantField: "actor_kind",
		},
		{
			name:      "empty kind",
			actor:     Actor{PersonID: "person-1", DeviceID: "device-1"},
			wantField: "actor_kind",
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			validateInvalidInput(t, tc.actor.Validate(), tc.wantField)
		})
	}
}

func TestActorAcceptsEachKindWithItsMandatoryFields(t *testing.T) {
	cases := []struct {
		name  string
		actor Actor
	}{
		{"person", Actor{Kind: ActorPerson, PersonID: "person-1", DeviceID: "device-1"}},
		{"agent", Actor{Kind: ActorAgent, AgentID: "agent-1", DeviceID: "device-1"}},
		{"mnemora", Actor{Kind: ActorMnemora, DeviceID: "device-1"}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if err := tc.actor.Validate(); err != nil {
				t.Errorf("Validate() = %v, want nil", err)
			}
		})
	}
}
