import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname } from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { LossLedger, lossLedgerPath } from '../src/loss-ledger';
import { installExtension } from '../src/wiring';
import { createFetch, jsonResponse, mnemoraHealth } from './fake-http';
import { FakeTime } from './fake-time';
import { FakeContext, FakeHost } from './support/fake-host';
import { notifiedText, runCommand } from './support/command-fixtures';
import { sampleCaptureResponse, sampleReady } from './samples';
import { installHermeticHome, type HermeticHome } from './support/hermetic-home';

let home: HermeticHome | null = null;

beforeEach(() => {
  home = installHermeticHome();
});

afterEach(() => {
  home?.restore();
  home = null;
});

function emptyVerdicts() {
  return {
    project_id: 'proj',
    status: 'PROPOSED',
    total: 0,
    limit: 100,
    offset: 0,
    results: [],
  };
}

function setup(env: Record<string, string> = {}) {
  const time = new FakeTime();
  const { fetchImpl, requests } = createFetch((request) => {
    if (request.url.pathname === '/health') return jsonResponse(mnemoraHealth);
    if (request.url.pathname === '/ready') return jsonResponse(sampleReady);
    if (request.url.pathname === '/v1/advisor/verdicts') return jsonResponse(emptyVerdicts());
    if (request.url.pathname === '/v1/memory/proposals') return jsonResponse({ proposals: [] });
    if (request.url.pathname === '/v1/capture/events') return jsonResponse(sampleCaptureResponse);
    return jsonResponse({ detail: 'not found' }, 404);
  });
  const host = new FakeHost();
  installExtension(host, {
    env: {
      HOME: home!.dir,
      MNEMORA_PROJECT_ID: 'proj',
      MNEMORA_AUTOSTART: '0',
      MNEMORA_FLUSH_INTERVAL_MS: '30000',
      MNEMORA_REQUEST_TIMEOUT_MS: '200',
      MNEMORA_SHUTDOWN_DEADLINE_MS: '200',
      ...env,
    },
    cwd: '/tmp/proj',
    clock: time,
    timer: time,
    fetch: fetchImpl,
  });
  const ctx = new FakeContext({ cwd: '/tmp/proj', sessionId: 'sess-loss' });
  return { time, host, ctx, requests };
}

function captureLossLine(ctx: FakeContext): string | undefined {
  return notifiedText(ctx)
    .split('\n')
    .find((line) => line.startsWith('capture_loss:'));
}

