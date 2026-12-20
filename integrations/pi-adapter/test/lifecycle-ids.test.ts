import { describe, expect, it } from 'vitest';
import { validateCaptureEvent } from '../src/events';
import { adapterSource, type IdSource } from '../src/ids';
import { installLifecycleCapture } from '../src/lifecycle';
import { looksLikeSecret } from '../src/redact';
import { FakeTime } from './fake-time';
import { FakeContext, FakeHost } from './support/fake-host';
import {
  CountingIdSource,
  FakeProbe,
  observerConfig,
  RecordingSink,
  SequenceIdSource,
} from './support/lifecycle-fixtures';

const SOURCE_PATTERN = /^[A-Za-z0-9._:-]{1,32}$/;

function setupWithIds(ids: IdSource) {
  const host = new FakeHost();
  const time = new FakeTime();
  const sink = new RecordingSink();
  const probe = new FakeProbe();
  const ctx = new FakeContext();
  installLifecycleCapture(host, {
    config: observerConfig(),
    sink,
    client: probe,
    clock: time,
    timer: time,
    idSource: ids,
  });
  return { host, time, sink, probe, ctx };
}

function keysOf(events: readonly { session_id: string; source: string; seq: number }[]): string[] {
  return events.map((event) => `${event.session_id}:${event.source}:${event.seq}`);
}

