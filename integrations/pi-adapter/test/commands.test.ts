import { describe, expect, it } from 'vitest';
import { commandFor, notifiedText, runCommand, setupCommands } from './support/command-fixtures';
import { sampleReady, sampleSnapshot } from './samples';
import { sampleVerdictListWith } from './support/tool-samples';

describe('command registration', () => {
  it('registers exactly the fourteen mnemora commands', () => {
    const { host } = setupCommands();
    expect(host.commands.map((command) => command.name)).toEqual([
      'mnemora:status',
      'mnemora:pending',
      'mnemora:decide',
      'mnemora:snapshot',
      'mnemora:review',
      'mnemora:apply',
      'mnemora:reject',
      'mnemora:history',
      'mnemora:delete-origin',
      'mnemora:digest',
      'mnemora:undo',
      'mnemora:tier2',
      'mnemora:models',
      'mnemora:curate',
    ]);
    expect(host.tools).toEqual([]);
    for (const command of host.commands) {
      expect(command.definition.description.length).toBeGreaterThan(0);
    }
    const completions = commandFor(host, 'mnemora:decide').getArgumentCompletions;
    expect(completions).toBeDefined();
    for (const name of ['mnemora:models', 'mnemora:curate']) {
      expect(commandFor(host, name).description.length).toBeGreaterThan(0);
    }
  });
});

describe('/mnemora:status', () => {
  it('reports mode, readiness, queue counters, last error kind, session, source and config', async () => {
    const { host, client, ctx } = setupCommands({
      env: { MNEMORA_API_TOKEN: 'token-value-0123456789abcdef' },
      diagnostics: {
        status: 'degraded',
        queued: 2,
        inflight: 1,
        queueDropped: 3,
        lastError: 'unavailable: service unavailable',
      },
      configure: (fake) => {
        fake.handlers.ready = async () => ({ ok: true, value: sampleReady });
      },
    });

    await runCommand(host, 'mnemora:status', '', ctx);

    const text = notifiedText(ctx);
    expect(client.callsOf('ready').length).toBe(1);
    expect(text).toContain('mode: observer');
    expect(text).toContain('backend: ready (migrations 11)');
    expect(text).toContain('queue: queued=2 inflight=1 dropped=3');
    expect(text).toContain('last_error: unavailable');
    expect(text).toContain('session_id: sess-1');
    expect(text).toContain('adapter_source: pi-adapter.0a1b2c3d');
    expect(text).toContain('token: set');
    expect(text).toContain('project_id: proj');
    expect(text).not.toContain('token-value-0123456789abcdef');
  });

  it('never prints token or URL credentials and skips ready when disabled', async () => {
    const { host, client, ctx } = setupCommands({
      env: { MNEMORA_URL: 'http://user:pw@127.0.0.1:8000' },
    });
    await runCommand(host, 'mnemora:status', '', ctx);
    const text = notifiedText(ctx);
    expect(client.callsOf('ready')).toEqual([]);
    expect(text).toContain('backend: disabled (url-credentials)');
    expect(text).not.toContain('user:pw');
    expect(text).not.toContain('http://user');
  });

  it('reports an unreachable backend by kind and never throws on rejection', async () => {
    const { host, client, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.ready = async () => ({
          ok: false,
          error: { kind: 'unauthorized', message: 'unauthorized', status: 401, retryAfterMs: null },
        });
      },
    });
    await runCommand(host, 'mnemora:status', '', ctx);
    expect(notifiedText(ctx)).toContain('backend: unavailable (unauthorized)');

    client.throwAll = true;
    await expect(runCommand(host, 'mnemora:status', '', ctx)).resolves.toBeUndefined();
    expect(notifiedText(ctx)).toContain('backend: unavailable (unexpected)');
  });
});

