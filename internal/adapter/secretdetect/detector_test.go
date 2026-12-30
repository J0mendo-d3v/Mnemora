package secretdetect_test

import (
	"fmt"
	"strings"
	"testing"
	"unicode/utf8"

	"github.com/J0mendo-d3v/Mnemora/internal/adapter/secretdetect"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// Fake secrets are assembled at run time from pieces so no complete secret
// literal ever lives in the source tree. Every prefixed fixture mixes digits,
// upper and lower case, as real keys do, so the conservativeness check accepts
// it and a placeholder-like run of one letter does not.
func fakeOpenAIKey() string {
	return "sk" + "-" + "proj" + "-" + "Ab3dEf6hIj9kLm2nOp5qRs8t"
}

func fakeAWSKey() string {
	return "AKIA" + "Q7W2E9R4T6Y8U1I3"
}

func fakeGoogleKey() string {
	return "AIza" + strings.Repeat("Sy3", 11) + "Q4"
}

func fakeStripeKey() string {
	return "sk" + "_" + "live" + "_" + strings.Repeat("Ab1", 8)
}

func fakeSendGridKey() string {
	return "SG" + "." + strings.Repeat("aB1", 7) + "z" + "." + strings.Repeat("cD3", 14) + "x"
}

func fakeGitHubToken() string {
	return "ghp" + "_" + strings.Repeat("a1B2", 9)
}

func fakeGitHubFineGrainedToken() string {
	return "github" + "_" + "pat" + "_" + strings.Repeat("Ab_1", 7)
}

func fakeGitLabToken() string {
	return "glpat" + "-" + strings.Repeat("aB1", 7)
}

func fakeSlackToken() string {
	return "xox" + "b-" + strings.Repeat("12aB", 4)
}

func fakeJWT() string {
	return "eyJ" + strings.Repeat("aB3", 4) + "." + strings.Repeat("cD4", 5) + "." + strings.Repeat("eF5", 5)
}

func fakeBearerToken() string {
	return strings.Repeat("Ab3", 10)
}

func fakePEMPrivateKey(keyType string) string {
	begin := "-----BEGIN " + keyType + "PRIVATE KEY-----"
	end := "-----END " + keyType + "PRIVATE KEY-----"
	body := strings.Repeat("MIIEowIBAAKCAQEA", 3)
	return begin + "\n" + body + "\n" + end
}

func fakePEMWithoutEnd(keyType string) string {
	begin := "-----BEGIN " + keyType + "PRIVATE KEY-----"
	body := strings.Repeat("MIIEowIBAAKCAQEA", 3)
	return begin + "\n" + body
}

func fakeURLWithCredentials() string {
	return "postgres" + "://" + "app_user" + ":" + "hunter2pw" + "@" + "db.example.internal" + ":" + "5432" + "/" + "app"
}

func fakeConnectionString() string {
	return "Server" + "=" + "db.example.internal" + ";" + "Database" + "=" + "app" + ";" +
		"User Id" + "=" + "appuser" + ";" + "Password" + "=" + "hunter2pw"
}

type positiveCase struct {
	name  string
	text  string
	want  string
	class port.SecretClass
}

func positiveCases() []positiveCase {
	openssh := "-----BEGIN " + "OPENSSH " + "PRIVATE KEY-----\n" + strings.Repeat("MIIE", 5) + "\n-----END " + "OPENSSH " + "PRIVATE KEY-----"
	return []positiveCase{
		{name: "openai key", text: "usa " + fakeOpenAIKey() + " para probar", want: fakeOpenAIKey(), class: port.SecretAPIKey},
		{name: "aws access key", text: fakeAWSKey(), want: fakeAWSKey(), class: port.SecretAPIKey},
		{name: "google api key", text: "key=" + fakeGoogleKey(), want: fakeGoogleKey(), class: port.SecretAPIKey},
		{name: "stripe secret key", text: fakeStripeKey(), want: fakeStripeKey(), class: port.SecretAPIKey},
		{name: "sendgrid key", text: fakeSendGridKey(), want: fakeSendGridKey(), class: port.SecretAPIKey},
		{name: "api key assignment", text: "api_key = " + fakeOpenAIKey(), want: fakeOpenAIKey(), class: port.SecretAPIKey},
		{name: "secret assignment english", text: "secret: " + "s3cr3tValue", want: "s3cr3tValue", class: port.SecretAPIKey},
		{name: "github token", text: fakeGitHubToken(), want: fakeGitHubToken(), class: port.SecretToken},
		{name: "github fine grained token", text: fakeGitHubFineGrainedToken(), want: fakeGitHubFineGrainedToken(), class: port.SecretToken},
		{name: "gitlab token", text: fakeGitLabToken(), want: fakeGitLabToken(), class: port.SecretToken},
		{name: "slack token", text: fakeSlackToken(), want: fakeSlackToken(), class: port.SecretToken},
		{name: "jwt", text: "header " + fakeJWT() + " tail", want: fakeJWT(), class: port.SecretToken},
		{name: "bearer token", text: "Authorization: Bearer " + fakeBearerToken(), want: fakeBearerToken(), class: port.SecretToken},
		{name: "token assignment", text: "token = " + "abc123def456", want: "abc123def456", class: port.SecretToken},
		{name: "rsa private key block", text: "clave:\n" + fakePEMPrivateKey("RSA "), want: fakePEMPrivateKey("RSA "), class: port.SecretPrivateKey},
		{name: "openssh private key block", text: openssh, want: openssh, class: port.SecretPrivateKey},
		{name: "private key cut before end line", text: "before\n" + fakePEMWithoutEnd("EC "), want: fakePEMWithoutEnd("EC "), class: port.SecretPrivateKey},
		{name: "password assignment unquoted", text: "password = " + "hunter2pw", want: "hunter2pw", class: port.SecretPassword},
		{name: "password assignment quoted", text: "password = " + `"` + "hunter2 pw" + `"`, want: `"hunter2 pw"`, class: port.SecretPassword},
		{name: "spanish password assignment", text: "contraseña = " + "hunter2pw", want: "hunter2pw", class: port.SecretPassword},
		{name: "spanish clave assignment", text: "clave: " + "hunter2pw", want: "hunter2pw", class: port.SecretPassword},
		{name: "single quoted assignment", text: "clave: " + `'` + "hunter2pw" + `'`, want: `'hunter2pw'`, class: port.SecretPassword},
		{name: "url with credentials", text: "conecta a " + fakeURLWithCredentials() + " ahora", want: fakeURLWithCredentials(), class: port.SecretConnectionString},
		{name: "key value connection string", text: "dsn=" + fakeConnectionString(), want: fakeConnectionString(), class: port.SecretConnectionString},
	}
}

func TestFindDetectsEachSecretClass(t *testing.T) {
	detector := secretdetect.New()
	for _, tc := range positiveCases() {
		t.Run(tc.name, func(t *testing.T) {
			matches := detector.Find(tc.text)
			if len(matches) != 1 {
				t.Fatalf("Find(%q) returned %d matches, want 1: %+v", tc.text, len(matches), matches)
			}
			assertMatch(t, tc.text, matches[0], tc.want, tc.class)
		})
	}
}

func TestFindLeavesInnocentMemoriesAlone(t *testing.T) {
	detector := secretdetect.New()
	negatives := []string{
		"156de72",
		strings.Repeat("a1b2c3d4", 5),
		"0195f6a0-7b1c-7d2e-8f3a-0123456789ab",
		"/home/j0mendo/repo/internal/app/secretfilter/filter.go",
		`C:\Users\dev\repo\README.md`,
		"validarToken(req)",
		"passwordHash := sha256.Sum256(data)",
		"la contraseña se valida en el servidor",
		"the token expires after one hour",
		"go version go1.27.5 linux/amd64",
		"release v1.2.3",
		"https://example.com/docs/secret-management",
		"https://example.com/login?next=/home",
		"git@github.com:org/repo.git",
		"ssh://git@github.com/org/repo.git",
		"user@example.com",
		"password=<TU_CLAVE>",
		"api_key=${API_KEY}",
		"token={{TOKEN}}",
		"contraseña: $DB_PASSWORD",
		"password = CHANGEME",
		"secret: <YOUR_SECRET>",
		"[secret:token]",
		"password = [secret:password]",
		"Bearer authentication is required",
		"use Bearer <token> here",
		"func validarToken(token string) error { return nil }",
		"prompt: Explain how token refresh works",
		"-----BEGIN " + "CERTIFICATE-----\n" + strings.Repeat("MIIE", 5) + "\n-----END " + "CERTIFICATE-----",
		"QWxhZGRpbjpvcGVuIHNlc2FtZQ==",
		"password = required",
		"token: none",
		"clave: null",
		"sk-" + strings.Repeat("x", 24),
		"ghp_" + strings.Repeat("X", 36),
		"timeout=30; retries=3",
		"a=b;c=d",
		"configuración válida ✅",
		"https://user:${PASS}@example.com/path",
	}
	for _, text := range negatives {
		if matches := detector.Find(text); len(matches) != 0 {
			t.Errorf("Find(%q) = %+v, want no matches", text, matches)
		}
	}
	if len(negatives) < len(positiveCases()) {
		t.Fatalf("negative table has %d cases, positives %d; keep negatives at least as large", len(negatives), len(positiveCases()))
	}
}

func TestFindMultipleSecretsInOrder(t *testing.T) {
	detector := secretdetect.New()
	first := fakeJWT()
	second := "hunter2pw"
	third := fakeOpenAIKey()
	text := "inicio " + first + " medio password: " + second + " fin " + third

	matches := detector.Find(text)
	if len(matches) != 3 {
		t.Fatalf("Find returned %d matches, want 3: %+v", len(matches), matches)
	}
	assertMatch(t, text, matches[0], first, port.SecretToken)
	assertMatch(t, text, matches[1], second, port.SecretPassword)
	assertMatch(t, text, matches[2], third, port.SecretAPIKey)
	assertOrderedAndDisjoint(t, text, matches)
}

func TestFindSecretAtStartAndEndAndAroundAccentsAndEmoji(t *testing.T) {
	detector := secretdetect.New()
	token := fakeJWT()
	password := "hunter2pw"

	atStart := detector.Find(token + " texto normal")
	if len(atStart) != 1 || atStart[0].Start != 0 {
		t.Fatalf("secret at start: %+v", atStart)
	}
	atEnd := detector.Find("texto normal " + token)
	if len(atEnd) != 1 || atEnd[0].End != len("texto normal "+token) {
		t.Fatalf("secret at end: %+v", atEnd)
	}

	text := "🔐 configuración: contraseña = " + password + " ✅ fin"
	matches := detector.Find(text)
	if len(matches) != 1 {
		t.Fatalf("accented text: %+v", matches)
	}
	assertMatch(t, text, matches[0], password, port.SecretPassword)
}

func TestFindMultiLineText(t *testing.T) {
	detector := secretdetect.New()
	token := "abc123def456"
	text := "primera línea\nsecond line token: " + token + "\ntercera línea"
	matches := detector.Find(text)
	if len(matches) != 1 {
		t.Fatalf("multi-line text: %+v", matches)
	}
	assertMatch(t, text, matches[0], token, port.SecretToken)
}

func TestFindEmptyText(t *testing.T) {
	if matches := secretdetect.New().Find(""); len(matches) != 0 {
		t.Fatalf("Find(\"\") = %+v, want none", matches)
	}
}

func TestFindMergesOverlappingRulesIntoTheUnion(t *testing.T) {
	detector := secretdetect.New()
	cases := []struct {
		name  string
		text  string
		want  string
		class port.SecretClass
	}{
		{
			name:  "password assignment holding a jwt",
			text:  "password = " + fakeJWT(),
			want:  fakeJWT(),
			class: port.SecretToken,
		},
		{
			name:  "api key assignment holding a prefixed key",
			text:  "api_key = " + fakeOpenAIKey(),
			want:  fakeOpenAIKey(),
			class: port.SecretAPIKey,
		},
		{
			name:  "connection string containing a password assignment",
			text:  fakeConnectionString(),
			want:  fakeConnectionString(),
			class: port.SecretConnectionString,
		},
		{
			name:  "url with credentials and a password query value",
			text:  fakeURLWithCredentials() + "?password=" + "hunter2pw",
			want:  fakeURLWithCredentials() + "?password=" + "hunter2pw",
			class: port.SecretConnectionString,
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			matches := detector.Find(tc.text)
			if len(matches) != 1 {
				t.Fatalf("Find(%q) = %+v, want one merged match", tc.text, matches)
			}
			assertMatch(t, tc.text, matches[0], tc.want, tc.class)
		})
	}
}

