package secretfilter_test

import (
	"fmt"
	"maps"
	"slices"
	"strings"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/adapter/secretdetect"
	"github.com/J0mendo-d3v/Mnemora/internal/app/secretfilter"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// literalDetector stands in for the adapter so rules of this package can be
// tested without depending on any pattern. It matches a literal needle.
type literalDetector struct {
	needle string
	class  port.SecretClass
}

func (d literalDetector) Find(text string) []port.SecretMatch {
	var matches []port.SecretMatch
	for offset := 0; ; {
		i := strings.Index(text[offset:], d.needle)
		if i < 0 {
			return matches
		}
		start := offset + i
		matches = append(matches, port.SecretMatch{
			Start: start,
			End:   start + len(d.needle),
			Class: d.class,
		})
		offset = start + len(d.needle)
	}
}

// twoClassDetector finds two distinct needles with different classes.
type twoClassDetector struct {
	first, second         string
	firstClass, secondCls port.SecretClass
}

func (d twoClassDetector) Find(text string) []port.SecretMatch {
	var matches []port.SecretMatch
	for _, n := range []struct {
		needle string
		class  port.SecretClass
	}{{d.first, d.firstClass}, {d.second, d.secondCls}} {
		for offset := 0; ; {
			i := strings.Index(text[offset:], n.needle)
			if i < 0 {
				break
			}
			start := offset + i
			matches = append(matches, port.SecretMatch{Start: start, End: start + len(n.needle), Class: n.class})
			offset = start + len(n.needle)
		}
	}
	slices.SortStableFunc(matches, func(a, b port.SecretMatch) int { return a.Start - b.Start })
	return matches
}

// Fake secrets are assembled at run time, one per secret class, and are the
// same fixtures the detector adapter uses.
func fakeSecrets() map[port.SecretClass]string {
	return map[port.SecretClass]string{
		port.SecretAPIKey:           "sk" + "-" + "proj" + "-" + "Ab3dEf6hIj9kLm2nOp5qRs8t",
		port.SecretToken:            "ghp" + "_" + strings.Repeat("a1B2", 9),
		port.SecretPrivateKey:       "-----BEGIN " + "RSA " + "PRIVATE KEY-----\n" + strings.Repeat("MIIEowIBAAKCAQEA", 3) + "\n-----END " + "RSA " + "PRIVATE KEY-----",
		port.SecretPassword:         "hunter2pw",
		port.SecretConnectionString: "postgres" + "://" + "app_user" + ":" + "hunter2pw" + "@" + "db.example.internal" + ":" + "5432" + "/" + "app",
	}
}

// secretText builds a text in which the real detector finds a secret of the
// given class alone.
func secretText(class port.SecretClass) string {
	switch class {
	case port.SecretPassword:
		return "password = " + fakeSecrets()[class]
	default:
		return fakeSecrets()[class]
	}
}

func TestFilterWithTheRealDetectorMarksEachOfTheFiveClasses(t *testing.T) {
	detector := secretdetect.New()
	for _, class := range []port.SecretClass{
		port.SecretAPIKey, port.SecretToken, port.SecretPrivateKey,
		port.SecretPassword, port.SecretConnectionString,
	} {
		t.Run(string(class), func(t *testing.T) {
			value := secretText(class)
			got := secretfilter.Filter(detector, map[string]string{"content": value})
			// The assignment keeps its label: only the detected secret is
			// replaced (§7: the secret is replaced and the rest is kept).
			want := "[secret:" + string(class) + "]"
			if class == port.SecretPassword {
				want = "password = " + want
			}
			if got.Values["content"] != want {
				t.Errorf("content = %q, want %q", got.Values["content"], want)
			}
			wantMarkers := []secretfilter.Marker{{Field: "content", Kind: class}}
			if !slices.Equal(got.Markers, wantMarkers) {
				t.Errorf("Markers = %+v, want %+v", got.Markers, wantMarkers)
			}
			if got.Useful {
				t.Error("Useful = true, want false: the content was only a secret")
			}
		})
	}
}

func TestFilterWithTheRealDetectorSeveralFieldsAtOnce(t *testing.T) {
	detector := secretdetect.New()
	fields := map[string]string{
		"content":         "usa " + fakeSecrets()[port.SecretToken] + " para autenticar",
		"source":          "password = " + fakeSecrets()[port.SecretPassword],
		"retrieval_cue":   "la clave estaba en password = hunter2pw",
		"topic_key":       "configuracion/inicial",
		"scope_component": fakeSecrets()[port.SecretPrivateKey],
	}

	got := secretfilter.Filter(detector, fields)

	if got.Values["content"] != "usa [secret:token] para autenticar" {
		t.Errorf("content = %q", got.Values["content"])
	}
	if got.Values["source"] != "password = [secret:password]" {
		t.Errorf("source = %q", got.Values["source"])
	}
	if got.Values["retrieval_cue"] != "la clave estaba en password = [secret:password]" {
		t.Errorf("retrieval_cue = %q", got.Values["retrieval_cue"])
	}
	if got.Values["topic_key"] != "configuracion/inicial" {
		t.Errorf("topic_key changed: %q", got.Values["topic_key"])
	}
	if got.Values["scope_component"] != "[secret:private_key]" {
		t.Errorf("scope_component = %q", got.Values["scope_component"])
	}
	want := []secretfilter.Marker{
		{Field: "content", Kind: port.SecretToken},
		{Field: "retrieval_cue", Kind: port.SecretPassword},
		{Field: "scope_component", Kind: port.SecretPrivateKey},
		{Field: "source", Kind: port.SecretPassword},
	}
	if !slices.Equal(got.Markers, want) {
		t.Errorf("Markers = %+v, want %+v", got.Markers, want)
	}
	if !got.Useful {
		t.Error("Useful = false, want true: content keeps prose")
	}
	wantUseful := map[string]bool{
		"content":         true,
		"source":          false,
		"retrieval_cue":   true,
		"topic_key":       true,
		"scope_component": false,
	}
	if !maps.Equal(got.UsefulFields, wantUseful) {
		t.Errorf("UsefulFields = %+v, want %+v", got.UsefulFields, wantUseful)
	}
}

func TestFilterWithTheRealDetectorContentOnlySecretIsRejected(t *testing.T) {
	detector := secretdetect.New()
	got := secretfilter.Filter(detector, map[string]string{
		"content": secretText(port.SecretPassword),
	})
	if got.Useful {
		t.Errorf("Useful = true, want false: %+v", got)
	}
	if len(got.Markers) != 1 || got.Markers[0] != (secretfilter.Marker{Field: "content", Kind: port.SecretPassword}) {
		t.Errorf("Markers = %+v", got.Markers)
	}
}

func TestFilterWithTheRealDetectorSecretNextToUsefulText(t *testing.T) {
	detector := secretdetect.New()
	got := secretfilter.Filter(detector, map[string]string{
		"content": "para conectar usa password = " + fakeSecrets()[port.SecretPassword] + " y revisa el servidor",
	})
	want := "para conectar usa password = [secret:password] y revisa el servidor"
	if got.Values["content"] != want {
		t.Errorf("content = %q, want %q", got.Values["content"], want)
	}
	if !got.Useful {
		t.Error("Useful = false, want true: the prose remains")
	}
}

func TestFilterWithTheRealDetectorIsIdempotent(t *testing.T) {
	detector := secretdetect.New()
	fields := map[string]string{
		"content":         "token " + fakeSecrets()[port.SecretToken] + " y url " + fakeSecrets()[port.SecretConnectionString],
		"retrieval_cue":   "clave: " + fakeSecrets()[port.SecretPassword],
		"scope_component": fakeSecrets()[port.SecretPrivateKey],
	}
	once := secretfilter.Filter(detector, fields)
	twice := secretfilter.Filter(detector, once.Values)
	if !maps.Equal(once.Values, twice.Values) {
		t.Errorf("second pass changed values:\n once: %+v\ntwice: %+v", once.Values, twice.Values)
	}
	if len(twice.Markers) != 0 {
		t.Errorf("second pass reported markers: %+v", twice.Markers)
	}
	if !maps.Equal(once.UsefulFields, twice.UsefulFields) || once.Useful != twice.Useful {
		t.Errorf("usefulness changed on second pass: %+v then %+v", once, twice)
	}
}

func TestFilterWithTheRealDetectorNeverFormatsASecretValue(t *testing.T) {
	detector := secretdetect.New()
	fields := map[string]string{}
	for class := range fakeSecrets() {
		fields[string(class)] = "usa " + secretText(class) + " ahora"
	}
	got := secretfilter.Filter(detector, fields)
	formatted := fmt.Sprintf("%v %+v %#v", got, got, got)
	for class, secret := range fakeSecrets() {
		if secret != "" && strings.Contains(formatted, secret) {
			t.Errorf("formatted result contains the %s secret value", class)
		}
	}
	if got.Values["api_key"] == fields["api_key"] {
		t.Error("field was not filtered")
	}
}

func TestFilterReplacesMatchesWithTypedMarkersAndKeepsTheRest(t *testing.T) {
	det := literalDetector{needle: "abc123def456", class: port.SecretToken}
	got := secretfilter.Filter(det, map[string]string{
		"content": "usa abc123def456 con cuidado",
	})

	if got.Values["content"] != "usa [secret:token] con cuidado" {
		t.Errorf("content = %q", got.Values["content"])
	}
	want := []secretfilter.Marker{{Field: "content", Kind: port.SecretToken}}
	if !slices.Equal(got.Markers, want) {
		t.Errorf("Markers = %+v, want %+v", got.Markers, want)
	}
	if !got.Useful {
		t.Error("Useful = false, want true: the text keeps prose")
	}
}

func TestFilterReportsOneMarkerPerFieldAndClass(t *testing.T) {
	det := twoClassDetector{
		first: "abc123def456", firstClass: port.SecretToken,
		second: "hunter2pw", secondCls: port.SecretPassword,
	}
	got := secretfilter.Filter(det, map[string]string{
		"zeta":     "abc123def456 y abc123def456",
		"alpha":    "password = hunter2pw y abc123def456",
		"innocent": "algo sin secretos",
	})

	// Markers are ordered by field name and, within a field, one per kind.
	want := []secretfilter.Marker{
		{Field: "alpha", Kind: port.SecretPassword},
		{Field: "alpha", Kind: port.SecretToken},
		{Field: "zeta", Kind: port.SecretToken},
	}
	if !slices.Equal(got.Markers, want) {
		t.Fatalf("Markers = %+v, want %+v", got.Markers, want)
	}
	if got.Values["zeta"] != "[secret:token] y [secret:token]" {
		t.Errorf("zeta = %q", got.Values["zeta"])
	}
	if got.Values["innocent"] != "algo sin secretos" {
		t.Errorf("innocent field changed: %q", got.Values["innocent"])
	}
}

func TestFilterDoesNotMutateItsInput(t *testing.T) {
	det := literalDetector{needle: "abc123def456", class: port.SecretToken}
	fields := map[string]string{"content": "usa abc123def456"}
	got := secretfilter.Filter(det, fields)
	if fields["content"] != "usa abc123def456" {
		t.Errorf("input mutated: %q", fields["content"])
	}
	if got.Values["content"] == fields["content"] {
		t.Error("output was not filtered")
	}
}

func TestFilterIsIdempotent(t *testing.T) {
	det := twoClassDetector{
		first: "abc123def456", firstClass: port.SecretToken,
		second: "hunter2pw", secondCls: port.SecretPassword,
	}
	first := secretfilter.Filter(det, map[string]string{
		"content": "token: abc123def456 y password = hunter2pw",
		"cue":     "recuerda hunter2pw",
	})
	second := secretfilter.Filter(det, first.Values)

	for field, value := range first.Values {
		if second.Values[field] != value {
			t.Errorf("field %s changed on second filter: %q -> %q", field, value, second.Values[field])
		}
	}
	if len(second.Markers) != 0 {
		t.Errorf("second filter reported markers: %+v", second.Markers)
	}
	if !maps.Equal(second.UsefulFields, first.UsefulFields) || second.Useful != first.Useful {
		t.Errorf("usefulness changed: %+v -> %+v", first, second)
	}

	// A field holding only an already-typed marker is neither useful nor
	// reported, in the first pass and in every later one.
	typed := secretfilter.Filter(det, map[string]string{"content": "[secret:token]"})
	if typed.Useful || len(typed.Markers) != 0 {
		t.Errorf("typed marker alone = %+v, want not useful and no markers", typed)
	}
	if again := secretfilter.Filter(det, typed.Values); again.Useful || len(again.Markers) != 0 {
		t.Errorf("typed marker second pass = %+v, want unchanged", again)
	}
}

func TestFilterLeavesAlreadyTypedMarkersAlone(t *testing.T) {
	det := literalDetector{needle: "abc123def456", class: port.SecretToken}
	text := "el token ya estaba como [secret:token] y se conserva"
	got := secretfilter.Filter(det, map[string]string{"content": text})
	if got.Values["content"] != text {
		t.Errorf("content = %q, want %q", got.Values["content"], text)
	}
	if len(got.Markers) != 0 {
		t.Errorf("Markers = %+v, want none", got.Markers)
	}
}

func TestFilterLeavesATypedMarkerAloneWithTheRealDetector(t *testing.T) {
	detector := secretdetect.New()
	cases := []string{
		"el token ya estaba como [secret:token] y se conserva",
		"password = [secret:password]",
		"clave: [secret:password] y nada más",
		"[secret:api_key]",
	}
	for _, text := range cases {
		got := secretfilter.Filter(detector, map[string]string{"content": text})
		if got.Values["content"] != text {
			t.Errorf("content = %q, want unchanged %q", got.Values["content"], text)
		}
		if len(got.Markers) != 0 {
			t.Errorf("Markers for already typed text = %+v, want none", got.Markers)
		}
	}
}

func TestFilterUsefulRefersToContentOnly(t *testing.T) {
	det := twoClassDetector{
		first: "abc123def456", firstClass: port.SecretToken,
		second: "hunter2pw", secondCls: port.SecretPassword,
	}
	cases := []struct {
		name          string
		fields        map[string]string
		wantUseful    bool
		wantUsefulPer map[string]bool
	}{
		{
			name:          "content only a secret, retrieval cue useful",
			fields:        map[string]string{"content": "abc123def456", "retrieval_cue": "flujo de login"},
			wantUseful:    false,
			wantUsefulPer: map[string]bool{"content": false, "retrieval_cue": true},
		},
		{
			name:          "content useful, retrieval cue only a secret",
			fields:        map[string]string{"content": "la memoria explica el login", "retrieval_cue": "abc123def456"},
			wantUseful:    true,
			wantUsefulPer: map[string]bool{"content": true, "retrieval_cue": false},
		},
		{
			name:          "no content field means not useful",
			fields:        map[string]string{"source": "documentación interna"},
			wantUseful:    false,
			wantUsefulPer: map[string]bool{"source": true},
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			got := secretfilter.Filter(det, tc.fields)
			if got.Useful != tc.wantUseful {
				t.Errorf("Useful = %v, want %v", got.Useful, tc.wantUseful)
			}
			if !maps.Equal(got.UsefulFields, tc.wantUsefulPer) {
				t.Errorf("UsefulFields = %+v, want %+v", got.UsefulFields, tc.wantUsefulPer)
			}
		})
	}
}

