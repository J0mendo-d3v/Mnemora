import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { Timer } from '../src/time';
import { installHermeticHome, type HermeticHome } from './support/hermetic-home';
import { installExtension } from '../src/wiring';
import { createFetch, jsonResponse, mnemoraHealth } from './fake-http';
import { FakeTime } from './fake-time';
import { FakeContext, FakeHost } from './support/fake-host';
import { notifiedText, runCommand, setupCommands } from './support/command-fixtures';
import { resultText, runTool, setupTools } from './support/tool-fixtures';

let home: HermeticHome | null = null;

beforeEach(() => {
  home = installHermeticHome();
});

afterEach(() => {
  home?.restore();
  home = null;
});
import {
  sampleCaptureResponse,
  sampleDecision,
  sampleMemorySearch,
  sampleReady,
  sampleSnapshot,
  sampleTimestamp,
  sampleVerdictList,
} from './samples';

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

class CountingTimer implements Timer {
  setTimeoutCalls = 0;

  constructor(private readonly inner: Timer) {}

  setTimeout(callback: () => void, ms: number): unknown {
    this.setTimeoutCalls += 1;
    return this.inner.setTimeout(callback, ms);
  }

  clearTimeout(handle: unknown): void {
    this.inner.clearTimeout(handle);
  }
}

describe('sentinel privacy', () => {
  it('keeps args, results and cwd sentinels out of capture payloads and UI output', async () => {
    const argSentinel = ['arg', 'sentinel', 'fragment'].join('-');
    const resultSentinel = ['result', 'sentinel', 'fragment'].join('-');
    const cwdSentinel = ['cwd', 'sentinel', 'fragment'].join('-');
    const cwd = `/tmp/${cwdSentinel}/project`;
    const time = new FakeTime();
    const { fetchImpl, requests } = createFetch((request) => {
      if (request.url.pathname === '/health') return jsonResponse(mnemoraHealth);
      if (request.url.pathname === '/ready') return jsonResponse(sampleReady);
      if (request.url.pathname === '/v1/advisor/verdicts') return jsonResponse(emptyVerdicts());
      if (request.url.pathname === '/v1/capture/events') return jsonResponse(sampleCaptureResponse);
      if (request.url.pathname === '/v1/capture/sessions/sess-privacy/snapshot') {
        return jsonResponse({ ...sampleSnapshot, session_id: 'sess-privacy' });
      }
      if (request.url.pathname === '/v1/memory/search') return jsonResponse(sampleMemorySearch);
      return jsonResponse({ detail: 'not found' }, 404);
    });
    const host = new FakeHost();
    installExtension(host, {
      env: {
        MNEMORA_PROJECT_ID: 'proj',
        MNEMORA_AUTOSTART: '0',
        MNEMORA_FLUSH_INTERVAL_MS: '250',
        MNEMORA_REQUEST_TIMEOUT_MS: '200',
      },
      cwd,
      clock: time,
      timer: time,
      fetch: fetchImpl,
    });
    const ctx = new FakeContext({ cwd, sessionId: 'sess-privacy' });

    await host.emit('session_start', { reason: 'startup' }, ctx);
    await host.emit(
      'tool_execution_start',
      {
        toolCallId: 'c1',
        toolName: 'write',
        args: { path: `${cwd}/src/a.ts`, content: argSentinel, command: argSentinel },
      },
      ctx,
    );
    await host.emit(
      'tool_execution_end',
      {
        toolCallId: 'c1',
        toolName: 'write',
        result: {
          content: [{ type: 'text', text: resultSentinel }],
          details: { message: resultSentinel },
        },
        output: resultSentinel,
        prompt: argSentinel,
        isError: false,
      },
      ctx,
    );
    await runCommand(host, 'mnemora:status', '', ctx);
    await runCommand(host, 'mnemora:snapshot', '', ctx);
    const memoryTool = host.tools.find((tool) => tool.name === 'mnemora_memory');
    expect(memoryTool).toBeDefined();
    await memoryTool!.execute('t1', { action: 'search', query: 'note' }, undefined, undefined, ctx);
    await time.advance(250);
    await time.flush();
    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    await time.flush();

    const capture = requests.filter((request) => request.url.pathname === '/v1/capture/events');
    expect(capture.length).toBeGreaterThanOrEqual(1);
    const wire = JSON.stringify(
      requests.map((request) => ({
        url: request.url.toString(),
        body: request.body,
        headers: request.headers,
      })),
    );
    const ui = JSON.stringify({
      statuses: ctx.ui.statuses,
      notifications: ctx.ui.notifications,
      confirms: ctx.ui.confirms,
    });
    for (const sentinel of [argSentinel, resultSentinel, cwdSentinel]) {
      expect(wire).not.toContain(sentinel);
      expect(ui).not.toContain(sentinel);
    }
    const eventBodies = capture.map((request) => request.body ?? '').join('\n');
    expect(eventBodies).toContain('TOOL_EXECUTED');
    expect(eventBodies).toContain('src/a.ts');
    expect(eventBodies).not.toContain(argSentinel);
    expect(eventBodies).not.toContain(resultSentinel);
    expect(eventBodies).not.toContain(cwdSentinel);
    expect(host.handlerErrors).toEqual([]);
  });
});

