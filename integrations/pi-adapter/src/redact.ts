import {
  BLOCK_SECRET_PATTERNS,
  SECRET_PATTERNS,
  SINGLE_LINE_SECRET_PATTERNS,
} from './secret-rules.generated';

export { BLOCK_SECRET_PATTERNS, SECRET_PATTERNS, SINGLE_LINE_SECRET_PATTERNS };

export const REDACTION_MARKER = '[REDACTED]';

export interface RedactionResult {
  readonly text: string;
  readonly redactions: number;
}

const SECRET_MATCHERS: readonly RegExp[] = SECRET_PATTERNS.map(
  (pattern) => new RegExp(pattern.source, pattern.flags.replace('g', '')),
);

interface NormalizedMapping {
  readonly text: string;
  readonly starts: readonly number[];
  readonly ends: readonly number[];
}

function mappedNfkc(text: string): NormalizedMapping | null {
  if (!/[^\x00-\x7f]/.test(text)) return null;
  const parts: string[] = [];
  const starts: number[] = [];
  const ends: number[] = [];
  let index = 0;
  while (index < text.length) {
    const codePoint = text.codePointAt(index);
    if (codePoint === undefined) break;
    const char = String.fromCodePoint(codePoint);
    const width = char.length;
    const normalizedChar = char.normalize('NFKC');
    if (normalizedChar.length > 0) {
      parts.push(normalizedChar);
      for (let unit = 0; unit < normalizedChar.length; unit += 1) {
        starts.push(index);
        ends.push(index + width);
      }
    }
    index += width;
  }
  const normalized = parts.join('');
  if (normalized === text) return null;
  return { text: normalized, starts, ends };
}

function containsInText(text: string): boolean {
  return SECRET_MATCHERS.some((pattern) => pattern.test(text));
}

export function looksLikeSecret(text: string): boolean {
  if (containsInText(text)) return true;
  const normalized = text.normalize('NFKC');
  return normalized !== text && containsInText(normalized);
}

function redactNormalizedSpans(redacted: string, pattern: RegExp): RedactionResult {
  const mapping = mappedNfkc(redacted);
  if (mapping === null) return { text: redacted, redactions: 0 };
  const matcher = new RegExp(pattern.source, pattern.flags);
  const spans: { start: number; end: number }[] = [];
  for (const match of mapping.text.matchAll(matcher)) {
    const matchText = match[0];
    if (matchText.length === 0 || match.index === undefined) continue;
    const matchEnd = match.index + matchText.length;
    const start = mapping.starts[match.index];
    const end = mapping.ends[matchEnd - 1];
    if (start === undefined || end === undefined) continue;
    const last = spans[spans.length - 1];
    if (last !== undefined && start <= last.end) {
      last.end = Math.max(last.end, end);
    } else {
      spans.push({ start, end });
    }
  }
  if (spans.length === 0) return { text: redacted, redactions: 0 };
  let result = redacted;
  for (let i = spans.length - 1; i >= 0; i -= 1) {
    const span = spans[i];
    if (span === undefined) continue;
    result = `${result.slice(0, span.start)}${REDACTION_MARKER}${result.slice(span.end)}`;
  }
  return { text: result, redactions: spans.length };
}

export function redactText(text: string): RedactionResult {
  let redacted = text;
  let redactions = 0;
  for (const pattern of SECRET_PATTERNS) {
    pattern.lastIndex = 0;
    redacted = redacted.replace(pattern, () => {
      redactions += 1;
      return REDACTION_MARKER;
    });
    pattern.lastIndex = 0;
    const normalized = redactNormalizedSpans(redacted, pattern);
    redacted = normalized.text;
    redactions += normalized.redactions;
  }
  return { text: redacted, redactions };
}

const MAX_PATH_LENGTH = 512;

export function sanitizePath(path: string): string | null {
  const sanitized = path.replace(/\\/g, '/');
  if (sanitized.length === 0 || sanitized.length > MAX_PATH_LENGTH) return null;
  if (sanitized.includes('\u0000')) return null;
  for (const char of sanitized) {
    if (char.charCodeAt(0) < 32) return null;
  }
  if (sanitized.startsWith('/')) return null;
  if (/^[A-Za-z]:/.test(sanitized)) return null;
  const segments = sanitized.split('/');
  if (segments.some((segment) => segment === '' || segment === '.' || segment === '..')) {
    return null;
  }
  return sanitized;
}
