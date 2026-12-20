export const REDACTION_MARKER = '[REDACTED]';

export interface RedactionResult {
  readonly text: string;
  readonly redactions: number;
}

const BLOCK_SECRET_PATTERNS: readonly RegExp[] = [
  /-----BEGIN (?<label>[A-Z0-9 ]*PRIVATE KEY[A-Z ]*)-----[\s\S]*?(?:-----END \k<label>-----|(?![\s\S]))/g,
];

const SINGLE_LINE_SECRET_PATTERNS: readonly RegExp[] = [
  /\bAKIA[0-9A-Z]{16}\b/g,
  /\bsk-[A-Za-z0-9_-]{16,}/g,
  /\bgh[pousr]_[A-Za-z0-9]{20,}/g,
  /\bxox[baprs]-[A-Za-z0-9-]{10,}/g,
  /\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}/g,
  /\bbearer\s+[A-Za-z0-9._~+/-]{16,}/gi,
  /\b(?:password|passwd|secret|api[_-]?key|access[_-]?token)\s*[:=]\s*\S{8,}/gi,
];

const SECRET_PATTERNS: readonly RegExp[] = [
  ...BLOCK_SECRET_PATTERNS,
  ...SINGLE_LINE_SECRET_PATTERNS,
];

const SECRET_MATCHERS: readonly RegExp[] = SECRET_PATTERNS.map(
  (pattern) => new RegExp(pattern.source, pattern.flags.replace('g', '')),
);

export function looksLikeSecret(text: string): boolean {
  return SECRET_MATCHERS.some((pattern) => pattern.test(text));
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