describe('token privacy', () => {
  it('sends the token only in the Authorization header and never in UI output', async () => {
    const token = ['token', 'privacy', '0123456789abcdef'].join('-');
    const time = new FakeTime();
    const { fetchImpl, requests } = createFetch((request) => {
      if (request.url.pathname === '/health') return jsonResponse(mnemoraHealth);
      if (request.url.pathname === '/ready') return jsonResponse(sampleReady);
      if (request.url.pathname === '/v1/advisor/verdicts') return jsonResponse(sampleVerdictList);
      if (request.url.pathname === '/v1/advisor/verdicts/ver-1/decision') {
        return jsonResponse(sampleDecision);
      }
      if (request.url.pathname === '/v1/capture/events') return jsonResponse(sampleCaptureResponse);
      if (request.url.pathname === '/v1/capture/sessions/sess-token/snapshot') {
        return jsonResponse({ ...sampleSnapshot, session_id: 'sess-token' });
      }
      if (request.url.pathname === '/v1/memory/search') return jsonResponse(sampleMemorySearch);
      return jsonResponse({ detail: 'not found' }, 404);
    });
    const host = new FakeHost();
    installExtension(host, {
      env: {
        MNEMORA_PROJECT_ID: 'proj',
        MNEMORA_API_TOKEN: token,
        MNEMORA_AUTOSTART: '0',
        MNEMORA_FLUSH_INTERVAL_MS: '250',
        MNEMORA_REQUEST_TIMEOUT_MS: '200',
      },
      cwd: '/tmp/proj',
      clock: time,
      timer: time,
      fetch: fetchImpl,
    });
    const ctx = new FakeContext({ cwd: '/tmp/proj', sessionId: 'sess-token' });

    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    await runCommand(host, 'mnemora:status', '', ctx);
    await runCommand(host, 'mnemora:pending', '', ctx);
    await runCommand(host, 'mnemora:decide', 'ver-1 accept because', ctx);
    await time.flush();
    await runCommand(host, 'mnemora:snapshot', '', ctx);
    const memoryTool = host.tools.find((tool) => tool.name === 'mnemora_memory');
    expect(memoryTool).toBeDefined();
    await memoryTool!.execute('t1', { action: 'search', query: 'note' }, undefined, undefined, ctx);
    await time.advance(250);
    await time.flush();
    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    await time.flush();

    expect(requests.length).toBeGreaterThan(0);
    expect(ctx.ui.confirms).toHaveLength(1);
    for (const request of requests) {
      const authEntries = Object.entries(request.headers).filter(
        ([key]) => key.toLowerCase() === 'authorization',
      );
      if (request.url.pathname === '/health') {
        expect(authEntries).toEqual([]);
      } else {
        expect(authEntries).toEqual([['Authorization', `Bearer ${token}`]]);
      }
      for (const [key, value] of Object.entries(request.headers)) {
        if (key.toLowerCase() !== 'authorization') expect(value).not.toContain(token);
      }
      expect(request.url.toString()).not.toContain(token);
      expect(request.body ?? '').not.toContain(token);
    }
    const uiTexts = [
      ...ctx.ui.statuses.map((status) => status.text ?? ''),
      ...ctx.ui.notifications.map((notification) => notification.message),
      ...ctx.ui.confirms.flatMap((confirm) => [confirm.title, confirm.message]),
    ];
    for (const text of uiTexts) expect(text).not.toContain(token);
    expect(host.handlerErrors).toEqual([]);
  });
});