func TestFindHandlesVeryLongInputWithoutSkipping(t *testing.T) {
	detector := secretdetect.New()
	filler := strings.Repeat("texto inocuo con palabras y numeros 12345. ", 4000)
	first := fakeJWT()
	last := fakeOpenAIKey()
	text := first + " " + filler + last

	matches := detector.Find(text)
	if len(matches) != 2 {
		t.Fatalf("Find on long text returned %d matches, want 2", len(matches))
	}
	assertMatch(t, text, matches[0], first, port.SecretToken)
	assertMatch(t, text, matches[1], last, port.SecretAPIKey)
	if matches[1].End != len(text) {
		t.Errorf("last match ends at %d, want end of text %d", matches[1].End, len(text))
	}
	assertOrderedAndDisjoint(t, text, matches)
}

func TestMatchesNeverFormatSecretValues(t *testing.T) {
	detector := secretdetect.New()
	secret := fakeOpenAIKey()
	matches := detector.Find("api_key = " + secret)
	if len(matches) == 0 {
		t.Fatal("expected a match")
	}
	for _, value := range []any{matches, matches[0], detector} {
		formatted := fmt.Sprintf("%v %+v %#v", value, value, value)
		if strings.Contains(formatted, secret) {
			t.Fatalf("formatted value contains the secret: %s", formatted)
		}
	}
}

func assertMatch(t *testing.T, text string, got port.SecretMatch, want string, class port.SecretClass) {
	t.Helper()
	if got.Start < 0 || got.End > len(text) || got.Start >= got.End {
		t.Fatalf("match out of range: %+v for %q", got, text)
	}
	if !utf8.RuneStart(text[got.Start]) || (got.End < len(text) && !utf8.RuneStart(text[got.End])) {
		t.Fatalf("match %+v is not on UTF-8 boundaries in %q", got, text)
	}
	if got.Class != class {
		t.Errorf("class = %q, want %q for %q", got.Class, class, text[got.Start:got.End])
	}
	if gotText := text[got.Start:got.End]; gotText != want {
		t.Errorf("matched %q, want %q", gotText, want)
	}
}

func assertOrderedAndDisjoint(t *testing.T, text string, matches []port.SecretMatch) {
	t.Helper()
	previousEnd := 0
	for i, m := range matches {
		if m.Start < previousEnd {
			t.Fatalf("match %d %+v overlaps previous end %d in %q", i, m, previousEnd, text)
		}
		if m.Start < 0 || m.End > len(text) || m.Start >= m.End {
			t.Fatalf("match %d out of range: %+v", i, m)
		}
		previousEnd = m.End
	}
}

var validClass = map[port.SecretClass]bool{
	port.SecretAPIKey:           true,
	port.SecretToken:            true,
	port.SecretPrivateKey:       true,
	port.SecretPassword:         true,
	port.SecretConnectionString: true,
}

// mask replaces every match with its typed marker, right to left so offsets
// stay valid, and returns the masked text.
func mask(text string, matches []port.SecretMatch) string {
	out := text
	for i := len(matches) - 1; i >= 0; i-- {
		m := matches[i]
		out = out[:m.Start] + "[secret:" + string(m.Class) + "]" + out[m.End:]
	}
	return out
}

// FuzzFindGuarantees checks the properties every caller relies on: it never
// panics, matches stay inside the text on UTF-8 boundaries, never overlap and
// stay ordered, masking produces valid UTF-8 and masking is idempotent.
func FuzzFindGuarantees(f *testing.F) {
	for _, tc := range positiveCases() {
		f.Add(tc.text)
	}
	for _, text := range []string{
		"",
		"texto normal",
		"🔐 configuración ✅",
		"password = ",
		"-----BEGIN PRIVATE KEY-----",
		"postgres://user:pass@host/db",
		"a=b;c=d",
		"DB_PASSWORD=Abc12345",
		`{"password": "Abc12345"}`,
		"x-api-key: Abc12345",
		"la contraseña es Verano2026!",
		"Authorization: Basic " + fakeBase64Credential(),
		"curl -u user:Abc12345 https://example.com",
		"password: string",
		"curl -u",
		"password := \"Abc12345\"",
		"--password Abc12345",
		"| password | Abc12345 |",
		"<password>Abc12345</password>",
		"la contraseña es Verano2026!",
		"PGPASSWORD=Abc12345 psql",
		"mysql -u root -pAbc12345",
		"password: hunterdos # la de pruebas",
		"config:\n  password:\n    Abc12345\n",
		"password = form.password1",
		"key: user_id_2",
		"password=" + strings.Repeat("Ab3!", 300),
		strings.Repeat("x", 128),
	} {
		f.Add(text)
	}

	detector := secretdetect.New()
	f.Fuzz(func(t *testing.T, text string) {
		if !utf8.ValidString(text) {
			t.Skip("the detector contract is UTF-8 text")
		}
		matches := detector.Find(text)

		previousEnd := 0
		for i, m := range matches {
			if m.Start < 0 || m.End > len(text) || m.Start >= m.End {
				t.Fatalf("match %d out of range: %+v in %q", i, m, text)
			}
			if m.Start < previousEnd {
				t.Fatalf("match %d overlaps previous end: %+v in %q", i, m, text)
			}
			if !utf8.RuneStart(text[m.Start]) {
				t.Fatalf("match %d starts inside a rune: %+v in %q", i, m, text)
			}
			if m.End < len(text) && !utf8.RuneStart(text[m.End]) {
				t.Fatalf("match %d ends inside a rune: %+v in %q", i, m, text)
			}
			if !validClass[m.Class] {
				t.Fatalf("match %d has unknown class %q", i, m.Class)
			}
			previousEnd = m.End
		}

		masked := mask(text, matches)
		if !utf8.ValidString(masked) {
			t.Fatalf("masked text is not valid UTF-8: %q from %q", masked, text)
		}
		if again := detector.Find(masked); len(again) != 0 {
			t.Fatalf("masking is not idempotent: masked %q from %q, re-detected %+v", masked, text, again)
		}
	})
}

func fakeBase64Credential() string {
	return "QWxh" + "ZGRpbjpvcGVuIHNlc2FtZQ=="
}

func fakePGPKey() string {
	begin := "-----BEGIN PGP PRIVATE KEY BLOCK-----"
	end := "-----END PGP PRIVATE KEY BLOCK-----"
	return begin + "\n" + strings.Repeat("lQOYBG", 6) + "\n" + end
}

