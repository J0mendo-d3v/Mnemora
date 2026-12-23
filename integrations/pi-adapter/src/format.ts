import type { AdapterConfig } from './config';
import type { CaptureSnapshot, Verdict } from './contracts';
import { redactText } from './redact';

export const TRUNCATION_LIMIT_BYTES = 16 * 1024;
export const PENDING_RECOMMENDATION_CHARS = 200;

// Terminal escape sequences and control characters from server text must never
// reach the UI; CRLF is normalized to LF, bare CR and other controls are
// neutralized, and line breaks and tabs stay intact.
const ANSI_ESCAPE = new RegExp(
  '\\x1b(?:' +
    '\\][^\\x07\\x1b]*(?:\\x07|\\x1b\\\\)' +
    '|\\[[0-?]*[ -/]*[@-~]' +
    '|[PX^_][^\\x1b]*(?:\\x1b\\\\)' +
    '|[ -/]*[@-~]' +
    ')',
  'g',
);
const TERMINAL_CONTROL_CHARACTERS = /[\x00-\x08\x0b-\x1f\x7f-\x9f]/g;

export function sanitizeTerminalText(text: string): string {
  return text
    .replace(/\r\n/g, '\n')
    .replace(ANSI_ESCAPE, '')
    .replace(TERMINAL_CONTROL_CHARACTERS, '?');
}

function codePointBytes(codePoint: number): number {
  if (codePoint <= 0x7f) return 1;
  if (codePoint <= 0x7ff) return 2;
  if (codePoint <= 0xffff) return 3;
  return 4;
}

export function utf8ByteLength(text: string): number {
  let bytes = 0;
  for (let index = 0; index < text.length;) {
    const codePoint = text.codePointAt(index);
    if (codePoint === undefined) break;
    bytes += codePointBytes(codePoint);
    index += codePoint > 0xffff ? 2 : 1;
  }
  return bytes;
}

// Bounded tool output: keep at most maxBytes of UTF-8 on a character boundary and
// append the pointer line so the model knows to narrow the request.
export function truncateText(text: string, maxBytes: number = TRUNCATION_LIMIT_BYTES): string {
  const clean = sanitizeTerminalText(text);
  const total = utf8ByteLength(clean);
  if (total <= maxBytes) return clean;
  let bytes = 0;
  let index = 0;
  while (index < clean.length) {
    const codePoint = clean.codePointAt(index);
    if (codePoint === undefined) break;
    const size = codePointBytes(codePoint);
    if (bytes + size > maxBytes) break;
    bytes += size;
    index += codePoint > 0xffff ? 2 : 1;
  }
  const kept = clean.slice(0, index);
  const omitted = total - bytes;
  return `${kept}\n[truncated: ${omitted} bytes omitted; narrow the request]`;
}

function collapseWhitespace(text: string): string {
  return text.replace(/\s+/g, ' ').trim();
}

export function clipText(text: string, maxChars: number): string {
  const collapsed = collapseWhitespace(sanitizeTerminalText(text));
  if (collapsed.length <= maxChars) return collapsed;
  if (maxChars <= 1) return collapsed.slice(0, Math.max(0, maxChars));
  return `${collapsed.slice(0, maxChars - 1)}…`;
}

// Proposal free text (including evidence excerpts) is redacted before the
// shared CRLF/lone-CR/terminal sanitization and clipping.
export function clipProposalText(text: string, maxChars: number): string {
  return clipText(redactText(text).text, maxChars);
}

export function failureText(prefix: string, kind: string, hint?: string): string {
  const base = `${prefix} failed: ${kind}`;
  return hint === undefined ? base : `${base} — ${hint}`;
}

export function disabledFailureText(prefix: string, config: AdapterConfig): string {
  const reason = config.disabledReason === null ? '' : ` (${config.disabledReason})`;
  return `${prefix} failed: disabled${reason}`;
}

export function errorKindFromReason(reason: string | null | undefined): string {
  if (typeof reason !== 'string') return 'none';
  const trimmed = reason.trim();
  if (trimmed === '') return 'none';
  const colon = trimmed.indexOf(':');
  const kind = (colon >= 0 ? trimmed.slice(0, colon) : trimmed).trim();
  return kind === '' ? 'none' : kind;
}

export function formatCounts(counts: Readonly<Record<string, number>>): string {
  const keys = Object.keys(counts).sort();
  if (keys.length === 0) return 'none';
  return keys.map((key) => `${key}=${counts[key]}`).join(', ');
}

export function formatSnapshotSummary(snapshot: CaptureSnapshot): string {
  const totalEvents = Object.values(snapshot.event_counts).reduce((sum, value) => sum + value, 0);
  const files = snapshot.modified_files.slice(0, 10);
  const lines: string[] = [
    `capture snapshot ${snapshot.session_id}`,
    `events: ${totalEvents} (${formatCounts(snapshot.event_counts)})`,
    `tools: ${formatCounts(snapshot.tool_counts)}`,
    `tool failures: ${formatCounts(snapshot.tool_failure_counts)}`,
    `modified files: ${snapshot.modified_files_total} total${
      files.length > 0 ? ` (showing ${files.length})` : ''
    }`,
    ...files.map((file) => `- ${file}`),
    `compactions: ${snapshot.compaction_count}`,
    `pending verdicts: ${snapshot.pending_verdicts}`,
  ];
  return lines.join('\n');
}

export function formatVerdictLine(verdict: Verdict): string {
  const recommendation = clipText(verdict.dictamen.recommendation, PENDING_RECOMMENDATION_CHARS);
  return `- ${verdict.id} [${verdict.impact}/${verdict.intervention_level}] ${verdict.created_at}: ${recommendation}`;
}
