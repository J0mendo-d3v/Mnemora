import { describe, expect, it } from 'vitest';
import type { CaptureEvent } from '../src/contracts';
import {
  buildFileChanged,
  buildSessionEnded,
  buildSessionStarted,
  buildSessionCompacted,
  buildToolEvent,
  formatUtcTimestamp,
  mapToolOutcome,
  MAX_DURATION_MS,
  MAX_PATH_REFS,
  validateCaptureEvent,
  type EventStamp,
} from '../src/events';

const stamp: EventStamp = {
  sessionId: 'sess-1',
  source: 'pi-adapter.0a1b2c3d',
  seq: 0,
  occurredAt: formatUtcTimestamp(Date.UTC(2026, 1, 3, 12, 0, 5)),
};

function serialized(event: CaptureEvent): string {
  return JSON.stringify(event);
}

describe('event construction', () => {
  it('builds SESSION_STARTED with the stamped adapter source', () => {
    const event = buildSessionStarted(stamp);
    expect(event).toEqual({
      session_id: 'sess-1',
      source: 'pi-adapter.0a1b2c3d',
      seq: 0,
      event_type: 'SESSION_STARTED',
      occurred_at: '2026-02-03T12:00:05.000Z',
      harness: 'pi',
      actor: 'developer',
    });
    expect(event === null ? false : validateCaptureEvent(event)).toBe(true);
  });

  it('builds SESSION_COMPACTED and SESSION_ENDED without payload fields', () => {
    const compacted = buildSessionCompacted({ ...stamp, seq: 1 });
    const ended = buildSessionEnded({ ...stamp, seq: 2 });
    expect(compacted?.event_type).toBe('SESSION_COMPACTED');
    expect(compacted?.seq).toBe(1);
    expect(ended?.event_type).toBe('SESSION_ENDED');
    expect(ended?.seq).toBe(2);
    expect(Object.keys(compacted ?? {})).toEqual([
      'session_id',
      'source',
      'seq',
      'event_type',
      'occurred_at',
      'harness',
      'actor',
    ]);
  });

  it('accepts only adapter run sources with an optional epoch and rejects other sources', () => {
    const started = buildSessionStarted(stamp);
    expect(started).not.toBeNull();
    const epoch = buildSessionStarted({ ...stamp, source: 'pi-adapter.0a1b2c3de1' });
    expect(epoch?.source).toBe('pi-adapter.0a1b2c3de1');
    expect(epoch === null ? false : validateCaptureEvent(epoch)).toBe(true);
    for (const source of [
      'pi-adapter',
      'pi',
      'pi-adapter.ABCDEF12',
      'pi-adapter.0a1b2c3',
      'pi-adapter.0a1b2c3d1e2f3e4',
      `pi-adapter.0a1b2c3d${'9'.repeat(13)}`,
    ]) {
      expect(buildSessionStarted({ ...stamp, source })).toBeNull();
    }
  });

  it('rejects malformed stamps and secret-looking identifiers', () => {
    const token = ['sk', 'x'.repeat(20)].join('-');
    expect(buildSessionStarted({ ...stamp, sessionId: token })).toBeNull();
    expect(buildSessionStarted({ ...stamp, sessionId: '' })).toBeNull();
    expect(buildSessionStarted({ ...stamp, seq: -1 })).toBeNull();
    expect(buildSessionStarted({ ...stamp, seq: 1.5 })).toBeNull();
    expect(buildSessionStarted({ ...stamp, occurredAt: '2026-02-03 12:00:05' })).toBeNull();
    expect(buildSessionStarted({ ...stamp, occurredAt: '2026-02-03T12:00:05' })).toBeNull();
  });
});

describe('tool outcome mapping', () => {
  it('maps the documented isError flag and explicit cancellation', () => {
    expect(mapToolOutcome({ isError: false })).toEqual({
      eventType: 'TOOL_EXECUTED',
      outcome: 'OK',
    });
    expect(mapToolOutcome({ isError: true })).toEqual({
      eventType: 'TOOL_FAILED',
      outcome: 'ERROR',
    });
    expect(mapToolOutcome({ isError: true, cancelled: true })).toEqual({
      eventType: 'TOOL_FAILED',
      outcome: 'CANCELLED',
    });
  });

  it('returns null for unknown payload shapes', () => {
    expect(mapToolOutcome({})).toBeNull();
    expect(mapToolOutcome(null)).toBeNull();
    expect(mapToolOutcome('tool_execution_end')).toBeNull();
    expect(mapToolOutcome([])).toBeNull();
    expect(mapToolOutcome({ isError: 'yes' })).toBeNull();
    expect(mapToolOutcome({ isError: true, cancelled: 'yes' })).toEqual({
      eventType: 'TOOL_FAILED',
      outcome: 'ERROR',
    });
  });
});