func TestFindDetectsCommonRealWorldFormats(t *testing.T) {
	detector := secretdetect.New()
	forty := strings.Repeat("A1b2", 10)
	pgp := fakePGPKey()
	cutPEM := "-----BEGIN RSA PRIVATE KEY-----\n" + strings.Repeat("MIIE", 4) + "\nresto que tambien se oculta"
	cases := []struct {
		name  string
		text  string
		want  string
		class port.SecretClass
	}{
		{name: "env password", text: "DB_PASSWORD=Abc12345", want: "Abc12345", class: port.SecretPassword},
		{name: "client secret", text: "client_secret=Abcd1234efgh", want: "Abcd1234efgh", class: port.SecretAPIKey},
		{name: "aws secret access key", text: "aws_secret_access_key = " + forty, want: forty, class: port.SecretAPIKey},
		{name: "dotted property", text: "spring.datasource.password=Abc12345", want: "Abc12345", class: port.SecretPassword},
		{name: "camel case key", text: `dbPassword: "Abc12345"`, want: `"Abc12345"`, class: port.SecretPassword},
		{name: "dashed api key", text: "x-api-key: Abc12345", want: "Abc12345", class: port.SecretAPIKey},
		{name: "env access token", text: "ACCESS_TOKEN=Abc12345", want: "Abc12345", class: port.SecretToken},
		{name: "json quoted key", text: `{"password": "Abc12345"}`, want: `"Abc12345"`, class: port.SecretPassword},
		{name: "single quoted key", text: `{'token': 'Abc12345'}`, want: `'Abc12345'`, class: port.SecretToken},
		{name: "pass label", text: "pass=Abc12345", want: "Abc12345", class: port.SecretPassword},
		{name: "passphrase label", text: "passphrase: tresgatosnegros", want: "tresgatosnegros", class: port.SecretPassword},
		{name: "private key label", text: "private_key = Abc12345", want: "Abc12345", class: port.SecretPrivateKey},
		{name: "access key label", text: "access_key = Abc12345", want: "Abc12345", class: port.SecretAPIKey},
		{name: "credencial label", text: "credencial = Abc12345", want: "Abc12345", class: port.SecretPassword},
		{name: "credential label", text: "credential: Abc12345", want: "Abc12345", class: port.SecretPassword},
		{name: "spanish accented label quoted", text: `contraseña = "mi clave larga"`, want: `"mi clave larga"`, class: port.SecretPassword},
		{name: "spanish label without enye", text: "contrasena: hunterdos", want: "hunterdos", class: port.SecretPassword},
		{name: "letters only with equals", text: "password=correcthorsebattery", want: "correcthorsebattery", class: port.SecretPassword},
		{name: "letters only lone word with colon", text: "password: hunterdos", want: "hunterdos", class: port.SecretPassword},
		{name: "non ascii value", text: "password=ñandú2026x", want: "ñandú2026x", class: port.SecretPassword},
		{name: "leading symbol value", text: "password=!Abc12345", want: "!Abc12345", class: port.SecretPassword},
		{name: "value with symbols in the middle", text: "password=aB3!cD4#eF5?", want: "aB3!cD4#eF5?", class: port.SecretPassword},
		{name: "spanish prose", text: "la contraseña es Verano2026!", want: "Verano2026!", class: port.SecretPassword},
		{name: "english prose", text: "the password is Summer2026!", want: "Summer2026!", class: port.SecretPassword},
		{name: "authorization basic", text: "Authorization: Basic " + fakeBase64Credential(), want: fakeBase64Credential(), class: port.SecretToken},
		{name: "curl user", text: "curl -u user:Abc12345 https://example.com", want: "user:Abc12345", class: port.SecretConnectionString},
		{name: "pgp private key block", text: "clave\n" + pgp + "\nfin", want: pgp, class: port.SecretPrivateKey},
		{name: "short password four chars", text: "password=abcd", want: "abcd", class: port.SecretPassword},
		{name: "short password four digits", text: "password=1234", want: "1234", class: port.SecretPassword},
		{name: "cut pem hides the tail", text: "antes\n" + cutPEM, want: cutPEM, class: port.SecretPrivateKey},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			matches := detector.Find(tc.text)
			if len(matches) != 1 {
				t.Fatalf("Find(%q) = %+v, want one match", tc.text, matches)
			}
			assertMatch(t, tc.text, matches[0], tc.want, tc.class)
		})
	}
}

func TestFindKeepsTypesProseAndCodeUntouched(t *testing.T) {
	detector := secretdetect.New()
	negatives := []string{
		"la contraseña: se valida en el servidor",
		"token: string",
		"password: string",
		"password: obligatorio, mínimo 12 caracteres",
		"secret: true",
		"clave: valor",
		"clave: idempotencia única",
		"token = getToken()",
		`password = os.Getenv("DB_PASS")`,
		"la clave: usar SQLite",
		"token: JWT de 15 minutos",
		"password=${DB_PASSWORD}",
		"passwordHash: bcrypt",
		"password_min_length = 12",
		"token_type: bearer",
		"secret_name: my-app-db",
		"la contraseña es obligatoria",
		"el token es válido 15 minutos",
		"password TEXT NOT NULL",
		"password: str",
		"password = models.CharField(max_length=128)",
		"password = ",
		"token_count: 100",
		"keyboard: es_ES",
		"monkey = 3",
		"password_hash: $2b$10$abc",
		"the password is required",
		"la contraseña es opcional",
		"Basic auth is required",
		"secret: \"\"",
		fakeBase64Credential(),
	}
	for _, text := range negatives {
		if matches := detector.Find(text); len(matches) != 0 {
			t.Errorf("Find(%q) = %+v, want no matches", text, matches)
		}
	}
}

func TestFindCoversLabelledValuesOfAnyLength(t *testing.T) {
	detector := secretdetect.New()
	for _, size := range []int{700, 5000, 100000} {
		t.Run(fmt.Sprintf("password_%d", size), func(t *testing.T) {
			value := strings.Repeat("Ab3!", size/4) + "Fin9!"
			text := "password=" + value + " tail"
			matches := detector.Find(text)
			if len(matches) != 1 {
				t.Fatalf("Find returned %d matches, want 1", len(matches))
			}
			assertMatch(t, text, matches[0], value, port.SecretPassword)
		})
		t.Run(fmt.Sprintf("token_%d", size), func(t *testing.T) {
			value := strings.Repeat("aB3", size/3) + "Z9"
			text := "token=" + value
			matches := detector.Find(text)
			if len(matches) != 1 {
				t.Fatalf("Find returned %d matches, want 1", len(matches))
			}
			assertMatch(t, text, matches[0], value, port.SecretToken)
		})
	}
}

func TestFindCoversLongLabelEndingInKnownLabel(t *testing.T) {
	detector := secretdetect.New()
	label := strings.Repeat("x", 300) + "password"
	text := label + "=Abc12345"
	matches := detector.Find(text)
	if len(matches) != 1 {
		t.Fatalf("Find returned %d matches, want 1", len(matches))
	}
	assertMatch(t, text, matches[0], "Abc12345", port.SecretPassword)
}

func TestFindDetectsClosingRoundFormats(t *testing.T) {
	detector := secretdetect.New()
	npmToken := "npm" + "_" + strings.Repeat("aB3", 12)
	pypiToken := "pypi" + "-" + strings.Repeat("Ab3", 8)
	hfToken := "hf" + "_" + strings.Repeat("aB3", 8)
	anthropicKey := "sk" + "-" + "ant" + "-" + strings.Repeat("Ab3", 8)
	ageKey := "AGE" + "-" + "SECRET" + "-" + "KEY" + "-" + "1" + strings.Repeat("Q7Z", 8)
	googleOAuth := "ya29" + "." + strings.Repeat("Ab3", 10)
	databaseURL := "redis" + "://" + ":" + "Abc12345" + "@" + "host" + ":" + "6379"
	cases := []struct {
		name  string
		text  string
		want  string
		class port.SecretClass
	}{
		{name: "pgpassword env", text: "PGPASSWORD=Abc12345 psql", want: "Abc12345", class: port.SecretPassword},
		{name: "mysql pwd env", text: "MYSQL_PWD=Abc12345 mysql", want: "Abc12345", class: port.SecretPassword},
		{name: "walrus operator", text: `password := "Abc12345"`, want: `"Abc12345"`, class: port.SecretPassword},
		{name: "arrow operator", text: `password => 'Abc12345'`, want: `'Abc12345'`, class: port.SecretPassword},
		{name: "option with space", text: "--password Abc12345", want: "Abc12345", class: port.SecretPassword},
		{name: "token option", text: "--token Abc123def456", want: "Abc123def456", class: port.SecretToken},
		{name: "mysql attached password", text: "mysql -u root -pAbc12345", want: "Abc12345", class: port.SecretPassword},
		{name: "trailing hash comment", text: "password: hunterdos # la de pruebas", want: "hunterdos", class: port.SecretPassword},
		{name: "trailing slash comment", text: "password: hunterdos // la de pruebas", want: "hunterdos", class: port.SecretPassword},
		{name: "value on next indented line", text: "config:\n  password:\n    Abc12345\n  other: 1", want: "Abc12345", class: port.SecretPassword},
		{name: "xml element", text: "<password>Abc12345</password>", want: "Abc12345", class: port.SecretPassword},
		{name: "attribute", text: `login(password="Abc12345")`, want: `"Abc12345"`, class: port.SecretPassword},
		{name: "markdown table cell", text: "| password | Abc12345 |", want: "Abc12345", class: port.SecretPassword},
		{name: "prose with words between", text: "La clave de la base de datos es Verano2026!", want: "Verano2026!", class: port.SecretPassword},
		{name: "redis empty user", text: databaseURL, want: databaseURL, class: port.SecretConnectionString},
		{name: "npm prefix", text: "token " + npmToken, want: npmToken, class: port.SecretToken},
		{name: "pypi prefix", text: "token " + pypiToken, want: pypiToken, class: port.SecretToken},
		{name: "hf prefix", text: "token " + hfToken, want: hfToken, class: port.SecretToken},
		{name: "anthropic prefix", text: anthropicKey, want: anthropicKey, class: port.SecretAPIKey},
		{name: "age secret key", text: ageKey, want: ageKey, class: port.SecretPrivateKey},
		{name: "google oauth token", text: googleOAuth, want: googleOAuth, class: port.SecretToken},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			matches := detector.Find(tc.text)
			if len(matches) != 1 {
				t.Fatalf("Find(%q) = %+v, want one match", tc.text, matches)
			}
			assertMatch(t, tc.text, matches[0], tc.want, tc.class)
		})
	}
}

func TestFindRoundsFalsePositives(t *testing.T) {
	detector := secretdetect.New()
	negatives := []string{
		"key: user_id_2",
		"idempotency_key=status-2026-12-28",
		"password = form.password1",
		"password = user.password2",
		`password = config.database.password`,
		"key = Abc12345",
		"key: Abc12345",
		"commit 852864c resuelve la clave de T24",
		"la clave es usar UUIDv7",
		"El token es validado por JWT RS256",
		"primary key: id",
		"password reset en 2026",
		"password: ver sección 14",
		"api_key: obligatorio desde v2",
		"mysql -u root -p",
		`password=""`,
		"if password == user.password2 {",
		"password != other1234",
		"pass=true",
		"la contraseña es validada con argon2id",
		"| password | string |",
		"| password | valor |",
		"<password></password>",
		"password:\n Abc12345",
	}
	for _, text := range negatives {
		if matches := detector.Find(text); len(matches) != 0 {
			t.Errorf("Find(%q) = %+v, want no matches", text, matches)
		}
	}
}

func TestFindDetectsDottedValueWithDigitFirstPart(t *testing.T) {
	detector := secretdetect.New()
	text := "password: Abc.12345"
	matches := detector.Find(text)
	if len(matches) != 1 {
		t.Fatalf("Find(%q) = %+v, want one match", text, matches)
	}
	assertMatch(t, text, matches[0], "Abc.12345", port.SecretPassword)
}