func TestFilterSaysWhetherSomethingUsefulRemainsPerField(t *testing.T) {
	det := twoClassDetector{
		first: "abc123def456", firstClass: port.SecretToken,
		second: "hunter2pw", secondCls: port.SecretPassword,
	}
	cases := []struct {
		name   string
		fields map[string]string
		want   bool
	}{
		{name: "plain prose", fields: map[string]string{"content": "la memoria explica el flujo de login"}, want: true},
		{name: "only a token", fields: map[string]string{"content": "abc123def456"}, want: false},
		{name: "only a password", fields: map[string]string{"content": "hunter2pw"}, want: false},
		{name: "bare label and password", fields: map[string]string{"content": "password = hunter2pw"}, want: false},
		{name: "spanish label and password", fields: map[string]string{"content": "contraseña = hunter2pw"}, want: false},
		{name: "clave with colon", fields: map[string]string{"content": "clave: hunter2pw"}, want: false},
		{name: "secret label with colon", fields: map[string]string{"content": "secret: hunter2pw"}, want: false},
		{name: "api_key label with equals", fields: map[string]string{"content": "api_key = hunter2pw"}, want: false},
		{name: "token label with equals", fields: map[string]string{"content": "token = abc123def456"}, want: false},
		{name: "label without secret", fields: map[string]string{"content": "clave = "}, want: false},
		{name: "secret surrounded by punctuation and whitespace", fields: map[string]string{"content": "  ( abc123def456 ),\n"}, want: false},
		{name: "already typed marker only", fields: map[string]string{"content": "  [secret:token]  "}, want: false},
		{name: "empty", fields: map[string]string{"content": ""}, want: false},
		{name: "whitespace only", fields: map[string]string{"content": " \n\t"}, want: false},
		{name: "punctuation only", fields: map[string]string{"content": ".,;:!?"}, want: false},
		{name: "prose around a secret", fields: map[string]string{"content": "password = hunter2pw y revisar el login"}, want: true},
		{name: "prose that names the label", fields: map[string]string{"content": "la contraseña se valida en el servidor"}, want: true},
		{name: "identifier with label prefix", fields: map[string]string{"content": "passwordHash"}, want: true},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			got := secretfilter.Filter(det, tc.fields)
			if got.Useful != tc.want {
				t.Errorf("Useful = %v, want %v for %+v -> %+v", got.Useful, tc.want, tc.fields, got)
			}
			if got.UsefulFields["content"] != tc.want {
				t.Errorf("UsefulFields[content] = %v, want %v", got.UsefulFields["content"], tc.want)
			}
		})
	}
}

