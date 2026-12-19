import { describe, expect, it } from 'vitest';
import { installLifecycleCapture } from '../src/lifecycle';
import { FakeContext, FakeHost } from './support/fake-host';
import { FakeTime } from './fake-time';
import {
  CountingIdSource,
  FakeProbe,
  observerConfig,
  RecordingSink,
  readyOk,
  type ProbeMode,
} from './support/lifecycle-fixtures';

interface SetupOptions {
  readonly env?: Record<string, string | undefined>;
  readonly probeMode?: ProbeMode;
  readonly context?: ConstructorParameters<typeof FakeContext>[0];
}

function setup(options: SetupOptions = {}) {
  const host = new FakeHost();
  const time = new FakeTime();
  const sink = new RecordingSink();
  const probe = new FakeProbe();
  probe.mode = options.probeMode ?? 'ok';
  const ids = new CountingIdSource('pi-fallback');
  const config = observerConfig(options.env ?? {});
  const lifecycle = installLifecycleCapture(host, {
    config,
    sink,
    client: probe,
    clock: time,
    timer: time,
    idSource: ids,
  });
  const ctx = new FakeContext(options.context);
  return { host, time, sink, probe, ids, config, lifecycle, ctx };
}

describe('lifecycle registration', () => {
  it('registers exactly the intended observer hooks and nothing else', () => {
    const { host } = setup();
    expect(host.eventNames()).toEqual([
      'session_start',
      'tool_execution_start',
      'tool_execution_end',
      'session_before_compact',
      'session_compact',
      'session_shutdown',
    ]);
    expect(host.tools).toEqual([]);
    expect(host.commands).toEqual([]);
  });
});

describe('lifecycle session start', () => {
  it('emits SESSION_STARTED and sets the footer ok without awaiting the probe', async () => {
    const { host, time, sink, probe, ctx } = setup({ probeMode: 'pending' });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    expect(sink.events.map((event) => [event.event_type, event.seq])).toEqual([
      ['SESSION_STARTED', 0],
    ]);
    expect(sink.events[0]?.session_id).toBe('sess-1');
    expect(ctx.ui.statuses).toEqual([{ key: 'mnemora', text: 'mnemora: ok' }]);
    expect(ctx.ui.notifications).toEqual([]);
    expect(probe.calls).toBe(1);
    probe.resolvePending(readyOk);
    await time.flush();
    expect(ctx.ui.statuses).toEqual([{ key: 'mnemora', text: 'mnemora: ok' }]);
    expect(ctx.ui.notifications).toEqual([]);
    expect(ctx.ui.statuses.every((call) => call.key === 'mnemora')).toBe(true);
  });

  it('notifies once per ok->degraded and degraded->ok transition', async () => {
    const { host, time, probe, ctx } = setup();
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: ok']);
    expect(ctx.ui.notifications).toEqual([]);

    probe.mode = 'fail';
    await host.emit('session_start', { reason: 'reload' }, ctx);
    await time.flush();
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: ok', 'mnemora: degraded']);
    expect(ctx.ui.notifications).toEqual([
      { message: 'Mnemora backend unavailable', level: 'warning' },
    ]);

    await host.emit('session_start', { reason: 'reload' }, ctx);
    await time.flush();
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: ok', 'mnemora: degraded']);
    expect(ctx.ui.notifications).toHaveLength(1);

    probe.mode = 'ok';
    await host.emit('session_start', { reason: 'resume' }, ctx);
    await time.flush();
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: ok', 'mnemora: degraded', 'mnemora: ok']);
    expect(ctx.ui.notifications).toEqual([
      { message: 'Mnemora backend unavailable', level: 'warning' },
      { message: 'Mnemora backend recovered', level: 'info' },
    ]);

    await host.emit('session_start', { reason: 'resume' }, ctx);
    await time.flush();
    expect(ctx.ui.notifications).toHaveLength(2);
  });

  it('requests a fresh fallback session id on every start when the session manager is unavailable', async () => {
    const { host, time, sink, ids, ctx } = setup();
    ctx.sessionId = null;
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await host.emit('session_start', { reason: 'reload' }, ctx);
    await time.flush();
    expect(ids.calls).toBe(2);
    // The counting stub returns the same id twice, so the second start resumes
    // that id's sequence instead of restarting at 0.
    expect(sink.seqs()).toEqual([0, 1]);
    expect(sink.events.every((event) => event.source === 'pi-adapter.0a1b2c3d')).toBe(true);
  });
});