func TestFindReviewDefects(t *testing.T) {
	d := secretdetect.New()
	want := []struct {
		name  string
		text  string
		match string
		class port.SecretClass
	}{
		{"quote inside password", "password=Abc123'xyz789", "Abc123'xyz789", port.SecretPassword},
		{"pipe inside password", "password=ab|cdef123", "ab|cdef123", port.SecretPassword},
		{"single quoted assignment", "'password=Abc12345'", "Abc12345", port.SecretPassword},
		{"double quoted assignment", `"PASSWORD=Abc12345"`, "Abc12345", port.SecretPassword},
		{"code span assignment", "`password=Abc12345`", "Abc12345", port.SecretPassword},
		{"after rejected token", "a=1&token=${TOKEN}&password=correcthorsebattery", "correcthorsebattery", port.SecretPassword},
		{"after placeholder", "api_key=${API_KEY}&password=Abc12345", "Abc12345", port.SecretPassword},
		{"url dollar password", "postgres://app:Pa$$w0rd@host/db", "postgres://app:Pa$$w0rd@host/db", port.SecretConnectionString},
		{"mysql attached p", "mysql -u root -pAbc12345", "Abc12345", port.SecretPassword},
		{"sshpass attached p", "sshpass -pAbc12345 ssh host", "Abc12345", port.SecretPassword},
	}
	for _, tc := range want {
		t.Run(tc.name, func(t *testing.T) {
			matches := d.Find(tc.text)
			if len(matches) != 1 {
				t.Fatalf("Find(%q) = %+v, want one match", tc.text, matches)
			}
			assertMatch(t, tc.text, matches[0], tc.match, tc.class)
		})
	}
	untouched := []string{
		"find . -print0",
		"ls -l /tmp/p1",
		"task-core-save-and-trace-2026",
		"xsk-proj-Ab3dEf6hIj9kLm2nOp5qRs8t",
		"xAKIAQ7W2E9R4T6Y8U1I3",
		"xhf_aB3aB3aB3aB3aB3aB3aB3aB3",
		"xnpm_aB3aB3aB3aB3aB3aB3aB3aB3aB3aB3aB3aB3",
		"xya29.Ab3Ab3Ab3Ab3Ab3Ab3Ab3Ab3Ab3Ab3",
		"xeyJaB3aB3aB3aB3.cD4cD4cD4cD4cD4.eF5eF5eF5eF5eF5",
		"https://user:${PASS}@example.com/path",
		"https://user:<PASS>@example.com/path",
		"https://user:{{PASS}}@example.com/path",
		"https://user:[secret:password]@example.com/path",
	}
	for _, text := range untouched {
		if matches := d.Find(text); len(matches) != 0 {
			t.Errorf("Find(%q) = %+v, want no matches", text, matches)
		}
	}
}

func TestFindRuleFixes(t *testing.T) {
	d := secretdetect.New()
	positives := []struct {
		name  string
		text  string
		match string
		class port.SecretClass
	}{
		{"json string value keeps tail", `{"cmd":"password=Abc12345","other":1}`, "Abc12345", port.SecretPassword},
		{"code span keeps closing backtick", "`password=Abc12345`.", "Abc12345", port.SecretPassword},
		{"pipe cell keeps other cells", "|password=Abc12345|other|", "Abc12345", port.SecretPassword},
		{"sentence in quotes keeps tail", `"run with password=Abc12345 now"`, "Abc12345", port.SecretPassword},
		{"apostrophe inside value", "password=Abc123'xyz789", "Abc123'xyz789", port.SecretPassword},
		{"pipe inside value", "password=ab|cdef123", "ab|cdef123", port.SecretPassword},
		{"query string keeps next", "a=1&password=Abc12345&next=ok", "Abc12345", port.SecretPassword},
		{"query semicolon keeps next", "a=1&password=Abc12345;next=ok", "Abc12345", port.SecretPassword},
		{"not a query hides the ampersand run", "password=Abc12345&next=ok", "Abc12345&next=ok", port.SecretPassword},
		{"apostrophe in word does not open", "don't password=Abc12345", "Abc12345", port.SecretPassword},
		{"french apostrophe does not open", "l'eau password=Abc12345", "Abc12345", port.SecretPassword},
		{"url dollar password", "postgres://user:$ecret99@host/db", "postgres://user:$ecret99@host/db", port.SecretConnectionString},
		{"path to mysql", "/usr/bin/mysql -u root -pAbc12345", "Abc12345", port.SecretPassword},
		{"docker exec mysql", "docker exec db mysql -pAbc12345", "Abc12345", port.SecretPassword},
		{"assignment before mysql", "FOO=1 mysql -pAbc12345", "Abc12345", port.SecretPassword},
		{"prose before mysql", "Run mysql -u root -pAbc12345", "Abc12345", port.SecretPassword},
		{"mariadb-dump", "mariadb-dump -pAbc12345", "Abc12345", port.SecretPassword},
		{"mysqlimport", "mysqlimport -pAbc12345", "Abc12345", port.SecretPassword},
		{"mysqlshow", "mysqlshow -pAbc12345", "Abc12345", port.SecretPassword},
		{"separator inside quotes", `mysql -e "select 1; select 2" -pAbc12345`, "Abc12345", port.SecretPassword},
		{"escape newline before prefix", `log\nsk-proj-Ab3dEf6hIj9kLm2nOp5qRs8t`, "sk-proj-Ab3dEf6hIj9kLm2nOp5qRs8t", port.SecretAPIKey},
		{"escape tab before token", `log\tghp_` + strings.Repeat("a1B2", 9), "ghp_" + strings.Repeat("a1B2", 9), port.SecretToken},
		{"escape quote before key", `\"AKIAQ7W2E9R4T6Y8U1I3`, "AKIAQ7W2E9R4T6Y8U1I3", port.SecretAPIKey},
		{"escape unicode before key", `\u0020sk-proj-Ab3dEf6hIj9kLm2nOp5qRs8t`, "sk-proj-Ab3dEf6hIj9kLm2nOp5qRs8t", port.SecretAPIKey},
		{"escaped json", `{\"password\":\"Abc12345\"}`, "Abc12345", port.SecretPassword},
		{"escaped json with tail", `{\"password\":\"Abc12345\",\"other\":1}`, "Abc12345", port.SecretPassword},
	}
	for _, tc := range positives {
		t.Run(tc.name, func(t *testing.T) {
			matches := d.Find(tc.text)
			if len(matches) != 1 {
				t.Fatalf("Find(%q) = %+v, want one match", tc.text, matches)
			}
			assertMatch(t, tc.text, matches[0], tc.match, tc.class)
		})
	}
	untouched := []string{
		"postgres://user:$PASS@host/db",
		"postgres://user:${PASS}@host/db",
		"postgres://user:{name}@host/db",
		"postgres://user:{{PASS}}@host/db",
		"postgres://user:[name]@host/db",
		"postgres://user:<PASS>@host/db",
		"postgres://user:%PASS%@host/db",
		"postgres://user:[secret:password]@host/db",
		"find . -print0",
		"ls -pAbc12345",
		"task-core-save-and-trace-2026",
	}
	for _, text := range untouched {
		if matches := d.Find(text); len(matches) != 0 {
			t.Errorf("Find(%q) = %+v, want no matches", text, matches)
		}
	}
}

type wrapSpec struct{ name, before, after string }

func propertyWrappers() []wrapSpec {
	return []wrapSpec{
		{"plain", "", ""},
		{"double quote", `"`, `"`},
		{"single quote", `'`, `'`},
		{"backtick", "`", "`"},
		{"parens", "(", ")"},
		{"pipe cell", "|", "|"},
		{"json string", `{"value":"`, `"}`},
		{"escaped json", `{\"msg\":\"`, `\"}`},
		{"sentence period", "For example ", "."},
		{"markdown cell", "| ", " |"},
		{"xml", "<x>", "</x>"},
	}
}

var propertyPositives = []struct{ text, want string }{
	{"sk" + "-" + "proj" + "-" + "Ab3dEf6hIj9kLm2nOp5qRs8t", "Ab3dEf6hIj9kLm2nOp5qRs8t"},
	{"AKIA" + "Q7W2E9R4T6Y8U1I3", "Q7W2E9R4T6Y8U1I3"},
	{"password=Abc12345", "Abc12345"},
	{"password: hunterdos", "hunterdos"},
	{"clave: hunter2pw", "hunter2pw"},
	{"token=abc123def456", "abc123def456"},
	{"secret: s3cr3tValue", "s3cr3tValue"},
	{"api_key = sk-proj-Ab3dEf6hIj9kLm2nOp5qRs8t", "Ab3dEf6hIj9kLm2nOp5qRs8t"},
	{"postgres" + "://" + "app_user" + ":" + "hunter2pw" + "@db.example.internal:5432/app", "hunter2pw"},
	{"la contraseña es Verano2026!", "Verano2026!"},
	{"mysql -u root -pAbc12345", "Abc12345"},
	{"| password | Abc12345 |", "Abc12345"},
	{"<password>Abc12345</password>", "Abc12345"},
	{"Authorization: Basic QWxhZGRpbjpvcGVuIHNlc2FtZQ==", "QWxhZGRpbjpvcGVuIHNlc2FtZQ=="},
	{"aws_secret_access_key = " + strings.Repeat("A1b2", 10), "A1b2A1b2A1b2A1b2A1b2A1b2A1b2A1b2A1b2A1b2"},
}

var propertyNegatives = []string{
	"156de72",
	"validarToken(req)",
	"passwordHash := sha256.Sum256(data)",
	"la contraseña se valida en el servidor",
	"the token expires after one hour",
	"go version go1.27.5 linux/amd64",
	"https://example.com/docs/secret-management",
	"password=<TU_CLAVE>",
	"api_key=${API_KEY}",
	"secret: <YOUR_SECRET>",
	"[secret:token]",
	"password = required",
	"token: none",
	"clave: null",
	"timeout=30; retries=3",
	"la contraseña: se valida en el servidor",
	"token: string",
	"password: string",
	"secret: true",
	"clave: idempotencia única",
	"token = getToken()",
	"la clave: usar SQLite",
	"token: JWT de 15 minutos",
	"passwordHash: bcrypt",
	"password_min_length = 12",
	"token_type: bearer",
	"secret_name: my-app-db",
	"password TEXT NOT NULL",
	"password: str",
	"password = models.CharField(max_length=128)",
	"key: user_id_2",
	"idempotency_key=status-2026-12-28",
	"password = form.password1",
	"primary key: id",
	"password reset en 2026",
	"if password == user.password2 {",
	"password != other1234",
	"pass=true",
	"la contraseña es validada con argon2id",
	"find . -print0",
	"task-core-save-and-trace-2026",
	"https://user:${PASS}@example.com/path",
}