func TestFilterHandlesEmptyMultiLineAndAccents(t *testing.T) {
	det := literalDetector{needle: "hunter2pw", class: port.SecretPassword}

	empty := secretfilter.Filter(det, map[string]string{"content": ""})
	if empty.Values["content"] != "" || len(empty.Markers) != 0 || empty.Useful {
		t.Errorf("empty result = %+v", empty)
	}

	got := secretfilter.Filter(det, map[string]string{
		"content": "línea uno\ncontraseña: hunter2pw\nlínea tres ✅",
	})
	if got.Values["content"] != "línea uno\ncontraseña: [secret:password]\nlínea tres ✅" {
		t.Errorf("content = %q", got.Values["content"])
	}
	if len(got.Markers) != 1 || got.Markers[0].Kind != port.SecretPassword {
		t.Errorf("markers = %+v", got.Markers)
	}
	if !got.Useful {
		t.Error("multi-line text with prose should be useful")
	}
}

func TestResultNeverFormatsASecretValue(t *testing.T) {
	secret := "hunter2pw"
	det := literalDetector{needle: secret, class: port.SecretPassword}
	got := secretfilter.Filter(det, map[string]string{
		"content": "password = hunter2pw",
	})
	formatted := fmt.Sprintf("%v %+v %#v", got, got, got)
	if strings.Contains(formatted, secret) {
		t.Errorf("formatted result contains the secret value: %s", formatted)
	}
	if got.Useful {
		t.Fatalf("Useful = true, want false for %+v", got)
	}
	marker := got.Markers[0]
	if formatted := fmt.Sprintf("%v %+v %#v", marker, marker, marker); strings.Contains(formatted, secret) {
		t.Errorf("formatted marker contains the secret value: %s", formatted)
	}
}

