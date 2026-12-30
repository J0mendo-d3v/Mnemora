// Package secretdetect implements port.SecretDetector with pattern rules:
// recognisable credential formats (known prefixes with their length and
// alphabet, JWT, HTTP Basic, PEM and PGP private key blocks, URLs and curl
// with credentials, connection strings) and assigned values for credential
// labels in English and Spanish, including compound names such as
// DB_PASSWORD, spring.datasource.password, dbPassword, apikey, clientsecret,
// AccountKey and SharedAccessKey, and sentences that state a credential.
//
// Hide on doubt (confirmed by the user on 2026-12-29): after a credential
// label with an assignment the value IS hidden whole, quoted or not, of any
// length from one character, unless it is in the closed list of innocent
// shapes: empty; a whole placeholder or marker; a boolean, null or none; a
// type name or SQL type; an unquoted function call or member access
// (getToken(), os.Getenv("X"), form.password1); or, only after `:` without
// quotes, prose of two or more ordinary words. Because memories are about
// code, five shapes that cannot be a literal secret also survive: a count of
// digits after a token or pass label (max_tokens = 512, tests pass: 163); an
// unquoted value that is exactly a credential label word or the label itself
// (MatchToken: token}, password: password, token=tokens[i]); code keywords and
// types as the first word (await, range, new, func, this, self, *string,
// []byte, Optional[str], map[string]int, {class: port.SecretPassword}); a
// value that is only a format verb (%v, %s, %q, %d, {}); and, for ambiguous
// labels (token, secret, credential, clave, key), `:` prose of letters-only
// words whichever they are (csrf_token: generado por sesión). Password labels
// keep the stricter rule, so `password: hunterdos la de pruebas` still hides
// `hunterdos`. A quoted string literal never enters those five shapes, and
// prose of `:` without quotes never enters any code shape. Mixed prose such as
// `password: hunterdos la de pruebas` hides the first word unless it is a
// function or documentation word. Markdown is handled as a format: a value in
// a code span is a quoted value whose backticks stay outside the match (except
// the documentation innocents: a type name, a placeholder, a boolean or null),
// emphasis or a code span around the label does not prevent recognising it,
// and only a value made solely of at most two `*`, `_`, `~` or backticks is a
// leftover mark. The false positives below are accepted on purpose as the
// price of that policy.
//
// It is a filter, not a guarantee (§7). False positives accepted on purpose:
//   - an innocent word right after a credential label assignment is hidden
//     (`password=secret`, `token=abc`, `clave: hunterdos`);
//   - `clave: T4` or any value with a digit or a symbol after `clave` is
//     hidden, even when it is a section name or a count;
//   - a mixed sentence after `:` hides its first ordinary word
//     (`password: hunterdos la de pruebas` hides `hunterdos`);
//   - a password that happens to look like a type, a boolean, a placeholder,
//     a whole marker, a format verb, a code keyword, a credential label word
//     or an unquoted function call is left alone;
//   - a connection string with a password key is hidden whole, including its
//     host and database, and a password value holding `;key=` is cut there.
//
// Known gaps, stated honestly:
//   - a secret with neither a recognisable prefix nor a credential label is
//     not detected: bare base64 or hex runs, high-entropy tokens, and a token
//     sent as a bare Authorization value without a scheme;
//   - a purely numeric token after a token or pass label, such as a one-time
//     code (`token: 482913`) or a `tests pass: 163` count, is a gap: digits
//     with optional `.`, `,`, `_`, `k`, `M` or `%` up to nine digits are left
//     alone as counts, and a quoted count (`token: "512"`) is hidden;
//   - an unquoted dotted chain of identifiers (`bearerToken=abc.def.ghi`) is
//     read as member access and left alone;
//   - an unquoted value equal to a credential label word (`password=token`)
//     is read as a variable and left alone;
//   - an unquoted table cell with several words
//     (`| password | texto cifrado con argon2 |`) stays as prose; a cell whose
//     whole value is a code span is quoted and hidden whole;
//   - an XML element is hidden whole up to its closing tag, whatever its
//     length or number of lines; another opening tag of the same label ends it
//     first, and with no closing tag only the first run up to whitespace or
//     `<` is hidden;
//   - prose with a verb leaves an unquoted ordinary word alone
//     (`the password is summer`), because words directly after the verb
//     decide;
//   - a bare `key` is not a credential label; only api, access, secret,
//     encryption, signing, auth, license, private, account, client, master,
//     storage and subscription keys are, and `primary_key`,
//     `idempotency_key`, `topic_key`, `foreign_key`, `cache_key` and
//     `public_key` are not;
//   - a label counts only as the last part of the name, so
//     `password_min_length` and `token_type` are not label assignments;
//   - placeholders and masks (${DB_PASSWORD}, <TU_CLAVE>, {{TOKEN}},
//     [secret:...]) are left alone on purpose, so a real value written in one
//     of those shapes is missed;
//   - a PEM block cut before its END line hides every byte after the BEGIN
//     line, because the body cannot be delimited otherwise;
//   - PGP private key blocks are detected only with the standard
//     "-----BEGIN PGP PRIVATE KEY BLOCK-----" header;
//   - certificates and public keys are not secrets and are left alone;
//   - an unquoted value ends at the delimiter that opened the enclosing span
//     of the same line (a quote, a backtick or a pipe that stands before the
//     label), at `)` inside parentheses and at `<` inside an XML element; a
//     value that holds one of those characters inside such a span is cut
//     there and its tail after the delimiter is kept, which is the price of
//     keeping the surrounding text valid;
//   - `&` and `;` end a value only in a query context (a `?` or `&` right
//     before the label); elsewhere they belong to the value, so a connection
//     string or query written without that marker is hidden whole;
//   - attached `-p<value>` needs a listed client (mysql, mysqldump,
//     mysqladmin, mariadb, mariadb-dump, mysqlimport, mysqlshow, sshpass) as
//     a word in the same command; a path to the binary counts by its last
//     component, a wrapper or prose before it is fine, but a client reached
//     through an alias or a script name is not;
//   - in escaped JSON (\"password\":\"x\") the backslashes stay outside the
//     match so the text around remains valid JSON; a value holding an escaped
//     quote is cut at that escaped quote.
package secretdetect