// TestFindContextProperty wraps every earlier positive and negative in the
// contexts the filter meets in real memories and checks that a positive stays
// hidden with no piece of the value left, a negative stays unchanged and the
// wrapper survives intact.
func TestFindContextProperty(t *testing.T) {
	d := secretdetect.New()
	for _, w := range propertyWrappers() {
		for _, p := range propertyPositives {
			text := w.before + p.text + w.after
			out := maskForProperty(text, d.Find(text))
			if strings.Contains(out, p.want) {
				t.Errorf("%s: value %q survived in %q -> %q", w.name, p.want, text, out)
			}
			if !strings.HasPrefix(out, w.before) || !strings.HasSuffix(out, w.after) {
				t.Errorf("%s: wrapper lost for %q: %q -> %q", w.name, p.text, text, out)
			}
		}
		for _, n := range propertyNegatives {
			text := w.before + n + w.after
			if matches := d.Find(text); len(matches) != 0 {
				t.Errorf("%s: negative %q reported in %q: %+v", w.name, n, text, matches)
			}
		}
	}
}

func maskForProperty(text string, matches []port.SecretMatch) string {
	var out strings.Builder
	cursor := 0
	for _, m := range matches {
		out.WriteString(text[cursor:m.Start])
		out.WriteString("[secret:" + string(m.Class) + "]")
		cursor = m.End
	}
	out.WriteString(text[cursor:])
	return out.String()
}

// TestFindHidesLabelledValuesOnDoubt is the policy the user confirmed on
// 2026-12-29: after a credential label with an assignment the value is hidden
// unless it is in a short closed list of innocent shapes.
func TestFindHidesLabelledValuesOnDoubt(t *testing.T) {
	d := secretdetect.New()
	cases := []struct {
		name  string
		text  string
		want  string
		class port.SecretClass
	}{
		{"apikey without separator", "apikey=Abc12345def", "Abc12345def", port.SecretAPIKey},
		{"uppercase apikey", "APIKEY=Abc12345def", "Abc12345def", port.SecretAPIKey},
		{"clientsecret without separator", "clientsecret=Abc12345def", "Abc12345def", port.SecretAPIKey},
		{"account key", "AccountKey=Abc12345def;EndpointSuffix=x", "Abc12345def", port.SecretAPIKey},
		{"shared access key", "SharedAccessKey=Abc12345def", "Abc12345def", port.SecretAPIKey},
		{"accesskey", "accesskey=Abc12345def", "Abc12345def", port.SecretAPIKey},
		{"secretkey", "secretkey=Abc12345def", "Abc12345def", port.SecretAPIKey},
		{"accesstoken", "accesstoken=Abc12345def", "Abc12345def", port.SecretToken},
		{"authtoken", "authtoken=Abc12345def", "Abc12345def", port.SecretToken},
		{"password with brackets", `password="Xk9(mQ2)zLp"`, `"Xk9(mQ2)zLp"`, port.SecretPassword},
		{"db password with brackets", "DB_PASSWORD=aB3[x9Qz7", "aB3[x9Qz7", port.SecretPassword},
		{"password with parens inside", "password=Abc(123)45", "Abc(123)45", port.SecretPassword},
		{"english prose quoted", "the password is 'Summer2026!'", "'Summer2026!'", port.SecretPassword},
		{"spanish prose quoted", `la contraseña es "Verano2026!"`, `"Verano2026!"`, port.SecretPassword},
		{"curl double quoted user", `curl -u "ana:Abc12345" https://x.y`, "ana:Abc12345", port.SecretConnectionString},
		{"curl single quoted user", `curl -u 'ana:Abc12345' https://x.y`, "ana:Abc12345", port.SecretConnectionString},
		{"mysql single quoted attached p", "mysql -u root -p'Abc12345!'", "Abc12345!", port.SecretPassword},
		{"mysql double quoted attached p", `mysql -u root -p"Abc12345!"`, "Abc12345!", port.SecretPassword},
		{"letters only password", "password=abc", "abc", port.SecretPassword},
		{"letters only token", "token=abcdef", "abcdef", port.SecretToken},
		{"one character password", "password=x", "x", port.SecretPassword},
		{"one character quoted", `password="x"`, `"x"`, port.SecretPassword},
		{"value with braces", "password={Abc12345}", "{Abc12345}", port.SecretPassword},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			matches := d.Find(tc.text)
			if len(matches) != 1 {
				t.Fatalf("Find(%q) = %+v, want one match", tc.text, matches)
			}
			assertMatch(t, tc.text, matches[0], tc.want, tc.class)
		})
	}
}

// TestFindLabelEndings covers rule 1: a label counts by its normalised ending,
// English and Spanish, singular and plural.
func TestFindLabelEndings(t *testing.T) {
	d := secretdetect.New()
	counts := []string{
		"apikey=Abc12345", "APIKEY=Abc12345", "accesskey=Abc12345",
		"secretkey=Abc12345", "clientsecret=Abc12345", "accesstoken=Abc12345",
		"authtoken=Abc12345", "AccountKey=Abc12345", "SharedAccessKey=Abc12345",
		"password=Abc12345", "passwords=Abc12345", "contraseñas=Abc12345",
		"tokens=Abc12345", "secrets=Abc12345", "client.secret=Abc12345",
		"client-secret=Abc12345", "clientSecret=Abc12345", "dbPassword=Abc12345",
	}
	for _, text := range counts {
		if len(d.Find(text)) == 0 {
			t.Errorf("Find(%q) found nothing, want the value hidden", text)
		}
	}
	untouched := []string{
		"key=Abc12345", "idempotency_key=Abc12345", "primary_key=Abc12345",
		"topic_key=Abc12345", "foreign_key=Abc12345", "cache_key=Abc12345",
		"public_key=Abc12345", "password_min_length=12", "token_type=bearer",
		"key: user_id_2",
	}
	for _, text := range untouched {
		if matches := d.Find(text); len(matches) != 0 {
			t.Errorf("Find(%q) = %+v, want none", text, matches)
		}
	}
}

// TestFindClaveRule covers rule 6: the ambiguous Spanish label `clave` hides
// only with `=`, a quoted value, or a value with a digit or a symbol.
func TestFindClaveRule(t *testing.T) {
	d := secretdetect.New()
	hides := []struct{ text, want string }{
		{"clave=Abc12345", "Abc12345"},
		{"clave: 'hunterdos'", "'hunterdos'"},
		{`clave: "hunterdos"`, `"hunterdos"`},
		{"clave: hunter2pw", "hunter2pw"},
		{"clave: T4", "T4"},
	}
	for _, tc := range hides {
		matches := d.Find(tc.text)
		if len(matches) != 1 {
			t.Errorf("Find(%q) = %+v, want one match", tc.text, matches)
			continue
		}
		assertMatch(t, tc.text, matches[0], tc.want, port.SecretPassword)
	}
	untouched := []string{"clave: idempotencia única", "clave: hunterdos"}
	for _, text := range untouched {
		if matches := d.Find(text); len(matches) != 0 {
			t.Errorf("Find(%q) = %+v, want none", text, matches)
		}
	}
}

// TestFindMixedProseHidesFirstWord covers rule 2: after a label assignment a
// mixed case hides the first word when it is not a function or documentation
// word.
func TestFindMixedProseHidesFirstWord(t *testing.T) {
	d := secretdetect.New()
	matches := d.Find("password: hunterdos la de pruebas")
	if len(matches) != 1 {
		t.Fatalf("Find returned %+v, want one match", matches)
	}
	assertMatch(t, "password: hunterdos la de pruebas", matches[0], "hunterdos", port.SecretPassword)
	if got := d.Find("password: la de pruebas"); len(got) != 0 {
		t.Errorf("Find left %+v, want none", got)
	}
}

// TestFindProseRules covers rule 3.
func TestFindProseRules(t *testing.T) {
	d := secretdetect.New()
	hides := []struct {
		text, want string
		class      port.SecretClass
	}{
		{"token: usar Xk9", "Xk9", port.SecretToken},
		{"the password is Abc12345", "Abc12345", port.SecretPassword},
		{"the password is 'Summer2026!'", "'Summer2026!'", port.SecretPassword},
		{`la contraseña es "Verano2026!"`, `"Verano2026!"`, port.SecretPassword},
		{"la contraseña es Verano2026!", "Verano2026!", port.SecretPassword},
	}
	for _, tc := range hides {
		matches := d.Find(tc.text)
		if len(matches) != 1 {
			t.Errorf("Find(%q) = %+v, want one match", tc.text, matches)
			continue
		}
		assertMatch(t, tc.text, matches[0], tc.want, tc.class)
	}
	untouched := []string{
		"la contraseña es obligatoria",
		"la clave es usar UUIDv7",
		"la contraseña es validada con argon2id",
		"the password is required",
		"el token es válido 15 minutos",
	}
	for _, text := range untouched {
		if matches := d.Find(text); len(matches) != 0 {
			t.Errorf("Find(%q) = %+v, want none", text, matches)
		}
	}
}

// TestFindQuotedLiteralIsNeverCode covers the quoted-literal rule.
func TestFindQuotedLiteralIsNeverCode(t *testing.T) {
	d := secretdetect.New()
	hides := []struct{ text, want string }{
		{`password="getToken()"`, `"getToken()"`},
		{`password="os.Getenv(\"X\")"`, `"os.Getenv(\"X\")"`},
		{"password='form.password1'", "'form.password1'"},
		{`password="[Abc12345]"`, `"[Abc12345]"`},
		{`password="Abc{123}45"`, `"Abc{123}45"`},
	}
	for _, tc := range hides {
		matches := d.Find(tc.text)
		if len(matches) != 1 {
			t.Errorf("Find(%q) = %+v, want one match", tc.text, matches)
			continue
		}
		assertMatch(t, tc.text, matches[0], tc.want, port.SecretPassword)
	}
}

