package domain

// ActorKind says who acts: a person, an agent or Mnemora itself. It never says
// which user or which agent.
type ActorKind string

const (
	ActorPerson  ActorKind = "person"
	ActorAgent   ActorKind = "agent"
	ActorMnemora ActorKind = "mnemora"
)

func (k ActorKind) Valid() bool {
	switch k {
	case ActorPerson, ActorAgent, ActorMnemora:
		return true
	}
	return false
}

// Actor identifies who performed an operation. It never says which client.
// The mandatory fields are enforced by Validate: person_id for a person,
// agent_id for an agent, and device_id in every case.
type Actor struct {
	Kind     ActorKind
	PersonID ID
	AgentID  ID
	DeviceID ID
}

// Validate checks the mandatory fields of the actor's kind. A whitespace-only
// value counts as absent.
func (a Actor) Validate() error {
	if !a.Kind.Valid() {
		return NewError(CodeInvalidInput, "actor_kind", nil)
	}
	switch a.Kind {
	case ActorPerson:
		if a.PersonID.IsEmpty() {
			return NewError(CodeInvalidInput, "person_id", nil)
		}
	case ActorAgent:
		if a.AgentID.IsEmpty() {
			return NewError(CodeInvalidInput, "agent_id", nil)
		}
	}
	if a.DeviceID.IsEmpty() {
		return NewError(CodeInvalidInput, "device_id", nil)
	}
	return nil
}
