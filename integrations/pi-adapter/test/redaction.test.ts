import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { REDACTION_MARKER, looksLikeSecret, redactText } from '../src/redact';

const join = (...parts: string[]) => parts.join('');
const fixture = JSON.parse(
  readFileSync(new URL('./fixtures/redaction-vectors.json', import.meta.url), 'utf8'),
) as { vectors: { name: string; input: string; expected: string; redactions: number }[] };

describe('redaction parity fixture', () => {
  it('matches every backend vector output and count', () => {
    expect(fixture.vectors.length).toBeGreaterThan(0);
    for (const vector of fixture.vectors) {
      const result = redactText(vector.input);
      expect(result, vector.name).toEqual({ text: vector.expected, redactions: vector.redactions });
    }
  });

  it('redacts prefixed and prefixed-run token samples built at runtime', () => {
    const samples = [
      join('AKIA', 'A'.repeat(16)),
      join('sk-', 'a'.repeat(20)),
      join('ghp_', 'B'.repeat(24)),
      join('xoxb-', 'a1'.repeat(6)),
      join('eyJ', 'a'.repeat(12), '.', 'eyJ', 'b'.repeat(12), '.tail'),
    ];
    for (const sample of samples) {
      expect(looksLikeSecret(sample)).toBe(true);
      const result = redactText(`x ${sample} y`);
      expect(result.text).toContain(REDACTION_MARKER);
      expect(result.text).not.toContain(sample);
      expect(result.redactions).toBe(1);
    }
  });

  it('redacts bearer and assignment samples built at runtime', () => {
    const samples = [
      join('Bearer ', 'c'.repeat(20)),
      join('password: ', 'p'.repeat(12)),
      join('api_key=', 'k'.repeat(10)),
      join('access_token: ', 't'.repeat(10)),
    ];
    for (const sample of samples) {
      expect(looksLikeSecret(sample)).toBe(true);
      expect(redactText(sample).text).toBe(REDACTION_MARKER);
    }
  });
});
