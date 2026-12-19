import type { CaptureEvent, CaptureEventType, CaptureOutcome } from './contracts';
import { ADAPTER_ACTOR, ADAPTER_HARNESS, ADAPTER_SOURCE } from './ids';
import { looksLikeSecret, redactText, sanitizePath } from './redact';

// Field limits from docs/capture.md "Limits" and "Identifier rules".
export const MAX_EVENT_BYTES = 4096;
export const MAX_PATH_REFS = 20;
export const MAX_COUNT_KEYS = 10;
export const MAX_DURATION_MS = 86_400_000;
export const MAX_SESSION_ID_LENGTH = 128;
export const MAX_SOURCE_LENGTH = 32;
export const MAX_IDENTIFIER_LENGTH = 64;

const EVENT_TYPES: readonly CaptureEventType[] = [
  'SESSION_STARTED',
  'TOOL_EXECUTED',
  'TOOL_FAILED',
  'FILE_CHANGED',
  'SESSION_COMPACTED',
  'SESSION_ENDED',
];

const OUTCOMES: readonly CaptureOutcome[] = ['OK', 'ERROR', 'CANCELLED'];

// Only these keys may ever leave the adapter; anything else drops the event.
const EVENT_FIELDS: ReadonlySet<string> = new Set([
  'session_id',
  'source',
  'seq',
  'event_type',
  'occurred_at',
  'harness',
  'actor',
  'tool_name',
  'outcome',
  'duration_ms',
  'path_refs',
  'counts',
]);

const TIMESTAMP_PATTERN =
  /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})$/;
const encoder = new TextEncoder();

export interface EventStamp {
  readonly sessionId: string;
  readonly seq: number;
  readonly occurredAt: string;
}

export interface ToolEventInput {
  readonly stamp: EventStamp;
  readonly toolName: string;
  readonly outcome: CaptureOutcome;
  readonly durationMs: number | null;
  readonly pathRefs: readonly string[];
  readonly counts?: Readonly<Record<string, number>>;
}

export interface ToolOutcomeMapping {
  readonly eventType: 'TOOL_EXECUTED' | 'TOOL_FAILED';
  readonly outcome: CaptureOutcome;
}

function asRecord(value: unknown): Record<string, unknown> | null {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return null;
  return value as Record<string, unknown>;
}

export function formatUtcTimestamp(ms: number): string {
  if (!Number.isFinite(ms)) return '';
  return new Date(ms).toISOString();
}

function isTimestamp(value: unknown): value is string {
  if (typeof value !== 'string') return false;
  if (!TIMESTAMP_PATTERN.test(value)) return false;
  return Number.isFinite(Date.parse(value));
}

function isIdentifier(value: unknown, maxLength: number): value is string {
  if (typeof value !== 'string') return false;
  if (value.length === 0 || value.length > maxLength) return false;
  return !looksLikeSecret(value);
}

function redactIdentifier(value: string): string {
  return redactText(value).text;
}

function normalizeToolName(raw: string): string | null {
  const redacted = redactIdentifier(raw).trim();
  if (redacted === '') return null;
  return redacted;
}

function normalizePaths(raw: readonly string[]): string[] {
  const result: string[] = [];
  const seen = new Set<string>();
  for (const value of raw) {
    const relative = sanitizePath(value);
    if (relative === null) continue;
    const redacted = redactIdentifier(relative);
    if (redacted === '' || seen.has(redacted)) continue;
    seen.add(redacted);
    result.push(redacted);
    if (result.length >= MAX_PATH_REFS) break;
  }
  return result;
}

function normalizeCounts(raw: Readonly<Record<string, number>>): Record<string, number> {
  const entries: [string, number][] = [];
  for (const [key, value] of Object.entries(raw)) {
    const redactedKey = redactIdentifier(key).trim();
    if (redactedKey === '') continue;
    if (!Number.isInteger(value) || value < 0) continue;
    entries.push([redactedKey, value]);
  }
  entries.sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0));
  const counts: Record<string, number> = {};
  for (const [key, value] of entries) {
    if (Object.keys(counts).length >= MAX_COUNT_KEYS) break;
    if (counts[key] === undefined) counts[key] = value;
  }
  return counts;
}

function normalizeDuration(value: number | null | undefined): number | null | undefined {
  if (value === null || value === undefined) return undefined;
  if (typeof value !== 'number' || !Number.isFinite(value)) return null;
  return Math.min(MAX_DURATION_MS, Math.max(0, Math.round(value)));
}

