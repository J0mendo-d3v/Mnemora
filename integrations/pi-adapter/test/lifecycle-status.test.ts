import { describe, expect, it } from 'vitest';
import { installLifecycleCapture } from '../src/lifecycle';
import { FakeTime } from './fake-time';
import { FakeContext, FakeHost } from './support/fake-host';
import {
  CountingIdSource,
  FakeProbe,
  observerConfig,
  RecordingSink,
  type ProbeMode,
} from './support/lifecycle-fixtures';
import { TrackingTimer } from './support/tracking-timer';

function setupStatus(options: { probeMode?: ProbeMode } = {}) {
  const host = new FakeHost();
  const time = new FakeTime();
  const timer = new TrackingTimer(time);
  const sink = new RecordingSink();
  const probe = new FakeProbe();
  probe.mode = options.probeMode ?? 'ok';
  const ctx = new FakeContext();
  installLifecycleCapture(host, {
    config: observerConfig(),
    sink,
    client: probe,
    clock: time,
    timer,
    idSource: new CountingIdSource(),
  });
  return { host, time, timer, sink, probe, ctx };
}

async function toolEnd(host: FakeHost, ctx: FakeContext, id: string): Promise<void> {
  await host.emit('tool_execution_end', { toolCallId: id, toolName: 'read', isError: false }, ctx);
}

describe('lifecycle footer status derivation', () => {
  it('flips to degraded when the sink becomes unhealthy mid-session and recovers on health', async () => {
    const { host, time, timer, sink, ctx } = setupStatus();
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: ok']);
    expect(ctx.ui.notifications).toEqual([]);
    expect(timer.activeCount).toBe(0);

    sink.healthStatus = 'degraded';
    await toolEnd(host, ctx, 'c1');
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: ok', 'mnemora: degraded']);
    expect(ctx.ui.notifications).toEqual([
      { message: 'Mnemora backend unavailable', level: 'warning' },
    ]);

    await toolEnd(host, ctx, 'c2');
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: ok', 'mnemora: degraded']);
    expect(ctx.ui.notifications).toHaveLength(1);

    sink.healthStatus = 'ok';
    await toolEnd(host, ctx, 'c3');
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: ok', 'mnemora: degraded', 'mnemora: ok']);
    expect(ctx.ui.notifications).toEqual([
      { message: 'Mnemora backend unavailable', level: 'warning' },
      { message: 'Mnemora backend recovered', level: 'info' },
    ]);
    expect(timer.activeCount).toBe(0);
  });

  it('re-probes every 30 seconds only while degraded and stops after recovery', async () => {
    const { host, time, timer, probe, ctx } = setupStatus({ probeMode: 'fail' });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: ok', 'mnemora: degraded']);
    expect(ctx.ui.notifications).toHaveLength(1);
    expect(probe.calls).toBe(1);
    expect(timer.activeCount).toBe(1);

    probe.mode = 'ok';
    await time.advance(29_999);
    await time.flush();
    expect(probe.calls).toBe(1);
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: ok', 'mnemora: degraded']);

    await time.advance(1);
    await time.flush();
    expect(probe.calls).toBe(2);
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: ok', 'mnemora: degraded', 'mnemora: ok']);
    expect(ctx.ui.notifications).toEqual([
      { message: 'Mnemora backend unavailable', level: 'warning' },
      { message: 'Mnemora backend recovered', level: 'info' },
    ]);
    expect(timer.activeCount).toBe(0);

    await time.advance(120_000);
    await time.flush();
    expect(probe.calls).toBe(2);
    expect(ctx.ui.notifications).toHaveLength(2);
  });

  it('never schedules a re-probe timer while healthy', async () => {
    const { host, time, timer, probe, ctx } = setupStatus();
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    expect(timer.activeCount).toBe(0);
    await time.advance(120_000);
    await time.flush();
    expect(probe.calls).toBe(1);
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: ok']);
  });

  it('clears the pending re-probe timer at shutdown and ignores it afterwards', async () => {
    const { host, time, timer, probe, ctx } = setupStatus({ probeMode: 'fail' });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    expect(timer.activeCount).toBe(1);

    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    expect(timer.activeCount).toBe(0);
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: ok', 'mnemora: degraded', undefined]);

    await time.advance(120_000);
    await time.flush();
    expect(probe.calls).toBe(1);
  });

  it('keeps re-probing while a degraded backend probe stays unavailable', async () => {
    const { host, time, timer, probe, ctx } = setupStatus({ probeMode: 'fail' });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    expect(timer.activeCount).toBe(1);

    await time.advance(30_000);
    await time.flush();
    expect(probe.calls).toBe(2);
    expect(ctx.ui.notifications).toHaveLength(1);
    expect(timer.activeCount).toBe(1);

    await time.advance(30_000);
    await time.flush();
    expect(probe.calls).toBe(3);
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: ok', 'mnemora: degraded']);
    expect(ctx.ui.notifications).toHaveLength(1);
  });

  it('derives degraded from the sink health after a failed shutdown flush and still clears the footer', async () => {
    const { host, time, sink, ctx } = setupStatus();
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    sink.throwOnFlush = true;
    sink.healthStatus = 'degraded';
    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    await time.flush();
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: ok', 'mnemora: degraded', undefined]);
    expect(ctx.ui.notifications).toEqual([
      { message: 'Mnemora backend unavailable', level: 'warning' },
    ]);
  });

  it('keeps the footer off without timers when sending is disabled', async () => {
    const host = new FakeHost();
    const time = new FakeTime();
    const timer = new TrackingTimer(time);
    const sink = new RecordingSink();
    const probe = new FakeProbe();
    const ctx = new FakeContext();
    installLifecycleCapture(host, {
      config: observerConfig({ MNEMORA_ADAPTER_MODE: 'off' }),
      sink,
      client: probe,
      clock: time,
      timer,
      idSource: new CountingIdSource(),
    });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: off']);
    expect(timer.activeCount).toBe(0);
    await time.advance(120_000);
    await time.flush();
    expect(probe.calls).toBe(0);
  });
});
