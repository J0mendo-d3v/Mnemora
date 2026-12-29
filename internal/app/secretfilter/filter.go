// Package secretfilter applies the secret detector of §7 to the free-text
// fields of a write: every detected secret becomes a typed marker, the rest of
// the text is kept, and the result says per field whether anything useful
// remains.
package secretfilter

import (
	"sort"
	"strings"
	"unicode"

	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// Marker reports that a field held a secret of a kind. It never carries the
// value, so it is safe to return to the client and to store in records.
type Marker struct {
	Field string
	Kind  port.SecretClass
}

// Result is the outcome of filtering a write's text fields. Values holds the
// filtered text of every input field, Markers lists one entry per field and
// kind that was replaced, UsefulFields says for each field whether it still
// holds content beyond markers, whitespace, punctuation and assignment labels,
// and Useful is UsefulFields["content"]: a write is rejected with
// secret_rejected only when its content has nothing useful left (§7).
type Result struct {
	Values       map[string]string
	Markers      []Marker
	UsefulFields map[string]bool
	Useful       bool
}

// ContentField is the field whose usefulness decides a secret_rejected write.
const ContentField = "content"

// marker renders the typed placeholder of §7 for a secret class.
func marker(class port.SecretClass) string {
	return "[secret:" + string(class) + "]"
}

// Filter replaces every secret the detector finds in the named text fields.
// The input map is never mutated. Markers are ordered by field name and, inside
// a field, by the order each kind first appears. Filtering an already filtered
// map is a no-op that reports no markers, because a marker is never detected
// again as a secret.
func Filter(detector port.SecretDetector, fields map[string]string) Result {
	names := make([]string, 0, len(fields))
	for name := range fields {
		names = append(names, name)
	}
	sort.Strings(names)

	result := Result{
		Values:       make(map[string]string, len(fields)),
		UsefulFields: make(map[string]bool, len(fields)),
	}
	seen := make(map[Marker]bool)

	for _, name := range names {
		value := fields[name]
		matches := detector.Find(value)
		filtered, markers := replaceMatches(value, matches)
		result.Values[name] = filtered
		result.UsefulFields[name] = usefulText(filtered)
		for _, kind := range markers {
			m := Marker{Field: name, Kind: kind}
			if seen[m] {
				continue
			}
			seen[m] = true
			result.Markers = append(result.Markers, m)
		}
	}

	result.Useful = result.UsefulFields[ContentField]
	return result
}

// replaceMatches rewrites text in one pass. It ignores a match outside the
// text or overlapping an earlier one so a misbehaving detector can never
// panic or corrupt the output.
func replaceMatches(text string, matches []port.SecretMatch) (string, []port.SecretClass) {
	var out strings.Builder
	out.Grow(len(text))
	var kinds []port.SecretClass
	cursor := 0
	for _, m := range matches {
		if m.Start < cursor || m.Start >= m.End || m.End > len(text) {
			continue
		}
		out.WriteString(text[cursor:m.Start])
		out.WriteString(marker(m.Class))
		cursor = m.End
		kinds = append(kinds, m.Class)
	}
	out.WriteString(text[cursor:])
	return out.String(), kinds
}

// assignmentLabels are the words that only name an assignment ("password =",
// "clave:"). A content that keeps nothing but these words and a marker has no
// useful content left and the memory is rejected with secret_rejected. A test
// checks this list matches the labels the detector adapter recognises.
var assignmentLabels = map[string]bool{
	"password":     true,
	"passwords":    true,
	"passwd":       true,
	"pwd":          true,
	"passphrase":   true,
	"passphrases":  true,
	"contraseña":   true,
	"contraseñas":  true,
	"contrasena":   true,
	"contrasenas":  true,
	"credencial":   true,
	"credenciales": true,
	"credential":   true,
	"credentials":  true,
	"clave":        true,
	"claves":       true,
	"pass":         true,
	"token":        true,
	"tokens":       true,
	"secret":       true,
	"secrets":      true,
	"secreto":      true,
	"secretos":     true,
}

// keyLabels are the qualified key labels (api_key, private_key, ...) that the
// detector recognises; a bare `key` is not a credential label.
var keyLabels = map[string]bool{
	"api": true, "access": true, "secret": true, "encryption": true,
	"signing": true, "auth": true, "license": true, "private": true,
	"account": true, "client": true, "master": true, "storage": true,
	"subscription": true,
}

// AssignmentLabels returns a copy of the labels this package treats as a bare
// credential assignment when deciding whether a field keeps content, including
// the qualified key compounds. A test checks it matches the labels the
// detector adapter recognises.
func AssignmentLabels() []string {
	out := make([]string, 0, len(assignmentLabels)+2*len(keyLabels))
	for label := range assignmentLabels {
		out = append(out, label)
	}
	for qualifier := range keyLabels {
		out = append(out, qualifier+"_key", qualifier+"-key")
	}
	sort.Strings(out)
	return out
}

// PasswordLabelSuffixes returns a copy of the credential labels this package
// recognises at the end of a compound name without a separator.
func PasswordLabelSuffixes() []string {
	out := make([]string, len(passwordSuffixes))
	copy(out, passwordSuffixes)
	return out
}

// passwordSuffixes mirror the detector's credential suffixes recognised at the
// end of a compound name without a separator; a test checks they match.
var passwordSuffixes = []string{
	"accesskey", "accesskeys", "accesstoken", "accesstokens", "apikey", "apikeys",
	"authtoken", "authtokens", "clientsecret", "clientsecrets",
	"credencial", "credenciales", "credential", "credentials",
	"contraseña", "contraseñas", "contrasena", "contrasenas",
	"passphrase", "passphrases", "passwd", "password", "passwords", "pwd",
	"secret", "secretkey", "secretkeys", "secrets", "secreto", "secretos",
	"token", "tokens",
}

// knownClasses lists every class of §7 so its marker is stripped even if a
// future detector returns one this package does not name itself.
var knownClasses = []port.SecretClass{
	port.SecretAPIKey,
	port.SecretToken,
	port.SecretPrivateKey,
	port.SecretPassword,
	port.SecretConnectionString,
}

// usefulText reports whether text keeps content beyond markers, whitespace,
// punctuation, symbols and the bare label of an assignment.
func usefulText(text string) bool {
	// Strip the typed markers first so the words inside them ("secret",
	// "token", "api_key") are not mistaken for useful prose.
	for _, kind := range knownClasses {
		text = strings.ReplaceAll(text, marker(kind), " ")
	}

	var word strings.Builder
	for _, r := range text {
		// Letters, digits, the underscore, the dash, the dot and parentheses
		// stay inside a word, so a compound label such as DB_PASSWORD,
		// spring.datasource.password or x-api-key is read as one word and a
		// code call such as getToken() is not mistaken for the label token.
		separator := unicode.IsSpace(r) || unicode.IsSymbol(r) ||
			(unicode.IsPunct(r) && !strings.ContainsRune("_-.()", r))
		if separator {
			if wordIsUseful(word.String()) {
				return true
			}
			word.Reset()
			continue
		}
		word.WriteRune(r)
	}
	return wordIsUseful(word.String())
}

// wordIsUseful reports whether a word keeps content. A bare credential label,
// alone or as the last part of a compound name (DB_PASSWORD, dbPassword,
// private_key), is not content.
func wordIsUseful(word string) bool {
	if word == "" {
		return false
	}
	// A word with no letter or digit is punctuation that stayed glued to the
	// text (a parenthesis, a quote); it is not content.
	if !hasLetterOrDigit(word) {
		return false
	}
	parts := splitWord(word)
	if len(parts) == 0 {
		return false
	}
	last := strings.ToLower(parts[len(parts)-1])
	if strings.ContainsAny(last, "()") {
		return true
	}
	if last == "key" {
		if len(parts) >= 2 {
			return !keyLabels[strings.ToLower(parts[len(parts)-2])]
		}
		return true
	}
	if assignmentLabels[last] {
		return false
	}
	if len(parts) >= 2 {
		prev := strings.ToLower(parts[len(parts)-2])
		if keyLabels[prev] {
			return false
		}
	}
	// A single token ending in a credential label without a separator,
	// such as PGPASSWORD, is that label alone.
	if len(parts) == 1 {
		for _, suffix := range passwordSuffixes {
			if len(last) > len(suffix) && strings.HasSuffix(last, suffix) {
				return false
			}
		}
	}
	return true
}

func hasLetterOrDigit(word string) bool {
	for _, r := range word {
		if unicode.IsLetter(r) || unicode.IsDigit(r) {
			return true
		}
	}
	return false
}

// splitWord splits a word on `_`, `-`, `.` and camelCase boundaries, matching
// how the detector reads compound labels.
func splitWord(word string) []string {
	var parts []string
	var current []rune
	runes := []rune(word)
	flush := func() {
		if len(current) > 0 {
			parts = append(parts, string(current))
			current = current[:0]
		}
	}
	for i, r := range runes {
		if r == '_' || r == '-' || r == '.' {
			flush()
			continue
		}
		if i > 0 && unicode.IsUpper(r) && unicode.IsLower(runes[i-1]) {
			flush()
		}
		current = append(current, r)
	}
	flush()
	return parts
}
