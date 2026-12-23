import { describe, expect, it } from 'vitest';
import { registerCommands } from '../src/commands';
import { installLifecycleCapture } from '../src/lifecycle';
import { footerStatusText, PendingTracker, type PendingSummary } from '../src/pending';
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
import { runCommand } from './support/command-fixtures';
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

describe('PendingTracker forced refresh and failures', () => {
  it('bypasses the 10 s throttle with force and still throttles later normal refreshes', async () => {
    let total = 1;
    const { time, client, tracker } = setup((fake) => {
      fake.handlers.advisorListVerdicts = async () => ({
        ok: true,
        value: sampleVerdictListWith(total, total),
      });
    });

    await tracker.refresh();
    expect(tracker.current()?.count).toBe(1);
    total = 2;
    await tracker.refresh({ force: true });
    expect(tracker.current()?.count).toBe(2);
    expect(client.callsOf('advisorListVerdicts').length).toBe(2);

    total = 3;
    await tracker.refresh();
    expect(client.callsOf('advisorListVerdicts').length).toBe(2);
    expect(tracker.current()?.count).toBe(2);

    await time.advance(10_000);
    await tracker.refresh();
    expect(client.callsOf('advisorListVerdicts').length).toBe(3);
    expect(tracker.current()?.count).toBe(3);
  });

  it('schedules exactly one follow-up refresh when forced while a refresh is in flight', async () => {
    const { time, client, tracker } = setup();
    let calls = 0;
    const gate = deferred();
    client.handlers.advisorListVerdicts = () => {
      calls += 1;
      if (calls === 1) return gate.promise;
      return Promise.resolve({ ok: true, value: sampleVerdictListWith(2, 2) });
    };

    const first = tracker.refresh();
    const forcedOne = tracker.refresh({ force: true });
    const forcedTwo = tracker.refresh({ force: true });
    expect(calls).toBe(1);
    expect(forcedOne).toBe(forcedTwo);

    gate.resolve({ ok: true, value: sampleVerdictListWith(1, 1) });
    await first;
    await forcedOne;
    await time.flush();

    expect(calls).toBe(2);
    expect(tracker.current()).toEqual({ count: 2, display: '2' });
  });

  it('does not stamp lastAttemptAt on failure and keeps a 2 s failure backoff', async () => {
    let failing = false;
    let total = 2;
    const { time, client, tracker } = setup((fake) => {
      fake.handlers.advisorListVerdicts = async () => {
        if (failing) return unavailable();
        return { ok: true, value: sampleVerdictListWith(total, total) };
      };
    });

    await tracker.refresh();
    expect(client.callsOf('advisorListVerdicts').length).toBe(1);
    await time.advance(10_000);
    failing = true;
    expect(await tracker.refresh()).toEqual({ count: 2, display: '2' });
    expect(client.callsOf('advisorListVerdicts').length).toBe(2);

    await time.advance(1_999);
    await tracker.refresh();
    expect(client.callsOf('advisorListVerdicts').length).toBe(2);

    await time.advance(1);
    failing = false;
    total = 5;
    expect(await tracker.refresh()).toEqual({ count: 5, display: '5' });
    expect(client.callsOf('advisorListVerdicts').length).toBe(3);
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

describe('lifecycle footer after decide', () => {
  it('updates the footer pending count through the forced post-decide refresh', async () => {
    const host = new FakeHost();
    const time = new FakeTime();
    const sink = new RecordingSink();
    const probe = new FakeProbe();
    const client = new FakeClient();
    const config = observerConfig();
    const tracker = new PendingTracker({ client, clock: time });
    installLifecycleCapture(host, {
      config,
      sink,
      client: probe,
      clock: time,
      timer: time,
      idSource: new CountingIdSource(),
      pending: tracker,
    });
    registerCommands(host, {
      config,
      client,
      pending: tracker,
      source: () => 'test-source',
    });
    const ctx = new FakeContext();
    let total = 1;
    client.handlers.advisorListVerdicts = async () => ({
      ok: true,
      value: sampleVerdictListWith(total, total),
    });
    client.handlers.advisorDecide = async () => ({
      ok: true,
      value: {
        id: 'dec-1',
        tenant_id: 'default',
        project_id: 'proj',
        verdict_id: 'ver-1',
        decided_by: 'human',
        outcome: 'ACCEPT',
        reason: 'yes',
        created_at: '2026-02-03T12:00:05+00:00',
      },
    });

    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    expect(ctx.ui.statusTexts().at(-1)).toBe('mnemora: pending 1');

    total = 0;
    ctx.ui.answer = true;
    await runCommand(host, 'mnemora:decide', 'ver-1 accept yes', ctx);
    await time.flush();

    expect(client.callsOf('advisorDecide')).toEqual([['ver-1', 'ACCEPT', 'yes']]);
    expect(ctx.ui.statusTexts().at(-1)).toBe('mnemora: ok');
  });

  it('refreshes a stale cached verdict summary before the decide confirmation', async () => {
    const host = new FakeHost();
    const time = new FakeTime();
    const sink = new RecordingSink();
    const probe = new FakeProbe();
    const client = new FakeClient();
    const config = observerConfig();
    const tracker = new PendingTracker({ client, clock: time });
    installLifecycleCapture(host, {
      config,
      sink,
      client: probe,
      clock: time,
      timer: time,
      idSource: new CountingIdSource(),
      pending: tracker,
    });
    registerCommands(host, { config, client, pending: tracker, source: () => 'test-source' });
    const ctx = new FakeContext();
    let recommendation = 'old recommendation';
    client.handlers.advisorListVerdicts = async () => ({
      ok: true,
      value: sampleVerdictListWith(1, 1, recommendation),
    });
    client.handlers.advisorDecide = async () => ({
      ok: true,
      value: {
        id: 'dec-1',
        tenant_id: 'default',
        project_id: 'proj',
        verdict_id: 'ver-1',
        decided_by: 'human',
        outcome: 'ACCEPT',
        reason: 'yes',
        created_at: '2026-02-03T12:00:05+00:00',
      },
    });

    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    await time.advance(10_001);
    recommendation = 'fresh recommendation';
    ctx.ui.answer = true;

    await runCommand(host, 'mnemora:decide', 'ver-1 accept yes', ctx);
    await time.flush();

    expect(ctx.ui.confirms[0]?.message).toContain('Recommendation: fresh recommendation');
    expect(client.callsOf('advisorListVerdicts').length).toBe(3);
  });
});

describe('PendingTracker review proposal count', () => {
  it('fetches PENDING proposals with the verdict refresh and exposes the capped review count', async () => {
    const { client, tracker } = setup((fake) => {
      fake.handlers.advisorListVerdicts = async () => ({
        ok: true,
        value: sampleVerdictListWith(1, 1),
      });
      fake.handlers.listProposals = async () => ({
        ok: true,
        value: {
          proposals: Array.from({ length: 105 }, (_, index) => ({
            id: `prop-${index + 1}`,
          })),
        },
      });
    });

    await tracker.refresh();

    expect(client.callsOf('listProposals')).toEqual([['PENDING']]);
    expect(tracker.reviewSummary()).toEqual({ count: 105, display: '99+' });
  });

  it('keeps the verdict summary when proposal refresh fails and still updates review count', async () => {
    const verdictOnly = setup((fake) => {
      fake.handlers.advisorListVerdicts = async () => ({
        ok: true,
        value: sampleVerdictListWith(2, 2),
      });
    });
    await verdictOnly.tracker.refresh();
    expect(verdictOnly.tracker.current()).toEqual({ count: 2, display: '2' });
    expect(verdictOnly.tracker.reviewSummary()).toBeNull();

    const proposalOnly = setup((fake) => {
      fake.handlers.listProposals = async () => ({
        ok: true,
        value: { proposals: [{ id: 'prop-1' }, { id: 'prop-2' }] },
      });
    });
    await proposalOnly.tracker.refresh();
    expect(proposalOnly.tracker.reviewSummary()).toEqual({ count: 2, display: '2' });
    expect(proposalOnly.client.callsOf('listProposals')).toEqual([['PENDING']]);
  });

  it('keeps the last known review count when proposals succeed once and then fail', async () => {
    let proposalsOk = true;
    let verdictTotal = 2;
    const { time, tracker } = setup((fake) => {
      fake.handlers.advisorListVerdicts = async () => ({
        ok: true,
        value: sampleVerdictListWith(verdictTotal, verdictTotal),
      });
      fake.handlers.listProposals = async () =>
        proposalsOk
          ? { ok: true, value: { proposals: [{ id: 'prop-1' }, { id: 'prop-2' }] } }
          : unavailable();
    });
    await tracker.refresh();
    expect(tracker.reviewSummary()).toEqual({ count: 2, display: '2' });

    proposalsOk = false;
    verdictTotal = 4;
    await time.advance(10_000);
    await tracker.refresh();
    expect(tracker.current()).toEqual({ count: 4, display: '4' });
    expect(tracker.reviewSummary()).toEqual({ count: 2, display: '2' });
  });

  it('keeps the last known verdict count when verdicts fail while proposals succeed', async () => {
    let verdictsOk = true;
    let proposalCount = 1;
    const { time, tracker } = setup((fake) => {
      fake.handlers.advisorListVerdicts = async () =>
        verdictsOk
          ? { ok: true, value: sampleVerdictListWith(2, 2) }
          : unavailable();
      fake.handlers.listProposals = async () => ({
        ok: true,
        value: {
          proposals: Array.from({ length: proposalCount }, (_, index) => ({
            id: `prop-${index + 1}`,
          })),
        },
      });
    });
    await tracker.refresh();
    expect(tracker.current()).toEqual({ count: 2, display: '2' });
    expect(tracker.reviewSummary()).toEqual({ count: 1, display: '1' });

    verdictsOk = false;
    proposalCount = 3;
    await time.advance(10_000);
    await tracker.refresh();
    expect(tracker.current()).toEqual({ count: 2, display: '2' });
    expect(tracker.reviewSummary()).toEqual({ count: 3, display: '3' });
  });
});

describe('PendingTracker change notification', () => {
  it('passes only the verdict summary and fires only when the verdict count changes', async () => {
    let verdictsOk = false;
    const verdictTotal = 1;
    let proposalCount = 2;
    const { time, tracker } = setup((fake) => {
      fake.handlers.advisorListVerdicts = async () =>
        verdictsOk
          ? { ok: true, value: sampleVerdictListWith(verdictTotal, verdictTotal) }
          : unavailable();
      fake.handlers.listProposals = async () => ({
        ok: true,
        value: {
          proposals: Array.from({ length: proposalCount }, (_, index) => ({
            id: `prop-${index + 1}`,
          })),
        },
      });
    });
    const seen: (PendingSummary | null)[] = [];
    tracker.subscribe((summary) => {
      seen.push(summary);
    });

    await tracker.refresh();
    expect(seen).toEqual([]);
    expect(tracker.reviewSummary()).toEqual({ count: 2, display: '2' });

    verdictsOk = true;
    await time.advance(10_000);
    await tracker.refresh();
    expect(seen).toEqual([{ count: verdictTotal, display: String(verdictTotal) }]);

    proposalCount = 3;
    await time.advance(10_000);
    await tracker.refresh();
    expect(seen).toEqual([{ count: verdictTotal, display: String(verdictTotal) }]);
    expect(tracker.reviewSummary()).toEqual({ count: 3, display: '3' });
  });
});

describe('lifecycle review proposal footer', () => {
  it('shows PENDING proposal candidates in the footer and hides them when degraded', async () => {
    const { host, time, client, ctx } = setupLifecycle();
    client.handlers.advisorListVerdicts = async () => ({
      ok: true,
      value: sampleVerdictListWith(0, 0),
    });
    client.handlers.listProposals = async () => ({
      ok: true,
      value: { proposals: [{ id: 'prop-1' }, { id: 'prop-2' }] },
    });

    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();

    expect(ctx.ui.statusTexts().at(-1)).toBe('mnemora: review 2');
    expect(ctx.ui.notifications).toEqual([]);
  });

  it('shows both verdict and review counts in the footer', async () => {
    const { host, time, client, ctx } = setupLifecycle();
    client.handlers.advisorListVerdicts = async () => ({
      ok: true,
      value: sampleVerdictListWith(3, 3),
    });
    client.handlers.listProposals = async () => ({
      ok: true,
      value: { proposals: [{ id: 'prop-1' }, { id: 'prop-2' }] },
    });

    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();

    expect(ctx.ui.statusTexts().at(-1)).toBe('mnemora: pending 3 · review 2');
  });

  it('updates the footer when only the proposal count changes', async () => {
    const { host, time, client, tracker, ctx } = setupLifecycle();
    let proposalCount = 1;
    client.handlers.advisorListVerdicts = async () => ({
      ok: true,
      value: sampleVerdictListWith(0, 0),
    });
    client.handlers.listProposals = async () => ({
      ok: true,
      value: {
        proposals: Array.from({ length: proposalCount }, (_, index) => ({
          id: `prop-${index + 1}`,
        })),
      },
    });

    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    expect(ctx.ui.statusTexts().at(-1)).toBe('mnemora: review 1');

    proposalCount = 3;
    await tracker.refresh({ force: true });
    await time.flush();
    expect(ctx.ui.statusTexts().at(-1)).toBe('mnemora: review 3');
    expect(ctx.ui.notifications).toEqual([]);
  });
});

describe('footerStatusText', () => {
  it('renders ok/pending, review and degraded/off labels', () => {
    expect(footerStatusText('ok', null)).toBe('mnemora: ok');
    expect(footerStatusText('ok', { count: 0, display: '0' })).toBe('mnemora: ok');
    expect(footerStatusText('ok', { count: 3, display: '3' })).toBe('mnemora: pending 3');
    expect(footerStatusText('ok', { count: 150, display: '99+' })).toBe('mnemora: pending 99+');
    expect(footerStatusText('ok', null, { count: 2, display: '2' })).toBe('mnemora: review 2');
    expect(
      footerStatusText('ok', { count: 3, display: '3' }, { count: 2, display: '2' }),
    ).toBe('mnemora: pending 3 · review 2');
    expect(footerStatusText('degraded', { count: 3, display: '3' }, { count: 2, display: '2' })).toBe(
      'mnemora: degraded',
    );
    expect(footerStatusText('off', { count: 3, display: '3' }, { count: 2, display: '2' })).toBe(
      'mnemora: off',
    );
  });
});