describe('/mnemora:pending', () => {
  it('lists up to 10 PROPOSED verdicts with a 200-char recommendation', async () => {
    const { host, client, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.advisorListVerdicts = async () => ({
          ok: true,
          value: sampleVerdictListWith(25, 12, `  warn ${'r'.repeat(260)}`),
        });
      },
    });

    await runCommand(host, 'mnemora:pending', '', ctx);

    expect(client.callsOf('advisorListVerdicts')).toEqual([['PROPOSED', 10]]);
    const text = notifiedText(ctx);
    expect(text).toContain('pending verdicts (25 total, showing 10):');
    expect(text.match(/^- /gm)?.length).toBe(10);
    expect(text).toContain('- ver-1 [LOW/OBSERVATION]');
    for (const line of text.split('\n').slice(1)) {
      const recommendation = line.split(': ').slice(1).join(': ');
      expect(recommendation.length).toBeLessThanOrEqual(200);
    }
  });

  it('handles empty, unavailable, disabled and throwing client outcomes', async () => {
    const empty = setupCommands({
      configure: (fake) => {
        fake.handlers.advisorListVerdicts = async () => ({
          ok: true,
          value: { ...sampleVerdictListWith(0, 0), total: 0 },
        });
      },
    });
    await runCommand(empty.host, 'mnemora:pending', '', empty.ctx);
    expect(notifiedText(empty.ctx)).toContain('no pending verdicts');

    const unavailable = setupCommands();
    await runCommand(unavailable.host, 'mnemora:pending', '', unavailable.ctx);
    expect(notifiedText(unavailable.ctx)).toContain('failed: unavailable');

    const disabled = setupCommands({ env: { MNEMORA_ADAPTER_MODE: 'off' } });
    await runCommand(disabled.host, 'mnemora:pending', '', disabled.ctx);
    expect(notifiedText(disabled.ctx)).toContain('disabled');
    expect(disabled.client.calls).toEqual([]);

    const throwing = setupCommands();
    throwing.client.throwAll = true;
    await expect(
      runCommand(throwing.host, 'mnemora:pending', '', throwing.ctx),
    ).resolves.toBeUndefined();
    expect(notifiedText(throwing.ctx)).toContain('failed: unexpected');
  });
});