describe('decision authority boundary', () => {
  it('rejects decide and decision actions on every agent tool with zero client calls', async () => {
    const toolNames = ['mnemora_memory', 'mnemora_code', 'mnemora_advisor', 'mnemora_context'];
    for (const action of ['decide', 'decision']) {
      const { host, client, ctx } = setupTools();
      for (const name of toolNames) {
        const result = await runTool(
          host,
          name,
          { action, id: 'ver-1', verdict_id: 'ver-1', outcome: 'accept' },
          ctx,
        );
        expect(result.isError).toBe(true);
        expect(resultText(result)).toContain('invalid input');
      }
      expect(client.callsOf('advisorDecide')).toEqual([]);
      expect(client.calls).toEqual([]);
      for (const name of toolNames) {
        const tool = host.tools.find((entry) => entry.name === name);
        expect(tool).toBeDefined();
        const properties = tool?.parameters.properties as
          { readonly action?: { readonly enum?: readonly unknown[] } } | undefined;
        expect(properties?.action?.enum).not.toContain(action);
      }
    }
  });

  it('never exposes proposal apply or reject as agent tool actions or schemas', async () => {
    const toolNames = ['mnemora_memory', 'mnemora_code', 'mnemora_advisor', 'mnemora_context'];
    const forbidden = [
      'apply',
      'reject',
      'apply_proposal',
      'reject_proposal',
      'approve',
      'digest',
      'undo',
      'tier2',
      'undo_proposal',
      'models',
      'curate',
    ];
    for (const action of forbidden) {
      const { host, client, ctx } = setupTools();
      for (const name of toolNames) {
        const result = await runTool(
          host,
          name,
          { action, id: 'prop-1', proposal_id: 'prop-1' },
          ctx,
        );
        expect(result.isError).toBe(true);
        expect(resultText(result)).toContain('invalid input');
        const tool = host.tools.find((entry) => entry.name === name);
        expect(tool).toBeDefined();
        const properties = tool?.parameters.properties as
          { readonly action?: { readonly enum?: readonly unknown[] } } | undefined;
        expect(properties?.action?.enum).not.toContain(action);
      }
      expect(client.callsOf('applyProposal')).toEqual([]);
      expect(client.callsOf('rejectProposal')).toEqual([]);
      expect(client.callsOf('undoProposal')).toEqual([]);
      expect(client.callsOf('setTier2Config')).toEqual([]);
      expect(client.calls).toEqual([]);
    }
  });

  it('makes zero client calls without UI or when confirmation is denied', async () => {
    const noUi = setupCommands({ context: { hasUI: false } });
    await runCommand(noUi.host, 'mnemora:decide', 'ver-1 accept reason', noUi.ctx);
    expect(noUi.ctx.ui.confirms).toEqual([]);
    expect(noUi.client.calls).toEqual([]);
    expect(notifiedText(noUi.ctx)).toContain('cancelled');

    const denied = setupCommands();
    denied.pending.setVerdict({
      id: 'ver-1',
      impact: 'HIGH',
      intervention_level: 'BLOCK',
      status: 'PROPOSED',
      created_at: sampleTimestamp,
      recommendation: 'avoid deleting the index',
    });
    denied.ctx.ui.answer = false;
    await runCommand(denied.host, 'mnemora:decide', 'ver-1 reject reason', denied.ctx);
    expect(denied.ctx.ui.confirms).toHaveLength(1);
    expect(denied.client.calls).toEqual([]);
    expect(notifiedText(denied.ctx)).toContain('cancelled');
  });

  it('does not change decision state or send a second decision request when re-deciding', async () => {
    let decisionState = 'ACCEPTED';
    let decisionRequests = 0;
    const { host, client, pending, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.advisorDecide = async () => {
          decisionRequests += 1;
          if (decisionState === 'ACCEPTED') {
            return {
              ok: false,
              error: { kind: 'conflict', message: 'conflict', status: 409, retryAfterMs: null },
            };
          }
          decisionState = 'ACCEPTED';
          return { ok: true, value: sampleDecision };
        };
      },
    });
    pending.setVerdict({
      id: 'ver-1',
      impact: 'HIGH',
      intervention_level: 'BLOCK',
      status: 'PROPOSED',
      created_at: sampleTimestamp,
      recommendation: 'avoid deleting the index',
    });
    pending.onRefresh = () => {
      pending.verdicts.delete('ver-1');
    };

    await runCommand(host, 'mnemora:decide', 'ver-1 accept because', ctx);
    expect(decisionRequests).toBe(1);
    expect(notifiedText(ctx)).toContain('already decided');

    await runCommand(host, 'mnemora:decide', 'ver-1 accept because', ctx);
    expect(decisionRequests).toBe(1);
    expect(decisionState).toBe('ACCEPTED');
    expect(pending.verdicts.has('ver-1')).toBe(false);
    expect(ctx.ui.confirms).toHaveLength(1);
    expect(client.callsOf('advisorDecide')).toHaveLength(1);
  });
});

