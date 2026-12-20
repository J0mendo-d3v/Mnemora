import { describe, expect, it } from 'vitest';
import { REDACTION_MARKER, looksLikeSecret, redactText, sanitizePath } from '../src/redact';

const join = (...parts: string[]) => parts.join('');
const begin = (label: string) => join('-----BEGIN ', label, '-----');
const end = (label: string) => join('-----END ', label, '-----');

describe('redaction private key blocks', () => {
  it('redacts whole full, truncated and CRLF blocks once', () => {
    const body = 'A'.repeat(24);
    const full = join(begin('PRIVATE KEY'), '\n', body, '\n', end('PRIVATE KEY'));
    expect(redactText(`pre ${full} post`)).toEqual({
      text: `pre ${REDACTION_MARKER} post`,
      redactions: 1,
    });

    const truncated = join('before ', begin('RSA PRIVATE KEY'), '\n', body, '\n', 'no-end');
    expect(redactText(truncated).text).toBe(`before ${REDACTION_MARKER}`);

    const crlf = join(
      begin('OPENSSH PRIVATE KEY'),
      '\r\n',
      body,
      '\r\n',
      end('OPENSSH PRIVATE KEY'),
    );
    expect(redactText(crlf)).toEqual({ text: REDACTION_MARKER, redactions: 1 });
  });

  it('leaves ordinary identifiers and paths untouched', () => {
    const ordinary = [
      join('123e4567-e89b-12d3-a456-', '426614174000'),
      'src/example.py',
      'a'.repeat(40),
    ];
    for (const value of ordinary) {
      expect(looksLikeSecret(value)).toBe(false);
      expect(redactText(value)).toEqual({ text: value, redactions: 0 });
    }
  });
});

describe('sanitizePath', () => {
  it('normalizes windows separators and keeps safe relative paths', () => {
    expect(sanitizePath('src/example.py')).toBe('src/example.py');
    expect(sanitizePath('src\\nested\\file.ts')).toBe('src/nested/file.ts');
    expect(sanitizePath('a'.repeat(512))).toBe('a'.repeat(512));
  });

  it('rejects escaping, absolute, malformed and overlong paths', () => {
    const invalid = [
      '',
      '/etc/passwd',
      'C:/tmp/file',
      'c:\\tmp\\file',
      './file',
      '../file',
      'src/../file',
      'src/./file',
      'src//file',
      'file/',
      join('bad', '\u0000', 'name'),
      join('bad', '\t', 'name'),
      'a'.repeat(513),
    ];
    for (const value of invalid) {
      expect(sanitizePath(value), JSON.stringify(value)).toBeNull();
    }
  });
});