func TestFilterAssignmentLabelsMatchTheDetector(t *testing.T) {
	// The filter decides "nothing useful left" from the same labels the
	// detector recognises as a credential assignment; if either list grows
	// without the other, this test fails.
	detectorLabels := secretdetect.AssignmentLabels()
	filterLabels := secretfilter.AssignmentLabels()
	if !slices.Equal(sorted(filterLabels), sorted(detectorLabels)) {
		t.Fatalf("filter labels %v diverge from detector labels %v", filterLabels, detectorLabels)
	}

	if !slices.Equal(sorted(secretfilter.PasswordLabelSuffixes()), sorted(secretdetect.PasswordLabelSuffixes())) {
		t.Fatalf("filter password suffixes %v diverge from detector %v",
			secretfilter.PasswordLabelSuffixes(), secretdetect.PasswordLabelSuffixes())
	}

	// And the check proves the labels really are the ones the detector knows:
	// each label with an assigned value must be detected.
	for _, label := range detectorLabels {
		text := label + " = hunter2pw"
		if matches := secretdetect.New().Find(text); len(matches) != 1 {
			t.Errorf("detector does not recognise the label %q in %q: %+v", label, text, matches)
		}
	}
	// Each strong password suffix is recognised at the end of an all-uppercase
	// compound name without a separator, so the filter can treat it as a label.
	for _, suffix := range detectorLabels {
		if !slices.Contains(secretdetect.PasswordLabelSuffixes(), suffix) {
			continue
		}
		text := "PG" + strings.ToUpper(suffix) + " = hunter2pw"
		if matches := secretdetect.New().Find(text); len(matches) != 1 {
			t.Errorf("detector does not recognise the compound label %q: %+v", text, matches)
		}
	}
}