describe('capture loss ledger through the extension wiring', () => {
  it('counts a locally refused event as redaction_refusal and shows it in status', async () => {
    const { host, ctx } = setup();
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await host.emit(
      'tool_execution_end',
      { toolCallId: 'c1', toolName: 't'.repeat(5000), isError: false },
      ctx,
    );
    await runCommand(host, 'mnemora:status', '', ctx);

    expect(captureLossLine(ctx)).toBe('capture_loss: 1 lost in 24h (redaction_refusal 1)');
    expect(notifiedText(ctx).match(/capture_loss:/g)).toHaveLength(1);
    expect(host.handlerErrors).toEqual([]);
  });

  it('counts skipped capture events as mode_off when the adapter is off', async () => {
    const { host, ctx, requests, time } = setup({ MNEMORA_ADAPTER_MODE: 'off' });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await host.emit(
      'tool_execution_start',
      { toolCallId: 'c1', toolName: 'read', args: { path: 'src/a.ts' } },
      ctx,
    );
    await host.emit(
      'tool_execution_end',
      { toolCallId: 'c1', toolName: 'read', isError: false },
      ctx,
    );
    await runCommand(host, 'mnemora:status', '', ctx);
    expect(captureLossLine(ctx)).toBe('capture_loss: 2 lost in 24h (mode_off 2)');
    expect(requests).toEqual([]);

    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    const reloaded = new LossLedger({ env: {}, clock: time });
    expect(reloaded.summary()).toEqual({
      total: 3,
      reasons: [{ reason: 'mode_off', count: 3 }],
      corrupt: false,
    });
    expect(host.handlerErrors).toEqual([]);
  });

  it('counts queue_full through the wiring when the bounded queue evicts', async () => {
    const { host, ctx } = setup({ MNEMORA_QUEUE_SIZE: '50' });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    for (let index = 0; index < 51; index += 1) {
      await host.emit(
        'tool_execution_end',
        { toolCallId: `c${index}`, toolName: 'read', isError: false },
        ctx,
      );
    }
    await runCommand(host, 'mnemora:status', '', ctx);

    expect(captureLossLine(ctx)).toBe('capture_loss: 2 lost in 24h (queue_full 2)');
    expect(host.handlerErrors).toEqual([]);
    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
  });

  it('shows no capture_loss line when nothing was lost', async () => {
    const { host, ctx } = setup();
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await host.emit(
      'tool_execution_end',
      { toolCallId: 'c1', toolName: 'read', isError: false },
      ctx,
    );
    await runCommand(host, 'mnemora:status', '', ctx);

    expect(captureLossLine(ctx)).toBeUndefined();
    expect(notifiedText(ctx)).not.toContain('capture_loss');
    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    expect(host.handlerErrors).toEqual([]);
  });

  it('reports a corrupt ledger file in status without resetting it', async () => {
    const path = lossLedgerPath({});
    mkdirSync(dirname(path), { recursive: true });
    writeFileSync(path, '{"version":1,"reasons":{"mystery":{}}}', 'utf8');

    const { host, ctx } = setup();
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await runCommand(host, 'mnemora:status', '', ctx);
    expect(captureLossLine(ctx)).toBe(
      'capture_loss: ledger corrupt (fix or remove loss-ledger.json)',
    );

    await host.emit(
      'tool_execution_end',
      { toolCallId: 'c1', toolName: 't'.repeat(5000), isError: false },
      ctx,
    );
    ctx.ui.notifications.length = 0;
    await runCommand(host, 'mnemora:status', '', ctx);
    expect(captureLossLine(ctx)).toBe(
      'capture_loss: 1 lost in 24h (redaction_refusal 1); ledger corrupt (fix or remove loss-ledger.json)',
    );
    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    expect(readFileSync(path, 'utf8')).toBe('{"version":1,"reasons":{"mystery":{}}}');
    expect(host.handlerErrors).toEqual([]);
  });

  it('persists counts at shutdown so a new adapter instance shows them', async () => {
    const first = setup({ MNEMORA_QUEUE_SIZE: '50' });
    await first.host.emit('session_start', { reason: 'startup' }, first.ctx);
    for (let index = 0; index < 51; index += 1) {
      await first.host.emit(
        'tool_execution_end',
        { toolCallId: `c${index}`, toolName: 'read', isError: false },
        first.ctx,
      );
    }
    await first.host.emit('session_shutdown', { reason: 'quit' }, first.ctx);
    await first.time.flush();

    const second = setup();
    await runCommand(second.host, 'mnemora:status', '', second.ctx);
    expect(captureLossLine(second.ctx)).toBe('capture_loss: 3 lost in 24h (queue_full 3)');
    await second.host.emit('session_shutdown', { reason: 'quit' }, second.ctx);
  });

  it('adds zero injected tokens: losses are operator-visible only', async () => {
    const { host, ctx } = setup({ MNEMORA_QUEUE_SIZE: '50' });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    for (let index = 0; index < 51; index += 1) {
      await host.emit(
        'tool_execution_end',
        { toolCallId: `c${index}`, toolName: 'read', isError: false },
        ctx,
      );
    }

    const injected = await host.emitResults(
      'before_agent_start',
      { messageType: 'user', prompt: 'hi' },
      ctx,
    );
    expect(JSON.stringify(injected)).not.toContain('capture_loss');
    expect(ctx.ui.statusTexts().join('\n')).not.toContain('capture_loss');

    const tool = host.tools.find((entry) => entry.name === 'mnemora_memory');
    expect(tool).toBeDefined();
    const result = await tool!.execute(
      't1',
      { action: 'search', query: 'note' },
      undefined,
      undefined,
      ctx,
    );
    expect(result.content.map((item) => item.text).join('\n')).not.toContain('capture_loss');
    await runCommand(host, 'mnemora:status', '', ctx);
    expect(captureLossLine(ctx)).toBe('capture_loss: 2 lost in 24h (queue_full 2)');
    expect(host.handlerErrors).toEqual([]);
    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
  });
});
