import { describe, expect, it } from 'vitest';
import type { CaptureEventsRequest, CaptureEventsResponse } from '../src/contracts';
import type { Result } from '../src/client';
import { installLifecycleCapture } from '../src/lifecycle';
import { Flusher } from '../src/sender';
import { FakeHost } from './support/fake-host';
import { FakeTime } from './fake-time';
import {
  CountingIdSource,
  FakeProbe,
  observerConfig,
  readyOk,
  readyUnavailable,
  setupLifecycle,
} from './support/lifecycle-fixtures';
import { FakeContext } from './support/fake-host';

describe('lifecycle error containment', () => {
  it('swallows a throwing sink on enqueue and counts it', async () => {
    const host = new FakeHost();
    const time = new FakeTime();
    const ctx = new FakeContext();
    const config = observerConfig();
    const lifecycle = installLifecycleCapture(host, {
      config,
      sink: {
        enqueue: () => {
          throw new Error('queue down');
        },
        flush: () => Promise.resolve(),
      },
      client: new FakeProbe(),
      clock: time,
      timer: time,
      idSource: new CountingIdSource(),
    });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await host.emit(
      'tool_execution_end',
      { toolCallId: 'c1', toolName: 'read', isError: false },
      ctx,
    );
    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    expect(host.handlerErrors).toEqual([]);
    expect(lifecycle.stats().errors).toBeGreaterThanOrEqual(3);
    expect(lifecycle.stats().dropped).toBe(0);
  });

  it('swallows a rejecting ready probe and reports degraded', async () => {
    const { host, time, lifecycle, ctx } = setupLifecycle({ probeMode: 'reject' });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    expect(host.handlerErrors).toEqual([]);
    expect(lifecycle.stats().errors).toBe(1);
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: ok', 'mnemora: degraded']);
    expect(ctx.ui.notifications).toHaveLength(1);
  });

  it('bounds a hanging shutdown flush to the configured deadline', async () => {
    const { host, time, sink, config, ctx } = setupLifecycle({
      env: { MNEMORA_SHUTDOWN_DEADLINE_MS: '250' },
    });
    sink.hangOnFlush = true;
    await host.emit('session_start', { reason: 'startup' }, ctx);
    const pending = host.emit('session_shutdown', { reason: 'quit' }, ctx);
    await time.advance(config.limits.shutdownDeadlineMs);
    await pending;
    expect(host.handlerErrors).toEqual([]);
    expect(time.now()).toBe(250);
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: ok', undefined]);
    sink.releaseFlushes();
  });

  it('honors the real flusher deadline when the backend hangs', async () => {
    const time = new FakeTime();
    const host = new FakeHost();
    const ctx = new FakeContext();
    const config = observerConfig({ MNEMORA_SHUTDOWN_DEADLINE_MS: '200' });
    const calls: CaptureEventsRequest[] = [];
    const hanging = {
      postCaptureEvents(batch: CaptureEventsRequest): Promise<Result<CaptureEventsResponse>> {
        calls.push(batch);
        return new Promise<Result<CaptureEventsResponse>>(() => undefined);
      },
    };
    const flusher = new Flusher({ config, client: hanging, clock: time, timer: time });
    const lifecycle = installLifecycleCapture(host, {
      config,
      sink: flusher,
      client: new FakeProbe(),
      clock: time,
      timer: time,
      idSource: new CountingIdSource(),
    });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    const pending = host.emit('session_shutdown', { reason: 'quit' }, ctx);
    await time.advance(200);
    await pending;
    expect(host.handlerErrors).toEqual([]);
    expect(time.now()).toBeLessThanOrEqual(200);
    expect(calls).toHaveLength(1);
    expect(calls[0]?.events.map((event) => event.event_type)).toEqual([
      'SESSION_STARTED',
      'SESSION_ENDED',
    ]);
    expect(lifecycle.stats().errors).toBe(0);
  });

  it('counts a rejected shutdown flush and never throws', async () => {
    const { host, time, sink, lifecycle, ctx } = setupLifecycle();
    sink.throwOnFlush = true;
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    await time.flush();
    expect(host.handlerErrors).toEqual([]);
    expect(lifecycle.stats().errors).toBe(1);
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: ok', undefined]);
  });
});

describe('lifecycle invalid events and stale probes', () => {
  it('drops events that fail validation and counts them', async () => {
    const { host, sink, lifecycle, ctx } = setupLifecycle();
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await host.emit(
      'tool_execution_end',
      { toolCallId: 'c1', toolName: 't'.repeat(5000), isError: false },
      ctx,
    );
    expect(sink.types()).toEqual(['SESSION_STARTED']);
    expect(sink.seqs()).toEqual([0]);
    expect(lifecycle.stats().dropped).toBe(1);
    expect(host.handlerErrors).toEqual([]);
  });

  it('ignores a late ready result after shutdown and after a newer session', async () => {
    const { host, time, probe, ctx } = setupLifecycle({ probeMode: 'pending' });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    probe.resolvePending(readyOk);
    await time.flush();
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: ok', undefined]);
    expect(ctx.ui.notifications).toEqual([]);

    const second = setupLifecycle({ probeMode: 'pending' });
    await second.host.emit('session_start', { reason: 'startup' }, second.ctx);
    second.probe.mode = 'ok';
    await second.host.emit('session_start', { reason: 'reload' }, second.ctx);
    await second.time.flush();
    second.probe.resolvePending(readyUnavailable);
    await second.time.flush();
    expect(second.ctx.ui.statusTexts()).toEqual(['mnemora: ok']);
    expect(second.ctx.ui.notifications).toEqual([]);
  });
});