func sorted(in []string) []string {
	out := slices.Clone(in)
	slices.Sort(out)
	return out
}

func TestFilterMarksCompoundLabelsEndToEnd(t *testing.T) {
	detector := secretdetect.New()
	fields := map[string]string{
		"content":         "DB_PASSWORD=Abc12345 y client_secret=Abcd1234efgh",
		"source":          `spring.datasource.password="mi clave larga"`,
		"retrieval_cue":   "la contraseña es Verano2026!",
		"scope_component": "x-api-key: Abc12345",
	}
	got := secretfilter.Filter(detector, fields)

	if got.Values["content"] != "DB_PASSWORD=[secret:password] y client_secret=[secret:api_key]" {
		t.Errorf("content = %q", got.Values["content"])
	}
	if got.Values["source"] != `spring.datasource.password=[secret:password]` {
		t.Errorf("source = %q", got.Values["source"])
	}
	if got.Values["retrieval_cue"] != "la contraseña es [secret:password]" {
		t.Errorf("retrieval_cue = %q", got.Values["retrieval_cue"])
	}
	if got.Values["scope_component"] != "x-api-key: [secret:api_key]" {
		t.Errorf("scope_component = %q", got.Values["scope_component"])
	}
	if !got.UsefulFields["content"] || !got.UsefulFields["retrieval_cue"] {
		t.Errorf("UsefulFields = %+v", got.UsefulFields)
	}
	if got.UsefulFields["source"] || got.UsefulFields["scope_component"] {
		t.Errorf("compound label alone counted as content: %+v", got.UsefulFields)
	}
}