describe('lifecycle compaction', () => {
  it('emits SESSION_COMPACTED once per compaction across both compaction hooks', async () => {
    const { host, time, sink, ctx } = setup();
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await host.emit('session_before_compact', { reason: 'manual', willRetry: false }, ctx);
    await host.emit(
      'session_compact',
      { reason: 'manual', fromExtension: false, willRetry: false },
      ctx,
    );
    await host.emit(
      'session_compact',
      { reason: 'manual', fromExtension: false, willRetry: false },
      ctx,
    );
    await time.flush();
    expect(sink.types()).toEqual(['SESSION_STARTED', 'SESSION_COMPACTED']);
    expect(sink.seqs()).toEqual([0, 1]);

    await host.emit('session_before_compact', { reason: 'threshold', willRetry: false }, ctx);
    await host.emit(
      'session_compact',
      { reason: 'threshold', fromExtension: false, willRetry: false },
      ctx,
    );
    await time.flush();
    expect(sink.types()).toEqual(['SESSION_STARTED', 'SESSION_COMPACTED', 'SESSION_COMPACTED']);
    expect(sink.seqs()).toEqual([0, 1, 2]);
  });
});

describe('lifecycle shutdown', () => {
  it('emits SESSION_ENDED, flushes within the deadline and clears the status line', async () => {
    const { host, time, sink, config, ctx } = setup({
      env: { MNEMORA_SHUTDOWN_DEADLINE_MS: '300' },
    });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    await time.flush();
    expect(sink.types()).toEqual(['SESSION_STARTED', 'SESSION_ENDED']);
    expect(sink.seqs()).toEqual([0, 1]);
    expect(config.limits.shutdownDeadlineMs).toBe(300);
    expect(sink.flushes).toEqual([300]);
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: ok', undefined]);
    expect(host.handlerErrors).toEqual([]);
  });

  it('restarts seq at 0 for a new session id and is reproducible with a deterministic id source', async () => {
    const first = setup();
    await first.host.emit('session_start', { reason: 'startup' }, first.ctx);
    await first.host.emit(
      'tool_execution_end',
      { toolCallId: 'c1', toolName: 'read', isError: false },
      first.ctx,
    );
    await first.host.emit('session_shutdown', { reason: 'quit' }, first.ctx);
    expect(first.sink.seqs()).toEqual([0, 1, 2]);

    const second = setup();
    await second.host.emit('session_start', { reason: 'startup' }, second.ctx);
    await second.host.emit(
      'tool_execution_end',
      { toolCallId: 'c1', toolName: 'read', isError: false },
      second.ctx,
    );
    await second.host.emit('session_shutdown', { reason: 'quit' }, second.ctx);
    const keysOf = (events: readonly { session_id: string; source: string; seq: number }[]) =>
      events.map((event) => `${event.session_id}:${event.source}:${event.seq}`);
    expect(keysOf(second.sink.events)).toEqual(keysOf(first.sink.events));

    const restarted = setup({ context: { sessionId: 'sess-2' } });
    await restarted.host.emit('session_start', { reason: 'startup' }, restarted.ctx);
    expect(restarted.sink.events[0]?.seq).toBe(0);
    expect(restarted.sink.events[0]?.session_id).toBe('sess-2');
  });
});

describe('lifecycle mode off', () => {
  it('only sets the footer off once and never probes or enqueues', async () => {
    const { host, time, sink, probe, ctx } = setup({ env: { MNEMORA_ADAPTER_MODE: 'off' } });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await host.emit('session_start', { reason: 'reload' }, ctx);
    await host.emit(
      'tool_execution_end',
      { toolCallId: 'c1', toolName: 'read', isError: false },
      ctx,
    );
    await host.emit(
      'session_compact',
      { reason: 'manual', fromExtension: false, willRetry: false },
      ctx,
    );
    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    await time.flush();
    expect(ctx.ui.statuses).toEqual([
      { key: 'mnemora', text: 'mnemora: off' },
      { key: 'mnemora', text: undefined },
    ]);
    expect(ctx.ui.notifications).toEqual([]);
    expect(probe.calls).toBe(0);
    expect(sink.events).toEqual([]);
    expect(sink.flushes).toEqual([]);
    expect(host.handlerErrors).toEqual([]);
  });

  it('treats a disabled configuration (invalid token) as off', async () => {
    const { host, time, sink, probe, config, ctx } = setup({
      env: { MNEMORA_API_TOKEN: 'short' },
    });
    expect(config.canSend).toBe(false);
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: off']);
    expect(probe.calls).toBe(0);
    expect(sink.events).toEqual([]);
  });
});