// TestFindClosedListLeftAlone covers the closed list of innocent shapes.
func TestFindClosedListLeftAlone(t *testing.T) {
	d := secretdetect.New()
	untouched := []string{
		"password=",
		`password=""`,
		"password=CHANGEME",
		"password=<TU_CLAVE>",
		"api_key=${API_KEY}",
		"token={{TOKEN}}",
		"password=true",
		"password=false",
		"password=null",
		"password=none",
		"password=nil",
		"password=string",
		"password=VARCHAR(255)",
		"password=TEXT NOT NULL",
		"password=UUID",
		"token=getToken()",
		"password = os.Getenv(\"DB_PASS\")",
		"password = form.password1",
		"password = models.CharField(max_length=128)",
		"password = config.database.password",
		"password: obligatorio, mínimo 12 caracteres",
		"la contraseña: se valida en el servidor",
		"token: JWT de 15 minutos",
		"password reset en 2026",
		"api_key: obligatorio desde v2",
		"pass=true",
		"password = required",
		"token: none",
		"clave: null",
	}
	for _, text := range untouched {
		if matches := d.Find(text); len(matches) != 0 {
			t.Errorf("Find(%q) = %+v, want none", text, matches)
		}
	}
}

// TestFindGeneratedContextProperty generates a label, an operator, a quote
// style and a varied value and checks that no fragment of four characters of
// the value survives and the surrounding text is kept.
func TestFindGeneratedContextProperty(t *testing.T) {
	d := secretdetect.New()
	labels := []string{
		"password", "DB_PASSWORD", "dbPassword", "contraseña", "token",
		"ACCESS_TOKEN", "api_key", "apikey", "client_secret", "AccountKey",
		"secret", "passphrase",
	}
	operators := []string{"=", ":", ":=", "=>"}
	quotes := []string{"", `"`, "'"}
	alphabets := []string{
		"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
		"0123456789",
		"!@#$%^&*()-_=+[]{};,.?/|<>~",
		"abcdefghijklmnopqrstuvwxyz0123456789()[]{}",
		"áéíóúñçüÁÉÍÓÚÑ€日本語",
	}
	// A fixed seed keeps the generated table reproducible.
	seed := uint64(0x9E3779B97F4A7C15)
	next := func(n int) int {
		seed ^= seed << 13
		seed ^= seed >> 7
		seed ^= seed << 17
		return int(seed % uint64(n))
	}
	// Markdown contexts the filter meets in memories: emphasis or a code span
	// around the label, with the separator inside or outside the emphasis, a
	// list or heading marker, and a table cell whose value is a code span.
	markdownLabels := []func(string, string) string{
		func(l, op string) string { return "**" + l + op + "**" },
		func(l, op string) string { return "**" + l + "**" + op },
		func(l, op string) string { return "__" + l + "__" + op },
		func(l, op string) string { return "_" + l + "_" + op },
		func(l, op string) string { return "`" + l + "`" + op },
		func(l, op string) string { return "- **" + l + "**" + op },
		func(l, op string) string { return "> " + l + op },
		func(l, op string) string { return "### " + l + op },
	}
	markdownValues := []func(string) string{
		func(v string) string { return "`" + v + "`" },
		func(v string) string { return "**" + v + "**" },
	}
	// Enclosing parentheses with a value that holds parentheses, XML and
	// option labels, for each generated label including `contraseña`.
	enclosing := []func(label, op, quote, v string) string{
		func(l, op, q, v string) string { return "(" + l + op + q + v + q + ")" },
		func(l, op, q, v string) string { return "(x " + l + op + q + v + q + " ) y" },
		func(l, op, q, v string) string { return "<" + l + ">" + v + "</" + l + ">" },
		func(l, op, q, v string) string { return "--" + l + " " + v },
		func(l, op, q, v string) string { return "--" + l + "=" + v },
	}
	checked := 0
	for i := 0; i < 2000 && checked < 600; i++ {
		label := labels[next(len(labels))]
		op := operators[next(len(operators))]
		quote := quotes[next(len(quotes))]
		alphabet := []rune(alphabets[next(len(alphabets))])
		size := 1 + next(200)
		var value strings.Builder
		for j := 0; j < size; j++ {
			value.WriteRune(alphabet[next(len(alphabet))])
		}
		inner := value.String()
		// Only the shapes the closed list leaves alone are skipped: a quote
		// that opens a quoted span, a placeholder, a code expression or a
		// documentation word. Everything else must be hidden whole.
		if startsQuote(inner) || isInnocentValue(inner, quote != "") {
			continue
		}
		checked++
		contexts := []string{"antes " + label + op + quote + inner + quote + " después"}
		for _, wrapLabel := range markdownLabels {
			contexts = append(contexts, "antes "+wrapLabel(label, op)+" "+quote+inner+quote+" después")
		}
		for _, wrapValue := range markdownValues {
			contexts = append(contexts, "antes "+label+op+" "+wrapValue(inner)+" después")
		}
		contexts = append(contexts, "| "+label+" | `"+inner+"` |",
			"antes const "+label+": string = "+quote+inner+quote+" después",
			"antes os.environ[\""+label+"\"] = "+quote+inner+quote+" después",
			"antes the users' db "+label+op+quote+inner+quote+" después",
			"antes sep := \"\\\\\"; "+label+" := "+quote+inner+quote+" después")
		for i, wrap := range enclosing {
			if i == 2 && (strings.ContainsAny(inner, " \t\n\r<")) {
				continue
			}
			contexts = append(contexts, wrap(label, op, quote, inner))
		}
		// Passphrases with spaces in every delimited context: quotes, code
		// spans with and without emphasis, XML, JSON, escaped JSON and an
		// option with quotes, for every label, every few generated cases.
		if checked%8 == 0 {
			pass := "tres gatos 9 negros"
			contexts = append(contexts,
				"antes "+label+" = \""+pass+"\" después",
				"antes "+label+" = `"+pass+"` después",
				"antes **"+label+"**: `"+pass+"` después",
				"antes __"+label+"__: `"+pass+"` después",
				"antes <"+label+">"+pass+"</"+label+"> después",
				"antes {\""+label+"\": \""+pass+"\"} después",
				"antes {\\\""+label+"\\\": \\\""+pass+"\\\"} después",
				"antes --"+label+" \""+pass+"\" después",
				"| "+label+" | `"+pass+"` |",
			)
		}
		for _, text := range contexts {
			out := maskForProperty(text, d.Find(text))
			switch {
			case strings.HasPrefix(text, "| "):
				if !strings.HasPrefix(out, "| ") || !strings.HasSuffix(out, " |") {
					t.Fatalf("%q -> %q lost the table", text, out)
				}
			case strings.HasPrefix(text, "("):
				if !strings.HasPrefix(out, "(") || !strings.Contains(out, ")") {
					t.Fatalf("%q -> %q lost the enclosing parentheses", text, out)
				}
			case strings.HasPrefix(text, "<"):
				if !strings.HasPrefix(out, "<") || !strings.HasSuffix(out, ">") {
					t.Fatalf("%q -> %q lost the XML element", text, out)
				}
			case strings.HasPrefix(text, "--"):
				if !strings.HasPrefix(out, "--") {
					t.Fatalf("%q -> %q lost the option", text, out)
				}
			default:
				if !strings.HasPrefix(out, "antes ") || !strings.HasSuffix(out, " después") {
					t.Fatalf("%q -> %q lost the surrounding text", text, out)
				}
			}
			runes := []rune(inner)
			for start := 0; start+4 <= len(runes); start++ {
				frag := string(runes[start : start+4])
				if strings.Contains(out, frag) {
					t.Fatalf("%q -> %q kept the fragment %q", text, out, frag)
				}
			}
		}
	}
	if checked < 600 {
		t.Fatalf("only %d generated values were checked", checked)
	}
}

func startsQuote(s string) bool {
	return s != "" && (s[0] == '"' || s[0] == '\'' || s[0] == '`')
}

// isInnocentValue mirrors the closed list of shapes the policy leaves alone:
// a whole placeholder, a documentation word or boolean, or an unquoted code
// expression.
func isInnocentValue(s string, quoted bool) bool {
	lower := strings.ToLower(s)
	for _, word := range []string{
		"true", "false", "null", "none", "nil", "string", "str", "text", "int",
		"integer", "bool", "boolean", "float", "number", "bytes", "varchar",
		"char", "uuid", "json", "object", "array", "any", "unknown", "required",
		"obligatorio", "changeme", "placeholder", "example", "sample",
	} {
		if lower == word {
			return true
		}
	}
	for _, pair := range [][2]string{{"${", "}"}, {"{{", "}}"}, {"<", ">"}, {"[", "]"}, {"{", "}"}, {"%", "%"}} {
		if strings.HasPrefix(s, pair[0]) && strings.HasSuffix(s, pair[1]) && len(s) > len(pair[0])+len(pair[1])-1 {
			return true
		}
	}
	if strings.HasPrefix(s, "$") {
		rest := s[1:]
		ok := rest != ""
		for _, r := range rest {
			if !(r >= 'A' && r <= 'Z') && r != '_' && !(r >= '0' && r <= '9') {
				ok = false
				break
			}
		}
		if ok {
			return true
		}
	}
	if quoted {
		return false
	}
	if strings.ContainsAny(s, "()[]{}") || strings.HasPrefix(s, "@") {
		return true
	}
	// A dotted chain of identifiers such as form.password1 is member access.
	if strings.Contains(s, ".") {
		all := true
		for _, part := range strings.Split(s, ".") {
			if part == "" || !(part[0] >= 'A' && part[0] <= 'Z' || part[0] >= 'a' && part[0] <= 'z' || part[0] == '_') {
				all = false
				break
			}
			for _, r := range part {
				if !(r >= 'A' && r <= 'Z' || r >= 'a' && r <= 'z' || r >= '0' && r <= '9' || r == '_') {
					all = false
					break
				}
			}
		}
		if all {
			return true
		}
	}
	return false
}

