package secretdetect

import (
	"regexp"
	"sort"
	"strings"
	"unicode"
	"unicode/utf8"

	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// labelInfo is a credential label: the class it names, the last word of the
// name, whether it is ambiguous (`clave`, which often means "the point is")
// and whether unquoted `:` prose of ordinary words is left alone (`token`,
// `secret`, `credential`, `clave`, `key`).
type labelInfo struct {
	ambiguous    bool
	lenientProse bool
	class        port.SecretClass
	name         string
	label        string
}

// lenientProseNames are the label words whose unquoted `:` values may be prose
// of ordinary words whichever they are.
var lenientProseNames = map[string]bool{
	"token": true, "tokens": true, "secret": true, "secrets": true,
	"secreto": true, "secretos": true, "credencial": true, "credenciales": true,
	"credential": true, "credentials": true, "clave": true, "claves": true,
	"key": true,
}

// labels maps the last part of a compound name to its class. A label counts
// only when it is the last part of the compound name, so `password_min_length`
// and `token_type` are not label assignments. A bare `key` is not a label; it
// counts only together with a qualifier (see keyQualifiers).
var labels = map[string]labelInfo{
	"password":     {class: port.SecretPassword},
	"passwords":    {class: port.SecretPassword},
	"passwd":       {class: port.SecretPassword},
	"pwd":          {class: port.SecretPassword},
	"passphrase":   {class: port.SecretPassword},
	"passphrases":  {class: port.SecretPassword},
	"contraseña":   {class: port.SecretPassword},
	"contraseñas":  {class: port.SecretPassword},
	"contrasena":   {class: port.SecretPassword},
	"contrasenas":  {class: port.SecretPassword},
	"credencial":   {class: port.SecretPassword},
	"credenciales": {class: port.SecretPassword},
	"credential":   {class: port.SecretPassword},
	"credentials":  {class: port.SecretPassword},
	"clave":        {ambiguous: true, class: port.SecretPassword},
	"claves":       {ambiguous: true, class: port.SecretPassword},
	"pass":         {class: port.SecretPassword},
	"token":        {class: port.SecretToken},
	"tokens":       {class: port.SecretToken},
	"secret":       {class: port.SecretAPIKey},
	"secrets":      {class: port.SecretAPIKey},
	"secreto":      {class: port.SecretAPIKey},
	"secretos":     {class: port.SecretAPIKey},
}

// keyQualifiers are the words that turn `key` into a credential label when
// they precede it in a compound name; `primary key`, `idempotency_key`,
// `topic_key`, `foreign_key`, `cache_key`, `public_key` and a bare `key` are
// not credentials.
var keyQualifiers = map[string]labelInfo{
	"api":          {class: port.SecretAPIKey},
	"access":       {class: port.SecretAPIKey},
	"secret":       {class: port.SecretAPIKey},
	"encryption":   {class: port.SecretAPIKey},
	"signing":      {class: port.SecretAPIKey},
	"auth":         {class: port.SecretAPIKey},
	"license":      {class: port.SecretAPIKey},
	"private":      {class: port.SecretPrivateKey},
	"account":      {class: port.SecretAPIKey},
	"client":       {class: port.SecretAPIKey},
	"master":       {class: port.SecretAPIKey},
	"storage":      {class: port.SecretAPIKey},
	"subscription": {class: port.SecretAPIKey},
}

// compoundSuffixes are the labels recognised at the end of a compound name
// without a separator, such as PGPASSWORD, apikey, clientsecret or authtoken.
var compoundSuffixes = map[string]labelInfo{
	"password":      {class: port.SecretPassword},
	"passwords":     {class: port.SecretPassword},
	"passwd":        {class: port.SecretPassword},
	"pwd":           {class: port.SecretPassword},
	"passphrase":    {class: port.SecretPassword},
	"passphrases":   {class: port.SecretPassword},
	"contraseña":    {class: port.SecretPassword},
	"contraseñas":   {class: port.SecretPassword},
	"contrasena":    {class: port.SecretPassword},
	"contrasenas":   {class: port.SecretPassword},
	"credencial":    {class: port.SecretPassword},
	"credenciales":  {class: port.SecretPassword},
	"credential":    {class: port.SecretPassword},
	"credentials":   {class: port.SecretPassword},
	"token":         {class: port.SecretToken},
	"tokens":        {class: port.SecretToken},
	"secret":        {class: port.SecretAPIKey},
	"secrets":       {class: port.SecretAPIKey},
	"secreto":       {class: port.SecretAPIKey},
	"secretos":      {class: port.SecretAPIKey},
	"apikey":        {class: port.SecretAPIKey},
	"apikeys":       {class: port.SecretAPIKey},
	"accesskey":     {class: port.SecretAPIKey},
	"accesskeys":    {class: port.SecretAPIKey},
	"secretkey":     {class: port.SecretAPIKey},
	"secretkeys":    {class: port.SecretAPIKey},
	"clientsecret":  {class: port.SecretAPIKey},
	"clientsecrets": {class: port.SecretAPIKey},
	"accesstoken":   {class: port.SecretToken},
	"accesstokens":  {class: port.SecretToken},
	"authtoken":     {class: port.SecretToken},
	"authtokens":    {class: port.SecretToken},
}

// compoundSuffixesSorted is the ordered list of compoundSuffixes keys, longest
// first so a longer label wins over a shorter suffix of it.
var compoundSuffixesSorted = func() []string {
	out := make([]string, 0, len(compoundSuffixes))
	for suffix := range compoundSuffixes {
		out = append(out, suffix)
	}
	sort.Slice(out, func(i, j int) bool {
		if len(out[i]) != len(out[j]) {
			return len(out[i]) > len(out[j])
		}
		return out[i] < out[j]
	})
	return out
}()

// docWords are values that name a type, a placeholder or documentation rather
// than a credential; none of them is accepted as an assigned secret. The list
// is the closed list of innocent shapes of the hide-on-doubt policy.
var docWords = map[string]bool{
	"string": true, "str": true, "text": true, "int": true, "integer": true,
	"bool": true, "boolean": true, "float": true, "double": true, "real": true,
	"number": true, "numeric": true, "decimal": true, "bytes": true,
	"varchar": true, "nvarchar": true, "char": true, "clob": true, "blob": true,
	"uuid": true, "json": true, "object": true, "array": true, "any": true,
	"unknown": true, "null": true, "none": true, "nil": true, "true": true,
	"false": true, "undefined": true, "empty": true, "yes": true, "no": true,
	"serial": true, "bigint": true, "smallint": true, "tinyint": true,
	"timestamp": true, "datetime": true, "date": true, "time": true,
	"enum": true, "bit": true, "bytea": true, "money": true, "interval": true,
	"required": true, "obligatorio": true, "opcional": true, "optional": true,
	"obligatoria": true, "valor": true, "value": true, "variable": true,
	"changeme": true, "placeholder": true, "example": true, "sample": true,
	"jwt": true, "oauth": true, "bearer": true, "basic": true, "bcrypt": true,
	"argon2": true, "argon2id": true, "scrypt": true, "pbkdf2": true,
}

// functionWords are articles, prepositions and other function or documentation
// words: after a label they mark prose rather than a value.
var functionWords = map[string]bool{
	"el": true, "la": true, "los": true, "las": true, "un": true, "una": true,
	"unos": true, "unas": true, "de": true, "del": true, "al": true, "a": true,
	"en": true, "con": true, "por": true, "para": true, "que": true, "y": true,
	"o": true, "se": true, "su": true, "sus": true, "lo": true, "le": true,
	"this": true, "that": true, "the": true, "an": true, "of": true,
	"in": true, "on": true, "at": true, "to": true, "for": true, "with": true,
	"and": true, "or": true, "is": true, "are": true, "be": true, "it": true,
	"obligatorio": true, "obligatoria": true, "opcional": true, "required": true,
	"optional": true, "valor": true, "value": true, "variable": true,
	"ejemplo": true, "example": true, "nota": true, "note": true,
	"ver": true, "see": true, "véase": true, "consulte": true, "usar": true,
	"use": true, "poner": true, "set": true,
}

// proseVerbs are the words that connect a label and its value in a sentence
// ("la contraseña es Verano2026", "the password is Summer2026", "token: usar
// X").
var proseVerbs = map[string]bool{
	"es": true, "is": true, "son": true, "are": true,
	"usar": true, "use": true, "poner": true, "set": true,
}

// maxProseGap bounds how many words may sit between the label and the verb
// in a sentence that states a credential.
const maxProseGap = 8

// valueContext says whether the assignment used `:` (the only operator after
// which unquoted prose is left alone) or another form (`=`, `:=`, `=>`, a
// table cell, an XML element or an option).
type valueContext int

const (
	ctxEquals valueContext = iota
	ctxColon
)

// scanState keeps the per-Find caches that keep the scan linear on very long
// input: the end of the last unquoted run and the line-end beyond which an
// unclosed quote cannot have a closing partner.
type scanState struct {
	text        string
	hasRun      bool
	runStart    int
	runEnd      int
	runDelim    byte
	runQuery    bool
	deadQuoteAt [2]int // index 0 for '"', index 1 for '\''
	span        spanTracker
}

func newScanState(text string) *scanState {
	return &scanState{text: text, span: spanTracker{text: text}}
}

// spanTracker follows the open quote, backtick or pipe span of the current
// line from left to right, so the delimiter of a value is known in O(1) at
// each position and the whole scan stays linear.
type spanTracker struct {
	text    string
	pos     int
	delim   byte
	escaped bool
	parens  int
	angles  int
}

func (s *spanTracker) reset() {
	s.pos = 0
	s.delim = 0
	s.escaped = false
	s.parens = 0
	s.angles = 0
}

// advanceTo feeds the text up to, but not including, target.
func (s *spanTracker) advanceTo(target int) {
	text := s.text
	if target > len(text) {
		target = len(text)
	}
	for s.pos < target {
		i := s.pos
		c := text[i]
		if c == '\n' || c == '\r' {
			s.delim, s.escaped, s.parens, s.angles = 0, false, 0, 0
			s.pos = i + 1
			continue
		}
		if s.delim == 0 && c == '\\' && i+1 < len(text) && text[i+1] == '"' {
			s.delim, s.escaped = '"', true
			s.pos = i + 2
			continue
		}
		if s.delim == 0 {
			switch c {
			case '"', '`', '|':
				s.delim, s.escaped = c, false
			case '\'':
				if !apostropheInWord(text, i) {
					s.delim, s.escaped = '\'', false
				}
			case '(':
				s.parens++
			case ')':
				if s.parens > 0 {
					s.parens--
				}
			case '<':
				if i+1 < len(text) {
					n := text[i+1]
					if n == '/' {
						if s.angles > 0 {
							s.angles--
						}
					} else if n >= 'a' && n <= 'z' || n >= 'A' && n <= 'Z' || n == '!' {
						s.angles++
					}
				}
			}
			s.pos = i + 1
			continue
		}
		if s.escaped {
			if c == '\\' && i+1 < len(text) && text[i+1] == '"' {
				s.delim, s.escaped = 0, false
				s.pos = i + 2
				continue
			}
			s.pos = i + 1
			continue
		}
		if c == s.delim {
			if (s.delim == '"' || s.delim == '\'') && oddBackslashes(text, i) {
				s.pos = i + 1
				continue
			}
			s.delim = 0
		}
		s.pos = i + 1
	}
}

// apostropheInWord reports whether the apostrophe at i sits inside a word
// (don't, l'eau), where it does not open a span.
func apostropheInWord(text string, i int) bool {
	if i == 0 || i+1 >= len(text) {
		return false
	}
	prev, _ := utf8.DecodeLastRuneInString(text[:i])
	next, _ := utf8.DecodeRuneInString(text[i+1:])
	return (unicode.IsLetter(prev) || unicode.IsDigit(prev)) &&
		(unicode.IsLetter(next) || unicode.IsDigit(next))
}

// scanContext is the enclosing delimiter and the query-string context of an
// assignment, decided once at the label and passed to scanValue.
type scanContext struct {
	delim  byte
	query  bool
	parens bool
	angles bool
}

// findAssignments scans the text for `label = value`, `label: value`,
// `label := value`, `label => value`, table cells, XML elements, option
// values and sentences that state a credential. Every scan is linear in the
// input length, so a very long text is scanned in full without skipping it.
func findAssignments(text string) []rawMatch {
	st := newScanState(text)
	var matches []rawMatch

	for i := 0; i < len(text); i++ {
		c := text[i]
		var startAfter int
		ctx := ctxEquals
		switch c {
		case ':':
			if i+1 < len(text) && text[i+1] == '=' {
				startAfter = i + 2
			} else {
				startAfter = i + 1
				ctx = ctxColon
			}
		case '=':
			if i+1 < len(text) && text[i+1] == '=' {
				continue
			}
			prev := i - 1
			for prev >= 0 && isMarkdownMark(text[prev]) {
				prev--
			}
			if prev >= 0 && strings.ContainsRune("=!<>+-*/%&|", rune(text[prev])) {
				continue
			}
			if i+1 < len(text) && text[i+1] == '>' {
				startAfter = i + 2
			} else {
				startAfter = i + 1
			}
		default:
			continue
		}

		st.span.advanceTo(i)
		if c == ':' && isTypeAnnotation(text, i) {
			continue
		}
		label, labelStart := labelBefore(text, i)
		if c == '=' {
			label, labelStart = labelBeforeEquals(text, i)
		}
		if label == "" {
			continue
		}
		info, ok := classifyLabel(label)
		if !ok {
			continue
		}
		sc := scanContext{delim: st.span.delim, parens: st.span.parens > 0, angles: st.span.angles > 0}
		if labelStart > 0 && (text[labelStart-1] == '?' || text[labelStart-1] == '&') {
			sc.query = true
		}
		if label == "secret" && labelStart > 0 && text[labelStart-1] == '[' &&
			labelStart+len(label) < len(text) && text[labelStart+len(label)] == ':' {
			// An already-typed marker of an earlier pass is left alone.
			continue
		}
		if labelStart > 0 && isEmphasisMark(text[labelStart-1]) {
			// Emphasis around the label may close after the operator
			// (`**password:** X`); the closing emphasis marks are not the
			// value. A backtick is a code span delimiter, not emphasis.
			j := startAfter
			for j < len(text) && (text[j] == ' ' || text[j] == '\t') && j == startAfter {
				j++
			}
			for j < len(text) && isEmphasisMark(text[j]) {
				j++
			}
			startAfter = j
		}
		value, found := st.scanValue(startAfter, sc)
		if !found {
			// A value alone on the next, more indented line after `label:`.
			if ctx == ctxColon {
				if next, ok := st.scanNextLineValue(startAfter, lineIndent(text, i)); ok &&
					acceptValue(info, next, ctxEquals, text, scanContext{}) {
					matches = append(matches, rawMatch{start: next.start, end: next.end, class: info.class})
				}
			}
			continue
		}
		value = trimPlaceholderTail(value)
		if !sc.query && !value.quoted {
			value = trimConnectionTail(value, text)
		}
		if acceptValue(info, value, ctx, text, sc) {
			matches = append(matches, rawMatch{start: value.start, end: value.end, class: info.class})
			// An accepted value is hidden whole, so skipping over it keeps the
			// scan linear; a rejected one must not hide what follows. A code
			// span's closing backtick stays outside the match and is skipped
			// here so it does not open another span.
			i = value.end - 1
			if value.bare && value.quoted && value.end < len(text) && text[value.end] == '`' {
				i = value.end
			}
		}
	}

	matches = append(matches, findTableAssignments(text)...)
	matches = append(matches, findXMLAssignments(text)...)
	matches = append(matches, findProseAssignments(st)...)
	matches = append(matches, findOptionAssignments(st)...)
	matches = append(matches, findAttachedShortPassword(text)...)
	return matches
}

// structLiteralAhead reports whether text starts with `{field:` as a struct
// literal does, so only those values may hold spaces up to their closing
// brace; a secret that merely starts with `{` ends at whitespace.
func structLiteralAhead(text string) bool {
	i := 1
	for i < len(text) {
		r, size := utf8.DecodeRuneInString(text[i:])
		if !unicode.IsLetter(r) && !unicode.IsDigit(r) && r != '_' {
			break
		}
		i += size
	}
	if i == 1 || i >= len(text) {
		return false
	}
	rest := strings.TrimLeft(text[i:], " \t")
	return strings.HasPrefix(rest, ":")
}

// trimPlaceholderTail cuts a value that starts with a whole placeholder or
// marker and continues with another assignment (`${API_KEY}&password=x`), so
// the rejected placeholder never hides what follows it.
func trimPlaceholderTail(v valueSpan) valueSpan {
	if v.quoted {
		return v
	}
	raw := v.raw
	closeAt := -1
	switch {
	case strings.HasPrefix(raw, "${"):
		if k := strings.IndexByte(raw[2:], '}'); k >= 0 {
			closeAt = k + 3
		}
	case strings.HasPrefix(raw, "{{"):
		if k := strings.Index(raw[2:], "}}"); k >= 0 {
			closeAt = k + 4
		}
	case strings.HasPrefix(raw, "<"):
		if k := strings.IndexByte(raw[1:], '>'); k >= 0 {
			closeAt = k + 2
		}
	case strings.HasPrefix(raw, "["):
		if k := strings.IndexByte(raw[1:], ']'); k >= 0 {
			closeAt = k + 2
		}
	}
	if closeAt > 0 && closeAt < len(raw) && (raw[closeAt] == '&' || raw[closeAt] == ';') {
		return valueSpan{start: v.start, end: v.start + closeAt, raw: raw[:closeAt]}
	}
	return v
}

// trimConnectionTail cuts an unquoted value at `;` when a `key=` pair follows,
// so in `AccountKey=x;EndpointSuffix=y` only the key's value is hidden and the
// rest of the connection string survives.
func trimConnectionTail(v valueSpan, text string) valueSpan {
	raw := v.raw
	// Only a bounded prefix is inspected: a connection string is short and a
	// very long secret must not cost a full rescan for every assignment.
	limit := len(headRunes(raw, valuePropertyRunes))
	for i := 0; i < limit; i++ {
		if raw[i] != ';' {
			continue
		}
		rest := raw[i+1:]
		eq := strings.IndexByte(rest, '=')
		if eq <= 0 {
			continue
		}
		key := strings.TrimSpace(rest[:eq])
		if isConnectionKey(key) {
			return valueSpan{start: v.start, end: v.start + i, raw: raw[:i]}
		}
	}
	return v
}

// isConnectionKey reports whether s names a key of a connection string: it
// starts with a letter and holds only label runes, so `;x=` is a key while
// `;_=` and `;1=` are part of a secret.
func isConnectionKey(s string) bool {
	if s == "" || !isLabelRune(rune(s[0])) || s[0] < 'A' || (s[0] > 'Z' && s[0] < 'a') || s[0] > 'z' {
		return false
	}
	return isLabelRuneChain(s)
}

// isLabelRuneChain reports whether s is a non-empty run of label runes.
func isLabelRuneChain(s string) bool {
	if s == "" {
		return false
	}
	for _, r := range s {
		if !isLabelRune(r) {
			return false
		}
	}
	return true
}

// lineIndent counts the leading spaces of the line containing pos.
func lineIndent(text string, pos int) int {
	start := pos
	for start > 0 && text[start-1] != '\n' {
		start--
	}
	n := 0
	for start+n < len(text) && (text[start+n] == ' ' || text[start+n] == '\t') {
		n++
	}
	return n
}

// findTableAssignments finds a Markdown table row `| password | Abc12345 |`.
func findTableAssignments(text string) []rawMatch {
	var matches []rawMatch
	for lineStart := 0; lineStart < len(text); {
		lineEnd := strings.IndexAny(text[lineStart:], "\n\r")
		end := len(text)
		if lineEnd >= 0 {
			end = lineStart + lineEnd
		}
		var cells [][2]int
		inCode := false
		for i := lineStart; i < end; i++ {
			if text[i] == '`' && i != lineStart && i != end-1 {
				inCode = !inCode
				continue
			}
			if text[i] == '|' && !inCode {
				cells = append(cells, [2]int{i + 1, -1})
				if len(cells) >= 2 {
					cells[len(cells)-2][1] = i
				}
			}
		}
		if len(cells) >= 2 {
			cells[len(cells)-1][1] = end
		}
		for i := 0; i+1 < len(cells); i++ {
			label := stripMarkdownLabel(text[cells[i][0]:cells[i][1]])
			info, ok := classifyLabel(label)
			if !ok {
				continue
			}
			value := unwrapCodeSpan(trimSpan(text, cells[i+1][0], cells[i+1][1]))
			if value.start >= value.end {
				continue
			}
			if !value.quoted && strings.ContainsAny(value.raw, " \t") {
				// An unquoted table cell with several words is prose.
				continue
			}
			if acceptValue(info, value, ctxEquals, text, scanContext{}) {
				matches = append(matches, rawMatch{start: value.start, end: value.end, class: info.class})
			}
		}
		if lineEnd < 0 {
			break
		}
		lineStart = end + 1
	}
	return matches
}

// findXMLAssignments finds `<password>Abc12345</password>`. The closing tag is
// searched without a length limit and in linear total time: each label keeps
// one forward cursor over its candidate tags, never moving backwards, so no
// text is looked at twice for the same label. An element is hidden whole up to
// its closing tag, whatever its length or number of lines; when another
// opening tag of the same label appears first, the element ends there. With no
// closing tag left, the first run up to whitespace or `<` is hidden.
func findXMLAssignments(text string) []rawMatch {
	var matches []rawMatch
	type xmlState struct {
		// closePos is the next closing tag not yet consumed, or -1 when none
		// is known; noneLeft means no closing tag is left anywhere after the
		// cursor, so the search is never repeated for this label.
		closePos int
		noneLeft bool
	}
	states := make(map[string]*xmlState)
	for i := 0; i+1 < len(text); i++ {
		if text[i] != '<' || text[i+1] == '/' || text[i+1] == '!' || text[i+1] == '?' {
			continue
		}
		nameEnd := i + 1
		for nameEnd < len(text) {
			r, size := utf8.DecodeRuneInString(text[nameEnd:])
			if !isLabelRune(r) {
				break
			}
			nameEnd += size
		}
		if nameEnd == i+1 || nameEnd >= len(text) || text[nameEnd] != '>' {
			continue
		}
		label := text[i+1 : nameEnd]
		info, ok := classifyLabel(label)
		if !ok {
			continue
		}

		st := states[label]
		if st == nil {
			st = &xmlState{closePos: -1}
			states[label] = st
		}
		contentStart := nameEnd + 1
		opening := "<" + label + ">"
		closing := "</" + label + ">"
		if st.closePos < contentStart && !st.noneLeft {
			// Find the first closing tag after contentStart, without a limit.
			st.closePos = -1
			if rel := strings.Index(text[contentStart:], closing); rel >= 0 {
				st.closePos = contentStart + rel
			} else {
				st.noneLeft = true
			}
		}
		if st.closePos < 0 {
			// No closing tag left for this label. A placeholder tag such as
			// `<PASS>` or `<TU_CLAVE>` is not an element: it is left to the
			// placeholder rule. Any other unclosed element hides the first run
			// up to whitespace or `<`.
			if isPlaceholderTag(label) || (i > 0 && (text[i-1] == ':' || text[i-1] == '=')) {
				continue
			}
			end := contentStart
			for end < len(text) && text[end] != '<' && !isXMLSpace(text[end]) {
				end++
			}
			value := trimXMLSpan(text, contentStart, end)
			if value.start < value.end && acceptXMLValue(info, value, text) {
				matches = append(matches, rawMatch{start: value.start, end: value.end, class: info.class})
			}
			continue
		}
		// A later opening tag of the same label before the closing tag ends
		// this element; the loop will visit it next.
		if openRel := strings.Index(text[contentStart:st.closePos], opening); openRel >= 0 {
			openPos := contentStart + openRel
			value := trimXMLSpan(text, contentStart, openPos)
			if value.start < value.end && acceptXMLValue(info, value, text) {
				matches = append(matches, rawMatch{start: value.start, end: value.end, class: info.class})
			}
			i = openPos - 1
			continue
		}
		value := trimXMLSpan(text, contentStart, st.closePos)
		if value.start < value.end && acceptXMLValue(info, value, text) {
			matches = append(matches, rawMatch{start: value.start, end: value.end, class: info.class})
		}
		i = st.closePos + len(closing) - 1
		st.closePos = -1
	}
	return matches
}

// isPlaceholderTag reports whether an opening tag name is written like a
// placeholder (`PASS`, `TU_CLAVE`, `YOUR_SECRET`): all uppercase letters,
// digits and underscores.
func isPlaceholderTag(label string) bool {
	hasUpper := false
	for _, r := range label {
		switch {
		case r >= 'A' && r <= 'Z':
			hasUpper = true
		case r >= '0' && r <= '9' || r == '_':
		default:
			return false
		}
	}
	return hasUpper
}

// isXMLSpace reports whether c is whitespace that ends an unclosed XML value.
func isXMLSpace(c byte) bool {
	return c == ' ' || c == '\t' || c == '\n' || c == '\r'
}

// trimXMLSpan trims spaces, tabs and line breaks around an XML element value.
func trimXMLSpan(text string, start, end int) valueSpan {
	start = trimStart(text, start, end)
	end = trimEnd(text, start, end)
	if start >= end {
		return valueSpan{}
	}
	return valueSpan{start: start, end: end, raw: text[start:end]}
}

func trimStart(text string, start, end int) int {
	for start < end && strings.ContainsRune(" \t\n\r", rune(text[start])) {
		start++
	}
	return start
}

func trimEnd(text string, start, end int) int {
	for end > start && strings.ContainsRune(" \t\n\r", rune(text[end-1])) {
		end--
	}
	return end
}

// acceptXMLValue applies the closed list to the content of an XML element:
// empty, a type name, a placeholder, a boolean or null is left alone;
// anything else, spaces included, is hidden.
func acceptXMLValue(info labelInfo, v valueSpan, text string) bool {
	inner := v.raw
	if strings.TrimSpace(inner) == "" {
		return false
	}
	if isAssignmentPlaceholder(inner) {
		return false
	}
	head := headRunes(inner, valuePropertyRunes)
	lowered := strings.ToLower(strings.TrimSpace(head))
	if docWords[lowered] || functionWords[lowered] || proseVerbs[lowered] {
		return false
	}
	if info.ambiguous && !hasDigitOrSymbol(inner) {
		return false
	}
	return true
}

// findOptionAssignments finds a command-line option with a separate value,
// such as `--password Abc12345`. The value must look like a credential.
func findOptionAssignments(st *scanState) []rawMatch {
	text := st.text
	st.span.reset()
	var matches []rawMatch
	for i := 0; i+2 < len(text); i++ {
		if text[i] != '-' || text[i+1] != '-' {
			continue
		}
		if i > 0 {
			r, _ := utf8.DecodeLastRuneInString(text[:i])
			if !unicode.IsSpace(r) && r != '(' && r != ';' {
				continue
			}
		}
		j := i + 2
		for j < len(text) {
			r, size := utf8.DecodeRuneInString(text[j:])
			if !isLabelRune(r) {
				break
			}
			j += size
		}
		label := text[i+2 : j]
		info, ok := classifyLabel(label)
		if !ok {
			continue
		}
		if j < len(text) && text[j] == '=' {
			j++
		}
		st.span.advanceTo(i)
		value, found := st.scanValue(j, scanContext{delim: st.span.delim, parens: st.span.parens > 0, angles: st.span.angles > 0})
		if !found {
			continue
		}
		if acceptValue(info, value, ctxEquals, text, scanContext{}) {
			matches = append(matches, rawMatch{start: value.start, end: value.end, class: info.class})
		}
	}
	return matches
}

// findAttachedShortPassword finds `mysql -u root -pAbc12345`, where the short
// `-p` option carries the password attached. The value must look like a
// credential, so a bare `-p` is not a password. A listed client has to appear
// as a word in the same command, in any position, so a path, a wrapper, an
// assignment or prose before it is fine; separators inside quotes do not
// split commands. Each character is visited a constant number of times.
func findAttachedShortPassword(text string) []rawMatch {
	var matches []rawMatch
	for start := 0; start < len(text); {
		end := statementEnd(text, start)
		stmt := text[start:end]
		if hasAttachedPasswordClient(stmt) {
			for i := 0; i+2 < len(stmt); i++ {
				if stmt[i] != '-' || stmt[i+1] != 'p' {
					continue
				}
				if i > 0 && stmt[i-1] != ' ' && stmt[i-1] != '\t' {
					continue
				}
				valueStart := i + 2
				if stmt[valueStart] == ' ' || stmt[valueStart] == '\t' || stmt[valueStart] == '-' {
					continue
				}
				valueEnd := valueStart
				if quote := stmt[valueStart]; quote == '"' || quote == '\'' {
					// A quoted attached value: the quotes stay outside the match.
					valueStart++
					valueEnd = valueStart
					for valueEnd < len(stmt) && stmt[valueEnd] != quote && stmt[valueEnd] != '\n' {
						valueEnd++
					}
					if valueEnd >= len(stmt) || stmt[valueEnd] != quote || valueEnd == valueStart {
						continue
					}
					if acceptsAttachedValue(stmt[valueStart:valueEnd]) {
						matches = append(matches, rawMatch{start: start + valueStart, end: start + valueEnd, class: port.SecretPassword})
					}
					continue
				}
				for valueEnd < len(stmt) {
					r, size := utf8.DecodeRuneInString(stmt[valueEnd:])
					if unicode.IsSpace(r) || r == '"' || r == '\'' || r == '`' {
						break
					}
					if stmt[valueEnd] == '\\' && valueEnd+1 < len(stmt) && stmt[valueEnd+1] == '"' {
						break
					}
					valueEnd += size
				}
				value := stmt[valueStart:valueEnd]
				if strings.HasSuffix(value, ".") && valueEnd == len(stmt) {
					value = strings.TrimSuffix(value, ".")
					valueEnd--
				}
				if acceptsAttachedValue(value) {
					matches = append(matches, rawMatch{start: start + valueStart, end: start + valueEnd, class: port.SecretPassword})
				}
			}
		}
		start = end + 1
	}
	return matches
}

// acceptsAttachedValue applies the closed list to the attached `-p` value:
// empty, a placeholder, a documentation word or a code expression is left
// alone; anything else, quoted or not, is hidden.
func acceptsAttachedValue(value string) bool {
	if value == "" || isAssignmentPlaceholder(value) || isCodeValue(value, "", 0) {
		return false
	}
	lowered := strings.ToLower(strings.TrimRight(value, ".,;!?"))
	return !docWords[lowered] && !functionWords[lowered] && !proseVerbs[lowered]
}

// statementEnd returns the end of the command starting at start, stopping at
// a statement separator outside quotes.
func statementEnd(text string, start int) int {
	var quote byte
	for i := start; i < len(text); i++ {
		c := text[i]
		if quote != 0 {
			if c == quote {
				quote = 0
			} else if c == '\\' && quote != '`' && i+1 < len(text) {
				i++
			}
			continue
		}
		if c == '\\' && i+1 < len(text) {
			// Escaped JSON: a backslash-escaped quote is not a quote delimiter
			// for splitting commands.
			if text[i+1] == '"' {
				i++
				continue
			}
		}
		switch c {
		case '"', '\'', '`':
			quote = c
		case '\n', '\r', ';', '|', '&', '(', ')', '<', '\x00':
			return i
		}
	}
	return len(text)
}

// attachedPasswordCommands are the client commands whose `-p<value>` option
// carries a password.
var attachedPasswordCommands = map[string]bool{
	"mysql": true, "mysqldump": true, "mysqladmin": true, "mariadb": true,
	"mariadb-dump": true, "mysqlimport": true, "mysqlshow": true, "sshpass": true,
}

// hasAttachedPasswordClient reports whether a word of stmt is a listed client.
// A word ends at whitespace or punctuation, and a path counts by its last
// component, so /usr/bin/mysql and docker exec db mysql both count.
func hasAttachedPasswordClient(stmt string) bool {
	for i := 0; i < len(stmt); {
		for i < len(stmt) && isWordSeparator(stmt[i]) {
			i++
		}
		wordStart := i
		for i < len(stmt) && !isWordSeparator(stmt[i]) {
			i++
		}
		if i == wordStart {
			continue
		}
		word := stmt[wordStart:i]
		if slash := strings.LastIndexByte(word, '/'); slash >= 0 {
			word = word[slash+1:]
		}
		if attachedPasswordCommands[word] {
			return true
		}
	}
	return false
}

func isWordSeparator(c byte) bool {
	switch c {
	case ' ', '\t', '\n', '\r', '"', '\'', '`', '(', ')', ';', '|', '&', '<', '>', '?':
		return true
	}
	return false
}

// findProseAssignments finds a sentence that states a credential, such as
// "la contraseña es Verano2026!" or "token: usar Xk9". X is hidden when it is
// quoted or when it holds a digit or a symbol inside; ordinary words directly
// after the verb are left alone, so "la contraseña es obligatoria", "la clave
// es usar UUIDv7" and "la contraseña es validada con argon2id" stay untouched.
func findProseAssignments(st *scanState) []rawMatch {
	text := st.text
	st.span.reset()
	var matches []rawMatch
	for i := 0; i < len(text); i++ {
		if !isWordStart(text, i) {
			continue
		}
		token, end := wordAt(text, i)
		info, ok := classifyLabel(token)
		if !ok {
			continue
		}
		afterVerb := -1
		j := end
		for gap := 0; gap < maxProseGap; gap++ {
			word, after := nextWord(text, j)
			if word == "" {
				break
			}
			if proseVerbs[strings.ToLower(word)] {
				afterVerb = after
				break
			}
			if !isPlainWord(word) {
				break
			}
			j = after
		}
		if afterVerb < 0 {
			continue
		}
		st.span.advanceTo(i)
		sc := scanContext{delim: st.span.delim, parens: st.span.parens > 0, angles: st.span.angles > 0}
		value, found := st.scanValue(afterVerb, sc)
		if !found {
			continue
		}
		if acceptsProseValue(info, value) {
			matches = append(matches, rawMatch{start: value.start, end: value.end, class: info.class})
			i = value.end - 1
		}
	}
	return matches
}

// acceptsProseValue applies rule 3: a quoted value is hidden whenever it is
// not empty, a placeholder or documentation; an unquoted value only when its
// first word holds a digit or a symbol inside.
func acceptsProseValue(info labelInfo, v valueSpan) bool {
	inner := v.raw
	if v.quoted && !v.bare && len(inner) >= 2 && (inner[0] == '"' || inner[0] == '\'') {
		inner = inner[1 : len(inner)-1]
	}
	if strings.TrimSpace(inner) == "" || isAssignmentPlaceholder(inner) {
		return false
	}
	head := headRunes(inner, valuePropertyRunes)
	lowered := strings.ToLower(strings.TrimRight(head, ".,;!?"))
	if docWords[lowered] || functionWords[lowered] || proseVerbs[lowered] {
		return false
	}
	if info.ambiguous && !v.quoted && !hasDigitOrSymbol(inner) {
		return false
	}
	if v.quoted {
		return true
	}
	if isCodeValue(inner, "", 0) {
		return false
	}
	return hasDigitOrSymbol(head)
}

func isPlainWord(word string) bool {
	for _, r := range word {
		if !unicode.IsLetter(r) {
			return false
		}
	}
	return word != ""
}

func isWordStart(text string, i int) bool {
	if i == 0 {
		return true
	}
	r, _ := utf8.DecodeLastRuneInString(text[:i])
	return !isLabelRune(r)
}

// wordAt returns the label word starting at i and the position after it.
func wordAt(text string, i int) (string, int) {
	start := i
	for i < len(text) {
		r, size := utf8.DecodeRuneInString(text[i:])
		if !isLabelRune(r) {
			break
		}
		i += size
	}
	return text[start:i], i
}

// nextWord returns the word after position end, skipping spaces and tabs and
// an opening quote (a quoted value may follow the verb), and the position just
// after it.
func nextWord(text string, end int) (string, int) {
	i := end
	for i < len(text) && (text[i] == ' ' || text[i] == '\t' || text[i] == '"' || text[i] == '\'' || text[i] == ':' || text[i] == '=') {
		i++
	}
	start := i
	for i < len(text) {
		r, size := utf8.DecodeRuneInString(text[i:])
		if unicode.IsSpace(r) || unicode.IsPunct(r) || unicode.IsSymbol(r) {
			break
		}
		i += size
	}
	return text[start:i], i
}

// labelBefore extracts the label token that ends just before the operator,
// skipping spaces and an optional closing quote. The walk is bounded by the
// label run itself, which no other operator can overlap, so the total work
// stays linear however long a compound label is.
func labelBefore(text string, op int) (string, int) {
	i := op
	for i > 0 && (text[i-1] == ' ' || text[i-1] == '\t') {
		i--
	}
	for i > 0 && isMarkdownMark(text[i-1]) {
		i--
	}
	if i > 0 && (text[i-1] == '"' || text[i-1] == '\'') {
		if i >= 2 && text[i-2] == '\\' {
			i -= 2
		} else {
			i--
		}
	}
	if i > 0 && text[i-1] == ']' {
		if key, at := subscriptKey(text, i-1); key != "" {
			return key, at
		}
	}
	end := i
	for i > 0 {
		r, size := utf8.DecodeLastRuneInString(text[:i])
		if !isLabelRune(r) {
			break
		}
		i -= size
	}
	return text[i:end], i
}

const maxTypeLookback = 80

// isTypeAnnotation reports whether the `:` at i belongs to a typed
// declaration whose `=` follows on the same line (`const API_KEY: &str = x`),
// so the colon is not read as an assignment whose value is the type.
func isTypeAnnotation(text string, i int) bool {
	limit := i + maxTypeLookback
	if limit > len(text) {
		limit = len(text)
	}
	eq := strings.IndexByte(text[i:limit], '=')
	if eq <= 0 {
		return false
	}
	eq += i
	if strings.ContainsAny(text[i:eq], "\n\r") {
		return false
	}
	from := eq - maxTypeLookback
	if from < 0 {
		from = 0
	}
	return declLabelRe.MatchString(text[from:eq])
}

// declLabelRe reads the label of a typed declaration ending at `=`.
var declLabelRe = regexp.MustCompile(`(?:[ \t]*(?:var|let|const)[ \t]+([\p{L}_][\p{L}\p{N}_]*)[ \t]+|([\p{L}_][\p{L}\p{N}_]*)[ \t]*:[ \t]*)(?:\[\])?[*&]?[\p{L}_][\p{L}\p{N}_]*(?:\.[\p{L}_][\p{L}\p{N}_]*)?(?:[\[<][^\]>\n]*[\]>])?[ \t]*$`)

// oddBackslashes reports whether the run of backslashes before i is odd.
func oddBackslashes(text string, i int) bool {
	run := 0
	for k := i - 1; k >= 0 && text[k] == '\\'; k-- {
		run++
	}
	return run%2 == 1
}

// skipEscape reports whether the backslash at j escapes the next byte.
func skipEscape(text string, j int) bool {
	run := 1
	for j+run < len(text) && text[j+run] == '\\' {
		run++
	}
	return run%2 == 1
}

// subscriptKey reads the label of a subscript (`["API_KEY"]`, `[password]`).
func subscriptKey(text string, closeAt int) (string, int) {
	openAt := closeAt - 1
	for openAt >= 0 && openAt > closeAt-maxTypeLookback && text[openAt] != '[' && text[openAt] != '\n' && text[openAt] != '\r' {
		openAt--
	}
	if openAt < 0 || text[openAt] != '[' {
		return "", 0
	}
	key := strings.TrimSpace(text[openAt+1 : closeAt])
	if len(key) >= 2 && (key[0] == '"' || key[0] == '\'') && key[len(key)-1] == key[0] {
		key = key[1 : len(key)-1]
	}
	if _, ok := classifyLabel(key); ok && isLabelRuneChain(key) {
		return key, openAt + 1
	}
	return "", 0
}

// labelBeforeEquals reads the label before `=`, also through a typed
// declaration such as `const password: string =` or `var password string =`.
func labelBeforeEquals(text string, op int) (string, int) {
	label, start := labelBefore(text, op)
	if _, ok := classifyLabel(label); ok {
		return label, start
	}
	from := op - maxTypeLookback
	if from < 0 {
		from = 0
	}
	loc := declLabelRe.FindStringSubmatchIndex(text[from:op])
	if loc == nil {
		return "", 0
	}
	group := 2
	if loc[2] < 0 {
		group = 4
	}
	label = text[from+loc[group] : from+loc[group+1]]
	if _, ok := classifyLabel(label); !ok {
		return "", 0
	}
	return label, from + loc[group]
}

// closingMarkFollows reports whether mark closes on the same line after
// position from, without scanning the whole remaining line: the search is
// bounded to the span of one token, so a repeated mark pattern stays linear.
func closingMarkFollows(text string, from int, mark byte) bool {
	limit := from + valuePropertyRunes
	for i := from; i < len(text) && i < limit; i++ {
		if text[i] == '\n' || text[i] == '\r' || text[i] == ' ' || text[i] == '\t' {
			return false
		}
		if text[i] == mark {
			return true
		}
	}
	return false
}

// isEmphasisMark reports whether c is a Markdown emphasis mark (`*`, `_`, `~`)
// and not a code span backtick.
func isEmphasisMark(c byte) bool {
	return c == '*' || c == '_' || c == '~'
}

// isMarkdownMark reports whether c is a Markdown emphasis or code mark.
func isMarkdownMark(c byte) bool {
	return c == '*' || c == '_' || c == '~' || c == '`'
}

// isMarkdownOnlyValue reports whether value is only `*`, `_`, `~` or
// backticks and short enough to be a leftover mark rather than a secret: at
// most two marks (`secretos:** hola` stays, `password=***` hides).
func isMarkdownOnlyValue(value string) bool {
	if len(value) < 1 || len(value) > 2 {
		return false
	}
	for i := 0; i < len(value); i++ {
		if !isMarkdownMark(value[i]) {
			return false
		}
	}
	return true
}

// stripMarkdownLabel removes emphasis or code marks around a Markdown label
// such as `**password**` or a code span, so the label is still recognised.
func stripMarkdownLabel(label string) string {
	label = strings.TrimSpace(label)
	for len(label) > 0 && isMarkdownMark(label[0]) {
		label = label[1:]
	}
	for len(label) > 0 && isMarkdownMark(label[len(label)-1]) {
		label = label[:len(label)-1]
	}
	return strings.TrimSpace(label)
}

// unwrapCodeSpan turns a value in backticks into a quoted value with both
// backticks outside the span, so the code span is a quote and the marks stay.
func unwrapCodeSpan(v valueSpan) valueSpan {
	if len(v.raw) >= 2 && v.raw[0] == '`' && v.raw[len(v.raw)-1] == '`' {
		inner := v.raw[1 : len(v.raw)-1]
		return valueSpan{start: v.start + 1, end: v.end - 1, raw: inner, quoted: true, bare: true}
	}
	return v
}

func isLabelRune(r rune) bool {
	return unicode.IsLetter(r) || unicode.IsDigit(r) || r == '_' || r == '-' || r == '.'
}

// classifyLabel looks up the last part of the compound name, then the last two
// parts, so `DB_PASSWORD` and `dbPassword` count as password labels while
// `password_min_length` does not. A bare `key` is not a label: only a
// qualified `api_key`, `access_key`, `private_key`, `secret_key`,
// `encryption_key`, `signing_key`, `auth_key`, `license_key`, `account_key`
// or `client_key` is. A name without a separator that ends in a credential
// label, such as apikey, clientsecret or PGPASSWORD, counts as that label.
func classifyLabel(token string) (labelInfo, bool) {
	trimmed := strings.Trim(token, "_-.*~`")
	if trimmed == "" {
		return labelInfo{}, false
	}
	token = trimmed
	parts := splitLabel(token)
	if len(parts) == 0 {
		return labelInfo{}, false
	}
	last := strings.ToLower(parts[len(parts)-1])
	if last == "key" {
		if len(parts) < 2 {
			return labelInfo{}, false
		}
		info, ok := keyQualifiers[strings.ToLower(parts[len(parts)-2])]
		if !ok {
			return labelInfo{}, false
		}
		info.name = last
		info.label = strings.ToLower(token)
		info.lenientProse = lenientProseNames[last]
		return info, true
	}
	if info, ok := labels[last]; ok {
		info.name = last
		info.label = strings.ToLower(token)
		info.lenientProse = lenientProseNames[last]
		return info, true
	}
	// A single token that ends in a credential label without a separator,
	// such as PGPASSWORD, apikey or clientsecret, is that label: the compound
	// prefix is ignored and the last part decides.
	if !strings.ContainsAny(token, "_-.") && isLabelRuneChain(token) {
		lowered := strings.ToLower(token)
		for _, suffix := range compoundSuffixesSorted {
			if len(lowered) >= len(suffix) && strings.HasSuffix(lowered, suffix) {
				info := compoundSuffixes[suffix]
				info.name = suffix
				info.label = strings.ToLower(token)
				info.lenientProse = lenientProseNames[suffix]
				return info, true
			}
		}
	}
	return labelInfo{}, false
}

// splitLabel splits a compound name on `_`, `-`, `.` and camelCase boundaries,
// so `dbPassword` becomes [db, Password] and `spring.datasource.password`
// becomes [spring, datasource, password].
func splitLabel(token string) []string {
	var parts []string
	var current []rune
	runes := []rune(token)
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

type valueSpan struct {
	start, end int
	raw        string
	quoted     bool
	bare       bool // quoted delimiters are outside raw (escaped JSON)
}

// scanValue reads the value after an operator. A quoted value keeps its
// quotes in the span so the replacement hides them too; an unquoted value is
// the whole run of non-space characters up to its real end, however long it
// is: a bound never skips a value. A delimiter that opened the enclosing span
// ends the run, and in a query context `&` and `;` do too.
func (st *scanState) scanValue(from int, sc scanContext) (valueSpan, bool) {
	text := st.text
	i := from
	for i < len(text) && (text[i] == ' ' || text[i] == '\t') {
		i++
	}
	// Literal escape sequences of serialised logs stand for whitespace before
	// the value; the match starts after them.
	for i+1 < len(text) && text[i] == '\\' {
		switch {
		case text[i+1] == 'n' || text[i+1] == 'r' || text[i+1] == 't':
			i += 2
		case i+5 < len(text) && text[i+1] == 'u' &&
			(text[i+2:i+6] == "0020" || text[i+2:i+6] == "0009" || text[i+2:i+6] == "000a"):
			i += 6
		default:
			goto done
		}
	}
done:
	for i < len(text) && (text[i] == ' ' || text[i] == '\t') {
		i++
	}
	if i >= len(text) || text[i] == '\n' || text[i] == '\r' ||
		(sc.delim != 0 && text[i] == sc.delim && text[i] != '"' && text[i] != '\'') {
		return valueSpan{}, false
	}
	// Emphasis around the value is not part of it: `password: **Abc**` hides
	// the value, keeping or hiding the marks. A value that is only marks is
	// left to the leftover-mark rule.
	var openMark byte
	var openMarkLen int
	if text[i] != '`' && isMarkdownMark(text[i]) {
		j := i
		for j < len(text) && text[j] == text[i] {
			j++
		}
		// Skip emphasis only when it wraps a value and closes on this line, so
		// a secret that starts with `*` or `_` (`*string9`, `**`) keeps them.
		if j < len(text) && text[j] != '\n' && text[j] != '\r' && !isMarkdownMark(text[j]) {
			if closingMarkFollows(text, j, text[i]) {
				openMark = text[i]
				openMarkLen = j - i
				i = j
			}
		}
	}
	start := i
	if text[i] == '`' {
		// A code span is a quote whose backticks stay outside the match.
		j := i + 1
		for j < len(text) && text[j] != '`' && text[j] != '\n' && text[j] != '\r' {
			j++
		}
		if j < len(text) && text[j] == '`' {
			value := valueSpan{start: i + 1, end: j, raw: text[i+1 : j], quoted: true, bare: true}
			if value.start < value.end {
				st.hasRun = false
				return value, true
			}
		}
		return valueSpan{}, false
	}
	// Escaped JSON: the escaped quote is a delimiter outside the match.
	if text[i] == '\\' && i+1 < len(text) && text[i+1] == '"' {
		j := i + 2
		for j+1 < len(text) && text[j] != '\n' && text[j] != '\r' {
			if text[j] == '\\' && text[j+1] == '"' {
				return valueSpan{start: i + 2, end: j, raw: text[i+2 : j], quoted: true, bare: true}, true
			}
			j++
		}
		return valueSpan{}, false
	}
	if quote := text[i]; quote == '"' || quote == '\'' {
		dead := &st.deadQuoteAt[0]
		if quote == '\'' {
			dead = &st.deadQuoteAt[1]
		}
		if i < *dead {
			return valueSpan{}, false
		}
		j := i + 1
		for j < len(text) && text[j] != '\n' && text[j] != '\r' {
			if text[j] == '\\' && skipEscape(text, j) {
				j += 2
				continue
			}
			if text[j] == quote {
				return valueSpan{start: start, end: j + 1, raw: text[start : j+1], quoted: true}, true
			}
			j++
		}
		// No closing quote before the end of the line: no later quote on this
		// line can close either, so remember it and refuse in constant time.
		*dead = j + 1
		return valueSpan{}, false
	}
	if st.hasRun && st.runDelim == sc.delim && st.runQuery == sc.query &&
		start >= st.runStart && start < st.runEnd {
		end := st.runEnd
		return valueSpan{start: start, end: end, raw: text[start:end]}, true
	}
	end := start
	braceDepth := 0
	if text[start] == '{' && !(start+1 < len(text) && text[start+1] == '{') &&
		!(start > 0 && text[start-1] == '$') && structLiteralAhead(text[start:]) {
		braceDepth = 1
	}
	parenDepth := 0
	for end < len(text) {
		r, size := utf8.DecodeRuneInString(text[end:])
		if unicode.IsSpace(r) && braceDepth == 0 {
			break
		}
		if braceDepth > 0 {
			if text[end] == '{' {
				braceDepth++
			} else if text[end] == '}' {
				braceDepth--
			}
		}
		c := text[end]
		if sc.delim != 0 && c == sc.delim {
			break
		}
		// In escaped JSON the closing quote is written \" and is not part of
		// the value either.
		if sc.delim == '"' && c == '\\' && end+1 < len(text) && text[end+1] == '"' {
			break
		}
		if sc.parens {
			if c == '(' {
				parenDepth++
			} else if c == ')' {
				if parenDepth == 0 {
					break
				}
				parenDepth--
			}
		}
		if sc.angles && c == '<' {
			break
		}
		if sc.query && (c == '&' || c == ';') {
			break
		}
		end += size
	}
	// The closing emphasis mark wraps the value and is not part of it.
	if openMark != 0 && end-start > openMarkLen {
		trimmed := end
		for trimmed > start && openMarkLen > 0 && text[trimmed-1] == openMark && end-trimmed < openMarkLen {
			trimmed--
		}
		if end-trimmed == openMarkLen {
			end = trimmed
		}
	}
	// A sentence period belongs to the sentence, not to the value.
	if end > start && text[end-1] == '.' && (end == len(text) || unicode.IsSpace(rune(text[end]))) {
		end--
	}
	if end == start {
		return valueSpan{}, false
	}
	st.hasRun, st.runStart, st.runEnd = true, start, end
	st.runDelim, st.runQuery = sc.delim, sc.query
	return valueSpan{start: start, end: end, raw: text[start:end]}, true
}

// scanNextLineValue reads a value that sits alone on the next line after a
// `label:` when that line is indented more than the label's line.
func (st *scanState) scanNextLineValue(from, labelIndent int) (valueSpan, bool) {
	text := st.text
	i := from
	for i < len(text) && (text[i] == ' ' || text[i] == '\t') {
		i++
	}
	if i >= len(text) || (text[i] != '\n' && text[i] != '\r') {
		return valueSpan{}, false
	}
	for i < len(text) && (text[i] == '\n' || text[i] == '\r' || text[i] == ' ' || text[i] == '\t') {
		i++
	}
	lineStart := i
	for lineStart > 0 && text[lineStart-1] != '\n' {
		lineStart--
	}
	indent := 0
	for lineStart+indent < len(text) && (text[lineStart+indent] == ' ' || text[lineStart+indent] == '\t') {
		indent++
	}
	if indent-labelIndent < 2 {
		return valueSpan{}, false
	}
	start := lineStart + indent
	end := start
	for end < len(text) && text[end] != '\n' && text[end] != '\r' {
		end++
	}
	value := trimSpan(text, start, end)
	if value.start >= value.end {
		return valueSpan{}, false
	}
	if strings.ContainsAny(value.raw, " \t") {
		// A quoted value may hold spaces; anything else is not a single value.
		sub := newScanState(value.raw)
		quoted, ok := sub.scanValue(0, scanContext{})
		if !ok || !quoted.quoted || quoted.end != len(value.raw) {
			return valueSpan{}, false
		}
		return valueSpan{start: value.start + quoted.start, end: value.start + quoted.end, raw: quoted.raw, quoted: true}, true
	}
	return value, true
}

func trimSpan(text string, start, end int) valueSpan {
	for start < end && (text[start] == ' ' || text[start] == '\t') {
		start++
	}
	for end > start && (text[end-1] == ' ' || text[end-1] == '\t') {
		end--
	}
	return valueSpan{start: start, end: end, raw: text[start:end]}
}

// acceptValue applies the hide-on-doubt policy: after a credential label
// with an assignment the value is hidden whole unless it is in the closed list
// of innocent shapes (empty, a whole placeholder or marker, a boolean or
// null, a type name, an unquoted function call or member access, or prose
// after `:` made of ordinary words).
func acceptValue(info labelInfo, v valueSpan, ctx valueContext, text string, sc scanContext) bool {
	inner := v.raw
	quoted := v.quoted
	if quoted && !v.bare && len(inner) >= 2 && (inner[0] == '"' || inner[0] == '\'') {
		inner = inner[1 : len(inner)-1]
	}
	if strings.TrimSpace(inner) == "" {
		return false
	}
	// A marker of an earlier pass or a whole placeholder is left alone. An
	// unquoted value that already holds a typed marker was filtered before, so
	// masking stays idempotent.
	if isAssignmentPlaceholder(inner) || (!quoted && strings.Contains(headRunes(inner, valuePropertyRunes), "[secret:")) {
		return false
	}
	// `clave` often means "the point is": hide it only with `=`, a quoted
	// value, or a value with a digit or a symbol.
	if info.ambiguous && !quoted && ctx != ctxEquals && !hasDigitOrSymbol(inner) {
		return false
	}
	head := headRunes(inner, valuePropertyRunes)
	lowered := strings.ToLower(strings.TrimRight(head, ".,;!?"))
	if docWords[lowered] || functionWords[lowered] || proseVerbs[lowered] {
		return false
	}
	// 1. A count after a token or pass label: digits only, with optional `.`,
	// `,`, `_`, `k`, `M` or `%`, up to nine digits. The count exemption
	// applies to unquoted values only: a quoted `"512"` is a literal secret.
	// A purely numeric token such as a one-time code is therefore a gap.
	if !quoted && info.countLabel() && isCountValue(inner) {
		return false
	}
	if quoted {
		// A quoted string literal is never code.
		return true
	}
	// Only a value made solely of `*`, `_`, `~` or backticks and short enough
	// is a leftover Markdown mark; any other symbols are a secret.
	if isMarkdownOnlyValue(inner) {
		return false
	}
	if isCodeValue(inner, text, v.end) {
		return false
	}
	// 2. An unquoted value that is exactly its own label word is a variable.
	if isLabelWordValue(inner, info) {
		return false
	}
	// 3. Code keywords and types as the first word.
	if isCodeKeywordOrType(inner, text, v.end) {
		return false
	}
	// 4. A value that is only a format verb.
	if isFormatVerb(inner) {
		return false
	}
	if ctx == ctxColon {
		// 5. Prose after `:` without quotes: two or more ordinary words. For
		// ambiguous labels (token, secret, credential, clave, key) any
		// letters-only first word is prose; for password labels an ordinary
		// first word that is not a function or documentation word is hidden,
		// so "password: hunterdos la de pruebas" hides "hunterdos" and
		// "la contraseña: se valida en el servidor" stays.
		if ordinaryWordsAfter(text, v.end, sc) >= 2 {
			if isOrdinaryWord(inner) {
				if info.lenientProse || functionWords[lowered] || docWords[lowered] {
					return false
				}
				return true
			}
			return false
		}
	}
	return true
}

// countLabel reports whether the label is a token or pass label, the only ones
// whose numeric value is a count rather than a credential.
func (info labelInfo) countLabel() bool {
	switch info.name {
	case "token", "tokens", "pass":
		return true
	}
	return false
}

// isCountValue reports whether value is a count: digits only, with optional
// `.`, `,`, `_`, `k`, `M` or `%`, up to nine digits.
func isCountValue(value string) bool {
	value = headRunes(value, valuePropertyRunes)
	if value == "" || value[0] < '0' || value[0] > '9' {
		return false
	}
	digits := 0
	for i := 0; i < len(value); i++ {
		c := value[i]
		switch {
		case c >= '0' && c <= '9':
			digits++
			if digits > 9 {
				return false
			}
		case c == '.' || c == ',' || c == '_' || c == 'k' || c == 'M' || c == '%':
		default:
			return false
		}
	}
	return digits > 0
}

// isLabelWordValue reports whether an unquoted value is exactly a credential
// label word or the label itself, such as `token` in `MatchToken: token}` or
// `tokens` in `token=tokens[i]`. A trailing `}`, `)`, `,` or `;` and an index
// are not part of the word.
func isLabelWordValue(value string, info labelInfo) bool {
	// Only the first token matters, so the check touches a bounded prefix of
	// a very long value.
	word := headRunes(value, valuePropertyRunes)
	// An index is not part of the word: tokens[i] reads the label word.
	if open := strings.IndexByte(word, '['); open > 0 {
		word = word[:open]
	}
	word = strings.TrimRight(word, "}),;")
	if word == "" {
		return false
	}
	lowered := strings.ToLower(word)
	if lowered == info.label || lowered == info.name {
		return true
	}
	if !isOrdinaryWord(word) {
		return false
	}
	if len(splitLabel(word)) != 1 {
		return false
	}
	if exact, ok := labels[lowered]; ok {
		return exact.class == info.class
	}
	if qual, ok := keyQualifiers[lowered]; ok {
		return qual.class == info.class
	}
	return false
}

// codeKeywords are the code keywords that must be followed by a space and
// something more on the line to count as code: a bare `password=range` is a
// secret. `self` and `this` count only followed by `.` and an identifier, and
// are handled separately.
var codeKeywords = map[string]bool{
	"await": true, "range": true, "new": true, "func": true,
}

// knownTypes are the built-in type names a pointer or slice may hold when
// unqualified. Anything else after `*` or `[]` is a value, not a type.
var knownTypes = map[string]bool{
	"string": true, "int": true, "int8": true, "int16": true, "int32": true,
	"int64": true, "uint": true, "uint8": true, "uint16": true, "uint32": true,
	"uint64": true, "uintptr": true, "byte": true, "rune": true, "bool": true,
	"float32": true, "float64": true, "complex64": true, "complex128": true,
	"error": true, "any": true,
}

// isCodeKeywordOrType reports whether an unquoted value is code by a complete
// word: a keyword (`await`, `new`, `range`, `func`) followed by a space and
// something more on the line; `self` or `this` followed by `.` and an
// identifier; a pointer or slice of a known type or a qualified type
// (`*string`, `*pkg.Secret`, `[]byte`); a generic type (`Optional[str]`,
// `map[string]int`); or a struct literal whose value is a qualified
// identifier (`{class: port.SecretPassword}`). The rest of the line is looked
// at through a bounded prefix, so the check stays linear.
func isCodeKeywordOrType(value, text string, end int) bool {
	line := boundedLine(value, text, end)
	if line == "" {
		return false
	}
	firstEnd := 0
	for firstEnd < len(line) {
		r, size := utf8.DecodeRuneInString(line[firstEnd:])
		if !isIdentRune(r) {
			break
		}
		firstEnd += size
	}
	first := strings.ToLower(line[:firstEnd])
	rest := line[firstEnd:]
	switch {
	case first == "self" || first == "this":
		if !strings.HasPrefix(rest, ".") {
			return false
		}
		name := 0
		for name < len(rest)-1 {
			r, size := utf8.DecodeRuneInString(rest[1+name:])
			if !isIdentRune(r) {
				break
			}
			name += size
		}
		return name > 0
	case codeKeywords[first]:
		return rest != "" && (rest[0] == ' ' || rest[0] == '\t') && strings.TrimSpace(rest) != ""
	}
	switch {
	case strings.HasPrefix(line, "*"):
		return isTypeNamePrefix(line[1:])
	case strings.HasPrefix(line, "[]"):
		return isTypeNamePrefix(line[2:])
	case strings.HasPrefix(value, "{"):
		body := value[1:]
		if strings.HasSuffix(body, "}") {
			body = body[:len(body)-1]
		} else if closeAt := strings.IndexByte(textTail(text, end), '}'); closeAt >= 0 {
			body += textTail(text, end)[:closeAt]
		}
		return isStructLiteralBody(headRunes(body, valuePropertyRunes))
	}
	return isGenericType(line)
}

// boundedLine returns a bounded prefix of value followed, when value is
// shorter, by the rest of its current line, without copying a very long value.
func boundedLine(value, text string, end int) string {
	head := headRunes(value, valuePropertyRunes)
	if len(head) < len(value) {
		// The head cut the value: append nothing more.
		return head
	}
	remaining := valuePropertyRunes - utf8.RuneCountInString(head)
	if remaining <= 0 {
		return head
	}
	tail := textTail(text, end)
	return head + headRunes(tail, remaining)
}

// textTail returns the rest of the current line after end, bounded to a
// constant prefix so a lookahead can never scan far.
func textTail(text string, end int) string {
	if end <= 0 || end >= len(text) {
		return ""
	}
	limit := end + valuePropertyRunes
	if limit > len(text) {
		limit = len(text)
	}
	rest := text[end:limit]
	if i := strings.IndexAny(rest, "\n\r"); i >= 0 {
		rest = rest[:i]
	}
	return rest
}

// isTypeNamePrefix reports whether s starts with exactly a known type name or
// a qualified type `pkg.Type` of identifiers, ending at a non-identifier
// character. `*string` and `*pkg.Secret` are types; `*string9` and `*Foo` are
// values.
func isTypeNamePrefix(s string) bool {
	i := 0
	for i < len(s) {
		r, size := utf8.DecodeRuneInString(s[i:])
		if !isIdentRune(r) && r != '.' {
			break
		}
		i += size
	}
	token := s[:i]
	if token == "" {
		return false
	}
	if knownTypes[strings.ToLower(token)] {
		return true
	}
	dot := strings.IndexByte(token, '.')
	if dot <= 0 || dot == len(token)-1 {
		return false
	}
	return isPlainIdentifier(token[:dot]) && isPlainIdentifier(token[dot+1:])
}

// isIdentRune reports whether r may continue an identifier.
func isIdentRune(r rune) bool {
	return unicode.IsLetter(r) || unicode.IsDigit(r) || r == '_'
}

// isPlainIdentifier reports whether s is one identifier without dots.
func isPlainIdentifier(s string) bool {
	if s == "" {
		return false
	}
	for i, r := range s {
		if i == 0 && !unicode.IsLetter(r) && r != '_' {
			return false
		}
		if !unicode.IsLetter(r) && !unicode.IsDigit(r) && r != '_' {
			return false
		}
	}
	return true
}

// isStructLiteralBody reports whether the body of a brace pair is a struct
// literal: it starts with a field name and a colon, and at least one value in
// it is a qualified identifier such as `port.SecretPassword`.
func isStructLiteralBody(body string) bool {
	i := 0
	for i < len(body) {
		r, size := utf8.DecodeRuneInString(body[i:])
		if !unicode.IsLetter(r) && !unicode.IsDigit(r) && r != '_' {
			break
		}
		i += size
	}
	if i == 0 {
		return false
	}
	rest := strings.TrimLeft(body[i:], " \t")
	if !strings.HasPrefix(rest, ":") {
		return false
	}
	// A struct literal is exempt when a value inside it is a qualified
	// identifier such as port.SecretPassword.
	values := strings.Fields(rest[1:])
	if len(values) == 0 {
		return false
	}
	for _, part := range values {
		part = strings.TrimRight(part, ",;")
		if isQualifiedIdentifier(part) {
			return true
		}
	}
	return false
}

// isQualifiedIdentifier reports whether s is `name.field` of identifiers.
func isQualifiedIdentifier(s string) bool {
	parts := strings.Split(s, ".")
	if len(parts) != 2 {
		return false
	}
	return isPlainIdentifier(parts[0]) && isPlainIdentifier(parts[1])
}

// isGenericType reports whether value is a type identifier followed by a
// bracketed parameter list, such as `Optional[str]` or `map[string]int`.
func isGenericType(value string) bool {
	value = headRunes(value, valuePropertyRunes)
	i := 0
	for i < len(value) {
		r, size := utf8.DecodeRuneInString(value[i:])
		if !unicode.IsLetter(r) && !unicode.IsDigit(r) && r != '_' && r != '.' {
			break
		}
		i += size
	}
	if i == 0 || i >= len(value) {
		return false
	}
	close := byte(']')
	if value[i] == '<' {
		close = '>'
	} else if value[i] != '[' {
		return false
	}
	closeAt := strings.IndexByte(value[i+1:], close)
	if closeAt < 0 {
		return false
	}
	inner := value[i+1 : i+1+closeAt]
	if close == '>' && (inner == "" || strings.ContainsAny(inner, "/<>[]{} ")) {
		return false
	}
	rest := strings.TrimLeft(value[i+1+closeAt+1:], " \t")
	return rest == "" || isIdentifierChain(rest) || rest[0] == '='
}

// isFormatVerb reports whether value is only one format verb such as `%v`,
// `%s`, `%q`, `%d` or `{}`.
func isFormatVerb(value string) bool {
	if value == "{}" {
		return true
	}
	if len(value) != 2 || value[0] != '%' {
		return false
	}
	r := rune(value[1])
	return r >= 'a' && r <= 'z' || r >= 'A' && r <= 'Z'
}

// hasLetterOrDigit reports whether value holds a letter or a digit.
func hasLetterOrDigit(value string) bool {
	for _, r := range headRunes(value, valuePropertyRunes) {
		if unicode.IsLetter(r) || unicode.IsDigit(r) {
			return true
		}
	}
	return false
}

// isCodeValue reports whether an unquoted value is a function call or member
// access, such as getToken(), os.Getenv("X"), models.CharField(max_length=128)
// or form.password1. When the enclosing span cut the value at the closing
// parenthesis of the call, the next byte of the text closes it.
func isCodeValue(value, text string, end int) bool {
	head := headRunes(value, valuePropertyRunes)
	if isCodeShape(head, text, end) {
		return true
	}
	// Trailing `,`, `;`, `)`, `}` and `]` that close surrounding code are not
	// part of an unquoted value when deciding whether it is code. Only the
	// bounded head is trimmed so a very long run costs no more than the head.
	code := strings.TrimRight(head, ",;)}]")
	if code == "" || code == head {
		return false
	}
	return isCodeShape(code, text, end)
}

// isCodeShape reports whether an unquoted value is a call, a prefix of a call
// whose argument list holds the enclosing parenthesis, or a dotted chain of
// identifiers.
func isCodeShape(value, text string, end int) bool {
	if isCallExpression(value) {
		return true
	}
	if end < len(text) && text[end] == ')' && isCallPrefix(value) {
		return true
	}
	return isDottedIdentifierPath(value)
}

// isCallPrefix reports whether value is an identifier chain followed by an
// opening parenthesis whose argument list continues past the value. A value
// that closes its own parentheses (`Xk9(mQ2)zLp`) is not a call prefix.
func isCallPrefix(value string) bool {
	head := headRunes(value, valuePropertyRunes)
	open := strings.IndexByte(head, '(')
	if open <= 0 || strings.ContainsRune(head[open:], ')') {
		return false
	}
	return isIdentifierChain(head[:open])
}

// isIdentifierChain reports whether s is a dotted chain of identifiers.
func isIdentifierChain(s string) bool {
	if s == "" {
		return false
	}
	first := rune(s[0])
	if first != '_' && !unicode.IsLetter(first) {
		return false
	}
	for _, r := range s {
		if !unicode.IsLetter(r) && !unicode.IsDigit(r) && r != '_' && r != '.' {
			return false
		}
	}
	return true
}

// isCallExpression reports whether value is an identifier chain followed by a
// parenthesised argument list that ends the value, such as getToken() or
// models.CharField(max_length=128). A value that continues after the closing
// parenthesis, such as Abc(123)45, is a secret.
func isCallExpression(value string) bool {
	if !strings.HasSuffix(value, ")") {
		return false
	}
	head := headRunes(value, valuePropertyRunes)
	open := strings.IndexByte(head, '(')
	if open <= 0 {
		return false
	}
	return isIdentifierChain(head[:open])
}

// hasDigitOrSymbol reports whether value holds a digit or a symbol, which is
// the sign of a credential rather than an ordinary word.
func hasDigitOrSymbol(value string) bool {
	for _, r := range headRunes(value, valuePropertyRunes) {
		if !unicode.IsLetter(r) {
			return true
		}
	}
	return false
}

// isOrdinaryWord reports whether value is one or more letters only.
func isOrdinaryWord(value string) bool {
	if value == "" {
		return false
	}
	for _, r := range value {
		if !unicode.IsLetter(r) {
			return false
		}
	}
	return true
}

// ordinaryWordsAfter counts, up to two, the ordinary words that follow
// position from on the same line. It stops at the first token that is not an
// ordinary word, at the enclosing delimiter or at a trailing comment. It is
// bounded to two tokens, so the lookahead stays linear.
func ordinaryWordsAfter(text string, from int, sc scanContext) int {
	count := 0
	pos := from
	for count < 2 {
		word, next, ok := nextWordOnLine(text, pos, sc)
		if !ok || !isOrdinaryWord(word) {
			break
		}
		count++
		pos = next
	}
	return count
}

// nextWordOnLine reads the next token after position from on the same line,
// stopping at whitespace, the enclosing delimiter or a trailing comment, and
// returns the position after it. Trailing sentence punctuation and the
// backslash of an escaped JSON quote belong to the delimiters, not to the
// word. It is bounded by the token itself, so the lookahead stays linear.
func nextWordOnLine(text string, from int, sc scanContext) (string, int, bool) {
	i := from
	for i < len(text) && (text[i] == ' ' || text[i] == '\t' || text[i] == ',' || text[i] == ';') {
		i++
	}
	if i < len(text) && text[i] == '.' &&
		(i+1 >= len(text) || unicode.IsSpace(rune(text[i+1])) || text[i+1] == sc.delim || text[i+1] == ')') {
		i++
	}
	if i >= len(text) {
		return "", 0, false
	}
	switch text[i] {
	case '\n', '\r', '#':
		return "", 0, false
	case '/':
		if i+1 < len(text) && text[i+1] == '/' {
			return "", 0, false
		}
	case '\\':
		if i+1 < len(text) && (text[i+1] == 'n' || text[i+1] == 'r') {
			return "", 0, false
		}
	}
	if sc.delim != 0 && text[i] == sc.delim {
		return "", 0, false
	}
	if sc.parens && text[i] == ')' {
		return "", 0, false
	}
	if sc.angles && text[i] == '<' {
		return "", 0, false
	}
	start := i
	for i < len(text) && text[i] != '\n' && text[i] != '\r' && text[i] != ' ' && text[i] != '\t' {
		if sc.delim != 0 && text[i] == sc.delim {
			break
		}
		if sc.parens && text[i] == ')' {
			break
		}
		if sc.angles && text[i] == '<' {
			break
		}
		if text[i] == '\\' && i+1 < len(text) && text[i+1] == '"' {
			break
		}
		i++
	}
	end := i
	for end > start && strings.ContainsRune(".,;:!?", rune(text[end-1])) {
		end--
	}
	if end == start {
		return "", 0, false
	}
	return text[start:end], i, true
}

// valuePropertyRunes bounds how many runes of a value are inspected to judge
// its shape. The match itself always spans the whole value, so a bound never
// hides less: it only limits the work for one repeated admission check.
const valuePropertyRunes = 256

// headRunes returns at most the first limit runes of value, on a rune
// boundary, so inspecting a very long value stays constant work.
func headRunes(value string, limit int) string {
	n := 0
	for i := range value {
		if n == limit {
			return value[:i]
		}
		n++
	}
	return value
}

// isDottedIdentifierPath reports whether an unquoted value is a dotted chain
// of identifiers such as form.password1 or user.password2, which is code and
// not a secret. A value whose dot-separated parts are not all identifiers
// starting with a letter, such as Abc.12345, is a secret.
func isDottedIdentifierPath(value string) bool {
	if !strings.Contains(value, ".") {
		return false
	}
	// Only a bounded prefix is inspected so a very long run stays constant
	// work per assignment.
	for _, part := range strings.Split(headRunes(value, valuePropertyRunes), ".") {
		if part == "" || !isPlainIdentifier(part) {
			return false
		}
	}
	return true
}

// isAssignmentPlaceholder reports a whole placeholder or marker in an assigned
// value: $NAME, ${...}, {{...}}, <...>, %NAME% or [secret:...]. A bare `{...}`
// or `[...]` is not a placeholder here: those are ordinary characters a
// password may hold.
func isAssignmentPlaceholder(s string) bool {
	if strings.HasPrefix(s, "[secret:") {
		// A marker of an earlier pass, alone or followed by punctuation.
		return true
	}
	if strings.HasPrefix(s, "[") || (strings.HasPrefix(s, "{") && !strings.HasPrefix(s, "{{")) {
		return false
	}
	return isWholePlaceholder(s)
}

// isWholePlaceholder reports whether a value is wholly a placeholder or an
// already-typed marker: $NAME (upper-case identifiers only), ${...}, {name},
// {{...}}, [name], <...>, %NAME% or [secret:...].
func isWholePlaceholder(s string) bool {
	switch {
	case strings.HasPrefix(s, "${"):
		return strings.HasSuffix(s, "}") && len(s) > 3 && !strings.Contains(s[2:len(s)-1], "}")
	case strings.HasPrefix(s, "{{"):
		return strings.HasSuffix(s, "}}") && len(s) > 4
	case strings.HasPrefix(s, "<"):
		return strings.HasSuffix(s, ">") && len(s) > 2 && !strings.Contains(s[1:len(s)-1], "<")
	case strings.HasPrefix(s, "[secret:"):
		return strings.HasSuffix(s, "]")
	case strings.HasPrefix(s, "["):
		return strings.HasSuffix(s, "]") && len(s) > 2
	case strings.HasPrefix(s, "{"):
		return strings.HasSuffix(s, "}") && len(s) > 2 && !strings.ContainsAny(s[1:len(s)-1], "{}")
	case strings.HasPrefix(s, "%"):
		return strings.HasSuffix(s, "%") && len(s) > 2
	case strings.HasPrefix(s, "$"):
		rest := s[1:]
		if rest == "" {
			return false
		}
		hasLetter := false
		for _, r := range rest {
			if r >= 'A' && r <= 'Z' {
				hasLetter = true
				continue
			}
			if r == '_' || (r >= '0' && r <= '9') {
				continue
			}
			return false
		}
		return hasLetter
	}
	return false
}

func hasDigitAndLetter(value string) bool {
	var hasDigit, hasLetter bool
	for _, r := range value {
		switch {
		case unicode.IsDigit(r):
			hasDigit = true
		case unicode.IsLetter(r):
			hasLetter = true
		}
	}
	return hasDigit && hasLetter
}
