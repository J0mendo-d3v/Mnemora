import { describe, expect, it } from 'vitest';
import { installLifecycleCapture } from '../src/lifecycle';
import { footerStatusText, PendingTracker } from '../src/pending';
import { FakeTime } from './fake-time';
import { FakeClient, unavailable } from './support/fake-client';
import { FakeContext, FakeHost } from './support/fake-host';
import {
  CountingIdSource,
  FakeProbe,
  observerConfig,
  RecordingSink,
  type ProbeMode,
} from './support/lifecycle-fixtures';
import { sampleVerdictListWith } from './support/tool-samples';

function setup(list?: (client: FakeClient) => void) {
  const time = new FakeTime();
  const client = new FakeClient();
  if (list !== undefined) list(client);
  const tracker = new PendingTracker({ client, clock: time });
  return { time, client, tracker };
}

function deferred(): { promise: Promise<unknown>; resolve: (value: unknown) => void } {
  let resolve: (value: unknown) => void = () => undefined;
  const promise = new Promise<unknown>((res) => {
    resolve = res;
  });
  return { promise, resolve: (value: unknown) => resolve(value) };
}

function setupLifecycle(options: { probeMode?: ProbeMode } = {}) {
  const host = new FakeHost();
  const time = new FakeTime();
  const sink = new RecordingSink();
  const probe = new FakeProbe();
  probe.mode = options.probeMode ?? 'ok';
  const client = new FakeClient();
  const tracker = new PendingTracker({ client, clock: time });
  installLifecycleCapture(host, {
    config: observerConfig(),
    sink,
    client: probe,
    clock: time,
    timer: time,
    idSource: new CountingIdSource(),
    pending: tracker,
  });
  const ctx = new FakeContext();
  return { host, time, sink, probe, client, tracker, ctx };
}

describe('PendingTracker refresh and cache', () => {
  it('lists PROPOSED verdicts with limit 100, caches recommendation and caps the display', async () => {
    const { client, tracker } = setup((fake) => {
      fake.handlers.advisorListVerdicts = async () => ({
        ok: true,
        value: sampleVerdictListWith(150, 100, `  warn\n${'r'.repeat(260)}`),
      });
    });

    const summary = await tracker.refresh();

    expect(client.callsOf('advisorListVerdicts')).toEqual([['PROPOSED', 100]]);
    expect(summary).toEqual({ count: 150, display: '99+' });
    expect(tracker.current()).toEqual({ count: 150, display: '99+' });
    const cached = tracker.verdict('ver-1');
    expect(cached?.impact).toBe('LOW');
    expect(cached?.intervention_level).toBe('OBSERVATION');
    expect(cached?.recommendation.length).toBe(200);
    expect(cached?.recommendation).not.toContain('\n');
    expect(tracker.verdict('missing')).toBeUndefined();
  });

  it('reports small counts without the cap', async () => {
    const { tracker } = setup((fake) => {
      fake.handlers.advisorListVerdicts = async () => ({
        ok: true,
        value: sampleVerdictListWith(3, 3),
      });
    });
    expect(await tracker.refresh()).toEqual({ count: 3, display: '3' });
    expect(tracker.current()?.display).toBe('3');
  });
});

describe('PendingTracker throttling', () => {
  it('never refreshes more often than once per 10 seconds', async () => {
    const { time, client, tracker } = setup((fake) => {
      fake.handlers.advisorListVerdicts = async () => ({
        ok: true,
        value: sampleVerdictListWith(1, 1),
      });
    });

    await tracker.refresh();
    await tracker.refresh();
    expect(client.methods().filter((m) => m === 'advisorListVerdicts').length).toBe(1);

    await time.advance(9_999);
    await tracker.refresh();
    expect(client.methods().filter((m) => m === 'advisorListVerdicts').length).toBe(1);

    await time.advance(1);
    await tracker.refresh();
    expect(client.methods().filter((m) => m === 'advisorListVerdicts').length).toBe(2);
  });
});

describe('PendingTracker resilience', () => {
  it('never throws, keeps the last summary on failure and accepts custom intervals', async () => {
    const time = new FakeTime();
    const client = new FakeClient();
    client.handlers.advisorListVerdicts = async () => ({
      ok: true,
      value: sampleVerdictListWith(2, 2),
    });
    const tracker = new PendingTracker({ client, clock: time, minIntervalMs: 100 });
    await tracker.refresh();

    client.handlers.advisorListVerdicts = async () => unavailable();
    await time.advance(100);
    expect(await tracker.refresh()).toEqual({ count: 2, display: '2' });

    client.throwAll = true;
    await time.advance(100);
    expect(await tracker.refresh()).toEqual({ count: 2, display: '2' });
  });
});

describe('lifecycle pending footer and notification', () => {
  it('refreshes non-blockingly at session start, updates the footer and notifies once', async () => {
    const { host, time, client, ctx } = setupLifecycle();
    const gate = deferred();
    client.handlers.advisorListVerdicts = () => gate.promise;

    await host.emit('session_start', { reason: 'startup' }, ctx);
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: ok']);
    expect(client.callsOf('advisorListVerdicts')).toEqual([['PROPOSED', 100]]);

    gate.resolve({ ok: true, value: sampleVerdictListWith(2, 2) });
    await time.flush();
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: ok', 'mnemora: pending 2']);
    expect(ctx.ui.notifications).toEqual([
      { message: '2 pending verdict(s): /mnemora:pending', level: 'info' },
    ]);
    expect(ctx.ui.statuses.every((call) => call.key === 'mnemora')).toBe(true);
  });

  it('does not notify at session start when there are no pending verdicts', async () => {
    const { host, time, client, ctx } = setupLifecycle();
    client.handlers.advisorListVerdicts = async () => ({
      ok: true,
      value: sampleVerdictListWith(0, 0),
    });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: ok']);
    expect(ctx.ui.notifications).toEqual([]);
  });

  it('keeps degraded text when pending is known and clears status on shutdown', async () => {
    const { host, time, client, ctx } = setupLifecycle({ probeMode: 'fail' });
    const gate = deferred();
    client.handlers.advisorListVerdicts = () => gate.promise;
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    expect(ctx.ui.statusTexts().at(-1)).toBe('mnemora: degraded');

    gate.resolve({ ok: true, value: sampleVerdictListWith(150, 100) });
    await time.flush();
    expect(ctx.ui.statusTexts().at(-1)).toBe('mnemora: degraded');
    expect(ctx.ui.statusTexts()).not.toContain('mnemora: pending 99+');
    expect(ctx.ui.notifications.at(-1)).toEqual({
      message: '150 pending verdict(s): /mnemora:pending',
      level: 'info',
    });

    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    expect(ctx.ui.statusTexts().at(-1)).toBeUndefined();
  });
});

describe('footerStatusText', () => {
  it('renders ok/pending, degraded and off labels', () => {
    expect(footerStatusText('ok', null)).toBe('mnemora: ok');
    expect(footerStatusText('ok', { count: 0, display: '0' })).toBe('mnemora: ok');
    expect(footerStatusText('ok', { count: 3, display: '3' })).toBe('mnemora: pending 3');
    expect(footerStatusText('ok', { count: 150, display: '99+' })).toBe('mnemora: pending 99+');
    expect(footerStatusText('degraded', { count: 3, display: '3' })).toBe('mnemora: degraded');
    expect(footerStatusText('off', { count: 3, display: '3' })).toBe('mnemora: off');
  });
});