function mulberry32(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

describe('lifecycle capture identity', () => {
  it('continues the sequence for the same session id across shutdown and reload/resume/fork', async () => {
    const { host, sink, ctx } = setupWithIds(new CountingIdSource());
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await host.emit(
      'tool_execution_end',
      { toolCallId: 'c1', toolName: 'read', isError: false },
      ctx,
    );
    await host.emit('session_shutdown', { reason: 'reload' }, ctx);
    await host.emit('session_start', { reason: 'reload' }, ctx);
    await host.emit('session_shutdown', { reason: 'resume' }, ctx);
    await host.emit('session_start', { reason: 'resume' }, ctx);
    await host.emit('session_shutdown', { reason: 'fork' }, ctx);
    await host.emit('session_start', { reason: 'fork' }, ctx);

    expect(sink.seqs()).toEqual([0, 1, 2, 3, 4, 5, 6, 7]);
    expect(new Set(sink.events.map((event) => event.session_id))).toEqual(new Set(['sess-1']));
    expect(new Set(sink.events.map((event) => event.source)).size).toBe(1);
    const keys = keysOf(sink.events);
    expect(new Set(keys).size).toBe(keys.length);
  });

  it('gives two extension instances with the same session id disjoint sources', async () => {
    const first = setupWithIds(new CountingIdSource('pi-fallback', '0a1b2c3d'));
    await first.host.emit('session_start', { reason: 'startup' }, first.ctx);
    await first.host.emit('session_shutdown', { reason: 'quit' }, first.ctx);

    const second = setupWithIds(new CountingIdSource('pi-fallback', '0f1e2d3c'));
    await second.host.emit('session_start', { reason: 'startup' }, second.ctx);
    await second.host.emit('session_shutdown', { reason: 'quit' }, second.ctx);

    expect(first.sink.seqs()).toEqual([0, 1]);
    expect(second.sink.seqs()).toEqual([0, 1]);
    expect(first.sink.events.map((event) => event.source)).toEqual([
      'pi-adapter.0a1b2c3d',
      'pi-adapter.0a1b2c3d',
    ]);
    expect(second.sink.events.map((event) => event.source)).toEqual([
      'pi-adapter.0f1e2d3c',
      'pi-adapter.0f1e2d3c',
    ]);
    const firstKeys = new Set(keysOf(first.sink.events));
    for (const key of keysOf(second.sink.events)) expect(firstKeys.has(key)).toBe(false);
  });

  it('generates a fresh fallback session id per start when the host id is unavailable or invalid', async () => {
    const ids = new SequenceIdSource('pi-gen', '0a1b2c3d');
    const { host, sink, ctx } = setupWithIds(ids);
    const secretLike = ['sk', 'z'.repeat(20)].join('-');

    ctx.sessionId = null;
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    ctx.sessionId = secretLike;
    await host.emit('session_start', { reason: 'resume' }, ctx);
    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    ctx.sessionId = 'x'.repeat(129);
    await host.emit('session_start', { reason: 'fork' }, ctx);

    expect(ids.calls).toBe(3);
    expect(sink.events.map((event) => event.session_id)).toEqual([
      'pi-gen-1',
      'pi-gen-1',
      'pi-gen-2',
      'pi-gen-2',
      'pi-gen-3',
    ]);
    expect(sink.seqs()).toEqual([0, 1, 0, 1, 0]);
    const keys = keysOf(sink.events);
    expect(new Set(keys).size).toBe(keys.length);
  });

  it('increments the source epoch on counter eviction and restarts evicted sessions at seq 0', async () => {
    const { host, sink, ctx } = setupWithIds(new CountingIdSource('pi-fallback', '0a1b2c3d'));
    for (let index = 0; index < 64; index += 1) {
      ctx.sessionId = `sess-${index}`;
      await host.emit('session_start', { reason: 'startup' }, ctx);
    }
    expect(sink.events.slice(0, 64).every((event) => event.source === 'pi-adapter.0a1b2c3d')).toBe(
      true,
    );

    ctx.sessionId = 'sess-64';
    await host.emit('session_start', { reason: 'startup' }, ctx);
    expect(sink.events[64]?.source).toBe('pi-adapter.0a1b2c3de1');
    expect(sink.events[64]?.seq).toBe(0);

    ctx.sessionId = 'sess-0';
    await host.emit('session_start', { reason: 'resume' }, ctx);
    const restarted = sink.events[65];
    expect(restarted?.session_id).toBe('sess-0');
    expect(restarted?.source).toBe('pi-adapter.0a1b2c3de2');
    expect(restarted?.seq).toBe(0);

    for (const event of sink.events) {
      expect(event.source).toMatch(SOURCE_PATTERN);
      expect(event.source.length).toBeLessThanOrEqual(32);
      expect(looksLikeSecret(event.source)).toBe(false);
    }
    const keys = keysOf(sink.events);
    expect(new Set(keys).size).toBe(keys.length);
  });

  it('keeps generated sources inside the backend identifier pattern and never secret-like', () => {
    for (const epoch of [0, 1, 42, 999_999_999_999, 1_000_000_000_000_000]) {
      const source = adapterSource('0a1b2c3d', epoch);
      expect(source).toMatch(SOURCE_PATTERN);
      expect(source.length).toBeLessThanOrEqual(32);
      expect(looksLikeSecret(source)).toBe(false);
    }
    expect(adapterSource('0a1b2c3d', 0)).toBe('pi-adapter.0a1b2c3d');
    expect(adapterSource('0a1b2c3d', 1)).toBe('pi-adapter.0a1b2c3de1');
    // A non-hex or overlong injected nonce is normalized to 8 lowercase hex chars.
    expect(adapterSource('SK-ABC-123', 0)).toMatch(SOURCE_PATTERN);
    expect(adapterSource('SK-ABC-123', 0)).toHaveLength(19);
  });

  it('never repeats (session_id, source, seq) over a long randomized lifecycle', async () => {
    const random = mulberry32(0x5eed);
    const pool = ['sess-a', 'sess-b', 'sess-c', 'sess-d'];
    const { host, sink, ctx } = setupWithIds(new CountingIdSource('pi-fallback', '0a1b2c3d'));
    let current: string | null = null;

    for (let step = 0; step < 600; step += 1) {
      const roll = random();
      if (current === null || roll < 0.15) {
        current = pool[Math.floor(random() * pool.length)] ?? 'sess-a';
        ctx.sessionId = current;
        await host.emit('session_start', { reason: 'startup' }, ctx);
      } else if (roll < 0.25) {
        await host.emit('session_shutdown', { reason: 'quit' }, ctx);
        current = null;
      } else if (roll < 0.35) {
        await host.emit(
          'session_compact',
          { reason: 'manual', fromExtension: false, willRetry: false },
          ctx,
        );
      } else {
        await host.emit(
          'tool_execution_end',
          { toolCallId: `c${step}`, toolName: 'read', isError: random() < 0.2 },
          ctx,
        );
      }
    }

    expect(sink.events.length).toBeGreaterThan(100);
    for (const event of sink.events) expect(validateCaptureEvent(event)).toBe(true);
    const keys = keysOf(sink.events);
    expect(new Set(keys).size).toBe(keys.length);
  });
});
