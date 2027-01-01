package domain

// ReasonCode is the fixed list of reasons a user may give for a permanent
// deletion (§14). It is never free text.
type ReasonCode string

const (
	ReasonIncorrect      ReasonCode = "incorrect"
	ReasonSensitiveData  ReasonCode = "sensitive_data"
	ReasonNoLongerUseful ReasonCode = "no_longer_useful"
	ReasonDuplicate      ReasonCode = "duplicate"
	ReasonOther          ReasonCode = "other"
)

// Valid reports whether the code is one of the fixed reasons of §14.
func (r ReasonCode) Valid() bool {
	switch r {
	case ReasonIncorrect, ReasonSensitiveData, ReasonNoLongerUseful,
		ReasonDuplicate, ReasonOther:
		return true
	}
	return false
}
