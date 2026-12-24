import { describe, expect, it } from 'vitest';
import { REDACTION_MARKER, looksLikeSecret, redactText } from '../src/redact';

const join = (...parts: string[]) => parts.join('');
const wide = (text: string) =>
  Array.from(text)
    .map((char) => {
      const code = char.codePointAt(0) ?? 0;
      return code >= 0x21 && code <= 0x7e ? String.fromCodePoint(code + 0xfee0) : char;
    })
    .join('');

const dbPassword = join('DB_', 'PASSWORD=', 'hunter2hunter2');
const awsSecretValue = join('wJalrXUtnFEMI/', 'K7MDENG/', 'bPxRfiCYEXAMPLEKEY');
const awsSecretKey = join('AWS_', 'SECRET_ACCESS_KEY=', awsSecretValue);
const jsonPassword = join('{"', 'password', '": "', 'hunter2hunter2', '"}');
const postgresUrl = join('postgres://', 'usuario', ':', 'clave', '@host');
const redisUrl = join('redis://', 'admin', ':', 's3cr3tpass', '@cache.local');
const githubPat = join('github_pat_', '11ABCDEFG0123456789_', 'abcdefghijklmnopqrstuvwxyz');
const gitlabPat = join('glpat-', 'abcdefghijklmnopqrstuv');
const googleKey = join('AIza', 'SyA1234567890abcdefghijklmnopqrstu');
const tokenAssignment = join('service ', 'token=', 'supersecretvalue');
const spanishPassword = join('contraseña: ', 'supersecretvalue');
const decomposedSpanishPassword = join('contrase', 'n\u0303', 'a: ', 'supersecretvalue');
const wideAwsKey = wide(join('AKIA', 'IOSFODNN7EXAMPLE'));

const cases: readonly [string, string, string][] = [
  ['db-password', join('config ', dbPassword), 'hunter2hunter2'],
  ['aws-secret-access-key', join('config ', awsSecretKey), awsSecretValue],
  ['json-password', jsonPassword, 'hunter2hunter2'],
  ['postgres-url', postgresUrl, 'clave'],
  ['redis-url', redisUrl, 's3cr3tpass'],
  ['github-pat', githubPat, 'abcdefghijklmnop'],
  ['gitlab-pat', gitlabPat, 'abcdefghijklmnopqrstuv'],
  ['google-api-key', googleKey, 'SyA1234567890abcdefghijklmnopqrstu'],
  ['token-assignment', tokenAssignment, 'supersecretvalue'],
  ['spanish-password', spanishPassword, 'supersecretvalue'],
  ['decomposed-spanish', decomposedSpanishPassword, 'supersecretvalue'],
  ['wide-aws-key', join('leak ', wideAwsKey, ' done'), wideAwsKey],
  ['password-comma-include', join('config ', 'password=', 'a,bcdefgh'), 'a,bcdef'],
  ['password-comma-suffix', join('config ', 'password=abcd,efgh'), 'efgh'],
  ['password-escaped-quote', join('config ', 'password="abcd\\"efgh"'), 'efgh'],
];

describe('S6 secret catalog redaction', () => {
  it.each(cases)('redacts %s', (_name, text, fragment) => {
    expect(looksLikeSecret(text)).toBe(true);
    const result = redactText(text);
    expect(result.redactions).toBe(1);
    expect(result.text).toContain(REDACTION_MARKER);
    expect(result.text).not.toContain(fragment);
  });

  it('redacts wide Unicode AWS keys after NFKC without altering surrounding text', () => {
    const result = redactText(join('leak ', wideAwsKey, ' done'));
    expect(result).toEqual({ text: `leak ${REDACTION_MARKER} done`, redactions: 1 });
  });

  it('detects and redacts contraseña=secretvalue', () => {
    const text = join('contraseña=', 'secretvalue');
    expect(looksLikeSecret(text)).toBe(true);
    expect(redactText(text)).toEqual({ text: REDACTION_MARKER, redactions: 1 });
  });

  it('does not catastrophically backtrack on long adversarial input', () => {
    const started = performance.now();
    const inputs = [
      `${'a'.repeat(50000)}=`,
      'a'.repeat(50000),
      'token'.repeat(10000),
      'ñ'.repeat(50000),
      'Ñ'.repeat(50000),
      `${'ñ'.repeat(25000)}=`,
      'tokeñ'.repeat(10000),
    ];
    for (const adversarial of inputs) {
      expect(looksLikeSecret(adversarial)).toBe(false);
      expect(redactText(adversarial)).toEqual({ text: adversarial, redactions: 0 });
    }
    expect(performance.now() - started).toBeLessThan(5000);
  });
});
