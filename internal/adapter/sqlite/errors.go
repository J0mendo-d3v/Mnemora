package sqlite

import (
	"errors"
	"fmt"
	"strings"

	driversqlite "modernc.org/sqlite"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
)

// corruptOrWrap keeps a corrupt or foreign file distinguishable from other
// failures while never echoing stored content: SQLite messages describe the
// schema or the file, not row values.
func corruptOrWrap(context string, err error) error {
	var se *driversqlite.Error
	if errors.As(err, &se) {
		switch se.Code() & 0xff {
		case 11, 26: // SQLITE_CORRUPT, SQLITE_NOTADB
			return fmt.Errorf("sqlite: %s: corrupt or foreign database: %w", context, err)
		}
	}
	return fmt.Errorf("sqlite: %s: %w", context, err)
}

// constraintFailure reports which rule of the schema a failed write broke, so
// the adapter can map it to the typed error the port promises. The message
// names only the table, the rule and the column, never a stored value.
type constraintFailure struct {
	table  string
	rule   string
	column string
}

// indexFields names the input a unique expression index refers to, because
// SQLite reports the index name instead of its columns for those.
var indexFields = map[string]string{
	"entities_identity":        "entity",
	"pending_cases_open_cause": "cause_code",
	"pending_cases_open_pair":  "memory_id",
}

// classifyConstraint reads a SQLITE_CONSTRAINT error. The driver prefixes the
// message with "constraint failed: " and suffixes the result code as " (NNN)",
// so both are trimmed before the rule is recognised.
func classifyConstraint(err error) (constraintFailure, bool) {
	var se *driversqlite.Error
	if !errors.As(err, &se) {
		return constraintFailure{}, false
	}
	if se.Code()&0xff != 19 { // SQLITE_CONSTRAINT
		return constraintFailure{}, false
	}
	msg := strings.TrimSpace(se.Error())
	msg = strings.TrimPrefix(msg, "constraint failed: ")
	if i := strings.LastIndex(msg, " ("); i >= 0 && strings.HasSuffix(msg, ")") {
		msg = strings.TrimSpace(msg[:i])
	}
	out := constraintFailure{}
	switch {
	case strings.HasPrefix(msg, "UNIQUE constraint failed: "):
		out.rule = "unique"
		columns := strings.TrimSpace(strings.TrimPrefix(msg, "UNIQUE constraint failed: "))
		if strings.HasPrefix(columns, "index '") {
			name := strings.TrimSuffix(strings.TrimPrefix(columns, "index '"), "'")
			out.rule = "index_unique"
			out.column = name
			return out, true
		}
		out.column = columns
		if dot := strings.Index(out.column, "."); dot >= 0 {
			out.table = out.column[:dot]
		}
		return out, true
	case strings.HasPrefix(msg, "FOREIGN KEY constraint failed"):
		out.rule = "foreign_key"
		return out, true
	case strings.HasPrefix(msg, "CHECK constraint failed: "):
		out.rule = "check"
		out.column = strings.TrimSpace(strings.TrimPrefix(msg, "CHECK constraint failed: "))
		return out, true
	case strings.HasPrefix(msg, "NOT NULL constraint failed: "):
		out.rule = "not_null"
		out.column = strings.TrimSpace(strings.TrimPrefix(msg, "NOT NULL constraint failed: "))
		if dot := strings.Index(out.column, "."); dot >= 0 {
			out.table = out.column[:dot]
		}
		return out, true
	}
	// RAISE(ABORT, '<rule>: <field>') from our own triggers and composite
	// rules written as `constraint: <field>` and `immutable: <table>`.
	if colon := strings.Index(msg, ":"); colon >= 0 {
		out.rule = strings.TrimSpace(msg[:colon])
		out.column = strings.TrimSpace(msg[colon+1:])
		if out.rule == "immutable" {
			out.table = out.column
			out.column = ""
		}
		return out, true
	}
	out.rule = "other"
	out.column = msg
	return out, true
}

func constraintError(failure constraintFailure) error {
	switch failure.rule {
	case "unique":
		return domain.NewError(domain.CodeInvalidInput, lastColumn(failure.column), nil)
	case "index_unique":
		field, ok := indexFields[failure.column]
		if !ok {
			field = failure.column
		}
		return domain.NewError(domain.CodeInvalidInput, field, nil)
	case "foreign_key":
		return domain.NewError(domain.CodeNotFound, "", nil)
	case "not_null":
		return domain.NewError(domain.CodeInvalidInput, lastColumn(failure.column), nil)
	case "check":
		return domain.NewError(domain.CodeInvalidInput, checkField(failure.column), nil)
	case "constraint":
		return domain.NewError(domain.CodeInvalidInput, failure.column, nil)
	case "immutable":
		return fmt.Errorf("sqlite: %s is immutable", failure.table)
	default:
		return domain.NewError(domain.CodeInvalidInput, failure.column, nil)
	}
}

func lastColumn(column string) string {
	column = strings.TrimSpace(strings.Split(column, ",")[0])
	if dot := strings.LastIndex(column, "."); dot >= 0 {
		column = column[dot+1:]
	}
	return strings.TrimSpace(column)
}

// checkField names the input a named CHECK constraint refers to. The names of
// the schema's constraints are `ck_<field>` so the mapping stays explicit.
func checkField(name string) string {
	name = strings.TrimSpace(name)
	name = strings.TrimPrefix(name, "ck_")
	// Pair rules are named ck_<field>_pair so the field they name stays
	// explicit when two columns must agree.
	return strings.TrimSuffix(name, "_pair")
}