describe('/mnemora:decide confirmation flow', () => {
  it('refuses without UI and makes zero client calls', async () => {
    const { host, client, ctx } = setupCommands({ context: { hasUI: false } });
    await runCommand(host, 'mnemora:decide', 'ver-1 accept because reasons', ctx);
    expect(ctx.ui.confirms).toEqual([]);
    expect(client.calls).toEqual([]);
    expect(notifiedText(ctx)).toContain('cancelled');
  });

  it('does nothing when the confirmation is denied and shows the cached recommendation', async () => {
    const { host, client, pending, ctx } = setupCommands();
    pending.verdicts.set('ver-1', {
      id: 'ver-1',
      impact: 'HIGH',
      intervention_level: 'BLOCK',
      status: 'PROPOSED',
      created_at: '2026-02-03T12:00:05+00:00',
      recommendation: 'avoid deleting the index',
    });
    ctx.ui.answer = false;

    await runCommand(host, 'mnemora:decide', 'ver-1 reject risky change', ctx);

    expect(ctx.ui.confirms).toHaveLength(1);
    const confirm = ctx.ui.confirms[0];
    expect(confirm?.message).toContain('Verdict: ver-1');
    expect(confirm?.message).toContain('Outcome: REJECT');
    expect(confirm?.message).toContain('Recommendation: avoid deleting the index');
    expect(client.calls).toEqual([]);
    expect(pending.refreshCalls).toBe(0);
    expect(notifiedText(ctx)).toContain('cancelled');
  });

  it('sends one decision after a positive confirmation and forces a pending refresh', async () => {
    const { host, client, pending, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.advisorDecide = async () => ({
          ok: true,
          value: {
            id: 'dec-1',
            tenant_id: 'default',
            project_id: 'proj',
            verdict_id: 'ver-1',
            decided_by: 'human',
            outcome: 'ACCEPT',
            reason: 'because reasons',
            created_at: '2026-02-03T12:00:05+00:00',
          },
        });
      },
    });
    pending.setVerdict({
      id: 'ver-1',
      impact: 'HIGH',
      intervention_level: 'BLOCK',
      status: 'PROPOSED',
      created_at: '2026-02-03T12:00:05+00:00',
      recommendation: 'avoid deleting the index',
    });

    await runCommand(host, 'mnemora:decide', 'ver-1 accept because reasons', ctx);

    expect(client.callsOf('advisorDecide')).toEqual([['ver-1', 'ACCEPT', 'because reasons']]);
    expect(pending.refreshCalls).toBe(1);
    expect(pending.forceRefreshCalls).toBe(1);
    expect(notifiedText(ctx)).toContain('decision recorded for ver-1: ACCEPT');
    expect(ctx.ui.confirms[0]?.message).toContain('Recommendation: avoid deleting the index');
  });

  it('fetches a fresh verdict summary before confirming when the cache is stale or missing', async () => {
    const stale = setupCommands({
      configure: (fake) => {
        fake.handlers.advisorDecide = async () => ({
          ok: true,
          value: {
            id: 'dec-1',
            tenant_id: 'default',
            project_id: 'proj',
            verdict_id: 'ver-1',
            decided_by: 'human',
            outcome: 'ACCEPT',
            reason: 'ok',
            created_at: '2026-02-03T12:00:05+00:00',
          },
        });
      },
    });
    stale.pending.setVerdict(
      {
        id: 'ver-1',
        impact: 'HIGH',
        intervention_level: 'BLOCK',
        status: 'PROPOSED',
        created_at: '2026-02-03T12:00:05+00:00',
        recommendation: 'stale recommendation',
      },
      false,
    );
    stale.pending.onRefresh = (options) => {
      expect(options.force).toBe(true);
      stale.pending.setVerdict(
        {
          id: 'ver-1',
          impact: 'HIGH',
          intervention_level: 'BLOCK',
          status: 'PROPOSED',
          created_at: '2026-02-03T12:00:05+00:00',
          recommendation: 'fresh recommendation',
        },
        true,
      );
    };

    await runCommand(stale.host, 'mnemora:decide', 'ver-1 accept ok', stale.ctx);

    expect(stale.ctx.ui.confirms[0]?.message).toContain('Recommendation: fresh recommendation');
    expect(stale.pending.forceRefreshCalls).toBe(2);
    expect(stale.client.callsOf('advisorDecide')).toEqual([['ver-1', 'ACCEPT', 'ok']]);

    const missing = setupCommands();
    missing.pending.onRefresh = () => {
      missing.pending.setVerdict(
        {
          id: 'ver-1',
          impact: 'LOW',
          intervention_level: 'OBSERVATION',
          status: 'PROPOSED',
          created_at: '2026-02-03T12:00:05+00:00',
          recommendation: 'loaded recommendation',
        },
        true,
      );
    };

    await runCommand(missing.host, 'mnemora:decide', 'ver-1 accept ok', missing.ctx);

    expect(missing.ctx.ui.confirms[0]?.message).toContain('Recommendation: loaded recommendation');
    expect(missing.pending.forceRefreshCalls).toBe(2);
  });

  it('does not proceed when a fresh verdict summary cannot be fetched', async () => {
    const stale = setupCommands();
    stale.pending.setVerdict(
      {
        id: 'ver-1',
        impact: 'HIGH',
        intervention_level: 'BLOCK',
        status: 'PROPOSED',
        created_at: '2026-02-03T12:00:05+00:00',
        recommendation: 'stale recommendation',
      },
      false,
    );
    await runCommand(stale.host, 'mnemora:decide', 'ver-1 accept ok', stale.ctx);
    expect(stale.ctx.ui.confirms).toEqual([]);
    expect(stale.client.calls).toEqual([]);
    expect(stale.pending.refreshCalls).toBe(1);
    expect(notifiedText(stale.ctx)).toContain('verdict summary unavailable');
    expect(notifiedText(stale.ctx)).toContain('decision cancelled');

    const missing = setupCommands();
    await runCommand(missing.host, 'mnemora:decide', 'ver-1 accept ok', missing.ctx);
    expect(missing.ctx.ui.confirms).toEqual([]);
    expect(missing.client.calls).toEqual([]);
    expect(missing.pending.refreshCalls).toBe(1);
    expect(notifiedText(missing.ctx)).toContain('verdict summary unavailable');
  });
});