function finalize(
  stamp: EventStamp,
  eventType: CaptureEventType,
  extras: {
    readonly toolName?: string;
    readonly outcome?: CaptureOutcome;
    readonly durationMs?: number | null;
    readonly pathRefs?: readonly string[];
    readonly counts?: Readonly<Record<string, number>>;
  },
): CaptureEvent | null {
  const base = {
    session_id: stamp.sessionId,
    source: ADAPTER_SOURCE,
    seq: stamp.seq,
    event_type: eventType,
    occurred_at: stamp.occurredAt,
    harness: ADAPTER_HARNESS,
    actor: ADAPTER_ACTOR,
  };
  let event: CaptureEvent = base;

  if (extras.toolName !== undefined) {
    const toolName = normalizeToolName(extras.toolName);
    if (toolName === null) return null;
    event = { ...event, tool_name: toolName };
  }
  if (extras.outcome !== undefined) {
    event = { ...event, outcome: extras.outcome };
  }
  const duration = normalizeDuration(extras.durationMs);
  if (duration === null) return null;
  if (duration !== undefined) {
    event = { ...event, duration_ms: duration };
  }
  if (extras.pathRefs !== undefined && extras.pathRefs.length > 0) {
    const pathRefs = normalizePaths(extras.pathRefs);
    if (pathRefs.length > 0) {
      event = { ...event, path_refs: pathRefs };
    }
  }
  if (extras.counts !== undefined) {
    const counts = normalizeCounts(extras.counts);
    if (Object.keys(counts).length > 0) {
      event = { ...event, counts };
    }
  }
  return validateCaptureEvent(event) ? event : null;
}

export function buildSessionStarted(stamp: EventStamp): CaptureEvent | null {
  return finalize(stamp, 'SESSION_STARTED', {});
}

export function buildSessionCompacted(stamp: EventStamp): CaptureEvent | null {
  return finalize(stamp, 'SESSION_COMPACTED', {});
}

export function buildSessionEnded(stamp: EventStamp): CaptureEvent | null {
  return finalize(stamp, 'SESSION_ENDED', {});
}

export function buildToolEvent(
  eventType: 'TOOL_EXECUTED' | 'TOOL_FAILED',
  input: ToolEventInput,
): CaptureEvent | null {
  return finalize(input.stamp, eventType, {
    toolName: input.toolName,
    outcome: input.outcome,
    durationMs: input.durationMs,
    pathRefs: input.pathRefs,
    ...(input.counts === undefined ? {} : { counts: input.counts }),
  });
}

export function buildFileChanged(stamp: EventStamp, pathRef: string): CaptureEvent | null {
  return finalize(stamp, 'FILE_CHANGED', {
    pathRefs: [pathRef],
    counts: { files: 1 },
  });
}

// Map a tool_execution_end payload. docs/extensions.md documents `isError`; it does not
// document a cancellation field, so an explicit boolean `cancelled: true` from a host is
// honored as CANCELLED and every other shape with `isError: true` stays ERROR.
export function mapToolOutcome(payload: unknown): ToolOutcomeMapping | null {
  const record = asRecord(payload);
  if (record === null) return null;
  if (record.cancelled === true) {
    return { eventType: 'TOOL_FAILED', outcome: 'CANCELLED' };
  }
  if (record.isError === false) {
    return { eventType: 'TOOL_EXECUTED', outcome: 'OK' };
  }
  if (record.isError === true) {
    return { eventType: 'TOOL_FAILED', outcome: 'ERROR' };
  }
  return null;
}

export function validateCaptureEvent(event: CaptureEvent): boolean {
  for (const key of Object.keys(event)) {
    if (!EVENT_FIELDS.has(key)) return false;
  }
  if (!isIdentifier(event.session_id, MAX_SESSION_ID_LENGTH)) return false;
  if (event.source !== ADAPTER_SOURCE) return false;
  if (!Number.isInteger(event.seq) || event.seq < 0) return false;
  if (!EVENT_TYPES.includes(event.event_type)) return false;
  if (!isTimestamp(event.occurred_at)) return false;
  if (!isIdentifier(event.harness, MAX_IDENTIFIER_LENGTH)) return false;
  if (!isIdentifier(event.actor, MAX_IDENTIFIER_LENGTH)) return false;

  if (event.tool_name !== undefined && event.tool_name !== null) {
    if (typeof event.tool_name !== 'string' || event.tool_name === '') return false;
  }
  if (event.outcome !== undefined && event.outcome !== null) {
    if (!OUTCOMES.includes(event.outcome)) return false;
  }
  if (event.duration_ms !== undefined && event.duration_ms !== null) {
    const duration = event.duration_ms;
    if (!Number.isInteger(duration) || duration < 0 || duration > MAX_DURATION_MS) return false;
  }
  if (event.path_refs !== undefined) {
    if (!Array.isArray(event.path_refs) || event.path_refs.length > MAX_PATH_REFS) return false;
    for (const pathRef of event.path_refs) {
      if (typeof pathRef !== 'string' || sanitizePath(pathRef) === null) return false;
    }
  }
  if (event.counts !== undefined) {
    const keys = Object.keys(event.counts);
    if (keys.length > MAX_COUNT_KEYS) return false;
    for (const key of keys) {
      const value = event.counts[key];
      if (key === '') return false;
      if (typeof value !== 'number' || !Number.isInteger(value) || value < 0) return false;
    }
  }
  if (event.event_type === 'TOOL_EXECUTED') {
    if (typeof event.tool_name !== 'string' || event.outcome !== 'OK') return false;
  }
  if (event.event_type === 'TOOL_FAILED') {
    if (typeof event.tool_name !== 'string') return false;
    if (event.outcome !== 'ERROR' && event.outcome !== 'CANCELLED') return false;
  }
  if (event.event_type === 'FILE_CHANGED') {
    if (event.path_refs === undefined || event.path_refs.length === 0) return false;
  }
  const serialized = JSON.stringify(event);
  return encoder.encode(serialized).length <= MAX_EVENT_BYTES;
}