func TestFilterCompoundLabelsAreNotUsefulContent(t *testing.T) {
	detector := secretdetect.New()
	cases := []string{
		"DB_PASSWORD=[secret:password]",
		"spring.datasource.password: [secret:password]",
		"dbPassword = [secret:password]",
		"x-api-key: [secret:api_key]",
		"contraseña = [secret:password]",
	}
	for _, content := range cases {
		got := secretfilter.Filter(detector, map[string]string{"content": content})
		if got.Useful {
			t.Errorf("Useful = true for %q", content)
		}
	}
}

func TestFilterHidesTheWholeValueIncludingSymbolTails(t *testing.T) {
	detector := secretdetect.New()
	cases := []struct {
		field string
		want  string
	}{
		{field: "password=!Abc12345", want: "password=[secret:password]"},
		{field: "password=ñandú2026x", want: "password=[secret:password]"},
		{field: `{"password": "Abc12345"}`, want: `{"password": [secret:password]}`},
		{field: "passphrase: tresgatosnegros\nresto del texto", want: "passphrase: [secret:password]\nresto del texto"},
		{field: "password=aB3!cD4#eF5? fin", want: "password=[secret:password] fin"},
	}
	for _, tc := range cases {
		got := secretfilter.Filter(detector, map[string]string{"content": tc.field})
		if got.Values["content"] != tc.want {
			t.Errorf("%q -> %q, want %q", tc.field, got.Values["content"], tc.want)
		}
	}
}