describe('/mnemora:decide conflict and validation', () => {
  it('reports already decided on 409 and still refreshes pending', async () => {
    const { host, pending, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.advisorDecide = async () => ({
          ok: false,
          error: { kind: 'conflict', message: 'conflict', status: 409, retryAfterMs: null },
        });
      },
    });
    pending.setVerdict({
      id: 'ver-1',
      impact: 'HIGH',
      intervention_level: 'BLOCK',
      status: 'PROPOSED',
      created_at: '2026-02-03T12:00:05+00:00',
      recommendation: 'avoid deleting the index',
    });
    await runCommand(host, 'mnemora:decide', 'ver-1 reject too late', ctx);
    expect(notifiedText(ctx)).toContain('already decided');
    expect(pending.refreshCalls).toBe(1);
    expect(pending.forceRefreshCalls).toBe(1);
  });

  it('validates args and reason limits before confirming and never throws on rejection', async () => {
    const invalid = setupCommands();
    const cases = [
      '',
      '   ',
      'ver-1',
      'ver-1 maybe',
      '../bad accept',
      '.hidden accept',
      `${'a'.repeat(129)} accept`,
    ];
    for (const args of cases) {
      await runCommand(invalid.host, 'mnemora:decide', args, invalid.ctx);
    }
    expect(invalid.ctx.ui.confirms).toEqual([]);
    expect(invalid.client.calls).toEqual([]);
    expect(notifiedText(invalid.ctx)).toContain('usage: /mnemora:decide');

    const longReason = setupCommands();
    await runCommand(
      longReason.host,
      'mnemora:decide',
      `ver-1 accept ${'r'.repeat(1001)}`,
      longReason.ctx,
    );
    expect(longReason.ctx.ui.confirms).toEqual([]);
    expect(longReason.client.calls).toEqual([]);
    expect(notifiedText(longReason.ctx)).toContain('at most 1000 characters');

    const disabled = setupCommands({ env: { MNEMORA_ADAPTER_MODE: 'off' } });
    await runCommand(disabled.host, 'mnemora:decide', 'ver-1 accept', disabled.ctx);
    expect(disabled.ctx.ui.confirms).toEqual([]);
    expect(disabled.client.calls).toEqual([]);
    expect(notifiedText(disabled.ctx)).toContain('disabled');

    const throwing = setupCommands();
    throwing.client.throwAll = true;
    throwing.pending.setVerdict({
      id: 'ver-1',
      impact: 'HIGH',
      intervention_level: 'BLOCK',
      status: 'PROPOSED',
      created_at: '2026-02-03T12:00:05+00:00',
      recommendation: 'avoid deleting the index',
    });
    await expect(
      runCommand(throwing.host, 'mnemora:decide', 'ver-1 accept', throwing.ctx),
    ).resolves.toBeUndefined();
    expect(notifiedText(throwing.ctx)).toContain('failed: unexpected');
  });
});

describe('/mnemora:snapshot', () => {
  it('fetches the current session snapshot and prints a compact bounded summary', async () => {
    const files = Array.from({ length: 15 }, (_, index) => `src/f${index}.ts`);
    const { host, client, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.getSnapshot = async () => ({
          ok: true,
          value: {
            ...sampleSnapshot,
            event_counts: { SESSION_STARTED: 1, TOOL_EXECUTED: 2 },
            tool_counts: { read: 2 },
            tool_failure_counts: { write: 1 },
            modified_files: files,
            modified_files_total: 15,
            compaction_count: 1,
            pending_verdicts: 2,
          },
        });
      },
    });

    await runCommand(host, 'mnemora:snapshot', '', ctx);

    expect(client.callsOf('getSnapshot')).toEqual([['sess-1']]);
    const text = notifiedText(ctx);
    expect(text).toContain('capture snapshot sess-1');
    expect(text).toContain('events: 3 (SESSION_STARTED=1, TOOL_EXECUTED=2)');
    expect(text).toContain('tool failures: write=1');
    expect(text).toContain('modified files: 15 total (showing 10)');
    expect(text.match(/^- /gm)?.length).toBe(10);
    expect(text).toContain('compactions: 1');
    expect(text).toContain('pending verdicts: 2');
  });

  it('handles missing session id, errors, disabled mode and oversized output', async () => {
    const noSession = setupCommands({ context: { sessionId: null } });
    await runCommand(noSession.host, 'mnemora:snapshot', '', noSession.ctx);
    expect(noSession.client.calls).toEqual([]);
    expect(notifiedText(noSession.ctx)).toContain('no session id');

    const notFound = setupCommands({
      configure: (fake) => {
        fake.handlers.getSnapshot = async () => ({
          ok: false,
          error: { kind: 'not_found', message: 'not found', status: 404, retryAfterMs: null },
        });
      },
    });
    await runCommand(notFound.host, 'mnemora:snapshot', '', notFound.ctx);
    expect(notifiedText(notFound.ctx)).toContain('failed: not_found');

    const disabled = setupCommands({ env: { MNEMORA_ADAPTER_MODE: 'off' } });
    await runCommand(disabled.host, 'mnemora:snapshot', '', disabled.ctx);
    expect(disabled.client.calls).toEqual([]);
    expect(notifiedText(disabled.ctx)).toContain('disabled');

    const huge = setupCommands({
      configure: (fake) => {
        fake.handlers.getSnapshot = async () => ({
          ok: true,
          value: {
            ...sampleSnapshot,
            tool_counts: Object.fromEntries(
              Array.from({ length: 3000 }, (_, index) => [`long_tool_name_${index}`, 1]),
            ),
          },
        });
      },
    });
    await runCommand(huge.host, 'mnemora:snapshot', '', huge.ctx);
    expect(notifiedText(huge.ctx)).toMatch(/\[truncated: \d+ bytes omitted; narrow the request\]$/);
  });
});