describe('inert configuration variants', () => {
  it('never calls fetch or schedules a timer in any disabled configuration', async () => {
    const validToken = ['inert', 'token', '0123456789abcdef'].join('-');
    const variants: readonly [Record<string, string>, string][] = [
      [{ MNEMORA_ADAPTER_MODE: 'off' }, 'mode-off'],
      [{ MNEMORA_ADAPTER_MODE: 'observer ' }, 'invalid-mode'],
      [{ MNEMORA_API_TOKEN: 'short-token' }, 'invalid-token'],
      [{ MNEMORA_URL: 'not a url' }, 'invalid-url'],
      [{ MNEMORA_URL: 'http://user:pw@127.0.0.1:8000' }, 'url-credentials'],
      [{ MNEMORA_URL: 'ftp://127.0.0.1:21' }, 'unsupported-scheme'],
      [{ MNEMORA_URL: 'http://example.invalid:8000' }, 'remote-host-refused'],
      [
        {
          MNEMORA_URL: 'http://api.example.test',
          MNEMORA_ALLOW_REMOTE: '1',
          MNEMORA_API_TOKEN: validToken,
        },
        'remote-requires-https',
      ],
      [
        { MNEMORA_URL: 'https://api.example.test', MNEMORA_ALLOW_REMOTE: '1' },
        'remote-requires-token',
      ],
    ];

    for (const [env, reason] of variants) {
      const label = JSON.stringify({ env, reason });
      const clock = new FakeTime();
      const timer = new CountingTimer(clock);
      const { fetchImpl, requests } = createFetch(() =>
        jsonResponse({ detail: 'unexpected' }, 500),
      );
      const host = new FakeHost();
      const handle = installExtension(host, {
        env,
        cwd: '/tmp/proj',
        clock,
        timer,
        fetch: fetchImpl,
      });
      expect(handle.config.canSend, label).toBe(false);
      expect(handle.config.disabledReason, label).toBe(reason);
      const ctx = new FakeContext({ cwd: '/tmp/proj', sessionId: 'sess-inert' });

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
      await host.emit(
        'session_compact',
        { reason: 'manual', fromExtension: false, willRetry: false },
        ctx,
      );
      await runCommand(host, 'mnemora:status', '', ctx);
      await runCommand(host, 'mnemora:pending', '', ctx);
      await runCommand(host, 'mnemora:decide', 'ver-1 accept', ctx);
      await runCommand(host, 'mnemora:snapshot', '', ctx);
      await runCommand(host, 'mnemora:models', '', ctx);
      await runCommand(host, 'mnemora:curate', 'mem-1', ctx);
      const memoryTool = host.tools.find((tool) => tool.name === 'mnemora_memory');
      expect(memoryTool, label).toBeDefined();
      const result = await memoryTool!.execute(
        't1',
        { action: 'search', query: 'note' },
        undefined,
        undefined,
        ctx,
      );
      expect(result.isError, label).toBe(true);
      await host.emit('session_shutdown', { reason: 'quit' }, ctx);

      expect(requests, label).toEqual([]);
      expect(timer.setTimeoutCalls, label).toBe(0);
      expect(ctx.ui.confirms, label).toEqual([]);
      expect(host.handlerErrors, label).toEqual([]);
    }
  });
});

describe('snapshot failure counts', () => {
  it('formats tool_failure_counts as a per-tool count map', async () => {
    const { host, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.getSnapshot = async () => ({
          ok: true,
          value: {
            ...sampleSnapshot,
            event_counts: { TOOL_EXECUTED: 1, TOOL_FAILED: 1 },
            tool_counts: { bash: 2 },
            tool_failure_counts: { bash: 1 },
          },
        });
      },
    });

    await runCommand(host, 'mnemora:snapshot', '', ctx);

    const text = notifiedText(ctx);
    expect(text).toContain('tools: bash=2');
    expect(text).toContain('tool failures: bash=1');
  });
});