func TestFilterWithRealDetectorLeavesProseUntouched(t *testing.T) {
	detector := secretdetect.New()
	cases := []string{
		"la contraseña se valida en el servidor",
		"la contraseña: se valida en el servidor",
		"password = os.Getenv(\"DB_PASS\")",
		"token = getToken()",
		"password = models.CharField(max_length=128)",
		"token: JWT de 15 minutos",
		"clave: idempotencia única",
	}
	for _, content := range cases {
		got := secretfilter.Filter(detector, map[string]string{"content": content})
		if got.Values["content"] != content {
			t.Errorf("content changed: %q -> %q", content, got.Values["content"])
		}
		if len(got.Markers) != 0 {
			t.Errorf("markers for innocent text %q: %+v", content, got.Markers)
		}
		if !got.Useful {
			t.Errorf("Useful = false for innocent prose %q", content)
		}
	}
}

func TestFilterHidesLongLabelledValuesWhole(t *testing.T) {
	detector := secretdetect.New()
	for _, size := range []int{700, 5000, 100000} {
		value := strings.Repeat("Ab3!", size/4) + "Fin9!"
		got := secretfilter.Filter(detector, map[string]string{"content": "password=" + value + " sigue"})
		if got.Values["content"] != "password=[secret:password] sigue" {
			t.Errorf("size %d: content = %.60q (len %d)", size, got.Values["content"], len(got.Values["content"]))
		}
		if strings.Contains(got.Values["content"], "Fin9!") {
			t.Errorf("size %d: tail of the secret remains", size)
		}
	}
}

func TestFilterMarksClosingRoundFormatsEndToEnd(t *testing.T) {
	detector := secretdetect.New()
	fields := map[string]string{
		"content":         "PGPASSWORD=Abc12345 psql && mysql -u root -pAbc12345",
		"source":          `curl --password Abc12345 https://example.com`,
		"retrieval_cue":   "La clave de la base de datos es Verano2026!",
		"topic_key":       "| password | Abc12345 |",
		"scope_component": "<password>Abc12345</password>",
	}
	got := secretfilter.Filter(detector, fields)
	if got.Values["content"] != "PGPASSWORD=[secret:password] psql && mysql -u root -p[secret:password]" {
		t.Errorf("content = %q", got.Values["content"])
	}
	if got.Values["source"] != "curl --password [secret:password] https://example.com" {
		t.Errorf("source = %q", got.Values["source"])
	}
	if got.Values["retrieval_cue"] != "La clave de la base de datos es [secret:password]" {
		t.Errorf("retrieval_cue = %q", got.Values["retrieval_cue"])
	}
	if got.Values["topic_key"] != "| password | [secret:password] |" {
		t.Errorf("topic_key = %q", got.Values["topic_key"])
	}
	if got.Values["scope_component"] != "<password>[secret:password]</password>" {
		t.Errorf("scope_component = %q", got.Values["scope_component"])
	}
	// Only the labelled secret and its punctuation remain in these two
	// fields, so they carry no useful content; the prose fields do.
	wantUseful := map[string]bool{
		"content":         true,
		"source":          true,
		"retrieval_cue":   true,
		"topic_key":       false,
		"scope_component": false,
	}
	if !maps.Equal(got.UsefulFields, wantUseful) {
		t.Errorf("UsefulFields = %+v, want %+v", got.UsefulFields, wantUseful)
	}
}

func TestFilterKeepsCodeAndInnocentLabelsUntouchedWithTheRealDetector(t *testing.T) {
	detector := secretdetect.New()
	cases := []string{
		"key: user_id_2",
		"idempotency_key=status-2026-12-28",
		"password = form.password1",
		"if password == user.password2 {",
		"password reset en 2026",
		"primary key: id",
		"mysql -u root -p",
		`password=""`,
	}
	for _, content := range cases {
		got := secretfilter.Filter(detector, map[string]string{"content": content})
		if got.Values["content"] != content || len(got.Markers) != 0 {
			t.Errorf("%q -> %q markers %+v", content, got.Values["content"], got.Markers)
		}
	}
}