// TestFindLeavesCodeShapesAlone covers the shapes added to the closed list
// because memories are about code: counts after token/pass labels, a value
// that is only a credential label word, code keywords and types, a format
// verb, and `:` prose of letters-only words for ambiguous labels.
func TestFindLeavesCodeShapesAlone(t *testing.T) {
	d := secretdetect.New()
	untouched := []string{
		// 1. counts after token/tokens/pass labels only
		"max_tokens = 512",
		`"max_tokens": 4096`,
		"total_tokens=1200",
		"tokens: 850 por respuesta",
		"token: 15 minutos",
		"tests pass: 163",
		"token: 1.5k",
		"tokens: 12_000",
		"token: 99%",
		// 2. a value that is only a credential label word
		"MatchToken: token,",
		"MatchToken: token}",
		"password: password,",
		"password = password",
		"token=tokens[i]",
		"token: token)",
		"token: token;",
		"clave: token",
		// 3. code keywords and types as the first word
		"token: this",
		"password: *string",
		"password: []byte",
		"password: Optional[str]",
		"password: map[string]int",
		"{class: port.SecretPassword}",
		// 4. only a format verb
		"token: %v",
		"password=%s",
		"secret: %q",
		"token=%d",
		"password: {}",
		// 5. colon prose of letters-only words for ambiguous labels
		"csrf_token: generado por sesión",
		"credential: confirming still requires",
		"token: JWT de 15 minutos",
		"secret: valor de ejemplo",
		"clave: idempotencia única",
		"session token: 15 minutos",
		"key: user_id_2",
	}
	for _, text := range untouched {
		if matches := d.Find(text); len(matches) != 0 {
			t.Errorf("Find(%q) = %+v, want none", text, matches)
		}
	}
	// Every current positive must stay hidden.
	hides := []struct{ text, want string }{
		{"password: hunterdos la de pruebas", "hunterdos"},
		{"max_password: 512", "512"},
		{"password: 512", "512"},
		{"secret = 512", "512"},
		{"api_key: 512", "512"},
		{"token = hunterdos", "hunterdos"},
		{"password = password1", "password1"},
		{"token: x9", "x9"},
		{`token: "abc"`, `"abc"`},
		{"password: %v%v", "%v%v"},
		{"password: 1234567890", "1234567890"},
	}
	for _, tc := range hides {
		matches := d.Find(tc.text)
		if len(matches) != 1 {
			t.Errorf("Find(%q) = %+v, want one match", tc.text, matches)
			continue
		}
		assertMatch(t, tc.text, matches[0], tc.want, matches[0].Class)
	}
}

// TestFindQuotedValuesKeepHideOnDoubt checks rule 5's boundary: a quoted value
// never enters the code shapes 2 to 5.
func TestFindQuotedValuesKeepHideOnDoubt(t *testing.T) {
	d := secretdetect.New()
	for _, tc := range []struct{ text, want string }{
		{`token: "token"`, `"token"`},
		{`password: "password"`, `"password"`},
		{`token: "await"`, `"await"`},
		{`token: "%v"`, `"%v"`},
		{`token: "generado por sesión"`, `"generado por sesión"`},
	} {
		matches := d.Find(tc.text)
		if len(matches) != 1 {
			t.Errorf("Find(%q) = %+v, want one match", tc.text, matches)
			continue
		}
		assertMatch(t, tc.text, matches[0], tc.want, matches[0].Class)
	}
}

// TestFindCodeShapesCompleteWord covers rule 1 and 2 of the final review:
// trailing delimiters that close code are not part of the value when deciding
// whether it is code, and keyword and type exemptions match a complete word.
func TestFindCodeShapesCompleteWord(t *testing.T) {
	d := secretdetect.New()
	untouched := []string{
		"MatchToken: res.Project.MatchToken,",
		"MatchToken: res.Project.MatchToken},",
		"MatchToken: seen.Project.MatchToken, ProjectID: p1.ID}",
		"password: cfg.DB.Password,",
		"password=user.password;",
		"token = req.Token)",
		"password = self.value",
		"password = this.name",
		"password = await load()",
		"password = new Secret()",
		"password: range values",
		"password: func f",
		"password: *string",
		"password: *pkg.Secret",
		"password: []byte",
		"password: []pkg.Secret",
		"password: []string",
		"password: Optional[str]",
		"password: {class: port.SecretPassword}",
		`"max_tokens": 4096`,
		"secretos:**",
		"password=__",
		"password=res.Project.MatchToken,",
	}
	for _, text := range untouched {
		if matches := d.Find(text); len(matches) != 0 {
			t.Errorf("Find(%q) = %+v, want none", text, matches)
		}
	}
	hides := []struct{ text, want string }{
		{"password=self-made-9", "self-made-9"},
		{"password=this-made-9", "this-made-9"},
		{"password=range", "range"},
		{"password = await", "await"},
		{"secret = new", "new"},
		{"secret: func", "func"},
		{"password=*string9", "*string9"},
		{"password=*Foo", "*Foo"},
		{"password=[]Foo", "[]Foo"},
		{"secret={class:abc}", "{class:abc}"},
		{"password = {null: true}", "{null: true}"},
		{`token: "512"`, `"512"`},
		{`password="MatchToken: res.Project.MatchToken,"`, `"MatchToken: res.Project.MatchToken,"`},
		{"password: self", "self"},
	}
	for _, tc := range hides {
		matches := d.Find(tc.text)
		if len(matches) != 1 {
			t.Errorf("Find(%q) = %+v, want one match", tc.text, matches)
			continue
		}
		assertMatch(t, tc.text, matches[0], tc.want, matches[0].Class)
	}
}

// TestFindMarkdownCodeSpansAndEmphasis covers the Markdown shapes agents write:
// a code span is a quote whose backticks stay outside the match, emphasis
// around the label does not hide it, and only a leftover mark of at most
// three `*`, `_`, `~` or backticks stays.
func TestFindMarkdownCodeSpansAndEmphasis(t *testing.T) {
	d := secretdetect.New()
	hides := []struct{ text, want string }{
		{"password=`Abc12345`", "Abc12345"},
		{"password: `Abc12345`", "Abc12345"},
		{"contraseña: `hunterdos`", "hunterdos"},
		{"token: `abcdefgh`", "abcdefgh"},
		{"| password | `Abc12345` |", "Abc12345"},
		{"**password:** Abc12345", "Abc12345"},
		{"**Password**: Abc12345", "Abc12345"},
		{"__password__: Abc12345", "Abc12345"},
		{"_password_ = Abc12345", "Abc12345"},
		{"`password`: Abc12345", "Abc12345"},
		{"- **DB_PASSWORD** = Abc12345", "Abc12345"},
		{"> password: Abc12345", "Abc12345"},
		{"### password: Abc12345", "Abc12345"},
		{"**password:** `Abc12345`", "Abc12345"},
		{"~~password~~: Abc12345", "Abc12345"},
		{"password=!!@@##$$", "!!@@##$$"},
		{"password=***", "***"},
		{"password=~~~", "~~~"},
		{"password=___", "___"},
		{"password=****", "****"},
	}
	for _, tc := range hides {
		matches := d.Find(tc.text)
		if len(matches) != 1 {
			t.Errorf("Find(%q) = %+v, want one match", tc.text, matches)
			continue
		}
		assertMatch(t, tc.text, matches[0], tc.want, matches[0].Class)
	}
	untouched := []string{
		"password: `string`",
		"`password` y `token`",
		"campo `password`: obligatorio",
		"secretos:** hola",
		"password=``",
		"password=**",
		"password=__",
	}
	for _, text := range untouched {
		if matches := d.Find(text); len(matches) != 0 {
			t.Errorf("Find(%q) = %+v, want none", text, matches)
		}
	}
	// Emphasis around the value keeps its marks when the closing mark exists;
	// hiding them too is acceptable, so only the value's absence is checked.
	for _, text := range []string{"password: **Abc12345**", "password: _Abc12345_"} {
		matches := d.Find(text)
		if len(matches) != 1 {
			t.Errorf("Find(%q) = %+v, want one match", text, matches)
			continue
		}
		masked := maskForProperty(text, matches)
		if strings.Contains(masked, "Abc12345") {
			t.Errorf("%q -> %q kept the value", text, masked)
		}
		if !strings.HasPrefix(masked, "password: ") {
			t.Errorf("%q -> %q lost the label", text, masked)
		}
	}
}

// TestFindParenthesesAndNonASCIILabels covers the three leaks of the parent's
// independent probe: a value holding its own parentheses inside an enclosing
// parenthesis, and XML or option labels with non-ASCII letters.
func TestFindParenthesesAndNonASCIILabels(t *testing.T) {
	d := secretdetect.New()
	cases := []struct{ text, want string }{
		{"(password=Xk9(mQ2)zLp)", "Xk9(mQ2)zLp"},
		{"(password=Abc12345)", "Abc12345"},
		{"(password=a(b)c)", "a(b)c"},
		{"(password=Abc(123)45) tail", "Abc(123)45"},
		{`(password="Xk9(mQ2)zLp")`, `"Xk9(mQ2)zLp"`},
		{"<contraseña>Abc12345</contraseña>", "Abc12345"},
		{"<contraseña>Xk9(mQ2)zLp</contraseña>", "Xk9(mQ2)zLp"},
		{"--contraseña Abc12345", "Abc12345"},
		{"--contraseña=Xk9(mQ2)zLp", "Xk9(mQ2)zLp"},
		{"| contraseña | Abc12345 |", "Abc12345"},
		{"| contraseña | `Abc12345` |", "Abc12345"},
		{"--señal Abc12345", ""},
	}
	for _, tc := range cases {
		matches := d.Find(tc.text)
		if tc.want == "" {
			if len(matches) != 0 {
				t.Errorf("Find(%q) = %+v, want none", tc.text, matches)
			}
			continue
		}
		if len(matches) != 1 {
			t.Errorf("Find(%q) = %+v, want one match", tc.text, matches)
			continue
		}
		assertMatch(t, tc.text, matches[0], tc.want, matches[0].Class)
	}
	// The text after each match survives: only the value is hidden.
	for _, tc := range []struct{ text, tail string }{
		{"(password=Xk9(mQ2)zLp) tail", ") tail"},
		{"(password=Abc(123)45) tail", ") tail"},
		{"--contraseña Abc12345 tail", " tail"},
		{"| contraseña | Abc12345 | tail", " | tail"},
	} {
		matches := d.Find(tc.text)
		if len(matches) != 1 {
			t.Errorf("Find(%q) = %+v, want one match", tc.text, matches)
			continue
		}
		if tail := tc.text[matches[0].End:]; tail != tc.tail {
			t.Errorf("Find(%q): tail = %q, want %q", tc.text, tail, tc.tail)
		}
	}
	// Surrounding text survives and a rejected value never hides the next
	// assignment.
	text := "(password=Xk9(mQ2)zLp) and token=Abc12345"
	matches := d.Find(text)
	if len(matches) != 2 {
		t.Fatalf("Find(%q) = %+v, want two matches", text, matches)
	}
	assertMatch(t, text, matches[0], "Xk9(mQ2)zLp", port.SecretPassword)
	assertMatch(t, text, matches[1], "Abc12345", port.SecretToken)
}