import (
	"regexp"
	"sort"
	"strings"
	"unicode"

	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// AssignmentLabels returns the lowercase labels of a credential assignment the
// detector recognises, in English and Spanish: single labels and the qualified
// key compounds (`api_key`, `private_key`, ...). A compound name counts when
// its last part is one of these. secretfilter keeps the same list for deciding
// whether a filtered text still has content, and a test fails if the two ever
// diverge.
func AssignmentLabels() []string {
	out := make([]string, 0, len(labels)+2*len(keyQualifiers))
	seen := make(map[string]bool)
	add := func(label string) {
		if !seen[label] {
			seen[label] = true
			out = append(out, label)
		}
	}
	for label := range labels {
		add(label)
	}
	for qualifier := range keyQualifiers {
		add(qualifier + "_key")
		add(qualifier + "-key")
	}
	sort.Strings(out)
	return out
}

// PasswordLabelSuffixes returns the labels recognised at the end of a
// compound name without a separator, such as PGPASSWORD, apikey or
// clientsecret. secretfilter uses the same list, and a test fails if the two
// ever diverge.
func PasswordLabelSuffixes() []string {
	out := make([]string, 0, len(compoundSuffixes))
	for suffix := range compoundSuffixes {
		out = append(out, suffix)
	}
	sort.Strings(out)
	return out
}

// classPriority breaks a tie between two rules that start at the same byte:
// the more specific format names the class of the merged match.
var classPriority = map[port.SecretClass]int{
	port.SecretPrivateKey:       0,
	port.SecretToken:            1,
	port.SecretAPIKey:           2,
	port.SecretConnectionString: 3,
	port.SecretPassword:         4,
}

// boundaryLeft is the left boundary of a prefix rule or a JWT: the start of
// the text, a character that cannot extend an identifier, or a literal escape
// sequence written as text in serialised logs (\n, \r, \t, \", \/, \uXXXX).
const boundaryLeft = `(?:^|[^A-Za-z0-9_]|\\[nrt"/]|\\u[0-9A-Fa-f]{4})`

type rule struct {
	re          *regexp.Regexp
	class       port.SecretClass
	classOf     func(string) port.SecretClass
	group       int
	acceptGroup int
	accept      func(string) bool
}

// Detector finds secrets with compiled rules. Its zero value is not usable;
// call New.
type Detector struct {
	rules []rule
}

// New builds the detector of the five secret classes of §7. Every rule is a Go
// regexp, which runs in time linear in the input, so a very long text is
// scanned in full without skipping its tail and without backtracking blowup.
func New() *Detector {
	return &Detector{rules: compileRules()}
}

func compileRules() []rule {
	var rules []rule

	// Private key blocks, including one cut before its END line: the block
	// then runs to the end of the text so no part of it survives.
	rules = append(rules,
		rule{re: regexp.MustCompile(`(?s)-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----|\z)`), class: port.SecretPrivateKey},
	)

	// A URL carrying a user and a password. A password that is wholly a
	// placeholder or an already-typed marker is left alone, while a real
	// password that contains a dollar sign or braces still matches.
	rules = append(rules,
		rule{re: regexp.MustCompile(`[A-Za-z][A-Za-z0-9+.-]*://(?:[^/\s:@]+)?:([^/\s@]+)@[^\s)\]},;"'<|\x60\\]*[^\s)\]},;"'.<|\x60\\]`), class: port.SecretConnectionString, acceptGroup: 1, accept: func(s string) bool { return !isWholePlaceholder(s) }},
	)

	// Known credential prefixes with their length and alphabet, in one
	// expression so the whole text is scanned once instead of once per
	// prefix. The plausibility check below rejects placeholders such as a
	// repeated single letter; the prefix names the class.
	prefixPatterns := []string{
		`sk-(?:proj-)?[A-Za-z0-9_-]{20,}`,
		`sk_(?:live|test)_[A-Za-z0-9]{16,}`,
		`AKIA[0-9A-Z]{16}`,
		`AIza[0-9A-Za-z_-]{30,}`,
		`SG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}`,
		`gh[pousr]_[A-Za-z0-9]{20,}`,
		`github_pat_[A-Za-z0-9_]{20,}`,
		`glpat-[A-Za-z0-9_-]{16,}`,
		`xox[baprs]-[A-Za-z0-9-]{10,}`,
		`npm_[A-Za-z0-9]{36}`,
		`pypi-[A-Za-z0-9_-]{16,}`,
		`hf_[A-Za-z0-9]{16,}`,
		`sk-ant-[A-Za-z0-9_-]{20,}`,
		`ya29\.[A-Za-z0-9_-]{20,}`,
		`AGE-SECRET-KEY-1[0-9A-Z]{20,}`,
	}
	rules = append(rules, rule{
		re:      regexp.MustCompile(boundaryLeft + `(` + strings.Join(prefixPatterns, "|") + `)`),
		classOf: prefixClass,
		group:   1,
		accept:  plausible,
	})

	// JSON Web Tokens: three base64url segments, the first starting with the
	// base64 of "{".
	rules = append(rules,
		rule{re: regexp.MustCompile(boundaryLeft + `(eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,})`), class: port.SecretToken, group: 1, accept: plausible},
	)

	// An explicit Bearer token: only the token is matched, not the scheme word.
	rules = append(rules,
		rule{re: regexp.MustCompile(`(?i)\bBearer[ \t]+([A-Za-z0-9._~+/=-]{20,})`), class: port.SecretToken, group: 1, accept: plausible},
	)

	// HTTP Basic credentials: only the base64 credential is matched, not the
	// scheme word.
	rules = append(rules,
		rule{re: regexp.MustCompile(`(?i)\bBasic[ \t]+([A-Za-z0-9+/]{12,}={0,2})`), class: port.SecretToken, group: 1, accept: plausibleBase64},
	)

	// curl credentials: only `user:password` after -u is matched, with either
	// quote style; the quotes stay outside the match.
	rules = append(rules,
		rule{re: regexp.MustCompile(`\bcurl\b[^\n]{0,200}?[ \t]-u[ \t]+['"]?([^\s:'"\[\]{}]+:[^\s'"\[\]{}]+)`), class: port.SecretConnectionString, group: 1},
	)

	// Connection strings: key=value pairs separated by semicolons with a
	// password key. Both orders are covered; a pair list without a password
	// key (timeout=30; retries=3) is innocent.
	rules = append(rules,
		rule{re: regexp.MustCompile(`(?i)(?:[A-Za-z][A-Za-z ]{0,20}=[^;=\n]*;\s*)+(?:Password|Pwd|Pass)\s*=\s*[^;\n]+`), class: port.SecretConnectionString},
		rule{re: regexp.MustCompile(`(?i)(?:^|[^?&A-Za-z0-9_])((?:Password|Pwd)\s*=\s*[^;\n]+(?:;\s*[A-Za-z][A-Za-z ]{0,20}=[^;=\n]*)+)`), class: port.SecretConnectionString, group: 1},
	)

	return rules
}

// prefixClass names the class of a prefixed credential from its prefix.
func prefixClass(s string) port.SecretClass {
	switch {
	case strings.HasPrefix(s, "AGE-SECRET-KEY-1"):
		return port.SecretPrivateKey
	case strings.HasPrefix(s, "sk-"), strings.HasPrefix(s, "sk_"),
		strings.HasPrefix(s, "AKIA"), strings.HasPrefix(s, "AIza"),
		strings.HasPrefix(s, "SG."):
		return port.SecretAPIKey
	default:
		return port.SecretToken
	}
}

// plausibleBase64 accepts a Basic credential that is long enough and mixes
// letters and digits, so an empty or placeholder base64 run is left alone.
func plausibleBase64(s string) bool {
	if len(s) < 12 {
		return false
	}
	var hasLetter, hasDigit bool
	for _, r := range s {
		switch {
		case unicode.IsLetter(r):
			hasLetter = true
		case unicode.IsDigit(r):
			hasDigit = true
		}
	}
	return hasLetter && (hasDigit || strings.HasSuffix(s, "=="))
}

// plausible rejects a placeholder-like run: a credential of these formats
// mixes digits with letters and has several distinct characters. The check is
// bounded to the first runes so a very long prefix run cannot be rescanned.
func plausible(s string) bool {
	s = headRunes(s, valuePropertyRunes)
	return hasDigitAndLetter(s) && hasThreeDistinct(s)
}

func hasThreeDistinct(value string) bool {
	first, second := rune(0), rune(0)
	for _, r := range value {
		if r == first || r == second {
			continue
		}
		if first == 0 {
			first = r
		} else if second == 0 {
			second = r
		} else {
			return true
		}
	}
	return false
}

type rawMatch struct {
	start, end int
	class      port.SecretClass
}

// Find returns the ordered, non-overlapping matches of text. When two rules
// overlap, their union is reported so no part of a secret remains.
func (d *Detector) Find(text string) []port.SecretMatch {
	if text == "" {
		return nil
	}

	var raw []rawMatch
	for _, r := range d.rules {
		for _, loc := range r.re.FindAllStringSubmatchIndex(text, -1) {
			start, end := loc[0], loc[1]
			if r.group > 0 {
				start, end = loc[2*r.group], loc[2*r.group+1]
			}
			if start < 0 || end <= start {
				continue
			}
			if r.accept != nil {
				acceptStart, acceptEnd := start, end
				if r.acceptGroup > 0 && 2*r.acceptGroup+1 < len(loc) {
					acceptStart, acceptEnd = loc[2*r.acceptGroup], loc[2*r.acceptGroup+1]
				}
				if acceptStart < 0 || !r.accept(text[acceptStart:acceptEnd]) {
					continue
				}
			}
			class := r.class
			if r.classOf != nil {
				class = r.classOf(text[start:end])
			}
			raw = append(raw, rawMatch{start: start, end: end, class: class})
		}
	}
	raw = append(raw, findAssignments(text)...)
	if len(raw) == 0 {
		return nil
	}

	sort.Slice(raw, func(i, j int) bool {
		if raw[i].start != raw[j].start {
			return raw[i].start < raw[j].start
		}
		if raw[i].end != raw[j].end {
			return raw[i].end > raw[j].end
		}
		return classPriority[raw[i].class] < classPriority[raw[j].class]
	})

	merged := []rawMatch{raw[0]}
	for _, m := range raw[1:] {
		last := &merged[len(merged)-1]
		if m.start < last.end {
			if m.end > last.end {
				last.end = m.end
			}
			if classPriority[m.class] < classPriority[last.class] && m.start == last.start {
				last.class = m.class
			}
			continue
		}
		merged = append(merged, m)
	}

	matches := make([]port.SecretMatch, len(merged))
	for i, m := range merged {
		matches[i] = port.SecretMatch{Start: m.start, End: m.end, Class: m.class}
	}
	return matches
}