describe('tool and file events', () => {
  it('redacts and bounds tool names, path refs and counts', () => {
    const token = ['sk', 'y'.repeat(20)].join('-');
    const paths = Array.from({ length: 25 }, (_, index) => `src/f${index}.ts`);
    const counts: Record<string, number> = {};
    for (let index = 0; index < 13; index += 1)
      counts[`k${String(index).padStart(2, '0')}`] = index;
    const event = buildToolEvent('TOOL_EXECUTED', {
      stamp,
      toolName: `read-${token}`,
      outcome: 'OK',
      durationMs: MAX_DURATION_MS + 5000,
      pathRefs: paths,
      counts,
    });
    expect(event).not.toBeNull();
    expect(event?.tool_name).toBe('read-[REDACTED]');
    expect(event?.path_refs?.length).toBe(MAX_PATH_REFS);
    expect(Object.keys(event?.counts ?? {}).length).toBe(10);
    expect(event?.duration_ms).toBe(MAX_DURATION_MS);
    expect(serialized(event as CaptureEvent)).not.toContain(token);
  });

  it('drops absolute path refs and events over the serialized limit', () => {
    const absolute = buildToolEvent('TOOL_EXECUTED', {
      stamp,
      toolName: 'read',
      outcome: 'OK',
      durationMs: 5,
      pathRefs: ['/etc/passwd', '../outside.ts', 'src/ok.ts'],
      counts: {},
    });
    expect(absolute?.path_refs).toEqual(['src/ok.ts']);
    const huge = buildToolEvent('TOOL_EXECUTED', {
      stamp,
      toolName: 't'.repeat(5000),
      outcome: 'OK',
      durationMs: 1,
      pathRefs: [],
      counts: {},
    });
    expect(huge).toBeNull();
  });

  it('enforces the 4096-byte serialized event cap at the exact boundary', () => {
    let lastAccepted = 0;
    for (let length = 1; length < 5000; length += 1) {
      const event = buildToolEvent('TOOL_EXECUTED', {
        stamp,
        toolName: 'a'.repeat(length),
        outcome: 'OK',
        durationMs: 1,
        pathRefs: [],
      });
      if (event === null) break;
      lastAccepted = length;
    }
    const atCap = buildToolEvent('TOOL_EXECUTED', {
      stamp,
      toolName: 'a'.repeat(lastAccepted),
      outcome: 'OK',
      durationMs: 1,
      pathRefs: [],
    });
    expect(atCap).not.toBeNull();
    expect(new TextEncoder().encode(serialized(atCap as CaptureEvent)).length).toBe(4096);
    expect(
      buildToolEvent('TOOL_EXECUTED', {
        stamp,
        toolName: 'a'.repeat(lastAccepted + 1),
        outcome: 'OK',
        durationMs: 1,
        pathRefs: [],
      }),
    ).toBeNull();
  });

  it('builds FILE_CHANGED for one relative path and rejects empty or unsafe input', () => {
    const event = buildFileChanged(stamp, 'src/example.py');
    expect(event?.event_type).toBe('FILE_CHANGED');
    expect(event?.path_refs).toEqual(['src/example.py']);
    expect(event?.counts).toEqual({ files: 1 });
    expect(buildFileChanged(stamp, '/etc/passwd')).toBeNull();
    expect(buildFileChanged(stamp, '../escape.ts')).toBeNull();
    expect(buildFileChanged(stamp, '')).toBeNull();
  });

  it('rejects forged events with extra content fields', () => {
    const base = buildToolEvent('TOOL_EXECUTED', {
      stamp,
      toolName: 'read',
      outcome: 'OK',
      durationMs: 5,
      pathRefs: ['src/ok.ts'],
      counts: { files: 1 },
    });
    expect(base).not.toBeNull();
    const forged = { ...(base as CaptureEvent), output: 'marker' } as CaptureEvent;
    expect(validateCaptureEvent(forged)).toBe(false);
    expect(validateCaptureEvent({ ...(base as CaptureEvent), source: 'pi' })).toBe(false);
    expect(validateCaptureEvent({ ...(base as CaptureEvent), outcome: 'ERROR' })).toBe(false);
  });
});