// TestFindPassphrasesWithSpaces covers delimited values holding spaces: code
// spans (plain, emphasised label, table cell), quoted strings and XML elements.
func TestFindPassphrasesWithSpaces(t *testing.T) {
	d := secretdetect.New()
	cases := []struct {
		text, want string
	}{
		{"passphrase: `tres gatos 9 negros`", "tres gatos 9 negros"},
		{"**passphrase**: `tres gatos 9 negros`", "tres gatos 9 negros"},
		{"**passphrase:** `tres gatos 9 negros`", "tres gatos 9 negros"},
		{"__passphrase__: `tres gatos 9 negros`", "tres gatos 9 negros"},
		{"| passphrase | `tres gatos 9 negros` |", "tres gatos 9 negros"},
		{"password: `mi clave larga`", "mi clave larga"},
		{`password: "mi clave larga"`, `"mi clave larga"`},
		{"<password>mi clave larga</password>", "mi clave larga"},
		{"<contraseña>tres gatos 9 negros</contraseña>", "tres gatos 9 negros"},
		{"<password>\nmi clave larga\n</password>", "mi clave larga"},
		{"<password>  mi clave larga  </password>", "mi clave larga"},
		{"<password>   </password>", ""},
		{"<password>string</password>", ""},
		{"<password>${PASSWORD}</password>", ""},
		{"<password>true</password>", ""},
		{"<password>null</password>", ""},
		{"<password>mi clave larga</password> resto", "mi clave larga"},
	}
	for _, tc := range cases {
		matches := d.Find(tc.text)
		if tc.want == "" {
			if len(matches) != 0 {
				t.Errorf("Find(%q) = %+v, want none", tc.text, matches)
			}
			continue
		}
		if len(matches) != 1 {
			t.Errorf("Find(%q) = %+v, want one match", tc.text, matches)
			continue
		}
		assertMatch(t, tc.text, matches[0], tc.want, matches[0].Class)
	}
	// Long and multi-line elements are hidden whole up to their closing tag.
	long3k := strings.Repeat("aB3!", 750)
	long20k := strings.Repeat("xY9#", 5000)
	tenLines := "l1\nl2\nl3\nl4\nl5\nl6\nl7\nl8\nl9\nl10"
	for _, tc := range []struct {
		text, want string
		class      port.SecretClass
	}{
		{"<token>" + long3k + "</token>", long3k, port.SecretToken},
		{"<token>" + long20k + "</token>", long20k, port.SecretToken},
		{"<password>" + tenLines + "</password>", tenLines, port.SecretPassword},
		{"<password>a<p>inside</p>b</password>", "a<p>inside</p>b", port.SecretPassword},
	} {
		matches := d.Find(tc.text)
		if len(matches) != 1 {
			t.Errorf("Find long element (%d bytes) = %+v, want one match", len(tc.text), matches)
			continue
		}
		assertMatch(t, tc.text, matches[0], tc.want, tc.class)
	}
	// Another opening tag of the same label ends the element there.
	two := "<password>uno</password><password>dos</password>"
	if got := d.Find(two); len(got) != 2 {
		t.Errorf("Find(%q) = %+v, want two matches", two, got)
	}
	// The surrounding text survives.
	text := "usa <password>mi clave larga</password> ahora"
	matches := d.Find(text)
	if len(matches) != 1 {
		t.Fatalf("Find(%q) = %+v, want one match", text, matches)
	}
	assertMatch(t, text, matches[0], "mi clave larga", port.SecretPassword)
	if text[matches[0].End:] != "</password> ahora" {
		t.Errorf("tail after match = %q", text[matches[0].End:])
	}
	// An unclosed element hides only its first run, up to whitespace or `<`;
	// the prose after it survives.
	unclosed := []struct{ text, want string }{
		{"<password>mi clave larga\nresto sin cierre", "mi"},
		{"<password>mi clave larga </password", "mi"},
		{"<password>Abc12345 resto", "Abc12345"},
	}
	unclosedTails := []string{" clave larga\nresto sin cierre", " clave larga </password", " resto"}
	for i, tc := range unclosed {
		matches := d.Find(tc.text)
		if len(matches) != 1 {
			t.Errorf("Find(%q) = %+v, want one match", tc.text, matches)
			continue
		}
		assertMatch(t, tc.text, matches[0], tc.want, port.SecretPassword)
		if tail := tc.text[matches[0].End:]; tail != unclosedTails[i] {
			t.Errorf("Find(%q): tail = %q, want %q", tc.text, tail, unclosedTails[i])
		}
	}
	// An unquoted table cell with several words stays as prose.
	if matches := d.Find("| password | texto cifrado con argon2 | sí |"); len(matches) != 0 {
		t.Errorf("unquoted multi-word cell = %+v, want none", matches)
	}
}

func TestFindReviewFixes(t *testing.T) {
	d := secretdetect.New()
	for _, row := range []string{
		"POSTGRES_PASSWORD=mysecretpassword|mysecretpassword", "DB_PASSWORD=supersecret|supersecret",
		"password=mytoken|mytoken", "password=secret|secret",
		`const password: string = "Sup3rSecret!"|"Sup3rSecret!"`, `password: str = "Sup3rSecret!"|"Sup3rSecret!"`,
		`var password string = "Sup3rSecret!"|"Sup3rSecret!"`, `let apiKey: Option<String> = "Sup3rSecret!"|"Sup3rSecret!"`,
		`os.environ["API_KEY"] = "Sup3rSecret"|"Sup3rSecret"`, `config['password'] = 'Sup3rSecret'|'Sup3rSecret'`,
		`$_ENV["DB_PASSWORD"]="x1y2"|"x1y2"`, `cfg[password] = "Sup3rSecret"|"Sup3rSecret"`,
		`the users' db password='Sup3rSecret'|'Sup3rSecret'`, `sep := "\\"; password := "Sup3rSecret"|"Sup3rSecret"`,
	} {
		spec := strings.SplitN(row, "|", 2)
		text := spec[0] + " tail"
		matches := d.Find(text)
		if len(matches) != 1 || text[matches[0].Start:matches[0].End] != spec[1] || text[matches[0].End:] != " tail" {
			t.Errorf("Find(%q) = %+v, want %q", text, matches, spec[1])
		}
	}
	for _, text := range []string{"MatchToken: token}", "password=password", "token=tokens[i]", "var password string", "password: string", "password = user.password2"} {
		if matches := d.Find(text); len(matches) != 0 {
			t.Errorf("Find(%q) = %+v, want none", text, matches)
		}
	}
	for _, text := range []string{`'password=Abc12345'`, `"run with password=Abc12345 now"`} {
		if matches := d.Find(text); len(matches) != 1 || text[matches[0].Start:matches[0].End] != "Abc12345" {
			t.Errorf("Find(%q) = %+v, want Abc12345", text, matches)
		}
	}
}

// TestFindClosingFixes covers the closing review: one type expression, a value
// identical to its own label, curl --user, and the gaps left documented.
func TestFindClosingFixes(t *testing.T) {
	d := secretdetect.New()
	untouched := []string{
		`def connect(token: str, region="eu-west-1")`,
		`accessToken: accessToken`,
		`access_token = access_token`,
	}
	for _, text := range untouched {
		if matches := d.Find(text); len(matches) != 0 {
			t.Errorf("Find(%q) = %+v, want none", text, matches)
		}
	}
	regionText := `Password: stored in vault, region=us-east-1`
	for _, m := range d.Find(regionText) {
		got := regionText[m.Start:m.End]
		if strings.Contains(got, "region") || strings.Contains(got, "us-east-1") {
			t.Errorf("Find(%q) hid %q; region must stay untouched", regionText, got)
		}
	}
	hides := []struct{ text, want, tail string }{
		{`def login(user: str, password: str = "abc123")`, `"abc123"`, `)`},
		{`const API_KEY: &str = "Sup3rSecret"`, `"Sup3rSecret"`, ""},
		{`var password *string = "Sup3rSecret"`, `"Sup3rSecret"`, ""},
		{`password: Optional[str] = "Sup3rSecret"`, `"Sup3rSecret"`, ""},
		{`password: dict[str, str] = "Sup3rSecret"`, `"Sup3rSecret"`, ""},
		{`password: pkg.Type = "Sup3rSecret"`, `"Sup3rSecret"`, ""},
		{`password: []byte = "Sup3rSecret"`, `"Sup3rSecret"`, ""},
		{`curl --user ana:Abc12345 https://x.y`, `ana:Abc12345`, ` https://x.y`},
		{`curl --user 'ana:Abc12345' https://x.y`, `ana:Abc12345`, `' https://x.y`},
	}
	for _, tc := range hides {
		matches := d.Find(tc.text)
		if len(matches) != 1 {
			t.Errorf("Find(%q) = %+v, want one match", tc.text, matches)
			continue
		}
		assertMatch(t, tc.text, matches[0], tc.want, matches[0].Class)
		if tail := tc.text[matches[0].End:]; tail != tc.tail {
			t.Errorf("Find(%q): tail = %q, want %q", tc.text, tail, tc.tail)
		}
	}
	// The type stays readable: only the value is hidden.
	for _, tc := range []struct{ text, typeText string }{
		{`const API_KEY: &str = "Sup3rSecret"`, "&str"},
		{`var password *string = "Sup3rSecret"`, "*string"},
		{`def login(user: str, password: str = "abc123")`, "password: str"},
	} {
		out := maskForProperty(tc.text, d.Find(tc.text))
		if !strings.Contains(out, tc.typeText) {
			t.Errorf("%q -> %q lost the type %q", tc.text, out, tc.typeText)
		}
	}
}
